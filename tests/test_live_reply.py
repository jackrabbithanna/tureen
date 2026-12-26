"""The reply `generate_text` reads, told to the person as it comes (WP-371): what the executor keeps of a tool's progress
and at what pace, what a call's events hold and what they add to the run's log, and that the calling model reads the
result alone. No display and no provider: the host is scripted."""
import json
import re
import threading
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import test_agent_loop as loop_tests
import test_model_tools as model_tests
from engine_kind import WAIT, until
from src import run_store, tool_run
from src.agent.loop import send_params
from src.engine import events as ev
from src.engine import records as rec
from src.providers import RequestCancelled
from src.tools import executor, git, mcp, os_shell, runner, tureen
from src.tools.types import Tool, ToolContext
from test_chat_run import answering, call, done, piece

SECRET = 'ponderosa'  # a word only the reasoning holds


def told(events) -> list:
    """The contents of the progress events among `events`, in order."""
    return [event['content'] for event in events
            if event['type'] == ev.ACTIVITY_SNAPSHOT and event['activityType'] == executor.PROGRESS]


def every_piece(case):
    """Each notice kept, whatever its pace, so that a test need not wait for one."""
    for name in ('OUTPUT_SECONDS', 'PROGRESS_SECONDS'):
        patcher = patch.object(executor, name, 0.0)
        patcher.start()
        case.addCleanup(patcher.stop)


class PaceTests(unittest.TestCase):
    """`executor._progress` by a scripted clock."""

    def setUp(self):
        self.now, self.events = 1000.0, []
        clock = patch.object(executor, 'time', SimpleNamespace(monotonic=lambda: self.now))
        clock.start()
        self.addCleanup(clock.stop)

    def progress(self, output=True):
        return executor._progress(SimpleNamespace(emit=self.events.append), str(uuid.uuid4()), output)

    def reply(self, progress, text, last=False):
        progress({'progress': len(text), 'output': text, 'thinking': False, 'last': last})

    def minute(self, word) -> tuple:
        """A reply of `word` 40 times a second for a minute: when each event came, and their bytes in the run's log."""
        self.events, began, text, times = [], self.now, '', []
        progress = self.progress()
        for count in range(2400):
            self.now, text = began + count / 40, text + word
            self.reply(progress, text)
            times += [self.now - began] * (len(self.events) - len(times))
        self.reply(progress, text, last=True)
        return times, sum(len(run_store._dump(event)) for event in self.events)

    def test_a_reply_comes_at_a_command_s_pace_and_a_minute_of_it_adds_under_100_kib_in_any_script(self):
        for word in ('say "hello" ', '漢字仮名', 'Обычная ', '😀😀'):
            with self.subTest(word=word):
                times, size = self.minute(word)
                fast = [at for at in times if at < runner.ACTIVITY_FAST_SECONDS]
                self.assertEqual(len(fast), runner.ACTIVITY_FAST_SECONDS / executor.OUTPUT_SECONDS)
                slow = times[len(fast):]
                self.assertLessEqual(len(slow), (60 - runner.ACTIVITY_FAST_SECONDS) / runner.ACTIVITY_SLOW_SECONDS + 1)
                self.assertTrue(all(after - before >= runner.ACTIVITY_SLOW_SECONDS
                                    for before, after in zip(slow, slow[1:])))
                self.assertLess(size, 100 * 1024)
                for event in self.events:
                    self.assertLessEqual(len(event['content']['output'].encode()), executor.OUTPUT_BYTES)
        self.assertEqual(executor.OUTPUT_SECONDS, runner.ACTIVITY_SECONDS)

    def test_the_last_part_waits_for_no_pace_and_is_told_once(self):
        progress = self.progress()
        self.reply(progress, 'One')
        self.reply(progress, 'One two')  # within the pace
        self.reply(progress, 'One two', last=True)
        self.reply(progress, 'One two', last=True)
        self.assertEqual([content['output'] for content in told(self.events)], ['One', 'One two'])

    def test_the_text_s_end_is_kept_cleaned(self):
        self.reply(self.progress(), 'start' + 'é' * 5000 + '\x1b[2J\r\nend')
        content, = told(self.events)
        self.assertTrue(content['output'].endswith('é�[2J\nend'))
        self.assertLessEqual(len(content['output'].encode()), executor.OUTPUT_BYTES)

    def test_reasoning_is_a_mark_with_the_seconds_and_the_first_text_after_it_does_not_wait_the_slow_pace(self):
        progress = self.progress()
        for _count in range(80):  # twenty seconds of it
            progress({'progress': 0, 'thinking': True})
            self.now += 0.25
        marks = told(self.events)
        self.assertEqual([content['seconds'] for content in marks], list(range(20)))
        self.assertEqual(set(marks[0]), {'toolCallId', 'progress', 'thinking', 'seconds'})
        self.now += executor.OUTPUT_SECONDS
        self.reply(progress, 'At last')
        self.assertEqual(told(self.events)[-1]['output'], 'At last')
        self.assertNotIn('seconds', told(self.events)[-1])

    def test_a_tool_that_does_not_say_so_shows_neither_output_nor_reasoning(self):
        self.reply(self.progress(False), 'not this', last=True)
        self.assertEqual([set(content) for content in told(self.events)], [{'toolCallId', 'progress'}])
        passed: list = []
        mcp._progress(ToolContext(progress=passed.append))({'progress': 1, 'message': 'half', 'output': 'x',
                                                            'thinking': True, 'last': True})
        self.assertEqual(passed, [{'progress': 1, 'message': 'half'}])

    def test_the_tools_that_say_so(self):
        self.assertTrue(all(tool.live_output for tool in (tureen.GenerateText, os_shell.Shell, os_shell.Command, git.Git)))
        self.assertFalse(any(tool.live_output for tool in (Tool, mcp.OutsideTool, tureen.Decide, tureen.GenerateImage)))


