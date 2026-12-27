"""A saved agent's document, format 1 (step 11, WP-271, `agent.saved`): each check it passes when it is put or imported,
each refusal naming its field; and the store (`agent_store`): put, read, renamed, listed and deleted, a name one
whatever its case. The engine's calls on it are `test_agent_calls`'s."""
import copy
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.agent import presets, recipe, saved
from src.agent_store import NameTaken
from src.database import DatabaseManager
from src.search_reader import SCHEMA_VERSION
from tool_kit import KitTool, Look, Take, _object, kit_registry


class OsRead(KitTool):
    """Stands for an OS tool: registered under the source `os`, a tool for files and commands."""
    name, title = 'read', 'Read File'
    description = 'Read a file.'
    input_schema = _object({'path': {'type': 'string'}}, ['path'])


class Spawn(KitTool):
    """Stands for one of an agent's loop's own tools: registered under the source `agents`."""
    name, title = 'spawn_agent', 'Spawn Agent'
    description = 'Start a sub-agent.'
    input_schema = _object({'task': {'type': 'string'}}, ['task'])


AGENT = {
    'format': 1, 'name': 'Reviewer', 'description': 'Reads a change\nand says what is wrong.',
    'target': {'hostId': 'a41d', 'model': 'one'}, 'thinking': True, 'system': 'Be exact.\nBe brief.',
    'tools': ['kit_read', 'read', 'spawn_agent'], 'agentRecipes': ['summarise a page'],
    'roles': {'writer': {'hostId': 'a41d', 'model': 'one'}, 'orchestrator': None},
    'allowedModels': [{'hostId': 'a41d', 'model': None}],
    'skills': {'on': True, 'choices': {'sums': 'always', 'tidy': 'off', 'nowhere': 'choose'}},
    'settings': {'limits.max_turns': 5, 'approval.read': 'always'},
}
PROMPT = {'format': 1, 'name': 'Summarise a page', 'prompt': 'Summarise it in three lines.'}
STEPS = {'format': 1, 'name': 'Replay', 'steps': [{'tool': 'kit_read', 'args': {'key': 'notes'}}]}


def changed(document, **parts):
    made = copy.deepcopy(document)
    for name, value in parts.items():
        if value is None:
            made.pop(name, None)
        else:
            made[name] = value
    return made


class Fixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-saved-agent-')
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.path = str(self.folder / 'tureen.db')
        self.db = DatabaseManager(self.path)
        self.addCleanup(self.db.close)
        self.settings = self.db.settings
        for host_id, name in (('a41d', 'Local'), ('b52e', 'OpenRouter')):
            self.db.hosts.add_host(host_id, name, 'http://127.0.0.1:9', False)
        self.tools = kit_registry([Look(), Take()])
        self.tools.register('os', [OsRead()])
        self.tools.register(presets.AGENTS, [Spawn()])
        self.db.recipes.put(PROMPT)
        self.db.recipes.put(STEPS)

    def found(self, document, imported=False):
        return saved.check(document, self.tools, self.settings, self.db.recipes, imported)

    def refused(self, document, field, words, imported=False, alone=True):
        """The document is refused at `field`, in a finding whose message names the field and holds `words`; with
        `alone`, that is the one finding."""
        found = self.found(document, imported)
        fields = {item['field']: item['message'] for item in found}
        self.assertIn(field, fields, found)
        self.assertTrue(fields[field].startswith(f'{field}: '), fields[field])
        self.assertIn(words, fields[field])
        if alone:
            self.assertEqual([item['field'] for item in found], [field], found)
        return found


