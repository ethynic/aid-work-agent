"""Unit tests for drivers/py/wecom_chat_views.py (synthetic memory + subprocess protocol).

All IDs, vids, names, window handles and PIDs in this file are fictional.
"""
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))  # clients/experiments/wecom-current-session-probe
sys.path.insert(0, os.path.join(_ROOT, 'drivers', 'py'))

import wecom_chat_views as drv  # noqa: E402

DRIVER = os.path.join(_ROOT, 'drivers', 'py', 'wecom_chat_views.py')
MAIN_HWND = 0x01620001
SUB_HWND = 0x0CCF00002
WINDOWS = {MAIN_HWND: 'WeWorkWindow', SUB_HWND: 'WwStandaloneConversationWnd'}
EVIDENCE_KEYS = {'anchors', 'conversation_objects', 'user_objects', 'bytes_scanned', 'retries', 'elapsed_ms'}
CONV_NAME_OFFSET = 0x28  # layout of the synthetic Conversation control block (not read by the driver)
VIEW_KEYS = {
    'hwnd', 'hwnd_class', 'page_visible', 'status', 'conversation_id', 'kind', 'name', 'name_source',
    'name_reason', 'name_candidates', 'peer_vid', 'self_vid',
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

    def drop_regions(self, region_type):
        self._regions = [r for r in self._regions if r[2] != region_type]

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


class Fixture:
    """Lays out MSVC x86 RTTI for the four classes, then InstantMessaging / IMChatManager / model objects."""

    def __init__(self):
        self.mem = SyntheticMemory()
        self.heap_base = 0x10000000
        self.mem.add_region(self.heap_base, 0x20000, drv.MEM_PRIVATE)
        self._cur = self.heap_base + 0x100
        self.vftable = {key: self._install_rtti(0x00400200 + i * 0x400, type_name)
                        for i, (key, type_name) in enumerate(drv.CLASS_TYPES.items())}

    def _install_rtti(self, base, type_name_bytes):
        # TypeDescriptor at base: vftable(4), spare(4), name(...)
        td = base
        self.mem.write(td + 8, type_name_bytes)
        # Decoy BaseClassDescriptor pointing to TD at +0 (must be ignored by COL+12 validation)
        bcd = base + 0x100
        self.mem.write_u32(bcd, td)
        # CompleteObjectLocator at base + 0x140: sig=0 @+0, this-offset=0 @+4, cdOffset=0 @+8, pTD @+12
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

    def add_secondary_vftable(self, key, this_offset):
        """A second vftable of the same class for a non-primary base (this-offset != 0)."""
        base = self.vftable[key] - 4 - 0x200
        col = base + 0x280
        self.mem.write_u32(col + 0, 0)
        self.mem.write_u32(col + 4, this_offset)
        self.mem.write_u32(col + 8, 0)
        self.mem.write_u32(col + 12, base)
        self.mem.write_u32(base + 0x2c0, col)
        vftable = base + 0x2c4
        self.mem.write_u32(vftable, 0x00403100)
        return vftable

    def alloc(self, size, align=16):
        if self._cur % align:
            self._cur += align - (self._cur % align)
        addr = self._cur
        self._cur += size
        return addr

    def write_std_string(self, addr, text_or_bytes):
        raw = text_or_bytes.encode('utf-8') if isinstance(text_or_bytes, str) else text_or_bytes
        buf = bytearray(24)
        if len(raw) <= 15:
            buf[:len(raw)] = raw
            struct.pack_into('<II', buf, 16, len(raw), 15)
        else:
            heap_ptr = self.alloc(len(raw) + 1)
            self.mem.write(heap_ptr, raw)
            struct.pack_into('<I', buf, 0, heap_ptr)
            struct.pack_into('<II', buf, 16, len(raw), len(raw))
        self.mem.write(addr, bytes(buf))

    def add_conversation(self, model_id, name=''):
        cb = self.alloc(0x60)
        self.mem.write_u32(cb, self.vftable['conv'])
        self.mem.write_u32(cb + 4, 1)
        self.mem.write_u32(cb + 8, 1)
        self.write_std_string(cb + drv.CONV_ID_OFFSET, model_id)
        self.write_std_string(cb + CONV_NAME_OFFSET, name)  # name sits after the id in the real layout
        return cb

    def add_user(self, vid, name=''):
        obj = self.alloc(0x40)
        self.mem.write_u32(obj, self.vftable['user'])
        self.mem.write_u32(obj + 4, 1)
        self.mem.write_u32(obj + 8, 1)
        self.mem.write_i64(obj + drv.USER_VID_OFFSET, vid)
        self.write_std_string(obj + drv.USER_NAME_OFFSET, name)
        return obj

    def add_manager(self, conv_cb):
        mgr = self.alloc(0x100)
        self.mem.write_u32(mgr, self.vftable['mgr'])
        self.mem.write_u32(mgr + 8, conv_cb)
        return mgr

    def add_anchor(self, hwnd, mgr=0, flag=1):
        """One InstantMessaging object whose structural members sit at the offsets observed in WeCom."""
        anchor = self.alloc(0x900)
        self.mem.write_u32(anchor, self.vftable['im'])
        self.mem.write_u32(anchor + 0x5a0, hwnd)
        self.mem.write_u32(anchor + 0x850, mgr)
        self.mem.write(anchor + drv.PAGE_FLAG_OFFSET, bytes([flag]))
        return anchor

    def set_manager(self, anchor, mgr):
        self.mem.write_u32(anchor + 0x850, mgr)


def run(fx, **kwargs):
    kwargs.setdefault('retry_budget_s', 0)
    return drv.probe_memory(fx.mem, WINDOWS, **kwargs)


class ChatViewsTest(unittest.TestCase):
    def test_two_windows_report_their_own_conversations(self):
        fx = Fixture()
        group_a = fx.add_conversation('R:700000000000001', '示例群A')
        group_b = fx.add_conversation('R:700000000000002', '示例群B')
        fx.add_anchor(MAIN_HWND, fx.add_manager(group_a))
        fx.add_anchor(SUB_HWND, fx.add_manager(group_b), flag=0)

        res = run(fx)

        self.assertTrue(res['ok'], res)
        self.assertEqual(res['status'], 'found')
        self.assertEqual(res['vtable_source'], 'rtti')
        self.assertEqual([v['hwnd'] for v in res['views']], [MAIN_HWND, SUB_HWND])  # ascending hwnd
        main, sub = res['views'][0], res['views'][1]
        for view in (main, sub):
            self.assertEqual(set(view), VIEW_KEYS)
            self.assertEqual(view['status'], 'found')
        self.assertEqual((main['hwnd_class'], main['page_visible']), ('WeWorkWindow', 1))
        self.assertEqual((main['conversation_id'], main['kind']), ('R:700000000000001', 'group'))
        self.assertEqual((main['name'], main['name_source']), ('示例群A', 'conversation'))
        self.assertEqual((sub['hwnd_class'], sub['page_visible']), ('WwStandaloneConversationWnd', 0))
        self.assertEqual((sub['conversation_id'], sub['name']), ('R:700000000000002', '示例群B'))
        ev = res['evidence']
        self.assertEqual(set(ev), EVIDENCE_KEYS)
        self.assertEqual((ev['anchors'], ev['conversation_objects'], ev['user_objects'], ev['retries']),
                         (2, 2, 0, 0))
        self.assertGreater(ev['bytes_scanned'], 0)
        self.assertIsInstance(ev['elapsed_ms'], int)

    def test_single_chat_name_from_user_with_inferred_self_vid(self):
        fx = Fixture()
        conv = fx.add_conversation('S:10000000000001_20000000000002')
        fx.add_user(10000000000001, '本人')
        fx.add_user(20000000000002, '联系人甲')
        # A second single chat makes the account's own vid the most frequent operand
        fx.add_conversation('S:10000000000001_30000000000003')
        fx.add_anchor(MAIN_HWND, fx.add_manager(conv))

        res = run(fx)

        self.assertTrue(res['ok'], res)
        self.assertEqual(res['status'], 'found')
        view = res['views'][0]
        self.assertEqual((view['kind'], view['name'], view['name_source']), ('single', '联系人甲', 'user'))
        self.assertEqual((view['peer_vid'], view['self_vid']), ('20000000000002', '10000000000001'))
        self.assertIsNone(view['name_reason'])
        self.assertEqual(res['evidence']['user_objects'], 2)

    def test_single_chat_name_with_explicit_self_vid(self):
        fx = Fixture()
        conv = fx.add_conversation('S:10000000000001_20000000000002')
        fx.add_user(10000000000001, '联系人甲')
        fx.add_user(20000000000002, '本人')
        fx.add_anchor(MAIN_HWND, fx.add_manager(conv))

        res = run(fx, self_vid=20000000000002)

        self.assertTrue(res['ok'], res)
        view = res['views'][0]
        self.assertEqual((view['name'], view['name_source']), ('联系人甲', 'user'))
        self.assertEqual((view['peer_vid'], view['self_vid']), ('10000000000001', '20000000000002'))

    def test_self_chat_resolves_to_own_name(self):
        fx = Fixture()
        conv = fx.add_conversation('S:10000000000001_10000000000001')
        fx.add_user(10000000000001, '我自己')
        fx.add_anchor(MAIN_HWND, fx.add_manager(conv))

        res = run(fx)

        self.assertTrue(res['ok'], res)
        view = res['views'][0]
        self.assertEqual((view['status'], view['name'], view['name_source']), ('found', '我自己', 'user'))
        self.assertEqual((view['peer_vid'], view['self_vid']), ('10000000000001', '10000000000001'))

    def test_id_only_reasons(self):
        # Group without a name on the held object
        fx_g = Fixture()
        fx_g.add_anchor(MAIN_HWND, fx_g.add_manager(fx_g.add_conversation('R:700000000000003')))
        res_g = run(fx_g)
        self.assertTrue(res_g['ok'], res_g)
        self.assertEqual(res_g['status'], 'id_only')
        view = res_g['views'][0]
        self.assertEqual((view['status'], view['conversation_id']), ('id_only', 'R:700000000000003'))
        self.assertIsNone(view['name'])
        self.assertEqual(view['name_reason'], 'model_not_loaded')

        # Single chat whose peer has no User object
        fx_s = Fixture()
        fx_s.add_anchor(MAIN_HWND, fx_s.add_manager(fx_s.add_conversation('S:10001_20002')))
        res_s = run(fx_s, self_vid=10001)
        view = res_s['views'][0]
        self.assertEqual((res_s['status'], view['name_reason'], view['peer_vid']),
                         ('id_only', 'model_not_loaded', '20002'))

        # Only one single chat and no explicit self vid: the two operands tie
        fx_t = Fixture()
        fx_t.add_anchor(MAIN_HWND, fx_t.add_manager(fx_t.add_conversation('S:10001_20002')))
        fx_t.add_user(10001, '甲')
        fx_t.add_user(20002, '乙')
        res_t = run(fx_t)
        view = res_t['views'][0]
        self.assertEqual((view['status'], view['name_reason']), ('id_only', 'self_vid_unknown'))
        self.assertIsNone(view['peer_vid'])

        # Peer User object carries an empty name
        fx_n = Fixture()
        fx_n.add_anchor(MAIN_HWND, fx_n.add_manager(fx_n.add_conversation('S:10001_20002')))
        fx_n.add_user(20002, '')
        res_n = run(fx_n, self_vid=10001)
        self.assertEqual(res_n['views'][0]['name_reason'], 'no_user_name')

        # Two peer User objects disagree on the name
        fx_c = Fixture()
        fx_c.add_anchor(MAIN_HWND, fx_c.add_manager(fx_c.add_conversation('S:10001_20002')))
        fx_c.add_user(20002, '备注乙')
        fx_c.add_user(20002, '联系人乙')
        res_c = run(fx_c, self_vid=10001)
        view = res_c['views'][0]
        self.assertEqual((view['status'], view['name_reason']), ('id_only', 'name_conflict'))
        self.assertEqual(view['name_candidates'], ['备注乙', '联系人乙'])

    def test_other_prefix_uses_conversation_name(self):
        fx = Fixture()
        fx.add_anchor(MAIN_HWND, fx.add_manager(fx.add_conversation('Y:10151', '微信客服')))
        res = run(fx)
        view = res['views'][0]
        self.assertEqual((view['kind'], view['name'], view['name_source']), ('other', '微信客服', 'conversation'))

    def test_no_chat_is_retried_until_the_manager_appears(self):
        fx = Fixture()
        conv = fx.add_conversation('R:700000000000004', '示例群C')
        anchor = fx.add_anchor(MAIN_HWND)
        calls = []

        def sleep_fn(seconds):
            calls.append(seconds)
            fx.set_manager(anchor, fx.add_manager(conv))  # the page attaches its chat manager 20 ms later

        res = run(fx, retry_budget_s=0.5, sleep_fn=sleep_fn)

        self.assertTrue(res['ok'], res)
        self.assertEqual(res['status'], 'found')
        self.assertEqual((res['views'][0]['conversation_id'], res['evidence']['retries']), ('R:700000000000004', 1))
        self.assertEqual(calls, [drv.RETRY_INTERVAL_S])

    def test_no_chat_reported_when_the_budget_runs_out(self):
        fx = Fixture()
        fx.add_anchor(MAIN_HWND)
        sleeps = []
        # The fake clock advances 100 ms per sleep, so a 500 ms budget allows exactly five retries
        res = run(fx, retry_budget_s=0.5, sleep_fn=sleeps.append, clock=lambda: 0.1 * len(sleeps))

        self.assertTrue(res['ok'], res)
        self.assertEqual(res['status'], 'no_chat')
        view = res['views'][0]
        self.assertEqual((view['status'], view['conversation_id'], view['name']), ('no_chat', None, None))
        self.assertEqual(res['evidence']['retries'], 5)
        self.assertEqual(sleeps, [drv.RETRY_INTERVAL_S] * 5)

    def test_manager_without_conversation_is_no_chat(self):
        fx = Fixture()
        fx.add_anchor(MAIN_HWND, fx.add_manager(0))
        res = run(fx)
        self.assertEqual((res['status'], res['views'][0]['status']), ('no_chat', 'no_chat'))

    def test_page_visible_only_accepts_zero_or_one(self):
        for flag, expected in ((0, 0), (1, 1), (2, None), (255, None)):
            fx = Fixture()
            fx.add_anchor(MAIN_HWND, fx.add_manager(fx.add_conversation('R:700000000000005', '示例群D')), flag=flag)
            self.assertEqual(run(fx)['views'][0]['page_visible'], expected, 'flag=%d' % flag)

    def test_layout_unrecognized_when_a_step_is_ambiguous(self):
        def layout_error(fx, needle):
            res = run(fx)
            self.assertFalse(res['ok'], res)
            self.assertEqual((res['error'], res['stage']), ('VERSION_UNSUPPORTED', 'layout'))
            self.assertIn(needle, res['message'])
            self.assertEqual(set(res['evidence']), EVIDENCE_KEYS)

        # Two host-window handles inside one InstantMessaging object
        fx = Fixture()
        anchor = fx.add_anchor(MAIN_HWND, fx.add_manager(fx.add_conversation('R:700000000000006', '示例群E')))
        fx.mem.write_u32(anchor + 0x100, SUB_HWND)
        layout_error(fx, 'host window')

        # Two chat managers
        fx = Fixture()
        anchor = fx.add_anchor(MAIN_HWND, fx.add_manager(fx.add_conversation('R:700000000000007', '示例群F')))
        fx.mem.write_u32(anchor + 0x200, fx.add_manager(fx.add_conversation('R:700000000000008', '示例群G')))
        layout_error(fx, 'chat manager')

        # Two conversation pointers inside the chat manager
        fx = Fixture()
        mgr = fx.add_manager(fx.add_conversation('R:700000000000009', '示例群H'))
        fx.mem.write_u32(mgr + 0x40, fx.add_conversation('R:700000000000010', '示例群I'))
        fx.add_anchor(MAIN_HWND, mgr)
        layout_error(fx, 'conversation')

        # The name looks like a model id, so two id-like strings sit in the control block
        fx = Fixture()
        fx.add_anchor(MAIN_HWND, fx.add_manager(fx.add_conversation('R:700000000000011', 'R:700000000000012')))
        layout_error(fx, 'conversation id')

    def test_window_of_unknown_class_is_not_a_chat_page_host(self):
        fx = Fixture()
        fx.add_anchor(0x11110001, fx.add_manager(fx.add_conversation('R:700000000000013', '示例群J')))
        res = run(fx)
        self.assertFalse(res['ok'], res)
        self.assertEqual((res['error'], res['stage']), ('VERSION_UNSUPPORTED', 'layout'))

    def test_anchor_that_dies_while_reading_is_skipped(self):
        fx = Fixture()
        fx.add_anchor(SUB_HWND, fx.add_manager(fx.add_conversation('R:700000000000014', '示例群K')))
        dead = fx.add_anchor(MAIN_HWND, fx.add_manager(fx.add_conversation('R:700000000000015', '示例群L')))
        read = fx.mem.read
        freed = []

        def read_then_free(addr, size):
            data = read(addr, size)
            if not freed and addr <= dead < addr + size:
                freed.append(addr)
                fx.mem.write_u32(dead, 0)  # the scan still saw it; it is gone before the view is read
            return data

        fx.mem.read = read_then_free
        res = run(fx)

        self.assertEqual(len(freed), 1)

        self.assertTrue(res['ok'], res)
        self.assertEqual([v['hwnd'] for v in res['views']], [SUB_HWND])
        self.assertEqual(res['evidence']['anchors'], 2)

    def test_anchor_outside_private_memory_is_not_found(self):
        fx = Fixture()
        base = 0x20000000
        fx.mem.add_region(base, 0x2000, drv.MEM_MAPPED)
        fx._cur = base + 0x10
        fx.add_anchor(MAIN_HWND, fx.add_manager(fx.add_conversation('R:700000000000016', '示例群M')))
        res = run(fx)
        self.assertFalse(res['ok'], res)
        self.assertEqual((res['error'], res['stage']), ('CONTENT_UNAVAILABLE', 'anchor'))
        self.assertEqual(res['message'], drv.NO_CHAT_PAGE_MESSAGE)

    def test_rtti_class_missing(self):
        for key in drv.CLASS_TYPES:
            fx = Fixture()
            td = fx.vftable[key] - 4 - 0x200  # TypeDescriptor of this class (see Fixture._install_rtti)
            fx.mem.write(td + 8, b'\x00' * 64)  # class name gone: not WeCom or an unsupported build
            res = run(fx)
            self.assertFalse(res['ok'], (key, res))
            self.assertEqual((res['error'], res['stage']), ('VERSION_UNSUPPORTED', 'rtti'), key)
            self.assertEqual(set(res['evidence']), EVIDENCE_KEYS)

    def test_vtable_scan_across_chunk_boundaries(self):
        """chunk_size=96 with an odd-based region: the anchor's vftable dword straddles a chunk cut."""
        fx = Fixture()
        mgr = fx.add_manager(fx.add_conversation('R:700000000000017', '边界群'))
        odd_base = 0x30000002
        fx.mem.add_region(odd_base, 0x1000, drv.MEM_PRIVATE)
        fx._cur = odd_base + 94
        fx.add_anchor(MAIN_HWND, mgr)
        res = run(fx, chunk_size=96)
        self.assertTrue(res['ok'], res)
        self.assertEqual((res['status'], res['views'][0]['name']), ('found', '边界群'))

    def test_members_on_the_last_dword_of_each_scan_window_are_seen(self):
        fx = Fixture()
        conv = fx.add_conversation('R:700000000000019', '示例群O')
        mgr = fx.add_manager(conv)
        anchor = fx.add_anchor(MAIN_HWND, mgr)
        anchor_end = anchor + drv.ANCHOR_SCAN_SIZE - 4
        # window handle, manager and conversation each sit on the last dword of their scan window
        fx.mem.write_u32(anchor + 0x5a0, 0)
        fx.mem.write_u32(anchor_end, MAIN_HWND)
        fx.mem.write_u32(anchor + 0x850, 0)
        fx.mem.write_u32(anchor_end - 4, mgr)
        fx.mem.write_u32(mgr + 8, 0)
        fx.mem.write_u32(mgr + drv.MANAGER_SCAN_SIZE - 4, conv)
        res = run(fx)
        self.assertTrue(res['ok'], res)
        self.assertEqual((res['views'][0]['hwnd'], res['views'][0]['name']), (MAIN_HWND, '示例群O'))

        # a duplicate on the last dword must still fail the "exactly one candidate" check
        fx.mem.write_u32(anchor_end - 4, 0)
        fx.mem.write_u32(anchor + 0x850, mgr)
        fx.mem.write_u32(anchor + 0x5a0, MAIN_HWND)
        fx.mem.write_u32(anchor_end, SUB_HWND)
        res = run(fx)
        self.assertEqual((res['ok'], res['error'], res['stage']), (False, 'VERSION_UNSUPPORTED', 'layout'))


class VtableCacheTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, 'vtables.json')

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    @staticmethod
    def build():
        fx = Fixture()
        fx.add_anchor(MAIN_HWND, fx.add_manager(fx.add_conversation('R:700000000000018', '示例群N')))
        return fx

    def test_cache_hit_skips_the_rtti_scan(self):
        fx = self.build()
        first = run(fx, cache_path=self.path)
        self.assertEqual(first['vtable_source'], 'rtti')
        with open(self.path, encoding='utf-8') as f:
            saved = json.load(f)
        self.assertEqual(saved['image_base'], fx.mem.image_base)
        self.assertEqual(set(saved['vtables']), set(drv.CLASS_TYPES))
        self.assertEqual(sorted(saved['vtables']['im']), [fx.vftable['im']])

        read = fx.mem.read
        image_reads = []
        fx.mem.read = lambda addr, size: (
            image_reads.append(size) if (addr, size) == (fx.mem.image_base, fx.mem.image_size) else None,
            read(addr, size))[1]
        second = run(fx, cache_path=self.path)
        self.assertTrue(second['ok'], second)
        self.assertEqual((second['vtable_source'], second['views'][0]['name']), ('cache', '示例群N'))
        self.assertEqual(image_reads, [], 'a cache hit must not read the whole image again')

    def test_stale_cache_is_discarded_and_rewritten(self):
        fx = self.build()
        with open(self.path, 'w', encoding='utf-8') as f:
            json.dump({'image_base': fx.mem.image_base, 'vtables': {
                'conv': [fx.vftable['conv']], 'user': [fx.vftable['user']], 'mgr': [fx.vftable['mgr']],
                'im': ['0x00dead04']}}, f)  # the InstantMessaging vftable moved after an update
        res = run(fx, cache_path=self.path)
        self.assertEqual((res['vtable_source'], res['views'][0]['conversation_id']), ('rtti', 'R:700000000000018'))
        with open(self.path, encoding='utf-8') as f:
            self.assertEqual(json.load(f)['vtables']['im'], [fx.vftable['im']])

    def test_cache_of_another_image_base_is_ignored(self):
        fx = self.build()
        with open(self.path, 'w', encoding='utf-8') as f:
            json.dump({'image_base': fx.mem.image_base + 0x10000, 'vtables': {'im': [fx.vftable['im']]}}, f)
        res = run(fx, cache_path=self.path)
        self.assertEqual((res['vtable_source'], res['status']), ('rtti', 'found'))

    def test_cache_pointing_at_a_secondary_vftable_is_discarded(self):
        # After an update the old address may fall on another vftable of the same class; only the
        # complete-object vftable (this-offset 0) may be reused, exactly as the cold path requires
        fx = self.build()
        secondary = fx.add_secondary_vftable('im', this_offset=1148)
        with open(self.path, 'w', encoding='utf-8') as f:
            json.dump({'image_base': fx.mem.image_base, 'vtables': {
                'conv': [fx.vftable['conv']], 'user': [fx.vftable['user']], 'mgr': [fx.vftable['mgr']],
                'im': [secondary]}}, f)
        res = run(fx, cache_path=self.path)
        self.assertEqual((res['vtable_source'], res['status']), ('rtti', 'found'))
        with open(self.path, encoding='utf-8') as f:
            self.assertEqual(json.load(f)['vtables']['im'], [fx.vftable['im']])

    def test_unreadable_cache_file_is_ignored(self):
        fx = self.build()
        with open(self.path, 'w', encoding='utf-8') as f:
            f.write('{not json')
        res = run(fx, cache_path=self.path)
        self.assertEqual((res['vtable_source'], res['status']), ('rtti', 'found'))


