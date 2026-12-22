"""Read-only process memory reader for the chat views WeCom currently has open.

For every wework::ui::InstantMessaging object (= one chat page in one window) the reader reports
the window hosting that page, whether the page is the one on show, and the conversation the page's
IMChatManager holds (model-layer id and name). Switching conversations destroys and re-creates the
chat manager, so the reading follows the window instead of "the most recently opened conversation".

Every structural member is found by object structure at run time and must have exactly one
candidate, otherwise the result is "unknown" (never a guess):
    host window : the only dword in the InstantMessaging object equal to a top-level window of the
                  process (class WeWorkWindow or WwStandaloneConversationWnd)
    chat manager: the only dword in it pointing to an object whose vftable is IMChatManager's
    conversation: the only dword in the manager pointing to a Conversation control block
    id / name   : the only id-like std::string in the control block and the string after it

Access boundary (Windows 32-bit WOW64 WXWork.exe 5.0.13.8035):
  - OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ) + ReadProcessMemory
  - EnumWindows reads only the class and owning process of top-level windows
  - No writes, no injection, no debugger attach, no UI or clipboard input, no disk spill
    (the optional --cache file holds vftable addresses only)

Protocol:
  python -I -B wecom_chat_views.py --pid <N> [--self-vid <V>] [--cache <path>]
  Always emits one final stdout line `LOCALDB_JSON: {...}` (ASCII JSON) and exits 0.
"""
import json
import os
import re
import struct
import sys
import time

# ---- Version constants (WXWork 5.0.13.8035, 32-bit x86) ----
CONV_TYPE = b'.?AV?$_Ref_count_obj2@VConversation@model@wework@@@std@@\x00'
USER_TYPE = b'.?AV?$_Ref_count_obj2@VUser@model@wework@@@std@@\x00'
MGR_TYPE = b'.?AVIMChatManager@ui@wework@@\x00'
IM_TYPE = b'.?AVInstantMessaging@ui@wework@@\x00'
# cache-file key -> RTTI class name; every class must expose its complete-object vftable
CLASS_TYPES = {'conv': CONV_TYPE, 'user': USER_TYPE, 'mgr': MGR_TYPE, 'im': IM_TYPE}

CONV_ID_OFFSET = 0x10
USER_VID_OFFSET = 0x10
USER_NAME_OFFSET = 0x18

PAGE_FLAG_OFFSET = 0xe1      # 1 when the chat page is the page on show in its window (differential result)
ANCHOR_SCAN_SIZE = 0x900     # bytes of the InstantMessaging object searched for window and manager
MANAGER_SCAN_SIZE = 0x100    # bytes of the IMChatManager searched for the conversation
CONV_BLOCK_SCAN_SIZE = 0x60  # bytes of the Conversation control block searched for id and name
NAME_AFTER_ID_SPAN = 0x20    # the name is the first string located within this distance after the id
WINDOW_CLASSES = ('WeWorkWindow', 'WwStandaloneConversationWnd')
RETRY_INTERVAL_S = 0.02
RETRY_BUDGET_S = 0.5         # a switch leaves the page without a chat manager for 137-306 ms (measured)

MAX_32BIT_ADDR = 0x100000000
MIN_USER_PTR = 0x10000
MAX_USER_PTR = 0xFFFF0000
MAX_STD_STRING_CAP = 65536
DEFAULT_CHUNK_SIZE = 4 * 1024 * 1024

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

_ID_RE = re.compile(r'^([A-Z]+:[0-9A-Za-z_]{1,96}|FILEASSIST)$')
_SINGLE_BODY_RE = re.compile(r'^([1-9][0-9]*)_([1-9][0-9]*)$')
_POS_INT_RE = re.compile(r'^[1-9][0-9]*$')

RTTI_MESSAGE = ('进程镜像内未找到聊天页相关的 RTTI 类名或主虚表'
                '（InstantMessaging / IMChatManager / Conversation / User），目标不是企业微信或版本结构不符')
