"""Commands that keep running (step 10, WP-266): a `shell` call whose command still runs at its time limit hands it
back with a handle, and the `command` tool waits for it, reads it, sends it input and stops it; through the executor of
a real engine with a scripted agent run in a working folder the test made under a temporary folder (`test_os_shell`'s
`ShellCase`), contained by the faked form there (the sandbox's words, `/bin/sh -c` on this computer) unless a test says
ask by rule, and none kept longer than fifteen seconds; the holder (`tools.running`) and the policy's mark on their
own; sub-agents in one folder (`test_agent_subagents`'s `FolderCase`), each agent's commands its own; and the portal's
form against `test_portal`'s fake connection.

Every command a test starts is a short shell loop or a `sleep` of a few seconds in the test's folder that writes its
own number to a file first and ends by itself within ten seconds whatever happens (`LOOP`, `gate`), or the tests'
`command_script.py`, which has its own deadline; a command is ended only through the runner (`reaper.end`, its one
PID) and nothing here sends a signal. Each test waits at its end, by the numbers written, for every process it started
to have ended (`nothing_left`); a child a command left is never signalled and is waited for until it ends by itself.
No model is called and nothing is sent."""
import os
import shlex
import sys
import threading
import time
import unittest
from unittest.mock import patch

from engine_kind import ScriptedKind, raises, until
from src.engine import reaper
from src.engine import records as rec
from src.agent_folders import SECRET as FOLDER_SECRET
from src.settings_registry import COMMAND_SECONDS, COMMAND_SECONDS_MAX
from src.tools import contain
from src.tools import executor as executors
from src.tools import os_shell, policy, portal, runner, running
from src.tools.types import READ, WAITING, Risk, Tool, ToolContext, only_waited
from host_kit import MemoryKeys
from test_os_shell import BY_RULE, CONTAINED, EVERY, ShellCase, shell
from test_agent_subagents import FOLDER_ON, FolderCase, spawn, wait
from test_chat_run import answering, done, piece
from test_portal import PortalCase
from test_runner import SCRIPT, ended
from test_tool_executor import call, ours

WAIT = 20.0
# A command that ends by itself within eight seconds.
LOOP = 'for i in $(seq 80); do sleep 0.1; done'
# One that ignores SIGTERM and ends by itself within eight seconds.
DEAF = f"trap '' TERM; {LOOP}"


ASKS = call('kit_execute', {'argv': ['x']})  # a call asked about: the stretch ends to ask


def command(handle, action, **more):
    return call('command', {'handle': handle, 'action': action, **more})


def gate(name: str) -> str:
    """A shell line that waits for the file `name` in its folder, for at most ten seconds."""
    return f'for i in $(seq 100); do [ -e {name} ] && break; sleep 0.1; done'


class KeptCase(ShellCase):
    """`ShellCase` with `command` on, the commands contained by the faked form, a time limit of one second, and the
    run's end telling the executor (as the real kinds' `released` does)."""

    def setUp(self):
        super().setUp()
        self.mode(CONTAINED)
        faked = self.faked()
        faked.start()
        self.addCleanup(faked.stop)
        self.db.settings.set(COMMAND_SECONDS, 1)
        self.db.settings.set(COMMAND_SECONDS_MAX, 15)  # every command kept ends by then whatever a test does
        told = patch.object(ScriptedKind, 'released', lambda kind, task_id: executors.released(task_id))
        told.start()
        self.addCleanup(told.stop)
        self.pidfiles: list = []
        self.addCleanup(self.nothing_left)

    def tools(self):
        return self.runtime.context.tools.tool_set(['shell', 'command', 'read', 'kit_execute'])

    def numbered(self, name: str, body: str) -> str:
        """`body` as a command that writes its own number to `name` first."""
        self.pidfiles.append(os.path.join(self.work, name))
        return f'echo $$ > {name}; {body}'

    def number(self, name: str) -> int:
        path = os.path.join(self.work, name)
        return int(until(lambda: os.path.exists(path) and open(path).read().strip(), WAIT, f'{name} was not written'))

    def nothing_left(self):
        pids = [int(open(path).read()) for path in self.pidfiles if os.path.exists(path) and open(path).read().strip()]
        deadline = time.monotonic() + WAIT
        while time.monotonic() < deadline and not all(ended(pid) for pid in pids):
            time.sleep(0.05)
        self.assertEqual([pid for pid in pids if not ended(pid)], [], 'Processes left running')

    def touch(self, name: str):
        def action(context):
            open(os.path.join(self.work, name), 'w').close()
        return action

    def stretch(self, *actions, record=None, state=rec.COMPLETED):
        """One stretch of the given rounds and actions; the run's id."""
        return self.run_script([list(actions)], record or self.record(), state=state)

    def script_of(self, name: str, body: str) -> str:
        """A script `name`.sh in the folder that writes its number to `name`.pid and runs `body`, allowed by a prefix
        rule: the command line that runs it."""
        self.pidfiles.append(os.path.join(self.work, f'{name}.pid'))
        self.script(f'{name}.sh', f'#!/bin/sh\necho $$ > {name}.pid\n{body}\n')
        self.db.rules.add('command', 'allow', prefix=[f'./{name}.sh'])
        return f'./{name}.sh'

    def made(self, task_id) -> int:
        """The calls counted toward Maximum tool calls, from the run's log."""
        return self.executor._fold(self.db.runs.read_events(task_id)).made


