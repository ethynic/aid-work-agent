"""Unit tests for drivers/py/wecom_current_session.py (synthetic memory + subprocess protocol).

All IDs, vids, names and PIDs in this file are fictional.
"""
import json
import os
import struct
import subprocess
import sys
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))  # clients/wecom-cli
sys.path.insert(0, os.path.join(_ROOT, 'drivers', 'py'))

import wecom_current_session as drv  # noqa: E402

DRIVER = os.path.join(_ROOT, 'drivers', 'py', 'wecom_current_session.py')
BOOTSTRAP = os.path.join(_ROOT, 'drivers', 'py', 'python_bootstrap.py')

EVIDENCE_KEYS = {
    'vdbe_candidates',
    'vdbes',
    'draft_statements',
    'conversation_objects',
    'user_objects',
    'bytes_scanned',
    'elapsed_ms',
}


class SyntheticMemory:
    """In-memory fake implementing the minimal memory-source interface for probe_memory()."""

    def __init__(self, image_base=0x00400000, image_size=0x4000):
        self.image_base = image_base
        self.image_size = image_size
        self._regions = []  # list of (base, bytearray, region_type)
        self.add_region(image_base, image_size, drv.MEM_IMAGE)

    def add_region(self, base, size, region_type=drv.MEM_PRIVATE):
        buf = bytearray(size)
        self._regions.append((base, buf, region_type))
        return buf

    def write(self, addr, data):
        for base, buf, _rtype in self._regions:
            if base <= addr and addr + len(data) <= base + len(buf):
                off = addr - base
                buf[off:off + len(data)] = data
                return
        raise ValueError('address 0x%x (len=%d) not mapped' % (addr, len(data)))

    def write_u32(self, addr, value):
        self.write(addr, struct.pack('<I', value))

    def write_i64(self, addr, value):
        self.write(addr, struct.pack('<q', value))

    def regions(self):
        return [(base, len(buf), rtype) for base, buf, rtype in self._regions]

    def read(self, addr, size):
        if size <= 0:
            return None
        for base, buf, _rtype in self._regions:
            if base <= addr < base + len(buf):
                off = addr - base
                if off + size <= len(buf):
                    return bytes(buf[off:off + size])
                return None
        return None


