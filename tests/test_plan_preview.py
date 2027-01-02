"""What a person is told of the project's plan before a run and after it (step 25, WP-467: `AgentKind._previewed_plan`, the member `plan` of `runs/instructionsPreview` and `runs/instructions`, and
`nextWork` of `sessions/get`, `plan_work_store.next_of`): the note as the next run then has it, for an empty message, in full, in short and with no room; **Whole** where it does not fit; for a
session and for a tab that has none; beside a planner; that no host is asked and nothing is written; what the next run is for once its task is done, or why none would be made; and what a program
an agent started is told of it.
Scripted models only. No host and no display."""
import os
import shutil
import tempfile
import time
import unittest
import uuid
from unittest.mock import patch

import test_project_note_sent
from src import plan_work_store
from src.agent import plan as plans
from src.agent.project_note import BEGAN_HERE
from src.agent.request import send_params
from src.engine import calls
from src.engine import records as rec
from src.engine.errors import EngineError, ProjectPlanNotFoundError, ProjectPlanRefusedError
from src.engine.server import Caller
from src.providers.transport import Transport
from src.settings_policy import PLAN_FIRST
from src.settings_registry import AUTOCOMPACT, MAX_OUTPUT, NEAR_FULL

from test_agent_cost import CAPABLE, MOST
from test_agent_summary import summary
from test_project_news import WAITS
from test_project_note_later import LaterCase
from test_project_note_sent import ON
from test_project_plan_changes import END, tasks

ALL_TOOLS = (*ON, 'update_project_tasks')


class PreviewCase(LaterCase):
    long_one = test_project_note_sent.RoomTests.long_one

    def run_on(self, *args, **fields):
        task = super().run_on(*args, **fields)
        self.noted_last = (self.notes(task) or [None])[-1]
        return task

    def holds(self, name='small', details=None):
        """The catalogue holds the details of a model, as once a tab has shown it."""
        catalog, connection = self.context.services.catalog, self.context.connection(self.storage.get_host('a41d'))
        catalog._cache[(catalog.connection_key(connection), 'details', name, '')] = (time.monotonic(), details or self.extra[name])

    def rows(self):
        with self.db._get_conn() as conn:
            return {table: sorted(repr(tuple(row)) for row in conn.execute(f'SELECT * FROM "{table}"')) for table in
                    [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]}

    def preview(self, context=None, works=None, tools=ALL_TOOLS, prompt='-', model='small', **fields):
        """What the next run would be given, with nothing written and no host asked."""
        services, never, before, asked = self.context.services, AssertionError('asked'), self.rows(), len(self.calls)
        params = {**send_params(prompt, rec.target('a41d', model), tools=list(tools), context_id=context, **fields), **({'works': works} if works else {})}
        with patch.object(self.runtime.engine, 'write', side_effect=AssertionError('written')), \
                patch.object(services.catalog, 'models', side_effect=never) as models, \
                patch.object(services.catalog, '_request', side_effect=never) as request, \
                patch.object(Transport, 'response', side_effect=never) as sent:
            found = self.engine.instructions_preview(params)
        self.assertEqual([each.call_count for each in (models, request, sent)], [0] * 3)
        self.assertEqual((self.rows(), len(self.calls)), (before, asked))
        return found

    def next(self, context, **fields):
        return self.preview(context, **fields).get('plan')


