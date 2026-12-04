"""Read-only process memory probe for the currently open WeCom conversation.

Access boundary (Windows 32-bit WOW64 WXWork.exe 5.0.13.8035 only):
  - OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ)
  - QueryFullProcessImageNameW + IsWow64Process + EnumProcessModulesEx + VirtualQueryEx + ReadProcessMemory
  - No writes, no injection, no debugger attach, no UI/clipboard touch, no disk spill.

Approach: locate the cached draft statement by the SQLite Vdbe runtime magic signature
(single streaming pass), validate the Vdbe structure (db/aVar/zSql pointers, statement
list liveness, draft SQL equality), then read the bound conversation_id from the aVar
Mem record by exact length (MEM_Str without MEM_Term). Names come from Conversation /
User model objects found via RTTI vftable signatures.

Protocol:
  python -I -B [python_bootstrap.py] wecom_current_session.py --pid <N> [--self-vid <V>]
  Always emits one final stdout line `LOCALDB_JSON: {...}` (ASCII JSON) and exits 0.
"""
import json
import os
import re
import struct
import sys
import time

# ---- Version constants (WXWork 5.0.13.8035, 32-bit x86) ----
DRAFT_SQL = b'select content from draft_table_1 where conversation_id = ?;'
CONV_TYPE = b'.?AV?$_Ref_count_obj2@VConversation@model@wework@@@std@@\x00'
USER_TYPE = b'.?AV?$_Ref_count_obj2@VUser@model@wework@@@std@@\x00'

CONV_ID_OFFSET = 0x10
CONV_NAME_OFFSET = 0x28
USER_VID_OFFSET = 0x10
USER_NAME_OFFSET = 0x18

# Vdbe runtime layout (SQLite 3.21.0 / WCDB, 32-bit); magic is a build-specific runtime value
VDBE_MAGIC = 0x2DF20DA3
VDBE_MAGIC_OFFSET = 20
VDBE_DB_OFFSET = 0
VDBE_PPREV_OFFSET = 4
VDBE_PNEXT_OFFSET = 8
VDBE_AVAR_OFFSET = 96
VDBE_ZSQL_OFFSET = 188
VDBE_READ_SIZE = 192
SQLITE3_PVDBE_OFFSET = 4  # statement list head inside sqlite3 connection object
VDBE_LIST_WALK_LIMIT = 65536

# Mem bound-parameter record (40 bytes)
MEM_SIZE = 40
MEM_FLAGS_OFFSET = 8
MEM_ENC_OFFSET = 10
MEM_N_OFFSET = 12
MEM_Z_OFFSET = 16
MEM_DB_OFFSET = 32
MEM_TYPE_MASK = 0x1F
MEM_STR_FLAGS = 0x0002  # MEM_Str only; no MEM_Term, buffer is not NUL-terminated
MEM_ENC_UTF8 = 1
MAX_BINDING_N = 128

MAX_32BIT_ADDR = 0x100000000
MIN_USER_PTR = 0x10000
MAX_USER_PTR = 0xFFFF0000
MAX_STD_STRING_CAP = 65536
DEFAULT_CHUNK_SIZE = 4 * 1024 * 1024
# Only the RTTI class-name match needs cross-chunk coverage in the streaming passes.
SCAN_OVERLAP = max(len(CONV_TYPE), len(USER_TYPE)) - 1

# Win32 memory constants (exported for synthetic memory tests)
MEM_COMMIT = 0x1000
MEM_PRIVATE = 0x20000
MEM_MAPPED = 0x40000
MEM_IMAGE = 0x1000000
PAGE_NOACCESS = 0x01
PAGE_GUARD = 0x100
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010
LIST_MODULES_32BIT = 0x01
ERROR_ACCESS_DENIED = 5
ERROR_INVALID_PARAMETER = 87

_BINDING_ID_RE = re.compile(r'^[A-Z]:[0-9A-Za-z_]{4,96}$')
_SINGLE_BODY_RE = re.compile(r'^([1-9][0-9]*)_([1-9][0-9]*)$')
_POS_INT_RE = re.compile(r'^[1-9][0-9]*$')


