"""The person's comments on a project plan that no agent read (step 25, WP-471b, `project_comment_store`): added, changed and removed, all or nothing, each with an id that is another with each
change; over a restart, over their bounds, and gone with their plan; a database of version 72 upgraded; and the call on them, in both forms of the engine (`engine_modes`), what the windows
are told of it, and which agents at work on the plan take a message (`takesMessage`), as sending one to each shows; and the comments sent to one: on their way, read, there again where it ended
before, over a pause and a restart, and refused; and those a new agent's first message carries. Who may make the calls is `test_project_plan_calls`', and the message they are sent as `test_plan_comments`'. No host and no display; every wait has a
deadline."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import engine_modes
from engine_kind import WAIT, Gate, until
from src import database, plan_comments, project_comment_store
from src.agent.player import RecipeKind
from src.agent.request import steer_params
from src.engine import engine as engine_module
from src.engine import events as ev
from src.engine import own
from src.engine import records as rec
from src.engine.engine import Holder
from src.engine.errors import (ClientNotPermittedError, EngineError, InvalidParamsError, ProjectPlanNotFoundError, ProjectPlanRefusedError, TaskNotFoundError,
                               UnsupportedOperationError)
from src.plan_comments import LONGEST, comment
from src.project_comment_store import MOST_CHARACTERS, MOST_COMMENTS, CommentTooLong, NoSuchVersion, TooManyComments
from src.project_store import PlanGone
from test_engine import answer, asking, finishing, user
from test_project_calls import AGENT as RECORD, ProjectCase
from test_project_plan_calls import PlanCallCase as Calls
from test_project_plan_store import PlanCase
from test_recipe_run import prompted, steps
from test_task_holds import HoldCase


def said(text='Why?', quote='', heading='', version=1, **more):
    return {'diagram': False, 'named': False, **comment(quote, heading, version, text, **more)}


class UpgradeTests(PlanCase):
    def setUp(self):
        with patch.object(database, 'MIGRATIONS', database.MIGRATIONS[:41]):
            super().setUp()

    def test_a_store_of_version_72_is_as_it_was_and_has_no_comment(self):
        self.assertEqual(self.rows(self.db, 'PRAGMA user_version'), [(72,)])
        plan = self.plans.make(self.project, 'Store')
        self.write(plan, '# One\n')
        self.db.project_texts.keep(plan, 'Two', 1, None)
        before = {table: self.rows(self.db, f'SELECT * FROM {table}') for table in ('projects', 'project_plans', 'project_plan_versions', 'project_tasks', 'project_plan_texts')}
        self.db.close()
        db = self.open()
        self.assertEqual((db.upgraded_from, self.rows(db, 'PRAGMA user_version')), (72, [(database.target_version(),)]))
        self.assertEqual(({table: self.rows(db, f'SELECT * FROM {table}') for table in before}, db.project_comments.all(plan)), (before, ([], False)))
        db.project_comments.change(plan, [said()])
        self.assertEqual([each['text'] for each in db.project_comments.all(plan)[0]], ['Why?'])


class CommentTests(PlanCase):
    def setUp(self):
        super().setUp()
        self.comments, self.plan = self.db.project_comments, self.plans.make(self.project, 'Store')
        self.write(self.plan, '# One\n')

    def texts(self, plan=None):
        return [each['text'] for each in self.comments.all(plan or self.plan)[0]]

    def test_they_are_added_changed_and_removed_the_oldest_first_and_over_a_restart(self):
        first, diagram = said('One', 'the store', 'Tables'), said('Two', 'store', diagram=True, named=True)
        found, changed = self.comments.change(self.plan, [first, diagram], at=5.0)
        self.assertEqual((changed, [{**each, 'id': None} for each in found]), (True, [{**first, 'id': None, 'at': 5.0, 'place': 1, 'sent': None}, {**diagram, 'id': None, 'at': 5.0, 'place': 2, 'sent': None}]))
        one, two = (each['id'] for each in found)
        found, _changed = self.comments.change(self.plan, [said('Three')], [{**first, 'id': one, 'text': 'One again'}], at=6.0)
        self.assertEqual([(each['text'], each['at']) for each in found], [('One again', 5.0), ('Two', 5.0), ('Three', 6.0)])  # it keeps its place
        self.assertEqual(len({one, *(each['id'] for each in found)}), 4)  # and has another id
        self.assertEqual(self.comments.change(self.plan, remove=[two, 99])[1], True)
        self.db.close()
        self.assertEqual([each['text'] for each in self.open().project_comments.all(self.plan)[0]], ['One again', 'Three'])

    def test_one_that_was_changed_or_removed_since_is_changed_into_a_new_one_and_removed_as_it_was_alone(self):
        (one, two), _changed = self.comments.change(self.plan, [said('One'), said('Two')])
        self.comments.change(self.plan, changed=[{**one, 'text': 'By one window'}], remove=[two['id']])
        self.comments.change(self.plan, changed=[{**one, 'text': 'By another'}, {**two, 'text': 'Two again'}])
        self.assertEqual(self.texts(), ['By one window', 'By another', 'Two again'])
        self.assertFalse(self.comments.change(self.plan, remove=[one['id'], two['id']])[1])  # what was sent is there no longer: no other goes for it
        self.assertEqual(len(self.texts()), 3)
        (again,), _changed = self.comments.change(self.plan, [said('Four')], remove=[each['id'] for each in self.comments.all(self.plan)[0]])
        self.assertGreater(again['id'], two['id'])

    def test_one_that_is_there_word_for_word_is_not_added_again(self):
        self.assertTrue(self.comments.change(self.plan, [said('One', 'the store')])[1])
        self.assertFalse(self.comments.change(self.plan, [said('One', 'the store')])[1])
        for each in (said('One', 'the store', version=1, heading='Tables'), said('One', 'the store', diagram=True), said('One')):
            self.assertTrue(self.comments.change(self.plan, [each])[1])
        one = self.comments.all(self.plan)[0][0]
        self.assertFalse(self.comments.change(self.plan, changed=[one])[1])
        self.comments.change(self.plan, changed=[{**one, 'text': 'Two'}])
        self.assertFalse(self.comments.change(self.plan, changed=[{**one, 'text': 'Two'}])[1])  # the same change asked for once more
        self.assertEqual(self.texts(), ['Two', 'One', 'One', 'One'])

    def test_over_a_bound_nothing_is_changed(self):
        self.comments.change(self.plan, [said('x' * MOST_CHARACTERS, 'q' * LONGEST)])
        kept, _read = self.comments.all(self.plan)
        for each, field in ((said('x' * (MOST_CHARACTERS + 1)), 'text'), ({**said(), 'quote': 'x' * (LONGEST + 1)}, 'quote'), ({**said(), 'heading': 'x' * (LONGEST + 1)}, 'heading')):
            with self.subTest(field=field), self.assertRaises(CommentTooLong) as raised:
                self.comments.change(self.plan, [said('Two'), each], remove=[kept[0]['id']])
            self.assertEqual(raised.exception.field, field)
        with self.assertRaises(NoSuchVersion):
            self.comments.change(self.plan, [said('Two'), said('Three', version=2)], remove=[kept[0]['id']])
        self.assertEqual(self.comments.all(self.plan)[0], kept)
        self.comments.change(self.plan, [said(f'Number {number}') for number in range(MOST_COMMENTS - 1)])
        with self.assertRaises(TooManyComments):
            self.comments.change(self.plan, [said('One more')])
        gone = {**kept[0], 'id': 9999, 'text': 'Written again'}
        with self.assertRaises(TooManyComments):
            self.comments.change(self.plan, changed=[gone])
        self.comments.change(self.plan, changed=[{**kept[0], 'text': 'Written again'}])
        self.assertEqual((len(self.texts()), self.texts()[0]), (MOST_COMMENTS, 'Written again'))
        self.comments.change(self.plan, [said('One more')], remove=[self.comments.all(self.plan)[0][1]['id']])
        self.assertEqual((MOST_COMMENTS, MOST_CHARACTERS, own.PLAN_COMMENTS), (200, 4000, MOST_COMMENTS))

    def test_they_go_with_their_plan_and_with_its_project_and_stay_as_their_version_goes(self):
        other = self.plans.make(self.other, 'Other')
        self.write(other, '# One\n')
        for plan in (self.plan, other):
            self.comments.change(plan, [said()])
        with self.db._get_conn() as conn:
            conn.execute('DELETE FROM project_plan_versions WHERE plan_id=?', (other,))
            conn.commit()
        self.write(other, '# Two\n')
        self.assertEqual(self.texts(other), ['Why?'])
        self.assertTrue(self.plans.delete(self.plan))
        self.assertEqual(self.rows(self.db, 'SELECT plan_id FROM project_plan_comments'), [(other,)])
        self.projects.delete(self.other)
        self.assertEqual(self.rows(self.db, 'SELECT plan_id FROM project_plan_comments'), [])
        with self.assertRaises(PlanGone):
            self.comments.change(self.plan, [said()])


class CommentCallTests(Calls):
    def setUp(self):
        super().setUp()
        self.project = self.put(name='Heron')['id']
        self.one = self.plan(self.project)
        self.write(self.one, 'First')

    def change(self, **changes):
        return self.call('change_plan_comments', {'id': self.one, **changes})['comments']

    def test_they_are_changed_in_one_call_read_with_the_plan_and_told(self):
        self.assertEqual(self.get(self.one)['comments'], [])
        notices = engine_modes.heard(self.engine, WAIT)
        one, two = self.change(add=[said(' <b>Why\x07</b>? ', 'First'), {**said('And "this"?', 'x'), 'named': True}])
        self.assertEqual((one['text'], one['quote'], one['version'], two['named']), ('<b>Why\ufffd</b>?', 'First', 1, False))  # cleaned, and named a diagram alone
        self.assertEqual(self.get(self.one)['comments'], [one, two])
        three = {name: value for name, value in one.items() if name not in ('at', 'sentTo')}
        found = self.change(change=[{**three, 'text': 'How?'}], remove=[two['id']], add=[said('Last')])
        self.assertEqual([each['text'] for each in found], ['How?', 'Last'])
        self.assertEqual(self.change(remove=[two['id']]), found)
        self.assertEqual(self.change(add=[said('Last')]), found)
        last = self.plan(self.project, 'Last')
        until(lambda: any(last in each['planIds'] for each in self.told(notices)), WAIT)
        self.assertEqual([each['planIds'] for each in self.told(notices)], [[self.one], [self.one], [last]])  # twice, and not for what changed nothing
        self.assertNotIn('comments', self.call('list_project_plans', {'projectId': self.project, 'overview': True})['plans'][0])

    def test_the_refusals_are_in_words_and_nothing_is_changed(self):
        for name, params in (('add', [said('')]), ('add', [said(' \n')]), ('add', [{'text': 'x'}]), ('change', [said()]), ('remove', ['x']), ('add', [{**said(), 'quote': 'x' * (LONGEST + 1)}]),
                             ('add', [said(version=2)]), ('add', [said()] * (MOST_COMMENTS + 1))):
            with self.subTest(name=name, params=str(params)[:60]):
                self.refusal(InvalidParamsError, 'change_plan_comments', {'id': self.one, name: params})
        self.refusal(InvalidParamsError, 'change_plan_comments', {'id': self.one})
        self.refusal(ProjectPlanNotFoundError, 'change_plan_comments', {'id': 'gone', 'add': [said()]})
        refused = self.refusal(ProjectPlanRefusedError, 'change_plan_comments', {'id': self.one, 'add': [said(), said('x' * (MOST_CHARACTERS + 1))]})
        self.assertEqual((refused.message, refused.data), ('This comment has 4001 characters, and a comment may have at most 4000, so nothing was saved.',
                                                           {'field': 'text', 'reason': 'long', 'size': 4001, 'most': 4000}))
        with patch.object(project_comment_store, 'MOST_COMMENTS', 1):
            refused = self.refusal(ProjectPlanRefusedError, 'change_plan_comments', {'id': self.one, 'add': [said(), said('Two')]})
        self.assertEqual((refused.message, refused.data), ('A plan may have at most 200 comments that no agent has read, so nothing was saved. Send or remove some first.',
                                                           {'reason': 'manyComments', 'most': 200}))
        self.assertEqual(self.get(self.one)['comments'], [])


def steering(context):
    """Take what was sent to the run, as an agent does before each request."""
    context.steering()


class SendCase(HoldCase):
    def said(self, *texts):
        """These comments on the plan, as they are there."""
        return self.call('change_plan_comments', {'id': self.one, 'add': [said(each) for each in texts]})['comments'][-len(texts):]

    def send(self, task_id, *comments):
        return self.call('send_plan_comments', {'id': self.one, 'comments': [each['id'] for each in comments], 'taskId': task_id, 'text': 'Look.'})['comments']

    def sent(self):
        """Of each comment there is, by its text, the run it was sent to and whether it is on its way there; None for one not sent."""
        return {each['text']: each['sentTo'] and (each['sentTo']['taskId'], each['sentTo']['onItsWay']) for each in self.get(self.one)['comments']}

    def reading(self, context_id):
        """(a run at work in the session, what lets it read what was sent to it, what lets it end after that)."""
        reads, ends = Gate(), Gate()
        for gate in (reads, ends):
            self.addCleanup(gate.open)
        run = self.begin_in(context_id, [reads, steering, ends, finishing])
        reads.wait_reached()
        return run, reads, ends

    def ended_unread(self, *texts):
        """A run that has ended, and was sent these comments before and read none."""
        gate = Gate()
        self.addCleanup(gate.open)
        run = self.begin_in(self.on(2), [gate, finishing])
        gate.wait_reached()
        if texts:
            self.send(run, *self.said(*texts))
        gate.open()
        self.reach(run, rec.COMPLETED)
        return run

    def rows(self, query):
        with self.db._get_conn() as conn:
            return [tuple(row) for row in conn.execute(query)]

    def engine_inside(self):
        return getattr(self.engine, 'inner', self.engine)


class TakesMessageTests(SendCase):
    """Which workers take a message, as the plan says it and as sending one shows."""

    def takes(self, context_id):
        """What the plan says of the session's run, which is what sending to it shows."""
        found = next(each for each in self.get(self.one)['workers'] if each['contextId'] == context_id)
        listed = next((each for each in self.call('list_project_plans', {'projectId': self.project, 'overview': True})['plans'][0]['workers'] if each['contextId'] == context_id), None)
        self.assertEqual(listed, found if found['taskId'] is not None else None)
        if found['taskId'] is None:
            self.assertFalse(found['takesMessage'])
            return None
        try:
            self.engine.send(steer_params(found['taskId'], context_id, 'Comments.'))
        except EngineError:
            self.assertFalse(found['takesMessage'])
            return False
        self.assertTrue(found['takesMessage'])
        return True

    def at_gate(self, context_id):
        gate = Gate()
        self.addCleanup(gate.open)
        run = self.begin_in(context_id, [gate, finishing])
        gate.wait_reached()
        return run, gate

    def test_one_at_work_takes_one_a_reviewer_too_and_none_that_waits_is_paused_or_has_ended(self):
        works, reviews, asks, pauses, idle = self.on(1), self.on(2, 'review'), self.on(3), self.on(), self.on(2)
        (run, gate), _other = self.at_gate(works), self.at_gate(reviews)
        for context_id, reason in ((asks, 'question'), (pauses, ev.PAUSED)):
            self.reach(self.begin_in(context_id, [asking((reason, 'Which?'))]), rec.INPUT_REQUIRED)
        self.assertEqual([self.takes(each) for each in (works, reviews, asks, pauses, idle)], [True, True, False, False, None])
        gate.open()
        self.reach(run, rec.COMPLETED)
        self.assertIsNone(self.takes(works))

    def test_one_in_the_queue_takes_none_until_it_begins(self):
        gate = Gate()
        self.addCleanup(gate.open)
        run, context_id, go = self.queued()
        self.kinds['agent'].script(context_id, [[gate, finishing]])
        self.assertFalse(self.takes(context_id))
        go()
        gate.wait_reached()
        self.assertTrue(self.takes(context_id))
        gate.open()
        self.reach(run, rec.COMPLETED)

    def test_one_of_a_kind_that_takes_none_or_that_is_being_stopped_takes_none(self):
        context_id, kind = self.on(1), self.kinds['agent']
        run, _gate = self.at_gate(context_id)
        for document, takes in ((steps(('kit_read', {'key': 'a'})), False), (prompted('Tidy.'), True)):
            with self.subTest(takes=takes), patch.object(kind, 'steers', lambda record, document=document: RecipeKind.steers(kind, {**record, 'document': document})):
                self.assertEqual(self.takes(context_id), takes)
        self.engine.cancel_task({'id': run})
        self.assertIn(self.takes(context_id), (False, None))

    def test_one_that_uses_a_chatgpt_plan_by_another_connection_takes_none_of_this_one(self):
        run, _gate = self.at_gate(self.on(1))
        engine, one = self.engine_inside(), self.said('One')[0]['id']
        mine, kept = next(iter(engine._attached), None), engine._runs[run].plan_access
        self.addCleanup(setattr, engine._runs[run], 'plan_access', kept)
        for bound, holder, takes in ((True, Holder('window'), False), (False, Holder('window'), True), (True, mine, True)):
            with self.subTest(bound=bound, takes=takes):
                engine._runs[run].plan_access = SimpleNamespace(bound=bound, holder=holder)
                self.assertEqual(self.takes(self.task(run)['contextId']), takes)
                if not takes:
                    self.refusal(ClientNotPermittedError, 'send_plan_comments', {'id': self.one, 'comments': [one], 'taskId': run, 'text': 'Look.'})
                    self.assertEqual(self.sent(), {'One': None})
        engine._runs[run].plan_access = kept