class AsTheRunHasItTests(PreviewCase):
    def setUp(self):
        super().setUp()
        self.holds()

    def test_it_is_the_note_of_the_run(self):
        for purpose, number, sent in (('plan', None, None), ('task', 1, None), ('review', 2, None), ('task', 1, 'whole'), ('plan', None, 'sections')):
            with self.subTest(purpose=purpose, sent=sent):
                self.long()
                context = self.on(purpose, number, sent)
                for earlier in range(3):
                    told = self.next(context)
                    value = self.noted(self.ran(context, prompt=f'Do {earlier}.', tools=ALL_TOOLS))
                    self.assertEqual((told['text'], told['tokens']), (value['content'], value['tokens']))
                    self.assertEqual((told['sent'], told['sentAs'], told['short'], told['none'], told['goesOn'], told['everyAgent']),
                                     (sent or 'automatic', value['sentAs'], False, False, earlier > 0, value['everyAgent']))
                    self.assertEqual({key: told['room'][key] for key in ('context', 'instructions', 'tools', 'notes', 'output')},
                                     {key: value['room'][key] for key in ('context', 'instructions', 'tools', 'notes', 'output')})

    def test_it_says_as_the_run_s_does_that_the_plan_was_made_of_the_session_s_own(self):
        context = self.on()
        run = self.ran(context)
        self.db.runs.write_plan_document(context, run['id'], lambda _newest: '# Mine\n')
        self.engine.copy_session_plan({'contextId': context, 'name': 'Mine'})
        for first in (True, False):
            told = self.next(context)
            self.assertEqual((told['text'], BEGAN_HERE in told['text']), (self.noted(self.ran(context, tools=ALL_TOOLS))['content'], first))

    def test_in_short_and_with_no_room(self):
        for output, short, none in ((None, True, False), (4096 - 1900, True, True)):
            with self.subTest(output=output):
                self.long()
                self.kept(4096)
                self.holds()
                self.db.settings.clear(MAX_OUTPUT) if output is None else self.db.settings.set(MAX_OUTPUT, output)
                context = self.on('task', 1)
                told = self.next(context)
                task = self.ran(context, prompt='Do.', tools=ALL_TOOLS) if not none else self.is_done(self.run_on(context, END, tools=ALL_TOOLS))
                value = self.noted(task)
                self.assertEqual((told['short'], told['none'], value is None), (short, none, none))
                self.assertEqual(told['text'], '' if none else value['content'])
                if none:
                    self.assertGreater(told['tokens'], told['room']['context'] - sum(told['room'][key] or 0 for key in ('instructions', 'tools', 'conversation', 'output')) - 256)
                self.script.clear()

    def test_a_long_conversation_that_is_compacted_first(self):
        """In short, where Autocompact is off, and as much as there may be once the conversation is gone, where it is on; with no room beside it, in both."""
        self.db.settings.set(NEAR_FULL, 95)
        for room, without in ((200, 'short'), (-250, 'none')):
            with self.subTest(room=room):
                self.db.settings.set(AUTOCOMPACT, False)
                self.kept(131072)
                context, used = self.long_one()
                self.kept((used + room) * 100 // 88 if without == 'short' else used + 200 + 256 + 150)
                self.holds()
                self.db.settings.set(NEAR_FULL, 88 if without == 'short' else 95)
                off = self.next(context, tools=ON)
                self.db.settings.set(AUTOCOMPACT, True)
                on = self.next(context, tools=ON)
                self.assertEqual((on['compacts'], on['short'], on['none']), (True, False, False))
                self.assertEqual((off['compacts'], off['short'], off['none']), (False, True, False) if without == 'short' else (True, False, False))
                self.assertGreater(on['tokens'], off['tokens'] if without == 'short' else 0)
                value = self.notes(self.is_done(self.run_on(context, summary(), END)))[-1]
                self.assertEqual((value['short'], len(self.calls)), (False, 2))
        self.long()
        self.kept(4096)
        self.holds()
        self.db.settings.clear(MAX_OUTPUT)
        told = self.next(self.on('task', 1))  # there is none to compact
        self.assertEqual((told['compacts'], told['short'], told['none']), (False, True, False))

    def test_whole_where_it_does_not_fit(self):
        context = self.on('task', 1, 'whole')
        self.assertEqual([self.next(context)[key] for key in ('sent', 'sentAs')], ['whole', 'whole'])
        self.kept(8192)
        self.db.settings.set(MAX_OUTPUT, 200)
        self.holds()
        self.assertEqual([self.next(context)[key] for key in ('sent', 'sentAs', 'none')], ['whole', 'automatic', False])

    def test_earlier_notes_that_are_to_be_left_out(self):
        self.kept(4096)
        self.holds()
        self.db.settings.set(MAX_OUTPUT, 100)
        context = self.on('task', 1)
        self.ran(context, tools=ON)
        told = self.next(context, tools=ON)
        task = self.ran(context, tools=ON)
        self.assertEqual(len(self.left(task)), 1)
        self.assertEqual((told['text'], told['goesOn'], told['room']['notes']), (self.noted(task)['content'], False, 0))

    def test_a_tab_with_no_session(self):
        work = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work, True)
        self.db.folders.add(work)
        works = {'planId': self.one, 'planSent': 'sections', 'planWork': {'for': 'review', 'task': 1, 'revision': 1}}
        found = self.preview(works=works, project_id=self.project, folder=work)
        told = found['plan']
        self.assertEqual(told['text'], self.noted(self.ran(self.on('review', 1, 'sections'), tools=ALL_TOOLS, folder=work))['content'])
        self.assertEqual((told['sent'], told['planId'], told['number'], told['version']), ('sections', self.one, 1, 1))
        folder, = [part['text'] for part in found['parts'] if work in part['text']]
        self.assertIn('It is read-only', folder)
        plain = self.preview(project_id=self.project, folder=work)
        self.assertNotIn('plan', plain)
        self.assertNotIn('It is read-only', '\n'.join(part['text'] for part in plain['parts'] if work in part['text']))
        self.assertIn('Do what the user asks.', self.preview(works={**works, 'planWork': None}, project_id=self.project)['plan']['text'])

    def test_one_that_says_a_plan_it_may_not(self):
        works = {'planId': self.one, 'planSent': 'automatic', 'planWork': None}
        other = self.engine.put_project({'name': 'Other'})['project']['id']
        for plan, project in ((self.one, other), (str(uuid.uuid4()), self.project)):
            with self.assertRaises(ProjectPlanNotFoundError):
                self.preview(works={**works, 'planId': plan}, project_id=project)
        with self.assertRaises(EngineError):
            self.preview(self.on(), works=works)

    def test_none_is_told_with_the_switch_off_and_on_no_plan(self):
        self.assertIsNone(self.next(self.on(), tools=('kit_read',)))
        context = self.on()
        self.engine.update_session({'contextId': context, 'planId': None})
        self.assertIsNone(self.next(context))

    def test_details_that_are_not_held(self):
        self.context.services.catalog._cache.clear()
        told = self.next(self.on('task', 1))
        self.assertEqual((told['short'], told['none'], told['room']['context']), (True, False, None))

    def test_the_orchestrator_s_smaller_context_by_what_is_held(self):
        self.extra['plans'] = {'capabilities': CAPABLE, 'context_length': MOST, 'parameters': 'num_ctx                        65536'}
        self.kept(32768)
        self.holds()
        self.holds('plans')
        self.db.settings.bind_role('planner', 'a41d', 'plans')
        self.db.settings.set(PLAN_FIRST, True)
        found = self.preview(self.on(), tools=(*ON, plans.NAME))
        self.assertEqual((found['phase'], found['model'], found['plan']['room']['context']), ('planning', 'plans', 32768))

    def test_a_task_the_session_has_back(self):
        context = self.on()
        self.ran(context, tasks({'task': 2, 'status': 'in progress'}), END, tools=ALL_TOOLS)
        told = self.next(context)
        self.assertEqual(told['text'], self.noted(self.ran(context, tools=ALL_TOOLS))['content'])
        self.assertIn('Task 2, which this run holds', told['text'])

    def test_its_task_is_done(self):
        context = self.on('task', 1)
        self.ran(context, tasks({'task': 1, 'status': 'done', 'result': 'Did it.'}), END, tools=ALL_TOOLS)
        told = self.next(context)
        self.assertEqual(told['text'], self.noted(self.ran(context, tools=ALL_TOOLS))['content'])
        self.assertIn('Task 1, which this session worked on, is marked done.', told['text'])

    def test_the_sections_for_every_agent(self):
        """Those in the task's section are given with it; of a later note those that stand above count."""
        self.mark('testing', 'migration', 'last')
        context = self.on('task', 1)
        for _again in range(2):
            self.assertEqual(self.next(context)['everyAgent'], {'given': ['Testing', 'Migration', 'Last'], 'named': [], 'more': 0})
            self.assertEqual(self.noted(self.ran(context, tools=ALL_TOOLS))['everyAgent'], {'given': ['Testing', 'Migration', 'Last'], 'named': [], 'more': 0})
        self.kept(8192)
        self.holds()
        self.db.settings.set(MAX_OUTPUT, 200)
        context = self.on('task', 1)
        told = self.next(context, tools=ON)['everyAgent']
        self.assertEqual(told, {'given': ['Migration'], 'named': ['Testing', 'Last'], 'more': 0})
        self.assertEqual(told, self.noted(self.ran(context))['everyAgent'])