def emit(payload):
    """Protocol sink: single-line ASCII JSON with LOCALDB_JSON prefix."""
    print('LOCALDB_JSON: ' + json.dumps(payload, ensure_ascii=True))


def _is_user_ptr(addr):
    return MIN_USER_PTR <= addr < MAX_USER_PTR


def _in_range(addr, base, size):
    return base <= addr < base + size


def _read_u32(mem, addr):
    raw = mem.read(addr, 4)
    if raw is None or len(raw) != 4:
        return None
    return struct.unpack('<I', raw)[0]


def read_std_string(mem, addr):
    """Decode MSVC x86 std::string (24 bytes). Returns str or None if invalid/unreadable."""
    d = mem.read(addr, 24)
    if d is None or len(d) != 24:
        return None
    size, cap = struct.unpack_from('<II', d, 16)
    if size > cap or cap > MAX_STD_STRING_CAP:
        return None
    if cap == 15 and size <= 15:
        raw = d[:size]
    elif size == 0:
        return ''
    else:
        ptr = struct.unpack_from('<I', d, 0)[0]
        if not _is_user_ptr(ptr):
            return None
        raw = mem.read(ptr, size)
        if raw is None or len(raw) != size:
            return None
    try:
        return raw.decode('utf-8')
    except UnicodeDecodeError:
        return None


def _clip_spans(regions, clip_start, clip_end):
    """Return sorted, clipped (start, size) spans intersecting [clip_start, clip_end)."""
    out = []
    for base, size, _rtype in regions:
        if size <= 0:
            continue
        lo = max(base, clip_start)
        hi = min(base + size, clip_end)
        if hi > lo:
            out.append((lo, hi - lo))
    return out


def _iter_chunks(mem, spans, chunk_size, overlap):
    """Stream spans chunk-by-chunk with inter-chunk overlap; yields (buf_base, buf, overlap_len, read_bytes)."""
    for span_base, span_size in spans:
        off = 0
        prev_tail = b''
        while off < span_size:
            n = min(chunk_size, span_size - off)
            data = mem.read(span_base + off, n)
            if not data:
                prev_tail = b''
                off += n
                continue
            read_len = len(data)
            overlap_len = len(prev_tail)
            buf = prev_tail + data if overlap_len else data
            buf_base = span_base + off - overlap_len
            yield buf_base, buf, overlap_len, read_len
            if read_len < n:
                # Short read leaves an unmapped gap before span_base + off + n
                prev_tail = b''
            elif overlap > 0:
                prev_tail = buf[-overlap:] if len(buf) > overlap else buf
            off += n


def _find_bytes_in_buf(buf_base, buf, overlap_len, pattern):
    pat_len = len(pattern)
    start = max(0, overlap_len - (pat_len - 1))
    while True:
        idx = buf.find(pattern, start)
        if idx < 0:
            return
        if idx + pat_len > overlap_len:
            yield buf_base + idx
        start = idx + 1


def _find_dwords_in_buf(buf_base, buf, overlap_len, target_values):
    """Yield (addr, value) for 4-byte-aligned DWORDs matching target_values (set/iterable of ints)."""
    if not target_values:
        return
    start_floor = max(0, overlap_len - 3)
    for val in target_values:
        pat = struct.pack('<I', val)
        start = start_floor
        while True:
            idx = buf.find(pat, start)
            if idx < 0:
                break
            if idx + 4 > overlap_len and ((buf_base + idx) & 3) == 0:
                yield buf_base + idx, val
            start = idx + 1