NO_CHAT_PAGE_MESSAGE = '未找到聊天页对象（企业微信可能尚未登录、尚未创建主窗口，或版本结构不符）'
EVIDENCE_KEYS = ('anchors', 'conversation_objects', 'user_objects', 'bytes_scanned', 'retries', 'elapsed_ms')


def emit(payload):
    """Protocol sink: single-line ASCII JSON with LOCALDB_JSON prefix."""
    print('LOCALDB_JSON: ' + json.dumps(payload, ensure_ascii=True))


class _LayoutError(Exception):
    """A structural step did not have exactly one candidate (build mismatch)."""

    def __init__(self, step, count):
        super().__init__('%s candidates=%d' % (step, count))
        self.step = step
        self.count = count


def _is_user_ptr(addr):
    return MIN_USER_PTR <= addr < MAX_USER_PTR


def _in_range(addr, base, size):
    return base <= addr < base + size


def _u32(raw, off):
    return int.from_bytes(raw[off:off + 4], 'little')


def _read_u32(mem, addr):
    raw = mem.read(addr, 4)
    if raw is None or len(raw) != 4:
        return None
    return struct.unpack('<I', raw)[0]


def decode_std_string(mem, d):
    """Decode one MSVC x86 std::string from its 24-byte record `d`."""
    if len(d) != 24:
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


def read_std_string(mem, addr):
    """Decode the MSVC x86 std::string (24 bytes) at `addr`. Returns str or None if invalid/unreadable."""
    return decode_std_string(mem, mem.read(addr, 24) or b'')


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


def primary_vtables(image, image_base, type_name):
    """Complete-object vftables (this-offset 0) of the RTTI class `type_name`, found in the image buffer.

    MSVC x86: the TypeDescriptor carries the name at +8; a CompleteObjectLocator holds
    {signature=0, this-offset, cdOffset, TypeDescriptor*}; a vftable is preceded by a pointer to its COL.
    """
    td_addrs = []
    start = 0
    while True:
        i = image.find(type_name, start)
        if i < 0:
            break
        if i >= 8:
            td_addrs.append(image_base + i - 8)
        start = i + 1
    cols = []
    for td in td_addrs:
        pat = struct.pack('<I', td)
        start = 0
        while True:
            i = image.find(pat, start)
            if i < 0:
                break
            if i >= 12 and struct.unpack_from('<I', image, i - 12)[0] == 0 \
                    and struct.unpack_from('<I', image, i - 8)[0] == 0:
                cols.append(image_base + i - 12)
            start = i + 1
    vtables = set()
    for col in cols:
        pat = struct.pack('<I', col)
        start = 0
        while True:
            i = image.find(pat, start)
            if i < 0:
                break
            vtables.add(image_base + i + 4)
            start = i + 1
    return vtables


def _vftable_has_class(mem, vftable, type_name):
    """vftable-4 -> CompleteObjectLocator of a complete object (signature 0, this-offset 0)
    -> TypeDescriptor -> class name; the same vftable the cold path resolves."""
    col = _read_u32(mem, vftable - 4)
    if col is None or not _in_range(col, mem.image_base, mem.image_size):
        return False
    if _read_u32(mem, col) != 0 or _read_u32(mem, col + 4) != 0:
        return False
    td = _read_u32(mem, col + 12)
    if td is None or not _in_range(td, mem.image_base, mem.image_size):
        return False
    return mem.read(td + 8, len(type_name)) == type_name


def _load_vtable_cache(mem, path):
    """Vftables cached for this exact image, or None when there is no usable cache file."""
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path, encoding='utf-8') as f:
            cache = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(cache, dict) or cache.get('image_base') != mem.image_base:
        return None
    tables = cache.get('vtables')
    if not isinstance(tables, dict) or set(tables) != set(CLASS_TYPES):
        return None
    vtables = {k: {v for v in tables[k] if isinstance(v, int)} for k in CLASS_TYPES}
    if not all(vtables.values()):
        return None
    # every cached vftable must still carry the RTTI of its class (a WeCom update moves them)
    if not all(_vftable_has_class(mem, v, type_name) for k, type_name in CLASS_TYPES.items() for v in vtables[k]):
        return None
    return vtables


