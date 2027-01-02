"""The text of a project plan's document that the person has not saved (step 25, WP-471a, `project_text_store`): kept, given up, refused from an older revision and over
its bound, gone with its plan, and taken away in the transaction that writes the version; a database of version 71 upgraded; and the two calls on it, in both forms
of the engine (`engine_modes`), what the windows are told of it, and that it is there after a restart. Who may make them is `test_project_plan_calls`'. No host and no display; every wait
has a deadline."""
import unittest
from unittest.mock import patch

import engine_modes
from engine_kind import WAIT, until
from src import database
from src.engine.errors import InvalidParamsError, ProjectPlanNotFoundError, ProjectPlanRefusedError
from src.project_plan_store import AGENT, PERSON, DocumentTooLarge
from src.project_store import PlanGone
from src.project_text_store import MOST_TEXT_BYTES, TextChanged, TextTooLarge
from src.run_store import MOST_DOCUMENT_BYTES
from test_project_calls import ProjectCase
from test_project_plan_calls import PlanCallCase as Calls
from test_project_plan_store import PlanCase, whole


class UpgradeTests(PlanCase):
    def setUp(self):
        with patch.object(database, 'MIGRATIONS', database.MIGRATIONS[:40]):
            super().setUp()

    def test_a_store_of_version_71_is_as_it_was_and_has_no_text_kept(self):
        self.assertEqual(self.rows(self.db, 'PRAGMA user_version'), [(71,)])
        plan = self.plans.make(self.project, 'Store')
        self.write(plan, '# One\n')
        before = {table: self.rows(self.db, f'SELECT * FROM {table}') for table in ('projects', 'project_plans', 'project_plan_versions', 'project_tasks', 'project_diagrams')}
        self.db.close()
        db = self.open()
        self.assertEqual((db.upgraded_from, self.rows(db, 'PRAGMA user_version')), (71, [(database.target_version(),)]))
        self.assertEqual({table: self.rows(db, f'SELECT * FROM {table}') for table in before}, before)
        self.assertEqual((db.project_texts.get(plan), db.project_texts.about(plan)), (None, None))
        db.project_texts.keep(plan, 'Two', 1, None)
        self.assertEqual(db.project_texts.get(plan)['text'], 'Two')


