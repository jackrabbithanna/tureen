"""The artifact store: files under their ids, rows beside them, handles, taking, removal and the sweep."""
import hashlib
import os
import sqlite3
import stat
import tempfile
import unittest
import uuid
from pathlib import Path

from src.artifact_ids import ArtifactDamaged, ArtifactMissing, ArtifactTaken, artifact_url, check_id, parse_artifact_url
from src.artifact_store import UNTAKEN_LIFETIME
from src.database import DatabaseManager
from src.run_store import RunChange, RunFinished
import store_reads

WORKING = 'TASK_STATE_WORKING'
PNG = b'\x89PNG\r\n\x1a\n' + bytes(range(256)) * 40


class ArtifactStoreTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)
        self.db = DatabaseManager(str(self.data / 'tureen.db'))
        self.addCleanup(self.db.close)
        self.store = self.db.artifacts
        self.runs = self.db.runs
        self.folder = self.data / 'artifacts'
        self.clock = 1000.0

    def tick(self):
        self.clock += 1
        return self.clock

    def session(self):
        session = str(uuid.uuid4())
        self.runs.create_session(session, 'chat', 'A session', at=self.tick())
        return session

    def make_run(self, session):
        run_id, stretch = str(uuid.uuid4()), str(uuid.uuid4())
        self.runs.start_run(session, run_id, 'chat', {}, {'status': 'submitted'}, at=self.tick())
        self.runs.append_event(run_id, stretch, {'type': 'RUN_STARTED', 'threadId': session, 'runId': stretch},
                               at=self.tick(), change=RunChange({'status': 'working'}, WORKING))
        return run_id, stretch

    def draft(self, artifact_ids, session=None):
        draft_id = str(uuid.uuid4())
        with self.db._get_conn() as conn:
            conn.execute("INSERT INTO drafts VALUES (?, 'chat', ?, '', '{}', '[]', 1, 0, NULL, NULL, 'automatic', 'plan', NULL, NULL, NULL, 0)", (draft_id, session))
            conn.executemany('INSERT INTO draft_artifacts VALUES (?,?,?)',
                             [(draft_id, n, a) for n, a in enumerate(artifact_ids)])
            conn.commit()
        return draft_id

    def path(self, artifact_id):
        return self.folder / artifact_id[:2] / artifact_id

    def files(self):
        return sorted(str(p.relative_to(self.folder)) for p in self.folder.rglob('*') if not p.is_dir())

    def count(self):
        with self.db._get_conn() as conn:
            return conn.execute('SELECT count(*) FROM artifacts').fetchone()[0]

    # Writing and reading.

    def test_write_and_read_back_whole_and_in_pieces(self):
        row = self.store.store(PNG, 'image/png', at=self.tick())
        self.assertEqual(self.store.read(row['id']), PNG)
        self.assertEqual(self.store.read(row['id'], offset=8, length=10), PNG[8:18])
        self.assertEqual(self.store.read(row['id'], offset=len(PNG) - 3), PNG[-3:])
        self.assertEqual(self.store.read(row['id'], offset=len(PNG) + 5, length=10), b'')
        pieces = b''.join(self.store.read(row['id'], offset, 1000) for offset in range(0, len(PNG), 1000))
        self.assertEqual(pieces, PNG)
        with self.assertRaises(ValueError):
            self.store.read(row['id'], offset=-1)
        with self.assertRaises(KeyError):
            self.store.read(str(uuid.uuid4()))

    def test_writing_in_pieces_makes_the_row_only_when_complete(self):
        session = self.session()
        with self.store.writer('application/octet-stream') as writer:
            writer.write(PNG[:100])
            writer.write(PNG[100:])
            self.assertFalse(self.path(writer.id).exists())
            self.assertEqual(self.count(), 0)
            file = writer.finish()
        self.assertEqual(self.count(), 0)
        row = self.store.add(file, session_id=session, at=self.tick())
        self.assertEqual((row['size'], row['sha256']), (len(PNG), hashlib.sha256(PNG).hexdigest()))
        self.assertEqual(self.store.read(row['id']), PNG)
        # One left unfinished leaves nothing behind.
        with self.store.writer('image/png') as writer:
            writer.write(b'half')
        self.assertEqual(self.files(), [f"{row['id'][:2]}/{row['id']}"])

    def test_digest_size_permissions_and_layout(self):
        old = os.umask(0)
        try:
            row = self.store.store(PNG, 'image/png', at=self.tick())
        finally:
            os.umask(old)
        self.assertEqual(row['sha256'], hashlib.sha256(PNG).hexdigest())
        self.assertEqual(row['size'], len(PNG))
        self.assertEqual(row['media_type'], 'image/png')
        self.assertIsNone(row['run_id'])
        self.assertEqual(str(uuid.UUID(row['id'])), row['id'])
        path = self.path(row['id'])
        self.assertEqual(path.read_bytes(), PNG)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.folder.stat().st_mode), 0o700)
        self.assertEqual(self.files(), [f"{row['id'][:2]}/{row['id']}"])
        self.assertEqual(self.store.verify(row['id']), row)

    def test_the_file_exists_before_the_row_and_a_failed_row_leaves_a_stray(self):
        file = self.store.write(PNG, 'image/png')
        self.assertTrue(self.path(file.id).exists())
        self.assertIsNone(self.store.get(file.id))
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.add(file, session_id='no such session', at=self.tick())
        self.assertEqual(self.count(), 0)
        self.assertTrue(self.path(file.id).exists())
        swept = self.store.sweep(now=self.tick())
        self.assertEqual(swept.strays, [f'{file.id[:2]}/{file.id}'])
        self.assertEqual(self.files(), [])

    # In an event's transaction.

    def test_rows_go_with_the_event_that_names_them(self):
        session = self.session()
        run_id, stretch = self.make_run(session)
        first, second = self.store.write(PNG, 'image/png', 'image'), self.store.write(b'{}', 'application/json', 'text')
        event = {'type': 'CUSTOM', 'name': 'images', 'value': [artifact_url(first.id), artifact_url(second.id)]}
        sequence, _generation = self.runs.append_event(run_id, stretch, event, at=self.tick(), artifacts=[first, second])
        self.assertEqual(sequence, 2)
        row = self.store.get(first.id)
        self.assertEqual((row['run_id'], row['session_id'], row['name']), (run_id, session, 'image#1'))
        self.assertEqual(self.store.get(second.id)['name'], 'text#1')
        self.assertEqual(self.store.find(session, 'image#1')['id'], first.id)

    def test_a_rolled_back_event_leaves_no_row(self):
        session = self.session()
        run_id, stretch = self.make_run(session)
        file = self.store.write(PNG, 'image/png', 'image')
        self.runs.append_event(run_id, stretch, {'type': 'RUN_FINISHED', 'threadId': session, 'runId': stretch},
                               at=self.tick(), change=RunChange({}, 'TASK_STATE_COMPLETED'))
        # A finished run takes nothing more: the event is refused, and the row with it.
        with self.assertRaises(RunFinished):
            self.runs.append_event(run_id, stretch, {'type': 'CUSTOM', 'name': 'x', 'value': 1}, artifacts=[file])
        # A failure inside the transaction, after the row went in, rolls both back.
        other_run, other_stretch = self.make_run(self.session())
        with self.assertRaises(sqlite3.IntegrityError):
            self.runs.append_event(other_run, other_stretch, {'type': 'CUSTOM', 'name': 'x', 'value': 1},
                                   artifacts=[file, file])
        self.assertIsNone(self.store.get(file.id))
        self.assertEqual(self.runs.get_run(other_run)['last_sequence'], 1)
        self.assertEqual(self.store.sweep(now=self.tick()).strays, [f'{file.id[:2]}/{file.id}'])

    def test_a_row_inside_a_caller_transaction_commits_or_rolls_back_with_it(self):
        session = self.session()
        kept, dropped = self.store.write(b'a', 'text/plain', 'text'), self.store.write(b'b', 'text/plain', 'text')
        with self.db._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            self.store.add(kept, session_id=session, conn=conn)
            conn.commit()
        with self.db._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            self.store.add(dropped, session_id=session, conn=conn)
            conn.rollback()
        self.assertIsNotNone(self.store.get(kept.id))
        self.assertIsNone(self.store.get(dropped.id))

    # Handles.

    def test_handles_count_per_kind_per_session_and_attachments_have_none(self):
        one, two = self.session(), self.session()
        names = [self.store.store(b'x', 'image/png', 'image', one)['name'],
                 self.store.store(b'x', 'text/plain', 'text', one)['name'],
                 self.store.store(b'x', 'image/png', 'image', one)['name'],
                 self.store.store(b'x', 'image/png', 'image', two)['name'],
                 self.store.store(b'x', 'image/png', None, one)['name']]
        self.assertEqual(names, ['image#1', 'text#1', 'image#2', 'image#1', None])
        # Numbers follow the highest left, so a removed one's number is not given again while a higher one stands.
        self.store.remove(self.store.find(one, 'image#1')['id'])
        self.assertEqual(self.store.store(b'x', 'image/png', 'image', one)['name'], 'image#3')
        self.assertIsNone(self.store.find(one, 'image#9'))
        with self.assertRaises(ValueError):
            self.store.store(b'x', 'image/png', 'image')  # a handle needs a session
        with self.assertRaises(ValueError):
            self.store.writer('image/png', 'image#2')

    # Taking.

    def test_taking_and_the_refusal(self):
        session = self.session()
        run_id, _stretch = self.make_run(session)
        row = self.store.store(PNG, 'image/png', at=self.tick())
        taken = self.store.take(row['id'], run_id)
        self.assertEqual((taken['run_id'], taken['session_id']), (run_id, session))
        self.assertEqual(self.store.take(row['id'], run_id), taken)
        self.runs.append_event(run_id, _stretch, {'type': 'RUN_FINISHED', 'threadId': session, 'runId': _stretch},
                               change=RunChange({}, 'TASK_STATE_COMPLETED'))
        other, _ = self.make_run(session)
        with self.assertRaises(ArtifactTaken):
            self.store.take(row['id'], other)
        # One stored for a session is not taken by another session's run.
        held = self.store.store(b'x', 'text/plain', session_id=self.session())
        with self.assertRaises(ArtifactTaken):
            self.store.take(held['id'], other)
        # Inside the caller's transaction, rolled back.
        free = self.store.store(b'y', 'text/plain')
        with self.db._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            self.store.take(free['id'], other, conn=conn)
            conn.rollback()
        self.assertIsNone(self.store.get(free['id'])['run_id'])
        with self.assertRaises(KeyError):
            self.store.take(free['id'], 'no such run')
        with self.assertRaises(KeyError):
            self.store.take(str(uuid.uuid4()), other)

    # Checking.

    def test_a_damaged_and_a_missing_file_are_told(self):
        damaged = self.store.store(PNG, 'image/png')
        swapped = self.store.store(PNG, 'image/png')
        missing = self.store.store(PNG, 'image/png')
        data = bytearray(PNG)
        data[100] ^= 1
        self.path(damaged['id']).write_bytes(bytes(data))
        self.path(swapped['id']).write_bytes(PNG + b'!')
        self.path(missing['id']).unlink()
        for row in (damaged, swapped):
            with self.assertRaises(ArtifactDamaged):
                self.store.verify(row['id'])
        with self.assertRaises(ArtifactMissing):
            self.store.verify(missing['id'])
        with self.assertRaises(ArtifactMissing):
            self.store.read(missing['id'])
        self.assertFalse(issubclass(ArtifactMissing, ArtifactDamaged) or issubclass(ArtifactDamaged, ArtifactMissing))

    def test_ids_and_urls_that_are_not_valid_are_refused(self):
        good = str(uuid.uuid4())
        self.assertEqual(parse_artifact_url(artifact_url(good)), good)
        self.assertEqual(artifact_url(good), 'tureen:artifact/' + good)
        bad = ['', '..', '../tureen.db', '../../etc/passwd', good + '/..', good.upper(), good.replace('-', ''),
               '{' + good + '}', 'urn:uuid:' + good, good[:2] + '/' + good, ' ' + good, good + '\n', None, 7]
        for value in bad:
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    check_id(value)
                with self.assertRaises(ValueError):
                    self.store.get(value)
                with self.assertRaises(ValueError):
                    self.store.read(value)
                with self.assertRaises(ValueError):
                    self.store.remove(value)
        for url in ['tureen:artifact/../tureen.db', 'tureen:artifact/', 'file:///' + good, 'tureen:artifacts/' + good,
                    'TUREEN:artifact/' + good, good, 'tureen:artifact/' + good + '?x', None]:
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    parse_artifact_url(url)

    # Removal.

    def test_removal_with_a_session(self):
        session, other = self.session(), self.session()
        run_id, stretch = self.make_run(session)
        generated = self.store.write(PNG, 'image/png', 'image')
        self.runs.append_event(run_id, stretch, {'type': 'CUSTOM', 'name': 'x', 'value': 1}, artifacts=[generated])
        stored = self.store.store(b'x', 'text/plain', session_id=session)
        drafted = self.store.store(b'd', 'image/png')
        self.draft([drafted['id']], session)
        kept = self.store.store(b'k', 'image/png', 'image', other)
        self.assertTrue(self.runs.delete_session(session))
        for artifact_id in (generated.id, stored['id'], drafted['id']):
            self.assertIsNone(self.store.get(artifact_id))
            self.assertFalse(self.path(artifact_id).exists())
        self.assertEqual(self.store.read(kept['id']), b'k')
        self.assertEqual(self.files(), [f"{kept['id'][:2]}/{kept['id']}"])
        self.assertFalse(self.runs.delete_session(session))

    def test_removal_with_a_draft_keeps_what_a_run_took(self):
        session = self.session()
        run_id, _stretch = self.make_run(session)
        held, taken = self.store.store(b'h', 'image/png'), self.store.store(b't', 'image/png')
        draft = self.draft([held['id'], taken['id']])
        self.store.take(taken['id'], run_id)
        self.assertTrue(store_reads.discard_draft(self.runs, draft))
        self.assertIsNone(self.store.get(held['id']))
        self.assertFalse(self.path(held['id']).exists())
        self.assertEqual(self.store.read(taken['id']), b't')
        self.assertFalse(store_reads.discard_draft(self.runs, draft))

    def test_removal_alone(self):
        one, two = self.store.store(b'1', 'image/png'), self.store.store(b'2', 'image/png')
        draft = self.draft([one['id']])
        self.assertTrue(self.store.remove(one['id']))
        self.assertIsNone(self.store.get(one['id']))
        self.assertFalse(self.path(one['id']).exists())
        with self.db._get_conn() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM draft_artifacts WHERE draft_id=?', (draft,)).fetchone()[0], 0)
        self.assertFalse(self.store.remove(one['id']))
        self.assertEqual(self.store.read(two['id']), b'2')

    # The sweep.

    def test_the_one_day_rule_at_its_boundary(self):
        session = self.session()
        run_id, _stretch = self.make_run(session)
        born = 10_000.0
        taken = self.store.store(b't', 'image/png', at=born)
        self.store.take(taken['id'], run_id)
        drafted = self.store.store(b'd', 'image/png', at=born)
        self.draft([drafted['id']])
        young = self.store.store(b'y', 'image/png', at=born + 1)
        old = self.store.store(b'o', 'image/png', at=born - 1)
        swept = self.store.sweep(now=born + UNTAKEN_LIFETIME)
        self.assertEqual((swept.expired, swept.strays, swept.missing), ([old['id']], [], []))
        self.assertIsNone(self.store.get(old['id']))
        self.assertFalse(self.path(old['id']).exists())
        for row in (taken, drafted, young):
            self.assertEqual(self.store.verify(row['id'])['id'], row['id'])
        # Exactly a day old is still kept; a moment more and it goes.
        untaken = self.store.store(b'u', 'image/png', at=born)
        self.assertEqual(self.store.sweep(now=born + UNTAKEN_LIFETIME).expired, [])
        self.assertEqual(self.store.sweep(now=born + UNTAKEN_LIFETIME + 0.5).expired, [untaken['id']])
        self.assertEqual(self.store.sweep(now=born + 1 + UNTAKEN_LIFETIME + 0.5).expired, [young['id']])
        self.assertEqual(UNTAKEN_LIFETIME, 24 * 60 * 60)

    def test_the_sweep_removes_strays_and_temporary_files_and_nothing_else(self):
        kept = self.store.store(PNG, 'image/png')
        prefix = self.folder / kept['id'][:2]
        stray_id = str(uuid.uuid4())
        (self.folder / stray_id[:2]).mkdir(exist_ok=True)
        (self.folder / stray_id[:2] / stray_id).write_bytes(b'stray')
        (prefix / f".{kept['id']}.abc.tmp").write_bytes(b'half')
        misplaced = 'ff' if kept['id'][:2] != 'ff' else 'fe'
        (self.folder / misplaced).mkdir(exist_ok=True)
        (self.folder / misplaced / kept['id']).write_bytes(b'copy')
        (self.folder / 'loose').write_bytes(b'loose')
        with self.store.writer('image/png') as writer:
            writer.write(b'unfinished')
            leftover = Path(writer._temp)
            # A crash would leave the temporary file; keep a copy past the writer's own cleanup.
            os.link(leftover, prefix.parent / leftover.parent.name / '.leftover.tmp')
        missing = self.store.store(b'm', 'image/png')
        self.path(missing['id']).unlink()
        outside = self.data / 'keep-me'
        outside.write_bytes(b'not ours')
        (self.folder / 'notes').mkdir()
        (self.folder / 'notes' / 'x').write_bytes(b'not a prefix folder')
        swept = self.store.sweep(now=self.tick())
        self.assertEqual(sorted(swept.strays), sorted([
            f'{stray_id[:2]}/{stray_id}', f"{kept['id'][:2]}/.{kept['id']}.abc.tmp", f"{misplaced}/{kept['id']}",
            'loose', f'{leftover.parent.name}/.leftover.tmp']))
        self.assertEqual((swept.expired, swept.missing), ([], [missing['id']]))
        self.assertIsNotNone(self.store.get(missing['id']))
        self.assertEqual(self.store.verify(kept['id'])['id'], kept['id'])
        self.assertTrue(outside.exists())
        self.assertTrue((self.folder / 'notes' / 'x').exists())
        self.assertEqual(self.files(), sorted([f"{kept['id'][:2]}/{kept['id']}", 'notes/x']))
        self.assertEqual(self.store.sweep(now=self.tick()).strays, [])

    def test_the_sweep_with_no_folder_does_nothing(self):
        swept = self.store.sweep()
        self.assertEqual((swept.strays, swept.expired, swept.missing), ([], [], []))
        self.assertFalse(self.folder.exists())

    # Query plans.

    def test_lookups_use_an_index(self):
        session = self.session()
        run_id, stretch = self.make_run(session)
        file = self.store.write(PNG, 'image/png', 'image')
        free = self.store.store(b'x', 'image/png')
        draft = self.draft([free['id']], session)
        statements = []
        with self.db._get_conn() as conn:
            conn.set_trace_callback(statements.append)
            try:
                self.runs.append_event(run_id, stretch, {'type': 'CUSTOM', 'name': 'x', 'value': 1}, artifacts=[file])
                self.store.get(file.id)
                self.store.find(session, 'image#1')
                self.store.read(file.id)
                self.store.take(free['id'], run_id)
                self.store.held_by_session(conn, session)
                self.store.held_by_draft(conn, draft)
                self.store.remove(file.id)
                self.store.sweep(now=self.tick())
            finally:
                conn.set_trace_callback(None)
            # The sweep's own pass over every row is a scan by design.
            reads = [s for s in statements if s.lstrip().upper().startswith(('SELECT', 'UPDATE', 'DELETE'))
                     and s != 'SELECT id FROM artifacts']
            self.assertGreater(len(reads), 8)
            for statement in reads:
                with self.subTest(statement=statement):
                    plan = [row[3] for row in conn.execute('EXPLAIN QUERY PLAN ' + statement)]
                    scans = [step for step in plan if step.startswith('SCAN') and 'CONSTANT ROW' not in step]
                    self.assertEqual(scans, [], plan)
                    self.assertTrue(any('PRIMARY KEY' in step or 'INDEX' in step for step in plan), plan)

    def test_deleting_a_row_finds_what_names_it_by_an_index(self):
        """A delete's cascade looks children up by their foreign key; each one leads an index or key of its table."""
        with self.db._get_conn() as conn:
            for child, column, parent in (('draft_artifacts', 'artifact_id', 'artifacts'),
                                          ('message_artifacts', 'artifact_id', 'artifacts'),
                                          ('drafts', 'session_id', 'sessions'), ('artifacts', 'session_id', 'sessions'),
                                          ('artifacts', 'run_id', 'runs')):
                with self.subTest(table=child, column=column):
                    self.assertIn((column, parent), [(row['from'], row['table']) for row in
                                                     conn.execute(f'PRAGMA foreign_key_list({child})')])
                    plan = [row[3] for row in conn.execute(f'EXPLAIN QUERY PLAN SELECT 1 FROM {child} WHERE {column}=?', ('x',))]
                    self.assertEqual([step for step in plan if step.startswith('SCAN')], [], plan)

    def test_two_artifacts_of_a_session_never_share_a_handle(self):
        session = str(uuid.uuid4())
        self.runs.create_session(session, 'chat', 'A session', at=self.tick())
        with self.db._get_conn() as conn:
            insert = "INSERT INTO artifacts VALUES (?,?,NULL,?,'image/png',1,'digest',1,NULL)"
            conn.execute(insert, ('a' * 32, session, 'image#1'))
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(insert, ('b' * 32, session, 'image#1'))
            # Attachments have no handle, and any number of them may sit in one session.
            conn.execute(insert, ('c' * 32, session, None))
            conn.execute(insert, ('d' * 32, session, None))
            conn.rollback()


if __name__ == '__main__':
    unittest.main()