class SentTests(PreviewCase):
    def test_the_last_run_s_is_its_newest_note(self):
        context = self.on('task', 1)
        first = self.ran(context)
        second = self.ran(context)
        shown = self.engine.run_instructions({'contextId': context})
        self.assertEqual((shown['plan']['text'], shown['plan']['goesOn'], shown['plan']['none'], shown['plan']['tokens']),
                         (self.noted(second)['content'], True, False, self.noted(second)['tokens']))
        earlier = self.engine.run_instructions({'contextId': context, 'runId': first['id'], 'number': 1})
        self.assertEqual((earlier['plan']['text'], earlier['plan']['goesOn']), (self.noted(first)['content'], False))
        self.ran(context, tools=['kit_read'])
        self.assertNotIn('plan', self.engine.run_instructions({'contextId': context}))

    def test_a_note_of_an_earlier_build(self):
        """Part a3 kept neither what a note rests on nor the sections for every agent."""
        context = self.on('task', 1)
        value = self.noted(self.ran(context))
        old = {key: item for key, item in value.items() if key not in ('restsOn', 'everyAgent', 'whole', 'taskSection')}
        with patch.object(self.engine.instructions_store, 'plan_note', return_value=old):
            shown = self.engine.run_instructions({'contextId': context})['plan']
        self.assertEqual((shown['text'], shown['goesOn'], shown['compacts'], shown['everyAgent']), (value['content'], False, False, {'given': [], 'named': [], 'more': 0}))


