"""`tureen run` (`cli.run`): an agent's run a command starts, printed, asked about and ended with a status; and
`tureen history plan` (WP-287), the plan such runs left.

Most tests call `cli.main(argv)` in this process against an engine in this process (`test_agent_cost.CostCase`, an
agent's case: the scripted host, the kit's tools on in the one default), reached over a socket by a client of kind
`command`, as `test_cli_chat` does. A call is asked about on a pseudo-terminal the test opens (`Screen`), never the
test's own. A signal and a closed standard output run the command as a child against `daemon_child.py --app`, whose
model `test` says `Partial` and waits at its gate; the child is signalled by its own process id alone, and every
process a test starts ends at a deadline."""
import io
import json
import os
import re
import signal
import sys
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from unittest.mock import patch

import test_cli_chat
import test_tool_run
from engine_kind import until
from skill_kit import giving, write_skill
from src import run_words
from src.agent import loop, presets, subagents
from src.agent import plan as plans
from src.agent import summary as summaries
from src.cli import approver, history, options, run, runner, statuses
from src.cli.output import Output
from src.cli.service import Service, marked_words
from src.engine import events as ev
from src.engine import records as rec
from src.engine.client import attached
from src.engine.schema import validate_event
from src.providers import OllamaProvider
from src.settings_registry import MAX_OUTPUT
from src.tools import contain, policy
from test_agent_cost import CAPABLE, MOST, CostCase, cut
from test_agent_loop import TARGET
from test_agent_subagents import SubagentCase, spawn, wait
from test_agent_summary import TOO_LONG
from test_chat_run import DECLINED, REPLAYED, answering, bare, broken, call, declined, done, piece
from test_cli_approval import AT_PROMPT, Screen, resumed
from test_cli_chat import BASES, CHILD, MODEL, VERSION, WAIT, Piped, reply_begun, setUpModule, tearDownModule  # noqa: F401
from test_cli_run import RUN_ID, Terminal, expanded, merged
from test_cli_run import Child as CommandChild
from test_daemon import ours as ours_of, signal_exactly

SMALL = ('--host', 'Local', '--model', 'small')
NETWORK_CALL = call('kit_network', url='https://a.example/')
OUT = 100


def shown(err: str) -> str:
    """What a terminal shows of `err`: each carriage return goes back to the start of its line, and what follows
    writes over what was there; the spaces a line ends with dropped."""
    lines = []
    for line in err.split('\n'):
        cells: list = []
        at = 0
        for character in line:
            if character == '\r':
                at = 0
                continue
            if at < len(cells):
                cells[at] = character
            else:
                cells.append(character)
            at += 1
        lines.append(''.join(cells).rstrip())
    return '\n'.join(lines)


class Case(test_cli_chat.Case, CostCase):
    """A command's agent run in this process, against `CostCase`'s engine reached over a socket by a client of kind
    `command`."""

    def ask(self, *argv, **named):
        return self.tureen('run', *argv, **named)

    def kept(self, length):
        """The model `small` is loaded with a context of `length` (a Modelfile's `num_ctx`)."""
        self.extra['small'] = {'capabilities': CAPABLE, 'context_length': MOST,
                               'parameters': f'num_ctx                        {length}'}

    def ours(self, event):
        return (event.get('metadata') or {}).get(ev.TUREEN) or {}

    def task_of(self) -> dict:
        return self.last()

    def offered(self, index=0) -> list:
        return [tool['function']['name'] for tool in self.calls[index]['tools'] or []]


class AnswerTests(Case):
    def test_the_answer_alone_goes_to_standard_output_and_the_steps_and_calls_to_standard_error(self):
        self.replies([piece('Reading.', calls=[call('kit_read', key='a')]), done(10, 2)],
                     [piece('Counting.', calls=[bare('kit_counted')]), done(12, 3)],
                     [piece('All done.'), done(20, 4)])
        status, out, err = self.ask(*MODEL, 'Do it.')
        self.assertEqual((status, out), (statuses.OK, 'All done.\n'))
        # Plain (standard error is no terminal): a line a turn, and a line a call that ended, by its title.
        self.assertEqual(err, 'tureen: Turn 1\ntureen: Turn 1: Look: done\ntureen: Turn 2\n'
                              'tureen: Turn 2: Counted: done\ntureen: Turn 3\n')
        task = self.task_of()
        request = self.request(task['id'])
        self.assertEqual((request['kind'], 'preset' in request, request['target']),
                         ('agent', False, rec.target('a41d', 'one')))
        self.assertEqual(self.engine.get_session({'contextId': task['contextId']})['origin'], 'cli')
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('All done.')])

    def test_how_many_skills_the_run_was_offered_is_a_line_at_its_head(self):
        """WP-298: its words alone, never the list the model is given; and in what `tureen history show` prints."""
        write_skill(self.db.skills.library, 'sums', {'name': 'sums', 'description': 'SKILL-TEXT'})
        self.db.skills.say('library', 'sums', on=True, files='0' * 64)
        self.replies([piece('All done.'), done()])
        status, out, err = self.ask(*MODEL, 'Do it.')
        self.assertEqual((status, out), (statuses.OK, 'All done.\n'))
        self.assertEqual(err, 'tureen: Offered 1 skill.\ntureen: Turn 1\n')
        self.assertIn('- sums: SKILL-TEXT', self.given(0)[0]['content'])
        _status, out, err = self.tureen('history', 'show', self.task_of()['contextId'])
        self.assertIn('Offered 1 skill.', out + err)
        self.assertNotIn('SKILL-TEXT', out + err)

    def test_the_skills_tureen_loaded_for_the_run_are_a_line_at_its_head(self):
        """WP-300: their names alone, never a skill's text; and in what `tureen history show` prints."""
        write_skill(self.db.skills.library, 'sums', {'name': 'sums', 'description': 'Adds.'}, 'BODY-TEXT\n')
        self.db.skills.say('library', 'sums', on=True, files='0' * 64)
        self.replies([piece('All done.'), done()])
        with giving('sums', 'late'):
            status, out, err = self.ask(*MODEL, 'Do it.')
        self.assertEqual((status, out), (statuses.OK, 'All done.\n'))
        words = 'Loaded the skill sums. Not loaded: late (not offered to this run).'
        self.assertEqual(err, f'tureen: Offered 1 skill.\ntureen: {words}\ntureen: Turn 1\n')
        self.assertIn('BODY-TEXT', self.given(0)[1]['content'])
        _status, out, err = self.tureen('history', 'show', self.task_of()['contextId'])
        self.assertIn(words, out + err)
        self.assertNotIn('BODY-TEXT', out + err)

    def test_a_skill_loaded_is_a_line_with_its_name_and_place_and_never_its_text(self):
        """WP-299: as the run goes, and in what `tureen history show` prints of its step."""
        write_skill(self.db.skills.library, 'sums', {'name': 'sums', 'description': 'Adds.'}, 'BODY-TEXT\n')
        self.db.skills.say('library', 'sums', on=True, files='0' * 64)
        load = {'function': {'name': 'load_skill', 'arguments': {'name': 'sums'}}}
        self.replies([piece(calls=[load]), done()], [piece('All done.'), done()])
        status, _out, err = self.ask(*MODEL, 'Do it.')
        self.assertEqual(status, statuses.OK)
        self.assertIn('\ntureen: Turn 1: load_skill: done · sums · Tureen’s library\n', err)
        self.assertNotIn('BODY-TEXT', err)
        self.assertIn('BODY-TEXT', self.given(1)[-1]['content'])
        _status, out, _err = self.tureen('history', 'show', self.task_of()['contextId'])
        self.assertIn('Step: sums · Tureen’s library', out)

    def test_on_a_terminal_the_step_under_way_is_one_line_rewritten_in_place(self):
        self.replies([piece('Reading.', calls=[call('kit_read', key='a')]), done(10, 2)],
                     [piece('All done.'), done(20, 4)])
        err = Terminal()
        out = io.StringIO()
        with patch.object(sys, 'stderr', err):
            status = self.in_process('Do it.', out)
        text = err.getvalue()
        self.assertEqual((status, out.getvalue()), (statuses.OK, 'All done.\n'))
        self.assertIn('\rtureen: Turn 1', text)
        self.assertIn('\rtureen: Turn 1: calling Look', text)
        # What the terminal shows at the end: the calls that ended, then the tokens; the line in place is rubbed out.
        self.assertEqual(shown(text), 'tureen: Turn 1: Look: done\ntureen: Tokens: 30 in, 6 out\n')

    def in_process(self, prompt, out):
        """`tureen run` with standard error as the test set it (the device is still none)."""
        with patch.object(Service, 'engine', lambda _self: self.command_client), \
                patch.object(sys, 'stdin', Piped(b'')), patch.object(sys, 'stdout', out):
            return test_cli_chat.cli.main(['run', *MODEL, prompt], VERSION)

    def test_json_prints_the_events_one_a_line_and_they_are_the_stored_ones(self):
        self.replies([piece('Reading.', calls=[call('kit_read', key='a')]), done()], [piece('Read.'), done()])
        status, out, err = self.ask(*MODEL, '--json', 'Do it.')
        self.assertEqual(status, statuses.OK)
        events = [json.loads(line) for line in out.splitlines()]
        for event in events:
            validate_event(event)
            self.assertNotIn('sequence', event)
        task_id = self.task_of()['id']
        self.assertEqual(merged(events), expanded(self.command_client.read_events({'taskId': task_id})))
        self.assertEqual((events[0]['type'], events[-1]['type']), (ev.RUN_STARTED, ev.RUN_FINISHED))
        self.assertIn((ev.STEP_STARTED, 'turn 1'), [(event['type'], event.get('stepName')) for event in events])
        # The run's id, and no steps: the events hold them.
        self.assertEqual(err, f'tureen: run {task_id}\n')
        self.assertEqual(RUN_ID.match(err).group(1), task_id)

    def test_the_system_prompt_is_the_editable_part(self):
        self.replies([piece('Yes.'), done()])
        status, _out, _err = self.ask(*MODEL, '--system', 'Be brief.', 'Do it.')
        self.assertEqual(status, statuses.OK)
        self.assertEqual(self.request()['system'], 'Be brief.')
        system = self.given()[0]
        self.assertTrue(system['content'].startswith(loop.RULES))
        self.assertTrue(system['content'].endswith('\n\nBe brief.'))


class PromptTests(Case):
    def test_the_prompt_is_the_argument_standard_input_or_both(self):
        for argv, stdin, sent in ((('Argument.',), '', 'Argument.'), ((), 'Piped.\n', 'Piped.'),
                                  (('Summarise it.',), 'Text from a pipe.\n', 'Text from a pipe.\n\nSummarise it.')):
            with self.subTest(argv=argv):
                self.replies([piece('Done.'), done()])
                status, out, _err = self.ask(*MODEL, *argv, stdin=stdin)
                self.assertEqual((status, out), (statuses.OK, 'Done.\n'))
                self.assertEqual(self.given()[1], {'role': 'user', 'content': sent})

    def test_no_prompt_is_bad_arguments_and_nothing_is_sent(self):
        status, out, err = self.ask(*MODEL, stdin='  \n')
        self.assertEqual((status, out, err), (statuses.USAGE, '', 'tureen: Give a prompt: as an argument, on '
                                                                  'standard input, or both.\n'))
        self.assertEqual((self.tasks(), self.chat.call_count), ([], 0))