def _save_vtable_cache(path, image_base, vtables):
    try:
        with open(path, 'w', encoding='utf-8') as f:
            json.dump({'image_base': image_base, 'vtables': {k: sorted(v) for k, v in vtables.items()}}, f)
    except OSError:
        pass  # the cache only saves time; failing to write it must not fail the reading


def _scan_private_memory(mem, targets, chunk_size):
    """{target: [addr...]} of aligned dwords in private committed memory below 4 GB."""
    spans = _clip_spans([r for r in mem.regions() if r[2] == MEM_PRIVATE], 0, MAX_32BIT_ADDR)
    hits = {t: [] for t in targets}
    scanned = 0
    for buf_base, buf, overlap_len, read_len in _iter_chunks(mem, spans, chunk_size, 4):
        scanned += read_len
        for addr, val in _find_dwords_in_buf(buf_base, buf, overlap_len, targets):
            hits[val].append(addr)
    return hits, scanned


def _only(candidates, step):
    if len(candidates) != 1:
        raise _LayoutError(step, len(candidates))
    return candidates[0]


def _pointers_into(mem, raw, vtables):
    """Values of the aligned dwords in `raw` that point to an object whose vftable is in `vtables`."""
    return [v for v in (_u32(raw, o) for o in range(0, len(raw) - 3, 4))
            if _is_user_ptr(v) and _read_u32(mem, v) in vtables]


def _std_strings_in(mem, raw):
    """[(offset, text)] for every non-empty valid std::string starting at a 4-byte offset inside `raw`."""
    out = []
    for off in range(0, len(raw) - 23, 4):
        text = decode_std_string(mem, raw[off:off + 24])
        if text:
            out.append((off, text))
    return out


def _infer_self_vid(single_model_ids):
    """Infer the account's own vid from distinct S:<a>_<b> model ids. Returns str or None if ambiguous/empty."""
    freq = {}
    for mid in single_model_ids:
        m = _SINGLE_BODY_RE.match(mid[2:])
        if not m:
            continue
        a, b = m.group(1), m.group(2)
        freq[a] = freq.get(a, 0) + 1
        freq[b] = freq.get(b, 0) + 1
    if not freq:
        return None
    max_count = max(freq.values())
    top = [v for v, c in freq.items() if c == max_count]
    return top[0] if len(top) == 1 else None


def _resolve_name(mem, conversation_id, held_name, single_ids, users, explicit_self_vid):
    """Name of one conversation: the held Conversation's own name, else the peer's User name for single chats.

    Single chats keep an empty name on the Conversation object, so the peer vid (the operand that is
    not the account's own vid) is looked up in wework::model::User objects (+0x10 vid, +0x18 name).
    """
    prefix, _, body = conversation_id.partition(':')
    kind = 'group' if prefix == 'R' else 'single' if prefix == 'S' else 'other'
    resolved = {'conversation_id': conversation_id, 'kind': kind, 'self_vid': None, 'peer_vid': None,
                'name_candidates': None}
    if held_name:
        resolved.update({'status': 'found', 'name': held_name, 'name_source': 'conversation', 'name_reason': None})
        return resolved
    resolved.update({'status': 'id_only', 'name': None, 'name_source': None})
    if kind != 'single':
        resolved['name_reason'] = 'model_not_loaded'
        return resolved
    self_vid = str(explicit_self_vid) if explicit_self_vid is not None else _infer_self_vid(single_ids)
    m = _SINGLE_BODY_RE.match(body)
    if self_vid is None or m is None or self_vid not in m.groups():
        resolved['name_reason'] = 'self_vid_unknown'
        return resolved
    peer_vid = m.group(2) if m.group(1) == self_vid else m.group(1)
    names = set()
    matched_user = False
    peer_int = int(peer_vid)
    for obj in users:
        vb = mem.read(obj + USER_VID_OFFSET, 8)
        if vb is None or len(vb) != 8 or struct.unpack('<q', vb)[0] != peer_int:
            continue
        matched_user = True
        name = read_std_string(mem, obj + USER_NAME_OFFSET)
        if name:
            names.add(name)
    resolved.update({'self_vid': self_vid, 'peer_vid': peer_vid})
    if len(names) == 1:
        resolved.update({'status': 'found', 'name': names.pop(), 'name_source': 'user', 'name_reason': None})
    elif len(names) > 1:
        resolved.update({'name_reason': 'name_conflict', 'name_candidates': sorted(names)})
    else:
        resolved['name_reason'] = 'no_user_name' if matched_user else 'model_not_loaded'
    return resolved


