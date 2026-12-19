"""The desktop search's reader: what it finds of the history's sessions, read-only, by the two switches, and the
nothing it gives for another version, no database, a failure or a switch off."""
import hashlib
import os
import re
import sqlite3
import tempfile
import time
import unittest
import uuid
from pathlib import Path

from src import database, search_reader
from src.database import DatabaseManager
from src.engine import attach
from src.search_reader import ENABLED, MESSAGE_TEXT, MOST, SNIPPET, Result, search, sessions
from test_run_derived import Run, user

ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class SearchReaderTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.path = str(self.folder / 'tureen.db')
        self.db = DatabaseManager(self.path)
        self.addCleanup(self.db.close)
        self.runs = self.db.runs
        self.clock = 1000.0
        self.events = []
        self.ids = {}
        self.seed()

    # What `Run` asks of its test.

    def tick(self):
        self.clock += 1
        return self.clock

    def check(self, session):
        pass

    def session(self, name, title, kind='chat', origin='window'):
        self.ids[name] = session = str(uuid.uuid4())
        self.runs.create_session(session, kind, title, origin=origin, at=self.tick())
        return session

    def exchange(self, session, asked, answered, kind='chat'):
        run = Run(self, session, kind=kind)
        run.start(user(str(uuid.uuid4()), asked))
        run.text(str(uuid.uuid4()), answered, role='assistant')
        run.finish()

    def seed(self):
        """Sessions of each kind and origin, all titled and written with the same words."""
        older = self.session('older', 'Solar older chat')
        self.exchange(older, 'Tell me about aardvarks', 'Aardvarks dig burrows at night.')
        chat = self.session('chat', 'Solar chat')
        self.exchange(chat, 'Is the solar wind strong?', 'Fairly.')
        quiet = self.session('quiet', 'Weather notes')
        run = Run(self, quiet)
        run.start(user(str(uuid.uuid4()), 'What about the wombats?'))
        run.reasoning(str(uuid.uuid4()), 'Thinking about zebrafinch words.')
        run.call('call-1', 'look_up', '{"q":"wombats"}')
        # A tool's result written as parts, which the store indexes.
        run.result(str(uuid.uuid4()), 'call-1', [{'type': 'text', 'text': 'The tool says quokkapart.'}])
        run.text(str(uuid.uuid4()), 'Wombats are marsupials.', role='assistant')
        run.finish()
        for name, kind, origin in (('cli', 'chat', 'cli'), ('mcp', 'chat', 'mcp'), ('generate', 'generate', 'window'),
                                   ('tool', 'tool', 'window'), ('quick', 'chat', 'quick')):
            session = self.session(name, f'Solar {name} aardvark', kind, origin)
            self.exchange(session, 'Unlisted aardvark question', 'Unlisted aardvark answer', kind)
        decision = self.session('decision', 'Garden plans', 'decision')
        self.exchange(decision, 'Should I plant aardvark lilies?', 'Yes.', 'decision')

    def switch(self, key, value=True):
        """A switch set as Preferences sets it: through the settings store, for every profile."""
        self.db.settings.set(key, value)

    def stored(self, key, text):
        """A global row whose value is `text`, which the store would refuse to write."""
        conn = sqlite3.connect(self.path)
        with conn:
            conn.execute("INSERT INTO settings(key,profile,value,set_by,updated_at) VALUES (?,'',?,'preferences',0) "
                         'ON CONFLICT(key,profile) DO UPDATE SET value=excluded.value', (key, text))
        conn.close()

    def on(self, message_text=True):
        self.switch(ENABLED)
        if message_text:
            self.switch(MESSAGE_TEXT)

    def found(self, query, path=None):
        return [result.session_id for result in search(query, path or self.path)]

    def copy(self, name='copy.db'):
        target = str(self.folder / name)
        source, destination = sqlite3.connect(self.path), sqlite3.connect(target)
        source.backup(destination)
        source.close()
        destination.close()
        return target

    # The switches.

    def test_both_switches_absent_or_off_find_nothing(self):
        self.assertEqual(search('solar', self.path), [])
        self.switch(ENABLED, False)
        self.switch(MESSAGE_TEXT, False)
        self.assertEqual(search('solar', self.path), [])

    def test_the_first_switch_finds_titles_newest_first(self):
        self.switch(ENABLED)
        self.assertEqual(search('solar', self.path), [Result(self.ids['chat'], 'Solar chat', 'chat'),
                                                      Result(self.ids['older'], 'Solar older chat', 'chat')])
        self.assertEqual(self.found('aardvark'), [])

    def test_message_text_only_with_the_second_switch(self):
        self.switch(MESSAGE_TEXT)
        self.assertEqual(search('aardvark', self.path), [])
        self.switch(ENABLED)
        found = search('aardvark', self.path)
        self.assertEqual([result.session_id for result in found], [self.ids['decision'], self.ids['older']])
        self.assertEqual(found[1].title, 'Solar older chat')
        self.assertIn('aardvark', found[1].snippet.lower())
        self.assertEqual(self.found('wombats'), [self.ids['quiet']])

    def test_a_sub_agent_s_reply_found_names_it_and_the_telling_is_never_found(self):
        from src.engine import events as ev
        session = self.session('agent', 'Garden agent', 'agent')
        run = Run(self, session, kind='agent')
        run.start(user(str(uuid.uuid4()), 'Plan the beds.'))
        run.emit(ev.subagent_started('child-1', 'scout', parent_tool_call_id='spawn-1'))
        run.text(str(uuid.uuid4()), 'The quinces want sun.', role='assistant', subagentRunId='child-1')
        run.emit(ev.subagent_finished('child-1'))
        run.text(str(uuid.uuid4()), 'Sub-agent scout has ended with marmalade.', role='user',
                 metadata=ev.tureen_metadata(agentEnded='child-1'))
        run.text(str(uuid.uuid4()), 'Quinces by the wall.', role='assistant')
        run.finish()
        self.switch(ENABLED)
        self.switch(MESSAGE_TEXT)
        found = search('quinces want', self.path)
        self.assertEqual([(result.session_id, result.snippet) for result in found],
                         [(session, 'scout: The quinces want sun.')])
        self.assertEqual([result.snippet for result in search('wall', self.path)], ['Quinces by the wall.'])
        self.assertEqual(search('marmalade', self.path), [])

    def test_only_a_stored_true_is_on(self):
        for value in ('True', '1', '"true"', 'yes', '{', 'null'):
            with self.subTest(value=value):
                self.stored(ENABLED, value)
                self.stored(MESSAGE_TEXT, value)
                self.assertEqual(search('solar', self.path), [])
        self.switch(ENABLED)
        self.stored(MESSAGE_TEXT, '1')
        self.assertEqual(self.found('aardvark'), [])
        conn = sqlite3.connect(self.path)
        with conn:
            conn.execute("INSERT INTO settings(key,profile,value,set_by,updated_at) VALUES (?,'tab','true','preferences',0)",
                         (MESSAGE_TEXT,))
        conn.close()
        self.assertEqual(self.found('aardvark'), [], 'only the global layer counts')

    def test_a_missing_settings_table_is_off(self):
        copy = self.copy()
        conn = sqlite3.connect(copy)
        conn.execute('DROP TABLE settings')
        conn.close()
        with self.assertLogs('src.search_reader') as logged:
            self.assertEqual(search('solar', copy), [])
        self.assertEqual(len(logged.records), 1)

    # What is and is not found.

    def test_a_tool_result_and_thinking_are_never_found(self):
        self.on()
        with self.db._get_conn() as conn:
            indexed = [row[0] for row in conn.execute('SELECT session_id FROM message_search WHERE message_search MATCH ?',
                                                      ('quokkapart',))]
            thought = conn.execute('SELECT count(*) FROM message_search WHERE message_search MATCH ?',
                                   ('zebrafinch',)).fetchone()[0]
        self.assertEqual(indexed, [self.ids['quiet']], 'the store indexes a result written as parts')
        self.assertEqual(thought, 0)
        self.assertEqual(self.found('quokkapart'), [])
        self.assertEqual(self.found('zebrafinch'), [])

    def test_commands_outside_clients_single_responses_tools_and_quick_asks_are_never_found(self):
        self.on()
        unlisted = {self.ids[name] for name in ('cli', 'mcp', 'generate', 'tool', 'quick')}
        for query in ('solar', 'aardvark', 'unlisted', 'solar aardvark'):
            with self.subTest(query=query):
                self.assertFalse(unlisted & set(self.found(query)))
        self.assertEqual(self.found('unlisted'), [])

    def test_each_word_is_a_prefix_and_every_word_is_needed(self):
        self.on()
        self.assertEqual(self.found('aard burr'), [self.ids['older']])
        self.assertEqual(self.found('sol old'), [self.ids['older']])
        self.assertEqual(self.found('aardvark nothinglikeit'), [])
        self.assertEqual(self.found('ardvark'), [])
        self.assertEqual(self.found('"aardv" OR --'), [])

    def test_a_query_under_two_characters_finds_nothing(self):
        self.on()
        self.runs.create_session(str(uuid.uuid4()), 'chat', 'S', at=self.tick())
        for query in ('', ' ', 's', ' s ', '%'):
            with self.subTest(query=query):
                self.assertEqual(search(query, self.path), [])
        self.assertTrue(self.found('so'))

    def test_a_title_found_is_not_given_again_for_a_message(self):
        self.on()
        found = search('solar', self.path)
        self.assertEqual([result.session_id for result in found], [self.ids['chat'], self.ids['older']])
        self.assertEqual(found[0].snippet, '')

    def test_at_most_ten_and_a_snippet_at_most_120_characters(self):
        self.on()
        for index in range(MOST + 2):
            self.session(f'many-{index}', f'Many {index}')
        self.assertEqual(self.found('many'), [self.ids[f'many-{index}'] for index in range(MOST + 1, 1, -1)])
        for index in range(MOST + 2):
            session = self.session(f'long-{index}', f'Long {index}')
            self.exchange(session, 'Lengthy ' + 'incomprehensibilities ' * 40, 'Fine.')
        found = search('lengthy', self.path)
        self.assertEqual(len(found), MOST)
        self.assertTrue(all(0 < len(result.snippet) <= SNIPPET for result in found))
        self.assertEqual(len(found[0].snippet), SNIPPET)

    def test_a_search_reads_a_bounded_number_of_matching_messages(self):
        self.on()
        first = self.session('first', 'Earliest')
        self.exchange(first, 'A kookaburra once', 'Yes.')
        busy = self.session('busy', 'Busy')
        self.exchange(busy, 'kookaburra again', 'kookaburra indeed')
        self.exchange(busy, 'and kookaburra', 'Yes.')
        self.assertEqual(self.found('kookaburra'), [self.ids['busy'], self.ids['first']])
        original = search_reader.MOST_ROWS
        self.addCleanup(setattr, search_reader, 'MOST_ROWS', original)
        search_reader.MOST_ROWS = 3
        self.assertEqual(self.found('kookaburra'), [self.ids['busy']], 'the three newest are all one session')

    # Sessions by id.

    def test_sessions_by_id_are_the_listed_window_sessions_only(self):
        asked = [self.ids[name] for name in ('cli', 'chat', 'mcp', 'generate', 'tool', 'decision', 'quick')]
        self.assertEqual(sessions(asked, self.path), [])
        self.switch(ENABLED)
        self.assertEqual(sessions([*asked, 'no-such-session', 7, self.ids['chat']], self.path),
                         [Result(self.ids['chat'], 'Solar chat', 'chat'),
                          Result(self.ids['decision'], 'Garden plans', 'decision')])
        self.assertEqual(sessions([], self.path), [])
        many = ['missing'] * 3 + [f'missing-{index}' for index in range(60)] + [self.ids['chat']]
        self.assertEqual(sessions(many, self.path), [], 'only the first fifty ids are looked at')

    # The version and the files.

    def test_another_version_finds_nothing(self):
        self.assertEqual(search_reader.SCHEMA_VERSION, len(database.MIGRATIONS) + 1)
        with self.db._get_conn() as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], search_reader.SCHEMA_VERSION)
        self.on()
        for offset in (-1, 1):
            with self.subTest(offset=offset):
                copy = self.copy(f'copy{offset}.db')
                self.assertTrue(self.found('solar', copy))
                conn = sqlite3.connect(copy)
                conn.execute(f'PRAGMA user_version={search_reader.SCHEMA_VERSION + offset}')
                conn.close()
                self.assertEqual(search('solar', copy), [])
                self.assertEqual(sessions([self.ids['chat']], copy), [])

    def test_no_database_finds_nothing_and_makes_no_file(self):
        missing = self.folder / 'none' / 'tureen.db'
        self.assertEqual(search('solar', str(missing)), [])
        self.assertEqual(sessions(['x'], str(missing)), [])
        self.assertFalse(missing.parent.exists())
        other = self.folder / 'other.db'
        self.assertEqual(search('solar', str(other)), [])
        self.assertFalse(other.exists())

    def test_a_file_that_is_no_database_finds_nothing(self):
        other = self.folder / 'other.db'
        other.write_bytes(b'not a database at all ' * 100)
        before = digest(other)
        with self.assertLogs('src.search_reader') as logged:
            self.assertEqual(search('solar', str(other)), [])
        self.assertEqual(len(logged.records), 1)
        self.assertEqual(digest(other), before)

    def test_a_search_leaves_the_database_and_its_log_unchanged(self):
        self.on()
        wal = self.path + '-wal'
        self.assertTrue(os.path.exists(wal))
        before = digest(self.path), digest(wal)
        self.assertTrue(self.found('solar'))
        self.assertTrue(self.found('aardvark'))
        self.assertEqual((digest(self.path), digest(wal)), before)
        self.db.close()
        self.assertFalse(os.path.exists(wal))
        before = digest(self.path)
        self.assertTrue(self.found('solar'))
        self.assertEqual(sessions([self.ids['chat']], self.path)[0].session_id, self.ids['chat'])
        self.assertEqual(digest(self.path), before)

    # Beside a writer.

    def test_a_search_beside_a_write_not_yet_committed_reads_the_earlier_snapshot(self):
        self.on()
        writer = sqlite3.connect(self.path, isolation_level=None)
        self.addCleanup(writer.close)
        writer.execute('BEGIN IMMEDIATE')
        writer.execute("INSERT INTO sessions(id,kind,title,created_at,updated_at) VALUES ('pending','chat','Solar pending',0,0)")
        writer.execute("INSERT INTO title_search(session_id,title) VALUES ('pending','Solar pending')")
        started = time.monotonic()
        self.assertEqual(self.found('solar'), [self.ids['chat'], self.ids['older']])
        self.assertLess(time.monotonic() - started, 1)
        writer.execute('COMMIT')
        self.assertEqual(self.found('solar'), ['pending', self.ids['chat'], self.ids['older']])

    def test_a_database_held_by_another_finds_nothing_and_logs_one_line(self):
        self.on()
        copy = self.copy()
        holder = sqlite3.connect(copy, isolation_level=None)
        self.addCleanup(holder.close)
        self.assertEqual(holder.execute('PRAGMA journal_mode=DELETE').fetchone()[0], 'delete')
        self.assertTrue(self.found('solar', copy))
        holder.execute('BEGIN EXCLUSIVE')
        started = time.monotonic()
        with self.assertLogs('src.search_reader') as logged:
            self.assertEqual(search('solar secret', copy), [])
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(len(logged.records), 1)
        self.assertIn('SQLITE_BUSY', logged.output[0])
        self.assertNotIn('secret', logged.output[0])
        self.assertNotIn(str(self.folder), logged.output[0])
        holder.execute('ROLLBACK')

    # Where the database is.

    def test_the_database_is_where_the_daemon_keeps_it(self):
        home = str(self.folder / 'home')
        for environ in ({'HOME': home}, {'HOME': home, 'XDG_DATA_HOME': ''},
                        {'HOME': home, 'XDG_DATA_HOME': str(self.folder / 'data')},
                        {'XDG_DATA_HOME': str(self.folder / 'data')}):
            with self.subTest(environ=environ):
                self.assertEqual(search_reader.database_path(environ),
                                 os.path.join(attach.data_folder(environ), search_reader.FILE))
        stored = re.search(r'self\.db_path: str = os\.path\.join\(self\.storage_dir, "([^"]+)"\)',
                           (ROOT / 'src' / 'storage.py').read_text())
        self.assertIsNotNone(stored)
        self.assertEqual(stored and stored.group(1), search_reader.FILE)


if __name__ == '__main__':
    unittest.main()
