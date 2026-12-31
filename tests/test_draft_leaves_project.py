"""A draft closed in a project with instructions, which leaves it (step 23, WP-446), from a real window over a real engine, the host's
answers scripted: moved from its row, or left by a project that is deleted, then opened and sent. What is stored and sent has none of
the project's instructions and all the person wrote; what the window says of it, and Undo; What Is Sent in the opened tab; and drafts
from before a draft kept whose words it has. What is taken out of a draft, and when, is in `test_draft_words`. Needs a display."""
from gettext import gettext as _
import unittest
from unittest.mock import patch

from gi.repository import Gdk

from src import project_words
from src.widgets import feedback
from test_project_giving import GivingCase
from test_session_projects import MARKUP, WAIT
from test_ui import pump_until

WORDS = 'Name each source.'


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class LeavingCase(GivingCase):
    def closed(self, window, mode, project, change=None):
        """A draft of a tab made in the project, written in and closed; its id."""
        tab = self.new(window, mode, project)
        self.assertEqual(self.given(tab), WORDS)
        if change is not None:
            tab.options_panel.system_prompt_entry.set_text(change)
        self.write(tab, 'My task.')
        self.kept(tab, project, 'My task.')
        return self.closes(window, tab)

    def closes(self, window, tab):
        draft, section = tab.draft.id, window.section_of(tab)
        section.tab_view.close_page(section.tab_view.get_page(tab))
        pump_until(lambda: window.section_of(tab) is None and self.context.services.idle and draft in window.draft_rows, timeout=WAIT)
        return draft

    @staticmethod
    def given(tab):
        if tab.mode == 'chat':
            return tab.options_panel.system_prompt_entry.get_text()
        return tab.project_words.words.get_text() if tab.project_words.get_visible() else ''

    def opens_draft(self, window, draft, mode):
        pump_until(lambda: draft in window.draft_rows, timeout=WAIT)
        window.open_draft(draft)
        return self.settles(self.taken_tab(window, mode))

    def moves(self, window, draft, project):
        """The closed draft moved from its row."""
        window.moves.move(window.moves.of_draft(draft), project)
        pump_until(lambda: self.engine.get_draft({'id': draft})['projectId'] == project, timeout=WAIT)

    def sends(self, tab):
        """The tab's first message sent: (its run's request as it is stored, what the host was sent), as text."""
        session = self.begins(tab)
        with self.storage.db._get_conn() as conn:
            stored, = conn.execute('SELECT request FROM runs WHERE session_id=?', (session,)).fetchone()
        return stored, str(self.chat.call_args)

    def sends_none(self, tab, words=WORDS):
        stored, sent = self.sends(tab)
        self.assertNotIn(words, stored)
        self.assertNotIn(words, sent)
        self.assertIn('My task.', sent)


