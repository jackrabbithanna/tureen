"""Tureen's own calls on recipes, in both forms of the engine (`engine_modes`): a recipe put, listed, read by its id
and by its name, renamed by a put with its id, and deleted, each change told; a document checked and refused in words
that name the field, against the tools the engine has and the settings of the profile a run would have; an import
that is only tried, one that stores, and one that finds something. Over the socket only: a command may make every
call, and a marked connection may list, read and check and is refused the rest."""
import copy
import os
import shutil
import tempfile
import unittest
from unittest.mock import patch

import engine_modes
import test_engine
from engine_kind import WAIT, until
from src.engine import own
from src.engine.calls import EngineService
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.errors import ClientNotPermittedError, InvalidParamsError, RecipeNotFoundError, RecipeRefusedError
from src.engine.server import Server
from src.tools import runner
from test_socket import Checker

STEPS = {
    'format': 1, 'name': 'Story and verdict', 'description': 'A story, then a judge reads it.',
    'variables': [{'name': 'topic', 'type': 'text', 'label': 'Topic'},
                  {'name': 'age', 'type': 'number', 'default': 6}],
    'roles': {'writer': None, 'judge': None},
    'settings': {'limits.max_tool_calls': 4},
    'steps': [{'tool': 'list_models', 'args': {'kind': 'chat'}},
              {'tool': 'generate_text', 'args': {'role': 'writer', 'prompt': 'A story about {{topic}}.'}},
              {'tool': 'decide', 'args': {'role': 'judge', 'state': '{{text#1}}', 'questions': {
                  'fits': {'type': 'noul', 'criteria': 'Suitable for a {{age}}-year-old'}}}}],
}
PROMPT = {'format': 1, 'name': 'Ask', 'variables': [{'name': 'question', 'type': 'text'}],
          'prompt': 'Answer {{question}}.', 'tools': ['list_models'], 'whenUnattended': 'fail'}


class RecipeCase(test_engine.EngineCase):
    mode = 'in-process'

    def call(self, name, params=None):
        method = {value: key for key, value in own.CALLS.items()}[name]
        made = getattr(self.engine, name)(params) if params is not None else getattr(self.engine, name)()
        own.result(method, made)
        return made

    def notices(self):
        """The notices from now on, and none of a call made before."""
        return engine_modes.heard(self.engine, WAIT)

    def told(self, notices, count):
        until(lambda: len([item for item in notices if item['method'] == own.RECIPES_CHANGED]) >= count, WAIT)
        return [item['params'] for item in notices if item['method'] == own.RECIPES_CHANGED]