class HandedBackTests(KeptCase):
    def test_a_command_still_running_at_its_limit_is_handed_back_waited_for_and_ends_by_itself(self):
        line = self.numbered('one.pid', f'echo first; {gate("go")}; echo second')
        task_id = self.stretch(self.calling([shell(line)]), self.touch('go'),
                               self.calling([command('c1', 'wait', seconds=WAIT)]),
                               self.calling([command('c1', 'read')]))
        (handed,), (waited,), (gone,) = self.settled
        self.assertEqual(handed.ending, 'ok', handed.content)
        self.assertTrue(handed.content.startswith('It is still running after '), handed.content)
        self.assertIn('is kept as c1: the command tool waits for it, reads what it writes or stops it.',
                      handed.content)
        self.assertIn('at the latest 15 seconds after its start', handed.content)
        self.assertIn('first', handed.content)
        facts = handed.metadata['facts']
        self.assertEqual((facts['running'], facts['handle'], facts['contained'], facts['timedOut'], facts['exitCode']),
                         (True, 'c1', True, False, None))
        self.assertIsNone(handed.metadata.get('artifact'))
        # Waited for: how it ended, as a command's result; then the handle is gone.
        self.assertEqual(waited.ending, 'ok', waited.content)
        self.assertTrue(waited.content.startswith('Exit code 0.'), waited.content)
        self.assertIn('second', waited.content)
        self.assertEqual((waited.metadata['facts']['handle'], waited.metadata['facts']['running']), ('c1', False))
        self.assertFalse(only_waited(waited.metadata))
        self.assertEqual(gone.ending, 'error')
        self.assertIn(running.GONE.format(handle='c1'), gone.content)
        self.assertEqual(self.made(task_id), 3)
        self.assertTrue(ended(self.number('one.pid')))

    def test_read_gives_only_what_is_new_and_a_wait_that_only_waited_is_marked_and_not_counted(self):
        line = self.numbered('two.pid', f'echo first; {gate("go")}; echo second; {gate("end")}; echo third')
        seen: list = []

        def counted(context):
            seen.append(self.executor._read(context).made)
        task_id = self.stretch(self.calling([shell(line)]), self.calling([command('c1', 'read')]), self.touch('go'),
                               self.calling([command('c1', 'wait', seconds=1)]), counted,
                               self.calling([command('c1', 'read')]), self.touch('end'),
                               self.calling([command('c1', 'wait', seconds=WAIT)]))
        (_handed,), (nothing,), (waited,), (again,), (last,) = self.settled
        self.assertEqual(nothing.ending, 'ok')
        self.assertIn('It wrote nothing since it was last looked at.', nothing.content)
        self.assertIn('c1 is still running', waited.content)
        self.assertIn('second', waited.content)
        self.assertNotIn('first', waited.content)
        self.assertTrue(waited.metadata['facts'][WAITING])
        self.assertTrue(only_waited(waited.metadata))
        self.assertIn('It wrote nothing since it was last looked at.', again.content)
        self.assertFalse(again.metadata['facts'].get(WAITING))
        self.assertIn('third', last.content)
        # The whole is kept with the call that reported the ending, its tail given.
        self.assertEqual(last.metadata['artifact'], 'text#1')
        # shell, two reads and the last wait; the wait that only waited is not counted.
        self.assertEqual((seen, self.made(task_id)), ([2], 4))

    def test_input_is_sent_read_and_closed_and_a_command_without_stdin_is_refused(self):
        line = self.numbered('three.pid', 'read line; echo "got $line"; read more; echo "then [$more]"')
        self.stretch(self.calling([shell(line, stdin=True)]),
                     self.calling([command('c1', 'send', input='hello\n')]),
                     self.calling([command('c1', 'wait', seconds=2)]),
                     self.calling([command('c1', 'send', close=True)]),
                     self.calling([command('c1', 'wait', seconds=WAIT)]),
                     self.calling([shell(self.numbered('four.pid', LOOP))]),
                     self.calling([command('c2', 'send', input='x\n')]),
                     self.calling([command('c2', 'stop')]))
        (handed,), (sent,), (waited,), (closed,), (ended_,), (other,), (refused,), (stopped,) = self.settled
        self.assertIn('sends it input or stops it', handed.content)
        self.assertEqual((sent.ending, sent.content), ('ok', 'Sent 6 bytes to c1. read or wait gives what it writes.'))
        self.assertEqual(sent.metadata.get('allowedBy'), 'contained')  # decided as a contained command there
        self.assertIn('got hello', waited.content)
        self.assertEqual(closed.ending, 'ok', closed.content)
        self.assertIn('its input is now closed', closed.content)
        self.assertEqual(ended_.ending, 'ok', ended_.content)
        self.assertIn('then []', ended_.content)
        self.assertEqual(other.metadata['facts']['handle'], 'c2')
        self.assertEqual(refused.ending, 'error')
        self.assertIn('c2 was not started with stdin, so it cannot be sent input', refused.content)
        self.assertEqual((stopped.ending, stopped.metadata.get('code')), ('error', 'cancelled'))
        self.assertIn('It was stopped before it finished (it ended on SIGTERM).', stopped.content)
        self.assertTrue(stopped.metadata['facts']['cancelled'])

    def test_a_stop_ends_it_by_its_number_and_names_a_child_it_left_which_is_not_signalled(self):
        child_file = os.path.join(self.work, 'child.pid')
        line = shlex.join(['exec', sys.executable, SCRIPT, os.path.join(self.work, 'parent.pid'), 'parent', '8',
                           child_file])
        self.pidfiles += [os.path.join(self.work, 'parent.pid'), child_file]
        self.stretch(self.calling([shell(line)]), self.calling([command('c1', 'stop')]))
        (handed,), (stopped,) = self.settled
        self.assertIn('started', handed.content)
        child = self.number('child.pid')
        self.assertEqual((stopped.ending, stopped.metadata.get('code')), ('error', 'cancelled'))
        self.assertIn('(it ended on SIGTERM)', stopped.content)
        self.assertEqual(stopped.metadata['facts']['left'], [child])
        self.assertIn(f'Processes it started were still running as it ended ({child}); they may stay', stopped.content)
        self.assertFalse(ended(child))  # never signalled: it ends by itself (`nothing_left` waits for it)

    def test_it_is_ended_at_its_longest_life_with_nobody_waiting(self):
        self.db.settings.set(COMMAND_SECONDS_MAX, 2)
        self.stretch(self.calling([shell(self.numbered('five.pid', LOOP))]),
                     lambda context: until(lambda: ended(self.number('five.pid')), WAIT, 'It was not ended') and None,
                     self.calling([command('c1', 'wait')]))
        (handed,), (reported,) = self.settled
        self.assertIn('at the latest 2 seconds after its start', handed.content)
        self.assertEqual((reported.ending, reported.metadata.get('code')), ('error', 'timed_out'))
        self.assertIn('It was stopped at the longest a command may run, 2 seconds after its start', reported.content)

    def test_its_folder_is_free_once_handed_back(self):
        self.stretch(self.calling([shell(self.numbered('six.pid', LOOP))]), self.calling([shell('echo two')]),
                     self.calling([command('c1', 'stop')]))
        (first,), (second,), (_stopped,) = self.settled
        self.assertTrue(first.metadata['facts']['running'])
        self.assertEqual(second.ending, 'ok', second.content)
        self.assertIn('two', second.content)
        self.assertLess(second.metadata['facts']['seconds'], 1.0)

    def test_the_fifth_at_its_limit_is_ended_as_before_and_says_which_run(self):
        # Each waits on a file the test never makes, for at most ten seconds: running for as long as the run.
        lines = [shell(self.numbered(f'many-{index}.pid', gate('never'))) for index in range(5)]
        self.stretch(*(self.calling([line]) for line in lines))
        handles = [one.metadata['facts'].get('handle') for (one,) in self.settled]
        self.assertEqual(handles, ['c1', 'c2', 'c3', 'c4', None])
        fifth, = self.settled[-1]
        self.assertEqual((fifth.ending, fifth.metadata.get('code')), ('error', 'timed_out'))
        self.assertIn('It was not kept running: this run already keeps 4 commands running (c1, c2, c3, c4), the '
                      'most at once.', fifth.content)
        # The run completed: the four kept are ended with it (`nothing_left`).

    def test_outside_such_a_run_a_command_is_ended_at_its_limit_and_stdin_is_refused(self):
        # A typed call's run has the one tool it names (`tool_run`), so no `command`.
        no_command = self.runtime.context.tools.tool_set(['shell', 'read'])
        with patch.object(KeptCase, 'tools', lambda case: no_command):
            typed = self.typed('sleep 3')
            self.assertEqual((typed.ending, typed.metadata.get('code')), ('error', 'timed_out'))
            self.assertIn('stopped at its time limit of 1 seconds', typed.content)
            ran, = self.ran(shell('sleep 3'))
            refused, = self.ran(shell('cat', stdin=True))
        self.assertEqual((ran.ending, ran.metadata.get('code')), ('error', 'timed_out'))
        self.assertEqual(refused.ending, 'error')
        self.assertIn('stdin keeps a command\'s input open for the command tool, which this run does not have',
                      refused.content)


