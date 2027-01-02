"""**Make Project Plan** (step 25, WP-470), in a real main window over a real engine: a session's own plan made the project's from the page, twice, with its steps and its diagrams; a name that another plan has,
and the names of diagrams the project has, each said where it belongs with what was typed left as it was, until all of it can be made; a document alone and steps alone; the session deleted and a diagram
removed meanwhile; and the button in the Plan panel and in the session's plan window. Needs a display."""
import contextlib
import unittest
from gettext import gettext as _, ngettext
from unittest.mock import patch

from gi.repository import Gtk

from src.engine import records as rec
from src.widgets import make_project_plan
from src.widgets.make_project_plan import MakeProjectPlan, name_of
from src.widgets.project_parts import holds_focus
from test_chat_view import answer
from test_plans_part import PagePlansCase, done_of, draft, under
from test_project_overview import steps
from test_project_plan_window import FLOW
from test_session_projects import MARKUP, WAIT
from test_ui import pump_until

NAME = 'The <b>Plan</b> & more'
DOCUMENT = f'# {NAME}\n\nIt goes so.\n\n```diagram\nflow\n```\n\n```diagram\nparts\n```\n'


def copied(*parts):
    return _('This is copied to the project: {what}.').format(what=', '.join(parts))


def steps_of(count):
    return ngettext('{n} step as a task', '{n} steps as tasks', count).format(n=count)


class MakeCase(PagePlansCase):
    def planned(self, text=DOCUMENT, plan=steps(1, 3), diagrams=('flow', 'parts'), title=MARKUP):
        """A session of the project with a plan of its own, in the store alone."""
        session = self.ran(plan=plan, title=title)
        run = self.run_of(session)
        if text is not None:
            self.db.runs.write_plan_document(session, run, lambda _newest: text)
        for name in diagrams:
            self.db.diagrams.write(session, run, name, lambda _newest, name=name: (f'The {name}', FLOW))
        return session

    def dialog(self):
        """The dialog that was opened, once it has read what there is to copy."""
        view = self.main.projects_view
        pump_until(lambda: view.dialogs and view.dialogs[0].get_mapped() and (view.dialogs[0].found is not None or view.dialogs[0].notice.get_visible()), timeout=WAIT)
        dialog, = view.dialogs
        self.assertIsInstance(dialog, MakeProjectPlan)
        return dialog

    def asks(self, page, session):
        page.plans.in_sessions.set_expanded(True)
        self.click(page.plans.session_rows.rows[session].button)
        return self.dialog()

    def refused(self, dialog, label):
        """Create pressed, and what is said in `label`, which the dialog stays open for with nothing made."""
        before = [plan['id'] for plan in self.plans()]
        self.click(dialog.create_button)
        pump_until(lambda: not dialog.busy and label().get_visible(), timeout=WAIT)
        self.assertEqual(([plan['id'] for plan in self.plans()], dialog.get_mapped()), (before, True))
        return label().get_text()

    def plans(self):
        return self.engine.list_project_plans({'projectId': self.project})['plans']

    def made(self, dialog):
        """Create pressed, and the plan that came of it, in its window."""
        before = {plan['id'] for plan in self.plans()}
        self.click(dialog.create_button)
        pump_until(lambda: dialog.closed, timeout=WAIT)
        plan, = [plan for plan in self.plans() if plan['id'] not in before]
        self.shows(plan['id'], 1 if plan['newest'] else None)
        return plan