def _read_view(mem, anchor, windows, vt, single_ids, users, self_vid):
    """Read one InstantMessaging object (one chat page). Returns its view, or None if the anchor died."""
    raw = mem.read(anchor, ANCHOR_SCAN_SIZE)
    if not raw or len(raw) < ANCHOR_SCAN_SIZE or _u32(raw, 0) not in vt['im']:
        return None
    hwnd = _only([_u32(raw, o) for o in range(0, ANCHOR_SCAN_SIZE - 3, 4) if _u32(raw, o) in windows],
                 'host window')
    flag = raw[PAGE_FLAG_OFFSET]
    view = {
        'hwnd': hwnd,
        'hwnd_class': windows[hwnd],
        'page_visible': flag if flag in (0, 1) else None,
        'status': 'no_chat',
        'conversation_id': None,
        'kind': None,
        'name': None,
        'name_source': None,
        'name_reason': None,
        'name_candidates': None,
        'peer_vid': None,
        'self_vid': None,
    }
    # A switch re-creates the chat manager, so the page holds none for a moment
    managers = _pointers_into(mem, raw, vt['mgr'])
    if not managers:
        return view
    mraw = mem.read(_only(managers, 'chat manager'), MANAGER_SCAN_SIZE)
    if not mraw or len(mraw) < MANAGER_SCAN_SIZE:
        return view
    conversations = _pointers_into(mem, mraw, vt['conv'])
    if not conversations:
        return view
    conv_addr = _only(conversations, 'conversation')
    craw = mem.read(conv_addr, CONV_BLOCK_SCAN_SIZE)
    if not craw or len(craw) < CONV_BLOCK_SCAN_SIZE:
        return view
    strings = _std_strings_in(mem, craw)
    id_off = _only([o for o, s in strings if _ID_RE.match(s)], 'conversation id')
    conversation_id = next(s for o, s in strings if o == id_off)
    held_name = next((s for o, s in strings if id_off < o <= id_off + NAME_AFTER_ID_SPAN), '')
    view.update(_resolve_name(mem, conversation_id, held_name, single_ids, users, self_vid))
    return view