class MoreTests(KeptCase):
    """A start that fails, input never ruled, the card's words for long input, a send that blocks, a read past what
    is held, a folder's secret, the look at the repositories as it ends, the git tool and a stopped call."""

    def test_a_start_that_fails_in_any_way_returns_frees_the_folder_and_keeps_nothing(self):
        real_spawn, failed = reaper.spawn, []

        def spawn(args, **options):
            if not failed:
                failed.append(args)
                raise RuntimeError('odd')
            return real_spawn(args, **options)
        with patch.object(reaper, 'spawn', side_effect=spawn):
            self.stretch(self.calling([shell('echo one')]), self.calling([shell('echo two')]),
                         self.calling([command('c1', 'read')]))
        (refused,), (second,), (gone,) = self.settled
        self.assertEqual((refused.ending, refused.metadata.get('code')), ('error', runner.UNSTARTED))
        self.assertIn('The command could not be started: odd', refused.content)
        self.assertEqual(second.ending, 'ok', second.content)
        self.assertIn('two', second.content)
        self.assertIn(running.GONE.format(handle='c1'), gone.content)

    def test_input_is_asked_every_time_where_the_network_is_on_and_no_rule_covers_or_is_written(self):
        self.network(True)
        line = self.script_of('netted', 'exec cat')  # its rule lets the command run; it covers no input
        before = self.rule_rows()
        long = 'a' * 500
        task_id = self.run_script([[self.calling([shell(line, stdin=True)]),
                                    self.calling([command('c1', 'send', input=long)])],
                                   [self.resuming(), self.calling([command('c1', 'stop')])]],
                                  self.record(), state=rec.AUTH_REQUIRED)
        handed, = self.settled[0]
        self.assertEqual(handed.metadata['facts']['running'], True, handed.content)
        question, = self.asked(task_id)
        facts = ours(question)
        self.assertEqual([option['optionId'] for option in facts['options']], EVERY)
        self.assertEqual((facts['contained'], facts['network'], facts.get('askEvery')), (True, True, True))
        notes = [note['text'] for note in facts['notes']]
        self.assertIn('Input (500 bytes in all, its beginning shown): ' + 'a' * os_shell.INPUT_SHOWN + '…', notes)
        self.respond(task_id, 'allow_once')
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual(self.rule_rows(), before)
        results = [content for _id, content, _ours in self.results(task_id)]
        self.assertTrue(results[1].startswith('Sent 500 bytes to c1.'), results)

    def test_a_send_it_does_not_read_is_given_up_and_input_over_the_bound_is_refused(self):
        line = self.numbered('deaf.pid', gate('never'))  # it never reads its input
        with patch.object(runner, 'SEND_SECONDS', 0.5):
            self.stretch(self.calling([shell(line, stdin=True)]),
                         self.calling([command('c1', 'send', input='a' * 60000)]),
                         self.calling([command('c1', 'send', input='b' * 60000)]),
                         self.calling([command('c1', 'send', input='c' * (runner.INPUT_BYTES + 1))]),
                         self.calling([command('c1', 'stop')]))
        (_handed,), (first,), (blocked,), (over,), (_stopped,) = self.settled
        self.assertEqual(first.ending, 'ok', first.content)
        self.assertEqual(blocked.ending, 'error')
        self.assertRegex(blocked.content, r'^c1 did not read its input: \d+ of 60000 bytes were written in 0\.5 seconds, '
                                          r'and the rest was not sent\.$')
        self.assertLess(blocked.metadata['facts']['sent'], 60000)
        self.assertEqual(over.ending, 'error')
        self.assertIn(f'The input is longer than {runner.INPUT_BYTES} bytes', over.content)

    def test_a_read_after_more_than_is_held_says_how_much_was_left_out_and_secrets_are_hidden(self):
        value = 'made-up-value-5521'
        self.keys = self.runtime.context.storage.credentials = MemoryKeys()
        self.db.folders.update(self.folder_id, {'environment': {'TOKEN': FOLDER_SECRET}})
        self.keys.folder_secrets[(str(self.folder_id), 'TOKEN')] = value
        line = self.numbered('lots.pid', f'echo "a$TOKEN"; {gate("go")}; echo "b$TOKEN"; seq 1 30000; '
                                         f'echo "c$TOKEN"; touch said; {gate("end")}; echo "d$TOKEN"')

        def written(context):
            until(lambda: os.path.exists(os.path.join(self.work, 'said')), WAIT, 'It did not write')
        self.stretch(self.calling([shell(line)]), self.touch('go'), written,
                     self.calling([command('c1', 'read')]), self.touch('end'),
                     self.calling([command('c1', 'wait', seconds=WAIT)]))
        (handed,), (read,), (last,) = self.settled
        self.assertIn('a[hidden]', handed.content)
        self.assertRegex(read.content, r'What it wrote since it was last looked at \(\d+ bytes, of which the first \d+ '
                                       r'are left out here\):')
        self.assertIn('c[hidden]', read.content)
        self.assertIn('d[hidden]', last.content)
        for one in (handed, read, last):
            self.assertNotIn(value, one.content)

    def test_what_a_kept_command_changes_in_a_repository_is_found_once_as_it_is_handed_back_and_as_it_ends(self):
        os.makedirs(os.path.join(self.work, '.git'))
        line = self.numbered('git.pid', f'touch .git/odd1; echo first; {gate("go")}; touch .git/odd2; echo done')
        self.stretch(self.calling([shell(line)]), self.touch('go'),
                     self.calling([command('c1', 'wait', seconds=WAIT)]))
        (handed,), (waited,) = self.settled
        self.assertIn('odd1', handed.content)
        self.assertNotIn('odd2', handed.content)
        self.assertIn('odd2', waited.content)
        self.assertNotIn('odd1', waited.content)  # the look as it ends starts from the look as it was handed back

    def test_the_git_tool_in_a_run_with_command_is_never_kept(self):
        import subprocess
        subprocess.run(['git', 'init', '-q', self.work], check=True, timeout=30, capture_output=True)
        self.engine.update_folder({'id': str(self.folder_id), 'repositories': 'rescan'})
        del self.ran_with[:]
        with patch.object(KeptCase, 'tools', lambda case: case.runtime.context.tools.tool_set(['git', 'command'])):
            self.stretch(self.calling([call('git', {'operation': 'status'})]))
        self.assertTrue(self.ran_with, [one.content for (one,) in self.settled])
        self.assertTrue(all(given.get('keep') is None for given, _made in self.ran_with), self.ran_with)

    def test_a_wait_or_stop_whose_call_was_stopped_leaves_the_ending_to_the_next_call(self):
        holder = running.Holder()
        commands = holder.commands('run', None, lambda: 0)
        reports: list = []
        ran = runner.run(self.numbered('cut.pid', f'{gate("go")}; echo one'), self.work, seconds=0.3, life=WAIT,
                         keep=lambda one: commands.keep(one, command='x', folder=self.work, where='here',
                                                        risk=Risk(READ), report=lambda made: (reports.append(made),
                                                                                           made)[1]))
        self.assertTrue(ran.running)
        kept = commands.find(ran.handle)
        self.touch('go')(None)
        self.assertTrue(kept.running.done.wait(WAIT))
        cancel = type('Cancel', (), {'is_cancelled': lambda self: True})()
        ctx = ToolContext(settings={}, commands=commands)
        tool = os_shell.Command()
        for action in ('wait', 'stop'):
            cut = tool.run({'handle': ran.handle, 'action': action}, ctx, cancel)
            self.assertEqual(cut.code, 'cancelled', action)
        self.assertEqual(reports, [])
        self.assertIs(commands.find(ran.handle), kept)  # still held: the next call reports it
        reported = tool.run({'handle': ran.handle, 'action': 'read'}, ctx, None)
        self.assertEqual(len(reports), 1, reported)

    def test_a_command_kept_as_its_call_is_stopped_is_asked_to_end(self):
        holder = running.Holder()
        commands = holder.commands('run', None, lambda: 0)

        class Cancel:
            stopped = False

            def is_cancelled(self):
                return self.stopped
        cancel = Cancel()

        def keep(one):
            cancel.stopped = True  # the call is stopped as it is kept
            return commands.keep(one, command='x', folder=self.work, where='here', risk=None, report=lambda made: made)
        ran = runner.run(self.numbered('kept-cut.pid', LOOP), self.work, seconds=0.5, life=WAIT, cancel=cancel,
                         keep=keep)
        self.assertTrue(ran.running)
        kept = commands.find(ran.handle)
        self.assertTrue(kept.running.done.wait(WAIT))
        self.assertEqual(kept.running.why, 'its call was stopped')
        self.assertTrue(runner.ended(kept.running, 'x', self.work, 'here', 0.0, None).cancelled)


