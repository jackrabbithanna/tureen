"""A recipe that works in a folder (step 9, WP-230; step 11, WP-270): a prompt recipe whose `preset` is `agent` (a
document of before) or that names a tool for files and commands, run through a real engine with the chat's scripted
host (no model is called) in folders the test made under a temporary folder, the folder store's home folder the test's
own (`test_new_agent.NewAgentCase`), commands in "ask by rule" and only `cat` of a test file and a recipe's check, a
script the test wrote there that echoes, tests for a file, counts or sleeps three seconds at most.

Its run is an agent's with a working folder: the OS tools, the folder's rules in the system prompt and the recipe's
`system` after them, its folders the request's alone, refused in an agent's run's own words without one a grant
holds; the recipe's `tools` narrow the OS tools as any; nothing it says loosens what an agent's run asks about. A
command's folder granted for the run alone (`runGrants`) is checked as an agent's is. A recipe that works in no folder
is given none and runs as before. No run's record keeps a preset. Sessions, drafts
and recipes kept with either preset run with the tools they had. A recipe's check (WP-231) runs after the answer through
the executor as the model's call would, is given back to the model while it fails within its tries, and fails the run
with the code `check` past them or where it did not run."""
import json
import os
import shutil
import unittest

import test_tool_run
from src.agent import loop, presets, recipe, request
from src.database import DatabaseManager
from src.engine import events as ev
from src.engine import records as rec
from src.engine.errors import ClientNotPermittedError, FolderRefusedError, InvalidParamsError
from src.tools.executor import LIMIT_FINISH, LIMIT_RAISE
from test_chat_run import answering, call, done, piece
from test_new_agent import BY_RULE, NOTES, OS_TOOLS, NewAgentCase
from test_recipe_run import RecipeCase, prompted, steps

ORCHESTRATOR = {'orchestrator': {'hostId': 'a41d', 'model': 'one'}}


def for_agent(prompt='Tidy {{file}}.', **more):
    """A recipe that works in a folder, as a document of before names it (`preset` `agent`): a prompt, run by the
    orchestrator's model."""
    return {'format': 1, 'name': 'Tidy', 'preset': 'agent', 'prompt': prompt, 'roles': ORCHESTRATOR,
            'variables': [{'name': 'file', 'type': 'text', 'default': 'notes.txt'}], **more}