class MemoryFixtureBuilder:
    """Helper that lays out MSVC x86 RTTI, sqlite3 connections, Vdbe statements and model objects."""

    def __init__(self, include_conv_rtti=True, include_user_rtti=True,
                 conv_rtti_base=0x00400200, user_rtti_base=0x00400800):
        self.mem = SyntheticMemory(image_base=0x00400000, image_size=0x4000)
        self.heap_base = 0x10000000
        self.mem.add_region(self.heap_base, 0x20000, drv.MEM_PRIVATE)
        self._heap_cur = self.heap_base + 0x100

        self.conv_vftable = None
        self.user_vftable = None
        if include_conv_rtti:
            self.conv_vftable = self._install_rtti(conv_rtti_base, drv.CONV_TYPE)
        if include_user_rtti:
            self.user_vftable = self._install_rtti(user_rtti_base, drv.USER_TYPE)

    def _install_rtti(self, base, type_name_bytes):
        # TypeDescriptor at base: vftable(4), spare(4), name(...)
        td = base
        self.mem.write(td + 8, type_name_bytes)
        # Decoy BaseClassDescriptor pointing to TD at +0 (must be ignored by COL+12 validation)
        bcd = base + 0x100
        self.mem.write_u32(bcd, td)
        # CompleteObjectLocator at base + 0x140: sig=0 @+0, offset=0 @+4, cdOffset=0 @+8, pTD @+12
        col = base + 0x140
        self.mem.write_u32(col + 0, 0)
        self.mem.write_u32(col + 4, 0)
        self.mem.write_u32(col + 8, 0)
        self.mem.write_u32(col + 12, td)
        # vftable metadata slot (vftable - 4) points to COL; vftable is L + 4
        meta_slot = base + 0x200
        self.mem.write_u32(meta_slot, col)
        vftable = meta_slot + 4
        self.mem.write_u32(vftable, 0x00403000)
        return vftable

    def alloc(self, size, align=16):
        if self._heap_cur % align:
            self._heap_cur += align - (self._heap_cur % align)
        addr = self._heap_cur
        self._heap_cur += size
        return addr

    def _u32(self, addr):
        raw = self.mem.read(addr, 4)
        return struct.unpack('<I', raw)[0]

    def write_std_string(self, addr, text_or_bytes, force_heap=False, corrupt_size=None, corrupt_cap=None, corrupt_ptr=None):
        raw = text_or_bytes.encode('utf-8') if isinstance(text_or_bytes, str) else text_or_bytes
        size = len(raw) if corrupt_size is None else corrupt_size
        if not force_heap and len(raw) <= 15 and corrupt_cap is None and corrupt_ptr is None:
            buf = bytearray(24)
            buf[:len(raw)] = raw
            struct.pack_into('<II', buf, 16, size, 15)
            self.mem.write(addr, bytes(buf))
            return
        cap = max(31, len(raw) + 1) if corrupt_cap is None else corrupt_cap
        if corrupt_ptr is None:
            heap_ptr = self.alloc(max(16, len(raw) + 1))
            if raw:
                self.mem.write(heap_ptr, raw)
        else:
            heap_ptr = corrupt_ptr
        buf = bytearray(24)
        struct.pack_into('<I', buf, 0, heap_ptr)
        struct.pack_into('<II', buf, 16, size, cap)
        self.mem.write(addr, bytes(buf))

    def add_connection(self):
        conn = self.alloc(0x40)
        self.mem.write_u32(conn + drv.SQLITE3_PVDBE_OFFSET, 0)
        return conn

    def add_statement(self, conn, sql_bytes=None, magic=drv.VDBE_MAGIC, bound_id=None,
                      bound_extra=b'', link=True, v_addr=None):
        """Create a Vdbe statement. Returns (v_addr, avar).

        bound_id may be str or bytes; bound_extra is appended to the binding buffer with no
        NUL in between, so only an exact-length read of Mem.n yields the true value.
        """
        if sql_bytes is None:
            sql_bytes = drv.DRAFT_SQL + b'\x00'
        sql_addr = self.alloc(len(sql_bytes) + 8)
        self.mem.write(sql_addr, sql_bytes)

        if v_addr is None:
            v_addr = self.alloc(drv.VDBE_READ_SIZE)
        self.mem.write_u32(v_addr + drv.VDBE_DB_OFFSET, conn)
        self.mem.write_u32(v_addr + drv.VDBE_MAGIC_OFFSET, magic)
        self.mem.write_u32(v_addr + drv.VDBE_ZSQL_OFFSET, sql_addr)

        avar = None
        if bound_id is not None:
            avar = self.alloc(drv.MEM_SIZE)
            raw = bound_id.encode('utf-8') if isinstance(bound_id, str) else bound_id
            buf_addr = self.alloc(len(raw) + len(bound_extra) + 8)
            self.mem.write(buf_addr, raw + bound_extra)
            membuf = bytearray(drv.MEM_SIZE)
            struct.pack_into('<H', membuf, drv.MEM_FLAGS_OFFSET, drv.MEM_STR_FLAGS)
            membuf[drv.MEM_ENC_OFFSET] = drv.MEM_ENC_UTF8
            struct.pack_into('<I', membuf, drv.MEM_N_OFFSET, len(raw))
            struct.pack_into('<I', membuf, drv.MEM_Z_OFFSET, buf_addr)
            struct.pack_into('<I', membuf, drv.MEM_DB_OFFSET, conn)
            self.mem.write(avar, bytes(membuf))
            self.mem.write_u32(v_addr + drv.VDBE_AVAR_OFFSET, avar)

        if link:
            self.link_statement(conn, v_addr)
        return v_addr, avar

    def link_statement(self, conn, v_addr):
        """Prepend v_addr to conn's statement list (db+4 head, pPrev/pNext kept consistent)."""
        head = self._u32(conn + drv.SQLITE3_PVDBE_OFFSET)
        self.mem.write_u32(v_addr + drv.VDBE_PNEXT_OFFSET, head)
        self.mem.write_u32(v_addr + drv.VDBE_PPREV_OFFSET, 0)
        if head:
            self.mem.write_u32(head + drv.VDBE_PPREV_OFFSET, v_addr)
        self.mem.write_u32(conn + drv.SQLITE3_PVDBE_OFFSET, v_addr)

    def unlink_statement(self, conn, v_addr):
        """Remove v_addr from the list the way sqlite3 does; its own pointers stay stale."""
        prev = self._u32(v_addr + drv.VDBE_PPREV_OFFSET)
        nxt = self._u32(v_addr + drv.VDBE_PNEXT_OFFSET)
        if prev:
            self.mem.write_u32(prev + drv.VDBE_PNEXT_OFFSET, nxt)
        else:
            self.mem.write_u32(conn + drv.SQLITE3_PVDBE_OFFSET, nxt)
        if nxt:
            self.mem.write_u32(nxt + drv.VDBE_PPREV_OFFSET, prev)

    def add_conversation(self, model_id, name='', force_heap_name=False, corrupt_name=None):
        obj = self.alloc(0x60)
        self.mem.write_u32(obj, self.conv_vftable)
        self.mem.write_u32(obj + 4, 1)
        self.mem.write_u32(obj + 8, 1)
        self.write_std_string(obj + drv.CONV_ID_OFFSET, model_id)
        if corrupt_name is not None:
            self.write_std_string(obj + drv.CONV_NAME_OFFSET, **corrupt_name)
        else:
            self.write_std_string(obj + drv.CONV_NAME_OFFSET, name, force_heap=force_heap_name)
        return obj

    def add_user(self, vid, name='', force_heap_name=False, corrupt_name=None):
        obj = self.alloc(0x40)
        self.mem.write_u32(obj, self.user_vftable)
        self.mem.write_u32(obj + 4, 1)
        self.mem.write_u32(obj + 8, 1)
        self.mem.write_i64(obj + drv.USER_VID_OFFSET, vid)
        if corrupt_name is not None:
            self.write_std_string(obj + drv.USER_NAME_OFFSET, **corrupt_name)
        else:
            self.write_std_string(obj + drv.USER_NAME_OFFSET, name, force_heap=force_heap_name)
        return obj


