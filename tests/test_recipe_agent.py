"""A recipe for the New Agent (step 9, WP-230): a prompt recipe whose `preset` is `agent`, run through a real engine
with the chat's scripted host (no model is called) in folders the test made under a temporary folder, the folder
store's home folder the test's own (`test_new_agent.NewAgentCase`), commands in "ask by rule" and only `cat` of a test
file.

Its run is the New Agent's: the OS tools, the folder's rules in the system prompt and the recipe's `system` after
them, its folders the request's alone, refused in the New Agent's own words without one a grant holds; the recipe's
`tools` narrow the OS tools as any; nothing it says loosens what the New Agent asks about. A command's folder granted
for the run alone (`runGrants`) is checked as a New Agent's is. A Conductor's recipe is given no folder and runs as
before."""
import os
import shutil
import unittest

import test_tool_run
from src.agent import loop, presets, request
from src.engine import records as rec
from src.engine.errors import ClientNotPermittedError, FolderRefusedError, InvalidParamsError
from test_chat_run import answering, call, done, piece
from test_new_agent import BY_RULE, NOTES, OS_TOOLS, NewAgentCase
from test_recipe_run import RecipeCase, steps

ORCHESTRATOR = {'orchestrator': {'hostId': 'a41d', 'model': 'one'}}


def for_agent(prompt='Tidy {{file}}.', **more):
    """A recipe for the New Agent: a prompt, run by the orchestrator's model."""
    return {'format': 1, 'name': 'Tidy', 'preset': 'agent', 'prompt': prompt, 'roles': ORCHESTRATOR,
            'variables': [{'name': 'file', 'type': 'text', 'default': 'notes.txt'}], **more}


class Case(NewAgentCase, RecipeCase):
    """The New Agent's case with the application's recipe kind beside the agent's."""

    def setUp(self):
        super().setUp()
        self.mode(BY_RULE)

    def run_recipe(self, document, *replies, folder=True, profile='tab', **fields):
        """A recipe's run whose model gives `replies`, in the working folder (`folder` True), another (a path) or none
        (False); the task once it waits or ends."""
        if folder is not False:
            fields['folder'] = self.work if folder is True else folder
        self.script += [answering(*chunks) for chunks in replies]
        return self.play(document, profile=profile, **fields)

    def content(self, folder=None):
        with open(os.path.join(folder or self.work, 'notes.txt'), encoding='utf-8') as stream:
            return stream.read()

    def words(self, task):
        return ''.join(part.get('text', '') for part in task['status'].get('message', {}).get('parts', []))


