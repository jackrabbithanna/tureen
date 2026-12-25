"""`tureen recipe` (`cli.recipe`): recipes listed, shown, run, imported and exported from a terminal.

Most tests call `cli.main(argv)` in this process against an engine in this process (`test_recipe_run.RecipeCase`:
the recipe kind and the agent's beside the chat's scripted host, the kit's tools on in the one default), reached
over a socket by a client of kind `command`, as `test_cli_agent` does. A call is asked about on a pseudo-terminal the
test opens (`Screen`), never the test's own. A signal runs the command as a child against `daemon_child.py --app`,
whose model `test` says `Partial` and waits at its gate; the child is signalled by its own process id alone, and
every process a test starts ends at a deadline."""
import base64
import io
import json
import os
import signal
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import test_cli_chat
import test_tool_run
from engine_kind import until
from src.cli import approver, chat, files, options, recipe, run, runner, statuses
from src.cli.output import Output
from src.cli.service import Service, marked_words
from src.engine import events as ev
from src.engine import records as rec
from src.engine.client import attached
from src.engine.schema import validate_event
from src.export import recipe_json
from src.tools import contain, policy
from test_chat_run import GIF, broken, call, done, piece
from test_cli_agent import Workspace
from test_cli_approval import Screen
from test_cli_chat import BASES, CHILD, VERSION, WAIT, Piped, reply_begun, setUpModule, tearDownModule  # noqa: F401
from test_cli_run import RUN_ID
from test_cli_run import Child as CommandChild
from test_daemon import ours as ours_of, signal_exactly
from test_recipe_run import NETWORK, RecipeCase, prompted, steps

ORCHESTRATOR = {'orchestrator': {'hostId': 'a41d', 'model': 'one'}}
# A recipe of each variable's type.
TYPED = [{'name': 'topic', 'type': 'text'}, {'name': 'count', 'type': 'number', 'default': 2},
         {'name': 'draft', 'type': 'yes_no', 'default': False},
         {'name': 'tone', 'type': 'choice', 'choices': ['plain', 'formal'], 'default': 'plain'}]


def stored_text(text):
    return steps(('kit_store', {'kind': 'text', 'text': text}))


class Case(test_cli_chat.Case, RecipeCase):
    """A command's recipe run in this process, against `RecipeCase`'s engine reached over a socket by a client of
    kind `command`."""

    def keep(self, document) -> dict:
        return self.stored_recipe(document)

    def written(self, document, name='recipe.json') -> str:
        return self.file(name, json.dumps(document))

    def task_of(self) -> dict:
        return self.last()

    def marked(self, *argv):
        """`tureen ARGV` as a command Tureen's agent started: (status, standard output, standard error)."""
        client = test_tool_run.ToolCase.client_of(self, 'command', marked=True)
        with patch.object(Service, 'engine', lambda _self: client), \
                patch.object(sys, 'stdin', Piped(b'')), patch.object(sys, 'stdout', io.StringIO()) as out, \
                patch.object(sys, 'stderr', io.StringIO()) as err:
            status = test_cli_chat.cli.main(list(argv), VERSION)
        return status, out.getvalue(), err.getvalue()


class ListTests(Case):
    def test_list_in_words_and_as_json(self):
        status, out, err = self.tureen('recipe', 'list')
        self.assertEqual((status, out, err), (statuses.OK, '', 'tureen: No recipe is kept. tureen recipe import FILE '
                                                               'adds one.\n'))
        self.keep(steps(('kit_read', {'key': '{{topic}}'}), variables=TYPED[:1], description='Looks a thing up.'))
        self.keep(prompted('Say {{a}} and {{b}}.', name='Asked', variables=[{'name': 'a', 'type': 'text'},
                                                                           {'name': 'b', 'type': 'text'}]))
        status, out, err = self.tureen('recipe', 'list')
        self.assertEqual((status, err), (statuses.OK, ''))
        rows = [line.split('\t') for line in out.splitlines()]
        self.assertEqual(sorted(rows), [['Asked', 'Prompt', '2', ''], ['Replay', 'Steps', '1', 'Looks a thing up.']])
        status, out, _err = self.tureen('recipe', 'list', '--json')
        self.assertEqual(status, statuses.OK)
        self.assertEqual(json.loads(out), self.command_client.list_recipes())


class ShowTests(Case):
    def test_a_steps_recipe_in_words_by_its_name_in_any_case(self):
        self.keep(steps(('kit_read', {'key': '{{topic}} {{count}} {{draft}} {{tone}}'}),
                        ('kit_store', {'kind': 'text', 'text': '{{text#1}}'}), variables=TYPED, description='Looks a thing up.', settings={'limits.max_tool_calls': 5}))
        status, out, err = self.tureen('recipe', 'show', 'REPLAY')
        self.assertEqual((status, err), (statuses.OK, ''))
        for words in ('Name: Replay', 'Form: Steps', 'Description: Looks a thing up.', 'Variables',
                      '  topic: Text', '  count: Number, by default 2', '  draft: Yes/No, by default No',
                      '  tone: Choice: plain, formal, by default plain', 'Tools: Look, Keep',
                      'With nobody to ask, a call that needs an answer is refused.', 'For a command', 'Tightens',
                      '  limits.max_tool_calls: 5, was 100', 'Steps', '  Step 1: Look (kit_read)',
                      '    {"key": "{{topic}} {{count}} {{draft}} {{tone}}"}', '  Step 2: Keep (kit_store)'):
            self.assertIn(words, out.splitlines())
        status, out, _err = self.tureen('recipe', 'show', 'replay', '--json')
        self.assertEqual(status, statuses.OK)
        self.assertEqual(json.loads(out), self.command_client.get_recipe({'name': 'Replay'}))

    def test_a_prompt_recipe_its_roles_and_what_its_checks_find(self):
        self.keep(prompted('Say {{what}}.', system='Be brief.', variables=[{'name': 'what', 'type': 'text'}],
                           roles={'orchestrator': {'hostId': 'a41d', 'model': 'one'}}, result={'type': 'string'},
                           whenUnattended='fail'))
        status, out, _err = self.tureen('recipe', 'show', 'Asked')
        self.assertEqual(status, statuses.OK)
        lines = out.splitlines()
        for words in ('Form: Prompt', 'Roles', '  orchestrator: one on Local, set by the recipe',
                      'With nobody to ask, a call that needs an answer fails the run.',
                      'Its answer must fit a JSON Schema.', 'Prompt', '  Say {{what}}.', 'System prompt',
                      '  Be brief.'):
            self.assertIn(words, lines)
        # A setting a command has stricter than the recipe's is a finding for a command.
        self.db.settings.set('limits.max_tool_calls', 3, profile='cli')
        self.keep(steps(('kit_read', {'key': 'a'}), name='Loose', settings={'limits.max_tool_calls': 10}))
        status, out, _err = self.tureen('recipe', 'show', 'Loose')
        self.assertEqual(status, statuses.OK)
        self.assertIn('What the checks found', out)
        self.assertIn('limits.max_tool_calls', out.split('What the checks found')[1])

    def test_a_name_that_is_no_recipe_s_is_bad_arguments(self):
        for argv in (('show', 'Nothing'), ('export', 'Nothing'), ('run', 'Nothing')):
            status, out, err = self.tureen('recipe', *argv)
            self.assertEqual((status, out, err), (statuses.USAGE, '', 'tureen: There is no recipe named Nothing. '
                                                                     'tureen recipe list gives the recipes.\n'))
        self.assertEqual(self.tasks(), [])