class SendingTests(SendCase):
    """Comments that are sent to a run: on their way, read, or there again as it ended before (`projectPlans/sendComments`)."""

    def test_they_are_on_their_way_until_the_run_reads_them_and_are_then_gone(self):
        context_id = self.on(1)
        run, reads, ends = self.reading(context_id)
        one, two = self.said('One', 'Two')
        notices = engine_modes.heard(self.engine, WAIT)
        found = self.call('send_plan_comments', {'id': self.one, 'comments': [one['id']], 'taskId': run, 'text': 'About the plan: One'})['comments']
        going = {'taskId': run, 'contextId': context_id, 'title': 'A', 'onItsWay': True}
        self.assertEqual(found, [{**one, 'sentTo': going}, two])
        self.assertEqual(self.get(self.one)['comments'], found)
        for name, params in (('change_plan_comments', {'remove': [one['id'], two['id']]}), ('change_plan_comments', {'add': [said('Three')], 'change': [{'id': one['id'], **said('1')}]}),
                             ('send_plan_comments', {'comments': [two['id'], one['id']], 'taskId': run, 'text': 'Again.'})):
            with self.subTest(name=name, params=params):
                refused = self.refusal(ProjectPlanRefusedError, name, {'id': self.one, **params})
                self.assertEqual((refused.message, refused.data), {
                    'change_plan_comments': ('This comment is on its way to an agent, so it can be neither changed nor removed.', {'reason': 'commentOnItsWay'}),
                    'send_plan_comments': ('The comments have changed since, so none was sent. Look at them again.', {'reason': 'commentsMoved'})}[name])
                self.assertEqual(self.get(self.one)['comments'], found)
        reads.open()
        ends.wait_reached()
        self.assertEqual((self.get(self.one)['comments'], self.rows('SELECT text, run_id FROM project_plan_comments')), ([two], [('Two', None)]))
        until(lambda: len(self.told(notices)) >= 2, WAIT)
        self.assertEqual([each['planIds'] for each in self.told(notices)][:2], [[self.one]] * 2)  # as they were sent, and as they were read
        ends.open()
        self.reach(run, rec.COMPLETED)
        self.assertEqual((self.rows("SELECT content FROM messages WHERE role='user' ORDER BY position"), self.sent()), ([('Go',), ('About the plan: One',)], {'Two': None}))

    def test_a_run_that_ends_before_it_reads_them_leaves_them_to_be_sent_again(self):
        def raising(context):
            raise RuntimeError('broken')
        for last, state in ((finishing, rec.COMPLETED), (raising, rec.FAILED), (None, rec.CANCELED)):
            with self.subTest(state=state):
                gate, context_id = Gate(), self.on(1)
                self.addCleanup(gate.open)
                run = self.begin_in(context_id, [gate, last or finishing])
                gate.wait_reached()
                one, = self.said('One')
                self.send(run, one)
                self.assertEqual(self.sent(), {'One': (run, True)})
                notices = engine_modes.heard(self.engine, WAIT)
                if last is None:
                    self.engine.cancel_task({'id': run})
                gate.open()
                self.reach(run, state)
                until(lambda: [self.one] in [each['planIds'] for each in self.told(notices)], WAIT)
                self.assertEqual(self.get(self.one)['comments'], [{**one, 'sentTo': {'taskId': run, 'contextId': context_id, 'title': 'A', 'onItsWay': False}}])
                other, reads, ends = self.reading(self.on(2))
                self.send(other, one)
                self.assertEqual(self.sent(), {'One': (other, True)})
                reads.open()
                ends.wait_reached()
                self.assertEqual(self.sent(), {})
                ends.open()
                self.reach(other, rec.COMPLETED)

    def test_one_that_came_back_is_changed_and_removed_as_any(self):
        run = self.ended_unread('One', 'Two')
        one, two = self.get(self.one)['comments']
        found = self.call('change_plan_comments', {'id': self.one, 'change': [{'id': one['id'], **said('Another')}], 'remove': [two['id']]})['comments']
        self.assertEqual([(each['text'], each['sentTo']) for each in found], [('Another', None)])
        self.assertEqual(self.task(run)['status']['state'], rec.COMPLETED)

    def test_what_a_run_that_was_deleted_did_not_read_is_there_again_and_told(self):
        gate, context_id = Gate(), self.on()
        self.addCleanup(gate.open)
        run = self.begin_in(context_id, [gate, finishing])
        gate.wait_reached()
        self.send(run, *self.said('One'))
        gate.open()
        self.reach(run, rec.COMPLETED)
        self.update(context_id, planId=None)  # so that the plan is told for the comment alone
        notices = engine_modes.heard(self.engine, WAIT)
        self.engine.delete_session({'contextId': context_id})
        until(lambda: self.told(notices), WAIT)
        self.assertEqual(self.get(self.one)['comments'][0]['sentTo'], {'taskId': run, 'contextId': None, 'title': None, 'onItsWay': False})

    def test_the_plan_is_told_as_a_run_that_works_on_none_ends_without_reading_them(self):
        gate = Gate()
        self.addCleanup(gate.open)
        run = self.begin_in(self.on(plan=False), [gate, finishing])
        gate.wait_reached()
        self.send(run, *self.said('One'))
        notices = engine_modes.heard(self.engine, WAIT)
        gate.open()
        self.reach(run, rec.COMPLETED)
        until(lambda: self.told(notices), WAIT)
        self.assertEqual(self.sent(), {'One': (run, False)})

    def test_over_a_pause_they_are_read_as_it_is_taken_or_wait_for_the_run_to_end(self):
        for reads, left in ((True, {}), (False, None)):
            with self.subTest(reads=reads):
                gate, context_id = Gate(), self.on(1)
                self.addCleanup(gate.open)
                run = self.begin_in(context_id, [gate, *([steering] if reads else []), asking((ev.PAUSED, 'Paused.'))], [finishing])
                gate.wait_reached()
                self.send(run, *self.said('One'))
                gate.open()
                task = self.reach(run, rec.INPUT_REQUIRED)
                self.assertEqual(self.sent(), {'One': (run, True)} if left is None else left)
                item, = self.stored(run)[-1][1]['outcome']['interrupts']
                self.engine.send(answer(run, [ev.resume_entry(item['id'])], int(task['generation'])))
                self.reach(run, rec.COMPLETED)
                self.assertEqual(self.sent(), {'One': (run, False)} if left is None else left)

    def test_a_refusal_sends_nothing_and_leaves_none_on_its_way(self):
        run, _reads, _ends = self.reading(self.on(1))
        over, waits = self.ended_unread(), self.begin_in(self.on(3), [asking(('question', 'Which?'))])
        self.reach(waits, rec.INPUT_REQUIRED)
        one, two = self.said('One', 'Two')
        for task_id, error in ((over, UnsupportedOperationError), (waits, InvalidParamsError), ('none', TaskNotFoundError)):
            with self.subTest(error=error):
                notices = engine_modes.heard(self.engine, WAIT)
                self.refusal(error, 'send_plan_comments', {'id': self.one, 'comments': [one['id'], two['id']], 'taskId': task_id, 'text': 'Look.'})
                self.assertEqual(self.get(self.one)['comments'], [one, two])
                until(lambda: self.told(notices), WAIT)  # for whoever read the plan meanwhile
        new, = self.call('change_plan_comments', {'id': self.one, 'change': [{'id': one['id'], **said('Another')}]})['comments'][:1]
        generation = self.task(run)['generation']
        refused = self.refusal(ProjectPlanRefusedError, 'send_plan_comments', {'id': self.one, 'comments': [one['id'], two['id']], 'taskId': run, 'text': 'Look.'})
        self.assertEqual((refused.data, self.get(self.one)['comments'], self.task(run)['generation']), ({'reason': 'commentsMoved'}, [new, two], generation))
        for params in ({'comments': []}, {'text': ' '}, {'comments': ['x']}):
            self.refusal(InvalidParamsError, 'send_plan_comments', {'id': self.one, 'comments': [two['id']], 'taskId': run, 'text': 'Look.', **params})
        self.refusal(ProjectPlanNotFoundError, 'send_plan_comments', {'id': 'gone', 'comments': [two['id']], 'taskId': run, 'text': 'Look.'})
        self.assertEqual(self.sent(), {'Another': None, 'Two': None})

    def test_what_was_read_and_not_taken_away_goes_as_the_plan_is_read(self):
        run, reads, ends = self.reading(self.on(1))
        self.send(run, *self.said('One'))
        with patch.object(engine_module.Engine, '_comments_read', side_effect=RuntimeError('ended there')), self.assertLogs('src.engine.engine', 'ERROR'):
            reads.open()
            ends.wait_reached()
        self.assertEqual(len(self.rows('SELECT id FROM project_plan_comments')), 1)
        self.assertEqual((self.sent(), self.rows('SELECT id FROM project_plan_comments')), ({}, []))