class RecipeCallTests(RecipeCase):
    def test_a_recipe_is_put_listed_read_renamed_and_deleted_and_each_change_is_told(self):
        notices = self.notices()
        self.assertEqual(self.call('list_recipes'), {'recipes': []})
        put = self.call('put_recipe', {'document': STEPS})
        self.assertTrue(put['created'])
        made = put['recipe']
        self.assertEqual({key: made[key] for key in ('name', 'description', 'kind', 'variables')},
                         {'name': 'Story and verdict', 'description': 'A story, then a judge reads it.',
                          'kind': 'steps', 'variables': 2})
        prompt = self.call('put_recipe', {'document': PROMPT})['recipe']
        self.assertEqual((prompt['kind'], prompt['description']), ('prompt', ''))
        self.assertEqual([row['name'] for row in self.call('list_recipes')['recipes']], ['Ask', 'Story and verdict'])
        got = self.call('get_recipe', {'id': made['id']})
        self.assertEqual((got['document'], got['format'], got['name']), (STEPS, 1, 'Story and verdict'))
        self.assertEqual(self.call('get_recipe', {'name': 'Ask'})['id'], prompt['id'])
        self.assertIsNone(self.call('get_recipe', {'name': 'Nothing'}))
        self.assertIsNone(self.call('get_recipe', {'id': 'gone'}))
        # A put with its id replaces it: a rename.
        renamed = dict(copy.deepcopy(STEPS), name='Bedtime')
        again = self.call('put_recipe', {'document': renamed, 'id': made['id']})
        self.assertEqual((again['created'], again['recipe']['id'], again['recipe']['name']),
                         (False, made['id'], 'Bedtime'))
        self.assertEqual(self.call('get_recipe', {'id': made['id']})['document']['name'], 'Bedtime')
        self.assertEqual(self.call('delete_recipe', {'id': prompt['id']}), {'deleted': True})
        self.assertEqual(self.call('delete_recipe', {'id': prompt['id']}), {'deleted': False})
        self.assertEqual([row['id'] for row in self.call('list_recipes')['recipes']], [made['id']])
        self.assertEqual(self.told(notices, 4), [{'recipeIds': [made['id']]}, {'recipeIds': [prompt['id']]},
                                                 {'recipeIds': [made['id']]}, {'recipeIds': [prompt['id']]}])

    def test_a_put_that_its_checks_refuse_stores_nothing_and_says_why(self):
        bad = dict(copy.deepcopy(STEPS), whenUnattended='allow')
        bad['steps'][1]['tool'] = 'write_poem'
        with self.assertRaises(RecipeRefusedError) as raised:
            self.engine.put_recipe({'document': bad})
        self.assertEqual(str(raised.exception), 'steps[2].tool: there is no tool named write_poem.')
        self.assertEqual(raised.exception.data['findings'], [
            {'field': 'steps[2].tool', 'message': 'steps[2].tool: there is no tool named write_poem.'},
            # A step whose tool is not known makes nothing a later step may name.
            {'field': 'steps[3].args', 'message': 'steps[3].args: text#1 names no result of a step before this one.'},
            {'field': 'whenUnattended', 'message': 'whenUnattended: must be refuse or fail.'}])
        self.assertEqual(self.call('list_recipes'), {'recipes': []})
        made = self.call('put_recipe', {'document': STEPS})['recipe']
        # A name another recipe has; an id no recipe has.
        with self.assertRaises(RecipeRefusedError) as raised:
            self.engine.put_recipe({'document': STEPS})
        self.assertEqual(raised.exception.data['findings'],
                         [{'field': 'name', 'message': 'name: another recipe is named Story and verdict.'}])
        with self.assertRaises(RecipeNotFoundError):
            self.engine.put_recipe({'document': PROMPT, 'id': 'gone'})
        self.assertEqual([row['id'] for row in self.call('list_recipes')['recipes']], [made['id']])
        for params in ({'document': 'text'}, {}, {'document': STEPS, 'more': 1}):
            with self.subTest(params=params):
                with self.assertRaises(InvalidParamsError):
                    self.engine.put_recipe(params)
        with self.assertRaises(InvalidParamsError):
            self.engine.get_recipe({'id': 'x', 'name': 'y'})

    def test_a_document_is_checked_without_being_kept_and_what_it_tightens_is_said(self):
        self.db.settings.set('limits.max_tool_calls', 10, 'agent')
        found = self.call('check_recipe', {'document': STEPS})
        self.assertEqual(found, {'findings': [], 'tightens': {
            'settings': [{'key': 'limits.max_tool_calls', 'value': 4, 'was': 10, 'tightens': True}],
            'allowedModels': None,
            'tools': None}})
        looser = dict(copy.deepcopy(STEPS), settings={'limits.max_tool_calls': 11})
        found = self.call('check_recipe', {'document': looser})
        self.assertEqual(found, {'findings': [{'field': 'settings.limits.max_tool_calls',
                                               'message': 'settings.limits.max_tool_calls: limits.max_tool_calls can '
                                                          'only be made stricter here.'}], 'tightens': None})
        self.assertEqual(self.call('list_recipes'), {'recipes': []})

    def test_a_recipe_that_works_in_a_folder_says_so_before_it_is_kept(self):
        """WP-230: `tightens.worksInFolder`, in the call's schema, for a recipe that works in a folder alone: one whose
        preset is `agent` or that names a tool for files and commands (WP-270); a field naming a folder is refused and
        nothing is kept."""
        agent = dict(copy.deepcopy(PROMPT), preset='agent', tools=['read', 'edit'])
        expected = {'findings': [], 'tightens': {'settings': [], 'allowedModels': None, 'tools': ['read', 'edit'],
                                                 'worksInFolder': True}}
        self.assertEqual(self.call('check_recipe', {'document': agent}), expected)
        self.assertEqual(self.call('import_recipe', {'document': agent, 'dryRun': True}), expected)
        self.assertNotIn('worksInFolder', self.call('check_recipe', {'document': PROMPT})['tightens'])
        found = self.call('check_recipe', {'document': dict(PROMPT, tools=['read'])})
        self.assertEqual((found['findings'], found['tightens']['worksInFolder']), ([], True))
        found = self.call('import_recipe', {'document': dict(agent, folder='/var/tmp')})
        self.assertEqual(found['findings'], [{'field': 'folder', 'message': 'folder: a recipe has no such field.'}])
        kept = self.call('import_recipe', {'document': agent})
        self.assertEqual(self.call('get_recipe', {'id': kept['recipe']['id']})['document'], agent)
        self.assertEqual([row['name'] for row in self.call('list_recipes')['recipes']], ['Ask'])

    def test_a_check_is_said_before_it_is_kept_and_a_blocked_or_git_changing_command_is_refused(self):
        """WP-231: `tightens.check`, in the call's schema; the policy's own readings of a command's words refuse one it
        blocks and a git that changes a repository at `check.command`, in recipes/check, import and put, and nothing
        is kept or run."""
        ran = patch.object(runner, 'run', side_effect=AssertionError('a command was run'))
        self.addCleanup(ran.stop)
        started = ran.start()
        self.addCleanup(lambda: self.assertEqual(started.call_count, 0))
        agent = dict(copy.deepcopy(PROMPT), preset='agent', tools=['read', 'shell'],
                     check={'command': 'sh check.sh', 'tries': 2})
        expected = {'findings': [], 'tightens': {'settings': [], 'allowedModels': None, 'tools': ['read', 'shell'],
                                                 'worksInFolder': True,
                                                 'check': {'command': 'sh check.sh', 'tries': 2}}}
        self.assertEqual(self.call('check_recipe', {'document': agent}), expected)
        self.assertEqual(self.call('import_recipe', {'document': agent, 'dryRun': True}), expected)
        self.assertEqual(self.call('check_recipe', {'document': dict(agent, check={'command': 'true'})})['tightens']
                         ['check'], {'command': 'true', 'tries': 1})
        for command, words in (
                ('sudo sh check.sh', 'check.command: the command is on Tureen’s blocked list (sudo), so it may not '
                                     'run, whatever is allowed.'),
                ('rm -rf ~', 'check.command: the command is on Tureen’s blocked list (rm), so it may not run, '
                             'whatever is allowed.'),
                ('git commit -am done', 'check.command: it runs git commit, and a command may run git only to read: '
                                        'a change to a repository is the git tool’s.')):
            refused = dict(agent, check={'command': command})
            with self.subTest(command=command):
                finding = [{'field': 'check.command', 'message': words}]
                self.assertEqual(self.call('check_recipe', {'document': refused}),
                                 {'findings': finding, 'tightens': None})
                self.assertEqual(self.call('import_recipe', {'document': refused})['findings'], finding)
                with self.assertRaises(RecipeRefusedError):
                    self.call('put_recipe', {'document': refused})
        found = self.call('check_recipe', {'document': dict(PROMPT, check={'command': 'true'})})
        self.assertEqual([item['field'] for item in found['findings']], ['check'])
        self.assertEqual(self.call('list_recipes'), {'recipes': []})

    def test_an_import_is_tried_kept_or_refused_with_what_its_checks_found(self):
        notices = self.notices()
        tried = self.call('import_recipe', {'document': PROMPT, 'dryRun': True})
        self.assertEqual(tried, {'findings': [], 'tightens': {'settings': [], 'allowedModels': None,
                                                              'tools': ['list_models']}})
        self.assertEqual(self.call('list_recipes'), {'recipes': []})
        kept = self.call('import_recipe', {'document': PROMPT})
        self.assertTrue(kept['created'])
        self.assertEqual(kept['recipe']['name'], 'Ask')
        self.assertEqual(self.call('get_recipe', {'id': kept['recipe']['id']})['document'], PROMPT)
        # The same name again is a finding, as is anything its checks find; nothing is stored.
        again = self.call('import_recipe', {'document': PROMPT})
        self.assertEqual(again, {'findings': [{'field': 'name', 'message': 'name: another recipe is named Ask.'}],
                                 'tightens': None})
        # Case set aside, the name is the same, and the finding names the recipe as it is named.
        self.assertEqual(self.call('import_recipe', {'document': dict(PROMPT, name='ASK')})['findings'],
                         [{'field': 'name', 'message': 'name: another recipe is named Ask.'}])
        hidden = dict(PROMPT, name='Ask\u202eksA')
        found = self.call('import_recipe', {'document': hidden})
        self.assertEqual([item['field'] for item in found['findings']], ['name'])
        self.assertNotIn('recipe', found)
        self.assertEqual(len(self.call('list_recipes')['recipes']), 1)
        self.assertEqual(self.told(notices, 1), [{'recipeIds': [kept['recipe']['id']]}])

    def test_a_name_taken_between_the_look_and_the_write_is_a_finding(self):
        notices = self.notices()
        other = self.call('put_recipe', {'document': PROMPT})['recipe']
        looked = self.engine.recipe_store.named
        self.engine.recipe_store.named = lambda name: None  # the look finds nothing; the write then does
        try:
            made = self.call('import_recipe', {'document': dict(PROMPT, name='ask')})
        finally:
            self.engine.recipe_store.named = looked
        self.assertEqual(made, {'findings': [{'field': 'name', 'message': 'name: another recipe is named Ask.'}],
                                'tightens': None})
        self.assertEqual([row['id'] for row in self.call('list_recipes')['recipes']], [other['id']])
        self.assertEqual(self.told(notices, 1), [{'recipeIds': [other['id']]}])

    def test_what_once_raised_is_a_finding_through_the_engine(self):
        deep: list = []
        inner = deep
        for _level in range(100):
            inner.append([])
            inner = inner[0]
        for document, words in ((dict(PROMPT, description=deep), 'nested more than'),
                                (dict(PROMPT, allowedModels=[5], roles={'writer': {'hostId': 'a41d', 'model': 'one'}}),
                                 'must be an object of hostId and model'),
                                (dict(PROMPT, result={'$schema': 5}), 'not a JSON Schema')):
            with self.subTest(words=words):
                found = self.call('check_recipe', {'document': document})
                self.assertEqual(len(found['findings']), 1, found)
                self.assertIn(words, found['findings'][0]['message'])
                with self.assertRaises(RecipeRefusedError):
                    self.engine.put_recipe({'document': document})

    def test_a_recipe_is_checked_for_the_profile_its_run_would_have(self):
        # In process the caller is the window's: its recipe runs are an agent's.
        self.db.settings.set('limits.max_tool_calls', 3, 'agent')
        found = self.call('check_recipe', {'document': STEPS})['findings']
        self.assertEqual([item['field'] for item in found], ['settings.limits.max_tool_calls'])
        self.db.settings.set_allowed_models('agent', [('a41d', None)])
        narrowed = dict(copy.deepcopy(PROMPT), allowedModels=[{'hostId': 'b52e', 'model': None}])
        found = self.call('check_recipe', {'document': narrowed})['findings']
        self.assertEqual([item['field'] for item in found], ['allowedModels[1]'])