class LeavingTests(LeavingCase):
    # The user's four cases (fault 33).

    def moved_and_sent(self, mode):
        one, two = self.put('One', defaults={'instructions': WORDS}), self.put('Two', defaults={'instructions': 'Be brief.'})
        window, _tab = self.opens()
        draft = self.closed(window, mode, one)
        self.moves(window, draft, two)
        tab = self.opens_draft(window, draft, mode)
        self.says(tab, 'Two')
        self.sends_none(tab)
        self.assertNotIn('Be brief.', str(self.chat.call_args))  # nor is anything of the new one put in

    def test_a_closed_chat_moved_to_another_project_sends_none_of_the_first_one_s(self):
        self.moved_and_sent('chat')

    def test_a_closed_agent_moved_to_another_project_sends_none_of_the_first_one_s(self):
        self.moved_and_sent('agent')

    def deleted_and_sent(self, mode):
        one = self.put('One', defaults={'instructions': WORDS})
        window, _tab = self.opens()
        draft = self.closed(window, mode, one)
        self.engine.delete_project({'id': one})
        tab = self.opens_draft(window, draft, mode)
        self.says(tab, '')
        self.sends_none(tab)

    def test_a_closed_chat_whose_project_is_deleted_sends_none_of_it(self):
        self.deleted_and_sent('chat')

    def test_a_closed_agent_whose_project_is_deleted_sends_none_of_it(self):
        self.deleted_and_sent('agent')

    def plan_left(self, leave):
        """A closed draft that works on a plan of its project, which `leave(window, draft, project)` takes it out of: it works on none, opened later and sent too."""
        one = self.put('One', defaults={'instructions': WORDS})
        plan = self.engine.put_project_plan({'projectId': one, 'name': 'The store'})['plan']['id']
        window, _tab = self.opens()
        draft = self.closed(window, 'agent', one)

        def works_on():
            found = self.engine.get_draft({'id': draft})
            return found['projectId'], found['planId'], found['planSent']
        kept = self.engine.get_draft({'id': draft})
        self.engine.save_draft({'draft': {**{key: kept[key] for key in ('id', 'mode', 'text', 'settings', 'targets')},
                                          'revision': kept['revision'] + 1, 'projectId': one, 'planId': plan, 'planSent': 'whole'}})
        self.assertEqual(works_on(), (one, plan, 'whole'))
        project = leave(window, draft, one)
        self.assertEqual(works_on(), (project, None, 'automatic'))
        tab = self.opens_draft(window, draft, 'agent')
        self.write(tab, 'My task.')
        self.kept(tab, project, 'My task.')
        self.assertEqual(works_on(), (project, None, 'automatic'))
        session = self.engine.get_session({'contextId': self.begins(tab)})
        self.assertEqual((session['projectId'], session['planId'], session['planSent']), (project, None, 'automatic'))

    def moves_asked(self, window, draft, project):
        """`moves`, once what is lost was said: the plan."""
        window.moves.move(window.moves.of_draft(draft), project)
        self.assertIn(_('It works on the project plan {plan} now, and will work on none.').format(plan='The store'), self.answer(window, 'move')[1])
        pump_until(lambda: self.engine.get_draft({'id': draft})['projectId'] == project, timeout=WAIT)

    def test_a_closed_draft_with_a_plan_moved_to_another_project_works_on_none(self):
        def leave(window, draft, _one):
            two = self.put('Two')
            self.moves_asked(window, draft, two)
            return two
        self.plan_left(leave)

    def test_a_closed_draft_with_a_plan_moved_out_of_its_project_works_on_none(self):
        self.plan_left(lambda window, draft, _one: self.moves_asked(window, draft, None))

    def test_a_closed_draft_with_a_plan_whose_project_is_deleted_works_on_none(self):
        self.plan_left(lambda _window, _draft, one: self.engine.delete_project({'id': one}) and None)

    # What the window says, and Undo.

    def test_the_message_says_that_they_went_and_undo_gives_them_back(self):
        one, two = self.put('One', defaults={'instructions': WORDS}), self.put('Two')
        window, _tab = self.opens()
        for mode in ('chat', 'agent'):
            with self.subTest(mode=mode):
                draft = self.closed(window, mode, one)
                before = self.engine.get_draft({'id': draft})['settings']
                self.assertEqual(before[project_words.OF], one)
                self.moves(window, draft, two)
                undo = self.toast(window, _('Moved to {project}. The instructions of {old} are no longer in this draft.').format(
                    project='Two', old='One'))
                self.assertNotIn(WORDS, str(self.engine.get_draft({'id': draft})))
                self.click(undo)
                pump_until(lambda: self.engine.get_draft({'id': draft})['projectId'] == one, timeout=WAIT)
                self.assertEqual(self.engine.get_draft({'id': draft})['settings'], before)
                self.moves(window, draft, None)
                undo = self.toast(window, _('Removed from {project}. Its instructions are no longer in this draft.').format(project='One'))
                tab = self.opens_draft(window, draft, mode)  # opened before the Undo, which is then the tab's
                self.assertEqual((self.given(tab), tab.draft.project_id), ('', None))
                self.click(undo)
                pump_until(lambda: self.given(tab) == WORDS and tab.draft.project_id == one, timeout=WAIT)
                stored, sent = self.sends(tab)
                self.assertIn(WORDS, stored)
                self.assertIn(WORDS, sent)

    def test_a_system_prompt_the_person_changed_stays_and_is_sent(self):
        one, two = self.put('One', defaults={'instructions': WORDS}), self.put('Two')
        window, _tab = self.opens()
        draft = self.closed(window, 'chat', one, change=WORDS + ' Twice.')
        self.moves(window, draft, two)
        self.toast(window, 'Moved to Two')
        tab = self.opens_draft(window, draft, 'chat')
        self.assertEqual(self.given(tab), WORDS + ' Twice.')
        self.assertIn(WORDS + ' Twice.', self.sends(tab)[0])

    def test_a_tab_whose_project_was_deleted_says_so_and_what_is_sent_shows_none_of_it(self):
        one = self.put(MARKUP, defaults={'instructions': WORDS})
        window, _tab = self.opens()
        draft = self.closed(window, 'agent', one)
        self.engine.delete_project({'id': one})
        # What is said, as it is said: the second waits seconds for the first to go.
        with patch('src.widgets.project_defaults.toast', wraps=feedback.toast) as toast:
            tab = self.opens_draft(window, draft, 'agent')
        self.assertEqual([call.args for call in toast.call_args_list], [
            (tab, _('“{project}” was deleted. This draft is in no project now.').format(project=MARKUP)),
            (tab, _('Removed from {project}. Its instructions are no longer in this tab.').format(project=MARKUP))])
        self.toast(window, _('“{project}” was deleted. This draft is in no project now.').format(project=MARKUP), button=False)
        self.assertEqual((self.given(tab), tab.chat_input.entry.read_draft()), ('', 'My task.'))
        self.assertNotIn(WORDS, str(self.engine.get_draft({'id': draft})))  # and so it is said once
        self.show_panel(tab, 'instructions')
        view = tab.what_is_sent
        view.next.set_active(True)
        pump_until(lambda: view.still() and bool(view.rows), timeout=WAIT)
        self.assertNotIn('project', view.rows)
        self.assertNotIn(WORDS, str([row.part for row in view.rows.values()]))

    def test_a_draft_from_before_with_another_project_s_is_put_right_as_it_is_opened(self):
        one, two = self.put('One', defaults={'instructions': WORDS}), self.put('Two')
        window, _tab = self.opens()
        draft = self.closed(window, 'chat', one)
        kept = self.engine.get_draft({'id': draft})
        settings = {name: value for name, value in kept['settings'].items() if name != project_words.OF}
        self.engine.save_draft({'draft': {'id': draft, 'mode': 'chat', 'text': kept['text'], 'settings': settings,
                                          'revision': kept['revision'] + 1, 'projectId': two}})
        tab = self.opens_draft(window, draft, 'chat')
        self.toast(window, _('Moved to {project}. The instructions of {old} are no longer in this tab.').format(project='Two', old='One'),
                   button=False)
        self.assertEqual(self.given(tab), '')
        self.sends_none(tab)


if __name__ == '__main__':
    unittest.main()