class RunTests(Case):
    def test_a_scripted_model_edits_a_file_in_the_folder_the_run_is_given(self):
        document = for_agent(system='Keep each line short.')
        task = self.run_recipe(document,
                               [piece(calls=[call('read', path='notes.txt')]), done()],
                               [piece(calls=[call('edit', path='notes.txt', old_text='two', new_text='TWO')]), done()],
                               [piece(calls=[call('shell', command='cat notes.txt')]), done()],
                               [piece('Tidied.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.results(task['id']))
        self.assertEqual(self.ended(task['id']), [('read', 'ok', None), ('edit', 'ok', None), ('shell', 'ok', None)])
        self.assertEqual(self.content(), 'one\nTWO\nthree\n')
        self.assertEqual(self.started, ['cat notes.txt'])
        self.assertLessEqual(set(OS_TOOLS) - {'git'}, set(self.offered()))
        self.assertEqual(self.calls[0]['messages'][-1], {'role': 'user', 'content': 'Tidy notes.txt.'})
        record = self.record(task['id'])
        self.assertEqual((record['preset'], record['folder']), (presets.AGENT, self.work))
        self.assertEqual(self.db.runs.get_run(task['id'])['kind'], 'recipe')
        self.assertEqual(self.db.runs.get_session(task['contextId'])['kind'], 'agent')
        # The prompt: Tureen's rules and the roles, then the folder's rules, then the recipe's system.
        system = self.system()
        self.assertTrue(system.startswith(loop.RULES))
        self.assertLess(system.index('Roles:'), system.index(f'Your working folder is {self.work};'))
        self.assertTrue(system.endswith('\n\nKeep each line short.'), system[-200:])
        self.assertNotIn(loop.DEFAULT_AGENT_PROMPT, system)
        # The folder is the run's: the store's list is as it was.
        self.assertEqual([row['path'] for row in self.db.folders.folders()], [self.work])

    def test_its_tools_narrow_the_os_tools_and_a_call_of_another_is_refused_as_switched_off(self):
        document = for_agent(tools=['read'])
        task = self.run_recipe(document, [piece(calls=[call('shell', command='cat notes.txt'),
                                                       call('edit', path='notes.txt', old_text='two', new_text='2')]),
                                          done()], [piece('Could not.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.results(task['id']))
        self.assertEqual(self.offered(), ['read'])
        shell, edit = self.results(task['id'])
        self.assertIn('The tool shell is switched off.', shell)
        self.assertIn('The tool edit is switched off.', edit)
        self.assertEqual([ended[:2] for ended in self.ended(task['id'])], [('shell', 'refused'), ('edit', 'refused')])
        self.assertEqual((self.started, self.content()), ([], NOTES))
        self.assertEqual(self.record(task['id'])['tools'], ['read'])

    def test_without_a_folder_or_in_one_not_granted_or_gone_it_is_refused_in_the_new_agent_s_words(self):
        gone = self.place('gone')
        shutil.rmtree(gone)
        for folder in (False, 'relative/path', self.elsewhere, gone):
            with self.subTest(folder=folder):
                agent = self.new_agent(folder=folder)
                task = self.run_recipe(for_agent(), folder=folder)
                self.assertEqual(task['status']['state'], rec.REJECTED)
                self.assertEqual(task['status']['message']['parts'], agent['status']['message']['parts'])
        self.assertEqual(self.words(self.run_recipe(for_agent(), folder=False)),
                         'A New Agent run works in a folder, and none was chosen. Choose one of the granted folders as '
                         'its working folder.')
        self.assertEqual(self.words(self.run_recipe(for_agent(), folder=self.elsewhere)),
                         f'{self.elsewhere} is not a granted folder, so a New Agent run cannot work in it.')
        self.assertEqual((self.calls, self.started), ([], []))

    def test_a_granted_folder_gone_since_starts_as_a_new_agent_s_and_its_tools_say_so(self):
        """The engine does not refuse a granted folder that is gone, for the New Agent or its recipe: the window's
        picker and `--folder` do (`test_cli_recipe`); here both runs go the same way."""
        gone = self.place('gone')
        self.db.folders.add(gone, trust='trusted')
        shutil.rmtree(gone)
        agent = self.new_agent([piece(calls=[call('read', path='notes.txt')]), done()], [piece('Gone.'), done()],
                               folder=gone)
        task = self.run_recipe(for_agent(), [piece(calls=[call('read', path='notes.txt')]), done()],
                               [piece('Gone.'), done()], folder=gone)
        self.assertEqual(task['status']['state'], agent['status']['state'])
        self.assertEqual([ended[:2] for ended in self.ended(task['id'])],
                         [ended[:2] for ended in self.ended(agent['id'])])

    def test_steps_for_the_new_agent_are_refused_and_nothing_runs(self):
        task = self.run_recipe(steps(('read', {'path': 'notes.txt'}), preset='agent'))
        self.assertEqual(task['status']['state'], rec.REJECTED)
        self.assertTrue(self.words(task).startswith('This recipe cannot run: steps: a recipe for the New Agent has a '
                                                    'prompt, not steps'), self.words(task))
        self.assertEqual((self.calls, self.started), ([], []))

    def test_a_conductor_s_recipe_is_given_no_folder_and_without_one_runs_as_before(self):
        conductor = {'format': 1, 'name': 'Asked', 'prompt': 'Say hi.', 'roles': ORCHESTRATOR}
        for fields in ({'folder': self.work}, {'allowedFolders': [self.work]}):
            with self.subTest(fields=fields):
                task = self.play(conductor, **fields)
                self.assertEqual(task['status']['state'], rec.REJECTED)
                self.assertEqual(self.words(task), 'This recipe is a Conductor’s and works in no folder, so its run is '
                                                   'given none. Only a recipe for the New Agent works in one.')
        self.assertEqual(self.calls, [])
        task = self.run_recipe(conductor, [piece('Hi.'), done()], folder=False)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertNotIn('preset', self.record(task['id']))
        self.assertFalse(set(OS_TOOLS) & set(self.offered()))
        self.assertNotIn('working folder', self.system())

    def test_it_runs_with_the_new_agent_s_tools_whatever_session_it_starts_in(self):
        conductor = self.run_agent([piece('Hello.'), done()])
        task = self.run_recipe(for_agent(), [piece('Here.'), done()], context_id=conductor['contextId'])
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.words(task))
        self.assertIn('read', self.offered(-1))
        # A New Agent's session's own tools are its runs': the recipe's run among them.
        agent = self.new_agent([piece('Hello.'), done()])
        self.engine.update_session({'contextId': agent['contextId'], 'settings': {'request': {
            'kind': 'agent', 'preset': presets.AGENT, 'folder': self.work, 'tools': ['read', 'ls']}}})
        task = self.run_recipe(for_agent(), [piece('Here.'), done()], context_id=agent['contextId'])
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.words(task))
        self.assertEqual(sorted(self.offered(-1)), ['ls', 'read'])

    def test_a_conductor_s_recipe_in_a_new_agent_s_session_has_the_conductor_s_tools_and_no_folder(self):
        conductor = {'format': 1, 'name': 'Asked', 'prompt': 'Say hi.', 'roles': ORCHESTRATOR}
        self.script.append(answering(piece('Hi.'), done()))
        alone = self.play(conductor)
        self.assertEqual(alone['status']['state'], rec.COMPLETED, self.words(alone))
        default = sorted(self.offered(-1))
        agent = self.new_agent([piece('Hello.'), done()])
        self.engine.update_session({'contextId': agent['contextId'], 'settings': {'request': {
            'kind': 'agent', 'preset': presets.AGENT, 'folder': self.work, 'tools': ['read', 'shell', 'kit_read']}}})
        task = self.run_recipe(conductor, [piece(calls=[call('read', path='notes.txt')]), done()],
                               [piece('Could not.'), done()], folder=False, context_id=agent['contextId'])
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.words(task))
        self.assertEqual(sorted(self.offered(-2)), default)
        self.assertFalse(set(OS_TOOLS) & set(self.offered(-2)))
        self.assertIn('Unknown tool: read.', self.results(task['id'])[0])
        record = self.record(task['id'])
        self.assertNotIn('preset', record)
        self.assertNotIn('folder', record)
        self.assertNotIn('working folder', self.system(-2))
        self.assertEqual(self.started, [])

    def test_the_preset_is_the_daemon_s_to_write(self):
        params = request.recipe_params(document=for_agent(), folder=self.work)
        params['metadata'][rec.EXT]['preset'] = presets.AGENT
        with self.assertRaises(InvalidParamsError):
            self.engine.send(params)
        self.assertEqual(self.calls, [])


class TightenTests(Case):
    """Nothing a recipe for the New Agent says loosens what the New Agent asks about: an approval made looser, the
    agent's own settings, a folder's trust; its tools only narrow."""

    def test_a_looser_approval_or_an_agent_s_setting_is_refused_before_anything_runs(self):
        for settings in ({'approval.write': 'never'}, {'approval.execute': 'never'}, {'agent.contain': False},
                         {'agent.hide_home': False}):
            with self.subTest(settings=settings):
                task = self.run_recipe(for_agent(settings=settings))
                self.assertEqual(task['status']['state'], rec.REJECTED)
                self.assertTrue(self.words(task).startswith(f'This recipe cannot run: settings.{next(iter(settings))}'),
                                self.words(task))
        self.assertEqual((self.calls, self.started), ([], []))

    def test_an_edit_in_a_folder_that_asks_is_asked_and_with_nobody_there_refused(self):
        self.db.folders.add(self.elsewhere, trust='ask')
        with open(os.path.join(self.elsewhere, 'notes.txt'), 'w', encoding='utf-8') as stream:
            stream.write(NOTES)
        document = for_agent(tools=['edit', 'shell'], settings={'approval.execute': 'always'})
        task = self.run_recipe(document, [piece(calls=[call('edit', path='notes.txt', old_text='two', new_text='2')]),
                                          done()], [piece('Asked.'), done()], folder=self.elsewhere, profile='cli')
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.results(task['id']))
        self.assertEqual(self.ended(task['id'])[0][:2], ('edit', 'refused'))
        self.assertEqual(self.content(self.elsewhere), NOTES)
        # The folder's trust is as it was, and so is the engine's containment.
        self.assertEqual({row['path']: row['trust'] for row in self.db.folders.folders()},
                         {self.work: 'trusted', self.elsewhere: 'ask'})
        self.assertIs(self.runtime.engine.containment, BY_RULE)


class RunGrantTests(Case):
    """From a command, a folder no grant holds granted for the run alone (`runGrants`), checked as a New Agent's."""

    def test_a_command_s_run_grant_is_used_and_kept_in_the_run_s_record_alone(self):
        with open(os.path.join(self.elsewhere, 'notes.txt'), 'w', encoding='utf-8') as stream:
            stream.write(NOTES)
        task = self.run_recipe(for_agent(tools=['read']), [piece(calls=[call('read', path='notes.txt')]), done()],
                               [piece('Read.'), done()], folder=self.elsewhere, profile='cli',
                               runGrants=[{'path': self.elsewhere}])
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.results(task['id']))
        self.assertIn('two', self.results(task['id'])[0])
        self.assertEqual(self.record(task['id'])['runGrants'], [{'path': self.elsewhere}])
        self.assertEqual([row['path'] for row in self.db.folders.folders()], [self.work])

    def test_only_a_command_sends_it_and_each_is_checked(self):
        params = request.recipe_params(document=for_agent(), folder=self.elsewhere)
        params['metadata'][rec.EXT]['runGrants'] = [{'path': self.elsewhere}]
        with self.assertRaisesRegex(InvalidParamsError, 'runGrants: only a command may send runGrants'):
            self.engine.send(params)
        with self.assertRaisesRegex(InvalidParamsError, 'is not a folder of this run'):
            self.run_recipe(for_agent(), folder=self.elsewhere, profile='cli', runGrants=[{'path': self.home}])
        with self.assertRaises(FolderRefusedError) as refused:
            self.run_recipe(for_agent(), folder=self.home, profile='cli', runGrants=[{'path': self.home}])
        self.assertEqual(refused.exception.data, {'reason': 'home', 'path': self.home})
        self.assertEqual((self.engine.list_tasks({})['tasks'], self.calls), ([], []))

    def test_a_command_an_agent_started_is_refused_the_run_with_its_folder(self):
        client = test_tool_run.ToolCase.client_of(self, 'command', marked=True)
        with self.assertRaises(ClientNotPermittedError):
            client.send(request.recipe_params(document=for_agent(), folder=self.work))
        self.assertEqual((self.engine.list_tasks({})['tasks'], self.calls), ([], []))


if __name__ == '__main__':
    unittest.main()