def _resolve_rtti_vtables(mem, all_regions, chunk_size):
    """Resolve primary vftables for Conversation and User models inside WXWork.exe image."""
    image_base = mem.image_base
    image_size = mem.image_size
    image_end = min(image_base + image_size, MAX_32BIT_ADDR)
    if image_size <= 0 or image_base >= MAX_32BIT_ADDR or image_end <= image_base:
        return set(), set(), 0

    image_spans = _clip_spans(all_regions, image_base, image_end)
    if not image_spans:
        return set(), set(), 0

    bytes_scanned = 0
    conv_name_addrs = set()
    user_name_addrs = set()
    for buf_base, buf, overlap_len, read_len in _iter_chunks(mem, image_spans, chunk_size, SCAN_OVERLAP):
        bytes_scanned += read_len
        for a in _find_bytes_in_buf(buf_base, buf, overlap_len, CONV_TYPE):
            conv_name_addrs.add(a)
        for a in _find_bytes_in_buf(buf_base, buf, overlap_len, USER_TYPE):
            user_name_addrs.add(a)

    if not conv_name_addrs or not user_name_addrs:
        return set(), set(), bytes_scanned

    td_to_info = {}
    for a in conv_name_addrs:
        td = a - 8
        if td >= image_base:
            td_to_info[td] = ('conv', CONV_TYPE)
    for a in user_name_addrs:
        td = a - 8
        if td >= image_base:
            td_to_info[td] = ('user', USER_TYPE)

    td_targets = list(td_to_info.keys())
    col_to_info = {}
    for buf_base, buf, overlap_len, read_len in _iter_chunks(mem, image_spans, chunk_size, 4):
        bytes_scanned += read_len
        for c_addr, td in _find_dwords_in_buf(buf_base, buf, overlap_len, td_targets):
            col = c_addr - 12
            if col < image_base or col + 16 > image_end:
                continue
            sig = _read_u32(mem, col)
            col_td = _read_u32(mem, col + 12)
            if sig == 0 and col_td == td:
                col_to_info[col] = (td_to_info[td][0], td, td_to_info[td][1])

    if not any(v[0] == 'conv' for v in col_to_info.values()) or not any(v[0] == 'user' for v in col_to_info.values()):
        return set(), set(), bytes_scanned

    col_targets = list(col_to_info.keys())
    conv_vtables = set()
    user_vtables = set()
    for buf_base, buf, overlap_len, read_len in _iter_chunks(mem, image_spans, chunk_size, 4):
        bytes_scanned += read_len
        for l_addr, col in _find_dwords_in_buf(buf_base, buf, overlap_len, col_targets):
            vftable = l_addr + 4
            if not _in_range(vftable, image_base, image_end - image_base):
                continue
            kind, td, expected_name = col_to_info[col]
            if _read_u32(mem, vftable - 4) != col:
                continue
            if _read_u32(mem, col) != 0 or _read_u32(mem, col + 12) != td:
                continue
            if mem.read(td + 8, len(expected_name)) != expected_name:
                continue
            if kind == 'conv':
                conv_vtables.add(vftable)
            else:
                user_vtables.add(vftable)

    return conv_vtables, user_vtables, bytes_scanned


def _validate_vdbe_candidate(mem, v_addr, sql_len):
    """One read of 192 bytes at V. Returns (db, aVar, sql_raw) when structurally valid, else None."""
    raw = mem.read(v_addr, VDBE_READ_SIZE)
    if raw is None or len(raw) != VDBE_READ_SIZE:
        return None
    db = struct.unpack_from('<I', raw, VDBE_DB_OFFSET)[0]
    avar = struct.unpack_from('<I', raw, VDBE_AVAR_OFFSET)[0]
    zsql = struct.unpack_from('<I', raw, VDBE_ZSQL_OFFSET)[0]
    if not (_is_user_ptr(db) and _is_user_ptr(avar) and _is_user_ptr(zsql)):
        return None
    sql_raw = mem.read(zsql, sql_len)
    if sql_raw is None or len(sql_raw) != sql_len:
        return None
    return db, avar, sql_raw


def _vdbe_alive(mem, v_addr, db):
    """Liveness: the pPrev path from V must reach the statement-list head recorded at db+4,
    with every neighbour's pNext still pointing back along the way. A finalized statement is
    unlinked before its memory is released, so stale copies fail the back-pointer check."""
    cur = v_addr
    steps = 0
    while True:
        prev = _read_u32(mem, cur + VDBE_PPREV_OFFSET)
        if prev is None or steps >= VDBE_LIST_WALK_LIMIT:
            return False
        if prev == 0:
            break  # cur is the list head
        if not _is_user_ptr(prev):
            return False
        nxt = _read_u32(mem, prev + VDBE_PNEXT_OFFSET)
        if nxt is None or nxt != cur:
            return False
        cur = prev
        steps += 1
    return _read_u32(mem, db + SQLITE3_PVDBE_OFFSET) == cur