class RunTests(Case):
    def test_a_run_ended_as_its_host_refused_a_request_as_too_long_says_the_size_and_the_command(self):
        # WP-324: as `tureen run` does. The run's model is the one its role is bound to, which its record does not
        # name: the refused reply's end does.
        self.keep(prompted('Look.', roles=ORCHESTRATOR))
        self.script.append(broken(message='maximum context length is 4096 tokens'))
        status, out, err = self.tureen('recipe', 'run', 'Asked')
        self.assertEqual((status, out), (statuses.LIMIT, ''))
        self.assertNotIn('target', self.request())
        self.assertEqual(err.splitlines()[-2:], [
            'tureen: Tureen does not know this model’s context.',
            'tureen: Set the model’s context size with: tureen settings model --host Local --model one '
            '--context-size 4096'])

    def test_a_kept_steps_recipe_by_its_name_in_any_case(self):
        self.keep(steps(('kit_read', {'key': '{{topic}}'}), ('kit_store', {'kind': 'text', 'text': 'It is {{topic}}.'}),
                        variables=TYPED[:1]))
        status, out, err = self.tureen('recipe', 'run', 'replay', '--var', 'topic=the sea')
        self.assertEqual((status, out), (statuses.OK, 'It is the sea.\n'), err)
        self.assertEqual(err, 'tureen: Step 1: Look\ntureen: Step 1: Look: done\ntureen: Step 2: Keep\n'
                              'tureen: Step 2: Keep: done\n')
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'the sea'}])
        request = self.request()
        self.assertEqual((request['kind'], request['values']), ('recipe', {'topic': 'the sea'}))
        self.assertEqual(request['recipeId'], self.command_client.get_recipe({'name': 'Replay'})['id'])
        self.assertEqual(self.chat.call_count, 0)
        self.assertEqual(self.engine.get_session({'contextId': self.task_of()['contextId']})['origin'], 'cli')

    def test_a_recipe_s_file_by_its_path_or_forced(self):
        path = self.written(stored_text('From a file.'))
        status, out, err = self.tureen('recipe', 'run', path)
        self.assertEqual((status, out), (statuses.OK, 'From a file.\n'), err)
        self.assertEqual(self.request()['document'], stored_text('From a file.'))
        self.assertNotIn('recipeId', self.request())
        self.assertEqual(self.command_client.list_recipes()['recipes'], [])  # carried, not kept
        # A bare name that is a file in the folder, said to be a file; and a name that looks like a file, said to be a
        # name.
        bare = os.path.basename(path)
        cwd = os.getcwd()
        os.chdir(os.path.dirname(path))
        try:
            plain = self.file('plain', json.dumps(stored_text('Plain.')))
            status, out, _err = self.tureen('recipe', 'run', '--file', os.path.basename(plain))
            self.assertEqual((status, out), (statuses.OK, 'Plain.\n'))
            self.keep(dict(stored_text('Kept.'), name='odd.json'))
            status, out, _err = self.tureen('recipe', 'run', '--name', 'odd.json')
            self.assertEqual((status, out), (statuses.OK, 'Kept.\n'))
            status, out, _err = self.tureen('recipe', 'run', bare)
            self.assertEqual((status, out), (statuses.OK, 'From a file.\n'))
        finally:
            os.chdir(cwd)
        status, out, err = self.tureen('recipe', 'run', '--file', '--name', 'x')
        self.assertEqual(status, statuses.USAGE)

    def test_a_file_that_is_no_recipe_is_bad_arguments(self):
        for data, words in ((b'{', 'is not JSON'), (b'[]', 'object')):
            path = self.file('bad.json', data)
            status, out, err = self.tureen('recipe', 'run', path)
            self.assertEqual((status, out), (statuses.USAGE, ''), err)
            self.assertTrue(err.startswith(f'tureen: {path}: '), err)
        status, out, err = self.tureen('recipe', 'run', os.path.join(self.folder_of_files, 'none.json'))
        self.assertEqual((status, out), (statuses.USAGE, ''))
        self.assertEqual(self.tasks(), [])

    def test_a_prompt_recipe_runs_the_agent_s_loop_by_the_orchestrator_role(self):
        self.keep(prompted('Look up {{what}}.', variables=[{'name': 'what', 'type': 'text'}]))
        status, out, err = self.tureen('recipe', 'run', 'Asked', '--var', 'what=the sea')
        self.assertEqual((status, out, self.tasks()), (statuses.USAGE, '', []))
        self.assertEqual(err, f'tureen: {recipe.unbound_words()}\n')
        self.db.settings.bind_role('orchestrator', 'a41d', 'one')
        self.replies([piece('Reading.', calls=[call('kit_read', key='sea')]), done()], [piece('The sea.'), done()])
        status, out, err = self.tureen('recipe', 'run', 'Asked', '--var', 'what=the sea')
        self.assertEqual((status, out), (statuses.OK, 'The sea.\n'), err)
        self.assertEqual(err, 'tureen: Turn 1\ntureen: Turn 1: Look: done\ntureen: Turn 2\n')
        self.assertEqual(self.calls[0]['messages'][-1], {'role': 'user', 'content': 'Look up the sea.'})

    def test_json_prints_the_events_one_a_line(self):
        self.keep(stored_text('Done.'))
        status, out, err = self.tureen('recipe', 'run', 'Replay', '--json')
        self.assertEqual(status, statuses.OK)
        events = [json.loads(line) for line in out.splitlines()]
        for event in events:
            validate_event(event)
        self.assertEqual((events[0]['type'], events[-1]['type']), (ev.RUN_STARTED, ev.RUN_FINISHED))
        self.assertIn((ev.STEP_STARTED, 'step 1: Keep'), [(event['type'], event.get('stepName')) for event in events])
        self.assertEqual(err, f'tureen: run {self.task_of()["id"]}\n')

    def test_trace_and_a_terminal(self):
        self.keep(steps(('kit_read', {'key': 'a'}), ('kit_store', {'kind': 'text', 'text': 'Done.'})))
        status, out, err = self.tureen('recipe', 'run', 'Replay', '--trace')
        self.assertEqual((status, out), (statuses.OK, 'Done.\n'))
        self.assertIn('tureen: Step 1: Look', err)
        self.assertIn('kit_read', err)


class VariableTests(Case):
    def test_every_type_and_defaults(self):
        self.keep(steps(('kit_take', {'prompt': '{{topic}}', 'options': {'count': '{{count}}', 'draft': '{{draft}}',
                                                                          'tone': '{{tone}}'}}), variables=TYPED))
        status, _out, err = self.tureen('recipe', 'run', 'Replay', '--var', 'topic=sea', '--var', 'count=2.5',
                                        '--var', 'draft=YES', '--var', 'tone=formal')
        self.assertEqual(status, statuses.OK, err)
        self.assertEqual(self.request()['values'], {'topic': 'sea', 'count': 2.5, 'draft': True, 'tone': 'formal'})
        self.assertEqual(self.kit['kit_take'].calls[-1], {'prompt': 'sea', 'options': {'count': 2.5, 'draft': True,
                                                                                       'tone': 'formal'}})
        status, _out, err = self.tureen('recipe', 'run', 'Replay', '--var', 'topic=sky', '--var', 'draft=false')
        self.assertEqual(status, statuses.OK, err)
        self.assertEqual(self.request()['values'], {'topic': 'sky', 'count': 2, 'draft': False, 'tone': 'plain'})
        # An empty text is a value.
        status, _out, err = self.tureen('recipe', 'run', 'Replay', '--var', 'topic=', '--var', 'count=3')
        self.assertEqual(self.request()['values']['topic'], '')
        self.assertEqual(self.request()['values']['count'], 3)

    def test_a_file_is_sent_with_the_run_as_its_attachment(self):
        self.keep(steps(('kit_take', {'image': '{{photo}}'}), ('kit_read', {'key': '{{note}}'}),
                        variables=[{'name': 'note', 'type': 'text'}, {'name': 'photo', 'type': 'file'}]))
        path = self.file('cat.gif', base64.b64decode(GIF))
        status, _out, err = self.tureen('recipe', 'run', 'Replay', '--var', f'photo=@{path}', '--var', 'note=hi')
        self.assertEqual(status, statuses.OK, err)
        self.assertEqual(self.request()['values'], {'note': 'hi', 'photo': 'attachment#1'})
        self.assertEqual(self.kit['kit_take'].read, [('attachment#1', base64.b64decode(GIF), 'image/gif')])

    def test_each_bad_variable_is_bad_arguments_naming_it_and_nothing_is_sent(self):
        self.keep(steps(('kit_read', {'key': '{{topic}} {{count}} {{draft}} {{tone}} {{photo}}'}),
                        variables=[*TYPED, {'name': 'photo', 'type': 'file'}]))
        photo = self.file('a.txt', b'x')
        good = ['--var', 'topic=a', '--var', f'photo=@{photo}']
        for given, words in (
                (['--var', 'count=three'], 'variables.count: “three” is not a number.'),
                (['--var', 'count='], 'variables.count: “” is not a number.'),
                (['--var', 'draft=maybe'], 'variables.draft: give yes or no, not “maybe”.'),
                (['--var', 'tone=loud'], 'variables.tone: “loud” is not one of its choices: plain, formal.'),
                (['--var', 'other=1'], 'variables.other: the recipe has no variable of this name.'),
                (['--var', 'topic=b'], '--var topic is given more than once.'),
                (['--var', 'nothing'], '--var takes NAME=VALUE, not “nothing”.'),
                (['--var', '=x'], '--var takes NAME=VALUE, not “=x”.')):
            status, out, err = self.tureen('recipe', 'run', 'Replay', *good, *given)
            self.assertEqual((status, out, err), (statuses.USAGE, '', f'tureen: {words}\n'), given)
        status, out, err = self.tureen('recipe', 'run', 'Replay', '--var', 'topic=a', '--var', 'photo=a.txt')
        self.assertEqual((status, err), (statuses.USAGE, 'tureen: variables.photo: a file is given as --var '
                                                         'photo=@PATH.\n'))
        status, out, err = self.tureen('recipe', 'run', 'Replay', '--var', 'topic=a', '--var',
                                       f'photo=@{photo}.gone')
        self.assertEqual(status, statuses.USAGE)
        self.assertIn(f'{photo}.gone', err)
        status, out, err = self.tureen('recipe', 'run', 'Replay', '--var', f'photo=@{photo}')
        self.assertEqual((status, out), (statuses.USAGE, ''))
        self.assertIn('variables.topic', err)
        self.assertEqual((self.tasks(), self.kit['kit_read'].calls), ([], []))


