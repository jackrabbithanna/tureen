"""The editor in the window of a project's plan (step 25, WP-471a), from a real main window over a real engine: a document written by hand, one that is changed, and one begun from an older version; what
is said of its length, of its diagrams and of what others write meanwhile, compared and saved all the same; the place kept between the text and its preview; what is kept as one types, through a closed
window, an engine that ended and a connection that was away; another window on the same text; closed, with a refusal or a failure on its way, discarded, and not discarded; deleted with its plan; the tasks a version leaves without their section; and a link to
a plan. Needs a display."""
import threading
import unittest
from gettext import gettext as _, ngettext
from unittest.mock import patch

from gi.repository import Gdk, Gtk

from src import plan_text, project_text_store, run_store
from src.engine.connection import ConnectionClosed
from src.widgets import json_view, plan_editor, plan_keeping
from src.widgets.plan_links import SEARCHED, PlanLinkDialog
from src.widgets.plan_window import LEAST, UNSAVED
from src.widgets.project_parts import holds_focus
from test_diagram_block import blocks
from test_plan_page import words
from test_plan_window import PlanWindowCase
from test_project_plan_window import FLOW, SHOWS, ProjectPlanWindowCase, labels, rows
from test_session_projects import MARKUP, WAIT
from test_ui import pump_until