class CopyTests(MakeCase):
    def test_from_the_page_twice_with_the_names_taken_the_second_time(self):
        session = self.planned()
        page = self.section()
        dialog = self.asks(page, session)
        self.assertEqual((dialog.name_row.get_text(), dialog.what.get_text()), (NAME, copied(_('the document’s newest version'), steps_of(3), ngettext('{n} diagram', '{n} diagrams', 2).format(n=2))))
        self.assertEqual(dialog.after.get_text(), _('From its next run on, this session works on the project’s plan. Its own plan stays as it is. Neither follows the other’s later changes.'))
        first = self.made(dialog)
        self.assertEqual((first['name'], self.engine.get_session({'contextId': session})['planId'], len(self.main.project_windows.plans)), (NAME, first['id'], 1))
        self.settles(lambda page: self.lines(page) == [(NAME, under(draft(1), done_of(1, 3)))] and len(page.diagrams.rows) == 2)
        self.assertEqual(list(page.plans.session_rows.rows), [session])  # its own stays as it is

        # Again: the name is there, and then the names of both diagrams.
        dialog = self.asks(page, session)
        self.assertEqual(self.refused(dialog, lambda: dialog.notice), _('Another plan of this project is named {name}.').format(name=NAME))
        self.assertTrue(dialog.name_row.get_text() == NAME and holds_focus(dialog.name_row))
        dialog.name_row.set_text('Another')
        self.assertFalse(dialog.notice.get_visible())
        said = self.refused(dialog, lambda: dialog.notice)
        self.assertIn('flow, parts', said)
        self.assertEqual((list(dialog.taken), dialog.name_row.get_text(), dialog.create_button.get_sensitive()), (['flow', 'parts'], 'Another', False))
        flow, parts = dialog.taken.values()
        self.assertTrue(holds_focus(flow.entry) and not (flow.project.get_active() or flow.other.get_active()))
        self.assertEqual(dialog.get_content_height(), dialog.get_child().measure(Gtk.Orientation.VERTICAL, dialog.get_content_width())[1])  # what is asked now is in sight
        dialog.act()  # a second press
        self.assertFalse(dialog.busy)
        # Each is to have its answer, and what is refused is said at the one it is about.
        flow.project_row.activate()
        self.assertEqual((flow.project.get_active(), flow.choice(), dialog.notice.get_visible(), dialog.create_button.get_sensitive()), (True, None, False, False))
        parts.project_row.activate()
        self.assertTrue(dialog.create_button.get_sensitive())
        flow.entry.set_text('Not A Name')
        self.assertEqual((flow.other.get_active(), flow.project.get_active(), flow.choice()), (True, False, 'Not A Name'))
        self.assertIn(_('The name of a diagram has only lower-case letters, digits and hyphens, begins with a letter and is at most {most} characters long, so nothing was saved.').split('{most}')[0],
                      self.refused(dialog, lambda: flow.refused))
        self.assertEqual((flow.entry.get_text(), holds_focus(flow.entry), parts.refused.get_visible(), dialog.notice.get_visible(), parts.choice()), ('Not A Name', True, False, False, None))
        flow.entry.set_text('parts')
        self.assertFalse(flow.refused.get_visible())
        self.assertEqual(self.refused(dialog, lambda: flow.refused), _('The name {name} is used for another diagram, so nothing was saved.').format(name='parts'))
        flow.entry.set_text('flow-2')
        second = self.made(dialog)
        self.assertEqual((second['name'], self.engine.get_session({'contextId': session})['planId']), ('Another', second['id']))
        self.assertEqual(self.engine.project_plan_version({'id': second['id']})['text'], DOCUMENT.replace('\nflow\n', '\nflow-2\n'))
        self.assertEqual([each['name'] for each in self.engine.list_project_diagrams({'projectId': self.project})['diagrams']], ['flow', 'flow-2', 'parts'])
        self.settles(lambda page: [title for title, _under in self.lines(page)] == ['Another', NAME])

    def test_a_document_alone_and_steps_alone(self):
        document, listed = self.planned(plan=steps(0, 1), diagrams=()), self.planned(text=None, diagrams=(), title='  A  long\ntitle ')
        page = self.section()
        dialog = self.asks(page, document)
        self.assertEqual((dialog.name_row.get_text(), dialog.what.get_text()), (NAME, copied(_('the document’s newest version'), steps_of(1))))  # the diagrams it names are none of the session's
        # Another plan is given that name while it is asked: said at the name, which stays to be changed.
        self.plan(NAME.upper(), text=None)
        self.assertEqual(self.refused(dialog, lambda: dialog.notice), _('Another plan of this project is named {name}.').format(name=NAME.upper()))
        self.assertEqual(dialog.name_row.get_text(), NAME)
        dialog.name_row.set_text('Mine')
        self.assertEqual(self.made(dialog)['name'], 'Mine')
        dialog = self.asks(page, listed)
        self.assertEqual((dialog.name_row.get_text(), dialog.what.get_text()), ('A long title', copied(steps_of(3))))
        self.assertIsNone(self.made(dialog)['newest'])
        # With no step there is no row for it on the page.
        alone = self.planned(plan=None, diagrams=())
        page.make_plan(alone)
        dialog = self.dialog()
        self.assertEqual(dialog.what.get_text(), copied(_('the document’s newest version')))
        dialog.close()
        self.assertEqual([name_of(text) for text in ('  a\n\tb ', 'x' * 120, 'x' * 99 + ' y', '')], ['a b', 'x' * 100, 'x' * 99, ''])

    def test_the_session_deleted_before_it_is_read_and_while_it_is_asked(self):
        session = self.planned()
        page = self.section()
        dialog = self.asks(page, session)
        dialog.name_row.set_text('Mine')
        self.db.runs.delete_session(session)
        gone = _('Conversation no longer exists.')
        self.assertEqual(self.refused(dialog, lambda: dialog.notice), gone)
        self.assertEqual((dialog.name_row.get_text(), self.plans()), ('Mine', []))
        dialog.close()
        pump_until(lambda: not self.main.projects_view.dialogs, timeout=WAIT)
        page.make_plan(session)
        dialog = self.dialog()
        self.assertEqual((dialog.notice.get_text(), dialog.create_button.get_sensitive(), dialog.what.get_visible()), (gone, False, False))
        dialog.name_row.set_text('Mine')
        self.assertFalse(dialog.create_button.get_sensitive())
        dialog.close()

    def test_why_nothing_can_be_copied_stays_as_a_name_is_written(self):
        gone, none, broken = self.planned(), self.planned(text=None, plan=None, diagrams=()), self.planned()
        page = self.section()
        self.db.runs.delete_session(gone)

        def unread(*_args):
            raise RuntimeError('It could not be read (a test).')
        for session, why in ((gone, _('Conversation no longer exists.')), (none, _('This session has no plan.')), (broken, 'It could not be read (a test).')):
            with self.subTest(why=why):
                with patch.object(make_project_plan, 'read', unread) if session == broken else contextlib.nullcontext():
                    page.make_plan(session)
                    dialog = self.dialog()
                for name in ('M', 'Mine', ''):
                    dialog.name_row.set_text(name)
                    self.assertEqual((dialog.notice.get_text(), dialog.notice.get_visible(), dialog.create_button.get_sensitive()), (why, True, False))
                dialog.close()
                pump_until(lambda: not self.main.projects_view.dialogs, timeout=WAIT)
        self.assertEqual(self.plans(), [])

    def test_a_diagram_of_the_project_removed_meanwhile_is_to_be_chosen_anew(self):
        session = self.planned(diagrams=('flow',))
        other = self.planned(text='# Other\n\n```diagram\nflow\n```\n', diagrams=('flow',))
        self.engine.copy_session_plan({'contextId': other, 'name': 'Other'})
        page = self.section()
        dialog = self.asks(page, session)
        self.refused(dialog, lambda: dialog.notice)
        flow = dialog.taken['flow']
        flow.project_row.activate()
        there, = self.engine.list_project_diagrams({'projectId': self.project})['diagrams']
        self.engine.remove_project_diagram({'id': there['id']})
        self.assertEqual(self.refused(dialog, lambda: flow.refused), _('This project has no diagram named {name}, so nothing was saved.').format(name='flow'))
        # What is not so any more is not said: that the project has one. Nothing is chosen in its place.
        self.assertEqual((flow.head.get_visible(), flow.project_row.get_sensitive(), flow.answered(), dialog.create_button.get_sensitive()), (False, False, False, False))
        flow.entry.set_text('flow')
        self.made(dialog)
        self.assertEqual([each['title'] for each in self.engine.list_project_diagrams({'projectId': self.project})['diagrams']], ['The flow'])

    def test_closed_while_it_is_being_made_no_window_opens(self):
        session = self.planned(diagrams=())
        page = self.section()
        dialog = self.asks(page, session)
        answers = []
        with patch.object(dialog, '_call', lambda work, done: answers.append((work(), done))):
            dialog.act()
        dialog.close()
        pump_until(lambda: dialog.closed, timeout=WAIT)
        (answer_of, done), = answers
        done(answer_of, None)
        self.settles(lambda page: [title for title, _under in self.lines(page)] == [NAME])
        self.assertEqual(self.main.project_windows.plans, {})