class RunEndTests(KeptCase):
    def test_the_run_completed_failed_and_stopped_ends_its_commands_and_released_does_not_block(self):
        for name, then, state in (('done.pid', None, rec.COMPLETED), ('failed.pid', raises(RuntimeError('broke')),
                                                                       rec.FAILED)):
            with self.subTest(state=state):
                actions = [self.calling([shell(self.numbered(name, LOOP))])] + ([then] if then else [])
                self.stretch(*actions, state=state)
                until(lambda: ended(self.number(name)), 5.0, f'The command of a run {state} was not ended')
        # Stopped while it waits for an answer: kept while it waits, ended once stopped.
        task_id = self.stretch(self.calling([shell(self.numbered('stopped.pid', f'{gate("go")}; touch seen; {LOOP}'))]),
                               self.calling([ASKS]), state=rec.AUTH_REQUIRED)
        self.touch('go')(None)
        until(lambda: os.path.exists(os.path.join(self.work, 'seen')), WAIT, 'It did not run on after the stretch')
        self.engine.cancel_task({'id': task_id})
        self.reach(task_id, rec.CANCELED)
        until(lambda: ended(self.number('stopped.pid')), 5.0, 'The command of a stopped run was not ended')
        # `released` asks and returns: the command ends on its own thread.
        holder = running.Holder()
        commands = holder.commands('run', None, lambda: 0)
        name = os.path.join(self.work, 'release.pid')
        self.pidfiles.append(name)
        ran = runner.run(f'echo $$ > {name}; {LOOP}', self.work, seconds=0.3, life=WAIT, keep=lambda one: commands.keep(
            one, command='loop', folder=self.work, where='here', risk=None, report=lambda made: made))
        self.assertTrue(ran.running)
        began = time.monotonic()
        self.assertEqual(holder.release('run'), 1)
        self.assertLess(time.monotonic() - began, 0.2)
        until(lambda: ended(self.number('release.pid')), 5.0, 'The released command was not ended')

    def test_a_run_waiting_for_an_answer_keeps_them_and_the_next_stretch_waits_by_its_handle(self):
        line = self.numbered('kept.pid', f'echo first; {gate("go")}; echo after')
        task_id = self.run_script([[self.calling([shell(line)]), self.calling([ASKS])],
                                   [self.resuming(), self.touch('go'),
                                    self.calling([command('c1', 'wait', seconds=WAIT)])]],
                                  self.record(), state=rec.AUTH_REQUIRED)
        self.respond(task_id, 'reject_once')
        self.reach(task_id, rec.COMPLETED)
        waited, = self.settled[-1]
        self.assertEqual(waited.ending, 'ok', waited.content)
        self.assertIn('after', waited.content)  # written once let go in the next stretch: it ran on through the wait

    def test_input_where_not_contained_is_asked_every_time(self):
        self.mode(BY_RULE)
        line = self.script_of('asked', 'exec cat')  # it ends when its input is closed
        task_id = self.run_script([[self.calling([shell(line, stdin=True)]),
                                    self.calling([command('c1', 'send', input='one\n')])],
                                   [self.resuming(), self.calling([command('c1', 'send', input='two\n')])],
                                   [self.resuming(), self.calling([command('c1', 'stop')])]],
                                  self.record(), state=rec.AUTH_REQUIRED)
        question, = self.asked(task_id)
        self.assertEqual([option['optionId'] for option in ours(question)['options']], EVERY)
        facts = ours(question)
        self.assertEqual((facts['command'], facts['contained'], facts.get('askEvery')), (line, False, True))
        notes = [note['text'] for note in facts['notes']]
        self.assertIn('Input: one\n', notes)
        self.assertTrue(any('not contained' in text for text in notes), notes)
        self.respond(task_id, 'allow_once')
        self.reach(task_id, rec.AUTH_REQUIRED)
        again, = self.asked(task_id)  # the answer before covers no other input
        self.assertEqual([option['optionId'] for option in ours(again)['options']], EVERY)
        self.respond(task_id, 'reject_once')
        self.reach(task_id, rec.COMPLETED)
        results = [content for _id, content, _ours in self.results(task_id)]
        self.assertTrue(results[1].startswith('Sent 4 bytes to c1.'), results)
        self.assertEqual(self.settled[-1][0].metadata.get('code'), 'cancelled')

    def test_handles_go_on_after_a_new_daemon_over_the_same_store(self):
        first = running._holder
        task_id = self.run_script([[self.calling([shell(self.numbered('old.pid', LOOP))]),
                                    self.calling([ASKS])],
                                   [self.resuming(), self.calling([command('c1', 'read')]),
                                    self.calling([shell(self.numbered('new.pid', LOOP))]),
                                    self.calling([command('c2', 'stop')])]],
                                  self.record(), state=rec.AUTH_REQUIRED)
        fresh = patch.object(running, '_holder', running.Holder())  # as a new daemon has: nothing held
        fresh.start()
        self.addCleanup(fresh.stop)
        first.release(task_id)  # the old daemon's command ends with it
        self.respond(task_id, 'reject_once')
        self.reach(task_id, rec.COMPLETED)
        (gone,), (new,), (_stopped,) = self.settled[-3:]
        self.assertEqual(gone.ending, 'error')
        self.assertIn(running.GONE.format(handle='c1'), gone.content)
        self.assertEqual(new.metadata['facts']['handle'], 'c2')


