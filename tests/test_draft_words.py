"""A project's instructions in a draft that leaves the project (step 23, WP-446): what is taken out and what stays, by the functions alone
(`project_words.left_out`, `put_in`) and over the engine as a draft is moved (`drafts.move_draft`) and read (`drafts.read_draft`): moved to
another project, to none and back with Undo; its project deleted, renamed or changed since; and drafts from before one kept the id of
the project its words are of. What a tab then has and sends is in `test_draft_leaves_project`. No host and no display."""
import unittest
from unittest.mock import patch

from src import project_words
from src.drafts import Left, move_draft, read_draft
from src.engine.errors import DraftConflictError
from src.project_words import FIELD, OF, PROMPT, left_out, put_in
from test_project_calls import ProjectCase

WORDS = 'Name each source.'
GIVEN = {'project': 'One', 'text': WORDS}
ONE, TWO = ({'id': name, 'name': name.title(), 'defaults': {}} for name in ('one', 'two'))


def of(mode, prompt=WORDS, id='one'):
    """The settings of a draft of this kind with the words of One, and what the person set."""
    own = {'host_id': 'h', 'model': 'zeta', 'panel': {'stats': True, 'fields': {'seed_entry': '7', PROMPT: prompt}}} if mode == 'chat' else {
        'target': {'host_id': 'h', 'model': 'zeta'}, 'folder': '/work', 'system': WORDS}
    return {**own, FIELD: GIVEN, **({OF: id} if id else {})}


def bare(mode, prompt=''):
    return {name: value for name, value in of(mode, prompt).items() if name not in (FIELD, OF)}


class WordsTests(unittest.TestCase):
    def test_what_goes_and_what_stays(self):
        for project in (TWO, None):
            for mode, prompt, left in (('agent', WORDS, ('one', GIVEN)), ('chat', WORDS, ('one', GIVEN)), ('chat', f' {WORDS}\n', ('one', GIVEN)),
                                       ('chat', WORDS + ' Twice.', None), ('chat', '', None)):
                with self.subTest(project=project, mode=mode, prompt=prompt):
                    before = of(mode, prompt)
                    found, gone = left_out(mode, before, ONE, project)
                    self.assertEqual((found, gone), (bare(mode, prompt if left is None else ''), left))
                    self.assertEqual(before, of(mode, prompt))  # the one given is not changed

    def test_put_in_again_is_as_it_was_but_for_a_system_prompt_written_since(self):
        for mode in ('agent', 'chat'):
            settings, gone = left_out(mode, of(mode), ONE, TWO)
            self.assertEqual(put_in(mode, settings, gone), of(mode))
        self.assertEqual(put_in('chat', bare('chat', 'Mine.'), gone), bare('chat', 'Mine.'))

    def test_whose_the_words_are(self):
        renamed = {**ONE, 'name': 'Uno'}
        wrote = {**renamed, 'defaults': {'instructions': WORDS}}
        for name, id, was, project, stays in (
                ('in it', 'one', ONE, ONE, True), ('renamed', 'one', renamed, renamed, True),
                ('another of the same name and words', 'one', None, {**TWO, 'name': 'One', 'defaults': {'instructions': WORDS}}, False),
                ('older, in it', None, ONE, ONE, True), ('older, renamed', None, wrote, wrote, True),
                ('older, renamed and rewritten', None, renamed, renamed, False),
                ('older, of another', None, TWO, TWO, False), ('older, in none', None, None, None, False),
                ('older, moved where they belong', None, TWO, ONE, True)):
            with self.subTest(name):
                found, gone = left_out('agent', of('agent', id=id), was, project)
                self.assertEqual((found.get(OF), gone is None), (project['id'], True) if stays else (None, False))
        self.assertEqual(left_out('agent', of('agent', id=None), ONE, TWO)[1], ('one', GIVEN))  # whose they were, for Undo
        self.assertEqual(left_out('agent', of('agent', id=None), None, TWO)[1], (None, GIVEN))

    def test_settings_with_no_such_words_are_as_they_were(self):
        for settings in ({}, {'tools': ['read']}, {FIELD: 'One'}, {FIELD: {'project': 'One'}}):
            self.assertEqual(left_out('agent', settings, ONE, TWO), (settings, None))