class TabTests(MakeCase):
    def test_in_the_plan_panel_and_in_the_plan_s_window_of_a_session_of_a_project(self):
        tab = self.tab()
        page = tab.plan_page
        self.chat.side_effect = answer('Looked.')
        self.runs(tab, 'Look.')
        self.assertFalse(page.make.get_visible())  # with no plan
        session = tab.strategy.chat_id
        run = self.engine.list_tasks({'contextId': session})['tasks'][0]['id']
        self.db.runs.write_plan_document(session, run, lambda _newest: '# Mine\n')
        self.engine._sessions_changed([session])
        pump_until(page.make.get_mapped, timeout=WAIT)
        self.click(page.open)
        pump_until(lambda: tab.rows.plan_window is not None and tab.rows.plan_window.drawn == (1, None) and tab.rows.plan_window.make.get_mapped(), timeout=WAIT)
        window = tab.rows.plan_window

        # From the panel: the session works on it then, which the panel shows over its own.
        self.click(page.make)
        pump_until(lambda: isinstance(tab.save_dialog, MakeProjectPlan) and tab.save_dialog.found is not None, timeout=WAIT)
        plan = self.made(tab.save_dialog)
        self.assertEqual(plan['name'], 'Mine')
        self.still(tab, lambda: self.chosen(tab) == plan['id'])
        self.assertTrue(page.make.get_visible())
        # From the window.
        self.click(window.make)
        pump_until(lambda: isinstance(window.get_visible_dialog(), MakeProjectPlan) and window.get_visible_dialog().found is not None, timeout=WAIT)
        dialog = window.get_visible_dialog()
        dialog.name_row.set_text('Again')
        again = self.made(dialog)
        self.still(tab, lambda: self.chosen(tab) == again['id'])

        # A run at work goes on with the plan it began with, and is told of none.
        self.engine.update_session({'contextId': session, 'planId': None})
        self.still(tab, lambda: self.chosen(tab) is None)
        chat = self.hold()
        self.chat.side_effect = chat
        self.write(tab, 'Do it.')
        self.click(tab.run_button)
        pump_until(lambda: chat.entered.is_set() and not page.clear.get_visible(), timeout=WAIT)
        self.assertTrue(page.make.get_visible())
        self.click(page.make)
        pump_until(lambda: isinstance(tab.save_dialog, MakeProjectPlan) and tab.save_dialog.found is not None, timeout=WAIT)
        tab.save_dialog.name_row.set_text('While it works')
        third = self.made(tab.save_dialog)
        workers = self.reads(third['id'])['workers']
        self.assertEqual([(each['contextId'], each['taskId']) for each in workers], [(session, None)])
        chat.release.set()
        pump_until(lambda: self.engine.idle and page.clear.get_visible(), timeout=WAIT)
        self.assertEqual(self.engine.list_tasks({'contextId': session})['tasks'][0]['status']['state'], rec.COMPLETED)

        # The Activity window shows the session's plan and offers none of this.
        activity = self.main.show_activity(session)
        self.addCleanup(lambda: (activity.page.close(), activity.close()))
        pump_until(lambda: activity.page is not None and activity.page.timeline.complete and activity.navigation.get_visible_page() is activity.page, timeout=WAIT)
        activity.page.rows.open_plan(1)
        pump_until(lambda: activity.page.rows.plan_window is not None and activity.page.rows.plan_window.drawn == (1, None) and activity.page.rows.plan_window.versions, timeout=WAIT)
        self.assertFalse(activity.page.rows.plan_window.make.get_visible())

        # In no project there is no such button, and the keyboard's focus is at none that clears the plan.
        self.assertTrue(page.make.grab_focus())
        self.engine.update_session({'contextId': session, 'projectId': None})
        pump_until(lambda: not page.make.get_visible() and not window.make.get_visible(), timeout=WAIT)
        self.assertTrue(holds_focus(page.copy))


if __name__ == '__main__':
    unittest.main()
