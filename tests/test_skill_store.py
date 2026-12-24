"""The store of what the person said of each skill outside a project (step 13, WP-296, `skill_store`): the table as
written, what a row keeps through each thing said, today's hash only on a yes, scripts never carried over to files that have changed, what the
table refuses; and that `engine.own`'s written-out names are `skills.places`' and the table's."""
import os
import re
import sqlite3
import tempfile
import unittest

from src import skill_store
from src.database import MIGRATIONS, DatabaseManager
from src.engine import own
from src.skills import places

OLD, NEW = 'a' * 64, 'b' * 64


class StoreTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-skills-')
        self.addCleanup(temp.cleanup)
        self.folder = temp.name
        self.db = DatabaseManager(os.path.join(temp.name, 'tureen.db'))
        self.addCleanup(self.db.close)
        self.store = self.db.skills

    def test_a_new_database_has_the_table_as_written(self):
        with self.db._get_conn() as conn:
            sql = conn.execute("SELECT sql FROM sqlite_master WHERE name='skills'").fetchone()[0]
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], len(MIGRATIONS) + 1)
        # Version 41's text, and version 44's two columns and version 45's one in it.
        self.assertEqual(re.sub(', installed_hash .*, installed_at REAL, update_state .*json_valid.update_state..', '', sql),
                         skill_store.TABLE)
        self.assertEqual(self.store.rows(), [])
        # The library is in the store's own folder, and is not made by looking for it.
        self.assertEqual(self.store.library, os.path.join(self.folder, 'skills'))
        self.assertFalse(os.path.exists(self.store.library))

    def test_the_places_are_written_out_alike_in_the_table_the_calls_and_the_walk(self):
        self.assertEqual(own.SKILL_PLACES, places.CODES)
        self.assertEqual(own.SKILL_PLACE_STATES, places.STATES)
        for code in places.CODES:
            path = '/srv/skills' if code == places.FOLDER else ''
            self.assertEqual(self.store.say(code, 'sums', path, on=True, files=OLD)['place'], code)
        self.assertEqual(len(self.store.rows()), len(places.CODES))

    def test_what_is_said_is_kept_and_what_is_not_stays(self):
        made = self.store.say('agents', 'sums', on=True, files=OLD, at=10.0)
        self.assertEqual(made, {'place': 'agents', 'path': '', 'name': 'sums', 'is_on': True, 'switched_at': 10.0,
                                'scripts': False, 'hash': OLD, 'source': {}, 'findings': [], 'check_version': 0,
                                'installed_hash': '', 'installed_at': None, 'update_state': None})
        made = self.store.say('agents', 'sums', scripts=True, files=OLD, at=20.0)
        self.assertEqual((made['is_on'], made['switched_at'], made['scripts']), (True, 10.0, True))
        made = self.store.say('agents', 'sums', on=False, files=OLD, at=30.0)
        self.assertEqual((made['is_on'], made['switched_at'], made['scripts']), (False, 30.0, True))
        # The same name in another place, and in two further folders, are other rows.
        self.store.say('folder', 'sums', '/one', on=True, files=OLD)
        self.store.say('folder', 'sums', '/two', on=False, files=OLD)
        self.assertEqual([(row['place'], row['path'], row['is_on']) for row in self.store.rows()],
                         [('agents', '', False), ('folder', '/one', True), ('folder', '/two', False)])

    def test_scripts_alone_leave_a_skill_as_its_place_has_it_and_never_switched(self):
        made = self.store.say('agents', 'sums', scripts=True, files=OLD)
        self.assertEqual((made['is_on'], made['switched_at'], made['scripts']), (False, None, True))

    def test_scripts_allowed_for_other_files_are_not_allowed_for_these_unless_said(self):
        self.store.say('agents', 'sums', on=True, scripts=True, files=OLD)
        made = self.store.say('agents', 'sums', on=True, files=NEW)
        self.assertEqual((made['hash'], made['scripts']), (NEW, False))
        # Nor by the old files coming back.
        self.assertFalse(self.store.say('agents', 'sums', on=True, files=OLD)['scripts'])
        self.assertTrue(self.store.say('agents', 'sums', scripts=True, files=NEW)['scripts'])

    def test_an_installed_skill_is_on_and_a_replacement_keeps_the_switch_and_nothing_else(self):
        finding = {'code': 'html_comment', 'level': 'warning', 'file': 'a.md', 'line': 1, 'facts': {'count': 1}}
        kept = dict(source={'kind': 'zip', 'name': 'a.zip'}, findings=[finding], check_version=1)
        made = self.store.installed('sums', files=OLD, scripts=True, replaced=False, at=10.0, **kept)
        self.assertEqual(made, {'place': 'library', 'path': '', 'name': 'sums', 'is_on': True, 'switched_at': 10.0,
                                'scripts': True, 'hash': OLD, 'installed_hash': OLD, 'installed_at': 10.0,
                                'update_state': None, **kept})
        # What is said after changes none of what it was as installed.
        made = self.store.say('library', 'sums', on=False, scripts=True, files=NEW, at=20.0)
        self.assertEqual((made['hash'], made['installed_hash'], made['installed_at'], made['findings']), (NEW, OLD, 10.0, [finding]))
        made = self.store.installed('sums', files=NEW, scripts=False, replaced=True, at=30.0, source={}, findings=[],
                                    check_version=2)
        self.assertEqual(made, {'place': 'library', 'path': '', 'name': 'sums', 'is_on': False, 'switched_at': 20.0,
                                'scripts': False, 'hash': NEW, 'installed_hash': NEW, 'installed_at': 30.0, 'source': {},
                                'findings': [], 'check_version': 2, 'update_state': None})
        # A row left by a folder that is gone says nothing of a new one; one replaced that had none was off, and the new one is.
        self.assertTrue(self.store.installed('sums', files=OLD, scripts=False, replaced=False, **kept)['is_on'])
        made = self.store.installed('poems', files=OLD, scripts=False, replaced=True, **kept)
        self.assertEqual((made['is_on'], made['switched_at']), (False, None))
        # Replaced again, it is as it was; switched on, it stays on.
        self.assertFalse(self.store.installed('poems', files=NEW, scripts=False, replaced=True, **kept)['is_on'])
        self.store.say('library', 'poems', on=True, files=NEW)
        self.assertTrue(self.store.installed('poems', files=OLD, scripts=False, replaced=True, **kept)['is_on'])

    def test_what_a_check_found_is_kept_where_the_source_is_the_one_asked_about(self):
        source, found = {'kind': 'github', 'commit': 'c'}, {'state': 'current', 'checked': 5.0}
        self.assertIsNone(self.store.checked('sums', source, found))
        kept = {'files': OLD, 'scripts': False, 'findings': [], 'check_version': 1}
        self.store.installed('sums', source=source, replaced=False, **kept)
        self.assertEqual(self.store.checked('sums', source, path_commit='p')['source'], {**source, 'pathCommit': 'p'})
        self.assertIsNone(self.store.checked('sums', source, found))
        source['pathCommit'] = 'p'
        self.assertEqual(self.store.checked('sums', source, found)['update_state'], found)
        self.assertEqual(self.store.say('library', 'sums', on=False)['update_state'], found)
        self.assertIsNone(self.store.installed('sums', source=source, replaced=True, **kept)['update_state'])
        self.store.checked('sums', source, found)
        self.store.forget('library', 'sums')
        self.assertIsNone(self.store.say('library', 'sums', on=True, files=OLD)['update_state'])

    def test_what_was_said_of_a_removed_skill_is_dropped_and_of_no_other(self):
        for place, path in (('library', ''), ('agents', ''), ('folder', '/one'), ('folder', '/two')):
            self.store.say(place, 'sums', path, on=True, scripts=True, files=OLD)
        self.store.say('library', 'poems', on=True, files=OLD)
        self.assertTrue(self.store.forget('library', 'sums'))
        self.assertFalse(self.store.forget('library', 'sums'))
        self.assertTrue(self.store.forget('folder', 'sums', '/one'))
        self.assertEqual([(row['place'], row['path'], row['name']) for row in self.store.rows()],
                         [('agents', '', 'sums'), ('folder', '/two', 'sums'), ('library', '', 'poems')])

    def test_the_hash_of_today_is_kept_only_where_the_person_says_yes(self):
        for said, hash, scripts in ((dict(on=True), NEW, False), (dict(on=False), OLD, True),
                                    (dict(scripts=True), NEW, True), (dict(scripts=False), OLD, False),
                                    (dict(on=False, scripts=True), NEW, True),
                                    (dict(on=True, scripts=False), NEW, False)):
            with self.subTest(said=said):
                self.store.say('agents', 'sums', on=True, scripts=True, files=OLD)
                made = self.store.say('agents', 'sums', files=NEW, **said)
                self.assertEqual((made['hash'], made['scripts']), (hash, scripts))
        # A new row has none where nothing was said yes to.
        self.assertEqual(self.store.say('agents', 'off', on=False, files=NEW)['hash'], '')
        self.assertEqual(self.store.say('agents', 'not', scripts=False, files=NEW)['hash'], '')

    def test_the_table_refuses_what_is_no_row(self):
        for said in (dict(place='elsewhere', name='x'), dict(place='agents', name=''),
                     dict(place='agents', name='x', path='/a'), dict(place='folder', name='x'),
                     dict(place='agents', name='x', files='short'),
                     dict(place='agents', name='x', scripts=True, files='')):
            with self.subTest(said=said), self.assertRaises(sqlite3.IntegrityError):
                self.store.say(**{'files': OLD, 'on': True, **said})
        self.assertEqual(self.store.rows(), [])


if __name__ == '__main__':
    unittest.main()
