"""Compare only the live draft query binding when the WXWork process and statement layout match."""
import ctypes
import hashlib
import importlib.util
import json
import os
import re
import struct
import sys
from pathlib import Path

# ID-only subset of experiments/wecom-current-session-probe (32-bit WCDB).
DRAFT_SQL = b'select content from draft_table_1 where conversation_id = ?;\0'
MAGIC = struct.pack('<I', 0x2DF20DA3)
MAGIC_OFFSET = 20


def pointer(buf, offset):
    return struct.unpack_from('<I', buf, offset)[0]


def linked(read, statement, db):
    # Check every back pointer to exclude finalized statements left in the heap.
    for _ in range(65536):
        raw = read(statement + 4, 4)
        if not raw or len(raw) != 4:
            return False
        previous = pointer(raw, 0)
        if not previous:
            return read(db + 4, 4) == struct.pack('<I', statement)
        if read(previous + 8, 4) != struct.pack('<I', statement):
            return False
        statement = previous
    return False


def binding(read, address):
    raw = read(address, 192)
    if not raw or len(raw) != 192 or raw[MAGIC_OFFSET:MAGIC_OFFSET + 4] != MAGIC:
        return None
    db, params, sql = (pointer(raw, offset) for offset in (0, 96, 188))
    if not all(0x10000 <= p < 0xffff0000 for p in (db, params, sql)):
        return None
    if read(sql, len(DRAFT_SQL)) != DRAFT_SQL or not linked(read, address, db):
        return None
    param = read(params, 40)
    if not param or len(param) != 40 or pointer(param, 32) != db or param[8] & 31 != 2 or param[10] != 1:
        return None
    # MEM_Str is not terminated and its backing buffer can be reused for shorter IDs.
    length, text = pointer(param, 12), pointer(param, 16)
    if not 0 < length <= 128 or not 0x10000 <= text < 0xffff0000:
        return None
    value = read(text, length)
    if value and len(value) == length and re.fullmatch(rb'[A-Z]:[0-9A-Za-z_]{4,96}', value):
        return hashlib.sha256(value).hexdigest()


def locate(read, chunks):
    found = None
    for base, buf in chunks():
        pos = buf.find(MAGIC)
        while pos >= 0:
            address = base + pos - MAGIC_OFFSET
            if address % 4 == 0 and binding(read, address):
                if found is not None:
                    return None
                found = address
            pos = buf.find(MAGIC, pos + 1)
    return found


def check_session(read, chunks, path, identity, expected):
    try:
        hint = json.loads(path.read_text(encoding='ascii'))
    except (OSError, ValueError):
        hint = None
    if isinstance(hint, list) and hint[:-1] == list(identity) and type(hint[-1]) is int and 0x10000 <= hint[-1] < 0xffff0000:
        if binding(read, hint[-1]) == expected:
            return 'match:cache'
    # Older versions persisted positions even on a mismatch. Recheck without the hint.
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass
    address = locate(read, chunks)
    # Read the current binding again after scanning, never return the earlier sample.
    value = binding(read, address) if address else None
    if not value:
        return 'unknown'
    if value != expected:
        return 'mismatch:scan'
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps([*identity, address]), encoding='ascii')
    except OSError:
        pass  # A failed hint write does not invalidate a live reading.
    return 'match:scan'


def probe(pid, scope, expected):
    from ctypes import wintypes as wt
    spec = importlib.util.spec_from_file_location('wecom_localdb', Path(__file__).with_name('wecom_localdb.py'))
    localdb = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(localdb)
    kernel, mbi = localdb._winapi()
    handle = kernel.OpenProcess(localdb.PROCESS_QUERY_INFORMATION | localdb.PROCESS_VM_READ, False, pid)
    if not handle:
        return 'unknown'
    try:
        name = ctypes.create_unicode_buffer(32768)
        size, wow64 = wt.DWORD(len(name)), wt.BOOL()
        if not kernel.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(size)) or (
                Path(name.value).name.lower() != 'wxwork.exe' or
                not kernel.IsWow64Process(handle, ctypes.byref(wow64)) or not wow64.value):
            return 'unknown'
        times = [ctypes.c_ulonglong() for _ in range(4)]
        if not kernel.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
            return 'unknown'

        def read(address, length):
            return localdb._read_region(kernel, handle, address, length)

        def chunks():
            # Only committed, writable private heap regions. A DWORD cannot straddle aligned blocks.
            block = 4 * 1024 * 1024
            for base, length in localdb._readable_regions(kernel, mbi, handle, 1 << 32):
                if base >= 1 << 32:
                    break
                for offset in range(0, length, block):
                    data = read(base + offset, min(block, length - offset))
                    if data:
                        yield base + offset, data

        path = Path(os.environ['LOCALAPPDATA']) / 'AidWorkAgent' / 'wecom-cli' / 'session-location.json'
        return check_session(read, chunks, path, (pid, times[0].value, scope), expected)
    finally:
        kernel.CloseHandle(handle)


if __name__ == '__main__':
    try:
        result = probe(int(sys.argv[1]), sys.argv[2], sys.argv[3])
    except Exception:
        result = 'unknown'
    print(result)