class ToolSetTests(Case):
    def test_two_tools_named_are_the_ones_offered_and_a_call_to_another_is_refused_as_switched_off(self):
        self.replies([piece(calls=[call('kit_read', key='a')]), done()],
                     [piece(calls=[NETWORK_CALL]), done()], [piece('Done.'), done()])
        status, out, _err = self.ask(*MODEL, '--tools', 'kit_read, kit_counted', 'Do it.')
        self.assertEqual((status, out), (statuses.OK, 'Done.\n'))
        self.assertEqual(self.offered(), ['kit_read', 'kit_counted'])
        self.assertEqual(self.request()['tools'], ['kit_read', 'kit_counted'])
        task_id = self.task_of()['id']
        self.assertEqual(self.ended(task_id), [('kit_read', 'ok', None), ('kit_network', 'refused', policy.SWITCHED_OFF)])
        self.assertEqual(self.kit['kit_network'].calls, [])

    def test_all_names_every_tool_listed_none_names_none_and_without_it_the_default_s(self):
        listed = [tool['name'] for tool in self.command_client.list_tools()['tools']]
        self.replies([piece('Done.'), done()], [piece('Done.'), done()], [piece('Done.'), done()])
        status, _out, _err = self.ask(*MODEL, '--tools', 'all', 'Do it.')
        self.assertEqual((status, self.request()['tools']), (statuses.OK, listed))
        self.assertEqual(self.offered(-1), listed)
        status, _out, _err = self.ask(*MODEL, '--tools', 'none', 'Do it.')
        self.assertEqual((status, self.request()['tools']), (statuses.OK, []))
        self.assertIsNone(self.calls[-1]['tools'])
        status, _out, _err = self.ask(*MODEL, 'Do it.')
        # The one default, with no working folder none of the file tools.
        default = [tool['name'] for tool in self.command_client.list_tools({'preset': presets.AGENT})['tools']
                   if tool['name'] not in presets.FILE_TOOLS]
        self.assertIn(presets.SEARCH, default)
        self.assertEqual((status, self.request()['tools']), (statuses.OK, default))

    def test_an_unknown_or_empty_name_is_bad_arguments_before_any_run(self):
        for given, said in (('kit_read,no_such_tool', 'There is no tool named no_such_tool. tureen tools list gives '
                                                      'the tools.'),
                            ('', '--tools cannot be empty.'),
                            ('kit_read,,kit_counted', '--tools takes tool names parted by commas, or all, or none.')):
            with self.subTest(given=given):
                status, out, err = self.ask(*MODEL, '--tools', given, 'Do it.')
                self.assertEqual((status, out, err), (statuses.USAGE, '', f'tureen: {said}\n'))
        self.assertEqual((self.tasks(), self.chat.call_count), ([], 0))


class ModelTests(Case):
    def test_a_host_and_a_model_or_a_role_name_the_target(self):
        self.db.settings.bind_role('writer', 'a41d', 'two')
        self.replies([piece('Done.'), done()], [piece('Done.'), done()])
        status, _out, _err = self.ask(*MODEL, 'Do it.')
        self.assertEqual((status, self.request()['target']), (statuses.OK, rec.target('a41d', 'one')))
        status, _out, _err = self.ask('--role', 'writer', 'Do it.')
        self.assertEqual((status, self.request()['target']), (statuses.OK, rec.target('a41d', 'two')))
        status, out, err = self.ask('--role', 'judge', 'Do it.')
        self.assertEqual((status, out, err), (statuses.USAGE, '', 'tureen: The role judge is not a role for chatting.\n'))

    def test_with_neither_the_run_uses_the_orchestrator_role(self):
        status, out, err = self.ask('Do it.')
        self.assertEqual((status, out), (statuses.USAGE, ''))
        self.assertEqual(err, 'tureen: No model is bound to the role orchestrator. Name one with --host and --model, '
                              'or a role with --role, or bind the role in Tureen’s window.\n')
        self.assertEqual((self.tasks(), self.chat.call_count), ([], 0))
        self.db.settings.bind_role('orchestrator', 'a41d', 'two')
        self.replies([piece('Done.'), done()])
        status, out, _err = self.ask('Do it.')
        self.assertEqual((status, out), (statuses.OK, 'Done.\n'))
        self.assertNotIn('target', self.request())  # the run resolved the role itself
        self.assertEqual(self.calls[-1]['model'], 'two')