class ExplainTests(Case):
    def test_steps_filled_tools_limits_and_roles_and_no_run(self):
        self.keep(steps(('kit_read', {'key': '{{topic}}'}), ('kit_store', {'kind': 'text', 'text': '{{text#1}}'}),
                        variables=TYPED[:1], settings={'limits.max_tool_calls': 5}, tools=['kit_read', 'kit_store']))
        status, out, err = self.tureen('recipe', 'run', 'Replay', '--var', 'topic=sea', '--explain', '--yes',
                                       'network')
        self.assertEqual((status, err), (statuses.OK, ''))
        lines = out.splitlines()
        for words in ('Recipe: Replay', 'Form: Steps', 'Steps, with the variables filled', '  Step 1: Look (kit_read)',
                      '    {"key": "sea"}', '  Step 2: Keep (kit_store)', '    {"kind": "text", "text": "{{text#1}}"}',
                      'Tools: Look, Keep', 'Limits and approval, for a command',
                      '  Maximum tool calls (limits.max_tool_calls): 5, set by the recipe; was 100', 'It can run.'):
            self.assertIn(words, lines)
        self.assertTrue(any(line.startswith('  ') and '(approval.network)' in line and '--yes network' in line
                            for line in lines), out)
        self.assertEqual((self.tasks(), self.kit['kit_read'].calls), ([], []))
        status, out, _err = self.tureen('recipe', 'run', 'Replay', '--var', 'topic=sea', '--explain', '--json')
        made = json.loads(out)
        self.assertEqual((status, made['steps'][0], made['canRun'], made['tools']),
                         (statuses.OK, {'tool': 'kit_read', 'args': {'key': 'sea'}}, True, ['kit_read', 'kit_store']))
        self.assertEqual(made['values'], {'topic': 'sea'})
        self.assertEqual(self.tasks(), [])

    def test_a_prompt_filled_its_roles_and_what_stops_it(self):
        self.keep(prompted('Look up {{what}}.', system='Be {{how}}.',
                           variables=[{'name': 'what', 'type': 'text'}, {'name': 'how', 'type': 'text',
                                                                         'default': 'brief'}]))
        status, out, _err = self.tureen('recipe', 'run', 'Asked', '--var', 'what=the sea', '--explain')
        self.assertEqual(status, statuses.USAGE)
        lines = out.splitlines()
        for words in ('Prompt, with the variables filled', '  Look up the sea.',
                      'System prompt, with the variables filled', '  Be brief.', 'Roles', '  orchestrator: Not bound',
                      'It cannot run:', f'  {recipe.unbound_words()}'):
            self.assertIn(words, lines)
        self.db.settings.bind_role('orchestrator', 'a41d', 'one')
        status, out, _err = self.tureen('recipe', 'run', 'Asked', '--var', 'what=the sea', '--explain')
        self.assertEqual(status, statuses.OK)
        self.assertIn('  orchestrator: one on Local', out.splitlines())
        self.assertEqual((self.tasks(), self.chat.call_count), ([], 0))

    def test_a_tool_switched_off_is_said_before_any_run(self):
        self.keep(steps(('kit_read', {'key': 'a'}), ('kit_counted', {})))
        with patch.object(recipe.Words, 'default', lambda _self: ['kit_read']):
            status, out, err = self.tureen('recipe', 'run', 'Replay')
            self.assertEqual((status, out, self.tasks()), (statuses.USAGE, '', []))
            self.assertIn('This recipe needs tools that are switched off:', err)
            status, out, err = self.tureen('recipe', 'run', 'Replay', '--explain', '--json')
            self.assertEqual(status, statuses.USAGE)
            self.assertEqual(json.loads(out)['switchedOff'], ['kit_counted'])

    def test_findings_for_a_command_are_said_and_nothing_is_sent(self):
        self.db.settings.set('limits.max_tool_calls', 3, profile='cli')
        self.keep(steps(('kit_read', {'key': 'a'}), settings={'limits.max_tool_calls': 10}))
        status, out, err = self.tureen('recipe', 'run', 'Replay')
        self.assertEqual((status, out), (statuses.USAGE, ''))
        self.assertTrue(err.startswith('tureen: This recipe cannot run: settings.limits.max_tool_calls'), err)
        status, out, err = self.tureen('recipe', 'run', 'Replay', '--explain')
        self.assertEqual(status, statuses.USAGE)
        self.assertIn('It cannot run:', out)
        self.assertEqual(self.tasks(), [])


class ApprovalTests(Case):
    def fetch(self, **more):
        self.keep(steps(('kit_network', {'url': NETWORK}), ('kit_store', {'kind': 'text', 'text': 'Fetched.'}),
                        **more))

    def test_yes_once_on_the_terminal(self):
        self.fetch()
        screen = Screen(self)
        status, out, _err = self.tureen('recipe', 'run', 'Replay', screen=screen, steps=(b'y\n',))
        self.assertEqual((status, out), (statuses.OK, 'Fetched.\n'))
        self.assertIn('Tool: kit_network', screen.text())
        self.assertEqual(self.kit['kit_network'].calls, [{'url': NETWORK}])

    def test_yes_lets_the_class_run_unasked_over_a_recipe_s_tightened_approval(self):
        self.fetch(settings={'approval.network': 'always'})
        status, out, err = self.tureen('recipe', 'run', 'Replay', '--yes', 'network')
        self.assertEqual((status, out), (statuses.OK, 'Fetched.\n'), err)
        self.assertEqual(self.request()['yes'], ['network'])
        self.assertEqual(self.kit['kit_network'].calls, [{'url': NETWORK}])

    def test_with_no_terminal_the_step_is_refused_with_3(self):
        self.fetch()
        status, out, err = self.tureen('recipe', 'run', 'Replay')
        self.assertEqual((status, out), (statuses.REFUSED, ''), err)
        self.assertIn('tureen: Step 1: Fetch: refused\n', err)
        self.assertEqual(self.kit['kit_network'].calls, [])
        self.fetch(name='Failing', whenUnattended='fail')
        status, out, err = self.tureen('recipe', 'run', 'Failing')
        self.assertEqual((status, out), (statuses.REFUSED, ''), err)

    def test_ask_window_with_no_terminal_waits_for_a_window_s_answer(self):
        self.fetch()
        answered: list = []
        waiting = threading.Event()
        wait = approver.Window.answer

        def asked(window, question):
            waiting.set()
            return wait(window, question)

        def window():
            try:
                if not waiting.wait(WAIT):
                    raise AssertionError('The command never came to wait')
                found = until(lambda: next((task for task in self.tasks()
                                            if task['status']['state'] in rec.WAITING), None), WAIT)
                answered.append(self.respond(found['id'], policy.ALLOW_ONCE))
            except BaseException as error:
                answered.append(error)
        thread = threading.Thread(target=window, daemon=True)
        thread.start()
        with patch.object(approver.Window, 'answer', asked):
            status, out, err = self.tureen('recipe', 'run', 'Replay', '--ask-window')
        thread.join(WAIT)
        self.assertEqual((status, out), (statuses.OK, 'Fetched.\n'), err)
        self.assertNotIsInstance(answered[0], BaseException)
        self.assertIn('tureen: The question was answered in Tureen’s window.\n', err)
        self.assertEqual(self.request()['askWindow'], True)
        self.assertEqual(self.kit['kit_network'].calls, [{'url': NETWORK}])