class NextTests(PreviewCase):
    """What a session's next run is for is what `start` makes of it."""

    def next_work(self, context):
        return self.engine.get_session({'contextId': context}).get('nextWork')

    def said(self, context):
        found = self.next_work(context)
        return found['for'], (found.get('task') or {}).get('number'), found.get('done', False), found.get('refused')

    def goes(self, context):
        """The run the next message makes agrees with it."""
        said = self.said(context)
        try:
            task = self.ran(context)
        except ProjectPlanRefusedError:
            self.script.clear()
            self.assertIsNotNone(said[3])
            return said
        self.assertIsNone(said[3])
        work = self.db.plan_work.of_run(task['id'])
        self.assertEqual((work['purpose'], work['task']), (said[0], None if said[2] else said[1]))
        return said

    def test_for_the_plan_a_task_and_a_review(self):
        self.assertEqual([self.goes(self.on(*work)) for work in (('plan',), ('task', 1), ('review', 2))],
                         [('plan', None, False, None), ('task', 1, False, None), ('review', 2, False, None)])
        self.assertEqual((self.next_work(self.on('task', 1))['task']['text'], self.next_work(self.on('task', 1))['task']['revision']), ('Keep the orders.', 1))

    def test_a_reviewed_task_is_read_once(self):
        context = self.on('review', 2)
        with patch.object(plan_work_store, 'one', side_effect=plan_work_store.one) as read:
            self.assertEqual(self.said(context), ('review', 2, False, None))
        self.assertEqual(read.call_count, 1)

    def test_a_task_that_became_something_else_between_two_runs(self):
        for change, said in (({'status': 'done'}, ('plan', 1, True, None)), ({'out': True}, ('task', 1, False, 'Task 1 of the plan was taken out.'))):
            with self.subTest(change=change):
                self.long()
                context = self.on('task', 1)
                self.ran(context)
                self.set(1, **change)()
                self.assertEqual(self.goes(context), said)
        self.long()
        context = self.on('task', 1)
        self.set(1, status='done')()
        self.assertEqual(self.goes(context), ('task', 1, False, 'Task 1 is marked done.'))  # no run of the session began it
        self.set(1, out=True)()
        self.assertEqual(self.goes(self.on('review', 2))[3], None)

    def test_one_reworded_goes_by_the_revision_the_tab_shows(self):
        context = self.on('task', 1)
        self.ran(context)
        self.set(1, text='Keep them all.')()
        self.assertEqual(self.said(context), ('task', 1, False, None))
        with self.assertRaises(ProjectPlanRefusedError):  # a message that names none goes by what the last run had
            self.run_on(context, END)
        self.script.clear()
        for _again in range(2):
            self.assertEqual(self.noted(self.ran(context, task_revision=self.next_work(context)['task']['revision']))['task'], 1)

    def test_one_that_another_holds_and_a_finished_plan(self):
        self.db.settings.set('approval.write', 'always')
        mine, other = self.on('task', 1), self.on('task', 1)
        task = self.run_on(mine, WAITS)
        self.assertEqual(self.said(mine), ('task', 1, False, None))  # its own run holds it
        self.assertIn('Another agent is at work on task 1', self.said(other)[3])
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], *rec.TERMINAL)
        self.db.project_plans.change(self.one, finished=True)
        self.assertIn('is marked as finished', self.goes(other)[3])

    def test_who_is_told(self):
        context = self.on('task', 1)
        session = self.engine.get_session({'contextId': context})
        for marked in (True, False):
            caller = Caller('command', 'command', marked, 1)
            self.assertEqual('nextWork' in calls._unplanned(caller, session), not marked)
            self.assertEqual(calls._unplanned(caller, {'id': 'd', 'planWork': {}, 'planTaskWas': {}}), {'id': 'd'} if marked else {'id': 'd', 'planWork': {}, 'planTaskWas': {}})
            kept = {'id': 'd', 'settings': {'system': 'Be brief.', rec.DRAFT_CARRIES: [1], rec.DRAFT_REVIEWS: True}}
            self.assertEqual(calls._unplanned(caller, kept)['settings'], {'system': 'Be brief.'} if marked else kept['settings'])
        self.assertNotIn('nextWork', self.engine.update_session({'contextId': context, 'title': 'B'}))
        self.assertIsNone(self.next_work(self.ran_plain()))

    def ran_plain(self):
        context = str(uuid.uuid4())
        self.db.runs.create_session(context, 'agent', 'A')
        return context


if __name__ == '__main__':
    unittest.main()
