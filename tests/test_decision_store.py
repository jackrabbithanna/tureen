"""What is particular to decisions in storage: the old table kept until WP-40, a session's title, drafts in the
run store, and export from the log."""
import base64
import json
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from legacy_schema import remove_media, remove_runs
from src import database, history
from src.database import DatabaseManager
from src.decision_store import session_title
from src.engine import records as rec
from src.export import export_json, export_markdown
from src.providers import OllamaProvider, ProviderError
from src.records import DecisionSettings, ModelTarget, has_saved_work
from test_decision_run import DecisionCase

FIXTURES = Path(__file__).parent / 'fixtures'
PNG = base64.b64encode(b'\x89PNG\r\n\x1a\n image').decode()
QUESTIONS = {
    'billing': {'type': 'noul', 'instructions': 'Is this about billing?'},
    'tone': {'type': 'choice', 'criteria': {'angry': 'Hostile', 'calm': None, 'excited': 'Eager'}},
    'urgency': {'type': 'score', 'instructions': 'How soon?',
                'criteria': ['Can wait', 'Needs attention this week', 'Needs attention today']},
    'where': {'type': 'box', 'instructions': 'The logo'},
    'password': {'type': 'noul', 'instructions': 'Does it hold a password?'},
    'late': {'type': 'noul'},
    'odd': {'type': 'noul'},
}
SETTINGS = DecisionSettings(ModelTarget('host-1', 'https://openrouter.ai/api', 'typesafe/jev-1.14', 'Router'), QUESTIONS)
# A host that answers box questions about an image.
BOXES = replace(OllamaProvider.capabilities, decision_boxes=True, decision_images=True)


def result():
    raw = json.loads((FIXTURES / 'systemone_openrouter.json').read_text())
    raw['answers'].update(password={'type': 'refusal'}, odd={'type': 'noul', 'noul': 7})
    return raw


class DecisionStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = str(Path(self.temp.name) / 'tureen.db')
        self.db = DatabaseManager(self.path)
        self.addCleanup(lambda: self.db.close())

    def test_a_new_database_has_the_runs_table(self):
        with self.db._get_conn() as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 18)
            self.assertEqual([row[1] for row in conn.execute('PRAGMA table_info(decision_runs)')],
                             ['id', 'session_id', 'position', 'state_mode', 'questions', 'target', 'status',
                              'result', 'error', 'created_at', 'finished_at'])
        self.assertIsNone(self.db.backup_path)

    def test_upgrade_from_version_13_keeps_what_was_saved(self):
        path = str(Path(self.temp.name) / 'old.db')
        old = DatabaseManager(path)
        old.chats.create_chat('chat', 'Saved chat', 1, 2, 'model')
        messages = [dict(uid='question', role='user', content='kept words', images=[PNG]),
                    dict(uid='answer', role='assistant', content='reply', response_metadata={'status': 'complete'})]
        old.chats.save_chat('chat', messages, options={'temperature': 0.5})
        old.workspace.save_draft(dict(id='draft', mode='chat', text='unsent', settings={}, revision=1))
        with old._get_conn() as conn:
            # What was saved, in the tables as version 13 had them.
            remove_runs(conn)
            remove_media(conn)
            conn.execute('DROP TABLE image_runs')
            conn.execute('DROP TABLE decision_runs')
            conn.execute('PRAGMA user_version=13')
            conn.commit()
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 13)
            self.assertIsNone(conn.execute("SELECT 1 FROM sqlite_master WHERE name='decision_runs'").fetchone())
        old.close()
        upgraded = DatabaseManager(path)
        self.addCleanup(upgraded.close)
        self.assertIn('.pre-v18-', upgraded.backup_path)
        with sqlite3.connect(upgraded.backup_path) as backup:
            self.assertEqual(backup.execute('PRAGMA user_version').fetchone()[0], 13)
            self.assertEqual(backup.execute("SELECT content FROM messages WHERE uid='question'").fetchone()[0], 'kept words')
        with upgraded._get_conn() as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 18)
            # Version 14 made the table; nothing writes it any more.
            self.assertTrue(conn.execute("SELECT 1 FROM sqlite_master WHERE name='decision_runs'").fetchone())
        chat = upgraded.chats.get_chat('chat')
        self.assertEqual((chat['title'], chat['kind'], chat['options']), ('Saved chat', 'chat', {'temperature': 0.5}))
        self.assertEqual(upgraded.chats.get_messages('chat', include_ids=True), messages)
        self.assertEqual(upgraded.workspace.get_draft('draft')['text'], 'unsent')
        self.assertEqual(upgraded.workspace.list_history('kept')[0]['match_uid'], 'question')
        reopened = DatabaseManager(path)
        self.addCleanup(reopened.close)
        self.assertIsNone(reopened.backup_path)

    def test_a_failed_upgrade_leaves_version_13_and_a_backup(self):
        path = str(Path(self.temp.name) / 'old.db')
        with patch.object(database, 'MIGRATIONS', database.MIGRATIONS[:12]):
            DatabaseManager(path).close()
        broken = database.MIGRATIONS[:12] + [database.MIGRATIONS[12] + 'CREATE TABLE decision_runs(id TEXT);']
        with patch.object(database, 'MIGRATIONS', broken):
            with self.assertRaises(database.DatabaseUpgradeError) as caught:
                DatabaseManager(path)
        self.assertTrue(Path(caught.exception.backup_path).exists())
        with sqlite3.connect(path) as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 13)
            self.assertIsNone(conn.execute("SELECT 1 FROM sqlite_master WHERE name='decision_runs'").fetchone())
        DatabaseManager(path).close()

    def test_titles_come_from_the_state_or_the_question_names(self):
        json_state = '{\n  "ticket": 7,\n  "text": "' + 'long ' * 20 + '"\n}'
        self.assertEqual(session_title(json_state, 'json', QUESTIONS), ' '.join(json_state.split())[:60])
        self.assertEqual(session_title('  \n', 'text', QUESTIONS), ', '.join(QUESTIONS)[:60])
        self.assertEqual(session_title('First line\nsecond', 'text', QUESTIONS), 'First line')
        self.assertEqual(session_title('', 'text', {}), 'Decision')

    def test_a_draft_with_state_or_questions_is_saved_work_and_an_untouched_one_is_not(self):
        empty = DecisionSettings(SETTINGS.target).to_stored()
        untouched = dict(id='untouched', mode='decision', text='  ', settings=empty, revision=1)
        asked = dict(id='asked', mode='decision', text='', settings=SETTINGS.to_stored(), revision=1)
        written = dict(id='written', mode='decision', text='some state', settings=empty, revision=1)
        pictured = dict(id='pictured', mode='decision', text='', settings=empty, images=[PNG], revision=1)
        self.assertFalse(has_saved_work(draft=untouched))
        for draft in (asked, written, pictured):
            self.assertTrue(has_saved_work(draft=draft))
        for draft in (untouched, asked, written):
            self.db.runs.save_draft(draft)
        self.db.runs.save_draft(pictured, [(base64.b64decode(PNG), 'image/png')])
        groups = history.sidebar_snapshot(self.db.connections)['groups']
        self.assertEqual({row['id'] for row in groups['drafts']}, {'asked', 'written', 'pictured'})
        self.assertEqual({row['mode'] for row in groups['drafts']}, {'decision'})
        saved = self.db.runs.get_draft('asked')
        self.assertEqual(DecisionSettings.from_stored(saved['settings']), SETTINGS)
        held, = self.db.runs.get_draft('pictured')['files']
        self.assertEqual((held['data'], held['media_type']), (base64.b64decode(PNG), 'image/png'))
        # Its image is an artifact no run has taken, and goes with the draft.
        self.assertEqual({key: self.db.artifacts.get(held['id'])[key] for key in ('run_id', 'session_id')},
                         {'run_id': None, 'session_id': None})
        self.assertEqual([row['id'] for row in history.sidebar_snapshot(self.db.connections, 'some st')['groups']['drafts']],
                         ['written'])
        # An older revision does not replace a newer one, and a discard of an older revision keeps the newer.
        self.assertFalse(self.db.runs.save_draft(dict(written, text='older', revision=0)))
        self.assertFalse(self.db.runs.delete_draft('written', 0))
        self.assertEqual(self.db.runs.get_draft('written')['text'], 'some state')
        self.assertTrue(self.db.runs.delete_draft('pictured'))
        self.assertIsNone(self.db.artifacts.get(held['id']))
        # A draft of a session that is gone is not saved.
        self.assertFalse(self.db.runs.save_draft(dict(written, id='late', session_id='gone')))


