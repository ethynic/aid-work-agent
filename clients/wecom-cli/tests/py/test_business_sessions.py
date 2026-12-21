"""Business intent: identify real customer senders and never lose one failed target."""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from unittest.mock import patch

from test_localdb_query import (drv, WorkdirFixture, SELF, PEER, CONV_S, CONV_R1,
                               msg_row, text_content, insert_messages)


class BusinessSessionsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.fx = WorkdirFixture(self.temp.name)
        self.path = self.fx.add_message_db([
            msg_row(CONV_S, PEER, 2, 100, text_content('old customer')),
            msg_row(CONV_S, SELF, 2, 101, text_content('already answered')),
            msg_row(CONV_R1, PEER, 2, 102, text_content('customer question')),
            msg_row(CONV_R1, SELF, 2, 103, text_content('staff context')),
        ])
        self.fx.add_user_db([(SELF, 'Staff', '', ''), (PEER, 'Customer', '', ''), ('300', 'Unknown external', '', '')])
        self.fx.add_session_db([(CONV_S, 'Customer'), (CONV_R1, 'Group')])
        conn = sqlite3.connect(os.path.join(self.fx.dir, 'user.db.dec.db'))
        try:
            conn.execute('ALTER TABLE user_table ADD COLUMN corp_id INTEGER')
            conn.execute('UPDATE user_table SET corp_id=? WHERE id=?', (12345, SELF))
            conn.execute('UPDATE user_table SET corp_id=? WHERE id=?', (1970325134026788, PEER))
            conn.execute('UPDATE user_table SET corp_id=? WHERE id=?', (77777, '300'))
            conn.commit()
        finally:
            conn.close()

    def read(self, **request):
        return drv.cmd_sessions(self.fx.dir, SELF, request)

    def append(self, rows):
        conn = sqlite3.connect(self.path)
        try:
            insert_messages(conn, rows)
        finally:
            conn.close()

    def test_send_reads_release_files_and_observe_the_next_snapshot_without_restarting(self):
        with subprocess.Popen([sys.executable, '-I', '-B', drv.__file__, 'send-reads'],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding='utf-8') as child:
            def read(seq, args, body=None):
                child.stdin.write(json.dumps({'id': seq, 'args': args, 'stdin': json.dumps(body)}) + '\n')
                child.stdin.flush()
                reply = json.loads(child.stdout.readline().split('LOCALDB_JSON: ')[1])
                self.assertEqual(reply['id'], seq)
                self.assertTrue(reply['data']['ok'])
                return reply['data']

            try:
                args = ['sessions', '--workdir', self.fx.dir, '--account', SELF]
                request = {'targets': [{'conversation_id': CONV_S}], 'limit': 1, 'metadata_only': True}
                self.assertEqual(read(1, args, request), self.read(**request))
                query = ['query', '--workdir', self.fx.dir, '--task', 'context', '--account', SELF]
                self.assertEqual(read(2, query)['self_name'], 'Staff')
                self.append([msg_row(CONV_S, SELF, 2, 104, text_content('latest'))])
                page = read(3, ['query', '--workdir', self.fx.dir, '--task', 'send-messages', '--conv', CONV_S,
                                '--after-id', '0', '--since', '1', '--until', '105', '--limit', '50'])
                self.assertEqual(page['messages'][-1]['text'], 'latest')
                # Windows refuses to move an open SQLite database. No GC or process exit allowed here.
                for name in os.listdir(self.fx.dir):
                    path = os.path.join(self.fx.dir, name)
                    os.rename(path, path + '.next')
                    os.rename(path + '.next', path)
                self.assertIsNone(child.poll())
            finally:
                child.stdin.close()
                child.wait(timeout=5)

    def voice_table(self, rows=()):
        conn = sqlite3.connect(self.path)
        try:
            conn.execute('CREATE TABLE IF NOT EXISTS msg_voice2text(message_id INTEGER PRIMARY KEY, text TEXT)')
            conn.executemany('INSERT INTO msg_voice2text VALUES(?, ?)', rows)
            conn.commit()
        finally:
            conn.close()

    def test_voice_uses_server_id_not_local_id_or_payload_and_preserves_history_anchor(self):
        target = [{'conversation_id': CONV_R1}]
        self.voice_table([(5, 'wrong local id'), (9007199254740993, '  @张三 订单号 A67  '), (0, 'invalid')])
        self.append([msg_row(CONV_R1, PEER, 16, 104, text_content('not speech'), server_id='9007199254740993'),
                     msg_row(CONV_R1, PEER, 16, 105, b'opaque', server_id='0'),
                     msg_row(CONV_R1, PEER, 16, 106, b'opaque', server_id='903')])
        base = self.read(targets=target)
        voice, invalid, missing = base['sessions'][0]['messages'][-3:]
        self.assertEqual((voice['text'], voice['trusted'], voice['mentions']),
                         ('[语音转文字] @张三 订单号 A67', True, []))
        for row in (invalid, missing):
            self.assertEqual((row['text'], row['trusted']), ('[语音未转写]', False))
        self.voice_table([(903, 'late history')])
        self.append([msg_row(CONV_R1, PEER, 2, 107, text_content('new'))])
        session = self.read(targets=target, state=base['state'], include_recent_context=True)['sessions'][0]
        self.assertEqual([m['text'] for m in session['messages']], ['new'])
        self.assertEqual(session['recent_context']['messages'][-1]['text'], '[语音转文字] late history')

    @patch.object(drv.time, 'time', return_value=110)
    def test_live_voice_keeps_single_cursor_until_transcript_or_deadline(self, clock):
        target = [{'conversation_id': CONV_R1}]
        self.voice_table([(904, '  ')])
        start = self.read(targets=target)['state']
        self.append([msg_row(CONV_R1, PEER, 16, 105, server_id='903'),
                     msg_row(CONV_R1, PEER, 2, 106, text_content('next')),
                     msg_row(CONV_R1, PEER, 16, 107, server_id='904')])
        held = self.read(targets=target, state=start, limit=1)
        self.assertEqual((held['sessions'], held['has_more'], held['state']), ([], False, start))
        self.voice_table([(903, 'late')])
        result = self.read(targets=target, state=start)
        self.assertEqual([m['text'] for m in result['sessions'][0]['messages']], ['[语音转文字] late', 'next'])
        self.assertFalse(result['has_more'])
        clock.return_value = 127
        expired = self.read(targets=target, state=result['state'])
        self.assertEqual([m['text'] for m in expired['sessions'][0]['messages']], ['[语音未转写]'])
        self.assertFalse(self.read(targets=target, state=expired['state'])['sessions'])

    @patch.object(drv.time, 'time', return_value=110)
    def test_no_voice_table_does_not_delay_normal_reads(self, _clock):
        target = [{'conversation_id': CONV_R1}]
        start = self.read(targets=target)['state']
        self.append([msg_row(CONV_R1, PEER, 16, 105, server_id='903'),
                     msg_row(CONV_R1, PEER, 2, 106, text_content('next'))])
        result = self.read(targets=target, state=start)
        self.assertEqual([m['text'] for m in result['sessions'][0]['messages']], ['[语音未转写]', 'next'])

    def test_incremental_recent_context_does_not_change_candidates_or_cursor(self):
        targets = [{'conversation_id': CONV_R1}]
        baseline = self.read(targets=targets)
        self.append([msg_row(CONV_R1, PEER, 2, 104, text_content('new question')),
                     msg_row(CONV_S, PEER, 2, 105, text_content('other session'))])
        old = self.read(targets=targets, state=baseline['state'])
        enriched = self.read(targets=targets, state=baseline['state'], include_recent_context=True)
        self.assertTrue(enriched['ok'], enriched)
        recent = enriched['sessions'][0].pop('recent_context')
        self.assertEqual(recent['before_msg_id'], 5)
        self.assertIs(recent['complete'], True)
        self.assertEqual([row['message_id'] for row in recent['messages']], [3, 4])
        self.assertEqual(enriched, old, 'history must not change the incremental read or cursor')

    def test_context_budgets_never_displace_incremental_message(self):
        targets = [{'conversation_id': CONV_R1}]
        self.append([msg_row(CONV_R1, PEER, 2, 104, text_content('x' * 8000)),
                     msg_row(CONV_R1, PEER, 2, 105, text_content('y' * 8000))])
        baseline = self.read(targets=targets, limit=1)
        self.assertTrue(baseline['ok'], baseline)
        self.append([msg_row(CONV_R1, PEER, 2, 106, text_content('new question'))])
        enriched = self.read(targets=targets, state=baseline['state'], include_recent_context=True)
        recent = enriched['sessions'][0].pop('recent_context')
        self.assertEqual([row['message_id'] for row in recent['messages']], [6], 'only remove oldest rows')
        self.assertIs(recent['complete'], True)
        self.assertEqual(enriched, self.read(targets=targets, state=baseline['state']))
        limited = self.read(targets=targets, state=baseline['state'], limit=1, include_recent_context=True)
        self.assertEqual(limited, self.read(targets=targets, state=baseline['state'], limit=1))

    def test_recent_context_is_omitted_when_the_newest_prior_message_itself_cannot_fit(self):
        targets = [{'conversation_id': CONV_R1}]
        self.append([msg_row(CONV_R1, PEER, 2, 104, text_content('x' * 8000))])
        baseline = self.read(targets=targets, limit=1)
        self.append([msg_row(CONV_R1, PEER, 2, 105, text_content('y' * 8000))])
        plain = self.read(targets=targets, state=baseline['state'])
        enriched = self.read(targets=targets, state=baseline['state'], include_recent_context=True)
        self.assertEqual(enriched, plain, 'do not jump across the newest preceding message to return older history')
        self.assertEqual([row['message_id'] for row in enriched['sessions'][0]['messages']], [6])

    def test_platform_is_exact_corp_not_external_guess(self):
        self.assertEqual(drv._sender_platforms(self.fx.dir, [SELF, PEER, '300', 'missing'], SELF),
                         {SELF: 'wecom', PEER: 'wechat', '300': 'unknown', 'missing': 'unknown'})

    def test_only_stable_send_metadata_reuses_the_already_checked_identity(self):
        targets = [{'conversation_id': CONV_S}]
        with patch.object(drv, '_query_context', wraps=drv._query_context) as query:
            metadata = self.read(targets=targets, limit=1, metadata_only=True)
        self.assertEqual(query.call_count, 1)
        self.assertEqual(metadata['send_context']['self_user_id'], SELF)
        self.assertEqual(metadata['send_context']['self_name'], 'Staff')
        self.assertIsInstance(metadata['send_context']['schema_version'], int)
        self.assertNotIn('send_context', self.read(targets=targets, limit=1))
        self.assertNotIn('send_context', self.read(targets=[{'name': 'Customer'}], limit=1, metadata_only=True))

    def test_stable_send_returns_ambiguity_to_the_caller_before_ui_work(self):
        with closing(sqlite3.connect(os.path.join(self.fx.dir, 'session.db.dec.db'))) as db:
            db.execute("INSERT INTO conversation_table VALUES ('R:other', 'Group', NULL)")
            db.commit()
        opts = {'targets': [{'conversation_id': CONV_R1}], 'limit': 1, 'metadata_only': True}
        self.assertEqual(self.read(**opts)['failed'][0]['code'], 'TARGET_AMBIGUOUS')
        send = self.read(**opts, prepare_send=True)
        self.assertEqual(send['failed'], [])
        self.assertEqual(send['selected_sessions'], [CONV_R1])
        self.assertIs(send['send_context']['unique_title'], False)
        by_name = self.read(targets=[{'name': 'Group'}], metadata_only=True)
        self.assertEqual(by_name['failed'][0]['code'], 'TARGET_AMBIGUOUS')

    def test_only_stable_group_send_checks_edge_spaces_across_groups_and_contact_fields(self):
        title = '合成售后 ⑤群'
        opts = {'targets': [{'conversation_id': CONV_R1}], 'limit': 1, 'metadata_only': True}

        def unique():
            result = self.read(**opts, prepare_send=True)
            self.assertEqual(result['failed'], [], 'return the resolved target with separate title uniqueness evidence')
            return result['send_context']['unique_title']

        with closing(sqlite3.connect(os.path.join(self.fx.dir, 'session.db.dec.db'))) as db:
            db.execute("UPDATE conversation_table SET name=? WHERE conversation_id=?", ('　' + title + ' ', CONV_R1))
            db.execute("INSERT INTO conversation_table VALUES ('R:other', ?, NULL)", (title.replace(' ', ''),))
            db.commit()
            self.assertTrue(unique(), 'internal spaces distinguish different groups')
            db.execute("UPDATE conversation_table SET name=? WHERE conversation_id='R:other'", (title,))
            db.commit()
            self.assertFalse(unique())
            self.assertTrue(self.read(**opts)['send_context']['unique_title'], 'ordinary resolution stays exact')
            db.execute("DELETE FROM conversation_table WHERE conversation_id='R:other'")
            db.execute("UPDATE conversation_table SET name=? WHERE conversation_id=?", (title, CONV_R1))
            db.commit()

        with closing(sqlite3.connect(os.path.join(self.fx.dir, 'user.db.dec.db'))) as db:
            for field in ('name', 'alias', 'remark'):
                db.execute("UPDATE user_table SET %s=? WHERE id='300'" % field, (' ' + title + '　',))
                db.commit()
                self.assertFalse(unique(), 'a contact without history can collide on ' + field)
                db.execute("UPDATE user_table SET %s='' WHERE id='300'" % field)
                db.commit()
                self.assertTrue(unique())

    def test_current_title_requires_both_sources_and_only_the_stable_target_before_type_filtering(self):
        def unique(cid):
            data = self.read(targets=[{'conversation_id': cid}], limit=1, metadata_only=True)
            self.assertEqual(data['failed'], [], 'same name across types must still allow normal navigation')
            return data['send_context']['unique_title']

        with patch.object(drv, '_query_resolve', wraps=drv._query_resolve) as query:
            self.assertIs(unique(CONV_R1), True)
            self.assertEqual(query.call_count, 1, 'reuse the metadata lookup')
        with sqlite3.connect(os.path.join(self.fx.dir, 'user.db.dec.db')) as db:
            db.execute("UPDATE user_table SET name='Group' WHERE id='300'")
        db.close()
        self.assertIs(unique(CONV_R1), False, 'same-name contact without history still counts')
        for sources, found in [
            ({'conversation_table': 'ok', 'user_table': 'unavailable'}, [CONV_R1]),
            ({'conversation_table': 'ok', 'user_table': 'ok'}, ['R:other']),
        ]:
            with patch.object(drv, '_query_resolve', return_value={'sources': sources, 'candidates': [
                    {'conversation_id': cid, 'source': 'conversation_table'} for cid in found]}):
                self.assertIs(unique(CONV_R1), False)

    def test_verified_wechat_corp_resolves_without_requiring_external_relation_table(self):
        conn = sqlite3.connect(os.path.join(self.fx.dir, 'user.db.dec.db'))
        try:
            conn.execute('INSERT INTO user_table VALUES (?,?,?,?,?)', ('600', 'Customer', '', '', 12345))
            conn.commit()
        finally:
            conn.close()
        data = self.read(targets=[{'name': 'Customer@微信'}], limit=50)
        self.assertTrue(data['ok'], data)
        self.assertEqual(data['failed'], [])
        self.assertEqual(data['selected_sessions'], [CONV_S])
        metadata = self.read(targets=[{'conversation_id': CONV_S}], limit=1, metadata_only=True)
        self.assertEqual(metadata['failed'], [])

    def test_metadata_resolution_does_not_parse_oversized_bodies(self):
        self.append([msg_row(CONV_S, PEER, 2, 150, text_content('x' * 20000))])
        open_ro = drv._open_ro
        statements = []

        def traced_open(path):
            conn = open_ro(path)
            conn.set_trace_callback(statements.append)
            return conn

        with patch.object(drv, '_open_ro', traced_open), patch.object(
                drv, '_history_messages', side_effect=AssertionError('resolution parsed message bodies')):
            resolved = self.read(targets=[{'name': 'Customer'}, {'name': 'Group'}], limit=1,
                                 metadata_only=True)
        self.assertTrue(resolved['ok'], resolved)
        self.assertEqual(resolved['selected_sessions'], sorted([CONV_S, CONV_R1]))
        self.assertEqual(resolved['sessions'], [])
        self.assertEqual(resolved['failed'], [])
        repeated = [sql for sql in statements if 'FROM message_table' in sql and 'json_each' in sql]
        self.assertEqual(repeated, [], 'named batch targets reuse the existing conversation IDs')

    def test_group_staff_tail_does_not_hide_customer_question(self):
        data = self.read(limit=50)
        self.assertTrue(data['ok'], data)
        self.assertTrue(data['baseline'])
        self.assertEqual([p['conversation_id'] for p in data['pending_sessions']], [CONV_R1])
        group = next(s for s in data['sessions'] if s['conversation_id'] == CONV_R1)
        self.assertEqual([m['sender_platform'] for m in group['messages']], ['wechat', 'wecom'])

    def test_group_messages_keep_explicit_platform_without_guessing_unknown_sender(self):
        """The Agent can identify WeChat senders from each returned group message."""
        self.append([msg_row(CONV_R1, '300', 2, 104, text_content('external colleague'))])
        data = self.read(targets=[{'conversation_id': CONV_R1}], limit=50)
        self.assertTrue(data['ok'], data)
        group = next(s for s in data['sessions'] if s['conversation_id'] == CONV_R1)
        self.assertEqual([m['sender_platform'] for m in group['messages']],
                         ['wechat', 'wecom', 'unknown'])

    def test_group_system_tail_is_not_a_customer_message_or_reply(self):
        self.append([msg_row(CONV_R1, PEER, 2, 110, text_content('customer still needs help')),
                     msg_row(CONV_R1, SELF, 1001, 111, '新群名'.encode('utf-8')),
                     msg_row(CONV_R1, SELF, 1006, 112, b'internal-setting-id')])
        data = self.read(targets=[{'conversation_id': CONV_R1}], limit=50)
        self.assertTrue(data['ok'], data)
        self.assertEqual(data['pending_sessions'][0]['message_ids'], [3, 5])
        self.assertEqual(data['sessions'][0]['messages'][-2]['text'], '群名变更为“新群名”')

    def test_incremental_new_old_customer_is_returned_without_unread_badge(self):
        first = self.read(limit=50)
        self.append([msg_row(CONV_S, PEER, 2, 104, text_content('new question'))])
        data = self.read(state=first['state'], limit=50)
        self.assertEqual([m['text'] for s in data['sessions'] for m in s['messages']], ['new question'])
        self.assertEqual(data['pending_sessions'][0]['conversation_id'], CONV_S)
        again = self.read(state=data['state'], limit=50)
        self.assertEqual(again['sessions'], [])

    def test_total_budget_paginates_without_advancing_unreturned_messages(self):
        first = self.read(limit=50)
        self.append([msg_row(CONV_R1, PEER, 2, 110 + n, text_content(str(n))) for n in range(5)])
        cursor = first['state']
        seen = []
        for _ in range(3):
            data = self.read(state=cursor, limit=2)
            seen.extend(m['text'] for s in data['sessions'] for m in s['messages'])
            cursor = data['state']
        self.assertEqual(seen, ['0', '1', '2', '3', '4'])

    def test_unresolved_target_does_not_lose_messages_when_it_later_resolves(self):
        targets = [{'name': 'Customer'}, {'name': 'Later'}]
        first = self.read(targets=targets, limit=50)
        self.assertEqual(len(first['failed']), 1)
        later = 'S:%s_400' % SELF
        self.append([msg_row(later, '400', 2, 120, text_content('arrived while unresolved')),
                     msg_row(CONV_S, PEER, 2, 121, text_content('other target progresses'))])
        second = self.read(targets=targets, state=first['state'], limit=50)
        self.assertEqual([m['text'] for s in second['sessions'] for m in s['messages']], ['other target progresses'])
        conn = sqlite3.connect(os.path.join(self.fx.dir, 'user.db.dec.db'))
        try:
            conn.execute('INSERT INTO user_table VALUES (?,?,?,?,?)', ('400', 'Later', '', '', 1970325134026788))
            conn.commit()
        finally:
            conn.close()
        third = self.read(targets=targets, state=second['state'], limit=50)
        self.assertEqual([m['text'] for s in third['sessions'] for m in s['messages']], ['arrived while unresolved'])

    def test_oversized_message_is_reported_and_other_session_can_advance(self):
        first = self.read(limit=50)
        self.append([msg_row(CONV_R1, PEER, 2, 130, text_content('x' * 30000)),
                     msg_row(CONV_S, PEER, 2, 131, text_content('independent question'))])
        data = self.read(state=first['state'], limit=50)
        self.assertEqual(data['failed'][0]['code'], 'CONTENT_UNAVAILABLE')
        self.assertEqual([m['text'] for s in data['sessions'] for m in s['messages']], ['independent question'])
        self.assertIn(CONV_R1, data['state']['retry'])
        self.assertLess(len(json.dumps(data).encode()), 16384)

    def test_modified_anchor_rejects_without_new_baseline(self):
        first = self.read(limit=50)
        conn = sqlite3.connect(self.path)
        try:
            conn.execute('DELETE FROM message_table WHERE message_id=?', (first['state']['after_id'],))
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(self.read(state=first['state'], limit=50)['error'], 'CURSOR_STALE')

    def test_recall_exception_requires_an_exact_target_and_intact_row_with_both_markers(self):
        target = {'conversation_id': CONV_R1}
        first = self.read(targets=[target])
        state = first['state']
        with closing(sqlite3.connect(self.path)) as conn:
            def change(ct, flag):
                conn.execute('UPDATE message_table SET content_type=?, flag=?, content=NULL WHERE message_id=?',
                             (ct, flag, state['after_id']))
                conn.commit()

            def rejected(cid, point):
                self.assertEqual(self.read(targets=[{'conversation_id': cid}], state=point)['error'], 'CURSOR_STALE')
                entry = self.read(monitor_batch=[{'index': 0, 'conversation_id': cid, 'state': point}])['monitor_batch'][0]
                self.assertEqual(entry['code'], 'CURSOR_UNSUPPORTED')

            change(1011, 32)
            self.assertTrue(self.read(targets=[target], state=state)['ok'])
            self.assertEqual(self.read(state=state)['error'], 'CURSOR_STALE')
            rejected(CONV_S, state)
            rejected(CONV_R1, {**state, 'anchor': 'bad'})
            for ct, flag in [(1011, 0), (2, 32)]:
                change(ct, flag)
                rejected(CONV_R1, state)
            conn.execute('DELETE FROM message_table WHERE message_id=?', (state['after_id'],))
            conn.commit()
            rejected(CONV_R1, state)

    def test_baseline_pages_old_sessions_and_keeps_arrivals_during_initial_scan(self):
        old_conv = 'S:%s_500' % SELF
        self.append([msg_row(old_conv, PEER, 2, 90, text_content('old unanswered customer'))])
        self.append([msg_row(CONV_R1, PEER, 2, 200 + n, text_content('hot group')) for n in range(60)])
        first = self.read(limit=2)
        self.assertTrue(first['baseline'])
        self.assertTrue(first['has_more'])
        self.append([msg_row(CONV_S, PEER, 2, 300, text_content('arrived during baseline'))])
        second = self.read(state=first['state'], limit=2)
        self.assertTrue(second['baseline'])
        self.assertIn('old unanswered customer', [m['text'] for s in second['sessions'] for m in s['messages']])
        third = self.read(state=second['state'], limit=2)
        self.assertFalse(third['baseline'])
        self.assertEqual([m['text'] for s in third['sessions'] for m in s['messages']], ['arrived during baseline'])

    def test_unknown_sender_stays_a_named_pending_gap_not_a_false_customer(self):
        first = self.read(limit=50)
        unknown_conv = 'S:%s_300' % SELF
        self.append([msg_row(unknown_conv, '300', 2, 300, text_content('identity not synced yet'))])
        data = self.read(state=first['state'], limit=50)
        self.assertEqual(data['pending_sessions'][0]['message_ids'], [])
        self.assertEqual(data['pending_sessions'][0]['unknown_sender_message_ids'], [5])
        self.assertEqual(data['pending_sessions'][0]['basis'], 'sender_platform_unknown')

    def test_large_internal_session_list_does_not_consume_the_business_message_budget(self):
        conn = sqlite3.connect(os.path.join(self.fx.dir, 'session.db.dec.db'))
        try:
            conn.executemany('INSERT INTO conversation_table (conversation_id,name) VALUES (?,?)',
                             [('R:z%040d' % n, 'Empty group %d' % n) for n in range(500)])
            conn.commit()
        finally:
            conn.close()
        data = self.read(limit=50)
        self.assertEqual(len(data['selected_sessions']), 502)
        self.assertEqual(data['failed'], [])
        self.assertIn('customer question', [m['text'] for s in data['sessions'] for m in s['messages']])
        self.assertFalse(data['has_more'], '500 empty sessions must not create 100 empty startup pages')
        self.assertIsNone(data['state']['context_after'])
        self.assertEqual(data['state']['start_fence'], 4)
        formerly_empty = 'R:z%040d' % 499
        self.append([msg_row(formerly_empty, PEER, 2, 800, text_content('new customer in an empty session'))])
        live = self.read(state=data['state'], limit=50)
        self.assertEqual(len(live['selected_sessions']), 502, 'empty sessions must remain in the monitored scope')
        self.assertEqual([m['text'] for s in live['sessions'] for m in s['messages']], ['new customer in an empty session'])
        self.assertFalse(live['sessions'][0]['messages'][0]['baseline'])
        self.assertEqual(live['pending_sessions'][0]['new_message_ids'], [5])

    def test_oversized_baseline_record_keeps_its_original_lower_bound(self):
        self.append([msg_row(CONV_S, PEER, 2, 400, text_content('x' * 20000))])
        first = self.read(targets=[{'conversation_id': CONV_S}], limit=50)
        self.assertEqual(first['failed'][0]['message_id'], 5)
        self.assertTrue(first['has_more'])
        self.assertLess(first['state']['retry'][CONV_S]['after_id'], 5)
        second = self.read(targets=[{'conversation_id': CONV_S}], state=first['state'], limit=50)
        self.assertEqual(second['failed'][0]['message_id'], 5)
        self.assertEqual(second['sessions'], [])
        # Once that same local record becomes readable, the retained cursor can return it.
        conn = sqlite3.connect(self.path)
        try:
            conn.execute('UPDATE message_table SET content=? WHERE message_id=5', (text_content('recovered'),))
            conn.commit()
        finally:
            conn.close()
        # The global anchor was also this record: its mutation must be explicit, never a silent reset.
        self.assertEqual(self.read(targets=[{'conversation_id': CONV_S}], state=second['state'], limit=50)['error'], 'CURSOR_STALE')

    def test_baseline_byte_page_does_not_repeat_the_same_small_context_forever(self):
        self.append([msg_row(CONV_S, PEER, 2, 500 + n, text_content(str(n) + 'x' * 5500)) for n in range(3)])
        cursor = None
        seen = []
        for _ in range(5):
            data = self.read(targets=[{'conversation_id': CONV_S}], state=cursor, limit=50) if cursor else self.read(targets=[{'conversation_id': CONV_S}], limit=50)
            self.assertEqual(data['failed'], [])
            seen.extend(m['message_id'] for s in data['sessions'] for m in s['messages'])
            self.assertTrue(all(m['baseline'] for s in data['sessions'] for m in s['messages']))
            cursor = data['state']
            if not data['has_more']:
                break
        else:
            self.fail('baseline byte pagination never made progress')
        self.assertEqual(sorted(seen), [1, 2, 5, 6, 7])

    def test_post_start_retry_keeps_new_identity_even_after_another_session_advances(self):
        first = self.read(limit=50)
        self.append([msg_row(CONV_R1, '300', 2, 600, text_content('x' * 30000)),
                     msg_row(CONV_S, PEER, 2, 601, text_content('independent progress'))])
        blocked = self.read(state=first['state'], limit=50)
        self.assertEqual(blocked['state']['after_id'], 6)
        self.assertEqual(blocked['state']['start_fence'], 4)
        conn = sqlite3.connect(self.path)
        try:
            conn.execute('UPDATE message_table SET content=? WHERE message_id=5', (text_content('now readable'),))
            conn.commit()
        finally:
            conn.close()
        recovered = self.read(state=blocked['state'], limit=50)
        message = recovered['sessions'][0]['messages'][0]
        self.assertEqual(message['message_id'], 5)
        self.assertFalse(message['baseline'])
        pending = recovered['pending_sessions'][0]
        self.assertFalse(pending['baseline'])
        self.assertFalse(pending['unknown_messages'][0]['baseline'])

    def test_unpublished_legacy_cursor_without_fence_never_guesses_ambiguous_retry_history(self):
        first = self.read(limit=50)
        legacy = dict(first['state'])
        del legacy['start_fence']
        self.append([msg_row(CONV_S, PEER, 2, 700, text_content('ordinary legacy continuation'))])
        compatible = self.read(state=legacy, limit=50)
        self.assertFalse(compatible['sessions'][0]['messages'][0]['baseline'])
        legacy['retry'][CONV_S] = {'after_id': legacy['after_id'], 'anchor': legacy['anchor']}
        self.assertEqual(self.read(state=legacy, limit=50)['error'], 'CURSOR_STALE')