def _read_bound_value(mem, avar, vdbe_db):
    """Read the aVar Mem record (40 bytes); return the bound ID string by exact length n, or None."""
    raw = mem.read(avar, MEM_SIZE)
    if raw is None or len(raw) != MEM_SIZE:
        return None
    flags = struct.unpack_from('<H', raw, MEM_FLAGS_OFFSET)[0]
    if (flags & MEM_TYPE_MASK) != MEM_STR_FLAGS or raw[MEM_ENC_OFFSET] != MEM_ENC_UTF8:
        return None
    n = struct.unpack_from('<I', raw, MEM_N_OFFSET)[0]
    z = struct.unpack_from('<I', raw, MEM_Z_OFFSET)[0]
    mem_db = struct.unpack_from('<I', raw, MEM_DB_OFFSET)[0]
    if not 0 < n <= MAX_BINDING_N or not _is_user_ptr(z) or mem_db != vdbe_db:
        return None
    data = mem.read(z, n)  # exact-length read: MEM_Str buffers are reused and not NUL-terminated
    if data is None or len(data) != n:
        return None
    try:
        value = data.decode('utf-8')
    except UnicodeDecodeError:
        return None
    if _BINDING_ID_RE.match(value):
        return value
    return None


def _infer_self_vid(single_model_ids):
    """Infer account's own vid from distinct S:<a>_<b> model IDs. Returns str or None if ambiguous/empty."""
    freq = {}
    for mid in single_model_ids:
        m = _SINGLE_BODY_RE.match(mid[2:])
        if not m:
            continue
        a, b = m.group(1), m.group(2)
        if a == b:
            freq[a] = freq.get(a, 0) + 1
        else:
            freq[a] = freq.get(a, 0) + 1
            freq[b] = freq.get(b, 0) + 1
    if not freq:
        return None
    max_count = max(freq.values())
    top = [v for v, c in freq.items() if c == max_count]
    if len(top) != 1:
        return None
    return top[0]


def _resolve_name(mem, conversation_id, conv_objs, user_objs, explicit_self_vid):
    """Resolve kind, unique name (id_only otherwise), candidates, peer_vid, self_vid.

    conversation_id is itself the model-layer ID: Conversation objects whose +0x10 ID
    equals it exactly contribute their +0x28 names. For single chats, when no
    Conversation name is available, the peer's User object (+0x10 vid, +0x18 name) is used.
    """
    prefix, _, body = conversation_id.partition(':')
    if prefix == 'R':
        kind = 'group'
    elif prefix == 'S':
        kind = 'single'
    else:
        kind = 'other'
    used_self = str(explicit_self_vid) if explicit_self_vid is not None else None

    conv_names = set()
    for obj in conv_objs:
        mid = read_std_string(mem, obj + CONV_ID_OFFSET)
        if mid == conversation_id:
            nm = read_std_string(mem, obj + CONV_NAME_OFFSET)
            if nm:
                conv_names.add(nm)

    peer_vid = None
    if kind == 'single':
        single_ids = set()
        for obj in conv_objs:
            mid = read_std_string(mem, obj + CONV_ID_OFFSET)
            if mid and mid.startswith('S:'):
                single_ids.add(mid)
        if used_self is None:
            used_self = _infer_self_vid(single_ids)
        m = _SINGLE_BODY_RE.match(body)
        if m is not None and used_self is not None and used_self in m.groups():
            peer_vid = m.group(2) if m.group(1) == used_self else m.group(1)

    def found(name, source):
        return {
            'status': 'found',
            'kind': kind,
            'name': name,
            'name_source': source,
            'name_reason': None,
            'name_candidates': None,
            'peer_vid': peer_vid,
            'self_vid': used_self,
        }

    def id_only(reason, candidates):
        return {
            'status': 'id_only',
            'kind': kind,
            'name': None,
            'name_source': None,
            'name_reason': reason,
            'name_candidates': candidates,
            'peer_vid': peer_vid,
            'self_vid': used_self,
        }

    if len(conv_names) == 1:
        return found(next(iter(conv_names)), 'conversation')
    if len(conv_names) > 1:
        return id_only('name_conflict', sorted(conv_names))

    if kind != 'single':
        return id_only('model_not_loaded', None)
    if peer_vid is None:
        return id_only('self_vid_unknown', None)

    matched_user = False
    user_names = set()
    peer_int = int(peer_vid)
    for obj in user_objs:
        vb = mem.read(obj + USER_VID_OFFSET, 8)
        if vb is None or len(vb) != 8:
            continue
        if struct.unpack('<q', vb)[0] == peer_int:
            matched_user = True
            nm = read_std_string(mem, obj + USER_NAME_OFFSET)
            if nm:
                user_names.add(nm)
    if len(user_names) == 1:
        return found(next(iter(user_names)), 'user')
    if len(user_names) > 1:
        return id_only('name_conflict', sorted(user_names))
    return id_only('no_user_name' if matched_user else 'model_not_loaded', None)