class CarriedTests(SendCase):
    """Those a new agent's first message was made of (WP-472): kept with the plan until the run is stored, and marked in that transaction."""

    def starts(self, text, ids, *stretches, work=None):
        """A run that makes its session, of a draft on the plan, whose message carries comments of these ids; its id."""
        self.drafts = getattr(self, 'drafts', 0) + 1
        draft, context_id = f'draft{self.drafts}', f'session{self.drafts}'
        self.call('save_draft', {'draft': {'id': draft, 'mode': 'agent', 'revision': 1, 'text': text, 'projectId': self.project, 'planId': self.one, **({'planWork': work} if work else {})}})
        self.kinds['agent'].script(context_id, list(stretches))
        message = {**user(text, context_id), 'metadata': rec.start_metadata((draft, 1), None, self.project, None, ids)}
        return self.engine.send(rec.send_params(message, RECORD))['id']

    def message(self, *comments):
        """The message that a new agent's tab is opened with."""
        return plan_comments.project_message(list(comments), 1, '', 1, 'One')

    def test_they_are_on_their_way_as_the_run_is_stored_and_gone_as_it_begins_but_for_those_that_did_not_go(self):
        went, other, left = self.said('Shorter.', 'Why?', 'And when?')
        self.call('change_plan_comments', {'id': self.one, 'change': [{'id': other['id'], **said('Why not?')}]})
        go = self.busy()
        notices = engine_modes.heard(self.engine, WAIT)
        run = self.starts(self.message(went, other) + '\n\nAnd when?', [went['id'], other['id'], left['id'], 99], [finishing])  # the third was taken out of it
        self.assertEqual(self.sent(), {'Shorter.': (run, True), 'Why not?': None, 'And when?': None})
        self.assertNotIn(rec.CARRIED, json.dumps(self.stored(run)) + json.dumps(self.task(run)))
        until(lambda: self.told(notices), WAIT)
        # Another message that carries one that is on its way leaves that where it is.
        second = self.starts(self.message(went), [went['id']], [finishing])
        self.assertEqual(self.sent()['Shorter.'], (run, True))
        go()
        for each in (run, second):
            self.reach(each, rec.COMPLETED)
        self.assertEqual(self.sent(), {'Why not?': None, 'And when?': None})

    def test_of_two_with_the_same_words_the_one_that_was_taken_out_of_the_message_stays(self):
        one, two = self.call('change_plan_comments', {'id': self.one, 'add': [said('Why?', 'the orders'), said('Why?', 'the goods')]})['comments']
        run = self.starts(self.message(two), [one['id'], two['id']], [finishing])
        self.reach(run, rec.COMPLETED)
        self.assertEqual([each['quote'] for each in self.get(self.one)['comments']], ['the orders'])
        short, long = self.said('Shorter.', 'Shorter.\nAnd clearer.')
        self.reach(self.starts(self.message(long), [short['id'], long['id']], [finishing]), rec.COMPLETED)
        self.assertEqual([each['text'] for each in self.get(self.one)['comments']], ['Why?', 'Shorter.'])

    def test_once_read_they_are_gone_for_good_also_where_the_session_is_deleted_before_anybody_read_the_plan(self):
        one, = self.said('One')
        run = self.starts(self.message(one), [one['id']], [finishing])
        self.reach(run, rec.COMPLETED)
        until(lambda: not self.rows('SELECT id FROM project_plan_comments'), WAIT)
        self.engine.delete_session({'contextId': self.task(run)['contextId']})
        self.assertEqual(self.sent(), {})
        # Stopped in the queue, its session has the message too.
        two, = self.said('Two')
        go = self.busy()
        run = self.starts(self.message(two), [two['id']], [finishing])
        self.engine.cancel_task({'id': run})
        until(lambda: not self.rows('SELECT id FROM project_plan_comments'), WAIT)
        go()

    def test_of_a_run_that_is_not_made_none_is_marked(self):
        one, = self.said('One')
        gate = Gate()
        self.addCleanup(gate.open)
        self.begin_in(self.on(1), [gate, finishing])
        gate.wait_reached()
        before = self.counts()
        with self.assertRaises(ProjectPlanRefusedError) as caught:
            self.starts(self.message(one), [one['id']], [finishing], work={'for': 'task', 'task': 1})
        self.assertEqual((caught.exception.data['reason'], self.sent()), ('taskHeld', {'One': None}))
        self.assertEqual(self.counts()[:1], before[:1])

    def test_what_says_it_is_a_start_of_the_window_s_and_well_formed(self):
        one, = self.said('One')
        run, _reads, _ends = self.reading(self.on(2))
        for ids in ([], [0], ['x'], 'x', [one['id']] * (rec.MOST_CARRIED + 1)):
            with self.subTest(ids=str(ids)[:20]):
                self.refusal(InvalidParamsError, 'send', rec.send_params({**user('One'), 'metadata': {rec.EXT: {rec.CARRIED: ids}}}, RECORD))
        carries = {rec.EXT: {rec.CARRIED: [one['id']]}}
        self.refusal(InvalidParamsError, 'send', rec.send_params({**user('One'), 'taskId': run, 'metadata': carries}))
        with self.assertRaises(InvalidParamsError) as caught:
            self.engine_inside().send(rec.send_params({**user('One'), 'metadata': carries}, RECORD), holder=Holder('command'))
        self.assertIn(rec.CARRIED, caught.exception.message)
        self.assertEqual((self.sent(), rec.MOST_CARRIED), ({'One': None}, MOST_COMMENTS))


class RestartTests(SendCase):
    def test_over_a_restart_what_was_on_its_way_is_there_again_and_what_was_read_is_gone(self):
        (first, reads, ends), (second, _reads, _ends) = self.reading(self.on(1)), self.reading(self.on(2))
        one, two, _three = self.said('One', 'Two', 'Three')
        self.send(first, one)
        self.send(second, two)
        reads.open()
        ends.wait_reached()
        self.assertEqual(self.sent(), {'Two': (second, True), 'Three': None})
        self.restart()
        self.assertEqual(self.sent(), {'Two': (second, False), 'Three': None})


del HoldCase, SendCase
engine_modes.over_socket(globals(), ProjectCase, {})

if __name__ == '__main__':
    unittest.main()