class EndingTests(Case):
    def test_a_failed_step_gives_1_and_is_named(self):
        self.keep(steps(('kit_read', {'key': 'a'}), ('kit_raise', {}), ('kit_read', {'key': 'b'})))
        status, out, err = self.tureen('recipe', 'run', 'Replay')
        self.assertEqual((status, out), (statuses.FAILED, ''))
        self.assertIn('tureen: Step 2 (Raise) failed: ', err)
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}])

    def test_a_step_that_cannot_be_filled_gives_1(self):
        self.keep(steps(('kit_read', {'key': 'a'}), ('kit_read', {'key': '{{text#1}}'})))
        status, out, err = self.tureen('recipe', 'run', 'Replay')
        self.assertEqual((status, out), (statuses.FAILED, ''), err)
        self.assertIn('Step 2 (Look) failed: ', err)

    def test_a_limit_gives_4_and_a_result_not_checked_is_said(self):
        self.keep(steps(('kit_read', {'key': 'a'}), ('kit_read', {'key': 'b'}), settings={'limits.max_tool_calls': 1},
                        result={'type': 'string'}))
        status, out, err = self.tureen('recipe', 'run', 'Replay')
        self.assertEqual(status, statuses.LIMIT, err)
        self.assertIn('tureen: Its result was not checked: the run did not end with a final answer.\n', err)
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}])

    def test_a_limit_with_fail_gives_4(self):
        self.keep(steps(('kit_read', {'key': 'a'}), ('kit_read', {'key': 'b'}), settings={'limits.max_tool_calls': 1},
                        whenUnattended='fail'))
        status, out, err = self.tureen('recipe', 'run', 'Replay')
        self.assertEqual((status, out), (statuses.LIMIT, ''), err)
        self.assertIn('reached the limit limits.max_tool_calls', err)

    def test_an_answer_that_does_not_fit_gives_1_and_is_printed(self):
        self.keep(stored_text('Blue.') | {'result': {'type': 'object'}})
        status, out, err = self.tureen('recipe', 'run', 'Replay')
        self.assertEqual((status, out), (statuses.FAILED, 'Blue.\n'), err)
        self.assertIn('The answer does not fit the recipe’s result', err)
        status, out, err = self.tureen('recipe', 'run', 'Replay', '--json')
        self.assertEqual(status, statuses.FAILED)
        self.assertEqual(json.loads(out.splitlines()[-1])['type'], ev.RUN_ERROR)
        self.keep(stored_text('{}') | {'name': 'Fits', 'result': {'type': 'object'}})
        status, out, err = self.tureen('recipe', 'run', 'Fits')
        self.assertEqual((status, out, err.count('not checked')), (statuses.OK, '{}\n', 0))

    def test_the_status_of_each_ending(self):
        made = runner.Runner.__new__(runner.Runner)
        made.options = options.Options()
        made.printer = runner.Printer(Output(io.StringIO(), io.StringIO()), made.options, False)
        for code, status in (('error', statuses.FAILED), ('invalid', statuses.FAILED), ('result', statuses.FAILED),
                             ('check', statuses.FAILED),
                             ('rejected', statuses.REFUSED), ('refused', statuses.REFUSED),
                             ('nobody', statuses.REFUSED), ('unanswered', statuses.REFUSED),
                             ('limit', statuses.LIMIT)):
            made.printer.closing = {'type': ev.RUN_ERROR, 'code': code, 'message': 'x'}
            given = runner.status_of(rec.FAILED, code)
            self.assertEqual(run.recipe_ending(made, given), status, code)
        for key in ('limit', 'stuck', 'contextFull'):
            made.printer.closing = {'type': ev.RUN_FINISHED, 'metadata': {ev.TUREEN: {key: {'value': 1}}}}
            self.assertEqual(run.recipe_ending(made, statuses.OK), statuses.LIMIT)
        made.printer.closing = {'type': ev.RUN_FINISHED, 'metadata': {ev.TUREEN: {'unanswered': True}}}
        self.assertEqual(run.recipe_ending(made, statuses.OK), statuses.REFUSED)


class KeepTests(Case):
    def test_no_log_is_refused_with_2_and_says_why(self):
        self.keep(stored_text('Done.'))
        status, out, err = self.tureen('recipe', 'run', 'Replay', '--no-log')
        self.assertEqual((status, out, err), (statuses.USAGE, '', f'tureen: {recipe.no_log_words()}\n'))
        self.assertEqual(self.tasks(), [])

    def test_save_puts_it_in_the_history_and_without_it_it_is_in_the_activity(self):
        self.keep(steps(('kit_read', {'key': 'a'}), ('kit_store', {'kind': 'text', 'text': 'Done.'})))
        status, _out, _err = self.tureen('recipe', 'run', 'Replay', '--save')
        self.assertEqual(status, statuses.OK)
        saved = self.task_of()['contextId']
        status, _out, _err = self.tureen('recipe', 'run', 'Replay')
        self.assertEqual(status, statuses.OK)
        recorded = self.task_of()['contextId']
        listed = {origin: [session['contextId'] for session in
                           self.command_client.list_sessions({'origin': origin})['sessions']]
                  for origin in ('window', 'cli')}
        self.assertEqual(listed, {'window': [saved], 'cli': [recorded]})
        status, out, err = self.tureen('history', 'show', recorded)
        self.assertEqual(status, statuses.OK, err)
        lines = out.splitlines()
        for words in ('Run 1', 'completed', 'Recipe: Replay', 'Step 1: Look', 'Step 2: Keep'):
            self.assertTrue(any(words in line for line in lines), (words, out))
        self.assertFalse(any(line.strip() == 'Prompt:' or line.strip().startswith('Prompt: recipe')
                             for line in lines), out)


class SameValueTests(Case):
    def test_a_setting_given_the_value_it_replaces_is_not_listed_as_a_change(self):
        document = steps(('kit_read', {'key': 'a'}), settings={'limits.max_tool_calls': 5, 'approval.paid': 'always'})
        status, out, err = self.tureen('recipe', 'import', self.written(document), '--dry-run')
        self.assertEqual((status, err), (statuses.OK, ''))
        lines = out.splitlines()
        self.assertIn('  limits.max_tool_calls: 5, was 100', lines)
        self.assertNotIn('Changes', lines)
        self.assertFalse(any('approval.paid' in line for line in lines), out)
        self.keep(document)
        status, out, _err = self.tureen('recipe', 'show', 'Replay')
        self.assertEqual(status, statuses.OK)
        self.assertFalse(any('approval.paid' in line for line in out.splitlines()), out)
        # The table of settings still says the recipe sets it, with no "was".
        status, out, _err = self.tureen('recipe', 'run', 'Replay', '--explain')
        self.assertEqual(status, statuses.OK)
        lines = out.splitlines()
        self.assertIn('  Paid hosts (approval.paid): Ask Every Time, set by the recipe', lines)
        self.assertIn('  Maximum tool calls (limits.max_tool_calls): 5, set by the recipe; was 100', lines)
        self.assertEqual(self.tasks(), [])