class DraftTests(ProjectCase):
    def setUp(self):
        super().setUp()
        self.one = self.put(name='One', defaults={'instructions': WORDS})['id']
        self.two = self.put(name='Two', defaults={'instructions': 'Be brief.'})['id']

    def draft(self, mode, project, id='d', older=False):
        self.call('save_draft', {'draft': {'id': id, 'mode': mode, 'text': 'My task.', 'revision': 3, 'projectId': project,
                                           'settings': of(mode, id=None if older else self.one)}})

    def kept(self, id='d'):
        return self.call('get_draft', {'id': id})

    def test_moved_to_another_or_to_none_it_leaves_them_and_undo_brings_them_back(self):
        for older in (False, True):
            for mode in ('chat', 'agent'):
                for project in (self.two, None):
                    with self.subTest(mode=mode, project=project, older=older):
                        self.call('delete_draft', {'id': 'd'})
                        self.draft(mode, self.one, older=older)
                        moved = move_draft(self.engine, 'd', project)
                        self.assertEqual(moved.left, (self.one, GIVEN))
                        found = self.kept()
                        self.assertEqual((found['settings'], found['text'], found['projectId']), (bare(mode), 'My task.', project))
                        self.assertIsNone(move_draft(self.engine, 'd', self.one, moved.left).left)
                        found = self.kept()
                        self.assertEqual((found['settings'], found['projectId']), ({**of(mode), OF: self.one}, self.one))
        # Not into a project that they are not of.
        move_draft(self.engine, 'd', self.two, move_draft(self.engine, 'd', None).left)
        self.assertEqual(self.kept()['settings'], bare('agent'))

    def test_two_drafts_of_a_deleted_project_one_opened_and_one_moved_first(self):
        self.draft('agent', self.one)
        self.draft('chat', self.one, 'e')
        self.call('delete_project', {'id': self.one})
        found = read_draft(self.engine, 'd')
        self.assertEqual((found['settings'], found['text'], found['project_id'], found['left']),
                         (bare('agent'), 'My task.', None, Left('One', None, True)))
        kept = self.kept()
        self.assertEqual((kept['settings'], kept['revision']), (bare('agent'), found['revision']))
        self.assertIsNone(read_draft(self.engine, 'd')['left'])  # said once
        moved = move_draft(self.engine, 'e', self.two)
        self.assertEqual((self.kept('e')['settings'], moved.left), (bare('chat'), (self.one, GIVEN)))

    def test_a_project_renamed_since_keeps_its_words_and_an_older_draft_gets_its_id(self):
        self.draft('chat', self.one)
        self.draft('agent', self.one, 'e', older=True)
        self.call('put_project', {'id': self.one, 'name': 'Uno'})
        for id, mode in (('d', 'chat'), ('e', 'agent')):
            found = read_draft(self.engine, id)
            self.assertEqual((found['settings'], found['left']), ({**of(mode), OF: self.one}, None))

    def test_older_drafts_left_with_words_are_put_right_as_they_are_read(self):
        for mode in ('chat', 'agent'):
            for project, name in ((None, None), (self.two, 'Two')):
                with self.subTest(mode=mode, project=project):
                    self.call('delete_draft', {'id': 'd'})
                    self.draft(mode, project, older=True)
                    found = read_draft(self.engine, 'd')
                    self.assertEqual((found['settings'], found['left']), (bare(mode), Left('One', name, False)))
                    self.assertEqual((self.kept()['settings'], self.kept()['projectId']), (bare(mode), project))

    def test_one_saved_by_another_window_as_it_is_read_is_opened_without_them_all_the_same(self):
        self.draft('agent', self.two)
        with patch.object(self.engine, 'save_draft', side_effect=DraftConflictError('newer', {'revision': 9})):
            found = read_draft(self.engine, 'd')
        self.assertEqual((found['settings'], found['revision'], found['left']), (bare('agent'), 3, Left('One', 'Two', False)))
        self.assertEqual(self.kept()['settings'][project_words.FIELD], GIVEN)


if __name__ == '__main__':
    unittest.main()
