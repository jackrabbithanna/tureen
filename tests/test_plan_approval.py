"""Approving the plan document (step 14, WP-331), without widgets: with Plan first on, a run asks for approval where its
agent wrote the document, where its checklist has a step left, or where its answer reads as a plan, which is then kept as
the document; a short plain answer ends the run, which says that nothing was changed. The question names the version and
holds none of the document's text; an answer for an older version is refused in words and the question stands; the
approval names the version, which is never removed; a revision after the approval asks nothing; sent back, the next
question is for the next version; the instructions with `write_plan` and without; and version 47's migration."""
import contextlib
import json
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import engine_modes
import test_engine
from legacy_schema import database_at
from src import run_store, run_words
from src.agent import ask_user, loop, plan_document as documents, plan_first
from src.agent import plan as plans
from src.database import DatabaseManager
from src.engine import events as ev
from src.engine import names
from src.engine import records as rec
from src.engine.calls import EngineService
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.errors import TaskGenerationMismatchError
from src.engine.server import Server
from src.settings_policy import PLAN_FIRST
from test_agent_plan import FIRST, THIRD, planning
from test_chat_run import answering, call, done, piece
from test_plan_document import SECOND, WHOLE, passage, writing
from test_plan_first import ANSWER, PlanFirstCase

READY = 'The plan is ready.'
PROSE = 'First the notes are read, then the list is written and checked against them. ' * 9
LISTED = 'What I would do:\n\n1. Read the notes.\n2. Write the list.'
WRITES = [piece(calls=[call('kit_write', key='k', lines=['x'])]), done()]