class CheckTests(Fixture):
    def test_an_agent_with_every_field_passes_put_and_imported_and_the_least_is_a_format_and_a_name(self):
        self.assertEqual(saved.FORMAT, 1)
        self.assertEqual(self.found(AGENT), [])
        self.assertEqual(self.found(AGENT, imported=True), [])
        self.assertEqual(self.found({'format': 1, 'name': 'Plain'}), [])
        # Without the stores, only its shape is checked.
        self.assertEqual(saved.check(changed(AGENT, tools=['nothing'], agentRecipes=['nothing'])), [])

    def test_the_format_is_needed_and_a_newer_one_is_refused_in_an_agent_s_words(self):
        self.refused(changed(AGENT, format=None), 'format', 'needed')
        for given in ('1', 1.0, True, 0):
            with self.subTest(format=given):
                self.refused(changed(AGENT, format=given), 'format', 'whole number')
        self.assertEqual(self.found(changed(AGENT, format=2, someday={'new': 'field'})), [{
            'field': 'format', 'message': 'format: this agent was made by a newer version of Tureen (format 2). Update '
                                          'Tureen to use it.'}])

    def test_a_field_it_has_not_is_refused_naming_it_a_folder_a_task_a_kind_and_a_preset_among_them(self):
        for name, value in (('folder', '/home/someone'), ('folders', ['/']), ('task', 'Fix it.'), ('kind', 'agent'),
                            ('preset', 'agent'), ('prompt', 'Go.'), ('steps', []), ('variables', []),
                            ('whenUnattended', 'fail'), ('targt', {})):
            with self.subTest(field=name):
                found = self.refused(changed(AGENT, **{name: value}), name, 'no such field')
                self.assertEqual(found[0]['message'], f'{name}: an agent has no such field.')
        self.assertEqual(saved.check('an agent'), [{'field': 'agent', 'message': 'agent: must be a JSON object.'}])

    def test_what_it_chooses_of_skills_is_checked_for_its_form_alone(self):
        for given in ({}, {'on': False}, {'choices': {}}, {'choices': {'not-here': 'always'}},
                      {'choices': {f's{n}': 'off' for n in range(500)}}):
            for imported in (False, True):
                with self.subTest(skills=str(given)[:60], imported=imported):
                    self.assertEqual(self.found(changed(AGENT, skills=given), imported), [])
        for given, field, words in (
                (['sums'], 'skills', 'object'), ({'on': 1}, 'skills.on', 'true or false'),
                ({'names': []}, 'skills.names', 'no such field'), ({'choices': ['sums']}, 'skills.choices', 'object'),
                ({'choices': {'sums': 'on'}}, 'skills.choices.sums', 'must be off, choose or always.'),
                ({'choices': {'.sums': 'off'}}, 'skills.choices..sums', 'must be a skill’s name'),
                ({'choices': {f's{n}': 'off' for n in range(501)}}, 'skills.choices', '500')):
            with self.subTest(skills=str(given)[:60]):
                self.refused(changed(AGENT, skills=given), field, words)

    def test_its_thinking_is_true_false_a_level_or_the_model_s_default(self):
        for given in (True, False, 'default', 'low', 'medium', 'high', 'max'):
            for imported in (False, True):
                with self.subTest(thinking=given, imported=imported):
                    self.assertEqual(self.found(changed(AGENT, thinking=given), imported), [])
        for given in ('huge', 'High', '', 1, 0, ['high']):
            with self.subTest(thinking=given):
                self.refused(changed(AGENT, thinking=given), 'thinking',
                             'must be true, false, default, low, medium, high or max.')
        found = self.found({**AGENT, 'thinking': None})
        self.assertEqual([item['field'] for item in found], ['thinking'])

    def test_the_name_is_one_line_of_text_and_the_words_text(self):
        self.refused(changed(AGENT, name=None), 'name', 'needed')
        self.refused(changed(AGENT, name=' '), 'name', 'empty')
        self.refused(changed(AGENT, name='Two\nlines'), 'name', 'one line')
        self.refused(changed(AGENT, name='x' * 101), 'name', 'at most 100 characters')
        self.refused(changed(AGENT, description=['words']), 'description', 'text')
        self.refused(changed(AGENT, system=5), 'system', 'text')
        self.refused(changed(AGENT, system='Be\u202e exact.'), 'system', 'hidden character, U+202E')
        # Null is not text: a request's `system` is text, and a description is text or absent.
        for field in ('system', 'description'):
            with self.subTest(field=field):
                document = changed(AGENT)
                document[field] = None
                found = self.refused(document, field, 'text')
                self.assertEqual(found[0]['message'], f'{field}: must be text.')

    def test_the_built_in_agent_s_name_is_reserved_in_english_and_in_the_running_language(self):
        for name in ('Agent', 'agent', 'AGENT', 'Small Model', 'small model'):
            with self.subTest(name=name):
                found = self.refused(changed(AGENT, name=name), 'name', 'built-in')
                self.assertEqual(found[0]['message'], f'name: {name} is a built-in agent’s name. Choose another.')
                self.refused(changed(AGENT, name=name), 'name', 'built-in', imported=True)
        self.assertEqual(self.found(changed(AGENT, name='Agents')), [])
        with patch.object(saved, '_', lambda text: {'Agent': 'Agente'}.get(text, text)):
            self.refused(changed(AGENT, name='AGENTE'), 'name', 'built-in')
            self.refused(changed(AGENT, name='agent'), 'name', 'built-in')

    def test_the_target_is_a_host_and_a_model_on_a_host_there_is(self):
        self.refused(changed(AGENT, target='a41d/one'), 'target', 'object of hostId and model')
        self.refused(changed(AGENT, target={'hostId': 'a41d'}), 'target', 'object of hostId and model')
        self.refused(changed(AGENT, target={'hostId': 'a41d', 'model': None}), 'target', 'each be text')
        self.refused(changed(AGENT, target={'hostId': 'gone', 'model': 'one'}), 'target',
                     'names a host that does not exist')

    def test_tools_are_each_a_tool_an_agent_s_run_may_name_once(self):
        found = self.refused(changed(AGENT, tools=['kit_read', 'nothing']), 'tools[2]', 'no tool named nothing')
        self.assertEqual(found[0]['message'], 'tools[2]: there is no tool named nothing.')
        self.refused(changed(AGENT, tools=['kit_read', 'kit_read']), 'tools[2]', 'named twice')
        self.refused(changed(AGENT, tools=['kit_read', 3]), 'tools[2]', 'text')
        self.refused(changed(AGENT, tools='kit_read'), 'tools', 'list')
        # The file tools and the loop's own are an agent's: no folder is needed to name them.
        self.assertEqual(self.found(changed(AGENT, tools=['read', 'spawn_agent', 'kit_take'])), [])
        self.assertEqual(self.found(changed(AGENT, tools=[])), [])

    def test_agent_recipes_are_saved_prompt_recipes_named_once_whatever_their_case(self):
        self.assertEqual(self.found(changed(AGENT, agentRecipes=['Summarise a page'])), [])
        found = self.refused(changed(AGENT, agentRecipes=['Nothing']), 'agentRecipes[1]', 'no saved prompt recipe')
        self.assertEqual(found[0]['message'], 'agentRecipes[1]: there is no saved prompt recipe named Nothing.')
        # A recipe of steps is no sub-agent's.
        self.refused(changed(AGENT, agentRecipes=['Replay']), 'agentRecipes[1]', 'no saved prompt recipe named Replay')
        self.refused(changed(AGENT, agentRecipes=['Summarise a page', 'SUMMARISE A PAGE']), 'agentRecipes[2]',
                     'named twice')
        self.refused(changed(AGENT, agentRecipes=['']), 'agentRecipes[1]', 'text')
        self.refused(changed(AGENT, agentRecipes={'Summarise a page': True}), 'agentRecipes', 'list')

    def test_roles_and_allowed_models_are_formed_as_a_session_s(self):
        self.refused(changed(AGENT, roles={'poet': None}), 'roles.poet', 'no role named poet')
        # The planner is a built-in role (WP-289): an agent may bind it.
        self.assertEqual(self.found(changed(AGENT, roles={'planner': {'hostId': 'a41d', 'model': 'one'}})), [])
        self.refused(changed(AGENT, roles={'writer': {'hostId': 'a41d'}}), 'roles.writer', 'hostId and model')
        self.refused(changed(AGENT, roles={'writer': {'hostId': 'gone', 'model': 'one'}}), 'roles.writer',
                     'names a host that does not exist')
        self.refused(changed(AGENT, roles=['writer']), 'roles', 'object')
        self.refused(changed(AGENT, allowedModels=[{'host': 'a41d'}]), 'allowedModels[1]', 'hostId and model')
        self.refused(changed(AGENT, allowedModels=[{'hostId': None, 'model': 'one'}]), 'allowedModels[1]',
                     'model on no host')
        self.refused(changed(AGENT, allowedModels=[{'hostId': 'gone', 'model': None}]), 'allowedModels[1]',
                     'names a host that does not exist')

    def test_autocompact_is_carried_for_a_run_s_agents_and_for_chats(self):
        for key in ('agent.autocompact', 'chat.autocompact'):
            for value in (True, False):
                with self.subTest(key=key, value=value):
                    self.assertFalse(self.found(changed(AGENT, settings={key: value})))
            self.refused(changed(AGENT, settings={key: 'on'}), f'settings.{key}', '')

    def test_the_model_that_writes_summaries_is_the_person_s_own_agent_s_and_not_an_imported_one_s(self):
        for value in ({'hostId': 'a41d', 'model': 'one'}, None):
            document = changed(AGENT, settings={'agent.summary_model': value})
            self.assertEqual(self.found(document), [])
            self.refused(document, 'settings.agent.summary_model', 'yours alone to set', imported=True)

    def test_a_setting_is_one_a_session_may_hold(self):
        self.refused(changed(AGENT, settings={'approval.wait_seconds': 10}), 'settings.approval.wait_seconds',
                     'only be set in Preferences')
        self.refused(changed(AGENT, settings={'limits.max_turns': 'five'}), 'settings.limits.max_turns', 'number')
        self.refused(changed(AGENT, settings={'limits.nothing': 1}), 'settings.limits.nothing', 'no setting')
        self.refused(changed(AGENT, settings=[5]), 'settings', 'object')


