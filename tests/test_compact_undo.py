"""A compact made between runs undone (step 15, WP-342, `sessions/undoCompact`), through a real engine with a scripted model
(none is called): the next request of a chat and of an agent's session, the same as a session's that was never compacted,
after a restart too; the second of two undone, and then the first; the next compact's request and a chat's Autocompact as
if it had never been made; each refusal in its words; and what the command's history and the exports say of it."""
import json
import threading
import unittest
import uuid
from unittest.mock import patch

import engine_modes
from src.agent import summary as summaries
from src.cli.history import Shown
from src.engine import events as ev
from src.engine import records as rec
from src.engine.artifacts import read_whole
from src.engine.errors import InvalidParamsError, SessionNotFoundError, UnsupportedOperationError
from src.engine.reader import SessionReader
from src.run_words import spending, undoable, undone, undone_words
from test_agent_cost import PRICES
from test_agent_summary import SAID, noted, reading, summary
from test_chat_run import answering, broken, done, piece, waiting
from test_compact_chat import CompactChatCase, note, question, user
from test_compact_now import NowCase

GONE = 'There is no compact to undo.'
SINCE = 'A message was sent or a run began since the compact, so it can no longer be undone.'
BUSY = 'A run or a compact of this session is under way. Wait for it or stop it, then undo.'


class Undoing:
    """What the cases of a chat and of an agent's session share."""

    def undo(self, session, **given):
        return self.engine.undo_compact({'contextId': session, **given})

    def refused(self, session, words, **given):
        """The undo is refused in `words`, and nothing is written."""
        before = self.db.runs.list_runs(session)
        with self.assertRaises(UnsupportedOperationError) as raised:
            self.undo(session, **given)
        self.assertEqual(str(raised.exception), words)
        self.assertEqual(self.db.runs.list_runs(session), before)

    def asked_last(self):
        """The last request as its host was sent it: its messages, tools and options, the ids of its calls by their order."""
        sent = json.dumps([self.calls[-1][key] for key in ('messages', 'tools', 'options')], sort_keys=True)
        names = {}
        for message in self.calls[-1]['messages']:
            for each in message.get('tool_calls') or ():
                if each.get('id'):
                    names.setdefault(each['id'], f'call {len(names)}')
        for name, said in names.items():
            sent = sent.replace(name, said)
        return sent

    def lines(self, session):
        runs = self.engine.read_session({'contextId': session})['runs']
        trees = [(run, reader.tree()) for run, reader in zip(runs, SessionReader.fold(runs))]
        return [line.strip() for line in Shown(self.engine.get_session({'contextId': session}), str).lines(trees)]

    def exported(self, session, form):
        made = self.engine.export_session({'contextId': session, 'format': form})['artifactId']
        return read_whole(self.engine, made)[0].decode()

    def shown(self, session):
        """What the history, the Markdown and the JSON say of a session whose one compact was undone."""
        lines = self.lines(session)
        heads = [line.partition(' · ')[0] for line in lines if line.startswith('Compact ')]
        self.assertEqual(len(heads), 1)  # what undid it is no entry of its own
        self.assertEqual(lines.count(undone_words()), 1)
        at = next(index for index, line in enumerate(lines) if line.startswith('Compact '))
        self.assertGreater(lines.index(undone_words()), at)
        self.assertEqual(self.exported(session, 'markdown').count(
            'This compact was undone: the model is sent the earlier work again.'), 1)
        messages = json.loads(self.exported(session, 'json'))['conversation']['messages']
        said, = [message for message in messages if message['role'] == 'summary']
        by, = [run['id'] for run in self.engine.read_session({'contextId': session})['runs']
               if any(event['event'].get('name') == ev.COMPACT_UNDONE for event in self.db.runs.read_events(run['id']))]
        self.assertEqual(said['undoneBy'], by)
        return said