class ParseArgsTest(unittest.TestCase):
    def test_valid_and_invalid_args(self):
        self.assertEqual(drv.parse_args(['--pid', '1234']), (1234, None, None))
        self.assertEqual(drv.parse_args(['--pid', '1234', '--self-vid', '10000000000001', '--cache', 'c.json']),
                         (1234, 10000000000001, 'c.json'))
        for bad in [
            [],
            ['--pid'],
            ['--pid', '0'],
            ['--pid', '-1'],
            ['--pid', 'abc'],
            ['--pid', '4294967296'],
            ['--pid', '123', '--pid', '456'],
            ['--pid', '123', '--self-vid'],
            ['--pid', '123', '--self-vid', '0'],
            ['--pid', '123', '--cache'],
            ['--pid', '123', '--unknown', '1'],
            ['123'],
        ]:
            self.assertIsNone(drv.parse_args(bad), 'expected None for %r' % (bad,))


class SubprocessProtocolTest(unittest.TestCase):
    def _run(self, args):
        proc = subprocess.run([sys.executable, '-I', '-B', DRIVER] + args, input=b'',
                              capture_output=True, timeout=30)
        out = proc.stdout.decode('utf-8', 'replace')
        lines = [ln for ln in out.splitlines() if ln.startswith('LOCALDB_JSON: ')]
        self.assertTrue(lines, 'missing LOCALDB_JSON line; stdout=%r stderr=%r' % (out[-300:], proc.stderr[-300:]))
        self.assertEqual(proc.returncode, 0)
        return json.loads(lines[-1][len('LOCALDB_JSON: '):])

    def test_bad_args_protocol_and_exit_zero(self):
        payload = self._run(['--pid', 'abc'])
        self.assertFalse(payload['ok'])
        self.assertEqual((payload['error'], payload['stage']), ('BAD_ARGS', 'args'))
        self.assertEqual(set(payload['evidence']), EVIDENCE_KEYS)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows-only process validation')
    def test_non_wxwork_process_rejected(self):
        # Current Python interpreter is not WXWork.exe -> must be rejected at stage open
        payload = self._run(['--pid', str(os.getpid())])
        self.assertFalse(payload['ok'])
        self.assertEqual((payload['error'], payload['stage']), ('WECOM_NOT_FOUND', 'open'))

    @unittest.skipUnless(sys.platform == 'win32', 'Windows-only process validation')
    def test_nonexistent_pid_rejected(self):
        payload = self._run(['--pid', '4294967292'])
        self.assertFalse(payload['ok'])
        self.assertEqual((payload['error'], payload['stage']), ('WECOM_NOT_FOUND', 'open'))


if __name__ == '__main__':
    unittest.main()