def probe_memory(mem, self_vid=None, chunk_size=DEFAULT_CHUNK_SIZE):
    """Pure memory-source probe. Never touches ctypes directly."""
    t0 = time.monotonic()

    def make_evidence(candidates, vdbes, drafts, conv_count, user_count, scanned):
        return {
            'vdbe_candidates': candidates,
            'vdbes': vdbes,
            'draft_statements': drafts,
            'conversation_objects': conv_count,
            'user_objects': user_count,
            'bytes_scanned': scanned,
            'elapsed_ms': int((time.monotonic() - t0) * 1000),
        }

    all_regions = list(mem.regions())
    bytes_scanned = 0

    # Step 2: RTTI vftable resolution inside WXWork.exe image
    conv_vtables, user_vtables, rtti_bytes = _resolve_rtti_vtables(mem, all_regions, chunk_size)
    bytes_scanned += rtti_bytes
    if not conv_vtables or not user_vtables:
        return {
            'ok': False,
            'error': 'VERSION_UNSUPPORTED',
            'stage': 'rtti',
            'message': '进程镜像内未找到 Conversation 或 User 模型 RTTI 类名/主虚表，当前企微版本结构不符',
            'evidence': make_evidence(0, 0, 0, 0, 0, bytes_scanned),
        }

    image_base = mem.image_base
    image_size = mem.image_size
    scan_spans = _clip_spans(all_regions, 0, MAX_32BIT_ADDR)

    # Step 3: single streaming pass — model control blocks + Vdbe magic candidates (heap only)
    conv_objs = set()
    user_objs = set()
    vdbe_candidates = set()
    all_vtables = conv_vtables | user_vtables

    for buf_base, buf, overlap_len, read_len in _iter_chunks(mem, scan_spans, chunk_size, SCAN_OVERLAP):
        bytes_scanned += read_len
        for obj_addr, vt in _find_dwords_in_buf(buf_base, buf, overlap_len, all_vtables):
            if _in_range(obj_addr, image_base, image_size):
                continue
            if vt in conv_vtables:
                conv_objs.add(obj_addr)
            else:
                user_objs.add(obj_addr)
        for hit_addr, _val in _find_dwords_in_buf(buf_base, buf, overlap_len, (VDBE_MAGIC,)):
            if _in_range(hit_addr, image_base, image_size):
                continue
            vdbe_candidates.add(hit_addr - VDBE_MAGIC_OFFSET)

    # Step 4/5: validate candidates (random reads) and collect draft statement bindings
    sql_len = len(DRAFT_SQL) + 1
    vdbes = 0
    draft_statements = 0
    bound_ids = set()
    for v_addr in sorted(vdbe_candidates):
        v = _validate_vdbe_candidate(mem, v_addr, sql_len)
        if v is None:
            continue
        db, avar, sql_raw = v
        vdbes += 1
        if sql_raw != DRAFT_SQL + b'\x00':
            continue
        if not _vdbe_alive(mem, v_addr, db):
            continue
        draft_statements += 1
        bound = _read_bound_value(mem, avar, db)
        if bound is not None:
            bound_ids.add(bound)

    ev_candidates = len(vdbe_candidates)
    ev_conv = len(conv_objs)
    ev_user = len(user_objs)
    if vdbes == 0:
        return {
            'ok': False,
            'error': 'VERSION_UNSUPPORTED',
            'stage': 'vdbe',
            'message': '进程内找不到任何结构有效的 Vdbe 语句（魔数或结构偏移已变），当前企微版本结构不符',
            'evidence': make_evidence(ev_candidates, 0, 0, ev_conv, ev_user, bytes_scanned),
        }
    if not bound_ids:
        return {
            'ok': False,
            'error': 'CONTENT_UNAVAILABLE',
            'stage': 'draft_binding',
            'message': '未读取到草稿查询的当前会话绑定值（可能企微刚启动尚未打开任何会话）',
            'evidence': make_evidence(ev_candidates, vdbes, draft_statements, ev_conv, ev_user, bytes_scanned),
        }
    if len(bound_ids) > 1:
        return {
            'ok': False,
            'error': 'CONTENT_UNAVAILABLE',
            'stage': 'draft_binding',
            'message': '检测到 %d 个不同的会话绑定值，当前会话不唯一（可能存在独立聊天窗口或多开）' % len(bound_ids),
            'evidence': make_evidence(ev_candidates, vdbes, draft_statements, ev_conv, ev_user, bytes_scanned),
        }

    conversation_id = next(iter(bound_ids))

    # Step 6: Resolve name from Conversation / User model objects
    resolved = _resolve_name(mem, conversation_id, sorted(conv_objs), sorted(user_objs), self_vid)
    evidence = make_evidence(
        ev_candidates, vdbes, draft_statements, ev_conv, ev_user, bytes_scanned
    )
    return {
        'ok': True,
        'status': resolved['status'],
        'conversation_id': conversation_id,
        'kind': resolved['kind'],
        'name': resolved['name'],
        'name_source': resolved['name_source'],
        'name_reason': resolved['name_reason'],
        'name_candidates': resolved['name_candidates'],
        'peer_vid': resolved['peer_vid'],
        'self_vid': resolved['self_vid'],
        'evidence': evidence,
    }