class DecisionExportTests(DecisionCase):
    """Export reads a decision session from its log, and writes what it wrote when the runs had a table."""

    def setUp(self):
        super().setUp()
        self.db.chats.add_host('host-1', 'Router', 'http://127.0.0.1:9', False)
        self.decide.return_value = result()
        with patch.object(OllamaProvider, 'capabilities', BOXES):
            first = self.decided('The invoice was charged twice.\nPlease refund.', [PNG], host_id='host-1',
                                 model='typesafe/jev-1.14', questions=QUESTIONS)
            session = first['contextId']
            self.decide.side_effect = ProviderError('HTTP 404: No such model.')
            self.decided('{"a": "x|y"}', [PNG], session, host_id='host-1', model='typesafe/jev-1.14',
                         questions=QUESTIONS, mode='json')
            entered = self.stalled()
            stopped = self.send('stopped', [PNG], session, host_id='host-1', model='typesafe/jev-1.14',
                                questions=QUESTIONS)
            entered.wait(10)
            self.engine.cancel_task({'id': stopped['id']})
            self.reach(stopped['id'], rec.CANCELED)
        self.snapshot = self.storage.export_snapshot(session)

    def test_markdown_shows_each_run_with_its_questions_and_answers(self):
        text = export_markdown(self.snapshot)
        lines = text.splitlines()
        self.assertEqual(lines[0], '# The invoice was charged twice.')
        self.assertEqual([line for line in lines if line.startswith('## ')],
                         [f'## Run {n} · typesafe/jev-1.14 · Router' for n in (1, 2, 3)])
        self.assertEqual([line for line in lines if line.startswith('Status: ')],
                         ['Status: done', 'Status: failed', 'Status: cancelled'])
        self.assertIn('The invoice was charged twice.\nPlease refund.\n\n![Attachment 1](data:image/png;base64,' + PNG + ')', text)
        self.assertIn('```json\n{"a": "x|y"}\n```', text)
        self.assertIn('**billing** (noul)\n\nIs this about billing?\n', text)
        self.assertIn('**tone** (choice)\n\n- angry: Hostile\n- calm: null\n- excited: Eager\n', text)
        self.assertIn('**urgency** (score)\n\nHow soon?\n\n- 0: Can wait\n- 1: Needs attention this week\n- 2: Needs attention today\n', text)
        self.assertIn('**where** (box)\n\nThe logo\n', text)
        self.assertEqual([line for line in lines if line.startswith('| ')], [
            '| Question | Type | Answer | Confidence | Details |',
            '| billing | noul | 99.3% yes |  |  |',
            '| tone | choice | calm | 67.8% | Probabilities: calm 89.1%, angry 10.8%, excited 0.2% |',
            '| urgency | score | 1.54 | 26.4% | Legend: 0 = Can wait; 1 = Needs attention this week; 2 = Needs attention today'
            '<br>Probabilities: 2 57.8%, 1 38.4%, 0 3.8% |',
            '| where | box | top 0.160, bottom 0.620, left 0.170, right 0.700 | 76.0% |  |',
            '| password | refusal | Refused |  |  |',
            '| late | missing | No answer |  |  |',
            '| odd | invalid | Invalid answer |  | {"type": "noul", "noul": 7} |'])
        self.assertIn('Model: typesafe/jev-1.14 · Input tokens: 449 · Output tokens: 0 · Cost: $0.000449', text)
        self.assertEqual([line for line in lines if line.startswith('Error: ')], ['Error: HTTP 404: No such model.'])
        self.assertEqual(text.count('### Answers'), 1)

    def test_markdown_reports_a_result_that_cannot_be_read(self):
        self.snapshot['runs'][0]['result'] = {'model': 'x'}
        self.assertIn('Error: The response has no answers.', export_markdown(self.snapshot))

    def test_json_keeps_runs_whole(self):
        exported = json.loads(export_json(self.snapshot))['conversation']
        self.assertEqual(exported['kind'], 'decision')
        self.assertEqual(exported['runs'], self.snapshot['runs'])
        self.assertIn('password', exported['runs'][0]['questions'])
        self.assertIn('password', exported['runs'][0]['result']['answers'])
        self.assertIn('password', exported['options']['questions'])
        self.assertEqual(exported['runs'][0]['images'], [PNG])


class DecisionSettingsTests(unittest.TestCase):
    def test_settings_survive_storage_and_read_what_is_missing_as_defaults(self):
        self.assertEqual(DecisionSettings.from_stored(json.loads(json.dumps(SETTINGS.to_stored()))), SETTINGS)
        self.assertEqual(DecisionSettings().to_stored(), dict(questions={}, state_mode='text'))
        self.assertEqual(DecisionSettings.from_stored(None), DecisionSettings())
        self.assertEqual(DecisionSettings.from_stored(dict(questions=[], state_mode='xml', target='x', _configured=True)),
                         DecisionSettings())
        stored = SETTINGS.to_stored()
        stored['questions']['billing']['type'] = 'box'
        self.assertEqual(SETTINGS.questions['billing']['type'], 'noul')


if __name__ == '__main__':
    unittest.main()