def probe_memory(mem, windows, self_vid=None, cache_path=None, chunk_size=DEFAULT_CHUNK_SIZE,
                 retry_budget_s=RETRY_BUDGET_S, sleep_fn=time.sleep, clock=time.monotonic):
    """Pure memory-source reader for the chat pages hosted by `windows` ({hwnd: class}). Never touches ctypes."""
    started = time.monotonic()
    ev = dict.fromkeys(EVIDENCE_KEYS, 0)

    def finish(payload):
        ev['elapsed_ms'] = int((time.monotonic() - started) * 1000)
        payload['evidence'] = dict(ev)
        return payload

    def fail(error, stage, message):
        return finish({'ok': False, 'error': error, 'stage': stage, 'message': message})

    vt, source = _load_vtable_cache(mem, cache_path), 'cache'
    if vt is None:
        image = mem.read(mem.image_base, min(mem.image_size, MAX_32BIT_ADDR))
        if not image or len(image) < 0x1000:
            return fail('CONTENT_UNAVAILABLE', 'image', '无法读取目标进程主模块镜像')
        vt = {k: primary_vtables(image, mem.image_base, type_name) for k, type_name in CLASS_TYPES.items()}
        if not all(vt.values()):
            return fail('VERSION_UNSUPPORTED', 'rtti', RTTI_MESSAGE)
        source = 'rtti'
        if cache_path:
            _save_vtable_cache(cache_path, mem.image_base, vt)

    targets = set()
    for vtables in vt.values():
        targets |= vtables
    hits, ev['bytes_scanned'] = _scan_private_memory(mem, targets, chunk_size)
    anchors = sorted(a for v in vt['im'] for a in hits[v])
    if not anchors:
        return fail('CONTENT_UNAVAILABLE', 'anchor', NO_CHAT_PAGE_MESSAGE)
    ev['anchors'] = len(anchors)
    users = sorted(a for v in vt['user'] for a in hits[v])
    model_ids = []
    for v in vt['conv']:
        for a in hits[v]:
            model_id = read_std_string(mem, a + CONV_ID_OFFSET)
            if model_id:
                model_ids.append(model_id)
    ev['conversation_objects'] = len(model_ids)
    ev['user_objects'] = len(users)
    single_ids = {mid for mid in model_ids if mid.startswith('S:')}

    deadline = clock() + retry_budget_s
    while True:
        views = []
        for anchor in anchors:
            try:
                view = _read_view(mem, anchor, windows, vt, single_ids, users, self_vid)
            except _LayoutError as e:
                return fail('VERSION_UNSUPPORTED', 'layout',
                            '聊天页对象结构与 5.0.13.8035 不符（%s candidates=%d），当前企业微信版本不支持'
                            % (e.step, e.count))
            if view is not None:
                views.append(view)
        if not views:
            return fail('CONTENT_UNAVAILABLE', 'anchor', NO_CHAT_PAGE_MESSAGE)
        # keep re-reading while a page is between two conversations (see RETRY_BUDGET_S)
        if all(v['status'] != 'no_chat' for v in views) or clock() >= deadline:
            break
        sleep_fn(RETRY_INTERVAL_S)
        ev['retries'] += 1
    views.sort(key=lambda v: v['hwnd'])
    statuses = {v['status'] for v in views}
    status = 'no_chat' if 'no_chat' in statuses else 'id_only' if 'id_only' in statuses else 'found'
    return finish({'ok': True, 'status': status, 'views': views, 'vtable_source': source})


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


def _failure(error, stage, message):
    """Failure payload for the stages that run before anything was scanned."""
    return {'ok': False, 'error': error, 'stage': stage, 'message': message, 'evidence': dict.fromkeys(EVIDENCE_KEYS, 0)}


def _open_wxwork_memory(pid):
    """Open and validate target WXWork.exe (32-bit WOW64). Returns (WinProcessMemory | None, err_payload | None)."""
    api = _load_winapi()
    c, wt, k32, psapi, _mbi_cls, mi_cls = api

    def fail(handle, error, stage, message):
        if handle:
            k32.CloseHandle(handle)
        return None, _failure(error, stage, message)

    hp = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, int(pid))
    if not hp:
        winerr = c.get_last_error()
        if winerr == ERROR_INVALID_PARAMETER:
            return fail(None, 'WECOM_NOT_FOUND', 'open', '目标进程不存在（PID=%d）' % pid)
        if winerr == ERROR_ACCESS_DENIED:
            return fail(None, 'CONTENT_UNAVAILABLE', 'open', '无权读取目标进程（PID=%d，winerr=%d）' % (pid, winerr))
        return fail(None, 'CONTENT_UNAVAILABLE', 'open', '打开目标进程失败（PID=%d，winerr=%d）' % (pid, winerr))

    # 1. Validate main executable is WXWork.exe
    img_buf = c.create_unicode_buffer(32768)
    img_len = wt.DWORD(len(img_buf))
    if not k32.QueryFullProcessImageNameW(hp, 0, img_buf, c.byref(img_len)):
        winerr = c.get_last_error()
        return fail(hp, 'CONTENT_UNAVAILABLE', 'open', '无法查询目标进程映像路径（PID=%d，winerr=%d）' % (pid, winerr))
    exe_name = os.path.basename(img_buf.value)
    if exe_name.lower() != 'wxwork.exe':
        return fail(hp, 'WECOM_NOT_FOUND', 'open',
                    '目标进程主模块不是 WXWork.exe（PID=%d，实际：%s）' % (pid, exe_name or '<empty>'))

    # 2. Validate 32-bit WOW64
    is_wow64 = wt.BOOL(0)
    if not k32.IsWow64Process(hp, c.byref(is_wow64)):
        winerr = c.get_last_error()
        return fail(hp, 'CONTENT_UNAVAILABLE', 'bitness', '无法查询目标进程位数（PID=%d，winerr=%d）' % (pid, winerr))
    if not is_wow64.value:
        return fail(hp, 'VERSION_UNSUPPORTED', 'bitness', '目标进程不是 32 位 WOW64 进程，当前仅支持 32 位企业微信客户端')

    # 3. Locate WXWork.exe module base & size
    cap = 1024
    arr = (wt.HMODULE * cap)()
    needed = wt.DWORD(0)
    if not psapi.EnumProcessModulesEx(hp, c.byref(arr), c.sizeof(arr), c.byref(needed), LIST_MODULES_32BIT):
        winerr = c.get_last_error()
        return fail(hp, 'CONTENT_UNAVAILABLE', 'open', '枚举目标进程 32 位模块失败（PID=%d，winerr=%d）' % (pid, winerr))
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
        return fail(hp, 'WECOM_NOT_FOUND', 'open', '未能定位目标进程中的 WXWork.exe 主模块（PID=%d）' % pid)

    return WinProcessMemory(hp, image_base, image_size, api), None