class ReplyTests(model_tests.ModelCase):
    """One `generate_text` call as a `tool` run, each piece of its reply told."""

    def setUp(self):
        super().setUp()
        every_piece(self)

    def replies(self, *chunks, state=rec.COMPLETED, **arguments):
        self.script.append(lambda kwargs: iter(chunks))
        task = self.in_session('generate_text', {'prompt': 'Hi', **arguments}, state=state)
        return task, told([event for _s, event in self.stored(task['id'])])

    def test_the_events_hold_the_growing_text_and_its_end_at_the_last(self):
        task, found = self.replies(piece('One '), piece('two '), piece('three.'), done(5, 7))
        self.assertEqual([content['output'] for content in found], ['One ', 'One two ', 'One two three.'])
        self.assertEqual([content['progress'] for content in found], [4, 8, 14])
        self.assertEqual({content['thinking'] for content in found}, {False})
        self.assertEqual(self.result(task)['text'], 'one on Local replied, stored as text#1:\nOne two three.')

    def test_reasoning_is_marked_and_no_word_of_it_is_in_the_run_s_log(self):
        task, found = self.replies(piece(thinking=f'The {SECRET} is tall.'), piece('\n'), piece(thinking=SECRET),
                                   piece('A pine.'), piece(thinking=SECRET), done(5, 7))
        self.assertEqual([content['thinking'] for content in found], [True, True, True, False])
        self.assertEqual(found[-1]['output'], '\nA pine.')
        with self.db._get_conn() as conn:
            rows = conn.execute('SELECT event, content FROM run_events').fetchall()
        self.assertIn('A pine.', ''.join(str(row[0]) for row in rows))
        self.assertNotIn(SECRET, ''.join(f'{row[0]}{row[1]}' for row in rows))
        self.assertNotIn(SECRET, json.dumps(task))

    def test_a_reply_held_to_a_schema_is_shown_as_the_json_it_is(self):
        _task, found = self.replies(piece('{"title": '), piece('"Reeds"}'), done(5, 7), schema={'type': 'object'})
        self.assertEqual([content['output'] for content in found], ['{"title": ', '{"title": "Reeds"}'])

    def test_a_stopped_call_s_log_keeps_the_part_last_told(self):
        reached = threading.Event()

        def stalled(kwargs):
            yield piece('Once ')
            yield piece('upon')
            reached.set()
            until(kwargs['cancellable'].is_cancelled, message='the request was never stopped')
            raise RequestCancelled()
        self.script.append(stalled)
        task = self.engine.send(tool_run.send_params('generate_text', {'prompt': 'A story.'}))
        self.assertTrue(reached.wait(WAIT))
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        self.assertEqual(told([event for _s, event in self.stored(task['id'])])[-1]['output'], 'Once upon')


class AgentTests(loop_tests.AgentCase):
    def asked(self, both=True):
        """An agent's run that asks two models at once and then answers: its events, and its second request."""
        self.calls.clear()
        gate = threading.Barrier(2, timeout=WAIT)

        def writer(kwargs):
            word = kwargs['messages'][-1]['content']
            yield piece(f'{word} one ')
            gate.wait()  # the two replies are read at once
            yield piece(f'{word} two')
            yield done(1, 1)
        model = {'host': 'a41d', 'name': 'one'}
        made = [dict(call('generate_text', prompt=word, model=model), id=f'call_{word}') for word in ('red', 'blue')]
        self.script += [answering(piece(calls=made), done()), writer, writer, answering(piece('Done.'), done())]
        task = self.sent(send_params('Do it.', loop_tests.TARGET, tools=['generate_text']))
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        return [event for _s, event in self.stored(task['id'])], self.calls[-1]['messages']

    def test_two_at_once_are_each_told_under_their_own_call_and_the_model_reads_the_results_alone(self):
        every_piece(self)
        events, request = self.asked()
        started = {event['toolCallId'] for event in events if event['type'] == ev.TOOL_CALL_START}
        words = {}
        for event in events:
            if event['type'] == ev.ACTIVITY_SNAPSHOT:
                call_id, output = event['content']['toolCallId'], event['content']['output']
                self.assertEqual(event['messageId'], f'{call_id}-progress')
                words.setdefault(call_id, []).append(output)
        self.assertEqual(set(words), started)
        self.assertEqual(sorted(words.values()), [['blue one ', 'blue one blue two'], ['red one ', 'red one red two']])
        # The request after the calls is the one of a run that is told no progress.
        with patch.object(executor, '_progress', return_value=None):
            events, without = self.asked()
        self.assertEqual(told(events), [])

        def same(messages):  # which of the two was stored first is not the calls' order, nor are the runs' own ids
            text = re.sub(r'text#\d', 'text#n', json.dumps(messages))
            return re.sub('[0-9a-f]{8}-[0-9a-f-]{27}', 'id', text)
        self.assertEqual(same(request), same(without))


if __name__ == '__main__':
    unittest.main()
