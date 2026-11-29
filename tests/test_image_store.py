"""What is particular to images in storage: the old table kept until WP-40, a session's title, drafts in the run
store, and export from the log."""
import base64
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from legacy_schema import old_decision, old_decision_states, old_image, old_image_statuses, remove_media, remove_runs
from src import database, history
from src.database import DatabaseManager
from src.export import export_json, export_markdown
from src.engine import records as rec
from src.image_store import session_title
from src.providers import ProviderError
from src.records import ImageSettings, ModelTarget, has_saved_work
from test_image_run import ImageCase

PNG = base64.b64encode(b'\x89PNG\r\n\x1a\n image').decode()
JPEG = base64.b64encode(b'\xff\xd8\xff photo').decode()
GIF = base64.b64encode(b'GIF89a moving').decode()
WEBP = base64.b64encode(b'RIFF\0\0\0\0WEBPVP8 still').decode()
SVG = base64.b64encode(b'<svg xmlns="http://www.w3.org/2000/svg"></svg>').decode()
SETTINGS = ImageSettings(ModelTarget('host-1', 'https://openrouter.ai/api', 'painter/brush-2', 'Router'),
                         {'aspect_ratio': '16:9', 'n': 2, 'seed': 7})
# A chat answer with text beside three images, and what it cost.
ANSWER = {'choices': [{'message': {'content': 'Here is a lighthouse.', 'images': [
    {'image_url': {'url': f'data:{media_type};base64,{data}'}}
    for data, media_type in ((WEBP, 'image/webp'), (SVG, 'image/svg+xml'), (GIF, 'image/gif'))]}}],
    'id': 'gen-1', 'usage': {'cost': 0.0425}}


class ImageStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = str(Path(self.temp.name) / 'tureen.db')
        self.db = DatabaseManager(self.path)
        self.addCleanup(lambda: self.db.close())

    def count(self, table):
        with self.db._get_conn() as conn:
            return conn.execute(f'SELECT count(*) FROM {table}').fetchone()[0]

    def test_a_new_database_has_the_runs_table(self):
        with self.db._get_conn() as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 18)
            self.assertEqual([row[1] for row in conn.execute('PRAGMA table_info(image_runs)')],
                             ['id', 'session_id', 'position', 'output_id', 'options', 'target', 'status',
                              'result', 'error', 'created_at', 'finished_at'])
        self.assertIsNone(self.db.backup_path)

    def test_upgrade_from_version_14_keeps_what_was_saved(self):
        path = str(Path(self.temp.name) / 'old.db')
        old = DatabaseManager(path)
        old.chats.create_chat('chat', 'Saved chat', 1, 2, 'model')
        messages = [dict(uid='question', role='user', content='kept words', images=[PNG]),
                    dict(uid='answer', role='assistant', content='reply', response_metadata={'status': 'complete'})]
        old.chats.save_chat('chat', messages, options={'temperature': 0.5})
        old_decision(old, 'decision', 'decided', 'a state', {'spam': {'type': 'noul'}})
        old.workspace.save_draft(dict(id='draft', mode='chat', text='unsent', settings={}, revision=1))
        with old._get_conn() as conn:
            # What was saved, in the tables as version 14 had them.
            remove_runs(conn)
            remove_media(conn)
            conn.execute('DROP TABLE image_runs')
            conn.execute('PRAGMA user_version=14')
            conn.commit()
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 14)
            self.assertIsNone(conn.execute("SELECT 1 FROM sqlite_master WHERE name='image_runs'").fetchone())
        old.close()
        upgraded = DatabaseManager(path)
        self.addCleanup(upgraded.close)
        self.assertIn('.pre-v18-', upgraded.backup_path)
        with sqlite3.connect(upgraded.backup_path) as backup:
            self.assertEqual(backup.execute('PRAGMA user_version').fetchone()[0], 14)
            self.assertEqual(backup.execute("SELECT content FROM messages WHERE uid='question'").fetchone()[0], 'kept words')
        with upgraded._get_conn() as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 18)
        self.assertEqual(upgraded.chats.get_messages('chat', include_ids=True), messages)
        self.assertEqual(old_decision_states(upgraded, 'decided'), [('a state', 'running')])
        self.assertEqual(upgraded.workspace.get_draft('draft')['text'], 'unsent')
        self.assertEqual(upgraded.workspace.list_history('kept')[0]['match_uid'], 'question')
        with upgraded._get_conn() as conn:
            # Version 15 made the table; nothing writes it any more.
            self.assertTrue(conn.execute("SELECT 1 FROM sqlite_master WHERE name='image_runs'").fetchone())
        reopened = DatabaseManager(path)
        self.addCleanup(reopened.close)
        self.assertIsNone(reopened.backup_path)

    def test_a_failed_upgrade_leaves_version_14_and_a_backup(self):
        path = str(Path(self.temp.name) / 'old.db')
        with patch.object(database, 'MIGRATIONS', database.MIGRATIONS[:13]):
            DatabaseManager(path).close()
        broken = database.MIGRATIONS[:13] + [database.MIGRATIONS[13] + 'CREATE TABLE image_runs(id TEXT);']
        with patch.object(database, 'MIGRATIONS', broken):
            with self.assertRaises(database.DatabaseUpgradeError) as caught:
                DatabaseManager(path)
        self.assertTrue(Path(caught.exception.backup_path).exists())
        with sqlite3.connect(path) as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 14)
            self.assertIsNone(conn.execute("SELECT 1 FROM sqlite_master WHERE name='image_runs'").fetchone())
        DatabaseManager(path).close()

    def test_titles_come_from_the_first_line_of_the_prompt(self):
        self.assertEqual(session_title('  A lighthouse at dusk\nin watercolour'), 'A lighthouse at dusk')
        self.assertEqual(session_title('long ' * 20), ('long ' * 20)[:60])
        self.assertEqual(session_title(' \n'), 'Image')

    def test_a_draft_with_a_prompt_or_references_is_saved_work_and_an_untouched_one_is_not(self):
        settings = SETTINGS.to_stored()
        untouched = dict(id='untouched', mode='image', text='  ', settings=settings, revision=1)
        written = dict(id='written', mode='image', text='a red fox', settings=settings, revision=1)
        pictured = dict(id='pictured', mode='image', text='', settings=settings, images=[PNG], revision=1)
        self.assertFalse(has_saved_work(draft=untouched))
        for draft in (written, pictured):
            self.assertTrue(has_saved_work(draft=draft))
        for draft in (untouched, written):
            self.db.runs.save_draft(draft)
        self.db.runs.save_draft(pictured, [(base64.b64decode(PNG), 'image/png')])
        groups = history.sidebar_snapshot(self.db.connections)['groups']
        self.assertEqual({(row['id'], row['mode'], row['title']) for row in groups['drafts']},
                         {('written', 'image', 'a red fox'), ('pictured', 'image', '')})
        self.assertEqual(ImageSettings.from_stored(self.db.runs.get_draft('written')['settings']), SETTINGS)
        held, = self.db.runs.get_draft('pictured')['files']
        self.assertEqual((held['data'], held['media_type']), (base64.b64decode(PNG), 'image/png'))
        # Its reference is an artifact no run has taken, and goes with the draft.
        self.assertEqual({key: self.db.artifacts.get(held['id'])[key] for key in ('run_id', 'session_id')},
                         {'run_id': None, 'session_id': None})
        self.assertEqual([row['id'] for row in history.sidebar_snapshot(self.db.connections, 'red f')['groups']['drafts']],
                         ['written'])
        # Nothing is written to the old tables.
        self.assertEqual(self.count('legacy_drafts'), 0)

    def test_an_old_image_session_is_kept_and_not_read(self):
        old_image(self.db, 'run-1', 'session', 'A lighthouse at dusk')
        old_image(self.db, 'run-2', 'session', 'second', 'running')
        self.assertEqual(old_image_statuses(self.db, 'session'), [('A lighthouse at dusk', 'done'), ('second', 'running')])
        self.assertEqual(history.sidebar_snapshot(self.db.connections)['groups']['image'], [])