class ImportExportTests(Case):
    def test_a_clean_file_is_kept_and_what_it_tightens_said(self):
        path = self.written(steps(('kit_read', {'key': 'a'}), settings={'limits.max_tool_calls': 5}))
        status, out, err = self.tureen('recipe', 'import', path, '--dry-run')
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertIn('Replay can be imported. Nothing was kept.', out)
        self.assertIn('  limits.max_tool_calls: 5, was 100', out)
        self.assertEqual(self.command_client.list_recipes()['recipes'], [])
        status, out, err = self.tureen('recipe', 'import', path)
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertEqual(out.splitlines()[0], 'Imported Replay.')
        self.assertEqual([item['name'] for item in self.command_client.list_recipes()['recipes']], ['Replay'])
        # Its name taken, whatever its case.
        path = self.written(dict(steps(('kit_read', {'key': 'a'})), name='REPLAY'), 'again.json')
        status, out, err = self.tureen('recipe', 'import', path)
        self.assertEqual((status, out), (statuses.USAGE, ''))
        self.assertIn('name', err)
        self.assertTrue(err.endswith('tureen: Nothing was imported.\n'), err)
        status, out, _err = self.tureen('recipe', 'import', path, '--json')
        self.assertEqual(status, statuses.USAGE)
        self.assertTrue(json.loads(out)['findings'])

    def test_the_skills_it_names_are_shown_and_those_not_on_said_as_it_is_imported(self):
        path = self.written(prompted('Do sums.', name='Summer', skills=['sums', 'tidy']))
        line = 'Names skills that are not on here, and runs without them: sums, tidy.'
        for argv in (('--dry-run',), ()):
            status, out, err = self.tureen('recipe', 'import', path, *argv)
            self.assertEqual((status, err), (statuses.OK, ''))
            self.assertIn(line, out.splitlines())
        status, out, _err = self.tureen('recipe', 'show', 'Summer')
        self.assertIn('Skills: sums, tidy', out.splitlines())

    def test_findings_and_files_that_are_not_recipes(self):
        path = self.written(steps(('kit_read', {'key': '{{nothing}}'}), colour='blue'))
        status, out, err = self.tureen('recipe', 'import', path)
        self.assertEqual((status, out), (statuses.USAGE, ''))
        self.assertIn('tureen: colour', err)
        self.assertIn('nothing', err)
        for data in (b'not json', b'["a list"]', b'{"a": "' + b'x' * (3 * 1024 * 1024) + b'"}'):
            path = self.file('bad.json', data)
            status, out, err = self.tureen('recipe', 'import', path)
            self.assertEqual((status, out), (statuses.USAGE, ''), err)
            self.assertTrue(err.startswith(f'tureen: {path}: '), err)
        self.assertEqual(self.command_client.list_recipes()['recipes'], [])

    def test_export_then_import_gives_the_same_document(self):
        document = steps(('kit_read', {'key': '{{topic}} {{count}} {{draft}} {{tone}}'}), variables=TYPED, description='Ünïcode “quotes”.')
        self.keep(document)
        status, out, err = self.tureen('recipe', 'export', 'replay')
        self.assertEqual((status, err), (statuses.OK, ''))
        kept = self.command_client.get_recipe({'name': 'Replay'})['document']
        self.assertEqual(out, recipe_json(kept))
        folder = tempfile.mkdtemp(dir=BASES[0])
        status, out, err = self.tureen('recipe', 'export', 'Replay', '-o', folder)
        self.assertEqual(status, statuses.OK, err)
        path = out.strip()
        self.assertEqual(os.path.dirname(path), folder)
        with open(path, 'rb') as made:
            data = made.read()
        self.assertEqual(data, recipe_json(kept).encode())
        status, out, _err = self.tureen('recipe', 'export', 'Replay', '-o', folder)
        self.assertNotEqual(out.strip(), path)  # never replaced
        self.engine.delete_recipe({'id': self.command_client.get_recipe({'name': 'Replay'})['id']})
        status, _out, err = self.tureen('recipe', 'import', path)
        self.assertEqual(status, statuses.OK, err)
        self.assertEqual(self.command_client.get_recipe({'name': 'Replay'})['document'], kept)