EXCLUDED: dict = {}
engine_modes.over_socket(globals(), RecipeCase, EXCLUDED)


class RecipeAccessTests(RecipeCase):
    """Over the socket alone: what a command and a marked connection may do."""

    def connect(self, marked, kind):
        folder = tempfile.mkdtemp(prefix='tc')
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, 's')
        server = Server(path, EngineService(self.engine, f'unix:{path}', '0.0-test'),
                        marks=lambda _sock: marked).start()
        self.addCleanup(server.stop)
        checker = Checker()
        made = EngineClient(Connection.open(path, hello('test', '0', kind), tap=checker))
        self.addCleanup(made.close)
        return made, checker

    def test_a_command_may_make_every_call_and_checks_for_its_own_profile(self):
        client, checker = self.connect(False, 'command')
        notices = []
        client.listen_changes(notices.append)
        # A command's recipe runs have the command's profile, not the agent's.
        self.db.settings.set('limits.max_tool_calls', 3, 'cli')
        self.assertEqual([item['field'] for item in client.check_recipe({'document': STEPS})['findings']],
                         ['settings.limits.max_tool_calls'])
        self.db.settings.clear('limits.max_tool_calls', 'cli')
        made = client.put_recipe({'document': STEPS})['recipe']
        self.assertEqual(client.list_recipes()['recipes'], [made])
        self.assertEqual(client.get_recipe({'name': STEPS['name']})['document'], STEPS)
        kept = client.import_recipe({'document': PROMPT})['recipe']
        self.assertEqual(client.delete_recipe({'id': kept['id']}), {'deleted': True})
        until(lambda: len([item for item in notices if item['method'] == own.RECIPES_CHANGED]) >= 3, WAIT)
        self.assertEqual([item['params'] for item in notices if item['method'] == own.RECIPES_CHANGED],
                         [{'recipeIds': [made['id']]}, {'recipeIds': [kept['id']]}, {'recipeIds': [kept['id']]}])
        checker.assertClean(self)

    def test_a_marked_connection_may_list_read_and_check_and_nothing_else(self):
        made = self.engine.put_recipe({'document': STEPS})['recipe']
        client, checker = self.connect(True, 'command')
        self.assertEqual([row['id'] for row in client.list_recipes()['recipes']], [made['id']])
        self.assertEqual(client.get_recipe({'id': made['id']})['document'], STEPS)
        self.assertEqual(client.check_recipe({'document': PROMPT})['findings'], [])
        for call, params in (('put_recipe', {'document': PROMPT}),
                             ('put_recipe', {'document': dict(STEPS, name='Renamed'), 'id': made['id']}),
                             ('delete_recipe', {'id': made['id']}),
                             ('import_recipe', {'document': PROMPT}),
                             ('import_recipe', {'document': PROMPT, 'dryRun': True})):
            with self.subTest(call=call, params=sorted(params)):
                with self.assertRaises(ClientNotPermittedError) as raised:
                    getattr(client, call)(params)
                self.assertEqual(raised.exception.data, {'reason': 'marked'})
        self.assertEqual([(row['id'], row['name']) for row in self.engine.list_recipes()['recipes']],
                         [(made['id'], STEPS['name'])])
        checker.assertClean(self)


if __name__ == '__main__':
    unittest.main()