class ProbeMemoryTest(unittest.TestCase):
    def test_group_found_exact_id_and_exact_length_binding(self):
        fx = MemoryFixtureBuilder()
        # Binding buffer holds the ID followed by a longer garbage tail with no NUL:
        # a C-string read would yield a longer string that still matches the ID shape.
        conn = fx.add_connection()
        fx.add_statement(conn, bound_id='R:700000000000001', bound_extra=b'99999999999')
        # Duplicate Conversation copies with the same name must still resolve uniquely
        fx.add_conversation('R:700000000000001', '示例群A')
        fx.add_conversation('R:700000000000001', '示例群A')
        fx.add_conversation('R:999999999999999', '无关群')

        res = drv.probe_memory(fx.mem)
        self.assertTrue(res['ok'], res)
        self.assertEqual(res['status'], 'found')
        self.assertEqual(res['conversation_id'], 'R:700000000000001')
        self.assertEqual(res['kind'], 'group')
        self.assertNotIn('model_conversation_id', res)
        self.assertEqual(res['name'], '示例群A')
        self.assertEqual(res['name_source'], 'conversation')
        self.assertIsNone(res['name_reason'])
        self.assertIsNone(res['name_candidates'])
        self.assertIsNone(res['peer_vid'])
        self.assertIsNone(res['self_vid'])
        ev = res['evidence']
        self.assertEqual(set(ev), EVIDENCE_KEYS)
        self.assertEqual(ev['vdbe_candidates'], 1)
        self.assertEqual(ev['vdbes'], 1)
        self.assertEqual(ev['draft_statements'], 1)
        self.assertEqual(ev['conversation_objects'], 3)
        self.assertEqual(ev['user_objects'], 0)
        self.assertGreater(ev['bytes_scanned'], 0)
        self.assertIsInstance(ev['elapsed_ms'], int)

    def test_streaming_chunk_boundary_rtti_vtable_magic(self):
        """chunk_size=96: RTTI class names, the vftable value and the Vdbe magic each straddle a chunk cut."""
        fx = MemoryFixtureBuilder(include_conv_rtti=False, include_user_rtti=False)
        # RTTI: TD addresses 4-aligned, names placed so they cross 96-byte cuts
        # conv name at image+60 len 57 -> crosses cut 96; user name at image+624 len 49 -> crosses cut 672
        fx.conv_vftable = fx._install_rtti(0x00400000 + 52, drv.CONV_TYPE)
        fx.user_vftable = fx._install_rtti(0x00400000 + 616, drv.USER_TYPE)
        # Odd-based region (base % 4 == 2) so 4-aligned DWORDs can straddle the 96-byte cuts
        odd_base = 0x30000002
        fx.mem.add_region(odd_base, 0x800, drv.MEM_PRIVATE)
        # Vdbe magic at odd_base+94 (cut at odd_base+96), V = magic_addr - 20
        magic_addr = odd_base + 94
        v_addr = magic_addr - drv.VDBE_MAGIC_OFFSET
        # Conversation control block whose vftable slot straddles the cut at odd_base+384
        obj = odd_base + 382

        conn = fx.add_connection()
        fx.add_statement(conn, bound_id='R:700000000000002', v_addr=v_addr)
        fx.mem.write_u32(obj, fx.conv_vftable)
        fx.write_std_string(obj + drv.CONV_ID_OFFSET, 'R:700000000000002')
        fx.write_std_string(obj + drv.CONV_NAME_OFFSET, '边界群')

        res = drv.probe_memory(fx.mem, chunk_size=96)
        self.assertTrue(res['ok'], res)
        self.assertEqual(res['status'], 'found')
        self.assertEqual(res['conversation_id'], 'R:700000000000002')
        self.assertEqual(res['name'], '边界群')
        ev = res['evidence']
        self.assertEqual(ev['vdbe_candidates'], 1)
        self.assertEqual(ev['vdbes'], 1)
        self.assertEqual(ev['draft_statements'], 1)
        self.assertEqual(ev['conversation_objects'], 1)
        self.assertEqual(ev['user_objects'], 0)

    def test_single_chat_explicit_self_vid(self):
        fx = MemoryFixtureBuilder()
        conn = fx.add_connection()
        fx.add_statement(conn, bound_id='S:10000000000001_20000000000002')
        fx.add_conversation('S:10000000000001_20000000000002', '')
        fx.add_user(10000000000001, '联系人甲')
        fx.add_user(20000000000002, '本人')

        res = drv.probe_memory(fx.mem, self_vid=20000000000002)
        self.assertTrue(res['ok'])
        self.assertEqual(res['status'], 'found')
        self.assertEqual(res['kind'], 'single')
        self.assertEqual(res['name'], '联系人甲')
        self.assertEqual(res['name_source'], 'user')
        self.assertIsNone(res['name_reason'])
        self.assertEqual(res['peer_vid'], '10000000000001')
        self.assertEqual(res['self_vid'], '20000000000002')

    def test_single_chat_inferred_self_vid(self):
        fx = MemoryFixtureBuilder()
        conn = fx.add_connection()
        fx.add_statement(conn, bound_id='S:10000000000001_20000000000002')
        # Self vid appears in 3 distinct single chats, peers appear fewer times
        fx.add_conversation('S:10000000000001_20000000000002', '')
        fx.add_conversation('S:10000000000001_30000000000003', '')
        fx.add_conversation('S:10000000000001_30000000000003', '')  # duplicate must not skew counts
        fx.add_user(20000000000002, '联系人乙')

        res = drv.probe_memory(fx.mem)
        self.assertTrue(res['ok'])
        self.assertEqual(res['status'], 'found')
        self.assertEqual(res['name'], '联系人乙')
        self.assertEqual(res['name_source'], 'user')
        self.assertEqual(res['self_vid'], '10000000000001')
        self.assertEqual(res['peer_vid'], '20000000000002')

    def test_self_chat(self):
        fx = MemoryFixtureBuilder()
        conn = fx.add_connection()
        fx.add_statement(conn, bound_id='S:10000000000001_10000000000001')
        fx.add_conversation('S:10000000000001_10000000000001', '')
        fx.add_user(10000000000001, '我自己')

        res = drv.probe_memory(fx.mem)
        self.assertTrue(res['ok'])
        self.assertEqual(res['status'], 'found')
        self.assertEqual(res['kind'], 'single')
        self.assertEqual(res['name'], '我自己')
        self.assertEqual(res['self_vid'], '10000000000001')
        self.assertEqual(res['peer_vid'], '10000000000001')

    def test_other_prefix_exact_match(self):
        fx = MemoryFixtureBuilder()
        conn = fx.add_connection()
        fx.add_statement(conn, bound_id='O:100001_notify')
        fx.add_conversation('O:100001_notify', '审批通知')

        res = drv.probe_memory(fx.mem)
        self.assertTrue(res['ok'])
        self.assertEqual(res['status'], 'found')
        self.assertEqual(res['kind'], 'other')
        self.assertEqual(res['name'], '审批通知')
        self.assertEqual(res['name_source'], 'conversation')
        self.assertIsNone(res['name_candidates'])

    def test_id_only_model_not_loaded_group_and_single(self):
        # Group without any matching Conversation object
        fx_g = MemoryFixtureBuilder()
        conn_g = fx_g.add_connection()
        fx_g.add_statement(conn_g, bound_id='R:777777777777777')
        res_g = drv.probe_memory(fx_g.mem)
        self.assertTrue(res_g['ok'])
        self.assertEqual(res_g['status'], 'id_only')
        self.assertEqual(res_g['kind'], 'group')
        self.assertEqual(res_g['name_reason'], 'model_not_loaded')
        self.assertIsNone(res_g['name'])
        self.assertIsNone(res_g['name_source'])
        self.assertIsNone(res_g['name_candidates'])

        # Single chat whose peer has no User object
        fx_s = MemoryFixtureBuilder()
        conn_s = fx_s.add_connection()
        fx_s.add_statement(conn_s, bound_id='S:10001_20002')
        res_s = drv.probe_memory(fx_s.mem, self_vid=10001)
        self.assertTrue(res_s['ok'])
        self.assertEqual(res_s['status'], 'id_only')
        self.assertEqual(res_s['name_reason'], 'model_not_loaded')
        self.assertEqual(res_s['peer_vid'], '20002')
        self.assertEqual(res_s['self_vid'], '10001')

    def test_id_only_name_conflict_with_candidates(self):
        # Field-observed shape: several copies share one name, one copy differs
        fx = MemoryFixtureBuilder()
        conn = fx.add_connection()
        fx.add_statement(conn, bound_id='R:700000000000003')
        for _ in range(4):
            fx.add_conversation('R:700000000000003', '示例群A')
        fx.add_conversation('R:700000000000003', '示例群B')

        res = drv.probe_memory(fx.mem)
        self.assertTrue(res['ok'])
        self.assertEqual(res['status'], 'id_only')
        self.assertEqual(res['name_reason'], 'name_conflict')
        self.assertIsNone(res['name'])
        self.assertIsNone(res['name_source'])
        self.assertEqual(res['name_candidates'], ['示例群A', '示例群B'])

    def test_id_only_self_vid_unknown(self):
        fx = MemoryFixtureBuilder()
        conn = fx.add_connection()
        fx.add_statement(conn, bound_id='S:10001_20002')
        # Only one distinct single chat -> tie between the two operands
        fx.add_conversation('S:10001_20002', '')
        fx.add_user(10001, '甲')
        fx.add_user(20002, '乙')

        res = drv.probe_memory(fx.mem)
        self.assertTrue(res['ok'])
        self.assertEqual(res['status'], 'id_only')
        self.assertEqual(res['name_reason'], 'self_vid_unknown')
        self.assertIsNone(res['peer_vid'])
        self.assertIsNone(res['self_vid'])
        self.assertIsNone(res['name_candidates'])

    def test_id_only_no_user_name(self):
        fx = MemoryFixtureBuilder()
        conn = fx.add_connection()
        fx.add_statement(conn, bound_id='S:10001_20002')
        fx.add_user(20002, '')

        res = drv.probe_memory(fx.mem, self_vid=10001)
        self.assertTrue(res['ok'])
        self.assertEqual(res['status'], 'id_only')
        self.assertEqual(res['name_reason'], 'no_user_name')
        self.assertEqual(res['peer_vid'], '20002')
        self.assertIsNone(res['name'])

    def test_unlinked_old_statement_ignored(self):
        # Two draft statements with different IDs; the newer one was already finalized
        # (unlinked), so only the statement still reachable from db+4 counts.
        fx = MemoryFixtureBuilder()
        conn = fx.add_connection()
        v_old, _ = fx.add_statement(conn, bound_id='R:888888888888888')
        fx.add_statement(conn, bound_id='R:700000000000004')
        fx.unlink_statement(conn, v_old)
        fx.add_conversation('R:700000000000004', '存活群')

        res = drv.probe_memory(fx.mem)
        self.assertTrue(res['ok'], res)
        self.assertEqual(res['status'], 'found')
        self.assertEqual(res['conversation_id'], 'R:700000000000004')
        ev = res['evidence']
        self.assertEqual(ev['vdbe_candidates'], 2)
        self.assertEqual(ev['vdbes'], 2)
        self.assertEqual(ev['draft_statements'], 1)

        # If nothing remains linked, no binding value can be read
        fx2 = MemoryFixtureBuilder()
        conn2 = fx2.add_connection()
        v2, _ = fx2.add_statement(conn2, bound_id='R:700000000000005')
        fx2.unlink_statement(conn2, v2)
        res2 = drv.probe_memory(fx2.mem)
        self.assertFalse(res2['ok'])
        self.assertEqual(res2['error'], 'CONTENT_UNAVAILABLE')
        self.assertEqual(res2['stage'], 'draft_binding')
        self.assertIn('未读取到', res2['message'])
        self.assertEqual(res2['evidence']['vdbes'], 1)
        self.assertEqual(res2['evidence']['draft_statements'], 0)

    def test_magic_mismatch_vdbe_unsupported(self):
        # Magic value differs -> no candidates at all
        fx = MemoryFixtureBuilder()
        conn = fx.add_connection()
        fx.add_statement(conn, bound_id='R:700000000000006', magic=0x11111111)
        res = drv.probe_memory(fx.mem)
        self.assertFalse(res['ok'])
        self.assertEqual(res['error'], 'VERSION_UNSUPPORTED')
        self.assertEqual(res['stage'], 'vdbe')
        self.assertEqual(res['evidence']['vdbe_candidates'], 0)
        self.assertEqual(res['evidence']['vdbes'], 0)

        # Magic hit but structurally invalid (db not a user-mode pointer)
        fx2 = MemoryFixtureBuilder()
        conn2 = fx2.add_connection()
        v2, _ = fx2.add_statement(conn2, bound_id='R:700000000000007')
        fx2.mem.write_u32(v2 + drv.VDBE_DB_OFFSET, 0)
        res2 = drv.probe_memory(fx2.mem)
        self.assertFalse(res2['ok'])
        self.assertEqual(res2['error'], 'VERSION_UNSUPPORTED')
        self.assertEqual(res2['stage'], 'vdbe')
        self.assertEqual(res2['evidence']['vdbe_candidates'], 1)
        self.assertEqual(res2['evidence']['vdbes'], 0)

    def test_no_draft_statement(self):
        # Structurally valid statements exist, but none carries the draft SQL
        fx = MemoryFixtureBuilder()
        conn = fx.add_connection()
        fx.add_statement(conn, sql_bytes=b'select 1;\x00', bound_id='R:700000000000008')
        res = drv.probe_memory(fx.mem)
        self.assertFalse(res['ok'])
        self.assertEqual(res['error'], 'CONTENT_UNAVAILABLE')
        self.assertEqual(res['stage'], 'draft_binding')
        self.assertIn('未读取到', res['message'])
        self.assertEqual(res['evidence']['vdbes'], 1)
        self.assertEqual(res['evidence']['draft_statements'], 0)

    def test_binding_not_session_id(self):
        fx = MemoryFixtureBuilder()
        conn = fx.add_connection()
        fx.add_statement(conn, bound_id='hello_world')
        res = drv.probe_memory(fx.mem)
        self.assertFalse(res['ok'])
        self.assertEqual(res['error'], 'CONTENT_UNAVAILABLE')
        self.assertEqual(res['stage'], 'draft_binding')
        self.assertEqual(res['evidence']['draft_statements'], 1)

    def test_two_drafts_different_ids_conflict(self):
        fx = MemoryFixtureBuilder()
        conn = fx.add_connection()
        fx.add_statement(conn, bound_id='R:700000000000009')
        fx.add_statement(conn, bound_id='R:700000000000010')
        res = drv.probe_memory(fx.mem)
        self.assertFalse(res['ok'])
        self.assertEqual(res['error'], 'CONTENT_UNAVAILABLE')
        self.assertEqual(res['stage'], 'draft_binding')
        self.assertIn('检测到 2 个', res['message'])

    def test_corrupted_std_strings_ignored(self):
        fx = MemoryFixtureBuilder()
        conn = fx.add_connection()
        fx.add_statement(conn, bound_id='R:555555555555599')
        # 1. size > cap -> ignored
        fx.add_conversation('R:555555555555599', corrupt_name={'text_or_bytes': b'bad', 'corrupt_size': 20, 'corrupt_cap': 15})
        # 2. invalid UTF-8 inline -> ignored
        fx.add_conversation('R:555555555555599', corrupt_name={'text_or_bytes': b'\xff\xfe\xfd'})
        # 3. invalid UTF-8 heap -> ignored
        fx.add_conversation('R:555555555555599', corrupt_name={'text_or_bytes': b'\x80' * 20, 'force_heap': True})
        # 4. cap > 65536 -> ignored
        fx.add_conversation('R:555555555555599', corrupt_name={'text_or_bytes': b'ok', 'corrupt_cap': 70000, 'force_heap': True})
        # 5. valid instance -> still resolves cleanly
        fx.add_conversation('R:555555555555599', '有效群名')

        res = drv.probe_memory(fx.mem)
        self.assertTrue(res['ok'])
        self.assertEqual(res['status'], 'found')
        self.assertEqual(res['name'], '有效群名')

    def test_rtti_missing(self):
        fx_no_conv = MemoryFixtureBuilder(include_conv_rtti=False, include_user_rtti=True)
        res1 = drv.probe_memory(fx_no_conv.mem)
        self.assertFalse(res1['ok'])
        self.assertEqual(res1['error'], 'VERSION_UNSUPPORTED')
        self.assertEqual(res1['stage'], 'rtti')
        self.assertEqual(set(res1['evidence']), EVIDENCE_KEYS)

        fx_no_user = MemoryFixtureBuilder(include_conv_rtti=True, include_user_rtti=False)
        res2 = drv.probe_memory(fx_no_user.mem)
        self.assertFalse(res2['ok'])
        self.assertEqual(res2['error'], 'VERSION_UNSUPPORTED')
        self.assertEqual(res2['stage'], 'rtti')