# ---- Windows ctypes memory source ----

def _load_winapi():
    import ctypes
    from ctypes import wintypes as wt

    k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    psapi = ctypes.WinDLL('psapi', use_last_error=True)

    class MBI(ctypes.Structure):
        _fields_ = [
            ('BaseAddress', ctypes.c_void_p),
            ('AllocationBase', ctypes.c_void_p),
            ('AllocationProtect', wt.DWORD),
            ('PartitionId', wt.WORD),
            ('RegionSize', ctypes.c_size_t),
            ('State', wt.DWORD),
            ('Protect', wt.DWORD),
            ('Type', wt.DWORD),
        ]

    class MODULEINFO(ctypes.Structure):
        _fields_ = [
            ('lpBaseOfDll', ctypes.c_void_p),
            ('SizeOfImage', wt.DWORD),
            ('EntryPoint', ctypes.c_void_p),
        ]

    k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    k32.OpenProcess.restype = wt.HANDLE
    k32.CloseHandle.argtypes = [wt.HANDLE]
    k32.CloseHandle.restype = wt.BOOL
    k32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
    k32.QueryFullProcessImageNameW.restype = wt.BOOL
    k32.IsWow64Process.argtypes = [wt.HANDLE, ctypes.POINTER(wt.BOOL)]
    k32.IsWow64Process.restype = wt.BOOL
    k32.VirtualQueryEx.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
    k32.VirtualQueryEx.restype = ctypes.c_size_t
    k32.ReadProcessMemory.argtypes = [
        wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)
    ]
    k32.ReadProcessMemory.restype = wt.BOOL

    psapi.EnumProcessModulesEx.argtypes = [
        wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD), wt.DWORD
    ]
    psapi.EnumProcessModulesEx.restype = wt.BOOL
    psapi.GetModuleInformation.argtypes = [wt.HANDLE, wt.HMODULE, ctypes.c_void_p, wt.DWORD]
    psapi.GetModuleInformation.restype = wt.BOOL
    psapi.GetModuleBaseNameW.argtypes = [wt.HANDLE, wt.HMODULE, wt.LPWSTR, wt.DWORD]
    psapi.GetModuleBaseNameW.restype = wt.DWORD

    return ctypes, wt, k32, psapi, MBI, MODULEINFO