def _chat_windows(pid):
    """{hwnd: class} of the process's top-level chat windows (main window and standalone chats)."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL('user32', use_last_error=True)
    windows = {}

    def cb(hwnd, _lp):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid:
            cls = ctypes.create_unicode_buffer(128)
            user32.GetClassNameW(hwnd, cls, 128)
            if cls.value in WINDOW_CLASSES:
                windows[hwnd] = cls.value
        return True

    user32.EnumWindows(ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(cb), 0)
    return windows


def parse_args(argv):
    """Parse [--pid <posint>] [--self-vid <posint>] [--cache <path>]. Returns (pid, self_vid, cache_path) or None."""
    pid = self_vid = cache_path = None
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok not in ('--pid', '--self-vid', '--cache'):
            return None
        if i + 1 >= len(argv) or argv[i + 1] == '':
            return None
        val = argv[i + 1]
        if tok == '--pid':
            if pid is not None or not _POS_INT_RE.match(val) or int(val) > 0xFFFFFFFF:
                return None
            pid = int(val)
        elif tok == '--self-vid':
            if self_vid is not None or not _POS_INT_RE.match(val) or int(val) > 0x7FFFFFFFFFFFFFFF:
                return None
            self_vid = int(val)
        elif cache_path is not None:
            return None
        else:
            cache_path = val
        i += 2
    return (pid, self_vid, cache_path) if pid is not None else None


def cmd_chat_views(pid, self_vid=None, cache_path=None):
    if sys.platform != 'win32':
        return _failure('WINDOWS_REQUIRED', 'open', '聊天页读取仅支持 Windows 平台')
    mem, err = _open_wxwork_memory(pid)
    if err is not None:
        return err
    try:
        return probe_memory(mem, _chat_windows(pid), self_vid=self_vid, cache_path=cache_path)
    finally:
        mem.close()


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    parsed = parse_args(args)
    if parsed is None:
        emit(_failure('BAD_ARGS', 'args',
                      '用法：wecom_chat_views.py --pid <正整数> [--self-vid <正整数>] [--cache <路径>]'))
        return
    pid, self_vid, cache_path = parsed
    emit(cmd_chat_views(pid, self_vid=self_vid, cache_path=cache_path))


if __name__ == '__main__':
    try:
        main()
    except Exception as e:  # noqa: BLE001 — 协议兜底：任何未预期异常也按 JSON 协议输出（退出码 0）
        try:
            emit({'ok': False, 'error': 'INTERNAL_ERROR', 'stage': 'internal',
                  'message': '%s: %s' % (type(e).__name__, e)})
        except Exception:
            pass
