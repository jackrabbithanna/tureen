"""`tureen history compact` (step 15, WP-344): a chat and an agent's session compacted from a terminal, the figures it
says first, the words of what came of it, `--keep`, `--rebuild`, `--dry-run`, `--undo` and `--json`; too little to
compact, a run of the session at work, a session of another kind and one there is none of, a compact that fails, and
Ctrl+C.

The command runs in this process (`cli.main`) against an engine in this process whose model's replies are scripted (none
is called), over a socket by a client of kind `command`, which its service is given in place of attaching. Ctrl+C is
`_thread.interrupt_main`, which sends no signal: the runner takes it as one."""
import _thread
import io
import json
import sys
import threading
import unittest
import uuid
from unittest.mock import patch

import test_tool_run
from engine_kind import WAIT, until
from src import run_words
from src.agent import summary as summaries
from src.cli import history, statuses
from src.cli import main as cli
from src.cli.service import Service
from src.engine import events as ev
from src.engine import records as rec
from test_agent_summary import noted, reading, summary
from test_chat_run import GIF, answering, broken, done, piece, waiting
from test_cli import Terminal
from test_cli_approval import within
from test_compact_chat import SAID as CHATTED
from test_compact_chat import CompactChatCase, note, user
from test_compact_now import NowCase
from test_compact_rebuild import AgentCase
from test_compact_writer import Other

STEP = 'tureen: Compacting earlier work\n'
UNDONE = 'This compact was undone: the model is sent the earlier work again.'


class Quiet:
    """What `within` says of a command that did not end."""

    def text(self):
        return ''


class Command:
    """What the cases of an agent's session and of a chat share."""

    def tureen(self, *argv, out=None):
        """`tureen history compact ARGV`: (status, standard output, standard error)."""
        client = self.__dict__.get('command_client')
        if client is None:
            client = self.command_client = test_tool_run.ToolCase.client_of(self, 'command')
        out, err = out if out is not None else io.StringIO(), io.StringIO()
        with patch.object(Service, 'engine', lambda _self: client), patch.object(sys, 'stdout', out), \
                patch.object(sys, 'stderr', err):
            status = within(self, lambda: cli.main(['history', 'compact', *argv], '0.0-test'), Quiet())
        return status, out.getvalue(), err.getvalue()

    def look(self, session, **given):
        return self.engine.compact_session({'contextId': session, 'dryRun': True, **given})

    def size(self, session) -> str:
        """The first line: what the session's next request would hold, as the window's dialog says it."""
        return run_words.compact_size_words(self.look(session)['figures'])

    def newest(self, session) -> dict:
        """The record of the newest summary a compact between the session's runs wrote."""
        for run in self.db.runs.list_runs(session)[0]:
            for row in self.db.runs.read_events(run['id']):
                if row['event'].get('name') == ev.SUMMARY:
                    return row['event']['value']
        raise AssertionError('No summary was written')

    def count(self, session) -> tuple:
        return len(self.calls), self.engine.list_tasks({'contextId': session})['totalSize']