class ImageExportTests(ImageCase):
    """Export reads an image session from its log, and writes what it wrote when the runs had a table."""

    def setUp(self):
        super().setUp()
        self.db.chats.add_host('host-1', 'Router', 'http://127.0.0.1:9', False)
        self.generate_image.return_value = ANSWER
        options = {'aspect_ratio': '16:9', 'n': 2, 'seed': 7}
        entry = {'name': 'painter/brush-2', 'image_parameters': {
            'aspect_ratio': {'type': 'enum', 'values': ['16:9']}, 'n': {'type': 'range', 'min': 1, 'max': 4},
            'seed': {'type': 'boolean'}, 'input_references': {'type': 'range', 'min': 0, 'max': 2}}}
        self.list_image_models.return_value = [entry]
        first = self.made('A lighthouse at dusk\nin watercolour', [PNG, JPEG], host_id='host-1',
                          model='painter/brush-2', options=options)
        session = first['contextId']
        self.generate_image.side_effect = ProviderError('HTTP 404: No such model.')
        self.made('second', context_id=session, host_id='host-1', model='painter/brush-2')
        entered, _release = self.stalled()
        stopped = self.send('stopped', context_id=session, host_id='host-1', model='painter/brush-2', options=options)
        entered.wait(10)
        self.engine.cancel_task({'id': stopped['id']})
        self.reach(stopped['id'], rec.CANCELED)
        self.snapshot = self.storage.export_snapshot(session)

    def test_markdown_shows_each_run_with_its_prompt_settings_and_images(self):
        text = export_markdown(self.snapshot)
        lines = text.splitlines()
        self.assertEqual(lines[0], '# A lighthouse at dusk')
        self.assertEqual([line for line in lines if line.startswith('## ')],
                         [f'## Run {n} · painter/brush-2 · Router' for n in (1, 2, 3)])
        self.assertEqual([line for line in lines if line.startswith('Status: ')],
                         ['Status: done', 'Status: failed', 'Status: cancelled'])
        self.assertIn('### Prompt\n\nA lighthouse at dusk\nin watercolour\n\n'
                      f'![Reference 1](data:image/png;base64,{PNG})\n\n![Reference 2](data:image/jpeg;base64,{JPEG})\n', text)
        self.assertIn('### Settings\n\n- Aspect ratio: 16:9\n- Number of images: 2\n- Seed: 7\n', text)
        self.assertIn(f'### Result\n\nHere is a lighthouse.\n\n![Image 1](data:image/webp;base64,{WEBP})\n\n'
                      f'![Image 2](data:image/svg+xml;base64,{SVG})\n\n![Image 3](data:image/gif;base64,{GIF})\n', text)
        self.assertEqual([line for line in lines if line.startswith('Cost: ')], ['Cost: $0.042500'])
        self.assertEqual([line for line in lines if line.startswith('Error: ')], ['Error: HTTP 404: No such model.'])
        self.assertEqual((text.count('### Settings'), text.count('### Result')), (2, 1))

    def test_json_keeps_runs_whole(self):
        exported = json.loads(export_json(self.snapshot))['conversation']
        self.assertEqual(exported['kind'], 'image')
        self.assertEqual(exported['runs'], self.snapshot['runs'])
        self.assertEqual(exported['options'], self.snapshot['options'])
        self.assertEqual(exported['runs'][0]['images'][1], dict(data=SVG, media_type='image/svg+xml'))
        self.assertEqual(exported['runs'][0]['references'], [PNG, JPEG])
        self.assertEqual(exported['runs'][0]['result']['extra'], {'id': 'gen-1', 'usage': {'cost': 0.0425}})


class ImageSettingsTests(unittest.TestCase):
    def test_settings_survive_storage_and_read_what_is_missing_as_defaults(self):
        self.assertEqual(ImageSettings.from_stored(json.loads(json.dumps(SETTINGS.to_stored()))), SETTINGS)
        self.assertEqual(ImageSettings().to_stored(), dict(options={}))
        self.assertEqual(ImageSettings.from_stored(None), ImageSettings())
        self.assertEqual(ImageSettings.from_stored(dict(options=[], target='x')), ImageSettings())
        stored = SETTINGS.to_stored()
        stored['options']['n'] = 4
        self.assertEqual(SETTINGS.options['n'], 2)


if __name__ == '__main__':
    unittest.main()
