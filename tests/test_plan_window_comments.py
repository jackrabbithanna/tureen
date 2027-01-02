"""The person's comments in the plan's window (step 14, WP-333): a passage selected in the document as it is drawn and
commented, the whole plan commented, the list of them, where one button sends them (back with the plan, to a run at work,
into the next task), what a failed sending keeps, and that they outlive the window, the tab and the application. A real
window over a real engine, the host's chat scripted. Needs a display."""
from gettext import gettext as _, ngettext
import threading
import unittest
from unittest.mock import patch

from gi.repository import Gdk, Gtk

import store_reads
from src.runtime import Runtime
from src import plan_comments
from src.drafts import read_draft
from src.engine import records as rec
from src.widgets import plan_window as pw
from src.widgets import timeline as tl
from src.widgets.plan_comment_list import selectable
from test_agent_view import WAIT, kit_tools, shapes
from test_chat_view import answer, calls
from test_plan_page import words
from test_plan_window import FIRST, LONG, SECOND, PlanWindowCase, write
from test_ui import pump_until

BLOCKS = ('# Tidy\n\nThe notes are in three places.\n\n## Commands\n\n```\nls -l\nrm -r old\n```\n\n| Place | Kept |\n| --- | --- |\n'
          '| Attic | never |\n\n## Risks\n\nThe risk is **small**, and\nit is known.')


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class PlanCommentTests(PlanWindowCase):

    # As the person does it.

    def select(self, plan, passage):
        """The words `passage` selected in the document, as a drag over them selects them."""
        for part in selectable(plan._views):
            if isinstance(part, Gtk.TextView):
                buffer = part.get_buffer()
                text = buffer.get_text(*buffer.get_bounds(), True)
                if passage in text:
                    at = text.index(passage)
                    buffer.select_range(buffer.get_iter_at_offset(at), buffer.get_iter_at_offset(at + len(passage)))
                    break
            elif passage in part.get_text():
                at = part.get_text().index(passage)
                part.select_region(at, at + len(passage))
                break
        else:
            self.fail(f'{passage!r} is not drawn')
        pump_until(plan.comment.get_sensitive, timeout=WAIT)

    def write_words(self, plan, said):
        pump_until(lambda: plan.form.words.get_mapped() and plan.form.words.is_focus(), timeout=WAIT)
        plan.form.words.get_buffer().set_text(said)
        pump_until(plan.form.add.get_sensitive, timeout=WAIT)
        self.click(plan.form.add)
        pump_until(lambda: not plan.form.get_visible(), timeout=WAIT)

    def comment(self, plan, passage, said):
        """A comment on a passage, or on the whole plan with None."""
        count = len(plan.listed.rows)
        if passage is None:
            self.click(plan.listed.whole)
        else:
            self.select(plan, passage)
            self.click(plan.comment)
        self.write_words(plan, said)
        pump_until(lambda: len(plan.listed.rows) == count + 1, timeout=WAIT)
        return plan.listed.rows[-1]

    def title(self, count):
        return ngettext('Comments ({n})', 'Comments ({n})', count).format(n=count) if count else _('Comments')

    def offers(self, plan, label):
        """The one button, once it says where the comments go and may be pressed."""
        pump_until(lambda: plan.listed.send_words.get_text() == label and plan.listed.send.get_mapped()
                   and plan.listed.send.get_sensitive(), timeout=WAIT)
        return plan.listed.send

    def kept(self, tab):
        """The comments the session's draft holds in the store, every write of it made."""
        pump_until(lambda: tab.draft.idle and not tab.draft.dirty, timeout=WAIT)
        found = read_draft(self.runtime.engine, tab.strategy.chat_id) or {'settings': {}}
        return [each['text'] for each in found['settings'].get('planComments') or ()]

    def test_a_passage_and_the_whole_plan_are_commented_edited_and_removed(self):
        tab, plan = self.written(FIRST)
        self.assertEqual((plan.comment.get_label(), plan.comment.get_sensitive()), (_('Comment'), False))
        self.assertEqual((plan.listed.title.get_text(), plan.listed.send.get_visible()), (_('Comments'), False))
        row = self.comment(plan, 'three places', ' Which three? ')
        self.assertEqual(plan.comments.all, [{'quote': 'three places', 'heading': 'Tidy', 'version': 1,
                                              'text': 'Which three?'}])
        self.assertEqual([label.get_text() for label in (row.quote, row.under, row.words)],
                         ['three places', 'Tidy', 'Which three?'])
        self.assertFalse(row.gone.get_visible())
        self.assertTrue(row.get_activatable() and Gtk.test_accessible_has_property(row, Gtk.AccessibleProperty.LABEL))
        whole = self.comment(plan, None, 'Shorter.')
        self.assertEqual((whole.quote.get_text(), whole.under.get_visible()), (_('On the whole plan'), False))
        self.assertEqual(plan.listed.title.get_text(), self.title(2))
        self.assertEqual(self.kept(tab), ['Which three?', 'Shorter.'])
        # Edited; the form given up changes nothing.
        self.click(plan.listed.rows[0].edit)
        self.assertEqual((plan.form.text(), plan.form.add.get_label()), ('Which three?', _('Save')))
        self.write_words(plan, 'Name the three.')
        self.assertEqual(plan.listed.rows[0].words.get_text(), 'Name the three.')
        self.click(plan.listed.rows[0].edit)
        plan.form.words.get_buffer().set_text('Never kept.')
        plan._escape()
        self.assertFalse(plan.form.get_visible() or plan.closed)
        self.assertEqual(self.kept(tab), ['Name the three.', 'Shorter.'])
        # Removed, the focus on the next one's Remove.
        self.click(plan.listed.rows[0].remove)
        self.assertEqual((plan.listed.title.get_text(), len(plan.listed.rows)), (self.title(1), 1))
        pump_until(lambda: plan.listed.rows[0].remove.is_focus(), timeout=WAIT)
        self.click(plan.listed.rows[0].remove)
        self.assertEqual((plan.listed.title.get_text(), plan.listed.send.get_visible()), (_('Comments'), False))
        self.assertEqual(self.kept(tab), [])

    def test_the_shortcut_and_the_menu_comment_and_a_selection_gone_puts_the_button_off(self):
        _tab, plan = self.written(FIRST)
        controllers = plan.observe_controllers()
        keys = next(each.get_item(n) for each in (controllers.get_item(at) for at in range(controllers.get_n_items()))
                    if isinstance(each, Gtk.ShortcutController) for n in range(each.get_n_items())
                    if each.get_item(n).get_trigger().equal(Gtk.ShortcutTrigger.parse_string(pw.COMMENT_KEYS)))
        self.assertFalse(plan.can_comment.get_enabled())
        self.select(plan, 'Read them')
        self.assertTrue(plan.can_comment.get_enabled())
        part = next(each for each in selectable(plan._views) if 'Read them' in each.get_text())
        self.assertIs(part.get_extra_menu(), plan.menu)
        self.assertTrue(part.activate_action('plan.comment', None))
        self.assertEqual(plan.form.quote.get_text(), 'Read them')
        # One being written is kept.
        plan.form.words.get_buffer().set_text('Half')
        self.click(plan.listed.whole)
        self.assertEqual((plan.form.quote.get_text(), plan.form.text()), ('Read them', 'Half'))
        self.click(plan.form.cancel)
        keys.get_action().activate(0, plan, None)
        self.assertEqual(plan.form.quote.get_text(), 'Read them')
        self.click(plan.form.cancel)
        part.select_region(0, 0)
        pump_until(lambda: not plan.comment.get_sensitive() and not plan.can_comment.get_enabled(), timeout=WAIT)
        keys.get_action().activate(0, plan, None)
        self.assertEqual(plan.form.quote.get_text(), _('On the whole plan'))

    def test_a_heading_code_a_table_s_cell_and_lines_are_quoted_as_they_are_drawn(self):
        _tab, plan = self.written(BLOCKS)
        pump_until(lambda: any('never' in each.get_text() for each in selectable(plan._views)
                               if isinstance(each, Gtk.Label)), timeout=WAIT)
        for passage, heading in (('Commands', 'Tidy'), ('rm -r old', 'Commands'), ('never', 'Commands'),
                                 ('small', 'Risks'), ('Tidy', '')):
            self.comment(plan, passage, 'Why?')
            self.assertEqual({key: plan.comments.all[-1][key] for key in ('quote', 'heading')},
                             {'quote': passage, 'heading': heading})

    def test_a_newer_version_without_the_passage_says_so_and_a_row_goes_to_its_passage_or_heading(self):
        first = LONG.replace('### The end', 'Only once here.\n\n### The end')
        tab, plan = self.written(first, LONG)
        self.choose(plan.choice, 1)
        self.shows(tab, 1)
        adjustment = plan.scrolled.get_vadjustment()
        pump_until(lambda: adjustment.get_upper() > 2 * adjustment.get_page_size() > 0, timeout=WAIT)
        self.comment(plan, 'Only once here.', 'Why once?')
        self.comment(plan, 'What part 4 does', 'Say more.')
        self.assertEqual([row.gone.get_visible() for row in plan.listed.rows], [False, False])
        plan.listed.rows[1].activate()
        pump_until(lambda: self.in_view(plan, plan.headings[4]) or adjustment.get_value() > 0, timeout=WAIT)
        self.choose(plan.choice, 2)
        self.shows(tab, 2)
        gone, found = plan.listed.rows
        self.assertEqual((gone.gone.get_text(), gone.gone.get_visible()), (_('Not in version {n}.').format(n=2), True))
        self.assertEqual(gone.under.get_text(), 'Part 8 · ' + _('on version {n}').format(n=1))
        self.assertEqual((found.gone.get_visible(), found.quote.get_text()), (False, 'What part 4 does'))
        pump_until(lambda: adjustment.get_upper() > 2 * adjustment.get_page_size() > 0, timeout=WAIT)
        # A jump is made once, by the layout as it is then; on a slow machine the document's height is still growing
        # (it timed out once on CI), so the row is activated again until the heading is where the jump put it.
        def there():
            if adjustment.get_value() > 0 and self.in_view(plan, plan.headings[8]):
                return True
            gone.activate()
            return False
        pump_until(there, timeout=WAIT)

    def test_while_two_versions_are_compared_the_blocks_of_the_one_shown_take_comments(self):
        tab, plan = self.written(FIRST, SECOND)
        self.choose(plan.compared, 1)
        self.shows(tab, 2, 1)
        self.comment(plan, 'four places', 'Which four?')
        self.assertEqual(plan.comments.all[0], {'quote': 'four places', 'heading': 'Tidy', 'version': 2,
                                                'text': 'Which four?'})
        # One removed is not the shown version's.
        removed = next(change for change in plan.changes if 'The risk is small.' in words(change))
        label = selectable([removed.view])[0]
        label.select_region(0, 5)
        pump_until(lambda: not plan.comment.get_sensitive(), timeout=WAIT)

    def test_while_a_long_version_is_drawn_they_are_away_and_words_selected_meanwhile_can_be_commented_on_after(self):
        tab, plan = self.written(LONG, LONG.replace('does', 'did'))
        self.comment(plan, 'What part 8 did', 'When?')
        goes_on = self.holds_the_rest()
        plan.listed.rows[0].remove.grab_focus()
        self.choose(plan.choice, 1)
        self.shows(tab, 1)
        self.assertEqual((plan.whole, plan.comment.get_visible(), plan.listed.get_visible(), plan.toggle.get_visible()), (False, False, False, True))
        self.assertIs(plan.get_focus(), plan.scrolled)
        label = next(each for each in selectable(plan._views) if 'The goal.' in each.get_text())
        at = label.get_text().index('The goal.')
        label.select_region(at, at + len('The goal.'))
        pump_until(lambda: not plan._looking, timeout=WAIT)
        self.assertFalse(plan.comment.get_sensitive())
        goes_on(plan)
        self.assertEqual((plan.comment.get_visible(), plan.listed.get_visible(), len(plan.listed.rows)), (True, True, 1))
        pump_until(plan.comment.get_sensitive, timeout=WAIT)
        self.click(plan.comment)
        self.write_words(plan, 'Whose?')
        pump_until(lambda: len(plan.listed.rows) == 2, timeout=WAIT)
        self.assertEqual([(each['quote'], each['version']) for each in plan.comments.all], [('What part 8 did', 2), ('The goal.', 1)])
        self.click(plan.listed.rows[0].remove)
        pump_until(lambda: len(plan.listed.rows) == 1, timeout=WAIT)
        self.assertEqual([each['text'] for each in plan.comments.all], ['Whose?'])

    def test_sent_back_with_comments_the_run_goes_on_and_the_next_version_shows_what_changed(self):
        tab, row, plan = self.planned(calls(write(FIRST)), answer('Again.'))
        self.comment(plan, 'four places', 'There are three.')
        self.comment(plan, None, 'Name the risk.')
        expected = plan_comments.message(plan.comments.all, 2, '')
        self.assertIn('1. On "four places" (under "Tidy"):\nThere are three.\n\n2. On the whole plan:\n', expected)
        self.click(self.offers(plan, _('Send Back With Comments')))
        self.asked(tab, 3)
        self.assertEqual(row.fields['payload'], {'optionId': 'plan_revise', 'version': 2, 'message': expected})
        self.assertIn({'role': 'user', 'content': expected},
                      [{key: each.get(key) for key in ('role', 'content')}
                       for each in self.chat.call_args.kwargs['messages']])
        pump_until(lambda: not plan.listed.rows and not plan.comments.all, timeout=WAIT)
        self.assertEqual(self.kept(tab), [])
        pump_until(plan.other.get_visible, timeout=WAIT)
        self.click(plan.other_button)
        self.shows(tab, 3)
        self.choose(plan.compared, 2)
        self.shows(tab, 3, 2)
        self.assertTrue(plan.changes and 'three places' in words(plan.changes[0].view))

    def test_comments_wait_for_the_version_asked_about_and_one_refused_keeps_them(self):
        tab, row, plan = self.planned(answer('Done.'))
        self.comment(plan, 'four places', 'Which?')
        self.choose(plan.choice, 1)
        self.shows(tab, 1)
        self.assertFalse(plan.listed.send.get_sensitive())
        self.assertEqual(plan.listed.note.get_text(), _('The question is about version {n}.').format(n=2))
        # The window still holds a question about version 1, as one drawn before the newer was asked about.
        item, = [each for each in pw.open_questions(tab.answers.newest()) if pw.plan_question(each.fields)]
        real = item.fields['metadata']
        item.fields['metadata'] = {**real, 'planApproval': {**real['planApproval'], 'version': 1}}
        plan.moved()
        self.click(self.offers(plan, _('Send Back With Comments')))
        pump_until(lambda: plan.failure.get_visible() and not tab._answering, timeout=WAIT)
        self.assertIn('2', plan.failure.get_text())
        self.assertEqual((row.fields.get('state'), len(plan.listed.rows), self.kept(tab)), ('open', 1, ['Which?']))
        item.fields['metadata'] = real
        plan.moved()
        self.choose(plan.choice, 2)
        self.shows(tab, 2)
        # Approved instead: they were not sent, and stay.
        pump_until(plan.approve.get_sensitive, timeout=WAIT)
        self.click(plan.approve)
        self.settled_by(tab, row, plan, {'optionId': 'plan_approve', 'version': 2})
        self.settled(tab)
        self.assertEqual(self.kept(tab), ['Which?'])

    def at_work(self, *after):
        """A run that wrote the first version, held before its next turn, with the window open on it; what lets it go."""
        go = threading.Event()
        self.addCleanup(go.set)
        window, _first = self.window()
        tab = self.tab(window)
        self.scripted(calls(write(FIRST)), *after, hold=(1, go))
        self.begin(tab, 'Plan it.')
        self.status(tab, 'running')
        return tab, self.open_from_page(tab, 1), go

    def test_sent_to_a_run_at_work_they_reach_its_next_request(self):
        tab, plan, go = self.at_work(calls(write(SECOND)), answer('Written.'))
        self.comment(plan, 'three places', 'There are four.')
        expected = plan_comments.message(plan.comments.all, 1, '')
        self.assertTrue(expected.endswith(plan_comments.REVISE))
        self.click(self.offers(plan, _('Send Comments')))
        pump_until(lambda: not plan.listed.rows, timeout=WAIT)
        go.set()
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertIn(expected, [each.get('content') for each in self.chat.call_args.kwargs['messages']
                                 if each.get('role') == 'user'])
        self.assertEqual(self.kept(tab), [])
        self.assertIn(expected, [each.fields.get('text') for each in self.rows(tab, tl.USER)])
        pump_until(plan.banner.get_revealed, timeout=WAIT)

    def test_a_message_the_engine_refuses_keeps_them_and_says_why(self):
        tab, plan, go = self.at_work(answer('Written.'))
        self.comment(plan, 'three places', 'Which?')
        with patch.object(self.runtime.engine, 'send', side_effect=RuntimeError('not now')):
            self.click(self.offers(plan, _('Send Comments')))
            pump_until(plan.failure.get_visible, timeout=WAIT)
        self.assertEqual(plan.failure.get_text(), _('The comments could not be sent: {0}').format('not now'))
        self.assertEqual((len(plan.listed.rows), self.kept(tab)), (1, ['Which?']))
        # While the run is stopped there is nowhere to send them, and a line says so.
        with patch.object(tab, '_stopping', True):
            plan.moved()
            self.assertFalse(plan.listed.send.get_sensitive())
            self.assertEqual(plan.listed.note.get_text(), _('They can be sent once the run goes on or has ended.'))
        plan.moved()
        go.set()
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.offers(plan, _('Put Comments in the Next Message'))

    def test_with_no_run_they_are_put_into_the_composer_and_nothing_is_sent(self):
        tab, plan = self.written(FIRST)
        tab.chat_input.entry.restore_draft('Go on.\n')
        self.comment(plan, 'three places', 'Which?')
        expected = 'Go on.\n\n' + plan_comments.message(plan.comments.all, 1, '')
        asked, tasks = self.chat.call_count, len(self.runtime.engine.list_tasks({'pageSize': 100})['tasks'])
        tab.fold()
        self.click(self.offers(plan, _('Put Comments in the Next Message')))
        self.assertEqual(tab.chat_input.entry.read_draft(), expected)
        self.assertFalse(plan.listed.rows or tab.folded)
        pump_until(lambda: tab.chat_input.entry.view.is_focus(), timeout=WAIT)
        self.assertEqual(self.kept(tab), [])
        self.assertEqual(read_draft(self.runtime.engine, tab.strategy.chat_id)['text'], expected)
        self.assertEqual((self.chat.call_count, len(self.runtime.engine.list_tasks({'pageSize': 100})['tasks'])),
                         (asked, tasks))
        # With the plan switched off the next run cannot write it, and is not asked to.
        self.comment(plan, 'Read them', 'All?')
        with patch.object(tab, 'plan_on', return_value=False):
            self.click(self.offers(plan, _('Put Comments in the Next Message')))
        self.assertTrue(tab.chat_input.entry.read_draft().endswith('1. On "Read them" (under "Approach"):\nAll?'))

    def test_they_outlive_the_window_the_tab_a_task_sent_and_the_application(self):
        tab, plan = self.written(FIRST)
        window, session = tab.get_root(), tab.strategy.chat_id
        self.comment(plan, 'three places', 'Which?')
        plan.close()
        plan = self.open_from_page(tab, 1)
        self.assertEqual([row.words.get_text() for row in plan.listed.rows], ['Which?'])
        # A task sent consumes the draft; the comments are kept on.
        self.scripted(*[answer('Done.')] * 9)
        self.begin(tab, 'Go on.')
        pump_until(lambda: len(tab.timeline.session.runs) == 2, timeout=WAIT)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual((self.kept(tab), tab.chat_input.entry.read_draft()), (['Which?'], ''))
        # And so they are by Discard Draft, which discards the task.
        tab.chat_input.entry.restore_draft('Not this.')
        tab.discard_draft()
        self.assertEqual(self.kept(tab), ['Which?'])
        self.close_agent(tab)
        self.assertTrue(plan.closed)
        tab = self.reopen(window, session)
        plan = self.open_from_page(tab, 1)
        pump_until(lambda: [row.words.get_text() for row in plan.listed.rows] == ['Which?'], timeout=WAIT)
        self.comment(plan, None, 'Shorter.')  # not waited for: the end of the application writes it
        with patch.object(self.context, 'shutdown'):
            window.request_shutdown()
            pump_until(lambda: window._allow_close, timeout=WAIT)
        self.agents.remove(tab)
        self.tabs.clear()
        self.runtime.stop()
        self.runtime = Runtime(self.temp.name).start()
        self.context, self.storage = self.runtime.context, self.runtime.context.storage
        self.runtime.context.tools.register('kit', kit_tools())
        self.runtime.context.tools.register('shapes', shapes())
        window, _first = self.window()
        tab = self.reopen(window, session)
        plan = self.open_from_page(tab, 1)
        pump_until(lambda: [row.words.get_text() for row in plan.listed.rows] == ['Which?', 'Shorter.'], timeout=WAIT)
        # A session removed takes them with it.
        self.runtime.engine.delete_session({'contextId': session})
        pump_until(lambda: plan.closed and store_reads.settled(self.storage), timeout=WAIT)
        self.assertIsNone(self.runtime.engine.get_draft({'id': session}))

    def test_a_draft_edited_before_its_comments_were_read_keeps_them(self):
        tab, plan = self.written(FIRST)
        self.comment(plan, 'three places', 'Which?')
        self.assertEqual(self.kept(tab), ['Which?'])
        found = read_draft(self.runtime.engine, tab.strategy.chat_id)
        # As a tab just opened, typed in before its draft was read.
        tab.rows.comments.all, tab.draft.revision = [], 0
        tab.chat_input.entry.restore_draft('Typed.')
        self.assertTrue(tab.draft.dirty)
        tab.restore_draft(found)
        self.assertEqual((tab.chat_input.entry.read_draft(), [row.words.get_text() for row in plan.listed.rows]),
                         ('Typed.', ['Which?']))
        tab.draft.flush()
        self.assertEqual(self.kept(tab), ['Which?'])
        self.assertEqual(read_draft(self.runtime.engine, tab.strategy.chat_id)['text'], 'Typed.')

    def test_where_there_is_no_draft_to_keep_them_no_comment_is_offered(self):
        tab, plan = self.written(FIRST)
        plan.close()
        tab.rows.comments = None  # as on the Activity window's page of a session
        plan = self.open_from_page(tab, 1)
        self.assertFalse(plan.comment.get_visible() or plan.listed.get_visible())
        plan._comment()
        self.assertFalse(plan.form.get_visible())
        self.click(plan.copy)

    def test_at_the_narrowest_the_form_fits_and_the_list_is_reached(self):
        _tab, _row, plan = self.planned(answer('Done.'))
        least = pw.LEAST[0]
        plan.set_default_size(least, 700)
        pump_until(lambda: plan.split.get_collapsed() and 0 < plan.get_width() <= least
                   and not plan.split.get_show_sidebar(), timeout=WAIT)
        with patch.object(pw, 'toast') as told:
            self.comment(plan, 'four places', 'Which of the four places are meant here, and why those?')
        told.assert_called_once_with(plan.scrolled, _('Comment added'))

        def inside(widget):
            found, bounds = widget.compute_bounds(plan)
            return found and widget.get_mapped() and bounds.get_width() > 0 and bounds.get_x() >= 0 \
                and bounds.get_x() + bounds.get_width() <= plan.get_width()
        self.select(plan, 'four places')
        self.click(plan.comment)
        pump_until(lambda: all(inside(each) for each in (plan.form.words, plan.form.add, plan.form.cancel, plan.comment)),
                   timeout=WAIT)
        self.assertLessEqual(plan.toast_overlay.measure(Gtk.Orientation.HORIZONTAL, -1).minimum, least)
        self.click(plan.form.cancel)
        plan.toggle.set_active(True)
        row = plan.listed.rows[0]
        pump_until(lambda: all(inside(each) for each in (row.edit, row.remove, plan.listed.send, plan.listed.whole)),
                   timeout=WAIT)
        self.assertLessEqual(plan.toast_overlay.measure(Gtk.Orientation.HORIZONTAL, -1).minimum, least)
        row.activate()
        pump_until(lambda: not plan.split.get_show_sidebar(), timeout=WAIT)


if __name__ == '__main__':
    unittest.main()