class WinProcessMemory:
    """Read-only memory source backed by Win32 OpenProcess + VirtualQueryEx + ReadProcessMemory."""

    def __init__(self, handle, image_base, image_size, api):
        self._hp = handle
        self.image_base = image_base
        self.image_size = image_size
        self._ctypes, self._wt, self._k32, _psapi, self._mbi_cls, _mi_cls = api

    def close(self):
        if self._hp:
            self._k32.CloseHandle(self._hp)
            self._hp = None

    def regions(self):
        c = self._ctypes
        mbi = self._mbi_cls()
        mbi_size = c.sizeof(mbi)
        addr = 0
        while addr < MAX_32BIT_ADDR:
            if not self._k32.VirtualQueryEx(self._hp, c.c_void_p(addr), c.byref(mbi), mbi_size):
                break
            base = mbi.BaseAddress or 0
            size = mbi.RegionSize or 0
            if size == 0:
                break
            if (mbi.State == MEM_COMMIT and mbi.Protect != 0
                    and not (mbi.Protect & PAGE_NOACCESS)
                    and not (mbi.Protect & PAGE_GUARD)):
                end = min(base + size, MAX_32BIT_ADDR)
                if end > base:
                    yield base, end - base, int(mbi.Type)
            next_addr = base + size
            if next_addr <= addr:
                break
            addr = next_addr

    def read(self, addr, size):
        if size <= 0 or addr < 0 or addr >= MAX_32BIT_ADDR:
            return None
        c = self._ctypes
        buf = c.create_string_buffer(size)
        got = c.c_size_t(0)
        if not self._k32.ReadProcessMemory(self._hp, c.c_void_p(addr), buf, c.c_size_t(size), c.byref(got)):
            return None
        return buf.raw[:got.value]


def _empty_evidence():
    """Evidence key set shared by every success and failure path."""
    return {
        'vdbe_candidates': 0,
        'vdbes': 0,
        'draft_statements': 0,
        'conversation_objects': 0,
        'user_objects': 0,
        'bytes_scanned': 0,
        'elapsed_ms': 0,
    }