class EditorCase(ProjectPlanWindowCase):
    def has(self, window, met):
        """What is waited for, or what the window has in its place."""
        try:
            pump_until(met, timeout=WAIT)
        except AssertionError:
            editor = window.editor
            self.fail(f'{window.shown, window.against, window.drawn, window.still(), window.stands.get_text(), window.unsaved_words.get_text(), window.failure.get_text()} '
                      f'{editor and (editor.text()[:80], editor.made_from, editor.still, editor.since.label.get_text(), editor.refused.get_text(), editor.elsewhere.label.get_text())}')

    def edits(self, window, button=None):
        """The editor, once its text stands in place of the document and has the keyboard's focus."""
        self.click(button or window.edit_button)
        self.has(window, lambda: window.editor is not None and window.editor.view.get_mapped() and window.editor.still)
        self.assertTrue(holds_focus(window.editor.view))
        return window.editor

    def edits_again(self, window):
        """The editor on a text that is not kept yet."""
        self.click(window.edit_button)
        self.has(window, lambda: window.editor is not None and window.editor.view.get_mapped())
        return window.editor

    def types(self, editor, text, still=True):
        """The whole text another, as by the keyboard."""
        buffer = editor.view.get_buffer()
        buffer.begin_user_action()
        buffer.delete(*buffer.get_bounds())
        buffer.insert_interactive_at_cursor(text, -1, True)
        buffer.end_user_action()
        if still:
            self.has(editor.host, lambda: editor.still)

    def kept(self, plan):
        return self.engine.project_plan_text({'id': plan})

    def elsewhere(self, plan, text):
        """Another window goes on with the text that is kept."""
        self.engine.keep_plan_text({'id': plan, 'text': text, 'from': 1, 'revision': self.kept(plan)['revision']})

    def failing(self, made=lambda _text: False):
        """The engine's keeping of a text, which fails for want of a connection; `made(text)`: whether it was done for all that."""
        keep = self.engine.keep_plan_text

        def lost(params):
            if made(params['text']):
                keep(params)
            raise ConnectionClosed('The connection was lost')
        return patch.object(self.engine, 'keep_plan_text', side_effect=lost)

    def quits(self):
        """Tureen quits, with nothing asked."""
        self.main.request_shutdown()
        pump_until(lambda: self.main._allow_close or self.main._save_error_dialog is not None, timeout=WAIT)
        self.assertIsNone(self.main._save_error_dialog)

    def text_of(self, plan, version=None):
        return self.engine.project_plan_version({'id': plan, **({'version': version} if version else {})})['text']

    def key(self, window, trigger):
        """A shortcut of the window, as GTK has it pressed."""
        wanted = Gtk.ShortcutTrigger.parse_string(trigger)
        for controller in window.observe_controllers():
            if isinstance(controller, Gtk.ShortcutController):
                for shortcut in controller:
                    if shortcut.get_trigger().equal(wanted):
                        return shortcut.get_action().activate(Gtk.ShortcutActionFlags(0), window, None)
        self.fail(f'no {trigger}')

    def saved(self, plan, version):
        """The window once the editor is closed and this version is drawn."""
        return self.shows(plan, version, met=lambda window: window.editor is None and window.newest() == version)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class WriteTests(EditorCase):
    def test_a_plan_with_no_document_is_written_by_hand(self):
        plan = self.plan(text=None)
        self.tasks(plan, 'First')
        window = self.open(plan)
        self.assertTrue(window.write_button.get_mapped() and not window.edit_button.get_mapped())
        editor = self.edits(window, window.write_button)
        self.assertEqual((editor.text(), editor.made_from, window.tasks.get_parent() is window.tasks_side), ('', None, True))
        self.assertFalse(editor.view.get_accepts_tab())
        self.assertEqual([Gtk.test_accessible_has_property(widget, Gtk.AccessibleProperty.LABEL) for widget in (editor.view, editor.head, editor.edit.get_parent())], [True, False, False])
        self.click(editor.preview)  # of nothing yet
        self.shows(plan, UNSAVED)
        self.assertFalse(window.nothing.get_visible() or editor.faults.get_visible())
        self.click(editor.edit)
        self.has(window, editor.view.get_mapped)
        self.types(editor, '# Plan\n\n## Steps\n\nBy hand.\n')
        self.has(window, lambda: [heading.words for heading in window.headings] == ['Plan', 'Steps'])
        self.assertEqual(self.kept(plan)['text'], '# Plan\n\n## Steps\n\nBy hand.\n')
        self.assertFalse(editor.since.get_visible())
        # While a task's text is written the shortcut is not the document's.
        self.click(window.tasks.add)
        self.has(window, lambda: holds_focus(window.tasks.new.view))
        self.key(window, '<Control>s')
        self.assertFalse(editor.busy)
        window.tasks.new.give_up()
        editor.view.grab_focus()
        self.key(window, '<Control>s')
        self.saved(plan, 1)
        self.assertTrue(holds_focus(window.scrolled))
        self.assertEqual((self.text_of(plan), self.reads(plan)['versions'][0]['author'], self.kept(plan)), ('# Plan\n\n## Steps\n\nBy hand.\n', 'person', None))
        self.assertEqual(window.author.get_first_child().get_text(), _('Written by you.'))
        self.assertFalse(window.unsaved_line.get_visible() or window.head_place.get_visible() or window.banner.get_revealed())


    def test_a_version_is_changed_and_one_that_is_not_the_newest_is_said_to_be_begun_from(self):
        plan = self.plan(text='One.')
        self.writes(plan, 'Two.')
        window = self.open(plan, 2)
        editor = self.edits(window)
        self.assertEqual((editor.text(), editor.made_from, editor.since.get_visible(), editor.save.get_mapped(), editor.anyway.get_visible()), ('Two.', 2, False, True, False))
        # Nothing was changed: another version chosen closes it, and nothing was kept.
        self.choose(window.choice, 1)
        self.shows(plan, 1, met=lambda window: window.editor is None)
        self.assertIsNone(self.kept(plan))
        editor = self.edits(window)
        self.assertEqual((editor.text(), editor.made_from), ('One.', 1))
        self.assertEqual(editor.since.label.get_text(), _('This text begins with version {n}. The newest is version {newest}.').format(n=1, newest=2))
        self.types(editor, 'One and more.')
        self.key(window, '<Control>s')  # not by a shortcut
        self.assertFalse(editor.busy or editor.save.get_visible())
        self.click(editor.anyway)
        self.saved(plan, 3)
        self.assertEqual([self.text_of(plan, number) for number in (1, 2, 3)], ['One.', 'Two.', 'One and more.'])

    def test_the_text_that_is_there_already_makes_no_version_and_one_as_it_was_is_not_kept(self):
        plan = self.plan(text='One.')
        window = self.open(plan, 1)
        editor = self.edits(window)
        self.types(editor, 'Another.')
        self.assertEqual(self.kept(plan)['text'], 'Another.')
        editor.view.get_buffer().undo()
        self.has(window, lambda: editor.still)
        self.assertEqual((editor.text(), editor.unsaved, self.kept(plan)), ('One.', False, None))
        self.assertFalse(editor.view.get_buffer().get_can_undo())  # what it began with is no change
        self.click(editor.save)
        self.saved(plan, 1)
        self.assertEqual(len(self.reads(plan)['versions']), 1)
        # Kept, and written by somebody else with the same words meanwhile.
        editor = self.edits(window)
        self.types(editor, 'The same.')
        with patch.object(window, '_wanted'):  # not told of it
            self.writes(plan, 'The same.')
            self.click(editor.save)
            self.shows(plan, 2, met=lambda window: window.editor is None)
        self.assertEqual((len(self.reads(plan)['versions']), self.kept(plan)), (2, None))

    def test_how_long_it_is_is_said_as_it_nears_the_bound_and_over_it_nothing_is_saved(self):
        self.assertEqual((plan_editor.MOST_BYTES, plan_editor.MOST_KEPT), (run_store.MOST_DOCUMENT_BYTES, project_text_store.MOST_TEXT_BYTES))
        plan = self.plan(text='One.')
        window = self.open(plan, 1)
        editor = self.edits(window)

        def says():
            return editor.length.get_text(), bool(editor.over.get_text()), editor.save.get_sensitive(), bool(editor.unkept.get_text())

        def figures(size):
            return _('{size} bytes of at most {most}.').format(size=size, most=262144)
        line = 'é' * 49 + '\n'  # 99 bytes
        self.types(editor, line * 1985)
        self.assertEqual(says(), ('', False, True, False))
        editor.view.get_buffer().insert_at_cursor(line)
        self.has(window, lambda: says() == (figures(1986 * 99), False, True, False))
        editor.save.grab_focus()
        editor.view.get_buffer().insert_at_cursor(line * 700)
        self.has(window, lambda: says() == (figures(2686 * 99), True, False, False))
        self.assertTrue(holds_focus(editor.view) and editor.save.get_tooltip_text())
        self.has(window, lambda: editor.still)
        self.assertEqual(len(self.kept(plan)['text'].encode()), 2686 * 99)  # kept, that it can be cut down later too
        self.key(window, '<Control>s')
        self.assertFalse(editor.busy)
        # One that is never kept is not sent, nor does one that failed before it stand in the way of a quit.
        with self.failing():
            self.types(editor, line * 2700, still=False)
            self.has(window, lambda: editor.keeping.failing)
        with patch.object(self.engine, 'keep_plan_text') as sent:
            self.types(editor, line * 5400, still=False)
            self.has(window, lambda: says() == (figures(5400 * 99), True, False, True) and editor.keeping.too_long)
            sent.assert_not_called()
        self.assertFalse(editor.keeping.failing)
        self.assertEqual(len(self.kept(plan)['text'].encode()), 2686 * 99)
        window.leave()  # which would lose it
        self.answers(self.asked(window), 'cancel')
        self.types(editor, line * 2600)
        self.assertEqual(says(), (figures(2600 * 99), False, True, False))
        self.click(editor.save)
        self.saved(plan, 2)
        self.assertEqual(self.reads(plan)['newest']['size'], 2600 * 99)

    def test_the_preview_says_which_diagrams_are_not_drawn_and_goes_to_them(self):
        self.draws('flow', FLOW)
        plan = self.plan(text=SHOWS)
        window = self.open(plan, 1)
        editor = self.edits(window)
        text = f'{SHOWS}\n```mermaid\nflowchart TD\n  A[Un --> B\n```\n\n```diagram\nmissing\n```\n\n```mermaid\n{FLOW}\n```\n'
        self.types(editor, text)
        self.assertFalse(editor.faults.get_visible())
        self.click(editor.preview)
        self.has(window, lambda: window.drawn == (UNSAVED, None) and editor.faults.get_mapped())
        said = [words(row) for row in rows(editor.fault_rows)]
        self.assertEqual((editor.faults.label.get_text(), len(said)), (ngettext('{n} diagram cannot be drawn:', '{n} diagrams cannot be drawn:', 2).format(n=2), 2))
        self.assertIn(_('This project has no diagram named {name}.').format(name='missing'), said[1])
        self.assertEqual([block.shown and block.shown.version for block in blocks(window.view)][:1], [1])
        self.click(rows(editor.fault_rows)[1])
        self.has(window, lambda: editor.view.get_mapped() and holds_focus(editor.view))
        buffer = editor.view.get_buffer()
        self.assertEqual(buffer.get_iter_at_mark(buffer.get_insert()).get_offset(), text.index('```diagram\nmissing'))
        self.assertFalse(editor.faults.get_visible())
        # One drawn meanwhile is no fault any more.
        self.click(editor.preview)
        self.has(window, lambda: len(rows(editor.fault_rows)) == 2)
        self.draws('missing', FLOW)
        self.has(window, lambda: len(rows(editor.fault_rows)) == 1)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class MeanwhileTests(EditorCase):
    def test_a_version_an_agent_writes_meanwhile_is_said_compared_and_saved_over_with_both_kept(self):
        plan = self.plan(text='# Plan\n\nOne.\n')
        window = self.open(plan, 1)
        editor = self.edits(window)
        self.types(editor, '# Plan\n\nMine.\n')
        editor.save.grab_focus()
        self.agent_writes(plan, '# Plan\n\nTheirs.\n')
        said = _('Version {n} was written since, by an agent.')
        self.has(window, lambda: editor.since.label.get_text() == said.format(n=2))
        self.assertEqual((editor.text(), editor.save.get_visible(), editor.anyway.get_mapped(), window.banner.get_revealed()), ('# Plan\n\nMine.\n', False, True, False))
        self.assertTrue(holds_focus(editor.view))  # not handed to the button that takes the place of Save
        self.click(editor.compare)
        self.shows(plan, UNSAVED, 2)
        self.assertEqual([change.mark for change in window.changes], [_('Changed')])
        self.assertEqual((editor.head.get_mapped(), editor.preview.get_active(), window.choice.listed[0]), (True, True, (UNSAVED, _('Your text, not saved'))))
        self.assertEqual(window.stands.get_text(), _('Your text shown · newest: {newest} · none approved').format(newest=2))
        # The other way round, with the version shown and the text what it is compared with.
        self.choose(window.choice, 2)
        self.choose(window.compared, UNSAVED)
        self.shows(plan, 2, UNSAVED)
        self.assertEqual(window.counted.get_text(), _('Compared with your text: {counts}').format(counts=ngettext('{n} changed', '{n} changed', 1).format(n=1)))
        self.assertTrue(window.unsaved_line.get_mapped() and not editor.head.get_mapped())
        self.click(window.unsaved_edit)
        self.has(window, lambda: editor.view.get_mapped() and holds_focus(editor.view))
        # Another one, as the person presses: that press was for the words of before.
        editor.presses.begins(20_000)
        self.agent_writes(plan, '# Plan\n\nTheirs again.\n')
        self.has(window, lambda: editor.since.label.get_text() == said.format(n=3))
        editor.anyway.emit('clicked')
        self.key(window, '<Control>s')
        self.assertFalse(editor.busy)
        self.click(editor.anyway)
        self.saved(plan, 4)
        self.assertEqual([self.text_of(plan, number) for number in (2, 3, 4)], ['# Plan\n\nTheirs.\n', '# Plan\n\nTheirs again.\n', '# Plan\n\nMine.\n'])

    def test_the_daemon_s_refusal_says_the_same_and_loses_neither_text(self):
        plan = self.plan(text='One.')
        window = self.open(plan, 1)
        editor = self.edits(window)
        self.types(editor, 'Mine.')
        with patch.object(window, '_wanted'), patch.object(window, 'changes_over'):  # not told of it
            self.agent_writes(plan, 'Theirs.')
            self.click(editor.save)
            self.has(window, lambda: editor.since.get_mapped() and not editor.busy)
        self.assertEqual(editor.since.label.get_text(), _('Version {n} was written since, by an agent.').format(n=2))
        self.assertEqual((editor.refused.get_text(), editor.text(), self.kept(plan)['text'], holds_focus(editor.view)),
                         (_('Version {version} of this plan was written since, so nothing was saved.').format(version=2), 'Mine.', 'Mine.', True))
        self.click(editor.anyway)
        self.saved(plan, 3)
        self.assertEqual([self.text_of(plan, number) for number in (2, 3)], ['Theirs.', 'Mine.'])

    def test_one_restored_just_now_is_the_newest_before_the_plan_was_read_again(self):
        plan = self.plan(text='One.')
        self.writes(plan, 'Two.')
        window = self.open(plan, 2)
        self.choose(window.choice, 1)
        self.shows(plan, 1)
        with patch.object(window, '_wanted'):  # not told of it
            self.click(window.restore)
            self.has(window, lambda: window.drawn == (3, None))
            editor = self.edits(window)
            self.assertEqual((editor.newest['version'], editor.made_from, editor.since.get_visible(), editor.save.get_mapped(), editor.anyway.get_visible()), (2, 3, False, True, False))
            self.types(editor, 'Mine.')
            self.click(editor.save)
            self.shows(plan, 4, met=lambda window: window.editor is None)
        self.assertEqual(self.text_of(plan), 'Mine.')

    def test_what_else_is_done_in_the_window_leaves_the_text_as_it_is(self):
        plan = self.plan(text='One.')
        self.writes(plan, 'Two.')
        window = self.open(plan, 2)
        editor = self.edits(window)
        self.types(editor, 'Mine.')
        self.choose(window.choice, 1)
        self.shows(plan, 1)
        self.assertEqual(window.unsaved_words.get_text().split('.')[0], _('A text you wrote from version {n} is not saved. Last change: {time}.').format(n=2, time='').split('.')[0])
        self.click(window.restore)
        self.shows(plan, 3)
        self.click(window.approve)
        self.has(window, lambda: self.reads(plan)['approved'] is not None and window.take_back.get_mapped())
        self.click(window.edit_button)
        self.has(window, lambda: editor.view.get_mapped() and editor.since.label.get_text() == _('Version {n} was written since, by you.').format(n=3))
        self.assertEqual((editor.text(), self.kept(plan)['text'], editor.made_from), ('Mine.', 'Mine.', 2))
        self.assertFalse(window.approve.get_visible() or window.restore.get_visible())

    def test_the_tasks_a_version_leaves_without_their_section_are_named_as_long_as_they_have_none(self):
        text = '# Plan\n\n## One\n\nFirst.\n\n## Two\n\nSecond.\n'
        plan = self.plan(text=text)
        self.tasks(plan, MARKUP, 'Other')
        self.change(plan, 1, section={'version': 1, 'name': 'one'})
        self.change(plan, 2, section={'version': 1, 'name': 'two'})
        window = self.open(plan, 1)
        editor = self.edits(window)
        self.types(editor, '# Plan\n')
        self.click(editor.save)
        self.saved(plan, 2)
        self.has(window, window.left.get_mapped)
        self.assertEqual(window.left.label.get_text(), ngettext('The document no longer has the section of {n} task:', 'The document no longer has the sections of {n} tasks:', 2).format(n=2))
        self.assertEqual([number for number, _text in window.left.shown], [1, 2])
        label = rows(window.left.rows)[0].get_first_child()
        self.assertEqual((label.get_text(), label.get_use_markup()), (f'1. {MARKUP}', False))
        self.click(rows(window.left.rows)[0].get_last_child())
        self.has(window, lambda: window.tasks.row(1).get_expanded() and holds_focus(window.tasks.row(1)))
        self.change(plan, 1, section=None)
        self.has(window, lambda: [number for number, _text in window.left.shown] == [2])
        # After a version was restored too, and no more once the section is there again.
        self.choose(window.choice, 1)
        self.shows(plan, 1)
        self.click(window.restore)
        self.shows(plan, 3, met=lambda window: not window.left.get_visible())
        self.choose(window.choice, 2)
        self.shows(plan, 2)
        self.click(window.restore)
        self.shows(plan, 4, met=lambda window: [number for number, _text in window.left.shown] == [2])
        window.left.dismiss.grab_focus()
        self.click(window.left.dismiss)
        self.assertEqual((window.left.get_visible(), holds_focus(window.scrolled)), (False, True))


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class KeptTests(EditorCase):
    def test_closed_it_is_kept_and_said_to_be_there_and_gone_on_with_or_discarded(self):
        plan = self.plan(text='One.')
        window = self.open(plan, 1)
        editor = self.edits(window)
        self.types(editor, 'Mine.', still=False)
        window.leave()  # nothing is asked, and what was typed a moment ago is kept first
        self.assertFalse(window.closed)
        pump_until(lambda: window.closed, timeout=WAIT)
        self.assertEqual(self.kept(plan)['text'], 'Mine.')
        self.writes(plan, 'Two.')
        window = self.open(plan, 2)
        said = _('A text you wrote from version {n} is not saved. Last change: {time}.')
        self.has(window, window.unsaved_line.get_mapped)
        self.assertEqual(window.unsaved_words.get_text().split('.')[0], said.format(n=1, time='').split('.')[0])
        editor = self.edits(window, window.unsaved_edit)
        self.assertEqual((editor.text(), editor.made_from), ('Mine.', 1))
        self.assertEqual(editor.since.label.get_text(), _('This text begins with version {n}. The newest is version {newest}.').format(n=1, newest=2))
        # Closed again as it is, unasked: it stays. Changed, it is asked, and Escape keeps it.
        self.key(window, 'Escape')
        self.shows(plan, 2, met=lambda window: window.editor is None and window.unsaved_line.get_mapped())
        self.assertFalse(window.closed)
        editor = self.edits(window)
        self.types(editor, 'Mine too.')
        self.key(window, 'Escape')
        dialog = self.asked(window)
        self.assertEqual((dialog.get_close_response(), dialog.get_default_response()), ('keep', 'keep'))
        dialog.force_close()
        self.shows(plan, 2, met=lambda window: window.editor is None and window.unsaved_line.get_mapped())
        self.assertEqual(self.kept(plan)['text'], 'Mine too.')
        self.assertTrue(holds_focus(window.scrolled))
        # Discarded, by the editor and by the line.
        editor = self.edits(window)
        self.types(editor, 'No more.')
        self.click(editor.cancel)
        self.answers(self.asked(window), 'discard')
        self.shows(plan, 2, met=lambda window: window.editor is None and not window.unsaved_line.get_visible())
        self.assertIsNone(self.kept(plan))
        self.engine.keep_plan_text({'id': plan, 'text': 'By another window', 'from': 2, 'revision': None})
        self.has(window, window.unsaved_line.get_mapped)
        self.click(window.discard_button)
        self.answers(self.asked(window), 'cancel')
        self.assertIsNotNone(self.kept(plan))
        pump_until(lambda: window.question is None, timeout=WAIT)
        self.click(window.discard_button)
        self.answers(self.asked(window), 'discard')
        self.has(window, lambda: not window.unsaved_line.get_visible() and window.still())
        self.assertIsNone(self.kept(plan))

    def test_deleting_the_plan_says_that_the_text_goes_too(self):
        plan = self.plan(text='One.')
        window = self.open(plan, 1)
        editor = self.edits(window)
        self.types(editor, 'Mine.')
        self.act(window, 'delete')
        dialog = self.asked(window)
        self.assertIn(_('The text you wrote for it and did not save is deleted too.'), dialog.get_body())
        self.answers(dialog, 'delete')
        pump_until(lambda: window.closed, timeout=WAIT)
        self.assertEqual(self.storage.db.project_texts.get(plan), None)
        # Deleted elsewhere while it is written: the window says that the plan is gone.
        plan = self.plan('Two')
        window = self.open(plan, 1)
        self.types(self.edits(window), 'Mine.')
        with patch.object(self.main, 'say') as said:
            self.engine.delete_project_plan({'id': plan})
            pump_until(lambda: window.closed, timeout=WAIT)
        said.assert_called_once_with(_('This plan was deleted.'))

    def test_another_window_on_the_same_text_neither_is_lost(self):
        plan = self.plan(text='One.')
        window = self.open(plan, 1)
        editor = self.edits(window)
        self.types(editor, 'Mine.')
        self.elsewhere(plan, 'Theirs.')
        self.types(editor, 'Mine, more.', still=False)
        editor.presses.begins(20_000)  # a press that began before it was said counts for neither button
        self.has(window, editor.elsewhere.get_mapped)
        editor.keep_this.emit('clicked')
        self.assertTrue(editor.elsewhere.get_visible())
        editor.presses.begins(20_100)  # nor the second of a double click
        editor.use_other.emit('clicked')
        self.assertEqual(editor.text(), 'Mine, more.')
        self.types(editor, 'Mine, and more.', still=False)
        self.assertEqual((self.kept(plan)['text'], editor.text()), ('Theirs.', 'Mine, and more.'))
        window.leave()  # which would lose this one
        self.answers(self.asked(window), 'cancel')
        pump_until(lambda: window.question is None, timeout=WAIT)
        self.click(editor.keep_this)
        self.has(window, lambda: editor.still and not editor.elsewhere.get_visible())
        self.assertEqual(self.kept(plan)['text'], 'Mine, and more.')
        # The same with the text as it was when it was kept here last.
        self.elsewhere(plan, 'Theirs still.')
        self.types(editor, 'Mine', still=False)
        self.has(window, editor.elsewhere.get_mapped)
        editor.view.get_buffer().undo()
        self.click(editor.keep_this)
        self.has(window, lambda: editor.still and not editor.elsewhere.get_visible())
        self.assertEqual((editor.text(), self.kept(plan)['text']), ('Mine, and more.', 'Mine, and more.'))
        self.elsewhere(plan, 'Theirs again.')
        self.types(editor, 'Mine, at last.', still=False)
        self.has(window, editor.elsewhere.get_mapped)
        self.click(editor.use_other)
        self.has(window, lambda: editor.still and not editor.elsewhere.get_visible())
        self.assertEqual((editor.text(), self.kept(plan)['text']), ('Theirs again.', 'Theirs again.'))
        editor.view.get_buffer().undo()
        self.assertEqual(editor.text(), 'Mine, at last.')
        # This one given up, the other is there still, and said to be.
        self.has(window, lambda: editor.still)
        self.elsewhere(plan, 'Theirs, the last.')
        self.types(editor, 'Mine, no more.', still=False)
        self.has(window, editor.elsewhere.get_mapped)
        self.click(editor.cancel)
        self.answers(self.asked(window), 'discard')
        self.shows(plan, 1, met=lambda window: window.editor is None and window.unsaved_line.get_mapped())
        self.assertEqual(self.kept(plan)['text'], 'Theirs, the last.')


    def test_a_refusal_on_its_way_as_it_is_closed_keeps_the_editor_open_until_the_person_says(self):
        plan = self.plan(text='One.')
        window = self.open(plan, 1)
        editor = self.edits(window)
        self.types(editor, 'Mine.')
        self.elsewhere(plan, 'Theirs.')
        self.types(editor, 'Mine, more.', still=False)
        self.key(window, 'Escape')
        self.answers(self.asked(window), 'keep')
        self.assertFalse(editor.view.get_editable())  # nothing is typed that would be lost
        self.has(window, lambda: editor.elsewhere.get_mapped() and not editor.busy)
        self.assertEqual((window.editor, editor.text(), self.kept(plan)['text'], holds_focus(editor.view)), (editor, 'Mine, more.', 'Theirs.', True))
        self.click(editor.keep_this)
        self.has(window, lambda: editor.still)
        for close in (window.leave, lambda: Gtk.Window.close(window)):  # by Escape, and by the window's own button
            self.elsewhere(plan, 'Theirs again.')
            self.types(editor, editor.text() + ' More.', still=False)
            close()
            close()  # twice: one question
            dialog = self.asked(window)
            self.assertEqual(dialog.get_body(), _('The text you wrote for the document cannot be kept as it is. It is lost if you close the window.'))
            self.answers(dialog, 'cancel')
            self.has(window, lambda: window.question is None and editor.elsewhere.get_mapped() and not editor.busy)
            self.click(editor.keep_this)
            self.has(window, lambda: editor.still)
        self.assertEqual(self.kept(plan)['text'], 'Mine, more. More. More.')
        # Given up, it is gone, and the other is gone on with.
        self.elsewhere(plan, 'Theirs at last.')
        self.types(editor, 'No more.', still=False)
        window.leave()
        self.answers(self.asked(window), 'leave')
        pump_until(lambda: window.closed, timeout=WAIT)
        window = self.open(plan, 1)
        editor = self.edits(window)
        self.assertEqual((editor.text(), editor.elsewhere.get_visible()), ('Theirs at last.', False))

    def test_closed_unasked_or_with_no_answer_it_stays_wanted_and_is_gone_on_with(self):
        plan = self.plan(text='One.')
        window = self.open(plan, 1)
        editor = self.edits(window)
        self.types(editor, 'Mine.')
        self.elsewhere(plan, 'Theirs.')
        self.types(editor, 'Mine, more.', still=False)
        window.close()  # as Tureen quits, which the person then thinks better of
        self.assertTrue(window.closed)
        pump_until(lambda: editor.keeping.idle, timeout=WAIT)
        window = self.open(plan, 1)
        editor = self.edits_again(window)
        self.assertEqual((editor.text(), editor.elsewhere.get_mapped(), self.kept(plan)['text']), ('Mine, more.', True, 'Theirs.'))
        self.click(editor.keep_this)
        self.has(window, lambda: editor.still)
        # A call that is not answered holds no window for ever, and one that failed is made again.
        keep, goes_on = self.engine.keep_plan_text, threading.Event()
        self.addCleanup(goes_on.set)

        def waits(params):
            goes_on.wait(WAIT)
            return keep(params)
        with patch.object(self.engine, 'keep_plan_text', waits), patch.object(plan_keeping, 'CALL_SECONDS', 0.3):
            self.types(editor, 'Mine, late.', still=False)
            window.leave()
            pump_until(lambda: window.closed, timeout=WAIT)
            self.assertEqual(self.kept(plan)['text'], 'Mine, more.')
            goes_on.set()
            pump_until(lambda: editor.keeping.settled, timeout=WAIT)
        self.assertEqual(self.kept(plan)['text'], 'Mine, late.')
        window = self.open(plan, 1)
        editor = self.edits(window)
        with self.failing():
            self.types(editor, 'Mine, at last.', still=False)
            window.leave()
            pump_until(lambda: window.closed and editor.keeping.failing, timeout=WAIT)
            self.assertIsNone(window.question)
        self.main._retry_writes()
        pump_until(lambda: editor.keeping.settled, timeout=WAIT)
        self.assertEqual(self.kept(plan)['text'], 'Mine, at last.')
        # Quitting with one that stands against another window's is not held up, as it is said at it that it is not kept.
        window = self.open(plan, 1)
        editor = self.edits(window)
        self.elsewhere(plan, 'Theirs too.')
        self.types(editor, 'Mine too.', still=False)
        self.has(window, editor.elsewhere.get_mapped)
        self.quits()

    def test_a_discard_that_fails_lets_go_of_nothing_and_holds_up_no_quit(self):
        plan = self.plan(text='One.')
        window = self.open(plan, 1)
        editor = self.edits(window)
        self.types(editor, 'Mine.')

        def discards():
            self.click(editor.cancel)
            self.answers(self.asked(window), 'discard')
        # Made though it was not answered: the text is kept anew. While the connection is away it is held.
        for made in (True, False):
            self.types(editor, editor.text() + ' More.', still=False)  # which is not kept yet
            with self.subTest(made=made), self.failing(lambda text, made=made: made and text is None):
                discards()
                self.has(window, lambda: editor.refused.get_mapped() and not editor.busy and editor.keeping.failing)
                self.assertEqual((editor.refused.get_text(), editor.keeping.failing, editor.keeping.dirty), ('The connection was lost', True, True))
            self.main._retry_writes()
            self.has(window, lambda: editor.still and not editor.keeping.failing)
            self.assertEqual(self.kept(plan)['text'], editor.text())
        # By the line under the document: with nothing waiting, and with a text that is.
        self.key(window, 'Escape')
        self.answers(self.asked(window), 'keep')
        self.shows(plan, 1, met=lambda window: window.editor is None and window.unsaved_line.get_mapped())
        for waiting in (False, True):
            keeping = self.main.project_windows.text_of(plan)
            if waiting:
                editor = self.edits(window)
                with self.failing():
                    self.types(editor, 'Waiting.', still=False)
                    self.key(window, 'Escape')
                    self.answers(self.asked(window), 'keep')
                    self.shows(plan, 1, met=lambda window: window.editor is None and editor.keeping.failing)
                keeping = editor.keeping
            with self.subTest(waiting=waiting), self.failing():
                self.click(window.discard_button)
                self.answers(self.asked(window), 'discard')
                self.has(window, lambda: window.failure.get_text() == 'The connection was lost' and keeping.idle)
                self.assertEqual((keeping.failing, keeping.dirty, window.unsaved_line.get_visible()), (waiting, waiting, True))
            self.main._retry_writes()
            pump_until(lambda: keeping.settled, timeout=WAIT)
            self.assertEqual(self.kept(plan)['text'], 'Waiting.' if waiting else 'Mine. More. More.')
        # Once more, and it is gone.
        self.click(window.discard_button)
        self.answers(self.asked(window), 'discard')
        self.has(window, lambda: not window.unsaved_line.get_visible() and window.still())
        self.assertIsNone(self.kept(plan))
        editor = self.edits(window)
        self.types(editor, 'Mine.')
        with self.failing():
            discards()
            self.has(window, lambda: editor.keeping.failing and not editor.busy)
        discards()
        self.shows(plan, 1, met=lambda window: window.editor is None and not window.unsaved_line.get_visible())
        self.assertIsNone(self.kept(plan))
        self.assertFalse(editor.keeping.failing)
        self.quits()

    def test_of_two_that_failed_the_one_that_was_stored_is_no_other_window_s(self):
        plan = self.plan(text='One.')
        window = self.open(plan, 1)
        editor = self.edits(window)
        with self.failing(lambda text: text == 'Mine.'):  # the first was made, though not answered, and the second not even sent
            for text in ('Mine.', 'Mine, more.'):
                with patch.object(editor.keeping, '_tell_failed') as told:
                    self.types(editor, text, still=False)
                    self.has(window, lambda told=told: told.called)
        self.assertEqual(self.kept(plan)['text'], 'Mine.')
        self.types(editor, 'Mine, at last.', still=False)
        self.has(window, lambda: editor.still)
        self.assertEqual((self.kept(plan)['text'], editor.elsewhere.get_visible(), editor.keeping.failing), ('Mine, at last.', False, False))

    def test_an_answer_that_was_lost_is_no_other_window_and_is_made_again(self):
        plan = self.plan(text='One.')
        window = self.open(plan, 1)
        editor = self.edits(window)
        keep = self.engine.keep_plan_text

        def lost(params):
            keep(params)
            raise ConnectionClosed('The connection was lost')
        with patch.object(self.engine, 'keep_plan_text', lost):
            self.types(editor, 'Mine.', still=False)
            self.has(window, lambda: editor.keeping.failing and editor.keeping in self.main._failed_drafts)
        self.assertEqual(self.kept(plan)['text'], 'Mine.')
        self.types(editor, 'Mine, more.', still=False)
        for text in list(self.main._failed_drafts):  # as the window does once it has attached again
            text.retry()
        self.has(window, lambda: editor.still and not editor.keeping.failing)
        self.assertEqual((self.kept(plan)['text'], editor.elsewhere.get_visible(), self.main._save_error_dialog), ('Mine, more.', False, None))


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class PlaceTests(EditorCase):
    TEXT = ''.join(f'# Part {n}\n\n' + 'Words of it.\n\n' * 30 for n in range(1, 9))

    def top(self, window, heading):
        """How far a heading of the preview is from the top of what is in sight."""
        return abs(PlanWindowCase.top(self, window, heading))

    def test_it_is_kept_from_the_text_to_its_preview_and_back_by_the_heading_above(self):
        plan = self.plan(text='One.')
        window = self.open(plan, 1)
        editor = self.edits(window)
        self.types(editor, self.TEXT)
        self.has(window, lambda: len(window.headings) == 8)
        # A heading under Contents is gone to in the text.
        window.contents.emit('row-activated', window.contents.get_row_at_index(4))
        buffer = editor.view.get_buffer()

        def cursor():
            return buffer.get_iter_at_mark(buffer.get_insert()).get_offset()
        self.assertEqual(cursor(), self.TEXT.index('# Part 5'))

        def in_sight():
            shown = editor.view.get_visible_rect()
            return shown.y <= editor.view.get_iter_location(buffer.get_iter_at_offset(cursor())).y < shown.y + shown.height
        self.has(window, in_sight)
        self.click(editor.preview)
        self.shows(plan, UNSAVED)
        self.has(window, lambda: window.scrolled.get_vadjustment().get_value() > 0 and self.top(window, window.headings[4]) <= 2)
        # Back with nothing moved the text is where it was; from under another heading, at that.
        buffer.place_cursor(buffer.get_iter_at_offset(self.TEXT.index('# Part 5') + 30))
        self.click(editor.edit)
        self.has(window, editor.view.get_mapped)
        self.assertEqual(cursor(), self.TEXT.index('# Part 5') + 30)
        self.click(editor.preview)
        self.has(window, lambda: self.top(window, window.headings[4]) <= 2)
        window.contents.emit('row-activated', window.contents.get_row_at_index(1))
        self.has(window, lambda: self.top(window, window.headings[1]) <= 2)
        self.click(editor.edit)
        self.has(window, editor.view.get_mapped)
        self.assertEqual(cursor(), self.TEXT.index('# Part 2'))
        self.assertTrue(holds_focus(editor.view))
        # Under the last heading, which cannot be at the top, it stays where it was too.
        buffer.place_cursor(buffer.get_end_iter())
        end = len(self.TEXT + '# End\n\nIt ends.')
        buffer.insert_at_cursor('# End\n\nIt ends.')
        editor.view.scroll_to_mark(buffer.get_insert(), 0, False, 0, 0)
        self.has(window, lambda: len(window.headings) == 9 and in_sight())
        self.click(editor.preview)
        self.shows(plan, UNSAVED)
        adjustment = window.scrolled.get_vadjustment()
        self.has(window, lambda: adjustment.get_value() > 0 and adjustment.get_value() >= adjustment.get_upper() - adjustment.get_page_size() - 1)
        self.click(editor.edit)
        self.has(window, editor.view.get_mapped)
        self.assertEqual(cursor(), end)

    def test_contents_follow_the_text_and_keep_their_rows(self):
        plan = self.plan(text='# One\n\n## Two\n')
        window = self.open(plan, 1)
        editor = self.edits(window)
        self.has(window, lambda: [heading.words for heading in window.headings] == ['One', 'Two'])
        first = window.contents.get_row_at_index(0)
        measured, on_the_main_loop = plan_text.measured, []

        def measures(*given):
            on_the_main_loop.append(threading.current_thread() is threading.main_thread())
            return measured(*given)
        with patch.object(plan_text, 'measured', measures):  # as one types, on a worker alone
            self.types(editor, f'# {MARKUP}\n\n## Two\n\n### Three\n', still=False)
            window.contents.emit('row-activated', first)
            self.has(window, lambda: len(window.headings) == 3)
        self.assertEqual(on_the_main_loop, [False])
        self.assertIs(window.contents.get_row_at_index(0), first)
        self.assertEqual((first.label.get_text(), first.label.get_use_markup(), first.button.get_visible()), (MARKUP, False, False))
        window.contents.get_row_at_index(2).grab_focus()
        self.types(editor, '# \\*One\\*\n')
        self.has(window, lambda: len(window.headings) == 1)
        self.assertEqual(window.headings[0].words, '*One*')  # as it is drawn
        self.assertTrue(holds_focus(editor.view))
        # The document again: its own, with their menu.
        self.choose(window.choice, 1)
        self.shows(plan, 1, met=lambda window: [heading.words for heading in window.headings] == ['One', 'Two'] and window.contents.get_row_at_index(0).button.get_visible())

    def test_with_no_gtksourceview_the_text_is_written_as_well(self):
        plan = self.plan(text='One.')
        window = self.open(plan, 1)
        with patch.object(json_view, 'GtkSource', None):
            editor = self.edits(window)
        self.assertIs(type(editor.view), Gtk.TextView)
        self.assertEqual((editor.view.get_accepts_tab(), editor.view.get_wrap_mode(), editor.view.get_left_margin()), (False, Gtk.WrapMode.WORD_CHAR, 12))
        self.types(editor, 'By hand.')
        editor.view.get_buffer().undo()
        self.assertEqual(editor.text(), 'One.')
        self.types(editor, 'By hand.')
        self.click(editor.save)
        self.saved(plan, 2)
        self.assertEqual(self.text_of(plan), 'By hand.')

    def test_narrow_and_right_to_left_nothing_is_wider_than_the_window(self):
        plan = self.plan(text='# One\n')
        self.addCleanup(Gtk.Widget.set_default_direction, Gtk.TextDirection.LTR)
        for direction in (Gtk.TextDirection.LTR, Gtk.TextDirection.RTL):
            Gtk.Widget.set_default_direction(direction)
            with self.subTest(direction=direction):
                window = self.open(plan, self.reads(plan)['newest']['version'])
                window.set_default_size(LEAST[0], 700)
                self.has(window, lambda window=window: window.split.get_collapsed() and 0 < window.get_width() <= LEAST[0])
                editor = self.edits(window)
                self.types(editor, 'w' * 200 + '\n\n```diagram\n' + 'missing-' * 7 + 'x\n```\n')
                self.agent_writes(plan, f'# {direction}\n')
                self.has(window, editor.since.get_mapped)
                self.click(editor.preview)
                self.has(window, editor.faults.get_mapped)
                for widget in (editor.head, window.document):
                    self.assertLessEqual(widget.measure(Gtk.Orientation.HORIZONTAL, -1).minimum, LEAST[0])
                self.click(editor.edit)
                self.has(window, editor.view.get_mapped)
                for button in (editor.edit, editor.preview, editor.link, editor.cancel, editor.anyway, editor.compare):
                    self.has(window, lambda button=button: self.inside(window, button))
                self.click(editor.cancel)
                self.answers(self.asked(window), 'discard')
                self.has(window, lambda window=window: window.editor is None and window.still())
                window.close()

    @staticmethod
    def inside(window, widget):
        found, bounds = widget.compute_bounds(window)
        return found and bounds.get_width() > 0 and bounds.get_x() >= 0 and bounds.get_x() + bounds.get_width() <= window.get_width()


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class LinkTests(EditorCase):
    def dialog(self, window, editor):
        self.key(window, '<Control>k')
        dialog = self.asked(window, PlanLinkDialog)
        self.has(window, lambda: bool(dialog.plans) and not dialog.notice.get_visible())
        return dialog

    @staticmethod
    def said(box):
        return [words(row) for row in rows(box) if row.get_child_visible()]

    def picks(self, window, dialog, plan, heading=0):
        row = next(row for row in rows(dialog.listed) if row.plan['id'] == plan)
        dialog.listed.select_row(row)
        self.has(window, lambda: plan in dialog.sections and len(rows(dialog.headings)) > heading)
        dialog.headings.select_row(rows(dialog.headings)[heading])

    def puts(self, window, dialog):
        self.click(dialog.insert_button)
        self.has(window, lambda: window.question is None and holds_focus(window.editor.view))

    def test_to_a_plan_and_to_a_heading_of_two_of_the_same_words_with_the_words_that_were_selected(self):
        plan = self.plan('Here', text='One.')
        store = self.plan('The *store* [1]', text='# Store\n\n## Tests\n\nA.\n\n# Other\n\n## Tests\n\nB.\n')
        done = self.plan(MARKUP)
        self.engine.put_project_plan({'id': done, 'finished': True})
        numbers = {each: self.reads(each)['number'] for each in (plan, store, done)}
        window = self.open(plan, 1)
        editor = self.edits(window)
        self.types(editor, '# Here now\n\nSee a[0] and .\n')
        buffer = editor.view.get_buffer()
        at = editor.text().index('a[0]')
        buffer.select_range(buffer.get_iter_at_offset(at), buffer.get_iter_at_offset(at + 4))
        dialog = self.dialog(window, editor)
        # By their names, a finished one last; of this one the headings are the text's, of the others those of their newest version.
        self.assertEqual(self.said(dialog.listed), ['Here', 'The *store* [1]', _('{name} (finished)').format(name=MARKUP)])
        self.assertEqual((self.said(dialog.headings), dialog.search.get_visible()), ([_('The Whole Plan'), 'Here now'], False))
        self.picks(window, dialog, store, 2)
        self.assertEqual(self.said(dialog.headings), [_('The Whole Plan'), 'Store', 'Store › Tests', 'Other', 'Other › Tests'])
        self.picks(window, dialog, store, 4)
        self.puts(window, dialog)
        self.assertEqual(editor.text(), f'# Here now\n\nSee [a&#91;0&#93;](plan:{numbers[store]}#tests-1) and .\n')
        # With nothing selected, the plan's name and the heading, as they are and not as marks.
        buffer.place_cursor(buffer.get_iter_at_offset(editor.text().index(' .') + 1))
        dialog = self.dialog(window, editor)
        self.picks(window, dialog, store, 2)
        self.puts(window, dialog)
        self.assertIn(f'and [The \\*store\\* &#91;1&#93;: Tests](plan:{numbers[store]}#tests).', editor.text())
        dialog = self.dialog(window, editor)
        self.picks(window, dialog, done)
        self.puts(window, dialog)
        self.click(editor.preview)
        self.shows(plan, UNSAVED, met=lambda window: window._numbers is not None)
        line = next(label for label in labels(window.view) if 'See' in label.get_text())
        self.has(window, lambda: line.get_text().split('\n')[-1].strip() == f'See a[0] and The *store* [1]: Tests{MARKUP}.' and line.get_label().count('<a href=') == 3)
        self.click(editor.save)
        self.saved(plan, 2)
        self.assertEqual(self.reads(plan)['versions'][0]['links'], sorted([numbers[store], numbers[done]]))

    def test_more_than_ten_are_looked_through_and_cancel_leaves_the_text(self):
        plan = self.plan('Here', text='One.')
        for number in range(SEARCHED):
            self.plan(f'Plan {number}', text=None)
        window = self.open(plan, 1)
        editor = self.edits(window)
        dialog = self.dialog(window, editor)
        self.has(window, dialog.search.get_mapped)
        dialog.search.set_text('plan 7')
        self.has(window, lambda: self.said(dialog.listed) == ['Plan 7'] and dialog.chosen['name'] == 'Plan 7')
        dialog.search.set_text('none of it')
        self.has(window, lambda: self.said(dialog.listed) == [] and dialog.notice.get_text() == _('No plan has this name.'))
        self.assertFalse(dialog.insert_button.get_sensitive())
        self.click(dialog.cancel_button)
        self.has(window, lambda: window.question is None)
        self.assertEqual((editor.text(), editor.unsaved), ('One.', False))


if __name__ == '__main__':
    unittest.main()