class AgentRecipeTests(Case):
    """`tureen recipe run --folder` (step 9, WP-230): a recipe that works in a folder, in folders the test made under a
    temporary folder, the folder store's home folder the test's own; commands in "ask by rule" and none run."""

    def setUp(self):
        super().setUp()
        self.root = os.path.realpath(tempfile.mkdtemp(dir=BASES[0]))
        self.home, self.work, self.other = (os.path.join(self.root, name) for name in ('home', 'work', 'other'))
        for path in (self.home, self.work, self.other):
            os.makedirs(path)
        self.db.folders.environ = {'HOME': self.home}
        self.runtime.engine.containment = contain.Check(contain.ASK_BY_RULE, contain.SWITCHED_OFF, 'Not contained.')
        self.notes = os.path.join(self.work, 'notes.txt')
        with open(self.notes, 'w', encoding='utf-8') as stream:
            stream.write('one\ntwo\nthree\n')
        self.keep(prompted('Tidy notes.txt.', name='Tidy', preset='agent', roles=ORCHESTRATOR))

    def edit(self):
        self.replies([piece(calls=[call('edit', path='notes.txt', old_text='two', new_text='TWO')]), done()],
                     [piece('Tidied.'), done()])

    def content(self):
        with open(self.notes, encoding='utf-8') as stream:
            return stream.read()

    def offered(self, index=0) -> list:
        return [tool['function']['name'] for tool in self.calls[index]['tools'] or []]

    def test_in_a_granted_folder_a_scripted_model_edits_a_file_there(self):
        self.db.folders.add(self.work, trust='trusted')
        self.edit()
        status, out, err = self.tureen('recipe', 'run', 'Tidy', '--folder', self.work)
        self.assertEqual((status, out), (statuses.OK, 'Tidied.\n'), err)
        self.assertEqual(err, 'tureen: Turn 1\ntureen: Turn 1: Edit File: done · '
                              f'{self.notes}: 1 line added, 1 line removed\ntureen: Turn 2\n')
        self.assertEqual(self.content(), 'one\nTWO\nthree\n')
        request = self.request()
        self.assertEqual(('preset' in request, request['folder']), (False, self.work))
        self.assertNotIn('runGrants', request)
        self.assertIn('read', self.offered())
        # A recipe's run has no tools of sub-agents, even one that works in a folder with none named (WP-262).
        self.assertFalse({'spawn_agent', 'wait_agent', 'send_input', 'close_agent', 'list_agents'}
                         & (set(request['tools']) | set(self.offered())))

    def test_a_folder_no_grant_holds_is_asked_about_for_this_run_alone(self):
        self.edit()
        screen = Screen(self)
        status, out, err = self.tureen('recipe', 'run', 'Tidy', '--folder', self.work, screen=screen,
                                       steps=(b'y\n', b'y\n'))
        self.assertEqual((status, out), (statuses.OK, 'Tidied.\n'), err)
        self.assertIn('tureen: Grant this folder for this run only?', screen.text())
        self.assertEqual(self.content(), 'one\nTWO\nthree\n')
        self.assertEqual(self.request()['runGrants'], [{'path': self.work}])
        self.assertEqual(self.db.folders.folders(), [])
        # Answered no: nothing is granted and nothing starts.
        count = len(self.tasks())
        status, out, err = self.tureen('recipe', 'run', 'Tidy', '--folder', self.work, screen=Screen(self),
                                       steps=(b'\n',))
        self.assertEqual((status, out), (statuses.REFUSED, ''))
        self.assertIn('tureen: Nothing was granted, so the run was not started.', err)
        self.assertEqual(len(self.tasks()), count)

    def test_the_home_folder_is_asked_about_a_second_time(self):
        self.replies([piece('Hello.'), done()])
        screen = Screen(self)
        status, out, err = self.tureen('recipe', 'run', 'Tidy', '--folder', self.home, screen=screen,
                                       steps=(b'y\n', b'y\n'))
        self.assertEqual((status, out), (statuses.OK, 'Hello.\n'), err)
        self.assertIn('holds your whole home folder', screen.text().replace('\n    ', ' '))
        self.assertEqual(self.request()['runGrants'], [{'path': self.home, 'homeConfirmed': True}])
        self.assertEqual(self.db.folders.folders(), [])

    def test_unattended_a_folder_no_grant_holds_is_refused_with_3_and_a_granted_one_runs(self):
        for extra in ((), ('--yes', 'write')):
            with self.subTest(extra=extra):
                status, out, err = self.tureen('recipe', 'run', 'Tidy', *extra, '--folder', self.work)
                self.assertEqual((status, out), (statuses.REFUSED, ''))
                self.assertIn(f'{self.work} is not a granted folder, and there is no terminal here', err)
                self.assertIn('Grant it in Tureen’s window, under Folders in Preferences.', err)
        self.assertEqual((self.tasks(), self.chat.call_count), ([], 0))
        # Granted, it starts; a question has nobody to answer it and is refused, as whenUnattended says.
        self.db.folders.add(self.work, trust='ask')
        # refuse: the model is told and carries on, and the run ends as it does; fail: the run fails, with 3.
        for when, ending in (('refuse', statuses.OK), ('fail', statuses.REFUSED)):
            with self.subTest(whenUnattended=when):
                self.keep(prompted('Tidy notes.txt.', name=f'Tidy {when}', preset='agent', roles=ORCHESTRATOR,
                                   whenUnattended=when))
                self.edit()
                status, out, err = self.tureen('recipe', 'run', f'Tidy {when}', '--folder', self.work)
                self.assertEqual(status, ending, err)
                self.assertIn('tureen: Turn 1: Edit File: refused', err)
                self.assertIn('edit needs to be asked about, and there is no terminal here to ask on.', err)
                self.assertEqual(self.content(), 'one\ntwo\nthree\n')
        self.script.clear()

    def test_without_a_folder_gone_or_for_a_recipe_in_no_folder_it_is_bad_arguments(self):
        for argv, words in (
                ((), recipe.no_folder_words()),
                (('--folder', os.path.join(self.root, 'gone')), f'There is no folder at {self.root}/gone.'),
                (('--allow-folder', self.other), '--allow-folder needs --folder: the folder the run works in comes '
                                                 'first.')):
            with self.subTest(argv=argv):
                status, out, err = self.tureen('recipe', 'run', 'Tidy', *argv)
                self.assertEqual((status, out, err), (statuses.USAGE, '', f'tureen: {words}\n'))
        # One that names a tool for files and commands, and no preset, works in a folder too.
        self.keep(prompted('Read notes.txt.', name='Reads', roles=ORCHESTRATOR, tools=['read']))
        status, out, err = self.tureen('recipe', 'run', 'Reads')
        self.assertEqual((status, out, err), (statuses.USAGE, '', f'tureen: {recipe.no_folder_words()}\n'))
        self.keep(prompted('Say hi.', roles=ORCHESTRATOR))
        for argv in (('--folder', self.work), ('--folder', self.work, '--allow-folder', self.other)):
            with self.subTest(argv=argv):
                status, out, err = self.tureen('recipe', 'run', 'Asked', *argv)
                self.assertEqual((status, out, err),
                                 (statuses.USAGE, '', f'tureen: {recipe.folderless_words()}\n'))
        self.assertEqual(recipe.folderless_words(), 'This recipe works in no folder: --folder and --allow-folder are '
                                                    'for a recipe with tools for files and commands.')
        self.assertEqual(recipe.no_folder_words(), 'This recipe works in a folder, and none was given. Give one with '
                                                   '--folder.')
        self.assertEqual((self.tasks(), self.chat.call_count), ([], 0))

    def test_explain_show_and_import_say_it_works_in_a_folder(self):
        folder_words = '  Works in a folder you choose, with the agent’s file and command tools'
        status, out, _err = self.tureen('recipe', 'run', 'Tidy', '--explain')
        self.assertEqual(status, statuses.USAGE)
        lines = out.splitlines()
        for words in ('Changes', folder_words, 'It cannot run:', f'  {recipe.no_folder_words()}'):
            self.assertIn(words, lines)
        self.assertIn('Read File, Write File, Edit File', out)
        status, out, _err = self.tureen('recipe', 'run', 'Tidy', '--explain', '--folder', self.work,
                                        '--allow-folder', self.other)
        self.assertEqual(status, statuses.OK)
        for words in (folder_words, f'  Working folder: {self.work}', f'  Further folder: {self.other}'):
            self.assertIn(words, out.splitlines())
        status, out, _err = self.tureen('recipe', 'run', 'Tidy', '--explain', '--json', '--folder', self.work)
        made = json.loads(out)
        self.assertEqual((made['worksInFolder'], made['folder'], made['allowedFolders'],
                          made['tightens']['worksInFolder'], made['canRun']), (True, self.work, [], True, True))
        self.assertNotIn('preset', made)
        self.assertEqual((self.tasks(), self.chat.call_count), ([], 0))
        status, out, _err = self.tureen('recipe', 'show', 'Tidy')
        self.assertEqual(status, statuses.OK)
        self.assertIn(folder_words, out.splitlines())
        self.assertIn('Tools: All of Tureen’s tools, and those for files and commands', out.splitlines())
        path = self.written(prompted('Tidy notes.txt.', name='Again', preset='agent', tools=['read', 'edit']))
        status, out, err = self.tureen('recipe', 'import', path, '--dry-run')
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertIn(folder_words, out.splitlines())
        self.assertIn('  Tools: Read File, Edit File', out.splitlines())
        # Imported, it says so too.
        status, out, err = self.tureen('recipe', 'import', path)
        self.assertEqual((status, err), (statuses.OK, ''))
        lines = out.splitlines()
        self.assertEqual(lines[0], 'Imported Again.')
        self.assertEqual(lines[lines.index('Changes') + 1], folder_words)
        # A recipe that works in no folder says nothing of the kind.
        self.keep(prompted('Say hi.', roles=ORCHESTRATOR))
        status, out, _err = self.tureen('recipe', 'show', 'Asked')
        self.assertNotIn(folder_words, out.splitlines())

    def test_explain_says_a_folder_no_grant_holds_would_be_asked_about_and_asks_nothing(self):
        self.db.folders.add(self.other, trust='ask')
        status, out, _err = self.tureen('recipe', 'run', 'Tidy', '--explain', '--folder', self.work,
                                        '--allow-folder', self.other)
        self.assertEqual(status, statuses.OK)
        lines = out.splitlines()
        working = lines.index(f'  Working folder: {self.work}')
        self.assertEqual(lines[working + 1], f'    {recipe.not_granted_words()}')
        self.assertEqual(lines[working + 2], f'  Further folder: {self.other}')
        self.assertEqual(lines[-1], 'It can run on a terminal, once each folder no grant holds is granted there for '
                                    'this run.')
        self.assertNotIn('It can run.', lines)
        self.assertEqual(recipe.not_granted_words(), 'Not a granted folder: a run asks on a terminal whether to grant '
                                                     'it for this run only, and with no terminal it is not started.')
        status, out, _err = self.tureen('recipe', 'run', 'Tidy', '--explain', '--json', '--folder', self.work,
                                        '--allow-folder', self.other)
        made = json.loads(out)
        self.assertEqual((made['folderGranted'], made['notGranted'], made['canRun']), (False, [self.work], True))
        # Granted, it can run, and says nothing more.
        self.db.folders.add(self.work, trust='ask')
        status, out, _err = self.tureen('recipe', 'run', 'Tidy', '--explain', '--folder', self.work)
        lines = out.splitlines()
        self.assertEqual((status, lines[-1]), (statuses.OK, 'It can run.'))
        self.assertNotIn(f'    {recipe.not_granted_words()}', lines)
        status, out, _err = self.tureen('recipe', 'run', 'Tidy', '--explain', '--json', '--folder', self.work)
        made = json.loads(out)
        self.assertEqual((made['folderGranted'], made['notGranted']), (True, []))
        # Nothing was asked, granted or sent.
        self.assertEqual(sorted(row['path'] for row in self.db.folders.folders()), sorted([self.work, self.other]))
        self.assertEqual((self.tasks(), self.chat.call_count), ([], 0))

    def test_yes_answers_a_write_and_never_a_command(self):
        self.db.folders.add(self.work, trust='ask')
        with open(os.path.join(self.work, 'check.sh'), 'w', encoding='utf-8') as stream:
            stream.write('touch ran\n')
        self.keep(prompted('Write it and check.', name='Write', preset='agent', roles=ORCHESTRATOR,
                           tools=['write', 'shell']))
        self.replies([piece(calls=[call('write', path='out.txt', content='made\n')]), done()],
                     [piece(calls=[call('shell', command='sh check.sh')]), done()],
                     [piece('Done.'), done()])
        status, out, err = self.tureen('recipe', 'run', 'Write', '--yes', 'write', '--folder', self.work)
        self.assertEqual((status, out), (statuses.OK, 'Done.\n'), err)
        self.assertEqual(self.request()['yes'], ['write'])
        with open(os.path.join(self.work, 'out.txt'), encoding='utf-8') as stream:
            self.assertEqual(stream.read(), 'made\n')
        self.assertIn('tureen: Turn 1: Write File: done', err)
        self.assertIn('tureen: Turn 2: Run Command: refused', err)
        self.assertFalse(os.path.exists(os.path.join(self.work, 'ran')))
        # A command's execution is never answered by --yes: refused before anything is sent.
        count = len(self.tasks())
        status, out, err = self.tureen('recipe', 'run', 'Write', '--yes', 'execute', '--folder', self.work)
        self.assertEqual((status, out), (statuses.USAGE, ''))
        self.assertIn('--yes execute is not allowed: a call that runs a program is always asked about.', err)
        self.assertEqual(len(self.tasks()), count)

    def test_a_command_an_agent_started_is_refused_the_run_with_3(self):
        self.db.folders.add(self.work, trust='trusted')
        status, out, err = self.marked('recipe', 'run', 'Tidy', '--folder', self.work)
        self.assertEqual((status, out, err), (statuses.REFUSED, '', f'tureen: {marked_words()}\n'))
        self.assertEqual((self.tasks(), self.chat.call_count, self.content()), ([], 0, 'one\ntwo\nthree\n'))
        # --explain reads only, and it may.
        status, out, err = self.marked('recipe', 'run', 'Tidy', '--folder', self.work, '--explain')
        self.assertEqual((status, err), (statuses.OK, ''))

    def checked(self, tries=None, name='Checked'):
        """A recipe that works in a folder whose check is a script the test wrote in the working folder: it echoes, and
        passes only where done.txt is there."""
        with open(os.path.join(self.work, 'check.sh'), 'w', encoding='utf-8') as stream:
            stream.write('echo checking\ntest -f done.txt\n')
        check = {'command': 'sh check.sh', **({'tries': tries} if tries is not None else {})}
        document = prompted('Finish it.', name=name, preset='agent', roles=ORCHESTRATOR, check=check)
        self.keep(document)
        return document

    def test_explain_show_and_import_say_what_its_check_runs(self):
        """WP-231: the Changes lines, the command whole on its line, and how many times the model may fix the work
        where it is more than once; in words and as JSON; nothing asked, run or sent."""
        runs = '  When the run ends, runs this command in the folder: sh check.sh'
        tries = '  If it fails, the model is told and may fix the work, up to 2 times, before the run fails.'
        self.checked(tries=2)
        status, out, _err = self.tureen('recipe', 'run', 'Checked', '--explain', '--folder', self.work)
        self.assertEqual(status, statuses.OK)
        lines = out.splitlines()
        changes = lines.index('Changes')
        self.assertEqual(lines[changes + 1:changes + 4],
                         ['  Works in a folder you choose, with the agent’s file and command tools', runs, tries])
        status, out, _err = self.tureen('recipe', 'run', 'Checked', '--explain', '--json', '--folder', self.work)
        self.assertEqual(json.loads(out)['tightens']['check'], {'command': 'sh check.sh', 'tries': 2})
        status, out, _err = self.tureen('recipe', 'show', 'Checked')
        self.assertEqual(status, statuses.OK)
        lines = out.splitlines()
        self.assertEqual(lines[lines.index(runs) + 1], tries)
        status, out, _err = self.tureen('recipe', 'show', 'Checked', '--json')
        self.assertEqual(json.loads(out)['document']['check'], {'command': 'sh check.sh', 'tries': 2})
        # One try: the command's line alone. Imported, tried and kept, it says so.
        document = prompted('Finish it.', name='Once', preset='agent', check={'command': 'make check'})
        path = self.written(document)
        status, out, _err = self.tureen('recipe', 'import', path, '--dry-run', '--json')
        self.assertEqual(json.loads(out)['tightens']['check'], {'command': 'make check', 'tries': 1})
        for argv in (('--dry-run',), ()):
            with self.subTest(argv=argv):
                status, out, err = self.tureen('recipe', 'import', path, *argv)
                self.assertEqual((status, err), (statuses.OK, ''))
                lines = out.splitlines()
                once = lines.index('  When the run ends, runs this command in the folder: make check')
                self.assertFalse(lines[once + 1:] and lines[once + 1].startswith('  If it fails'), lines)
        self.assertEqual((self.tasks(), self.chat.call_count), ([], 0))
        self.assertEqual(recipe.check_lines({'command': 'a\tb', 'tries': 1}),
                         ['  When the run ends, runs this command in the folder: a⟨U+0009⟩b'])

    def test_a_check_that_fails_past_its_tries_ends_with_1_and_says_why(self):
        self.db.folders.add(self.work, trust='trusted')
        self.db.rules.add('command', prefix=['sh', 'check.sh'])
        self.checked()
        self.replies([piece('Done.'), done()], [piece('Done again.'), done()])
        status, out, err = self.tureen('recipe', 'run', 'Checked', '--folder', self.work)
        self.assertEqual((status, out), (statuses.FAILED, ''), err)
        lines = err.splitlines()
        self.assertEqual(lines[:8], [
            'tureen: Turn 1', 'tureen: The recipe’s check, run 1',
            'tureen: The recipe’s check, run 1: Run Command: failed · sh check.sh · Exit code 1',
            'tureen: Turn 2', 'tureen: The recipe’s check, run 2',
            'tureen: The recipe’s check, run 2: Run Command: failed · sh check.sh · Exit code 1',
            'tureen: The recipe’s check failed: sh check.sh ended with exit status 1.', '  '])
        self.assertTrue(lines[8].startswith('  Exit code 1. It ran on this computer, not contained, in '), lines[8])
        self.assertEqual(lines[9:11], ['  Its output:', '  checking'])
        status, out, err = self.tureen('recipe', 'run', 'Checked', '--folder', self.work, '--json')
        self.assertEqual(status, statuses.FAILED, err)
        closing = json.loads(out.splitlines()[-1])
        self.assertEqual((closing['type'], closing['code']), (ev.RUN_ERROR, 'check'))
        self.assertTrue(closing['message'].startswith('The recipe’s check failed: sh check.sh ended with exit '
                                                      'status 1.\n\n'))

    def test_its_question_on_the_terminal_says_it_is_the_check_and_yes_never_answers_it(self):
        self.db.folders.add(self.work, trust='trusted')
        self.checked()
        with open(os.path.join(self.work, 'done.txt'), 'w', encoding='utf-8') as stream:
            stream.write('ok\n')
        self.replies([piece('Done.'), done()])
        screen = Screen(self)
        status, out, err = self.tureen('recipe', 'run', 'Checked', '--folder', self.work, screen=screen,
                                       steps=(b'y\n',))
        self.assertEqual((status, out), (statuses.OK, 'Done.\n'), err)
        shown = ' '.join(screen.text().split())
        self.assertIn(' '.join(approver.check_fact_words().split()), shown)
        self.assertIn('sh check.sh', shown)
        # With no terminal, --yes write answers nothing of it: refused, and the run fails on its check.
        self.replies([piece('Done.'), done()])
        status, out, err = self.tureen('recipe', 'run', 'Checked', '--folder', self.work, '--yes', 'write')
        self.assertEqual((status, out), (statuses.FAILED, ''), err)
        self.assertIn('tureen: The recipe’s check did not run, so the run failed: ', err)

    def test_export_then_import_gives_the_same_recipe_with_a_check(self):
        document = self.checked(tries=3)
        status, out, err = self.tureen('recipe', 'export', 'Checked')
        self.assertEqual((status, err, json.loads(out)), (statuses.OK, '', document))
        kept = self.command_client.get_recipe({'name': 'Checked'})
        path = self.file('checked.json', out)
        self.engine.delete_recipe({'id': kept['id']})
        status, _out, err = self.tureen('recipe', 'import', path)
        self.assertEqual(status, statuses.OK, err)
        self.assertEqual(self.command_client.get_recipe({'name': 'Checked'})['document'], document)

    def test_export_then_import_gives_the_same_recipe_that_works_in_a_folder(self):
        status, out, err = self.tureen('recipe', 'export', 'Tidy')
        self.assertEqual((status, err), (statuses.OK, ''))
        kept = self.command_client.get_recipe({'name': 'Tidy'})
        self.assertEqual(json.loads(out), kept['document'])
        self.assertEqual(json.loads(out)['preset'], 'agent')
        path = self.file('tidy.json', out)
        self.engine.delete_recipe({'id': kept['id']})
        status, _out, err = self.tureen('recipe', 'import', path)
        self.assertEqual(status, statuses.OK, err)
        self.assertEqual(self.command_client.get_recipe({'name': 'Tidy'})['document'], kept['document'])