class ImportedTests(Fixture):
    """One from elsewhere only narrows and tightens what every profile a run of it may have allows; the same document
    is the person's own when put."""

    def test_a_looser_setting_is_refused_on_import_and_kept_when_put(self):
        self.settings.set('limits.max_turns', 4, 'agent')
        looser = changed(AGENT, settings={'limits.max_turns': 9})
        self.assertEqual(self.found(looser), [])
        self.refused(looser, 'settings.limits.max_turns', 'can only be made stricter', imported=True)
        self.assertEqual(self.found(changed(AGENT, settings={'limits.max_turns': 3}), imported=True), [])

    def test_plan_first_may_be_switched_on_by_an_import_and_not_off(self):
        # WP-285: a switch that only tightens on. Switched off where a profile has it on, an import is refused.
        on, off = changed(AGENT, settings={'approval.plan_first': True}), changed(AGENT, settings={'approval.plan_first': False})
        self.assertEqual(self.found(on, imported=True), [])
        self.assertEqual(self.found(off, imported=True), [])
        self.settings.set('approval.plan_first', True, 'cli')
        self.refused(off, 'settings.approval.plan_first', 'can only be made stricter', imported=True)
        self.assertEqual(self.found(off), [])
        self.assertEqual(self.found(on, imported=True), [])

    def test_a_wider_allowed_model_is_refused_on_import_and_kept_when_put(self):
        self.settings.set_allowed_models('agent', [('a41d', None)])
        wider = changed(AGENT, allowedModels=[{'hostId': 'a41d', 'model': None}, {'hostId': 'b52e', 'model': None}])
        self.assertEqual(self.found(wider), [])
        found = self.refused(wider, 'allowedModels[2]', 'may only narrow', imported=True)
        self.assertEqual(found[0]['message'], 'allowedModels[2]: allows what the allowed models do not, and an imported '
                                              'agent may only narrow them.')

    def test_a_role_or_target_on_a_model_not_allowed_is_refused_on_import_and_kept_when_put(self):
        self.settings.set_allowed_models('agent', [('b52e', None)])
        document = changed(AGENT, allowedModels=None)
        self.assertEqual(self.found(document), [])
        found = self.found(document, imported=True)
        self.assertEqual(found, [
            {'field': 'target', 'message': 'target: names a model this agent may not use.'},
            {'field': 'roles.writer', 'message': 'roles.writer: binds the role to a model this agent may not use.'}])
        # Its own allowed models narrow it too.
        self.settings.set_allowed_models('agent', [(None, None)])
        narrowed = changed(AGENT, allowedModels=[{'hostId': 'b52e', 'model': None}])
        self.assertEqual(self.found(narrowed), [])
        self.assertEqual([item['field'] for item in self.found(narrowed, imported=True)], ['target', 'roles.writer'])

    def test_each_run_profile_narrows_an_import_and_a_finding_is_given_once(self):
        """A setting, an allowed model, a role's binding or the target fine for one profile a run may have and not for
        the other, either way round, refuses the import, naming the field; strict for both, it is said once."""
        self.assertEqual(saved.RUN_PROFILES, ('agent', 'cli'))
        cases = {
            'settings.limits.max_tool_calls': changed(AGENT, settings={'limits.max_tool_calls': 4}),
            'allowedModels[1]': changed(AGENT, allowedModels=[{'hostId': 'b52e', 'model': None}], target=None,
                                        roles=None),
            'roles.writer': changed(AGENT, allowedModels=None, target=None,
                                    roles={'writer': {'hostId': 'b52e', 'model': 'two'}}),
            'target': changed(AGENT, allowedModels=None, roles=None, target={'hostId': 'b52e', 'model': 'two'}),
        }
        for strict in (('agent',), ('cli',), ('agent', 'cli')):
            for profile in saved.RUN_PROFILES:
                self.settings.clear('limits.max_tool_calls', profile)
                self.settings.set_allowed_models(profile, [(None, None)])
            for profile in strict:
                self.settings.set('limits.max_tool_calls', 3, profile)
                self.settings.set_allowed_models(profile, [('a41d', None)])
            for field, document in cases.items():
                with self.subTest(strict=strict, field=field):
                    self.assertEqual(self.found(document), [])
                    self.assertEqual([item['field'] for item in self.found(document, imported=True)], [field])