class TextTests(PlanCase):
    def setUp(self):
        super().setUp()
        self.texts, self.plan = self.db.project_texts, self.plans.make(self.project, 'Store')

    def test_one_is_kept_replaced_and_given_up_and_no_revision_comes_again(self):
        self.assertIsNone(self.texts.get(self.plan))
        first, told = self.texts.keep(self.plan, 'One', None, None, at=5.0)
        self.assertEqual((told, self.texts.get(self.plan)), (True, {'revision': first, 'text': 'One', 'made_from': None, 'at': 5.0}))
        second, told = self.texts.keep(self.plan, 'Two', 1, first, at=6.0)
        self.assertEqual((told, self.texts.about(self.plan)), (False, {'made_from': 1, 'at': 6.0}))
        self.assertEqual(self.texts.keep(self.plan, None, None, second), (None, True))
        self.assertIsNone(self.texts.get(self.plan))
        self.assertEqual(self.texts.keep(self.plan, None, None, None), (None, False))
        third, _told = self.texts.keep(self.plan, 'Three', 1, second)  # none is there: nothing can be lost
        self.assertEqual(len({first, second, third}), 3)
        self.db.close()
        self.assertEqual(self.open().project_texts.get(self.plan)['text'], 'Three')  # over a restart

    def test_one_written_on_an_older_one_is_refused_with_what_is_there(self):
        first, _told = self.texts.keep(self.plan, 'One', None, None)
        second, _told = self.texts.keep(self.plan, 'By one window', None, first)
        for text, revision in (('By another', first), ('By a third', None), (None, first)):
            with self.subTest(text=text), self.assertRaises(TextChanged) as raised:
                self.texts.keep(self.plan, text, None, revision)
            self.assertEqual((raised.exception.found['text'], raised.exception.found['revision']), ('By one window', second))
        self.texts.keep(self.plan, None, None, second)
        again, _told = self.texts.keep(self.plan, 'Begun again', None, None)
        with self.assertRaises(TextChanged):  # the number of one given up is not that of the one begun after it
            self.texts.keep(self.plan, 'By another', None, second)
        self.assertEqual(self.texts.get(self.plan)['revision'], again)

    def test_one_over_the_bound_of_a_version_is_kept_and_one_over_twice_that_is_not(self):
        first, _told = self.texts.keep(self.plan, 'é' * (MOST_TEXT_BYTES // 2), None, None)
        with self.assertRaises(TextTooLarge) as raised:
            self.texts.keep(self.plan, 'x' * (MOST_TEXT_BYTES + 1), None, first)
        self.assertEqual((raised.exception.size, self.texts.get(self.plan)['revision']), (MOST_TEXT_BYTES + 1, first))
        self.assertEqual(MOST_TEXT_BYTES, 2 * MOST_DOCUMENT_BYTES)

    def test_it_goes_with_its_plan_and_with_its_project(self):
        other = self.plans.make(self.other, 'Other')
        for plan in (self.plan, other):
            self.texts.keep(plan, 'One', None, None)
        self.assertTrue(self.plans.delete(self.plan))
        self.assertEqual(self.rows(self.db, 'SELECT plan_id FROM project_plan_texts'), [(other,)])
        self.projects.delete(self.other)
        self.assertEqual(self.rows(self.db, 'SELECT plan_id FROM project_plan_texts'), [])
        with self.assertRaises(PlanGone):
            self.texts.keep(self.plan, 'Two', None, None)

    def test_a_version_takes_it_away_in_its_own_transaction_and_leaves_one_kept_since(self):
        first, _told = self.texts.keep(self.plan, 'Mine', None, None)
        with self.assertRaises(DocumentTooLarge):
            self.write(self.plan, 'x' * (MOST_DOCUMENT_BYTES + 1), kept_text=first)
        with patch('src.project_plan_store.take_away', side_effect=RuntimeError), self.assertRaises(RuntimeError):
            self.write(self.plan, 'Mine', kept_text=first)
        self.assertEqual((self.numbers(self.plan), self.texts.get(self.plan)['revision']), ([], first))  # neither
        self.write(self.plan, 'Mine', kept_text=first)
        self.assertEqual((self.numbers(self.plan), self.texts.get(self.plan)), ([1], None))  # both
        second, _told = self.texts.keep(self.plan, 'Mine too', 1, None)
        third, _told = self.texts.keep(self.plan, 'Written on elsewhere', 1, second)
        self.write(self.plan, 'Mine too', kept_text=second)
        self.assertEqual((self.numbers(self.plan), self.texts.get(self.plan)['revision']), ([2, 1], third))
        self.write(self.plan, 'By an agent', AGENT)
        self.plans.restore(self.plan, 1)
        self.assertEqual(self.texts.get(self.plan)['revision'], third)  # what others write, and a restoring, leave it
        self.assertEqual(self.plans.write(self.plan, whole('Mine'), PERSON, kept_text=third)[1], False)  # the text that is there already
        self.assertIsNone(self.texts.get(self.plan))


class TextCallTests(Calls):
    def setUp(self):
        super().setUp()
        self.project = self.put(name='Heron')['id']
        self.one = self.plan(self.project)

    def keep(self, text, revision=None, made_from=None):
        return self.call('keep_plan_text', {'id': self.one, 'text': text, 'from': made_from, 'revision': revision})['revision']

    def kept(self):
        return self.call('project_plan_text', {'id': self.one})

    def test_a_text_is_kept_read_given_up_and_said_with_the_plan(self):
        self.write(self.one, 'First')
        self.assertEqual((self.kept(), self.get(self.one)['unsaved']), (None, None))
        notices = engine_modes.heard(self.engine, WAIT)
        first = self.keep('One\r\n<b>\x07', made_from=1)
        found = self.kept()
        self.assertEqual({**found, 'at': None}, {'text': 'One\n<b>\ufffd', 'from': 1, 'revision': first, 'at': None})  # cleaned as a version is
        self.assertEqual(self.get(self.one)['unsaved'], {'from': 1, 'at': found['at']})
        second = self.keep('Two', first, 1)
        self.assertEqual(self.keep(None, second), None)
        self.assertEqual((self.kept(), self.get(self.one)['unsaved']), (None, None))
        self.plan(self.project, 'Last')
        until(lambda: len(self.told(notices)) >= 3, WAIT)
        self.assertEqual([each['planIds'] for each in self.told(notices)][:2], [[self.one]] * 2)  # as it came to be and as it went, and not as it was written on
        self.assertNotIn(self.one, self.told(notices)[2]['planIds'])
        for name, params in (('project_plan_text', {}), ('keep_plan_text', {'text': 'x', 'from': None, 'revision': None})):
            self.refusal(ProjectPlanNotFoundError, name, {'id': 'gone', **params})
        self.refusal(InvalidParamsError, 'keep_plan_text', {'id': self.one, 'text': 'x'})

    def test_the_refusals_are_in_words_with_what_is_there(self):
        first = self.keep('One')
        second = self.keep('By another window', first)
        refused = self.refusal(ProjectPlanRefusedError, 'keep_plan_text', {'id': self.one, 'text': 'Mine', 'from': None, 'revision': first})
        self.assertEqual((refused.message, refused.data), ('This text was written on in another window since, so nothing was kept.',
                                                           {'reason': 'textChanged', 'text': self.kept()}))
        refused = self.refusal(ProjectPlanRefusedError, 'keep_plan_text', {'id': self.one, 'text': None, 'from': None, 'revision': first})
        self.assertEqual((refused.message, refused.data['text']), ('This text was written on in another window since, so it was not discarded.', self.kept()))
        refused = self.refusal(ProjectPlanRefusedError, 'keep_plan_text', {'id': self.one, 'text': 'x' * (MOST_TEXT_BYTES + 1), 'from': None, 'revision': second})
        self.assertEqual(refused.data, {'field': 'text', 'reason': 'long', 'size': MOST_TEXT_BYTES + 1, 'most': MOST_TEXT_BYTES})
        self.assertEqual(self.kept()['text'], 'By another window')

    def test_a_version_written_takes_the_text_away_and_one_refused_leaves_it(self):
        self.write(self.one, 'First')
        revision = self.keep('Mine', made_from=1)
        self.db.project_plans.write(self.one, whole('By an agent'), AGENT)
        mine = {'id': self.one, 'text': 'Mine', 'from': 1, 'keptText': revision}
        self.assertEqual(self.refusal(ProjectPlanRefusedError, 'write_plan_version', mine).data['reason'], 'newer')
        self.assertEqual(self.kept()['revision'], revision)
        made = self.call('write_plan_version', {**mine, 'from': 2})
        self.assertEqual((made['version']['version'], self.kept()), (3, None))
        self.assertEqual([self.call('project_plan_version', {'id': self.one, 'version': number})['text'] for number in (2, 3)], ['By an agent', 'Mine'])
        notices = engine_modes.heard(self.engine, WAIT)
        revision = self.keep('Mine', made_from=3)
        self.assertFalse(self.call('write_plan_version', {**mine, 'from': 3, 'keptText': revision})['written'])
        self.assertIsNone(self.get(self.one)['unsaved'])
        until(lambda: len(self.told(notices)) >= 2, WAIT)  # that it went is told, though no version was written


engine_modes.over_socket(globals(), ProjectCase, {})

if __name__ == '__main__':
    unittest.main()