class TurnTests(Case):
    def two_turns(self):
        self.replies([piece('Reading.', calls=[call('kit_read', key='a')]), done()],
                     [piece('More.', calls=[call('kit_read', key='b')]), done()], [piece('Done.'), done()])

    def test_a_lower_limit_with_no_terminal_completes_at_the_limit_with_4(self):
        self.two_turns()
        status, out, err = self.ask(*MODEL, '--max-turns', '1', 'Do it.')
        self.assertEqual((status, out), (statuses.LIMIT, 'Reading.\n'))
        self.assertEqual(err.splitlines()[-1], 'tureen: Limit reached')
        self.assertEqual(self.request()['overrides'], {'limits.max_turns': 1})
        self.assertEqual(self.request()['settings']['limits.max_turns'], {'value': 1, 'layer': 'request'})
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}])
        self.assertEqual(self.ours(self.closing(self.task_of()['id']))['limit']['key'], 'limits.max_turns')

    def test_a_lower_limit_on_a_terminal_asks_and_finish_here_gives_4(self):
        self.two_turns()
        screen = Screen(self)
        status, out, _err = self.ask(*MODEL, '--max-turns', '1', 'Do it.', screen=screen, steps=(b'f\n',))
        self.assertEqual((status, out), (statuses.LIMIT, 'Reading.\n'))
        self.assertIn('f = finish here', screen.text())
        self.assertEqual(resumed([{'event': event} for _s, event in self.stored(self.task_of()['id'])]),
                         [[approver.LIMIT_FINISH]])

    def test_a_higher_limit_is_bad_arguments_and_nothing_is_sent(self):
        status, out, err = self.ask(*MODEL, '--max-turns', '51', 'Do it.')
        self.assertEqual((status, out, err), (statuses.USAGE, '', 'tureen: --max-turns can only lower the limit of '
                                                                  'turns, which is 50 for a command.\n'))
        status, _out, err = self.ask(*MODEL, '--max-turns', '0', 'Do it.')
        self.assertEqual((status, err), (statuses.USAGE, 'tureen: --max-turns is a whole number, 1 or more.\n'))
        self.assertEqual((self.tasks(), self.chat.call_count), ([], 0))
        # As high as the limit is the limit: nothing loosened.
        self.replies([piece('Done.'), done()])
        status, _out, _err = self.ask(*MODEL, '--max-turns', '50', 'Do it.')
        self.assertEqual(status, statuses.OK)

    def test_with_no_limit_of_turns_any_number_of_1_or_more_lowers_it(self):
        # WP-325: the setting empty for commands, 51 is over the default and is taken; 0 is not.
        self.db.settings.set('limits.max_turns', None)
        self.replies([piece('Done.'), done()])
        status, _out, _err = self.ask(*MODEL, '--max-turns', '51', 'Do it.')
        self.assertEqual(status, statuses.OK)
        self.assertEqual(self.request()['settings']['limits.max_turns'], {'value': 51, 'layer': 'request'})
        status, _out, _err = self.ask(*MODEL, '--max-turns', '0', 'Do it.')
        self.assertEqual(status, statuses.USAGE)

    def test_the_daemon_refuses_a_looser_value_with_2_as_the_command_does(self):
        # The command's check passed over: the request's layer may only tighten, and the run is refused.
        with patch.object(run, 'turns_allowed', lambda _service: None):
            status, out, err = self.ask(*MODEL, '--max-turns', '51', 'Do it.')
        self.assertEqual((status, out, err), (statuses.USAGE, '', 'tureen: limits.max_turns can only be made stricter '
                                                                  'here.\n'))
        self.assertEqual(self.task_of()['status']['state'], rec.REJECTED)

    def test_max_minutes_lowers_the_time_limit_for_the_run(self):
        # WP-263: with none set for commands, any number lowers it; sent as the request's own layer.
        self.replies([piece('Done.'), done()])
        status, out, _err = self.ask(*MODEL, '--max-minutes', '30', '--max-turns', '5', 'Do it.')
        self.assertEqual((status, out), (statuses.OK, 'Done.\n'))
        self.assertEqual(self.request()['overrides'], {'limits.max_turns': 5, 'limits.max_minutes': 30})
        self.assertEqual(self.request()['settings']['limits.max_minutes'], {'value': 30, 'layer': 'request'})

    def test_no_skills_switches_them_off_for_the_run_alone(self):
        self.replies([piece('Done.'), done()], [piece('Done.'), done()])
        for argv, kept in (((), None), (('--no-skills',), {'on': False})):
            with self.subTest(argv=argv):
                status, out, err = self.ask(*MODEL, *argv, 'Do it.')
                self.assertEqual((status, out), (statuses.OK, 'Done.\n'), err)
                self.assertEqual(self.request().get('skills'), kept)

    def test_plan_first_switches_it_on_and_with_no_terminal_ends_with_the_plan_and_says_what_lets_it_be_approved(self):
        # WP-285: the request's own layer; nobody to ask, the run ends with its answer, the status for a refusal.
        plan = {'function': {'name': 'update_plan', 'arguments': {'plan': [{'step': 'Count', 'status': 'pending'}]}}}
        self.replies([piece('Planning.', calls=[plan]), done()], [piece('The plan: count.'), done()])
        own = patch.dict(presets.PRESETS, {presets.AGENT: replace(presets.PRESETS[presets.AGENT], own=(presets.PLAN,))})
        own.start()
        self.addCleanup(own.stop)
        status, out, err = self.ask(*MODEL, '--plan-first', 'Do it.')
        self.assertEqual(self.request()['overrides'], {'approval.plan_first': True})
        self.assertEqual(self.request()['settings']['approval.plan_first'], {'value': True, 'layer': 'request'})
        # The answer was kept as the plan document, and is printed once, as that.
        self.assertEqual((status, out), (statuses.REFUSED, 'Plan document, version 1\n\nThe plan: count.\n'))
        self.assertIn('tureen: The plan was not approved: nobody could be asked.', err)
        self.assertIn('tureen: ' + approver.plan_needs_words(), err)
        self.assertEqual(self.ours(self.closing(self.task_of()['id']))['planNotApproved'], 'nobody')

    def test_max_minutes_higher_than_the_setting_or_not_a_whole_number_is_bad_arguments(self):
        self.db.settings.set('limits.max_minutes', 10, profile='cli')
        status, out, err = self.ask(*MODEL, '--max-minutes', '11', 'Do it.')
        self.assertEqual((status, out, err), (statuses.USAGE, '', 'tureen: --max-minutes can only lower the time '
                                                                  'limit, which is 10 minutes for a command.\n'))
        self.db.settings.set('limits.max_minutes', 1, profile='cli')
        status, _out, err = self.ask(*MODEL, '--max-minutes', '2', 'Do it.')
        self.assertEqual((status, err), (statuses.USAGE, 'tureen: --max-minutes can only lower the time limit, which '
                                                         'is 1 minute for a command.\n'))
        for given in ('0', '-3'):
            with self.subTest(given=given):
                status, _out, err = self.ask(*MODEL, f'--max-minutes={given}', 'Do it.')
                self.assertEqual((status, err), (statuses.USAGE,
                                                 'tureen: --max-minutes is a whole number, 1 or more.\n'))
        status, out, err = self.ask(*MODEL, '--max-minutes', '2.5', 'Do it.')
        self.assertEqual((status, out), (statuses.USAGE, ''))
        self.assertIn('--max-minutes', err)
        self.assertEqual((self.tasks(), self.chat.call_count), ([], 0))
        # As high as the limit is the limit: nothing loosened.
        self.replies([piece('Done.'), done()])
        status, _out, _err = self.ask(*MODEL, '--max-minutes', '1', 'Do it.')
        self.assertEqual(status, statuses.OK)

    def test_a_stuck_run_ends_with_4_its_answer_and_its_note(self):
        self.replies(*[[piece('Again.', calls=[call('kit_read', key='a')]), done()] for _turn in range(4)])
        status, out, err = self.ask(*MODEL, 'Do it.')
        self.assertEqual((status, out), (statuses.LIMIT, 'Again.\n'))
        closing = self.ours(self.closing(self.task_of()['id']))
        self.assertEqual(closing['stuck'], 'repeated_call')
        self.assertEqual(err.splitlines()[-1], f'tureen: {closing["note"]}')

    def test_a_context_that_is_full_ends_with_4_and_its_note(self):
        self.kept(500)
        status, out, err = self.ask(*SMALL, 'Do it.')
        self.assertEqual((status, out), (statuses.LIMIT, ''))
        self.assertEqual(self.calls, [])
        closing = self.ours(self.closing(self.task_of()['id']))
        self.assertIn(loop.CONTEXT_FULL, closing)
        self.assertEqual(err, f'tureen: {closing["note"]}\n')
        self.assertTrue(err.startswith('tureen: The next request was not sent: '), err)

    def test_a_run_ended_as_its_host_refused_a_request_as_too_long_says_the_size_and_the_command(self):
        # WP-324: a first request has nothing to summarise, so that the refusal ends the run, with 4 as before.
        lines = ('tureen: Tureen went by a context of 65536 tokens, which the host reports.\n'
                 'tureen: Set the model’s context size with: tureen settings model --host Local --model small '
                 '--context-size 4096\n')
        self.kept(65536)
        self.script.append(broken(message=TOO_LONG))
        status, out, err = self.ask(*SMALL, 'Do it.')
        closing = self.ours(self.closing(self.task_of()['id']))
        self.assertEqual((status, out), (statuses.LIMIT, ''))
        self.assertIs(closing[loop.CONTEXT_FULL]['refused'], True)
        self.assertTrue(err.endswith(f'tureen: {closing["note"]}\n{lines}'), err)
        self.script.append(broken(message=TOO_LONG))
        status, out, err = self.ask(*SMALL, '--json', 'Do it.')
        self.assertEqual(status, statuses.LIMIT)
        self.assertNotIn('--context-size', out + err)
        # Refused, summarised for and gone on: the run did not end so, and nothing is said of it.
        self.db.settings.set(MAX_OUTPUT, OUT)
        self.script += [*(answering(piece('Reading. ' * 200, calls=[call('kit_read', key=key)]), done())
                          for key in 'ab'),
                        broken(message=TOO_LONG), answering(piece('Goal: read.'), done()),
                        answering(piece('Done.'), done())]
        status, out, err = self.ask(*SMALL, '--tools', 'kit_read', 'Do it.')
        self.assertEqual((status, out), (statuses.OK, 'Done.\n'))
        self.assertNotIn('--context-size', err)
        # Refused, and the summary's own request failed twice: the run ends so, its last reply the refused one.
        self.script += [*(answering(piece('Reading. ' * 200, calls=[call('kit_read', key=key)]), done())
                          for key in 'ab'),
                        broken(message=TOO_LONG), broken(message='Down.'), broken(message='Down.')]
        status, out, err = self.ask(*SMALL, '--tools', 'kit_read', 'Do it.')
        closing = self.ours(self.closing(self.task_of()['id']))
        self.assertEqual(status, statuses.LIMIT)
        self.assertNotIn('refused', closing[loop.CONTEXT_FULL])
        self.assertTrue(err.endswith(f'tureen: {closing["note"]}\n{lines}'), err)

    def test_a_reply_cut_off_as_it_reasoned_is_told_once_and_then_fails_with_1_and_its_words(self):
        # WP-241: the stored run's second turn, replayed twice; the cap that was sent in the words.
        self.db.settings.set(MAX_OUTPUT, OUT)
        self.replies([piece(thinking=REPLAYED), cut(10, OUT)], [piece(thinking=REPLAYED), cut(10, OUT)])
        status, out, err = self.ask(*MODEL, 'Do it.')
        self.assertEqual((status, out), (statuses.FAILED, ''))
        closing = self.closing(self.task_of()['id'])
        self.assertEqual(closing['code'], 'length')
        self.assertEqual(closing['message'], loop.reasoning_cut_off(OUT, True))
        self.assertIn(f'of {OUT} tokens', closing['message'])
        self.assertEqual(err, f'tureen: Turn 1\ntureen: Turn 2\ntureen: {closing["message"]}\n')
        self.assertEqual(len(self.calls), 2)

    def test_a_request_the_model_declined_fails_with_1_and_its_words_and_is_not_asked_again(self):
        # WP-245.
        self.script.append(declined())
        status, out, err = self.ask(*MODEL, 'Do it.')
        self.assertEqual((status, out), (statuses.FAILED, ''))
        closing = self.closing(self.task_of()['id'])
        self.assertEqual((closing['code'], closing['message']), ('refusal', DECLINED))
        self.assertEqual(err, f'tureen: Turn 1\ntureen: {DECLINED}\n')
        self.assertEqual(len(self.calls), 1)

    def test_a_summary_of_earlier_work_is_a_step_said_in_words(self):
        self.db.settings.set(MAX_OUTPUT, OUT)
        self.db.settings.set('agent.autocompact', False)  # the compact of a request that does not fit

        def script():
            return [[piece(f'Reply {number}: ' + 'lorem ipsum ' * 160, calls=[call('kit_read', key=f'k{number}')]),
                     done()] for number in (1, 2, 3)]
        # The sizes of the run's requests, with no context known; then a context the fourth does not fit.
        self.extra['small'] = {'capabilities': CAPABLE, 'context_length': MOST}
        self.replies(*script(), [piece('Done.'), done()])
        status, _out, _err = self.ask(*SMALL, '--tools', 'kit_read', 'Do it.')
        self.assertEqual(status, statuses.OK)
        sizes = [self.ours(event)[loop.CONTEXT]['tokens'] for event in self.stored_of(self.task_of()['id'],
                                                                                       ev.TEXT_MESSAGE_END)
                 if self.ours(event).get(loop.CONTEXT)]
        self.kept((sizes[2] + sizes[3]) // 2 + OUT)
        self.replies(*script(), [piece('Goal: read keys.'), done()], [piece('Done.'), done()])
        status, out, err = self.ask(*SMALL, '--tools', 'kit_read', 'Do it.')
        self.assertEqual((status, out), (statuses.OK, 'Done.\n'))
        steps = [name for kind, name in self.steps(self.task_of()['id']) if kind == ev.STEP_STARTED]
        self.assertEqual(steps, ['turn 1', 'turn 2', 'turn 3', summaries.STEP, 'turn 4'])
        self.assertIn('tureen: Turn 3: Look: done\ntureen: Compacting earlier work\ntureen: Turn 4\n', err)


class ApprovalTests(Case):
    def fetch(self, twice=False):
        self.replies([piece(calls=[NETWORK_CALL]), done()],
                     *([[piece(calls=[NETWORK_CALL]), done()]] if twice else []), [piece('Fetched.'), done()])

    def test_yes_once_on_the_terminal(self):
        self.fetch()
        screen = Screen(self)
        status, out, _err = self.ask(*MODEL, 'Fetch it.', screen=screen, steps=(b'y\n',))
        self.assertEqual((status, out), (statuses.OK, 'Fetched.\n'))
        self.assertIn('Tool: kit_network', screen.text())
        self.assertIn('Answered: yes, once.', screen.text())
        self.assertEqual(len(self.kit['kit_network'].calls), 1)
        self.assertEqual(self.request()['canAnswer'], True)

    def test_a_plan_s_document_is_shown_with_its_version_over_the_steps_and_approved_by_it(self):
        # WP-331: the question holds none of the document's text; the terminal reads it by its number.
        # Several screens long: every line is shown.
        lines = [f'- Item {number} of the work.' for number in range(150)]
        document = '# Tidy\n\n' + '\n'.join(lines) + '\n\n' + 'One list. ' * 400 + '\nThe end.'
        write = {'function': {'name': 'write_plan', 'arguments': {'content': document}}}
        plan = {'function': {'name': 'update_plan', 'arguments': {'plan': [{'step': 'Count', 'status': 'pending'}]}}}
        self.replies([piece(calls=[write, plan]), done()], [piece('It is ready.'), done()], [piece('Tidied.'), done()])
        own = patch.dict(presets.PRESETS, {presets.AGENT: replace(presets.PRESETS[presets.AGENT], own=(presets.PLAN,))})
        own.start()
        self.addCleanup(own.stop)
        screen = Screen(self)
        status, out, err = self.ask(*MODEL, '--plan-first', 'Do it.', screen=screen, steps=(b'y\n',))
        self.assertEqual(status, statuses.OK, err)
        self.assertTrue(out.endswith('Tidied.\n'))
        said = screen.text()
        self.assertIn('tureen: Approve the plan?\n  The plan, version 1:\n  # Tidy\n', said)
        self.assertIn(''.join(f'  {line}\n' for line in lines), said)
        self.assertEqual(' '.join(said.split()).count('One list.'), 400)
        self.assertIn('  The end.\n  Plan:\n  [ ] Count\n  y = approve the plan\n', said)
        self.assertNotIn('The answer:', said)
        task = self.task_of()
        started = [event for event in self.stored_of(task['id'], ev.RUN_STARTED) if (event.get('input') or {}).get('resume')]
        self.assertEqual(started[0]['input']['resume'][0]['payload'], {'optionId': 'plan_approve', 'version': 1})
        self.assertEqual(self.db.runs.get_session(task['contextId'])['plan_approval']['text'], document)

    def test_no_on_the_terminal_the_model_reads_the_refusal_and_goes_on(self):
        self.fetch()
        screen = Screen(self)
        status, out, err = self.ask(*MODEL, 'Fetch it.', screen=screen, steps=(b'n\n',))
        self.assertEqual((status, out), (statuses.OK, 'Fetched.\n'))
        self.assertEqual(self.kit['kit_network'].calls, [])
        self.assertIn('tureen: Turn 1: Fetch: refused', shown(err))
        self.assertEqual(self.ended(self.task_of()['id'])[0][:2], ('kit_network', 'refused'))

    def test_for_this_run_is_not_asked_a_second_time(self):
        self.fetch(twice=True)
        screen = Screen(self)
        status, out, _err = self.ask(*MODEL, 'Fetch it.', screen=screen, steps=(b'a\n',))
        self.assertEqual((status, out), (statuses.OK, 'Fetched.\n'))
        self.assertEqual(screen.text().count(AT_PROMPT), 1)
        self.assertEqual(len(self.kit['kit_network'].calls), 2)

    def test_yes_lets_the_class_run_unasked(self):
        self.fetch()
        status, out, err = self.ask(*MODEL, '--yes', 'network', 'Fetch it.')
        self.assertEqual((status, out), (statuses.OK, 'Fetched.\n'))
        self.assertEqual(len(self.kit['kit_network'].calls), 1)
        self.assertEqual(self.request()['yes'], ['network'])
        self.assertNotIn('needs to be asked about', err)

    def test_with_no_terminal_the_call_is_refused_and_the_yes_class_named(self):
        self.fetch()
        status, out, err = self.ask(*MODEL, 'Fetch it.')
        self.assertEqual((status, out), (statuses.OK, 'Fetched.\n'))
        self.assertEqual(self.kit['kit_network'].calls, [])
        self.assertIn('tureen: Turn 1: Fetch: refused\n', err)
        self.assertIn('--yes network would allow it for this command', err.splitlines()[-1])

    def test_ask_window_with_no_terminal_waits_for_a_window_s_answer(self):
        self.fetch()
        answered: list = []
        waiting = threading.Event()
        wait = approver.Window.answer

        def asked(window, question):
            waiting.set()  # the command has said that it waits: only now does the window answer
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
            status, out, err = self.ask(*MODEL, '--ask-window', 'Fetch it.')
        thread.join(WAIT)
        self.assertEqual((status, out), (statuses.OK, 'Fetched.\n'))
        self.assertNotIsInstance(answered[0], BaseException)
        self.assertIn('tureen: Waiting for an answer in Tureen’s window', err)
        self.assertIn('tureen: The question was answered in Tureen’s window.\n', err)
        # Said as the answer moved the run on: before the lines of the steps after it.
        lines = err.splitlines()
        self.assertLess(lines.index('tureen: The question was answered in Tureen’s window.'),
                        lines.index('tureen: Turn 1: Fetch: done'), err)
        self.assertEqual(lines.count('tureen: The question was answered in Tureen’s window.'), 1, err)
        self.assertEqual(len(self.kit['kit_network'].calls), 1)
        self.assertEqual(self.request()['askWindow'], True)

    def test_a_question_nobody_answered_ends_the_run_with_3(self):
        # With --ask-window and no terminal, nobody answers: the question is closed, and the run ends unanswered.
        self.db.settings.set('approval.wait_seconds', 1)
        self.fetch()
        status, out, err = self.ask(*MODEL, '--ask-window', 'Fetch it.')
        self.assertEqual(status, statuses.REFUSED, err)
        self.assertEqual(self.kit['kit_network'].calls, [])
        closing = self.ours(self.closing(self.task_of()['id']))
        self.assertIs(closing['unanswered'], True)
        self.assertEqual(err.splitlines()[-1], f'tureen: {closing["note"]}')
        # The expiry is said as it moved the run on: before the refused call's line.
        lines = err.splitlines()
        self.assertLess(lines.index('tureen: The question expired.'), lines.index('tureen: Turn 1: Fetch: refused'),
                        err)
        self.assertEqual(lines.count('tureen: The question expired.'), 1, err)

    def test_the_search_of_a_host_that_can_goes_unasked_or_unanswered_and_the_run_goes_on(self):
        """WP-379: `tureen run` has the search by default. With nobody to ask, the policy refuses it; where a window was to
        answer and none did, it is refused as unanswered. Both end with the answer and 0."""
        self.enterContext(patch.object(OllamaProvider, 'capabilities',
                                       replace(OllamaProvider.capabilities, web_search=True)))
        self.db.settings.set('approval.wait_seconds', 1)
        for argv, code in (((), policy.NOBODY), (('--ask-window',), 'unanswered'),
                           (('--ask-window', '--tools', 'kit_read,web_search'), 'unanswered')):
            with self.subTest(argv=argv):
                self.replies([piece('Done.'), done()])
                status, out, err = self.ask(*MODEL, *argv, 'Do it.')
                self.assertEqual((status, out), (statuses.OK, 'Done.\n'), err)
                self.assertEqual(self.ended(self.task_of()['id']), [('web_search', 'refused', code)])
                self.assertNotIn('web_search', [tool.get('type') for tool in self.calls[-1]['tools']])

    def test_the_status_by_the_closing_s_figures(self):
        made = runner.Runner.__new__(runner.Runner)
        made.printer = runner.Printer(Output(io.StringIO(), io.StringIO()), options.Options(), False)
        made.printer.closing = {'type': ev.RUN_FINISHED, 'metadata': {ev.TUREEN: {'unanswered': True}}}
        self.assertEqual(run.ending(made, statuses.OK), statuses.REFUSED)
        for key in ('limit', 'stuck', 'contextFull'):
            made.printer.closing = {'type': ev.RUN_FINISHED, 'metadata': {ev.TUREEN: {key: {'value': 1}}}}
            self.assertEqual(run.ending(made, statuses.OK), statuses.LIMIT)
        self.assertEqual(run.ending(made, statuses.FAILED), statuses.FAILED)
        made.printer.closing = None
        self.assertEqual(run.ending(made, statuses.OK), statuses.OK)


class KeepTests(Case):
    def test_no_log_is_refused_with_2_and_says_why(self):
        status, out, err = self.ask(*MODEL, '--no-log', 'Do it.')
        self.assertEqual((status, out), (statuses.USAGE, ''))
        self.assertEqual(err, 'tureen: --no-log cannot be given with run: a run is always kept, so that what it did '
                              'can be looked at. It is kept in the activity, or in the history with --save.\n')
        self.assertEqual(self.tasks(), [])

    def test_save_puts_it_in_the_agents_history_and_without_it_it_is_in_the_activity(self):
        self.replies([piece('Kept.'), done()], [piece('Recorded.'), done()])
        status, _out, _err = self.ask(*MODEL, '--save', 'Do it.')
        self.assertEqual(status, statuses.OK)
        saved = self.task_of()['contextId']
        status, _out, _err = self.ask(*MODEL, 'Do it.')
        self.assertEqual(status, statuses.OK)
        recorded = self.task_of()['contextId']
        listed = {origin: [(session['contextId'], session['kind']) for session in
                           self.command_client.list_sessions({'origin': origin, 'kinds': ['agent']})['sessions']]
                  for origin in ('window', 'cli')}
        self.assertEqual(listed, {'window': [(saved, 'agent')], 'cli': [(recorded, 'agent')]})
        # `tureen history` lists, shows and exports both.
        status, out, _err = self.tureen('history', 'list', '--kind', 'agent')
        self.assertEqual((status, [line.split('\t')[0] for line in out.splitlines()]), (statuses.OK, [saved]))
        status, out, _err = self.tureen('history', 'list', '--activity', '--kind', 'agent')
        self.assertEqual((status, [line.split('\t')[0] for line in out.splitlines()]), (statuses.OK, [recorded]))
        status, out, _err = self.tureen('history', 'show', recorded)
        self.assertEqual(status, statuses.OK)
        for words in ('Kind: agent', 'In the activity: made by a command', 'Run 1', 'completed', 'Model: one on Local',
                      'Prompt:', 'Do it.', 'Reply:', 'Recorded.'):
            self.assertIn(words, out)
        status, out, _err = self.tureen('history', 'export', saved)
        self.assertEqual(status, statuses.OK)
        self.assertIn('Do it.', out)
        self.assertIn('Kept.', out)
        status, out, _err = self.tureen('history', 'export', recorded, '--format', 'json')
        self.assertEqual(status, statuses.OK)
        self.assertIn('Recorded.', json.dumps(json.loads(out)))


def plan_call(*pairs):
    """A call of `update_plan` writing `pairs`, each (text, status)."""
    return {'function': {'name': 'update_plan', 'arguments': {
        'plan': [{'step': text, 'status': status} for text, status in pairs]}}}


FIVE = (('Read', 'completed'), ('Count', 'completed'), ('Sort', 'in_progress'), ('Write', 'pending'),
        ('Check', 'pending'))
LEFT = 'Ended with 2 of 5 steps done.'


class PlanEndTests(Case):
    """A run that ends with its plan's steps left says so last, after how it ended (WP-286), from `tureen run` and
    `tureen history show` in the same words."""

    def setUp(self):
        super().setUp()
        own = patch.dict(presets.PRESETS, {presets.AGENT: replace(presets.PRESETS[presets.AGENT], own=(presets.PLAN,))})
        own.start()
        self.addCleanup(own.stop)

    def test_two_of_five_is_said_last_by_tureen_run_and_history_show_and_not_with_json(self):
        self.replies([piece('Planning.', calls=[plan_call(*FIVE)]), done()], [piece('Stopping here.'), done()])
        status, out, err = self.ask(*MODEL, 'Do it.')
        self.assertEqual((status, out), (statuses.OK, 'Stopping here.\n'))
        self.assertEqual(err.splitlines()[-1], 'tureen: ' + LEFT)
        self.assertEqual(err.count(LEFT), 1)
        status, said, _err = self.tureen('history', 'show', self.task_of()['contextId'])
        self.assertEqual((status, said.splitlines()[-1]), (statuses.OK, '  ' + LEFT))
        # With --json, the last object is the stored closing, which holds no such words; nothing is added.
        self.replies([piece('Planning.', calls=[plan_call(*FIVE)]), done()], [piece('Stopping here.'), done()])
        status, out, err = self.ask(*MODEL, '--json', 'Do it.')
        self.assertEqual(status, statuses.OK)
        self.assertEqual(json.loads(out.splitlines()[-1])['type'], ev.RUN_FINISHED)
        self.assertNotIn('Ended with', out + err)
        self.assertEqual(err, f'tureen: run {self.task_of()["id"]}\n')

    def test_no_plan_or_one_finished_ends_in_the_words_of_before(self):
        self.replies([piece('Hello.'), done()])
        status, out, err = self.ask(*MODEL, 'Do it.')
        self.assertEqual((status, out, err), (statuses.OK, 'Hello.\n', 'tureen: Turn 1\n'))
        finished = tuple((text, 'completed') for text, _status in FIVE)
        self.replies([piece('Planning.', calls=[plan_call(*finished)]), done()], [piece('All done.'), done()])
        status, out, err = self.ask(*MODEL, 'Do it.')
        self.assertEqual((status, out), (statuses.OK, 'All done.\n'))
        self.assertNotIn('Ended with', err)
        self.assertEqual(err.splitlines()[-1], 'tureen: Turn 2')

    def test_a_limit_and_a_failure_say_their_ending_first_and_the_words_after(self):
        self.replies([piece('Planning.', calls=[plan_call(*FIVE)]), done()])
        status, out, err = self.ask(*MODEL, '--max-turns', '1', 'Do it.')
        self.assertEqual((status, out), (statuses.LIMIT, 'Planning.\n'))
        self.assertEqual(err.splitlines()[-2:], ['tureen: Limit reached', 'tureen: ' + LEFT])
        status, said, _err = self.tureen('history', 'show', self.task_of()['contextId'])
        self.assertEqual(said.splitlines()[-1], '  ' + LEFT)
        heading, = [line for line in said.splitlines() if line.startswith('Run 1 · ')]
        self.assertTrue(heading.endswith(' · stopped at a limit'), heading)
        self.replies([piece('Planning.', calls=[plan_call(*FIVE)]), done()])
        self.script.append(declined())
        status, out, err = self.ask(*MODEL, 'Do it.')
        self.assertEqual((status, out), (statuses.FAILED, ''))
        self.assertEqual(err.splitlines()[-2:], [f'tureen: {DECLINED}', 'tureen: ' + LEFT])
        status, said, _err = self.tureen('history', 'show', self.task_of()['contextId'])
        self.assertEqual(said.splitlines()[-2:], [f'  Why: {DECLINED}', '  ' + LEFT])

    def test_a_plan_not_approved_says_why_and_then_the_steps_left(self):
        # WP-285: nobody to ask; its plan, written while planning, has every step left.
        self.replies([piece('Planning.', calls=[plan_call(('Count', 'pending'), ('Tell', 'pending'))]), done()],
                     [piece('The plan: count, then tell.'), done()])
        status, out, err = self.ask(*MODEL, '--plan-first', 'Do it.')
        self.assertEqual((status, out),
                         (statuses.REFUSED, 'Plan document, version 1\n\nThe plan: count, then tell.\n'))
        lines = err.splitlines()
        self.assertLess(lines.index('tureen: The plan was not approved: nobody could be asked.'),
                        lines.index('tureen: Ended with 0 of 2 steps done.'), err)
        # `history show` says why, then how far, as `tureen run` does.
        status, said, _err = self.tureen('history', 'show', self.task_of()['contextId'])
        self.assertEqual((status, said.splitlines()[-2:]),
                         (statuses.OK, ['  The plan was not approved: nobody could be asked.',
                                        '  Ended with 0 of 2 steps done.']))

    def test_a_plan_not_approved_prints_its_document_and_then_the_answer(self):
        # WP-335: with nobody to ask, a script has the plan on standard output, as it was written.
        document = '# Tidy\n\nOne list,  kept.  \n' + 'long ' * 60 + '\n\n- Count\n'
        write = {'function': {'name': 'write_plan', 'arguments': {'content': document}}}
        self.replies([piece(calls=[write]), done()], [piece('The plan is ready.'), done()])
        status, out, err = self.ask(*MODEL, '--plan-first', 'Do it.')
        self.assertEqual((status, out), (statuses.REFUSED,
                                         f'Plan document, version 1\n\n{document}\nThe plan is ready.\n'))
        self.assertIn('tureen: Plan written, version 1: Tidy\n', err)
        self.assertIn('tureen: The plan was not approved: nobody could be asked.\n', err)
        # With --json the closing alone gains it, in its result; every other event is the stored one.
        self.replies([piece(calls=[write]), done()], [piece('The plan is ready.'), done()])
        status, out, err = self.ask(*MODEL, '--plan-first', '--json', 'Do it.')
        self.assertEqual(status, statuses.REFUSED)
        events = [json.loads(line) for line in out.splitlines()]
        for event in events:
            validate_event(event)
        self.assertEqual([event['type'] for event in events].count(ev.RUN_FINISHED), 1)
        self.assertEqual(events[-1]['type'], ev.RUN_FINISHED)
        stored = self.closing(self.task_of()['id'])
        self.assertNotIn('result', stored)
        self.assertEqual(events[-1], {**stored, 'result': {'planDocument': {'version': 1, 'text': document}}})
        self.assertNotIn('Plan document', out)
        # A document that cannot be read is said, and the answer or the closing is printed as it is.
        for argv in ((), ('--json',)):
            with self.subTest(argv=argv), patch.object(type(self.command_client), 'session_plan_document',
                                                       side_effect=OSError('Gone')):
                self.replies([piece(calls=[write]), done()], [piece('The plan is ready.'), done()])
                status, out, err = self.ask(*MODEL, '--plan-first', *argv, 'Do it.')
                self.assertEqual(status, statuses.REFUSED)
                self.assertIn('tureen: The plan could not be read: Gone\n', err)
                if argv:
                    self.assertEqual(json.loads(out.splitlines()[-1]), self.closing(self.task_of()['id']))
                else:
                    self.assertEqual(out, 'The plan is ready.\n')

    def test_a_plan_left_unanswered_on_a_terminal_prints_its_document_too_and_one_approved_does_not(self):
        write = {'function': {'name': 'write_plan', 'arguments': {'content': '# Tidy\n\nCount.'}}}
        self.replies([piece(calls=[write]), done()], [piece('It is ready.'), done()])
        status, out, err = self.ask(*MODEL, '--plan-first', 'Do it.', screen=Screen(self), steps=(b'\n',) * 3)
        self.assertEqual((status, out), (statuses.REFUSED,
                                         'Plan document, version 1\n\n# Tidy\n\nCount.\n\nIt is ready.\n'), err)
        self.replies([piece(calls=[write]), done()], [piece('It is ready.'), done()], [piece('Counted.'), done()])
        status, out, err = self.ask(*MODEL, '--plan-first', 'Do it.', screen=Screen(self), steps=(b'y\n',))
        self.assertEqual((status, out), (statuses.OK, 'Counted.\n'), err)

    def test_a_document_written_outside_plan_first_is_a_line_in_words_and_nothing_more(self):
        write = {'function': {'name': 'write_plan', 'arguments': {'content': '# Tidy\n\nCount.'}}}
        clear = {'function': {'name': 'write_plan', 'arguments': {'content': ''}}}
        self.replies([piece(calls=[write]), done()], [piece(calls=[clear]), done()], [piece('Done.'), done()])
        status, out, err = self.ask(*MODEL, 'Do it.')
        self.assertEqual((status, out), (statuses.OK, 'Done.\n'))
        self.assertIn('tureen: Plan written, version 1: Tidy\n', err)
        self.assertIn('tureen: Plan document cleared\n', err)
        self.assertNotIn('planDocument', err)

    def test_history_show_says_why_a_plan_was_not_approved_by_its_closing_s_figure_and_nothing_without_one(self):
        def run_of(**figures):
            plan = {'kind': 'activity', 'id': 'a', 'children': [], 'fields': {
                'activityType': 'plan', 'owner': None,
                'content': {'steps': [{'step': 'Count', 'status': 'pending'}], 'callId': 'c'}}}
            stretch = {'kind': 'stretch', 'id': 's', 'fields': {'state': 'finished'}, 'children': [plan]}
            return {'kind': 'run', 'id': 'r', 'children': [stretch],
                    'fields': {'state': 'finished', 'figures': figures or None}}
        shown = history.Shown({'kind': 'agent'}, lambda artifact: artifact)
        for value, words in (('nobody', 'The plan was not approved: nobody could be asked.'),
                             ('late', 'The plan was not approved in time.'),
                             ('unanswered', 'The plan was not answered, so it was not approved.')):
            with self.subTest(value=value):
                self.assertEqual(shown.run(1, {}, run_of(planNotApproved=value))[-2:],
                                 ['  ' + words, '  Ended with 0 of 1 step done.'])
        # With no such figure, the lines are those of a run whose closing has none.
        self.assertEqual(shown.run(1, {}, run_of(limit={'key': 'x'}))[1:], shown.run(1, {}, run_of())[1:])
        self.assertEqual(shown.run(1, {}, run_of())[-1], '  Ended with 0 of 1 step done.')
        self.assertFalse([line for line in shown.run(1, {}, run_of()) if 'approved' in line])


# When the versions of a plan document are written here, a minute apart.
AT = 1766300000


class HistoryPlanTests(SubagentCase, test_cli_chat.Case):
    """`tureen history plan` (WP-287) on a store the scripted model wrote: the session's plan as `sessions/plan`
    gives it and the newest run's sub-agents' under their names; its plan document, its versions and its approval
    (WP-335); none said; `--json`; a chat's session and one not found refused in words with 2."""

    def test_the_plan_from_an_earlier_run_its_approved_text_and_a_sub_agent_s(self):
        tools = ['kit_read', plans.NAME, *subagents.NAMES]
        first = self.run_agent([piece(calls=[call(plans.NAME, explanation='Two steps.\nThen done.', plan=[
            {'step': 'Read the notes', 'status': 'completed'}, {'step': 'Write the answer', 'status': 'in_progress'}])]),
            done()], [piece('Later.'), done()], tools=tools)
        session = first['contextId']
        task = 'Task A.'
        self.child(task, answering(piece(calls=[call(plans.NAME, plan=[
            {'step': 'Look in the box', 'status': 'in_progress'}])]), done()), answering(piece('A.'), done()))
        second = self.run_agent([piece(calls=[spawn(task, name='a', tools=['kit_read'])]), done()],
                                [piece(calls=[wait('a', seconds=30)]), done()], [piece('Done.'), done()],
                                tools=tools, prompt='Again.', context_id=session)
        self.assertEqual(second['status']['state'], rec.COMPLETED)
        at = 1766300000
        self.assertTrue(self.db.runs.approve_plan(session, {'at': at, 'taskId': first['id'],
                                                            'text': '## Approach\nRead, then write.'}))
        status, out, err = self.tureen('history', 'plan', session)
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertEqual(out.splitlines(), [
            'Plan: 1 of 2 done', '  From an earlier run.', '    Two steps.', '    Then done.',
            '  [x] Read the notes', '  [>] Write the answer',
            f'  Approved on {run_words.when(at)}', '    ## Approach', '    Read, then write.', '',
            'Sub-agent a: Ended', '  Plan: 0 of 1 done', '    [>] Look in the box'])
        # With --json, the engine's answer.
        status, out, err = self.tureen('history', 'plan', session, '--json')
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertEqual(json.loads(out), {**self.engine.session_plan({'contextId': session}), 'document': None,
                                           'versions': []})
        self.assertEqual(json.loads(out)['approval']['taskId'], first['id'])
        # A third run that writes its own plan: no longer from an earlier run, and no sub-agent of the newest run.
        self.run_agent([piece(calls=[call(plans.NAME, plan=[{'step': 'Check', 'status': 'pending'}])]), done()],
                       [piece('Checked.'), done()], tools=tools, prompt='Check.', context_id=session)
        self.db.runs.clear_plan_approval(session)
        status, out, err = self.tureen('history', 'plan', session)
        self.assertEqual((status, out, err), (statuses.OK, 'Plan: 0 of 1 done\n  [ ] Check\n', ''))

    def planned(self, *steps):
        """A session of an agent whose run ended, with `steps` as its plan where there are some: (its id, its run's)."""
        first = [[piece(calls=[call(plans.NAME, plan=[{'step': step, 'status': 'pending'} for step in steps])]), done()]] \
            if steps else []
        task = self.run_agent(*first, [piece('Later.'), done()], tools=['kit_read', plans.NAME, *subagents.NAMES])
        return task['contextId'], task['id']

    def write(self, session, run_id, *texts):
        for number, text in enumerate(texts):
            self.db.runs.write_plan_document(session, run_id, lambda _newest, text=text: text, at=AT + 60 * number)

    def approve(self, session, run_id, version, text, at=AT):
        self.assertTrue(self.db.runs.approve_plan(session, {'at': at, 'taskId': run_id, 'text': text, 'version': version}))

    def plan(self, session, *argv, **named):
        return self.tureen('history', 'plan', session, *argv, **named)

    def test_the_document_is_printed_with_its_version_and_approval_and_then_the_steps(self):
        session, run_id = self.planned('Count')
        self.write(session, run_id, '# Tidy\n\nCount.', '# Tidy\n\n  Two  lists.\n\nThe end.')
        text = ['    # Tidy', '', '      Two  lists.', '', '    The end.']
        steps = ['', 'Plan: 0 of 1 done', '  [ ] Count']
        date = run_words.when(AT)
        status, out, err = self.plan(session)
        self.assertEqual((status, err, out.splitlines()), (statuses.OK, '', ['Plan document, version 2', *text, *steps]))
        self.approve(session, run_id, 2, 'THE APPROVED')
        _status, out, _err = self.plan(session)
        self.assertEqual(out.splitlines(), [f'Plan document, version 2, approved on {date}', *text, *steps])
        self.approve(session, run_id, 1, 'THE APPROVED')
        _status, out, _err = self.plan(session)
        self.assertEqual(out.splitlines(), [f'Plan document, version 2 (version 1 was approved on {date})', *text, *steps])
        # An older one in its place, and one that is not kept.
        status, out, err = self.plan(session, '--version', '1')
        self.assertEqual((status, err, out.splitlines()), (statuses.OK, '', [
            f'Plan document, version 1, approved on {date}', '    # Tidy', '', '    Count.', *steps]))
        for number in ('3', '0'):
            for argv in ((), ('--json',)):
                with self.subTest(number=number, argv=argv):
                    self.assertEqual(self.plan(session, '--version', number, *argv), (
                        statuses.USAGE, '', f'tureen: This session keeps no version {number} of a plan document.\n'))
        # Cleared: its line alone, and nothing of the text approved.
        self.write(session, run_id, '')
        status, out, err = self.plan(session)
        self.assertEqual((status, err, out.splitlines()), (statuses.OK, '', ['Plan document, version 3, cleared', *steps]))
        self.assertEqual(self.plan(session, '--version', '3'), (status, out, err))

    def test_a_document_with_no_steps_and_one_cleared_with_none(self):
        session, run_id = self.planned()
        self.write(session, run_id, 'Count.')
        self.assertEqual(self.plan(session), (statuses.OK, 'Plan document, version 1\n    Count.\n', ''))
        self.write(session, run_id, '')
        self.assertEqual(self.plan(session), (statuses.OK, 'Plan document, version 2, cleared\n',
                                              'tureen: This session has no plan.\n'))
        self.assertEqual(self.plan(session, '--version', '1'), (statuses.OK, 'Plan document, version 1\n    Count.\n', ''))

    def test_the_versions_are_listed_newest_first_with_what_each_is(self):
        session, run_id = self.planned()
        self.assertEqual(self.plan(session, '--versions'), (statuses.OK, '', 'tureen: This session has no plan document.\n'))
        self.write(session, run_id, 'One.', '', 'Three.', 'x' * 2048)
        self.approve(session, run_id, 1, 'One.')
        dates = [run_words.when(AT + 60 * number) for number in range(4)]
        rows = [['4', dates[3], '2.0 KiB', 'newest'], ['3', dates[2], '6 bytes', ''],
                ['2', dates[1], '0 bytes', 'cleared'], ['1', dates[0], '4 bytes', 'approved']]
        status, out, err = self.plan(session, '--versions')
        self.assertEqual((status, err, [line.split('\t') for line in out.splitlines()]), (statuses.OK, '', rows))
        _status, out, _err = self.plan(session, '--versions', out=Terminal())
        lines = out.splitlines()
        self.assertEqual(re.split(r' {2,}', lines[0]), ['Version', 'Written', 'Size', 'What it is'])
        self.assertTrue(lines[1].startswith('4 ') and lines[1].endswith('newest'), lines[1])
        # The turn made again: its versions are a replaced turn's, and the session has no document.
        self.script.append(answering(piece('No plan.'), done()))
        params = loop.send_params('Again.', TARGET, context_id=session, tools=['kit_read', plans.NAME])
        params['metadata'][rec.EXT]['supersedes'] = [row['uid'] for row in self.db.runs.context_messages(session)]
        self.reach(self.sent(params)['id'], *rec.TERMINAL)
        _status, out, _err = self.plan(session, '--versions')
        self.assertEqual([line.split('\t')[3] for line in out.splitlines()], [
            'from a replaced turn', 'from a replaced turn', 'cleared, from a replaced turn',
            'approved, from a replaced turn'])
        self.assertEqual(self.plan(session), (statuses.OK, '', 'tureen: This session has no plan.\n'))
        date = run_words.when(AT)
        _status, out, _err = self.plan(session, '--version', '3')
        self.assertEqual(out, f'Plan document, version 3, from a replaced turn (version 1 was approved on {date})\n'
                              '    Three.\n')

    def test_json_keeps_the_plan_s_members_and_gains_the_document_and_the_versions(self):
        session, run_id = self.planned('Count')
        for argv, texts, version, text in (((), (), None, None), ((), ('One.', 'Two.'), 2, 'Two.'),
                                           (('--version', '1'), (), 1, 'One.'), (('--versions',), (), 2, 'Two.'),
                                           ((), ('',), None, None), (('--version', '3'), (), 3, '')):
            with self.subTest(argv=argv, texts=texts):
                self.write(session, run_id, *texts)
                status, out, err = self.plan(session, '--json', *argv)
                self.assertEqual((status, err), (statuses.OK, ''))
                found = json.loads(out)
                document, versions = found.pop('document'), found.pop('versions')
                self.assertEqual(found, self.engine.session_plan({'contextId': session}))
                read = self.engine.session_plan_document({'contextId': session})
                self.assertEqual(versions, read['versions'])
                self.assertEqual((document and document['version'], document and document['text']), (version, text))

    def test_long_lines_are_whole_in_a_pipe_and_broken_never_cut_on_a_terminal(self):
        session, run_id = self.planned()
        long = 'word ' * 60 + 'end'
        self.write(session, run_id, f'# Tidy\n{long}\n    \x1b[2J')
        _status, out, _err = self.plan(session)
        self.assertIn(f'\n    {long}\n', out)
        with patch.dict(os.environ, {'COLUMNS': '40'}):
            _status, out, _err = self.plan(session, out=Terminal())
        lines = out.splitlines()
        self.assertTrue(all(len(line) <= 40 and line.startswith('    ') for line in lines[1:]), lines)
        self.assertEqual(' '.join(out.split()).count('word'), 60)
        self.assertNotIn('\x1b', out)

    def test_the_export_holds_the_newest_and_none_after_a_clearing(self):
        session, run_id = self.planned('Count')
        self.write(session, run_id, 'One.', '# Tidy\n\nTwo.')
        status, out, err = self.tureen('history', 'export', session)
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertTrue(out.endswith('## Plan document, version 2\n\n# Tidy\n\nTwo.\n'), out)
        _status, out, _err = self.tureen('history', 'export', session, '--format', 'json')
        made = json.loads(out)['conversation']['planDocument']
        self.assertEqual((made['version'], made['text']), (2, '# Tidy\n\nTwo.'))
        self.write(session, run_id, '')
        for form in ('markdown', 'json'):
            with self.subTest(form=form):
                status, out, _err = self.tureen('history', 'export', session, '--format', form)
                self.assertEqual(status, statuses.OK)
                self.assertNotIn('Plan document', out)
                self.assertNotIn('planDocument', out)

    def test_none_is_said_with_0_and_a_chat_s_session_and_one_not_found_are_refused_with_2(self):
        tools = ['kit_read', plans.NAME, *subagents.NAMES]
        agent = self.run_agent([piece('Nothing to plan.'), done()], tools=tools)
        status, out, err = self.tureen('history', 'plan', agent['contextId'])
        self.assertEqual((status, out, err), (statuses.OK, '', 'tureen: This session has no plan.\n'))
        status, out, err = self.tureen('history', 'plan', agent['contextId'], '--json')
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertIsNone(json.loads(out)['plan'])
        self.replies([piece('Hello.'), done()])
        status, _out, err = self.tureen('chat', *test_cli_chat.MODEL, 'Hi.')
        self.assertEqual(status, statuses.OK, err)
        chat = self.engine.list_tasks({})['tasks'][0]['contextId']  # `tasks` is the sub-agents' here
        for argv in ((), ('--json',)):
            with self.subTest(argv=argv):
                status, out, err = self.tureen('history', 'plan', chat, *argv)
                self.assertEqual((status, out, err), (statuses.USAGE, '', 'tureen: A session of the kind chat has no '
                                                                          'plan: only an agent’s session keeps one.\n'))
                status, out, err = self.tureen('history', 'plan', 'no-such-session', *argv)
                self.assertEqual((status, out, err), (statuses.USAGE, '', 'tureen: There is no session '
                                                                          'no-such-session.\n'))

    def test_plan_shown_holds_a_name_and_a_step_to_one_line_each(self):
        found = {'plan': {'steps': [{'step': 'One\nPlan: forged', 'status': 'pending'}]}, 'current': True,
                 'agents': [{'id': 'x', 'name': 'b\nPlan: 9 of 9 done', 'state': 'working',
                             'plan': {'steps': [{'step': 'Two', 'status': 'completed'}]}},
                            {'id': 'y', 'name': 'cleared', 'state': 'ended', 'plan': {'steps': []}}],
                 'text': 'Not approved.', 'approval': None}
        self.assertEqual(history.plan_shown(found), ['Plan: 0 of 1 done', '  [ ] One Plan: forged', '',
                                                     'Sub-agent b Plan: 9 of 9 done: Working', '  Plan: 1 of 1 done',
                                                     '    [x] Two'])


class MarkedTests(Case):
    def test_a_command_tureen_s_agent_started_is_refused_with_3(self):
        marked = test_tool_run.ToolCase.client_of(self, 'command', marked=True)
        with patch.object(Service, 'engine', lambda _self: marked), \
                patch.object(sys, 'stdin', Piped(b'')), patch.object(sys, 'stdout', io.StringIO()) as out, \
                patch.object(sys, 'stderr', io.StringIO()) as err:
            status = test_cli_chat.cli.main(['run', *MODEL, 'Do it.'], VERSION)
        self.assertEqual((status, out.getvalue(), err.getvalue()), (statuses.REFUSED, '', f'tureen: {marked_words()}\n'))
        self.assertEqual((self.tasks(), self.chat.call_count), ([], 0))


class FlatpakFolderTests(Case):
    """WP-186: in the Flatpak (faked as `test_flatpak_folders` fakes it: a folder of the test's own stands for the
    document portal's mount), `tureen run --folder` given a folder of the file dialog by its real path or by the path
    Tureen sees it at runs in the real one, and nothing it prints names the other."""

    def setUp(self):
        super().setUp()
        from test_flatpak_folders import Portal
        self.root = os.path.realpath(tempfile.mkdtemp(dir=BASES[0]))
        self.portal = Portal(self, self.root)
        self.seen, self.real = self.portal.document('AB', 'proj')
        with open(os.path.join(self.seen, 'notes.txt'), 'w', encoding='utf-8') as stream:
            stream.write('one\ntwo\n')
        home = os.path.join(self.root, 'home')
        os.makedirs(home)
        self.db.folders.environ = {'HOME': home}
        self.db.folders.add(self.seen, trust='ask', shown=self.real)
        self.runtime.engine.containment = contain.Check(contain.CONTAINED, sentence='In the Flatpak.',
                                                        kind=contain.FLATPAK_SANDBOX)

    def test_the_real_path_and_the_path_seen_run_in_the_real_one(self):
        for given in (self.real, self.seen):
            with self.subTest(given=given):
                self.replies([piece(calls=[call('read', path='notes.txt')]), done()], [piece('Read.'), done()])
                status, out, err = self.ask(*MODEL, '--folder', given, 'Read it.')
                self.assertEqual((status, out), (statuses.OK, 'Read.\n'), err)
                self.assertEqual(self.request()['folder'], self.real)
                self.assertNotIn('runGrants', self.request())
                self.assertEqual(self.ended(self.task_of()['id']), [('read', 'ok', None)])
                self.assertNotIn(self.portal.doc, err)


class Workspace:
    """WP-237: the Flatpak faked (a `.flatpak-info` the test wrote, no document portal) with the folder store's data
    folder and home folder the test's own, so that the workspace is `data/workspaces/default` under a temporary
    folder; commands would run in the Flatpak's sandbox, and none is run. Mixed into a command's case."""

    def flatpak(self):
        from src import flatpak
        self.root = os.path.realpath(tempfile.mkdtemp(dir=BASES[0]))
        self.home, self.data = os.path.join(self.root, 'home'), os.path.join(self.root, 'data')
        for path in (self.home, self.data):
            os.makedirs(path)
        self.space = os.path.join(self.data, 'workspaces', 'default')
        self.info = os.path.join(self.root, 'flatpak-info')
        with open(self.info, 'w', encoding='utf-8') as stream:
            stream.write('[Application]\nname=io.github.jackrabbithanna.Tureen\n')
        for patcher in (patch.object(flatpak, 'FLATPAK_INFO', self.info),
                        patch.object(flatpak, 'doc_mounts', return_value=())):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.db.folders.environ = {'HOME': self.home}
        self.db.folders.data = self.data
        self.runtime.engine.containment = contain.Check(contain.CONTAINED, sentence='In the Flatpak.',
                                                        kind=contain.FLATPAK_SANDBOX)

    def native(self):
        from src import flatpak
        patcher = patch.object(flatpak, 'FLATPAK_INFO', os.path.join(self.root, 'none'))
        patcher.start()
        self.addCleanup(patcher.stop)


class WorkspaceTests(Workspace, Case):
    """WP-237: `tureen run --folder` naming the Flatpak's workspace before the window has granted it makes it, then
    asks about it as any folder no grant holds; nothing else missing is made."""

    def setUp(self):
        super().setUp()
        self.flatpak()

    def test_the_workspace_is_made_asked_about_and_granted_for_this_run_alone(self):
        self.replies([piece('Hello.'), done()])
        screen = Screen(self)
        status, out, err = self.ask(*MODEL, '--folder', self.space, 'Hi.', screen=screen, steps=(b'y\n',))
        self.assertEqual((status, out), (statuses.OK, 'Hello.\n'), err)
        self.assertEqual(os.stat(self.space).st_mode & 0o777, 0o700)
        self.assertIn('tureen: Grant this folder for this run only?', screen.text())
        self.assertIn(f'  {self.space}\n', screen.text())
        request = self.request()
        self.assertEqual(('preset' in request, request['folder']), (False, self.space))
        self.assertEqual(request['runGrants'], [{'path': self.space}])
        self.assertEqual(self.db.folders.folders(), [])
        self.assertEqual(self.command_client.list_folders()['folders'], [])

    def test_answered_no_nothing_runs_and_the_workspace_stays_made(self):
        screen = Screen(self)
        status, out, err = self.ask(*MODEL, '--folder', self.space, 'Hi.', screen=screen, steps=(b'\n',))
        self.assertEqual((status, out), (statuses.REFUSED, ''))
        self.assertIn('tureen: Nothing was granted, so the run was not started.', err)
        self.assertEqual((self.tasks(), self.chat.call_count), ([], 0))
        self.assertTrue(os.path.isdir(self.space))
        self.assertEqual(self.db.folders.folders(), [])

    def test_with_no_terminal_it_is_refused_as_any_folder_no_grant_holds(self):
        status, out, err = self.ask(*MODEL, '--folder', self.space, 'Hi.')
        self.assertEqual((status, out), (statuses.REFUSED, ''))
        self.assertIn(f'{self.space} is not a granted folder, and there is no terminal here', err)
        self.assertEqual((self.tasks(), self.chat.call_count), ([], 0))
        self.assertEqual(self.db.folders.folders(), [])

    def test_as_a_further_folder_it_is_made_too(self):
        work = os.path.join(self.root, 'work')
        os.makedirs(work)
        self.replies([piece('Hello.'), done()])
        screen = Screen(self)
        status, out, err = self.ask(*MODEL, '--folder', work, '--allow-folder', self.space, 'Hi.', screen=screen,
                                    steps=(b'y\n', b'y\n'))
        self.assertEqual((status, out), (statuses.OK, 'Hello.\n'), err)
        self.assertTrue(os.path.isdir(self.space))
        self.assertEqual(self.request()['runGrants'], [{'path': work}, {'path': self.space}])

    def test_a_link_where_the_workspace_would_be_is_refused_and_nothing_is_made_through_it(self):
        os.makedirs(os.path.dirname(self.space))
        missing, there = os.path.join(self.root, 'missing'), os.path.join(self.root, 'there')
        os.makedirs(there)
        for target in (missing, there):
            with self.subTest(target=target):
                os.symlink(target, self.space)
                try:
                    status, out, err = self.ask(*MODEL, '--folder', self.space, 'Hi.')
                finally:
                    os.remove(self.space)
                self.assertEqual((status, out), (statuses.USAGE, ''))
                self.assertTrue(err.startswith('tureen: The workspace could not be made ('), err)
                self.assertFalse(os.path.exists(missing))
                self.assertEqual(os.listdir(there), [])
        self.assertEqual((self.tasks(), self.chat.call_count), ([], 0))

    def test_any_other_missing_folder_is_refused_as_before_and_nothing_is_made(self):
        for path in (os.path.join(self.space, 'inside'), os.path.join(self.root, 'none'),
                     os.path.join(self.data, 'workspaces', 'other')):
            with self.subTest(path=path):
                status, out, err = self.ask(*MODEL, '--folder', path, 'Hi.')
                self.assertEqual((status, out, err), (statuses.USAGE, '', f'tureen: There is no folder at {path}.\n'))
        self.assertFalse(os.path.exists(os.path.dirname(self.space)))

    def test_a_typed_call_makes_no_workspace_and_is_refused_as_before(self):
        status, out, err = self.tureen('tools', 'call', 'read_file', '--folder', self.space,
                                       '--args', '{"path": "notes.txt"}')
        self.assertEqual((status, out, err), (statuses.USAGE, '', f'tureen: There is no folder at {self.space}.\n'))
        self.assertFalse(os.path.exists(os.path.dirname(self.space)))

    def test_natively_no_workspace_is_made_and_the_old_refusal_stands(self):
        self.native()
        status, out, err = self.ask(*MODEL, '--folder', self.space, 'Hi.')
        self.assertEqual((status, out, err), (statuses.USAGE, '', f'tureen: There is no folder at {self.space}.\n'))
        self.assertFalse(os.path.exists(os.path.dirname(self.space)))

    def test_granted_by_the_window_first_it_is_used_with_no_question(self):
        self.engine.add_folder({'path': self.space, 'trust': 'ask'})  # the window's picker, Workspace chosen
        self.assertTrue(os.path.isdir(self.space))
        self.replies([piece('Hello.'), done()])
        status, out, err = self.ask(*MODEL, '--folder', self.space, 'Hi.')
        self.assertEqual((status, out), (statuses.OK, 'Hello.\n'), err)
        self.assertNotIn('Grant this folder', err)
        self.assertEqual(self.request()['folder'], self.space)
        self.assertNotIn('runGrants', self.request())


class FolderTests(Case):
    """`tureen run --folder` (step 7, WP-184): a run with the tools for files and commands, in folders the test made
    under a temporary folder, the folder store's home folder the test's own; commands in "ask by rule" and never run
    here."""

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

    def read_and_edit(self):
        self.replies([piece(calls=[call('read', path='notes.txt')]), done()],
                     [piece(calls=[call('edit', path='notes.txt', old_text='two', new_text='TWO')]), done()],
                     [piece('Edited.'), done()])

    def content(self):
        with open(self.notes, encoding='utf-8') as stream:
            return stream.read()

    def test_a_run_in_a_granted_folder_has_the_file_tools_and_its_edit_is_asked_and_made(self):
        self.db.folders.add(self.work, trust='ask')
        self.read_and_edit()
        screen = Screen(self)
        status, out, err = self.ask(*MODEL, '--folder', self.work, 'Edit it.', screen=screen, steps=(b'y\n',))
        self.assertEqual((status, out), (statuses.OK, 'Edited.\n'), err)
        self.assertEqual(self.content(), 'one\nTWO\nthree\n')
        request = self.request()
        self.assertEqual(('preset' in request, request['folder']), (False, self.work))
        self.assertNotIn('runGrants', request)
        self.assertEqual(self.ended(self.task_of()['id']), [('read', 'ok', None), ('edit', 'ok', None)])
        # The question: the file, the counts and the diff; one line a step, the change said as history says it.
        text = re.sub('\x1b\\[[0-9;]*m', '', screen.text())  # a diff's colours, where the terminal takes them
        self.assertIn(f'  File: {self.notes}', text)
        self.assertIn('  1 line added, 1 line removed', text)
        self.assertIn('    -two', text)
        self.assertIn('    +TWO', text)
        self.assertNotIn('Arguments:', text)
        self.assertIn(f': done · {self.notes}: 1 line added, 1 line removed', shown(err))
        self.assertIn('read', self.offered())

    def test_the_default_has_the_plan_and_the_tools_of_sub_agents_with_a_folder_or_without(self):
        # The one default where nothing names the tools (`presets.default_tools`, WP-262, WP-270), with its own tools
        # (this case's default has none of them).
        own = patch.dict(presets.PRESETS, {presets.AGENT: replace(presets.PRESETS[presets.AGENT],
                                                                  own=presets.OWN_TOOLS)})
        own.start()
        self.addCleanup(own.stop)
        self.db.folders.add(self.work, trust='ask')
        self.replies([piece('Looked.'), done()], [piece('Looked.'), done()])
        status, out, err = self.ask(*MODEL, '--folder', self.work, 'Look.')
        self.assertEqual((status, out), (statuses.OK, 'Looked.\n'), err)
        self.assertEqual(self.request()['tools'][-len(presets.OWN_TOOLS):], list(presets.OWN_TOOLS))
        self.assertIn('read', self.request()['tools'])
        self.assertTrue(set(presets.OWN_TOOLS) <= set(self.offered()))
        status, out, err = self.ask(*MODEL, 'Look.')
        self.assertEqual((status, out), (statuses.OK, 'Looked.\n'), err)
        self.assertNotIn('preset', self.request())
        self.assertEqual(self.request()['tools'][-len(presets.OWN_TOOLS):], list(presets.OWN_TOOLS))
        self.assertFalse(set(presets.FILE_TOOLS) & set(self.request()['tools']))
        self.assertFalse(set(presets.FILE_TOOLS) & set(self.offered(-1)))

    def test_a_folder_inside_a_granted_one_is_used_under_its_grant_without_a_question(self):
        self.db.folders.add(self.root, trust='trusted', home_confirmed=True)
        self.read_and_edit()
        status, out, err = self.ask(*MODEL, '--folder', os.path.join(self.work, '.', '..', 'work'), 'Edit it.')
        self.assertEqual((status, out), (statuses.OK, 'Edited.\n'), err)
        self.assertEqual(self.content(), 'one\nTWO\nthree\n')
        self.assertEqual(self.request()['folder'], self.work)

    def test_a_folder_no_grant_holds_is_granted_for_this_run_alone(self):
        self.read_and_edit()
        screen = Screen(self)
        status, out, err = self.ask(*MODEL, '--folder', self.work, 'Edit it.', screen=screen, steps=(b'y\n', b'y\n'))
        self.assertEqual((status, out), (statuses.OK, 'Edited.\n'), err)
        self.assertEqual(self.content(), 'one\nTWO\nthree\n')
        text = screen.text()
        self.assertIn('tureen: Grant this folder for this run only?', text)
        self.assertIn(f'  {self.work}\n', text)
        self.assertIn('The agent may then list, search and read every file in it without asking', text)
        self.assertIn('Your answer [y/n, Enter = n]: ', text)
        self.assertEqual(self.request()['runGrants'], [{'path': self.work}])
        # For this run alone: it is in no list of granted folders.
        self.assertEqual(self.command_client.list_folders()['folders'], [])
        self.assertEqual(self.db.folders.folders(), [])

    def test_a_no_grants_nothing_and_starts_nothing(self):
        screen = Screen(self)
        status, out, err = self.ask(*MODEL, '--folder', self.work, 'Edit it.', screen=screen, steps=(b'\n',))
        self.assertEqual((status, out), (statuses.REFUSED, ''))
        self.assertIn('tureen: Nothing was granted, so the run was not started.', err)
        self.assertEqual((self.tasks(), self.chat.call_count), ([], 0))

    def test_with_no_terminal_a_folder_no_grant_holds_is_refused_with_how_to_grant_it(self):
        for extra in ((), ('--yes', 'write')):
            with self.subTest(extra=extra):
                status, out, err = self.ask(*MODEL, *extra, '--folder', self.work, 'Edit it.')
                self.assertEqual((status, out), (statuses.REFUSED, ''))
                self.assertIn(f'{self.work} is not a granted folder, and there is no terminal here', err)
                self.assertIn('Grant it in Tureen’s window, under Folders in Preferences.', err)
        self.assertEqual((self.tasks(), self.chat.call_count), ([], 0))

    def test_the_home_folder_is_asked_about_a_second_time_in_the_engine_s_words(self):
        self.replies([piece('Hello.'), done()])
        screen = Screen(self)
        status, out, err = self.ask(*MODEL, '--folder', self.home, 'Hi.', screen=screen, steps=(b'y\n', b'y\n'))
        self.assertEqual((status, out), (statuses.OK, 'Hello.\n'), err)
        text = screen.text().replace('\n    ', ' ')  # a line broken to the terminal's width, made one
        self.assertIn(f'tureen: {self.home} holds your whole home folder, so an agent could reach every file of yours.'
                      ' Confirm it to grant it all the same.', text)
        self.assertEqual(text.count('Your answer ['), 2)
        self.assertEqual(self.request()['runGrants'], [{'path': self.home, 'homeConfirmed': True}])
        self.assertEqual(self.db.folders.folders(), [])

    def test_the_home_folder_answered_no_the_second_time_starts_nothing(self):
        screen = Screen(self)
        status, out, err = self.ask(*MODEL, '--folder', self.home, 'Hi.', screen=screen, steps=(b'y\n', b'n\n'))
        self.assertEqual((status, out), (statuses.REFUSED, ''))
        self.assertIn('Nothing was granted, so the run was not started.', err)
        self.assertEqual((self.tasks(), self.chat.call_count), ([], 0))

    def test_a_refusal_is_the_engine_s_in_its_words_with_3(self):
        own = os.path.join(self.home, '.config', 'tureen')
        os.makedirs(own)
        for path, words in (('/', 'The whole file system cannot be granted; choose a folder inside it.'),
                            (own, f'{own} holds Tureen’s own data or settings, which cannot be granted to an agent.')):
            with self.subTest(path=path):
                screen = Screen(self)
                status, out, err = self.ask(*MODEL, '--folder', path, 'Hi.', screen=screen, steps=(b'y\n',))
                self.assertEqual((status, out, err), (statuses.REFUSED, '', f'tureen: {words}\n'))
        self.assertEqual((self.tasks(), self.chat.call_count), ([], 0))

    def test_further_folders_and_the_options_bad_arguments(self):
        self.db.folders.add(self.work, trust='ask')
        self.db.folders.add(self.other, trust='read_only')
        self.replies([piece('Hello.'), done()])
        status, out, err = self.ask(*MODEL, '--folder', self.work, '--allow-folder', self.other, '--allow-folder',
                                    self.other, 'Hi.')
        self.assertEqual((status, out), (statuses.OK, 'Hello.\n'), err)
        self.assertEqual(self.request()['allowedFolders'], [self.other])
        count = len(self.tasks())
        status, out, err = self.ask(*MODEL, '--allow-folder', self.other, 'Hi.')
        self.assertEqual((status, out), (statuses.USAGE, ''))
        self.assertIn('--allow-folder needs --folder', err)
        status, out, err = self.ask(*MODEL, '--folder', os.path.join(self.root, 'none'), 'Hi.')
        self.assertEqual((status, err), (statuses.USAGE, f'tureen: There is no folder at {self.root}/none.\n'))
        self.assertEqual(len(self.tasks()), count)

    def test_without_folder_the_run_has_no_os_tools_and_one_named_is_refused_before_any_run(self):
        self.replies([piece('Hello.'), done()])
        status, _out, err = self.ask(*MODEL, 'Hi.')
        self.assertEqual(status, statuses.OK, err)
        self.assertNotIn('preset', self.request())
        self.assertNotIn('read', self.offered())
        count = len(self.tasks())
        status, out, err = self.ask(*MODEL, '--tools', 'kit_read,read', 'Hi.')
        self.assertEqual((status, out, err), (statuses.USAGE, '', 'tureen: A run with tools for files and commands '
                                                                  'works in a folder, and none was chosen. Choose one '
                                                                  'of the granted folders as its working folder.\n'))
        self.assertEqual(len(self.tasks()), count)
        # With one, it may name them.
        self.db.folders.add(self.work, trust='ask')
        self.replies([piece('Hello.'), done()])
        status, _out, err = self.ask(*MODEL, '--folder', self.work, '--tools', 'kit_read,read', 'Hi.')
        self.assertEqual((status, self.request()['tools']), (statuses.OK, ['kit_read', 'read']), err)


class ParserTests(unittest.TestCase):
    def test_the_step_words(self):
        self.assertEqual(runner.step_words('turn 3'), 'Turn 3')
        self.assertEqual(runner.step_words(summaries.STEP), 'Compacting earlier work')
        self.assertEqual(runner.step_words('plan\x1b[2J'), 'plan�[2J')
        # The names the agent gives its steps, which the command names without loading the agent.
        self.assertEqual((runner.TURN_STEP, runner.SUMMARY_STEP), (loop.TURN, summaries.STEP))
        self.assertEqual((run.KIND, run.DEFAULT, run.FILE_TOOLS), (loop.KIND, presets.AGENT, presets.FILE_TOOLS))

    def test_a_command_s_output_as_it_comes_with_trace(self):
        self.assertEqual(runner.new_output('', 'a\n'), 'a\n')
        self.assertEqual(runner.new_output('a\nb\n', 'a\nb\nc\n'), 'c\n')
        self.assertEqual(runner.new_output('a\nb\n', 'b\nc\n'), 'c\n')  # the tail moved on
        err = io.StringIO()
        printer = runner.Printer(Output(io.StringIO(), err), options.Options(trace=True), False)
        for output in ('one\ntw', 'one\ntwo\n\x1b[2Jthree\n', 'one\ntwo\n\x1b[2Jthree\n'):
            printer.take(None, {'type': ev.ACTIVITY_SNAPSHOT, 'messageId': 'c-progress', 'activityType': 'progress',
                                'content': {'output': output}})
        self.assertEqual(err.getvalue(), '  one\n  two\n  ⟨U+001B⟩[2Jthree\n')
        # A last line with no line break is shown when the command's call has its result, before the result.
        err = io.StringIO()
        printer = runner.Printer(Output(io.StringIO(), err), options.Options(trace=True), False)
        for output in ('one\ntw', 'one\ntwo\nlast'):
            printer.take(None, {'type': ev.ACTIVITY_SNAPSHOT, 'messageId': 'c-progress', 'activityType': 'progress',
                                'content': {'toolCallId': 'c', 'output': output}})
        self.assertEqual(err.getvalue(), '  one\n  two\n')
        printer.take(None, {'type': ev.TOOL_CALL_RESULT, 'toolCallId': 'c', 'content': 'done'})
        self.assertTrue(err.getvalue().startswith('  one\n  two\n  last\n'), err.getvalue())
        self.assertIn('done', err.getvalue()[len('  one\n  two\n  last\n'):])
        printer.take(None, {'type': ev.TOOL_CALL_RESULT, 'toolCallId': 'c', 'content': 'done'})
        self.assertEqual(err.getvalue().count('last'), 1)
        # Without --trace, nothing.
        err = io.StringIO()
        printer = runner.Printer(Output(io.StringIO(), err), options.Options(), False)
        printer.take(None, {'type': ev.ACTIVITY_SNAPSHOT, 'messageId': 'c-progress', 'activityType': 'progress',
                            'content': {'output': 'one\n'}})
        self.assertEqual(err.getvalue(), '')

    def test_a_model_s_reply_as_a_call_reads_it_is_not_printed_with_trace(self):
        err = io.StringIO()
        printer = runner.Printer(Output(io.StringIO(), err), options.Options(trace=True), False)
        for content in ({'thinking': True, 'seconds': 1}, {'thinking': False, 'output': 'one\ntwo\n'}):
            printer.take(None, {'type': ev.ACTIVITY_SNAPSHOT, 'messageId': 'c-progress', 'activityType': 'progress',
                                'content': {'toolCallId': 'c', 'progress': 1, **content}})
        self.assertEqual(err.getvalue(), '')
        printer.take(None, {'type': ev.TOOL_CALL_RESULT, 'toolCallId': 'c', 'content': 'done'})
        self.assertEqual(err.getvalue().count('done'), 1)
        self.assertNotIn('two', err.getvalue())

    def test_the_tools_given(self):
        listed = ['kit_read', 'kit_counted', 'decide']
        output = Output(io.StringIO(), io.StringIO())
        self.assertEqual(run.tools_of(None, listed, output), (True, None))
        self.assertEqual(run.tools_of(' all ', listed, output), (True, listed))
        self.assertEqual(run.tools_of('none', listed, output), (True, []))
        self.assertEqual(run.tools_of('decide, kit_read,decide', listed, output), (True, ['decide', 'kit_read']))
        self.assertEqual(run.tools_of('kit_read,', listed, output), (False, None))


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
        child = CommandChild(self, ['run', '--model', 'test', '--tools', 'none', '--json', 'Hello?'])
        task_id = RUN_ID.match(child.line()).group(1)
        before = reply_begun(child)  # its first words are printed: the model has begun, and waits at its gate
        child.signal(signal.SIGINT)
        status, out, err = child.wait()
        self.assertEqual((status, err), (statuses.INTERRUPTED, 'tureen: Stopped\n'))
        self.assertEqual(client.get_task({'id': task_id})['status']['state'], rec.CANCELED)
        events = [json.loads(line) for line in (before + out).splitlines()]
        self.assertEqual((events[-1]['type'], events[-1]['outcome']['type']), (ev.RUN_FINISHED, 'cancelled'))
        self.assertEqual(client.get_run({'taskId': task_id})['request']['kind'], 'agent')

    def test_a_closed_standard_output_stops_the_run_and_ends_with_1(self):
        client = self.window()
        child = CommandChild(self, ['run', '--model', 'test', '--tools', 'none', '--json', 'Hello?'],
                             close_stdout=True)
        task_id = RUN_ID.match(child.line()).group(1)
        status, _out, err = child.wait()
        self.assertEqual((status, err), (statuses.FAILED, ''))
        until(lambda: client.get_task({'id': task_id})['status']['state'] == rec.CANCELED, WAIT)


if __name__ == '__main__':
    unittest.main()