class AgentsTests(FolderCase):
    """Sub-agents of a New Agent's run in one folder, contained by a faked form: an agent's commands are its own, and
    ended when it ends."""

    def setUp(self):
        super().setUp()
        self.runtime.engine.containment = CONTAINED
        faked = patch.object(contain, 'prepared', lambda made, **_given: (
            runner.Form(('/bin/sh', '-c'), contain.NO_NETWORK), contain.Scan()))
        faked.start()
        self.addCleanup(faked.stop)
        self.db.settings.set(COMMAND_SECONDS, 1)
        self.db.settings.set(COMMAND_SECONDS_MAX, 15)
        self.pidfiles = [os.path.join(self.work, name) for name in ('parent.pid', 'child.pid')]
        self.addCleanup(KeptCase.nothing_left, self)

    def number(self, name):
        return KeptCase.number(self, name)

    def test_an_agent_s_end_ends_its_commands_not_another_s_and_it_cannot_reach_another_s(self):
        self.child('Task A.', answering(piece(calls=[shell(f'echo $$ > child.pid; {LOOP}')]), done()),
                   answering(piece(calls=[command('c1', 'read')]), done()),
                   answering(piece('A is done.'), done()))
        task = self.go([piece(calls=[shell(f'echo $$ > parent.pid; {LOOP}')]), done()],
                       [piece(calls=[spawn('Task A.', name='a')]), done()],
                       [piece(calls=[wait('a', seconds=30)]), done()],
                       [piece(calls=[command('c2', 'read'), command('c1', 'read')]), done()],
                       [piece(calls=[command('c1', 'stop')]), done()],
                       [piece('Done.'), done()], tools=[*FOLDER_ON, 'shell', 'command'])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        child_id = self.child_id(task['id'], 'a')
        (_shell, handed, kept), (_read, refused, words) = self.child_results(task['id'], child_id)
        self.assertEqual(handed, 'ok', kept)
        self.assertIn('is kept as c2', kept)
        self.assertEqual((refused, words), ('error', "c1 is another agent's command."))
        ours_of = [(self.ours(event).get('ending'), event['content']) for event in self.stored_of(task['id'],
                                                                                               'TOOL_CALL_RESULT')
                   if event.get('subagentRunId') is None]
        gone, own = ours_of[-3], ours_of[-2]
        self.assertEqual(gone, ('error', running.GONE.format(handle='c2')))  # ended with its agent
        self.assertIn('c1 is still running', own[1])
        # Asked to end and not waited for (`end_agent`): it ends a moment later, on its own watching thread, well before
        # its loop's eight seconds are over. Looked at once, it now and then had not yet (CI, 2026-12-28).
        child = self.number('child.pid')
        until(lambda: ended(child), 3, 'The command of the agent that ended was not ended')