class SessionTests(Command, NowCase):
    def test_the_figures_the_compact_its_words_and_the_next_request(self):
        session = self.begun()
        size = self.size(session)
        self.assertRegex(size, r'^The next request would hold about [\d,]+ tokens, \d+% of the model’s context\.$')
        self.script.append(answering(*summary()))
        status, out, err = self.tureen(session, '--keep', 'The door is blue.')
        self.assertEqual((status, err), (statuses.OK, STEP))
        self.assertEqual(self.calls[-1]['messages'][0]['content'],
                         summaries.OUTLINE + '\n\n' + summaries.KEEP.format('The door is blue.'))
        said = run_words.summary_words(self.newest(session))
        self.assertTrue(said.startswith('Earlier work was compacted, as you asked: about '), said)
        self.assertEqual(out, f'{size}\n{said}\n')
        self.assertEqual(self.next(session)[1][0], noted())

    def test_words_past_the_bound_are_refused_in_the_engine_s_words(self):
        session = self.begun()
        before = self.count(session)
        for more in ((), ('--json',), ('--dry-run',)):
            status, out, err = self.tureen(session, '--keep', 'x' * (rec.KEEP_WORDS + 1), *more)
            self.assertEqual((status, out), (statuses.USAGE, ''))
            self.assertIn('keepWords', err)
        self.assertEqual(self.count(session), before)

    def test_a_dry_run_says_the_figures_and_starts_nothing(self):
        session = self.begun()
        before = self.count(session)
        self.assertEqual(self.tureen(session, '--dry-run'), (statuses.OK, self.size(session) + '\n', ''))
        status, out, err = self.tureen(session, '--dry-run', '--json')
        self.assertEqual((status, json.loads(out), err), (statuses.OK, self.look(session), ''))
        self.assertEqual(self.count(session), before)

    def test_too_little_to_compact_is_said_and_starts_nothing(self):
        session = self.go([piece('Hello.'), done()])['contextId']
        before, words = self.count(session), 'tureen: There is too little earlier work to compact.\n'
        for more in ((), ('--dry-run',)):
            self.assertEqual(self.tureen(session, *more), (statuses.OK, self.size(session) + '\n', words))
        status, out, err = self.tureen(session, '--json')
        self.assertEqual((status, json.loads(out), err),
                         (statuses.OK, {'state': 'nothing', 'figures': self.look(session)['figures']}, ''))
        self.assertEqual(self.count(session), before)

    def test_json_is_the_call_s_answer_with_the_compact_s_figures(self):
        session = self.begun()
        self.script.append(answering(*summary()))
        status, out, err = self.tureen(session, '--json')
        self.assertEqual((status, err), (statuses.OK, ''))
        made, record = json.loads(out), self.newest(session)
        self.assertEqual((made['state'], made['taskId']), ('started', self.runs(session)[-1]['id']))
        self.assertEqual(made['compact'], {key: record[key] for key in history.COMPACT_FIGURES if key in record})
        self.assertEqual(made['compact']['tokens'], record['tokens'])
        self.assertNotIn('text', made['compact'])

    def test_a_run_at_work_makes_it_and_is_not_waited_for(self):
        for more, said in (((), 'tureen: A run is under way: the compact is made before its next request.\n'),
                           (('--json',), '')):
            with self.subTest(options=more):
                session = self.begun()
                task, (status, out, err), begin = self.during(
                    session, reading(4), summary(), [piece('End.'), done()],
                    ask=lambda: self.tureen(session, '--keep', 'The keys.', *more))
                self.assertEqual((status, err), (statuses.OK, said))
                if more:
                    self.assertEqual(json.loads(out), {'state': 'waits'})
                else:
                    self.assertRegex(out, r'^The next request would hold about [^\n]+\n$')
                self.assertEqual(self.summary_of(task)['reason'], 'asked')
                self.assertTrue(self.calls[begin + 1]['messages'][0]['content'].endswith('The keys.'))

    def test_ctrl_c_stops_it_and_the_session_is_as_it_was(self):
        for more, step in (((), STEP), (('--json',), '')):
            with self.subTest(options=more):
                session = self.begun()
                before = self.db.runs.context_details(session)
                entered = threading.Event()
                self.script.append(waiting(entered))

                def press():
                    if entered.wait(WAIT):
                        _thread.interrupt_main()
                threading.Thread(target=press, daemon=True).start()
                status, out, err = self.tureen(session, *more)
                self.assertEqual((status, err), (statuses.INTERRUPTED, step + 'tureen: Stopped\n'))
                run = self.runs(session)[-1]
                self.assertEqual((run['kind'], run['state']), (rec.COMPACT, rec.CANCELED))
                if more:
                    self.assertEqual(json.loads(out), {'state': 'started', 'taskId': run['id']})
                self.assertEqual(self.db.runs.context_details(session), before)

    def test_one_that_fails_says_why_and_leaves_the_session(self):
        session = self.begun()
        before = self.db.runs.context_details(session)
        self.script += [broken(), broken()]
        status, out, err = self.tureen(session)
        self.assertEqual((status, out), (statuses.FAILED, self.size(session) + '\n'))
        self.assertIn('The model stopped answering.', err)
        self.assertEqual(self.db.runs.context_details(session), before)

    def test_undo_until_a_run_begins(self):
        session = self.begun()
        size = self.size(session)
        self.assertEqual(self.tureen(session, '--undo'), (statuses.FAILED, '', 'tureen: There is no compact to undo.\n'))
        self.compact(session, summary())
        self.assertEqual(self.tureen(session, '--undo'), (statuses.OK, f'{UNDONE}\n{size}\n', ''))
        self.compact(session, summary())
        status, out, err = self.tureen(session, '--undo', '--json')
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertEqual(json.loads(out), {'taskId': self.runs(session)[-1]['id'], 'figures': self.look(session)['figures']})
        self.compact(session, summary())
        self.next(session)
        self.assertEqual(self.tureen(session, '--undo'), (statuses.FAILED, '', (
            'tureen: A message was sent or a run began since the compact, so it can no longer be undone.\n')))
        for more in (('--dry-run',), ('--rebuild',), ('--keep', '')):
            self.assertEqual(self.tureen(session, '--undo', *more), (
                statuses.USAGE, '', 'tureen: --undo takes none of --keep, --rebuild and --dry-run.\n'))

    def test_a_session_of_another_kind_and_one_there_is_none_of(self):
        gone, session = str(uuid.uuid4()), self.begun()
        self.change("UPDATE sessions SET kind='comparison' WHERE id=?", session)
        for more in ((), ('--undo',), ('--dry-run',), ('--json',)):
            with self.subTest(options=more):
                self.assertEqual(self.tureen(gone, *more), (statuses.USAGE, '', f'tureen: There is no session {gone}.\n'))
                self.assertEqual(self.tureen(session, *more), (
                    statuses.USAGE, '', 'tureen: Only a chat or an agent’s session can be compacted.\n'))