class StoreTests(Fixture):
    def test_an_agent_is_put_read_listed_renamed_and_deleted(self):
        store = self.db.agents
        made, created = store.put(AGENT, at=100.0)
        self.assertTrue(created)
        self.assertEqual((made['name'], made['document'], made['format'], made['created_at'], made['updated_at']),
                         ('Reviewer', AGENT, 1, 100.0, 100.0))
        self.assertEqual(store.get(made['id']), made)
        self.assertEqual(store.named('REVIEWER'), made)
        other, _created = store.put(changed(AGENT, name='author'))
        self.assertEqual([found['name'] for found in store.agents()], ['author', 'Reviewer'])
        renamed, created = store.put(changed(AGENT, name='Critic'), made['id'], at=200.0)
        self.assertFalse(created)
        self.assertEqual((renamed['id'], renamed['name'], renamed['created_at'], renamed['updated_at']),
                         (made['id'], 'Critic', 100.0, 200.0))
        self.assertIsNone(store.named('Reviewer'))
        with self.assertRaises(NameTaken) as raised:
            store.put(changed(AGENT, name='AUTHOR'), made['id'])
        self.assertEqual((raised.exception.name, raised.exception.id), ('author', other['id']))
        with self.assertRaises(NameTaken):
            store.put(changed(AGENT, name='Author'))
        with self.assertRaises(KeyError):
            store.put(changed(AGENT, name='Elsewhere'), 'gone')
        self.assertTrue(store.delete(made['id']))
        self.assertFalse(store.delete(made['id']))
        self.assertEqual([found['id'] for found in store.agents()], [other['id']])
        # The recipes are a store of their own: an agent and a recipe may share a name.
        self.assertTrue(store.put(changed(AGENT, name='Summarise a page'))[1])

    def test_a_new_database_has_the_table_as_written(self):
        with sqlite3.connect(self.path) as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], SCHEMA_VERSION)
            sql = conn.execute("SELECT sql FROM sqlite_master WHERE name='agents'").fetchone()[0]
        self.assertIn('name TEXT NOT NULL UNIQUE', sql)
        self.assertEqual(recipe.MOST_ITEMS, 100)


if __name__ == '__main__':
    unittest.main()