class WorkspaceTests(Workspace, Case):
    """WP-237: `tureen recipe run --folder` naming the Flatpak's workspace before the window has granted it makes it,
    as `tureen run` does (`test_cli_agent.WorkspaceTests`), and asks about it for this run alone."""

    def setUp(self):
        super().setUp()
        self.flatpak()
        self.keep(prompted('Say hello.', name='Hello', preset='agent', roles=ORCHESTRATOR))

    def test_the_workspace_is_made_asked_about_and_granted_for_this_run_alone(self):
        self.replies([piece('Hello.'), done()])
        screen = Screen(self)
        status, out, err = self.tureen('recipe', 'run', 'Hello', '--folder', self.space, screen=screen,
                                       steps=(b'y\n',))
        self.assertEqual((status, out), (statuses.OK, 'Hello.\n'), err)
        self.assertEqual(os.stat(self.space).st_mode & 0o777, 0o700)
        self.assertIn('tureen: Grant this folder for this run only?', screen.text())
        request = self.request()
        self.assertEqual(('preset' in request, request['folder']), (False, self.space))
        self.assertEqual(request['runGrants'], [{'path': self.space}])
        self.assertEqual(self.db.folders.folders(), [])

    def test_with_no_terminal_it_is_refused_and_another_missing_folder_as_before(self):
        status, out, err = self.tureen('recipe', 'run', 'Hello', '--folder', self.space)
        self.assertEqual((status, out), (statuses.REFUSED, ''))
        self.assertIn(f'{self.space} is not a granted folder, and there is no terminal here', err)
        gone = os.path.join(self.space, 'gone')
        status, out, err = self.tureen('recipe', 'run', 'Hello', '--folder', gone)
        self.assertEqual((status, out, err), (statuses.USAGE, '', f'tureen: There is no folder at {gone}.\n'))
        self.assertEqual((self.tasks(), self.chat.call_count), ([], 0))