class RebuildTests(Command, AgentCase):
    def test_the_requests_are_said_first_and_made(self):
        session = self.lost(12, 3400)
        count = self.look(session, rebuild=True)['requests']
        self.assertGreater(count, 1)
        self.script += [answering(*summary(f'Part {number}.')) for number in range(1, count + 1)]
        begin, size = len(self.calls), self.size(session)
        status, out, err = self.tureen(session, '--rebuild', '--dry-run')
        requests = f'This takes about {count} requests to the model.'
        self.assertEqual((status, out, err, len(self.calls)), (statuses.OK, f'{size}\n{requests}\n', '', begin))
        status, out, err = self.tureen(session, '--rebuild')
        self.assertEqual((status, err, len(self.calls) - begin), (statuses.OK, STEP, count))
        lines = out.splitlines()
        self.assertEqual((lines[:2], lines[-1]), ([size, requests], (
            f'It was rebuilt from the full history, in {count} requests to the model.')))

    def test_with_no_summary_in_force_it_is_refused(self):
        session = self.begun()
        self.assertEqual(self.tureen(session, '--rebuild'), (
            statuses.FAILED, '', 'tureen: There is no earlier summary to rebuild from.\n'))


class WriterTests(Command, Other, NowCase):
    def test_another_model_that_writes_is_named_before_and_after(self):
        session = self.begun()
        self.script.append(answering(*summary()))
        status, out, _err = self.tureen(session)
        self.assertEqual(status, statuses.OK)
        self.assertEqual(out.splitlines()[1:], [
            'tiny on Cheap writes the summary: the conversation is sent to that model’s host.',
            *run_words.summary_words(self.newest(session)).splitlines()])
        self.assertIn('The summary was written by tiny on Cheap.', out)


class ChatTests(Command, CompactChatCase):
    def test_a_chat_is_compacted_and_its_next_turn_sent_the_summary(self):
        session, _tasks = self.talk(settings=self.reading('reader'), images=[GIF])
        self.script.append(answering(piece(CHATTED), done(900, 30)))
        status, out, err = self.tureen(session, out=Terminal())
        self.assertEqual((status, err), (statuses.OK, STEP))
        said = ' '.join(out.split())  # a terminal's lines are broken to its width
        self.assertIn('Pictures, PDFs and attached texts in the older part are no longer sent to the model.', said)
        self.assertIn(' '.join(run_words.summary_words(self.newest(session)).split()), said)
        self.assertEqual(self.next(session, settings=self.reading('reader'))[1][0], user(note()))

    def test_too_little_and_a_reply_on_its_way(self):
        session = self.made('Hello.')['contextId']
        status, _out, err = self.tureen(session)
        self.assertEqual((status, err), (
            statuses.OK, 'tureen: There is too little in the earlier messages to compact.\n'))
        entered = threading.Event()
        self.script.append(waiting(entered))
        task = self.send('And?', context_id=session)
        self.assertTrue(entered.wait(WAIT))
        status, out, err = self.tureen(session)
        self.assertEqual((status, out, err), (statuses.FAILED, '', (
            'tureen: A reply is on its way in this chat. Wait for it or stop it, then compact.\n')))
        self.engine.cancel_task({'id': task['id']})
        until(lambda: self.task(task['id'])['status']['state'] in rec.TERMINAL, WAIT, 'The reply did not stop')


if __name__ == '__main__':
    unittest.main()