def _open_wxwork_memory(pid):
    """Open and validate target WXWork.exe (32-bit WOW64). Returns (WinProcessMemory | None, err_payload | None)."""
    api = _load_winapi()
    c, wt, k32, psapi, _mbi_cls, mi_cls = api

    hp = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, int(pid))
    if not hp:
        winerr = c.get_last_error()
        if winerr == ERROR_ACCESS_DENIED:
            return None, {
                'ok': False,
                'error': 'CONTENT_UNAVAILABLE',
                'stage': 'open',
                'message': '无权读取目标进程（PID=%d，winerr=%d）' % (pid, winerr),
                'evidence': _empty_evidence(),
            }
        if winerr == ERROR_INVALID_PARAMETER:
            return None, {
                'ok': False,
                'error': 'WECOM_NOT_FOUND',
                'stage': 'open',
                'message': '目标进程不存在（PID=%d）' % pid,
                'evidence': _empty_evidence(),
            }
        return None, {
            'ok': False,
            'error': 'CONTENT_UNAVAILABLE',
            'stage': 'open',
            'message': '打开目标进程失败（PID=%d，winerr=%d）' % (pid, winerr),
            'evidence': _empty_evidence(),
        }

    def fail(error, stage, message):
        k32.CloseHandle(hp)
        return None, {
            'ok': False,
            'error': error,
            'stage': stage,
            'message': message,
            'evidence': _empty_evidence(),
        }

    # 1. Validate main executable is WXWork.exe
    img_buf = c.create_unicode_buffer(32768)
    img_len = wt.DWORD(len(img_buf))
    if not k32.QueryFullProcessImageNameW(hp, 0, img_buf, c.byref(img_len)):
        winerr = c.get_last_error()
        return fail(
            'CONTENT_UNAVAILABLE', 'open',
            '无法查询目标进程映像路径（PID=%d，winerr=%d）' % (pid, winerr),
        )
    exe_name = os.path.basename(img_buf.value)
    if exe_name.lower() != 'wxwork.exe':
        return fail(
            'WECOM_NOT_FOUND', 'open',
            '目标进程主模块不是 WXWork.exe（PID=%d，实际：%s）' % (pid, exe_name or '<empty>'),
        )

    # 2. Validate 32-bit WOW64
    is_wow64 = wt.BOOL(0)
    if not k32.IsWow64Process(hp, c.byref(is_wow64)):
        winerr = c.get_last_error()
        return fail(
            'CONTENT_UNAVAILABLE', 'bitness',
            '无法查询目标进程位数（PID=%d，winerr=%d）' % (pid, winerr),
        )
    if not is_wow64.value:
        return fail(
            'VERSION_UNSUPPORTED', 'bitness',
            '目标进程不是 32 位 WOW64 进程，当前仅支持 32 位企业微信客户端',
        )

    # 3. Locate WXWork.exe module base & size
    cap = 1024
    arr = (wt.HMODULE * cap)()
    needed = wt.DWORD(0)
    if not psapi.EnumProcessModulesEx(hp, c.byref(arr), c.sizeof(arr), c.byref(needed), LIST_MODULES_32BIT):
        winerr = c.get_last_error()
        return fail(
            'CONTENT_UNAVAILABLE', 'open',
            '枚举目标进程 32 位模块失败（PID=%d，winerr=%d）' % (pid, winerr),
        )
    count = min(needed.value // c.sizeof(wt.HMODULE), cap)

    image_base = None
    image_size = 0
    name_buf = c.create_unicode_buffer(260)
    for i in range(count):
        mod = arr[i]
        if not mod:
            continue
        if psapi.GetModuleBaseNameW(hp, mod, name_buf, 260) and name_buf.value.lower() == 'wxwork.exe':
            mi = mi_cls()
            if psapi.GetModuleInformation(hp, mod, c.byref(mi), c.sizeof(mi)):
                image_base = mi.lpBaseOfDll or 0
                image_size = int(mi.SizeOfImage)
                break

    if not image_base or image_size <= 0:
        return fail(
            'WECOM_NOT_FOUND', 'open',
            '未能定位目标进程中的 WXWork.exe 主模块（PID=%d）' % pid,
        )

    return WinProcessMemory(hp, image_base, image_size, api), None


def parse_args(argv):
    """Parse [--pid <posint>] [--self-vid <posint>]. Returns (pid, self_vid) or None."""
    pid = None
    self_vid = None
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok == '--pid':
            if pid is not None or i + 1 >= len(argv):
                return None
            val = argv[i + 1]
            if not _POS_INT_RE.match(val):
                return None
            num = int(val)
            if num <= 0 or num > 0xFFFFFFFF:
                return None
            pid = num
            i += 2
        elif tok == '--self-vid':
            if self_vid is not None or i + 1 >= len(argv):
                return None
            val = argv[i + 1]
            if not _POS_INT_RE.match(val):
                return None
            num = int(val)
            if num <= 0 or num > 0x7FFFFFFFFFFFFFFF:
                return None
            self_vid = num
            i += 2
        else:
            return None
    if pid is None:
        return None
    return pid, self_vid


def cmd_current_session(pid, self_vid=None):
    if sys.platform != 'win32':
        return {
            'ok': False,
            'error': 'WINDOWS_REQUIRED',
            'stage': 'open',
            'message': '当前会话内存探测仅支持 Windows 平台',
            'evidence': _empty_evidence(),
        }
    mem, err = _open_wxwork_memory(pid)
    if err is not None:
        return err
    try:
        return probe_memory(mem, self_vid=self_vid)
    finally:
        mem.close()


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    parsed = parse_args(args)
    if parsed is None:
        emit({
            'ok': False,
            'error': 'BAD_ARGS',
            'stage': 'args',
            'message': '用法：wecom_current_session.py --pid <正整数> [--self-vid <正整数>]',
            'evidence': _empty_evidence(),
        })
        return
    pid, self_vid = parsed
    emit(cmd_current_session(pid, self_vid=self_vid))


if __name__ == '__main__':
    try:
        main()
    except Exception as e:  # noqa: BLE001 — 协议兜底：任何未预期异常也按 JSON 协议输出（退出码 0）
        try:
            emit({
                'ok': False,
                'error': 'INTERNAL_ERROR',
                'stage': 'internal',
                'message': '%s: %s' % (type(e).__name__, e),
                'evidence': _empty_evidence(),
            })
        except Exception:
            pass