class MarkedTests(Case):
    def test_a_marked_command_may_list_show_export_and_explain(self):
        self.keep(steps(('kit_read', {'key': '{{topic}}'}), variables=TYPED[:1]))
        for argv in (('list',), ('show', 'Replay'), ('export', 'Replay'),
                     ('run', 'Replay', '--var', 'topic=a', '--explain')):
            status, out, err = self.marked('recipe', *argv)
            self.assertEqual((status, err), (statuses.OK, ''), argv)
            self.assertTrue(out)
        self.assertEqual(self.tasks(), [])

    def test_run_and_import_are_refused_with_3(self):
        self.keep(steps(('kit_read', {'key': '{{topic}}'}), variables=TYPED[:1]))
        path = self.written(dict(steps(('kit_read', {'key': 'a'})), name='Other'))
        for argv in (('run', 'Replay', '--var', 'topic=a'), ('import', path), ('import', path, '--dry-run')):
            status, out, err = self.marked('recipe', *argv)
            self.assertEqual((status, out, err), (statuses.REFUSED, '', f'tureen: {marked_words()}\n'), argv)
        self.assertEqual((self.tasks(), self.kit['kit_read'].calls), ([], []))
        self.assertEqual([item['name'] for item in self.command_client.list_recipes()['recipes']], ['Replay'])


class ParserTests(unittest.TestCase):
    def test_which_argument_is_a_file(self):
        self.assertTrue(recipe.is_file('report.JSON'))
        self.assertTrue(recipe.is_file('a/b'))
        self.assertTrue(recipe.is_file(__file__))
        self.assertFalse(recipe.is_file('Weekly report'))

    def test_the_step_lead(self):
        self.assertEqual(runner.step_lead('step 2: Look'), 'Step 2')
        self.assertEqual(runner.step_words('step 2: Look'), 'Step 2: Look')
        self.assertEqual(runner.step_lead('turn 3'), 'Turn 3')
        self.assertEqual(runner.step_lead('check 2'), 'The recipe’s check, run 2')
        self.assertEqual(runner.step_words('check 1'), 'The recipe’s check, run 1')
        self.assertEqual(runner.step_words('check x'), 'check x')

    def test_the_send_limit_is_the_chat_s(self):
        self.assertEqual(recipe._send_limit(), chat.send_limit())
        self.assertEqual(files.MOST_BYTES, 64 * 1024 * 1024)


class ChildTests(unittest.TestCase):
    """A command run as a child of the test against `daemon_child.py --app`, signalled by its own process id."""

    def setUp(self):
        self.base = tempfile.mkdtemp(dir=BASES[0])
        self.runtime = os.path.join(self.base, 'r')
        self.data = os.path.join(self.base, 'd')
        self.addCleanup(self.end_processes)

    def end_processes(self):
        end = time.monotonic() + WAIT
        while ours_of(self.base) and time.monotonic() < end:
            time.sleep(0.1)
        left = ours_of(self.base)
        for pid in left:
            signal_exactly(pid, self.base)
        self.assertEqual(left, [], 'processes were left')

    def options(self):
        return {'runtime': self.runtime, 'data': self.data,
                'command': [sys.executable, str(CHILD), '--app', '--grace', '2']}

    def window(self):
        client = attached(VERSION, self.runtime, self.data, self.options()['command'], kind='window')
        self.addCleanup(client.close)
        return client

    def test_ctrl_c_stops_the_run_and_ends_with_130(self):
        client = self.window()
        host = client.list_hosts()['hosts'][0]['id']
        path = os.path.join(self.base, 'asked.json')
        with open(path, 'w') as made:
            json.dump(prompted('Hello?', tools=[], roles={'orchestrator': {'hostId': host, 'model': 'test'}}), made)
        child = CommandChild(self, ['recipe', 'run', path, '--json'])
        task_id = RUN_ID.match(child.line()).group(1)
        before = reply_begun(child)  # its first words are printed: the model has begun, and waits at its gate
        child.signal(signal.SIGINT)
        status, out, err = child.wait()
        self.assertEqual((status, err), (statuses.INTERRUPTED, 'tureen: Stopped\n'))
        self.assertEqual(client.get_task({'id': task_id})['status']['state'], rec.CANCELED)
        events = [json.loads(line) for line in (before + out).splitlines()]
        self.assertEqual((events[-1]['type'], events[-1]['outcome']['type']), (ev.RUN_FINISHED, 'cancelled'))
        self.assertEqual(client.get_run({'taskId': task_id})['request']['kind'], 'recipe')


if __name__ == '__main__':
    unittest.main()