class ApprovalCase(PlanFirstCase):
    def facts(self, task_id):
        return self.asked(task_id)['metadata'][ev.TUREEN][plan_first.KEY]

    def document(self, session, **params):
        return self.engine.session_plan_document({'contextId': session, **params})['document']

    def mark(self, session):
        return self.db.runs.get_session(session)['plan_approval']

    def written(self, task_id):
        """The content of each version the run left in its log."""
        return [event['content'] for event in self.stored_of(task_id, ev.ACTIVITY_SNAPSHOT)
                if event['activityType'] == documents.TYPE]

    def documented(self, *more, **fields):
        """A run that writes WHOLE and no steps, and says READY, then whatever `more` scripts: its task, waiting."""
        return self.run_agent([piece(calls=[writing(WHOLE)]), done()], [piece(READY), done()], *more, **fields)

    def approved(self, task, *replies):
        self.script += [answering(*chunks) for chunks in replies or (WRITES, [piece('Written.'), done()])]
        return self.respond(task['id'], plan_first.APPROVE)

    def assertWorked(self, task, version, text):
        """The task `task`, waiting, is approved and does the work, its session marked with the version and its text."""
        before = len(self.kit['kit_write'].calls)
        ended = self.approved(task)
        self.assertEqual(ended['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.kit['kit_write'].calls), before + 1)
        mark = self.mark(task['contextId'])
        self.assertEqual((mark['taskId'], mark['version'], mark['text']), (task['id'], version, text))
        found = self.engine.session_plan({'contextId': task['contextId']})
        self.assertEqual((found['approval']['version'], found['text']), (version, text))
        self.assertEqual(self.engine.get_session({'contextId': task['contextId']})['planApproval'], found['approval'])


class AskingTests(ApprovalCase):
    def test_a_document_and_no_steps_asks_is_approved_and_does_the_work(self):
        task = self.documented()
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual(self.kit['kit_write'].calls, [])
        facts = self.facts(task['id'])
        self.assertEqual({key: facts[key] for key in ('version', 'plan', 'answer')},
                         {'version': 1, 'plan': {'steps': []}, 'answer': READY})
        self.assertNotIn('one list', json.dumps(self.closing(task['id'])))
        self.assertEqual([(entry['version'], 'from' in entry) for entry in self.written(task['id'])], [(1, False)])
        self.assertIn(plan_first.DOCUMENT_INSTRUCTIONS, self.system(self.calls[0]))
        self.assertWorked(task, 1, WHOLE)
        self.assertWellFormed(task['id'])

    def test_prose_alone_long_or_with_a_list_is_kept_as_the_document_and_asked_about(self):
        for text in (PROSE, LISTED):
            with self.subTest(text=text[:20]):
                task = self.run_agent([piece(text), done()])
                self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
                self.assertEqual(self.facts(task['id'])['version'], 1)
                self.assertEqual(self.document(task['contextId'])['text'], text)
                entry, = self.written(task['id'])
                self.assertEqual((entry['callId'], entry['from']), (None, documents.ANSWER))
                self.assertEqual(run_words.plan_written_words({'activityType': documents.TYPE, 'content': entry}),
                                 f'Plan kept from the answer, version 1: {documents.title_of(text)}')
                self.assertWorked(task, 1, text)
                self.assertWellFormed(task['id'])

    def test_every_step_marked_completed_and_a_document_asks(self):
        task = self.run_agent([piece(calls=[writing(WHOLE), planning(*THIRD)]), done()], [piece(READY), done()])
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual(len(self.facts(task['id'])['plan']['steps']), 2)
        self.assertWorked(task, 1, WHOLE)

    def test_steps_alone_ask_as_before_and_the_answer_is_kept(self):
        task = self.planned()
        self.assertEqual((self.facts(task['id'])['version'], self.document(task['contextId'])['text']), (1, ANSWER))
        self.assertWorked(task, 1, ANSWER)

    def test_a_short_plain_answer_ends_the_run_says_nothing_was_changed_and_the_next_plans_on(self):
        task = self.run_agent([piece('Which notes do you mean?'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        ours = self.closing(task['id'])['metadata'][ev.TUREEN]
        self.assertEqual(ours['note'], 'Plan first is on and no plan is approved yet: nothing was changed.')
        self.assertNotIn(plan_first.NOT_APPROVED, ours)
        self.assertIsNone(self.document(task['contextId']))
        second, sent = self.later(task['contextId'], [piece(calls=[writing(WHOLE)]), done()], [piece(READY), done()],
                                  prompt='The ones in the box.')
        self.assertIn(plan_first.DOCUMENT_INSTRUCTIONS, self.system(sent[0]))
        self.assertEqual(second['status']['state'], rec.INPUT_REQUIRED)
        # With Plan first off, no such line.
        self.db.settings.set(PLAN_FIRST, False)
        plain = self.run_agent([piece('Which notes do you mean?'), done()])
        self.assertNotIn('note', self.closing(plain['id'])['metadata'][ev.TUREEN])

    def test_with_nobody_to_ask_the_plan_is_kept_all_the_same(self):
        task = self.run_agent([piece(LISTED), done()], profile='cli')
        self.assertEqual(self.closing(task['id'])['metadata'][ev.TUREEN][plan_first.NOT_APPROVED], plan_first.NOBODY)
        self.assertEqual(self.document(task['contextId'])['text'], LISTED)
        self.assertIsNone(self.mark(task['contextId']))

    def test_a_long_answer_is_whole_in_the_document_and_the_run_s_end_and_cut_in_the_question(self):
        task = self.run_agent([piece(PROSE * 5), done()])
        answer = self.facts(task['id'])['answer']
        self.assertEqual((len(answer), answer[-1]), (plan_first.ANSWER_CHARS, '…'))
        self.assertEqual(self.document(task['contextId'])['text'], PROSE * 5)
        self.respond(task['id'], None)
        self.assertEqual(self.answer_text(task['id']), [rec.text_part(PROSE * 5)])

    def test_an_answer_over_the_document_s_bound_is_cut_to_it(self):
        task = self.run_agent([piece('é' * 40000), done()])
        found = self.document(task['contextId'])
        self.assertLessEqual(found['size'], run_store.MOST_DOCUMENT_BYTES)
        self.assertTrue(found['text'].endswith('é…'))
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)

    def test_a_question_asked_before_questions_named_a_version_is_approved_with_its_answer_as_the_document(self):
        with patch.object(loop.AgentKind, '_plan_version', return_value=None):
            task = self.planned()
        self.assertNotIn('version', self.facts(task['id']))
        self.assertWorked(task, 1, ANSWER)


class RevisingTests(ApprovalCase):
    def test_a_revision_after_the_approval_asks_nothing_and_the_version_approved_is_never_removed(self):
        task = self.documented()
        many = [writing(f'# Text {number}') for number in range(run_store.MOST_DOCUMENT_VERSIONS)]
        ended = self.approved(task, [piece(calls=[passage('one list', 'two lists')]), done()],
                              [piece(calls=many), done()], [piece('Done.'), done()])
        self.assertEqual(ended['status']['state'], rec.COMPLETED)
        session = task['contextId']
        self.assertEqual((self.mark(session)['version'], self.mark(session)['text']), (1, WHOLE))
        rows = self.engine.session_plan_document({'contextId': session})['versions']
        self.assertEqual([row['version'] for row in rows], [*range(52, 3, -1), 1])
        self.assertEqual(self.document(session, version=1)['text'], WHOLE)

    def test_sent_back_with_words_the_next_question_is_for_the_next_version(self):
        task = self.documented()
        self.script += [answering(piece(calls=[passage('one list', 'two lists')]), done()),
                        answering(piece(READY), done())]
        again = self.respond(task['id'], (plan_first.REVISE, 'Two lists.'))
        self.assertEqual(again['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual(self.facts(task['id'])['version'], 2)
        self.assertWorked(task, 2, SECOND)

    def test_sent_back_and_only_its_steps_changed_the_agent_s_document_stands(self):
        task = self.documented()
        self.script += [answering(piece(calls=[planning(*FIRST)]), done()), answering(piece('Steps added.'), done())]
        self.respond(task['id'], (plan_first.REVISE, 'Add steps.'))
        self.assertEqual((self.facts(task['id'])['version'], len(self.written(task['id']))), (1, 1))
        # An answer that is a plan is the next version, though the one before was the agent's.
        self.script.append(answering(piece(LISTED), done()))
        self.respond(task['id'], (plan_first.REVISE, 'Shorter.'))
        self.assertEqual(self.facts(task['id'])['version'], 2)
        self.assertWorked(task, 2, LISTED)

    def test_sent_back_and_answered_with_a_question_there_is_no_card(self):
        task = self.documented()
        self.script.append(answering(piece('What should change?'), done()))
        ended = self.respond(task['id'], (plan_first.REVISE, ''))
        self.assertEqual(ended['status']['state'], rec.COMPLETED)
        self.assertEqual(self.closing(task['id'])['metadata'][ev.TUREEN]['note'], plan_first.still_planning_words())


class OlderAnswerTests(ApprovalCase):
    def other(self):
        """The engine as a second client has it."""
        return self.engine

    def test_an_answer_for_an_older_version_is_refused_in_words_and_the_question_stands(self):
        task = self.documented()
        task_id = task['id']
        older = self.asked(task_id)  # what the second client still shows
        generation = int(self.task(task_id)['generation'])
        self.script += [answering(piece(calls=[passage('one list', 'two lists')]), done()),
                        answering(piece(READY), done())]
        self.respond(task_id, (plan_first.REVISE, 'Two lists.'))
        stands, now = self.asked(task_id), int(self.task(task_id)['generation'])
        other = self.other()
        for item, given in ((older, generation), (stands, now)):
            entry = ev.resume_entry(item['id'], payload={'optionId': plan_first.APPROVE, 'version': 1})
            with self.assertRaises(TaskGenerationMismatchError) as raised:
                other.send(test_engine.answer(task_id, [entry], given))
            self.assertEqual(str(raised.exception), 'Your answer was for version 1 of the plan, and version 2 has been '
                                                    'written since. Read it and answer again.')
            self.assertEqual(raised.exception.data, {'reason': names.PLAN_VERSION})
        self.assertEqual(self.asked(task_id), stands)
        self.assertEqual(int(self.task(task_id)['generation']), now)
        self.assertIsNone(self.mark(task['contextId']))
        # For the version it asks about, it is taken.
        self.script += [answering(*WRITES), answering(piece('Written.'), done())]
        entry = ev.resume_entry(stands['id'], payload={'optionId': plan_first.APPROVE, 'version': 2})
        other.send(test_engine.answer(task_id, [entry], now))
        self.assertEqual(self.reach(task_id, *rec.TERMINAL)['status']['state'], rec.COMPLETED)
        self.assertEqual(self.mark(task['contextId'])['version'], 2)


class OlderAnswerTestsOverSocket(engine_modes.OverSocket, OlderAnswerTests):
    """The same over a socket, the older answer from a connection of its own."""

    def other(self):
        folder = tempfile.mkdtemp(prefix='tc')
        self.addCleanup(shutil.rmtree, folder, True)
        path = str(Path(folder) / 's')
        service = EngineService(self.engine.inner, f'unix:{path}', '0.0-test')
        server = Server(path, service, marks=lambda _sock: False).start()
        self.addCleanup(server.stop)
        client = EngineClient(Connection.open(path, hello('test', '0', 'window')))
        self.addCleanup(client.close)
        return client


class InstructionsTests(ApprovalCase):
    def test_with_the_plan_tool_off_plan_first_does_nothing(self):
        task = self.run_agent(WRITES, [piece(PROSE), done()], tools=['kit_read', 'kit_write'])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.kit['kit_write'].calls), 1)
        self.assertNotIn('Plan first is on', self.system(self.calls[0]))
        self.assertNotIn('note', self.closing(task['id'])['metadata'][ev.TUREEN])

    def test_with_write_plan_denied_the_words_are_those_without_it_and_the_answer_is_the_plan(self):
        self.db.rules.add('tool', 'deny', tool=documents.NAME)
        task = self.run_agent([piece(calls=[planning(*FIRST)]), done()], [piece(ANSWER), done()])
        self.assertIn(plan_first.INSTRUCTIONS, self.system(self.calls[0]))
        self.assertNotIn(plan_first.DOCUMENT_INSTRUCTIONS, self.system(self.calls[0]))
        self.assertEqual(self.document(task['contextId'])['text'], ANSWER)

    def test_the_words(self):
        self.assertEqual(plan_first.DOCUMENT_INSTRUCTIONS, (
            'Plan first is on, and no plan is approved yet. Read what you need: files, searches, the web, and commands, '
            'which run where they can change nothing. Change nothing. Write the plan as a document with write_plan: the '
            'goal, in a sentence or two; what you found; the approach, and why this one and not another; what will change, '
            'part by part; how it will be checked; the risks; and what is still open or needs the person\'s decision. Write '
            'for the person who must approve it: plain words, short sections. Track the steps with update_plan where that '
            'helps. Then answer in one short paragraph that the plan is ready. The person approves it or sends it back.'))
        self.assertIn(documents.NAME, plan_first.DOCUMENT_INSTRUCTIONS)
        self.assertEqual(plan_first.instructions(True, True), f'{plan_first.DOCUMENT_INSTRUCTIONS}\n{plan_first.ASKING}')
        self.assertEqual(plan_first.instructions(False, False), plan_first.INSTRUCTIONS)
        self.assertIn(ask_user.NAME, plan_first.ASKING)


class ReadsAsPlanTests(unittest.TestCase):
    def test_long_or_with_a_heading_or_a_list(self):
        for text in ('x' * 600, '# Plan', 'So:\n### Then', '- one', 'So:\n * one', '2) two', '10. ten',
                     '```\ncode\n```\n- one'):
            with self.subTest(text=text[:12]):
                self.assertTrue(plan_first.reads_as_plan(text))
        for text in ('', 'x' * 599 + ' ' * 9, 'Which one?', '#hash', '-dash', '3.5 is it', '```sh\n# a comment\n- x\n```',
                     '~~~~\n~~~\n# in\n~~~~\nDone.', '    # indented'):
            with self.subTest(text=text[:12]):
                self.assertFalse(plan_first.reads_as_plan(text))
        self.assertTrue(plan_first.asks_on(None, True, ''))
        self.assertTrue(plan_first.asks_on({'plan': [{'step': 'a', 'status': plans.PENDING}]}, False, ''))
        self.assertFalse(plan_first.asks_on({'plan': [{'step': 'a', 'status': plans.COMPLETED}]}, False, 'Done.'))
        self.assertFalse(plan_first.asks_on(None, False, 'Done.'))


class MigrationTests(unittest.TestCase):
    LONG = '€' * 30000

    def test_an_approval_s_text_is_version_1_of_its_session_s_document(self):
        """A store of version 46 with a session of each kind: approved with a text, with an empty one, with one over the
        bound and not clean, not approved, and approved by a run that is not there."""
        texts = {'text': 'The plan.', 'empty': '', 'long': '\x1b' + self.LONG, 'none': None, 'lost': 'The plan.'}
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / 'tureen.db')
            with contextlib.closing(database_at(path, 46)) as older, older._get_conn() as conn:
                for name, text in texts.items():
                    approval = None if text is None else json.dumps({'at': 5.5, 'taskId': f'r-{name}', 'text': text})
                    conn.execute('INSERT INTO sessions(id,kind,title,created_at,updated_at,plan_approval) '
                                 "VALUES (?,'agent','T',1,1,?)", (name, approval))
                    if name != 'lost':
                        conn.execute('INSERT INTO runs(id,session_id,ordinal,kind,state,request,created_at,updated_at) '
                                     "VALUES (?,?,0,'agent',?,'{}',1,1)", (f'r-{name}', name, rec.COMPLETED))
                        conn.execute('INSERT INTO messages(uid,session_id,run_id,position,is_current,role) '
                                     "VALUES (?,?,?,0,1,'user')", (f'm-{name}', name, f'r-{name}'))
                conn.commit()
            with contextlib.closing(sqlite3.connect(path)) as conn:
                before = dict(conn.execute('SELECT id, plan_approval FROM sessions').fetchall())
            with contextlib.closing(DatabaseManager(path)) as db:
                self.assertEqual(db.upgraded_from, 46)
                runs = db.runs
                self.assertEqual(runs.plan_document('text'), {
                    'version': 1, 'run_id': 'r-text', 'at': 5.5, 'size': 9, 'text': 'The plan.', 'superseded': False})
                self.assertEqual(runs.get_session('text')['plan_approval'],
                                 {'at': 5.5, 'taskId': 'r-text', 'text': 'The plan.', 'version': 1})
                cut = runs.plan_document('long')
                self.assertLessEqual(cut['size'], run_store.MOST_DOCUMENT_BYTES)
                self.assertGreater(cut['size'], run_store.MOST_DOCUMENT_BYTES - 6)
                self.assertTrue(cut['text'].startswith('\ufffd€') and cut['text'].endswith('€…'))
                approval = runs.get_session('long')['plan_approval']
                self.assertEqual((approval['version'], approval['text']), (1, '\x1b' + self.LONG))
                for name in ('empty', 'none', 'lost'):
                    with self.subTest(session=name):
                        self.assertIsNone(runs.plan_document(name))
                with db._get_conn() as conn:
                    after = {row[0]: row[1] for row in conn.execute('SELECT id, plan_approval FROM sessions')}
                for name in ('empty', 'none', 'lost'):
                    self.assertEqual(after[name], before[name])


if __name__ == '__main__':
    unittest.main()