class ParseArgsTest(unittest.TestCase):
    def test_valid_and_invalid_args(self):
        self.assertEqual(drv.parse_args(['--pid', '1234']), (1234, None))
        self.assertEqual(drv.parse_args(['--pid', '1234', '--self-vid', '10000000000001']), (1234, 10000000000001))
        for bad in [
            [],
            ['--pid'],
            ['--pid', '0'],
            ['--pid', '-1'],
            ['--pid', 'abc'],
            ['--pid', '１２３'],
            ['--pid', '123', '--pid', '456'],
            ['--pid', '123', '--self-vid'],
            ['--pid', '123', '--self-vid', '0'],
            ['--pid', '123', '--unknown', '1'],
            ['123'],
        ]:
            self.assertIsNone(drv.parse_args(bad), 'expected None for %r' % (bad,))


class SubprocessProtocolTest(unittest.TestCase):
    def _run(self, args, use_bootstrap=False):
        cmd = [sys.executable, '-I', '-B']
        if use_bootstrap:
            cmd.append(BOOTSTRAP)
        cmd.append(DRIVER)
        cmd.extend(args)
        proc = subprocess.run(cmd, input=b'', capture_output=True, timeout=30)
        out = proc.stdout.decode('utf-8', 'replace')
        lines = [ln for ln in out.splitlines() if ln.startswith('LOCALDB_JSON: ')]
        self.assertTrue(lines, 'missing LOCALDB_JSON line; stdout=%r stderr=%r' % (out[-300:], proc.stderr[-300:]))
        self.assertEqual(proc.returncode, 0)
        return json.loads(lines[-1][len('LOCALDB_JSON: '):])

    def test_bad_args_protocol_and_exit_zero(self):
        payload = self._run(['--pid', 'abc'], use_bootstrap=True)
        self.assertFalse(payload['ok'])
        self.assertEqual(payload['error'], 'BAD_ARGS')
        self.assertEqual(payload['stage'], 'args')
        self.assertEqual(set(payload['evidence']), EVIDENCE_KEYS)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows-only process validation')
    def test_non_wxwork_process_rejected(self):
        # Current Python interpreter is not WXWork.exe -> must be rejected at stage open
        payload = self._run(['--pid', str(os.getpid())])
        self.assertFalse(payload['ok'])
        self.assertEqual(payload['error'], 'WECOM_NOT_FOUND')
        self.assertEqual(payload['stage'], 'open')

    @unittest.skipUnless(sys.platform == 'win32', 'Windows-only process validation')
    def test_nonexistent_pid_rejected(self):
        payload = self._run(['--pid', '4294967292'])
        self.assertFalse(payload['ok'])
        self.assertEqual(payload['error'], 'WECOM_NOT_FOUND')
        self.assertEqual(payload['stage'], 'open')


if __name__ == '__main__':
    unittest.main()