class AgentTests(Undoing, NowCase):
    def compacted(self, session, *said, **given):
        self.script.append(answering(*summary(*said)))
        return self.reach(self.ask(session, **given)['taskId'], *rec.TERMINAL)

    def test_the_next_request_is_a_session_s_never_compacted_after_a_restart_too(self):
        twin = self.begun()
        self.next(twin)
        expected = self.asked_last()
        self.next(twin, 'And then?')
        later = self.asked_last()
        for restarted in (False, True):
            session = self.begun()
            details, figures = self.db.runs.context_details(session), self.ask(session, dryRun=True)['figures']
            made = self.compacted(session)
            self.assertNotEqual(self.db.runs.context_details(session), details)
            asked = len(self.calls)
            found = self.undo(session, taskId=made['id'])
            self.assertEqual((found['figures'], len(self.calls)), (figures, asked))  # no model asked
            self.assertEqual(self.db.runs.context_details(session), details)
            # The log keeps both: the compact with its summary, and a run that is over that names it.
            first, compact, undo = self.runs(session)
            self.assertEqual((compact['id'], undo['id'], undo['kind'], undo['state'], undo['usage']),
                             (made['id'], found['taskId'], 'compact', rec.COMPLETED, None))
            value = self.summary_of(made)
            self.assertEqual(value['text'], SAID)
            event, = self.stored_of(undo['id'], ev.CUSTOM)
            at, = [each['sequence'] for each in self.db.runs.read_events(made['id'])
                   if each['event'].get('name') == ev.SUMMARY]
            self.assertEqual((event['name'], event['value']), (ev.COMPACT_UNDONE, {'taskId': made['id'], 'sequence': at}))
            if restarted:
                self.restart()
            self.next(session)
            self.assertEqual(self.asked_last(), expected)
            self.next(session, 'And then?')
            self.assertEqual(self.asked_last(), later)

    def test_the_second_undone_the_first_is_sent_again_and_may_be_undone_too(self):
        session = self.begun()
        first = self.compacted(session, 'One.')
        # Nothing was sent since, and little is left to win: the second is made with nothing kept.
        self.script.append(answering(*summary('Two.')))
        kind = self.engine.kind(rec.COMPACT)
        with patch.object(type(kind.look({}, self.db.runs.context_details(session), self.db.runs)), 'worth',
                                        True):
            made = self.engine.compact(session, share=0)['task']
            second = self.reach(made['id'], *rec.TERMINAL)
        self.assertEqual(self.summary_of(second)['text'], 'Two.')
        self.refused(session, GONE, taskId=first['id'])  # a window that shows the first still undoes no other
        self.undo(session, taskId=second['id'])
        self.assertEqual(summaries.latest(self.db.runs.context_details(session)).text, 'One.')
        roots = [reader.root for reader in self.readers(session)]
        self.assertEqual((undoable(roots), list(undone(roots))), (first['id'], [second['id']]))
        self.undo(session)
        self.assertIsNone(summaries.latest(self.db.runs.context_details(session)))
        self.refused(session, GONE)
        self.assertEqual(self.next(session)[1][0]['content'], 'Do it.')

    def test_with_a_run_between_two_the_first_is_sent_again_and_cannot_be_undone(self):
        session = self.begun()
        self.compacted(session, 'One.', keepWords='x')
        self.worked(context_id=session, prompt='Again.')
        self.compacted(session, 'Two.')
        self.undo(session)
        self.refused(session, SINCE)
        self.assertEqual(self.next(session)[1][0], noted('One.'))

    def test_an_undone_summary_is_not_in_the_next_compact_s_request(self):
        twin = self.begun()
        self.compacted(twin)
        expected = self.asked_last()
        session = self.begun()
        self.compacted(session, 'Undone text.')
        self.undo(session)
        made = self.compacted(session)
        self.assertEqual(self.asked_last(), expected)
        self.assertNotIn('Undone text.', expected)
        value = self.summary_of(made)
        self.assertEqual((value['runs'], value['from']), ([], 1))
        self.assertEqual(self.next(session)[1][0], noted())

    def test_what_is_refused(self):
        with self.assertRaises(SessionNotFoundError):
            self.undo(str(uuid.uuid4()))
        other = self.turn([piece('Hi.'), done()])['contextId']
        self.change("UPDATE sessions SET kind='comparison' WHERE id=?", other)
        self.refused(other, 'Only a chat or an agent’s session can be compacted.')
        session = self.begun()
        with self.assertRaises(InvalidParamsError):
            self.undo(session, words='x')
        self.refused(session, GONE)
        entered = threading.Event()
        self.script.append(waiting(entered))
        working = self.ask(session)
        self.assertTrue(entered.wait(10))
        self.refused(session, BUSY)
        self.engine.cancel_task({'id': working['taskId']})
        self.reach(working['taskId'], *rec.TERMINAL)
        self.refused(session, GONE)  # stopped, it wrote none
        self.compacted(session)
        self.next(session)
        self.refused(session, SINCE)

    def test_one_made_during_a_run_cannot_be_undone(self):
        session = self.begun()
        self.during(session, reading(4), summary(), [piece('End.'), done()], ask=lambda: self.ask(session))
        self.assertEqual(summaries.latest(self.db.runs.context_details(session)).text, SAID)
        self.refused(session, GONE)
        self.assertIsNone(undoable([reader.root for reader in self.readers(session)]))

    def test_what_it_cost_stays_and_the_history_and_the_exports_say_it(self):
        self.extra['priced'] = dict(self.extra['priced'], pricing=PRICES)
        session = self.begun()
        self.script.append(answering(*summary(last=done(1000, 500))))
        self.reach(self.ask(session, target=rec.target('a41d', 'priced'))['taskId'], *rec.TERMINAL)
        self.assertNotIn(undone_words(), self.lines(session))
        self.undo(session)
        _run, compact, undo = [spending(reader) for reader in self.readers(session)]
        self.assertAlmostEqual(compact[0], 0.002)
        self.assertEqual(undo, (None, False))
        self.assertEqual(self.shown(session)['content'], SAID)
        self.next(session)
        self.assertTrue(any(line.startswith('Run 3 · ') for line in self.lines(session)))


