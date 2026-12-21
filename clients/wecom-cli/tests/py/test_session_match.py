"""Synthetic statement memory only. No live windows or process handles."""
import hashlib
import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'drivers' / 'py'))
import wecom_session_match as match


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class TestSessionMatch(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'hint.json'
        self.data = bytearray(0x20000)
        self.scans = 0
        self.statement(0x12000, 'R:12345')

    def read(self, addr, length):
        return self.data[addr:addr + length]

    def chunks(self):
        self.scans += 1
        yield 0x10000, self.data[0x10000:]

    def statement(self, addr, text):
        # Same owner connection, statement list and Mem buffer layout as the archived fixture.
        db, sql, param, value = addr + 256, addr + 512, addr + 768, addr + 1024
        for pos, ptr in ((addr, db), (addr + 20, 0x2DF20DA3), (addr + 96, param), (addr + 188, sql),
                         (db + 4, addr), (param + 12, len(text)), (param + 16, value), (param + 32, db)):
            struct.pack_into('<I', self.data, pos, ptr)
        self.data[sql:sql + len(match.DRAFT_SQL)] = match.DRAFT_SQL
        self.data[param + 8:param + 11] = bytes([2, 0, 1])
        self.data[value:value + len(text)] = text.encode()

    def check(self, identity=(7, 10, 'scope')):
        return match.check_session(self.read, self.chunks, self.path, identity, digest('R:12345'))

    def test_cached_statement_never_caches_match_or_previous_id(self):
        self.assertEqual(self.check(), 'match:scan')
        self.assertNotIn('R:12345', self.path.read_text())
        self.assertEqual(self.check(), 'match:cache')
        self.assertEqual(self.scans, 1)
        self.statement(0x12000, 'R:2345')
        self.assertEqual(self.check(), 'mismatch:scan')
        self.assertEqual(self.scans, 2)
        self.assertFalse(self.path.exists())

    def test_first_mismatch_cannot_poison_the_next_eight_attempts_when_a_second_candidate_appears(self):
        self.statement(0x12000, 'R:2345')
        self.assertEqual(self.check(), 'mismatch:scan')
        self.statement(0x14000, 'R:12345')
        self.assertEqual([self.check() for _ in range(8)], ['unknown'] * 8)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.scans, 9)

    def test_pre_upgrade_hint_cannot_override_an_inconclusive_fresh_scan(self):
        self.path.write_text(json.dumps([7, 10, 'scope', 0x12000]))
        self.statement(0x12000, 'R:2345')
        self.statement(0x14000, 'R:12345')
        self.assertEqual(self.check(), 'unknown')
        self.assertFalse(self.path.exists())
        self.assertEqual(self.scans, 1)

    def test_recovered_target_replaces_mismatching_hint_once(self):
        self.assertEqual(self.check(), 'match:scan')
        self.statement(0x12000, 'R:2345')

        def moved_before_scan():
            self.data[0x12104] = 1
            self.statement(0x14000, 'R:12345')
            yield from self.chunks()

        self.assertEqual(match.check_session(self.read, moved_before_scan, self.path,
                                             (7, 10, 'scope'), digest('R:12345')), 'match:scan')
        self.assertEqual(self.check(), 'match:cache')
        self.assertEqual(self.scans, 2)

    def test_stale_statement_is_relocated_once_and_cache_is_process_and_account_scoped(self):
        self.assertEqual(self.check(), 'match:scan')
        self.data[0x12104] = 1  # disconnected statement
        self.statement(0x14000, 'R:12345')
        self.assertEqual(self.check(), 'match:scan')
        self.assertEqual(self.check(), 'match:cache')
        for key in ((7, 11, 'scope'), (8, 11, 'scope'), (8, 11, 'other')):
            self.assertEqual(self.check(key), 'match:scan')
        self.assertEqual(self.scans, 5)

    def test_ambiguous_or_invalid_binding_is_unknown(self):
        self.statement(0x15000, 'R:12345')
        self.assertEqual(self.check(), 'unknown')
        self.data[0x15014] = 0
        self.assertEqual(self.check(), 'match:scan')
        self.data[0x12308] = 0
        self.assertEqual(self.check(), 'unknown')
        self.assertFalse(self.path.exists())