class PortalKeptTests(PortalCase):
    """In the Flatpak's sandbox, against `test_portal`'s fake connection (nothing is started there, nothing
    signalled): a command kept past its limit is given a pipe as its input, takes what is sent, and ends by itself
    once it is closed."""

    def test_a_kept_command_in_the_flatpak_s_sandbox_reads_what_is_sent_and_ends_once_it_is_closed(self):
        given: list = []

        def echoing(bus, pid, fds):
            given.append(os.readlink(f'/proc/self/fd/{fds[0]}'))
            bus.say('SpawnStarted', pid, 7)

            def answer():
                with open(fds[0], 'rb', buffering=0) as stream:
                    data = stream.read()  # until its input is closed
                os.write(fds[1], b'got ' + data)
                os.close(fds[1])
                os.close(fds[2])
                bus.say('SpawnExited', pid, 0)
            threading.Thread(target=answer, daemon=True).start()
        made = self.portal(echoing)
        holder = running.Holder()
        commands = holder.commands('run', None, lambda: 0)
        ran = self.run_command(made, 'cat', seconds=0.3, life=WAIT, stdin=True, keep=lambda one: commands.keep(
            one, command='cat', folder=self.work, where='here', risk=None, report=lambda made: made))
        self.assertEqual((ran.running, ran.handle), (True, 'c1'))
        self.assertTrue(given[0].startswith('pipe:'), given)
        kept = commands.find('c1')
        self.assertEqual(kept.running.send(b'hello', True), (5, ''))
        self.assertTrue(kept.running.done.wait(WAIT))
        reported = runner.ended(kept.running, 'cat', self.work, 'here', 0.0, None)
        self.assertEqual((reported.code, reported.tail, reported.cancelled), (0, 'got hello', False))
        self.assertEqual((self.kills, self.bus.signals), ([], []))

    def test_one_given_up_before_it_said_it_started_is_never_kept_whatever_its_limit(self):
        from test_portal import until_signalled, writes
        _started, signalled = until_signalled()
        made = self.portal(writes('bwrap: slow\n', status=None, start=False), signalled)
        holder = running.Holder()
        commands = holder.commands('run', None, lambda: 0)
        with patch.object(portal, 'START_SECONDS', 1.0), patch.object(portal, 'KILL_SECONDS', 0.5), \
                self.assertRaises(runner.NotRun) as given_up:
            self.run_command(made, seconds=0.3, life=WAIT, keep=lambda one: commands.keep(
                one, command='x', folder=self.work, where='here', risk=None, report=lambda made: made))
        self.assertEqual(given_up.exception.reason, runner.UNSTARTED)
        self.assertIn('did not say the command had started within 1 seconds', str(given_up.exception))
        self.assertEqual(holder.runs.get('run'), None)
        with self.assertRaises(LookupError):
            commands.find('c1')