class AgentTestsOverSocket(engine_modes.OverSocket, AgentTests):
    """The same through a daemon's socket."""


class ChatTests(Undoing, CompactChatCase):
    def test_the_next_turn_is_a_chat_s_never_compacted_after_a_restart_too(self):
        settings = self.settings(system='Be brief.')
        twin, _tasks = self.talk(settings=settings)
        self.script.append(answering(piece('Next.'), done()))
        self.next(twin, settings=settings)
        expected = self.asked_last()
        for restarted in (False, True):
            session, _tasks = self.talk(settings=settings)
            held = self.engine.session_context({'contextId': session})
            details, figures = self.db.runs.context_details(session), self.ask(session, dryRun=True)['figures']
            self.compact(session)
            self.assertNotEqual(self.engine.session_context({'contextId': session}), held)
            self.assertEqual(self.undo(session)['figures'], figures)
            self.assertEqual(self.engine.session_context({'contextId': session}), held)
            self.assertEqual(self.db.runs.context_details(session), details)
            if restarted:
                self.restart()
            self.script.append(answering(piece('Next.'), done()))
            self.next(session, settings=settings)
            self.assertEqual(self.asked_last(), expected)

    def test_a_turn_between_two_and_the_second_undone(self):
        session, _tasks = self.talk()
        self.compact(session, 'One.')
        for number in (5, 6, 7):
            self.say(number, session)
        self.compact(session, 'Two.')
        self.assertIn('One.', self.calls[-1]['messages'][1]['content'])
        self.undo(session)
        self.refused(session, SINCE)
        sent = self.next(session)[1]
        self.assertEqual(sent[:2], [user(note('One.')), user(question(4))])

    def test_a_turn_that_failed_unasked_was_sent_all_the_same(self):
        session, _tasks = self.talk()
        self.compact(session)
        self.unasked(session)
        self.refused(session, SINCE)

    def test_autocompact_is_due_as_if_it_had_never_been_made(self):
        turn = {'target': rec.target('a41d', 'one'), 'tokens': 20, 'fixed': 10, 'output': 0, 'limit': 2700}
        self.db.settings.set('chat.autocompact', True)
        session, _tasks = self.talk()
        # One that failed keeps Autocompact from trying again at once; an undone one since does not end that.
        self.script += [broken(message='No.'), broken(message='No.')]
        failed = self.ask(session, turn=turn)
        self.assertEqual(failed['state'], 'started')
        self.assertEqual(self.reach(failed['taskId'], *rec.TERMINAL)['status']['state'], rec.FAILED)
        self.assertEqual(self.ask(session, turn=turn, dryRun=True)['state'], 'nothing')
        self.compact(session)
        self.undo(session)
        self.assertEqual(self.ask(session, turn=turn, dryRun=True)['state'], 'nothing')
        # With no failure it is due, as before the compact that was undone.
        session, _tasks = self.talk()
        self.assertEqual(self.ask(session, turn=turn, dryRun=True)['state'], 'ready')
        self.compact(session)
        self.assertEqual(self.ask(session, turn=turn, dryRun=True)['state'], 'nothing')
        self.undo(session)
        self.assertEqual(self.ask(session, turn=turn, dryRun=True)['state'], 'ready')

    def test_the_history_and_the_exports_say_it(self):
        session, _tasks = self.talk()
        self.compact(session)
        self.undo(session)
        self.shown(session)


class ChatTestsOverSocket(engine_modes.OverSocket, ChatTests):
    """The same through a daemon's socket."""


if __name__ == '__main__':
    unittest.main()