class Case(NewAgentCase, RecipeCase):
    """The case of an agent's run with a working folder, with the application's recipe kind beside the agent's."""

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
        self.assertEqual(('preset' in record, record['folder']), (False, self.work))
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

    def test_without_a_folder_or_in_one_not_granted_or_gone_it_is_refused_in_an_agent_s_run_s_words(self):
        gone = self.place('gone')
        shutil.rmtree(gone)
        for folder in (False, 'relative/path', self.elsewhere, gone):
            with self.subTest(folder=folder):
                agent = self.new_agent(folder=folder, tools=['read'])
                for document in (for_agent(), dict(for_agent(), preset=None, tools=['read'])):
                    document = {key: value for key, value in document.items() if value is not None}
                    task = self.run_recipe(document, folder=folder)
                    self.assertEqual(task['status']['state'], rec.REJECTED)
                    self.assertEqual(task['status']['message']['parts'], agent['status']['message']['parts'])
        self.assertEqual(self.words(self.run_recipe(for_agent(), folder=False)),
                         'A run with tools for files and commands works in a folder, and none was chosen. Choose one '
                         'of the granted folders as its working folder.')
        self.assertEqual(self.words(self.run_recipe(for_agent(), folder=self.elsewhere)),
                         f'{self.elsewhere} is not a granted folder, so a run cannot work in it.')
        self.assertEqual((self.calls, self.started), ([], []))

    def test_a_recipe_that_names_a_file_tool_and_no_preset_works_in_its_folder(self):
        document = {key: value for key, value in for_agent(tools=['read']).items() if key != 'preset'}
        self.assertTrue(recipe.works_in_folder(document))
        task = self.run_recipe(document, [piece(calls=[call('read', path='notes.txt')]), done()],
                               [piece('Read.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.results(task['id']))
        self.assertEqual(self.ended(task['id']), [('read', 'ok', None)])
        self.assertEqual(self.offered(), ['read'])
        self.assertIn(f'Your working folder is {self.work};', self.system())

    def test_a_granted_folder_gone_since_starts_as_an_agent_s_run_and_its_tools_say_so(self):
        """The engine does not refuse a granted folder that is gone, for an agent's run or a recipe's: the window's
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

    def test_steps_in_a_folder_are_refused_and_nothing_runs(self):
        for document in (steps(('read', {'path': 'notes.txt'}), preset='agent'),
                         steps(('read', {'path': 'notes.txt'}))):
            with self.subTest(document=document):
                task = self.run_recipe(document)
                self.assertEqual(task['status']['state'], rec.REJECTED)
                self.assertTrue(self.words(task).startswith(
                    'This recipe cannot run: steps: a recipe that works in a folder, with tools for files and '
                    'commands, has a prompt, not steps'), self.words(task))
        self.assertEqual((self.calls, self.started), ([], []))

    def test_a_recipe_that_works_in_no_folder_is_given_none_and_without_one_runs_as_before(self):
        conductor = {'format': 1, 'name': 'Asked', 'prompt': 'Say hi.', 'roles': ORCHESTRATOR}
        for fields in ({'folder': self.work}, {'allowedFolders': [self.work]}):
            with self.subTest(fields=fields):
                task = self.play(conductor, **fields)
                self.assertEqual(task['status']['state'], rec.REJECTED)
                self.assertEqual(self.words(task), 'This recipe works in no folder, so its run is given none. Only a '
                                                   'recipe with tools for files and commands works in one.')
        self.assertEqual(self.calls, [])
        task = self.run_recipe(conductor, [piece('Hi.'), done()], folder=False)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertNotIn('preset', self.record(task['id']))
        self.assertFalse(set(OS_TOOLS) & set(self.offered()))
        self.assertNotIn('working folder', self.system())

    def test_it_runs_with_the_file_tools_whatever_session_it_starts_in(self):
        conductor = self.run_agent([piece('Hello.'), done()])
        task = self.run_recipe(for_agent(), [piece('Here.'), done()], context_id=conductor['contextId'])
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.words(task))
        self.assertIn('read', self.offered(-1))
        # A session's own tools are its runs': the recipe's run among them.
        agent = self.new_agent([piece('Hello.'), done()])
        self.engine.update_session({'contextId': agent['contextId'], 'settings': {'request': {
            'kind': 'agent', 'folder': self.work, 'tools': ['read', 'ls']}}})
        task = self.run_recipe(for_agent(), [piece('Here.'), done()], context_id=agent['contextId'])
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.words(task))
        self.assertEqual(sorted(self.offered(-1)), ['ls', 'read'])

    def test_in_a_session_whose_tools_name_the_loop_s_own_it_runs_with_the_session_s_others(self):
        # The plan and the tools of sub-agents are an agent's run's own: a recipe's run never has them, so they are
        # not taken from the session (were they, the run would be refused, "There is no tool named update_plan.").
        agent = self.new_agent([piece('Hello.'), done()])
        stored = [presets.PLAN, 'read', presets.AGENT_TOOLS[0], 'kit_read']
        self.engine.update_session({'contextId': agent['contextId'], 'settings': {'request': {
            'kind': 'agent', 'folder': self.work, 'tools': stored}}})
        task = self.run_recipe(for_agent(), [piece('Here.'), done()], context_id=agent['contextId'])
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.words(task))
        self.assertEqual(sorted(self.offered(-1)), ['kit_read', 'read'])
        self.assertEqual(self.record(task['id'])['tools'], ['read', 'kit_read'])

    def test_a_recipe_in_no_folder_in_a_session_with_one_has_its_tools_but_the_file_tools_and_no_folder(self):
        conductor = {'format': 1, 'name': 'Asked', 'prompt': 'Say hi.', 'roles': ORCHESTRATOR}
        self.script.append(answering(piece('Hi.'), done()))
        alone = self.play(conductor)
        self.assertEqual(alone['status']['state'], rec.COMPLETED, self.words(alone))
        self.assertFalse(set(OS_TOOLS) & set(self.offered(-1)))
        self.assertIn('kit_read', self.offered(-1))
        agent = self.new_agent([piece('Hello.'), done()])
        self.engine.update_session({'contextId': agent['contextId'], 'settings': {'request': {
            'kind': 'agent', 'folder': self.work, 'tools': ['read', 'shell', 'kit_read']}}})
        task = self.run_recipe(conductor, [piece(calls=[call('read', path='notes.txt')]), done()],
                               [piece('Could not.'), done()], folder=False, context_id=agent['contextId'])
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.words(task))
        self.assertEqual(self.offered(-2), ['kit_read'])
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
    """Nothing a recipe that works in a folder says loosens what an agent's run asks about: an approval made looser,
    the agent's own settings, a folder's trust; its tools only narrow."""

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
    """From a command, a folder no grant holds granted for the run alone (`runGrants`), checked as an agent's run's."""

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


CHECK = 'sh check.sh'
# The test's check: it says it ran, and passes only where the model made done.txt.
CHECK_SCRIPT = 'echo checking\ntest -f done.txt\n'


class CheckCase(Case):
    """A recipe that works in a folder with a check (step 9, WP-231): its command a script the test wrote in the working
    folder, which echoes and tests for a file; asked about on its card in "ask by rule", unless a rule allows it."""

    def setUp(self):
        super().setUp()
        self.write('check.sh', CHECK_SCRIPT)

    def checked(self, tries=None, **more):
        return for_agent(check={'command': CHECK, **({'tries': tries} if tries is not None else {})}, **more)

    def allowed(self):
        """A rule that allows the check's command, as an "always" on its card would write."""
        self.db.rules.add('command', prefix=['sh', 'check.sh'])

    def check_steps(self, task_id):
        return [name for kind, name in self.steps(task_id) if kind == ev.STEP_STARTED and name.startswith('check')]

    def check_starts(self, task_id):
        return [event for event in self.stored_of(task_id, ev.TOOL_CALL_START) if self.ours(event).get('check')]

    def notes(self, index):
        """The user's words a request ends with: what a failed check told the model."""
        return self.calls[index]['messages'][-1]


class CheckRunTests(CheckCase):
    def test_a_check_that_passes_runs_once_after_the_answer_and_its_card_says_it_is_the_check(self):
        self.write('done.txt', 'ok\n')
        task = self.run_recipe(self.checked(), [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        asked = self.asked(task['id'])
        self.assertEqual(asked['reason'], ev.APPROVAL)
        self.assertIs(self.ours(asked)['check'], True)
        self.assertEqual(self.ours(asked)['command'], CHECK)
        self.assertEqual(self.started, [])
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.results(task['id']))
        self.assertEqual(self.started, [CHECK])
        self.assertEqual(self.ended(task['id']), [('shell', 'ok', None)])
        self.assertEqual(self.answered(task['id']), 'Done.')
        self.assertEqual((len(self.calls), self.check_steps(task['id'])), (1, ['check 1', 'check 1']))
        # Its call is Tureen's, the answer's, with no model's call kept; the trace marks it.
        start, = self.check_starts(task['id'])
        self.assertEqual(start['toolCallName'], 'shell')
        self.assertNotIn('call', self.ours(start))
        self.assertEqual(start['parentMessageId'], self.stored_of(task['id'], ev.TEXT_MESSAGE_START)[-1]['messageId'])
        self.assertWellFormed(task['id'])

    def test_a_check_that_fails_is_given_back_and_the_model_fixes_the_work_and_it_passes(self):
        self.allowed()
        task = self.run_recipe(self.checked(), [piece('Done.'), done()],
                               [piece(calls=[call('write', path='done.txt', content='ok\n')]), done()],
                               [piece('Fixed.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.results(task['id']))
        self.assertEqual(self.started, [CHECK, CHECK])
        self.assertEqual(self.answered(task['id']), 'Fixed.')
        self.assertEqual(self.ended(task['id']), [('shell', 'error', 'exit'), ('write', 'ok', None),
                                                  ('shell', 'ok', None)])
        # The model's second turn: its answer, then the failure as the user's words: command, status and output.
        self.assertEqual(self.calls[1]['messages'][-2]['role'], 'assistant')
        self.assertEqual(self.calls[1]['messages'][-2]['content'], 'Done.')
        self.assertFalse(self.calls[1]['messages'][-2].get('tool_calls'))
        note = self.notes(1)
        self.assertEqual(note['role'], 'user')
        self.assertEqual(note['content'], recipe.fix_note(CHECK, self.results(task['id'])[0]))
        for words in ('sh check.sh', 'Exit code 1.', 'checking', 'Fix the work so that the check passes'):
            self.assertIn(words, note['content'])
        self.assertEqual(self.check_steps(task['id']), ['check 1', 'check 2'])
        self.assertWellFormed(task['id'])

    def test_a_check_that_always_fails_fails_the_run_after_its_tries_with_the_code_check(self):
        self.allowed()
        for tries, runs in ((1, 2), (2, 3), (3, 4)):
            with self.subTest(tries=tries):
                self.started.clear()
                asked = len(self.calls)
                task = self.run_recipe(self.checked(tries), *[[piece(f'Done {number}.'), done()]
                                                              for number in range(runs)])
                self.assertEqual(task['status']['state'], rec.FAILED)
                self.assertEqual(self.started, [CHECK] * runs)
                self.assertEqual(len(self.calls) - asked, runs)
                message, code = self.failure(task['id'])
                self.assertEqual(code, 'check')
                last = self.results(task['id'])[-1]
                self.assertEqual(message, f'The recipe’s check failed: {CHECK} ended with exit status 1.\n\n{last}')
                self.assertIn('checking', last)
                self.assertEqual(self.ours(self.closing(task['id']))['answer'], f'Done {runs - 1}.')
        self.assertEqual(self.script, [])

    def test_a_check_after_an_answer_that_does_not_fit_the_result_never_runs(self):
        self.allowed()
        self.write('done.txt', 'ok\n')
        document = self.checked(result={'type': 'object', 'required': ['ok']})
        task = self.run_recipe(document, [piece('Not an object.'), done()])
        self.assertEqual(self.failure(task['id'])[1], 'result')
        self.assertEqual(self.started, [])
        task = self.run_recipe(document, [piece('{"ok": true}'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.results(task['id']))
        self.assertEqual(self.started, [CHECK])
        self.assertIs(self.ours(self.closing(task['id']))['resultChecked'], True)

    def test_a_check_s_output_is_cut_to_the_tool_s_bound_for_the_model_and_the_closing(self):
        self.allowed()
        self.write('check.sh', 'seq 1 5000\nexit 3\n')
        task = self.run_recipe(self.checked(), [piece('Done.'), done()], [piece('Still done.'), done()])
        message, code = self.failure(task['id'])
        self.assertEqual(code, 'check')
        self.assertTrue(message.startswith(f'The recipe’s check failed: {CHECK} ended with exit status 3.\n\n'),
                        message[:200])
        for said in (self.notes(1)['content'], message):
            self.assertIn('\n5000', said)
            self.assertIn('\n4900\n', said)
            self.assertNotIn('\n100\n', said)
            self.assertLess(len(said), 20000)

    def test_a_recipe_without_a_check_runs_as_before(self):
        task = self.run_recipe(for_agent(), [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual((self.started, self.check_steps(task['id']), self.ended(task['id'])), ([], [], []))


class CheckRefusedTests(CheckCase):
    """A check that did not run, or did not finish, fails the run with the code `check` at once, and the model is
    never told: it cannot fix a refusal."""

    def did_not_run(self, task):
        self.assertEqual(task['status']['state'], rec.FAILED, self.results(task['id']))
        message, code = self.failure(task['id'])
        self.assertEqual(code, 'check')
        self.assertTrue(message.startswith('The recipe’s check did not run, so the run failed: '), message)
        self.assertEqual(len(self.calls), 1)
        return message

    def test_declined_on_its_card(self):
        task = self.run_recipe(self.checked(tries=3), [piece('Done.'), done()])
        task = self.respond(task['id'], 'reject_once')
        self.did_not_run(task)
        self.assertEqual(self.started, [])
        self.assertEqual(self.ended(task['id'])[0][:2], ('shell', 'refused'))

    def test_refused_by_a_rule_that_denies_it(self):
        self.db.rules.add('command', effect='deny', prefix=['sh', 'check.sh'])
        self.did_not_run(self.run_recipe(self.checked(tries=3), [piece('Done.'), done()]))
        self.assertEqual(self.started, [])

    def test_with_nobody_there_under_either_when_unattended_and_yes_answering_nothing(self):
        for when in ('refuse', 'fail'):
            for yes in (None, ['write', 'read', 'network', 'paid']):
                with self.subTest(whenUnattended=when, yes=yes):
                    self.calls.clear()
                    fields = {'yes': yes} if yes else {}
                    task = self.run_recipe(self.checked(tries=3, whenUnattended=when), [piece('Done.'), done()],
                                           profile='cli', **fields)
                    self.did_not_run(task)
                    self.assertEqual(self.ended(task['id']), [('shell', 'refused', 'nobody')])
        self.assertEqual(self.started, [])

    def test_a_command_that_runs_out_of_time(self):
        self.allowed()
        self.db.settings.set('agent.command_seconds', 1)
        self.write('check.sh', 'sleep 3\n')
        task = self.run_recipe(self.checked(tries=3), [piece('Done.'), done()])
        message = self.did_not_run(task)
        self.assertEqual(self.started, [CHECK])
        self.assertEqual(self.ended(task['id']), [('shell', 'error', 'timed_out')])
        self.assertIn('1 second', message)

    def test_a_run_stopped_while_its_check_waits_on_its_card_runs_no_check(self):
        task = self.run_recipe(self.checked(), [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        self.assertEqual((self.started, len(self.calls)), ([], 1))


AT_LIMIT = 'The run had reached a limit, so the model was not asked to fix the work.'


class CheckLimitTests(CheckCase):
    """A run with a check never completes unless its last check passed: an ending that would complete it (a limit
    finished on its question or nobody raised under `refuse`, stuck) runs the check once more first, through the same
    path, and completes as that ending does only if it passes, else fails with `check` and gives the model no turn. A
    limit whose ending is a failure stays one."""

    def assertPassedLast(self, task_id):
        """The property: a run of a recipe with a check that ended completed has a last check call that ended ok."""
        if self.task(task_id)['status']['state'] != rec.COMPLETED:
            return
        starts = self.check_starts(task_id)
        self.assertTrue(starts, 'completed with no check')
        ended = {event['toolCallId']: self.ours(event).get('ending')
                 for event in self.stored_of(task_id, ev.TOOL_CALL_RESULT)}
        self.assertEqual(ended.get(starts[-1]['toolCallId']), 'ok')

    def at_turn_limit(self, passes):
        """A check that fails at the answer, the turn limit reached before the fix, Finish Here chosen: done.txt
        written meanwhile when the check is then to pass."""
        self.allowed()
        task = self.run_recipe(self.checked(tries=3, settings={'limits.max_turns': 1}), [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual(self.ours(self.asked(task['id']))['limit']['key'], 'limits.max_turns')
        self.assertEqual(self.started, [CHECK])
        if passes:
            self.write('done.txt', 'ok\n')
        task = self.respond(task['id'], LIMIT_FINISH)
        self.assertEqual((self.started, len(self.calls)), ([CHECK, CHECK], 1))
        self.assertEqual(self.check_steps(task['id']), ['check 1', 'check 2'])
        self.assertPassedLast(task['id'])
        self.assertWellFormed(task['id'])
        return task

    def test_the_turn_limit_finished_while_fixing_and_the_check_then_fails_fails_the_run(self):
        task = self.at_turn_limit(passes=False)
        self.assertEqual(task['status']['state'], rec.FAILED)
        message, code = self.failure(task['id'])
        self.assertEqual(code, 'check')
        self.assertTrue(message.startswith(f'The recipe’s check failed: {CHECK} ended with exit status 1. {AT_LIMIT}'
                                           '\n\n'), message)
        self.assertEqual(self.ours(self.closing(task['id']))['answer'], 'Done.')

    def test_the_turn_limit_finished_while_fixing_and_the_check_then_passes_completes_at_the_limit(self):
        task = self.at_turn_limit(passes=True)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.ours(self.closing(task['id']))['limit']['key'], 'limits.max_turns')
        self.assertEqual(self.answered(task['id']), 'Done.')

    def test_the_cost_budget_passed_by_the_first_answer_then_finish_here_fails_the_run_on_its_check(self):
        """The check is a call under the same limits as the model's: past the budget, finished on its question, the
        executor runs no more calls, so the check cannot run and the run fails with `check`, pass or fail alike."""
        self.allowed()
        document = self.checked(tries=3, settings={'limits.cost_budget': 0.1})
        for passes in (False, True):
            with self.subTest(passes=passes):
                if passes:
                    self.write('done.txt', 'ok\n')
                task = self.run_recipe(document, [piece('Done.'), dict(done(10, 5), cost=0.2)])
                self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
                self.assertEqual(self.ours(self.asked(task['id']))['limit']['key'], 'limits.cost_budget')
                task = self.respond(task['id'], LIMIT_FINISH)
                self.assertEqual(task['status']['state'], rec.FAILED)
                self.assertEqual(self.failure(task['id']), (
                    'The run reached the limit limits.cost_budget before its recipe’s check could run, so the run '
                    'failed.', 'check'))
                self.assertEqual(self.ours(self.closing(task['id']))['answer'], 'Done.')
                self.assertEqual(len(self.check_starts(task['id'])), 1)
        self.assertEqual((self.started, len(self.calls)), ([], 2))

    def test_the_turn_limit_with_nobody_there(self):
        """With `refuse`, the check runs once more and the run fails on it; with `fail`, the limit's own failure."""
        self.allowed()
        document = self.checked(tries=3, settings={'limits.max_turns': 1})
        task = self.run_recipe(dict(document, whenUnattended='refuse'), [piece('Done.'), done()], profile='cli')
        self.assertEqual(task['status']['state'], rec.FAILED)
        message, code = self.failure(task['id'])
        self.assertEqual(code, 'check')
        self.assertIn(AT_LIMIT, message)
        self.assertEqual(self.started, [CHECK, CHECK])
        self.started.clear()
        task = self.run_recipe(dict(document, whenUnattended='fail'), [piece('Done.'), done()], profile='cli')
        self.assertEqual(self.failure(task['id']), (
            'The run reached the limit limits.max_turns, nobody could raise it, and the recipe says to fail then.',
            'limit'))
        self.assertEqual(self.started, [CHECK])
        self.assertEqual(len(self.calls), 2)

    def test_the_limit_of_the_calls_reached_at_the_check_itself(self):
        self.write('done.txt', 'ok\n')
        document = self.checked(settings={'limits.max_tool_calls': 1})
        reading = [piece(calls=[call('read', path='notes.txt')]), done()]
        task = self.run_recipe(document, reading, [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED, self.closing(task['id']))
        self.assertEqual(self.ours(self.asked(task['id']))['limit']['key'], 'limits.max_tool_calls')
        task = self.respond(task['id'], LIMIT_FINISH)
        words = ('The run reached the limit limits.max_tool_calls before its recipe’s check could run, so the run '
                 'failed.', 'check')
        self.assertEqual(self.failure(task['id']), words)
        # With nobody there: `refuse` fails on the check, `fail` with the limit's own code.
        task = self.run_recipe(dict(document, whenUnattended='refuse'), reading, [piece('Done.'), done()],
                               profile='cli')
        self.assertEqual(self.failure(task['id']), words)
        task = self.run_recipe(dict(document, whenUnattended='fail'), reading, [piece('Done.'), done()], profile='cli')
        self.assertEqual(self.failure(task['id'])[1], 'limit')
        self.assertEqual((self.started, len(self.calls)), ([], 6))
        # Raised on its question, the check runs and the run completes.
        task = self.run_recipe(document, reading, [piece('Done.'), done()])
        task = self.respond(task['id'], LIMIT_RAISE)
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)  # then asked about, as any command
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.closing(task['id']))
        self.assertEqual(self.started, [CHECK])
        self.assertPassedLast(task['id'])

    def test_a_stuck_run_runs_the_check_and_completes_only_if_it_passes(self):
        self.allowed()
        reading = [piece(calls=[call('read', path='notes.txt')]), done()]
        for passes in (False, True):
            with self.subTest(passes=passes):
                self.started.clear()
                if passes:
                    self.write('done.txt', 'ok\n')
                task = self.run_recipe(self.checked(), reading, reading, reading, reading)
                self.assertEqual(self.started, [CHECK])
                self.assertPassedLast(task['id'])
                if passes:
                    self.assertEqual(task['status']['state'], rec.COMPLETED)
                    self.assertEqual(self.ours(self.closing(task['id']))['stuck'], 'repeated_call')
                else:
                    message, code = self.failure(task['id'])
                    self.assertEqual(code, 'check')
                    self.assertIn('The run could not go on, so the model was not asked to fix the work.', message)

    def test_property_a_completed_run_with_a_check_ended_its_last_check_ok(self):
        """Over the endings a script can reach, with the check passing and failing: every run that completed has a
        last check call that ended ok, and none completed without one."""
        self.allowed()
        endings = (
            ('answer', {}, [[piece('Done.'), done()], [piece('Done.'), done()]], 'tab', None),
            ('turns', {'limits.max_turns': 1}, [[piece('Done.'), done()]], 'tab', LIMIT_FINISH),
            ('turns, nobody', {'limits.max_turns': 1}, [[piece('Done.'), done()]], 'cli', None),
            ('budget', {'limits.cost_budget': 0.1}, [[piece('Done.'), dict(done(10, 5), cost=0.2)]], 'tab',
             LIMIT_FINISH),
            ('budget, nobody', {'limits.cost_budget': 0.1}, [[piece('Done.'), dict(done(10, 5), cost=0.2)]], 'cli',
             None),
            ('calls', {'limits.max_tool_calls': 0}, [[piece('Done.'), done()]], 'tab', LIMIT_FINISH),
            ('stuck', {}, [[piece(calls=[call('read', path='notes.txt')]), done()]] * 4, 'tab', None))
        seen = set()
        for passes in (False, True):
            if passes:
                self.write('done.txt', 'ok\n')
            for name, settings, replies, profile, answer in endings:
                with self.subTest(ending=name, passes=passes):
                    task = self.run_recipe(self.checked(settings=settings), *replies, profile=profile)
                    if answer is not None and task['status']['state'] == rec.INPUT_REQUIRED:
                        task = self.respond(task['id'], answer)
                    self.assertIn(task['status']['state'], (rec.COMPLETED, rec.FAILED))
                    self.assertPassedLast(task['id'])
                    seen.add((passes, task['status']['state']))
                    self.script.clear()
        self.assertEqual(seen, {(False, rec.FAILED), (True, rec.COMPLETED), (True, rec.FAILED)})


class KeptPresetTests(Case):
    """WP-270: a store holding agent sessions kept with Conductor's preset, bare and with tools named, and with the New
    Agent's and a folder, a draft of each, and a stored recipe of each preset, opened as the runtime opens it: each
    session and recipe runs with the tools it had, and each draft names what it named (`test_agent_view` has the
    window's reading of them)."""

    def open(self):
        if not getattr(self, 'kept', False):
            self.kept = True
            older = DatabaseManager(os.path.join(self.folder, 'tureen.db'))
            try:
                with older._get_conn() as conn:
                    for name, settings in (
                            ('bare', {'request': {'kind': 'agent', 'preset': presets.CONDUCTOR}}),
                            ('named', {'request': {'kind': 'agent', 'preset': presets.CONDUCTOR,
                                                   'tools': ['kit_read']}}),
                            ('foldered', {'request': {'kind': 'agent', 'preset': presets.AGENT, 'folder': self.work}})):
                        conn.execute("INSERT INTO sessions(id, kind, title, is_pinned, origin, settings, created_at, "
                                     "updated_at) VALUES (?, 'agent', ?, 0, 'window', ?, 1, 1)",
                                     (name, name, json.dumps(settings)))
                    for name, settings in (
                            ('bare', {'target': None, 'tools': None, 'preset': presets.CONDUCTOR}),
                            ('named', {'preset': presets.CONDUCTOR, 'tools': ['kit_read']}),
                            ('foldered', {'preset': presets.AGENT, 'folder': self.work, 'tools': None})):
                        conn.execute("INSERT INTO drafts(id, mode, session_id, text, settings, targets, revision, "
                                     "updated_at) VALUES (?, 'agent', NULL, 'Do it.', ?, '[]', 1, 1)",
                                     (f'{name}-draft', json.dumps(settings)))
                    conn.commit()
                older.recipes.put(prompted('Say hi.', name='Plain', preset=presets.CONDUCTOR, roles=ORCHESTRATOR))
                older.recipes.put(for_agent())
            finally:
                older.close()
        return super().open()

    def test_each_session_and_recipe_runs_with_the_tools_it_had_and_each_draft_names_what_it_named(self):
        registry, mode = self.runtime.context.tools, self.runtime.engine.containment
        conductor = presets.default_tools(presets.PRESETS[presets.CONDUCTOR], registry, containment=mode, agents=True)
        foldered = presets.default_tools(presets.PRESETS[presets.AGENT], registry, containment=mode, agents=True)
        self.assertFalse(set(OS_TOOLS) & set(conductor))
        self.assertIn(presets.PLAN, conductor)
        self.assertLessEqual({'read', 'edit', 'shell'}, set(foldered))
        with self.db._get_conn() as conn:
            sessions = {row[0]: json.loads(row[1]) for row in conn.execute('SELECT id, settings FROM sessions')}
            drafts = {row[0]: json.loads(row[1]) for row in conn.execute('SELECT id, settings FROM drafts')}
        self.assertEqual(sessions, {
            'bare': {'request': {'kind': 'agent', 'preset': presets.CONDUCTOR}},
            'named': {'request': {'kind': 'agent', 'preset': presets.CONDUCTOR, 'tools': ['kit_read']}},
            'foldered': {'request': {'kind': 'agent', 'preset': presets.AGENT, 'folder': self.work}}})
        self.assertEqual(drafts, {
            'bare-draft': {'target': None, 'tools': None, 'preset': presets.CONDUCTOR},
            'named-draft': {'preset': presets.CONDUCTOR, 'tools': ['kit_read']},
            'foldered-draft': {'preset': presets.AGENT, 'folder': self.work, 'tools': None}})
        for name, tools, folder in (('bare', conductor, None), ('named', ['kit_read'], None),
                                    ('foldered', foldered, self.work)):
            with self.subTest(session=name):
                listed = [tool['name'] for tool in self.engine.list_tools({'contextId': name})['tools']]
                task = self.run_agent([piece('Hello.'), done()], context_id=name)
                self.assertEqual(task['status']['state'], rec.COMPLETED, self.words(task))
                record = self.record(task['id'])
                self.assertEqual((record['tools'], record.get('folder'), 'preset' in record), (tools, folder, False))
                self.assertEqual(listed, tools)
        # A recipe of Conductor's has Tureen's tools alone, no folder; one of the New Agent's, the file tools in one.
        plain, tidy = (self.db.recipes.named(name) for name in ('Plain', 'Tidy'))
        self.script.append(answering(piece('Hi.'), done()))
        task = self.play(recipe_id=plain['id'])
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.words(task))
        record = self.record(task['id'])
        # With the one tool that reads what servers offer (WP-366), which is of the default of every agent's run.
        self.assertEqual([name for name in record['tools'] if registry.source(name) != 'kit'],
                         [*presets.default_tools(presets.PRESETS[presets.CONDUCTOR], registry, containment=mode),
                          *registry.names('servers'), *registry.names('collections'),
                          *registry.names('notices')])
        self.assertNotIn('folder', record)
        self.script.append(answering(piece('Tidied.'), done()))
        task = self.play(recipe_id=tidy['id'], folder=self.work)
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.words(task))
        record = self.record(task['id'])
        self.assertEqual((record['tools'], record['folder'], 'preset' in record),
                         (presets.default_tools(presets.PRESETS[presets.AGENT], registry, containment=mode), self.work,
                          False))


if __name__ == '__main__':
    unittest.main()