class HolderTests(unittest.TestCase):
    """The holder alone, with stand-ins for the runner's commands."""

    class Running:
        def __init__(self):
            self.done = threading.Event()
            self.stopped = ''
            self.output = runner._Output()

        def ask_stop(self, why=''):
            self.stopped = self.stopped or why
            self.done.set()

        def then(self, hook):
            self.hook = hook

        def end(self):
            self.done.set()
            self.hook()

    def keep(self, holder, owner, run='run'):
        commands = holder.commands(run, owner, lambda: 0)
        one = self.Running()
        return commands.keep(one, command='x', folder='/', where='here', risk=None, report=lambda ran: ran), one

    def test_another_agent_s_handle_is_refused_and_an_agent_s_end_ends_its_own_alone(self):
        holder = running.Holder()
        mine, parent = self.keep(holder, None)
        theirs, child = self.keep(holder, 'child-1')
        self.assertEqual((mine, theirs), ('c1', 'c2'))
        with self.assertRaises(LookupError) as refused:
            holder.commands('run', None, lambda: 0).find('c2')
        self.assertEqual(str(refused.exception), 'c2 is another agent\'s command.')
        with self.assertRaises(LookupError):
            holder.commands('run', 'child-2', lambda: 0).find('c1')
        self.assertEqual(holder.end_agent('run', 'child-1'), 1)
        self.assertEqual((child.stopped, parent.stopped), ('its agent ended', ''))
        with self.assertRaises(LookupError) as gone:
            holder.commands('run', 'child-1', lambda: 0).find('c2')
        self.assertEqual(str(gone.exception), running.GONE.format(handle='c2'))
        self.assertEqual(holder.end_all(1.0), 1)
        self.assertEqual(parent.stopped, 'Tureen\'s daemon is closing')

    def test_at_most_four_endings_nobody_asked_for_are_held_and_released_runs_are_bounded(self):
        holder = running.Holder()
        for index in range(6):
            _handle, one = self.keep(holder, None)
            one.end()
        commands = holder.commands('run', None, lambda: 0)
        for handle in ('c1', 'c2'):
            with self.assertRaises(LookupError) as gone:
                commands.find(handle)
            self.assertEqual(str(gone.exception), running.GONE.format(handle=handle))
        self.assertEqual([commands.find(handle).handle for handle in ('c3', 'c4', 'c5', 'c6')],
                         ['c3', 'c4', 'c5', 'c6'])
        with patch.object(running, 'MOST_RELEASED', 3):
            for index in range(5):
                holder.release(f'run-{index}')
        self.assertEqual(list(holder.ended), ['run-2', 'run-3', 'run-4'])

    def test_a_run_that_may_keep_sixteen_holds_sixteen_endings(self):
        holder = running.Holder()
        commands = holder.commands('run', None, lambda: 0, 16)
        kept = [self.Running() for _ in range(17)]
        handles = []
        for one in kept[:16]:
            handles.append(commands.keep(one, command='x', folder='/', where='here', risk=None, report=str))
        for one in kept[:16]:
            one.end()
        self.assertEqual([commands.find(handle).handle for handle in handles], handles)
        commands.keep(kept[16], command='x', folder='/', where='here', risk=None, report=str)
        kept[16].end()  # a seventeenth drops the oldest
        with self.assertRaises(LookupError):
            commands.find('c1')
        self.assertEqual(commands.find('c2').handle, 'c2')

    def test_the_close_waits_for_one_asked_to_end_before_and_keeps_nothing_after(self):
        import tempfile
        with tempfile.TemporaryDirectory(prefix='tureen-closing-') as work:
            for ask in ('release', 'end_agent'):
                with self.subTest(ask=ask):
                    holder = running.Holder()
                    commands = holder.commands('run', 'agent-1', lambda: 0)
                    name = os.path.join(work, f'{ask}.pid')
                    ran = runner.run(f'echo $$ > {name}; {DEAF}', work, seconds=0.3, life=WAIT,
                                     keep=lambda one: commands.keep(one, command='deaf', folder=work, where='here',
                                                                    risk=None, report=lambda made: made))
                    self.assertTrue(ran.running)
                    kept = commands.find('c1')
                    pid = int(open(name).read())
                    if ask == 'release':
                        holder.release('run')
                    else:
                        holder.end_agent('run', 'agent-1')
                    self.assertEqual(holder.end_all(), 1)
                    self.assertTrue(ended(pid), 'The close returned before it was ended')
                    self.assertTrue(kept.running.done.is_set())
                    words = runner.ended(kept.running, 'deaf', work, 'here', 0.0, None).words()
                    self.assertIn('(it did not end on SIGTERM and was killed)', words)
                    with self.assertRaises(runner.Unkept) as closing:
                        holder.commands('other', None, lambda: 0).keep(
                            self.Running(), command='x', folder='/', where='here', risk=None, report=lambda made: made)
                    self.assertEqual(str(closing.exception), running.CLOSING)

    def test_numbers_start_after_the_log_s_and_none_is_kept_once_its_run_ended(self):
        holder = running.Holder()
        commands = holder.commands('run', None, lambda: 7)
        self.assertEqual(commands.keep(self.Running(), command='x', folder='/', where='here', risk=None,
                                       report=lambda ran: ran), 'c8')
        self.assertEqual(running.number('c8'), 8)
        self.assertIsNone(running.number('c0'))
        holder.release('run')
        with self.assertRaises(runner.Unkept):
            commands.keep(self.Running(), command='x', folder='/', where='here', risk=None, report=lambda ran: ran)


class PolicyTests(unittest.TestCase):
    """`wait`, `read` and `stop` are never asked about, whatever the profile and the asking; a switched-off tool, a
    deny rule and Maximum tool calls still refuse them."""

    def check(self, **given):
        facts = dict(tool=os_shell.Command(), risk=Risk(READ, unasked=True), arguments={'handle': 'c1',
                                                                                         'action': 'wait'},
                     kind='agent', profile='tab', settings={'approval.read': 'always', policy.MAX_TOOL_CALLS: 5},
                     can_ask=True)
        facts.update(given)
        return policy.check(policy.Call(**facts))

    def test_never_asked_but_refused_or_limited_as_any_call(self):
        for profile in ('tab', 'cli', 'mcp', 'agent'):
            with self.subTest(profile=profile):
                self.assertEqual(self.check(profile=profile), policy.Allow(policy.BY_RUNNING))
        self.assertEqual(self.check(switched_off=True).code, policy.SWITCHED_OFF)
        self.assertEqual(self.check(rules=[{'id': 3, 'effect': 'deny'}]).code, policy.DENY)
        self.assertIsInstance(self.check(tool_calls=5), policy.Limit)
        with self.assertRaises(ValueError):
            Risk('execute', command='ls', unasked=True)

    def test_the_tool_is_listed_beside_shell(self):
        tool = os_shell.Command()
        self.assertIsInstance(tool, Tool)
        self.assertEqual([one.name for one in os_shell.shell_tools()], ['shell', 'command'])
        self.assertEqual(tool.risk({'handle': 'c1', 'action': 'read'}, None), Risk(READ, unasked=True))


class ContainedThreadTests(unittest.TestCase):
    """Where bubblewrap starts (`test_contain_real`'s check): a contained command kept past its call outlives the
    thread that made the call, since the runner starts it on a thread of its own (`--die-with-parent`)."""

    def test_a_contained_command_handed_back_runs_on_after_the_call_s_thread_has_ended(self):
        from test_contain_real import TEMPORARY, _why_not
        from src.tools import contain, paths
        why = _why_not()
        if why:
            self.skipTest(why)
        import tempfile
        with tempfile.TemporaryDirectory(prefix='tureen-kept-', dir=TEMPORARY) as temp:
            work, home = os.path.join(temp, 'work'), os.path.join(temp, 'home')
            os.mkdir(work)
            os.mkdir(home)
            folders = paths.Folders(work, (paths.Grant(work, 'trusted'),), ())
            form, _found = contain.prepared(contain.Call(folders, home, work))
            holder = running.Holder()
            commands = holder.commands('run', None, lambda: 0)
            made: dict = {}

            def the_call():
                made['ran'] = runner.run(f'echo started; {LOOP}', work, form=form, seconds=0.5, life=WAIT,
                                         keep=lambda one: commands.keep(one, command='loop', folder=work, where='here',
                                                                        risk=None, report=lambda ran: ran))
            thread = threading.Thread(target=the_call)
            thread.start()
            thread.join(WAIT)
            self.assertTrue(made['ran'].running)
            kept = commands.find('c1')
            time.sleep(1.0)  # the call's thread has ended: bubblewrap would have gone with it
            self.assertFalse(kept.ended)
            self.assertFalse(ended(kept.running.child.pid))  # bubblewrap, the daemon's child, runs on
            kept.running.ask_stop()
            self.assertTrue(kept.running.done.wait(WAIT))
            ran = runner.ended(kept.running, 'loop', work, 'here', 0.0, None)
            self.assertTrue(ran.cancelled)
            self.assertIn('started', ran.tail)


if __name__ == '__main__':
    unittest.main()
