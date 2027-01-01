"""The plan's window (step 14, WP-332): a session's plan document at full size, opened from the approval card, the
timeline's line of a version and the Plan page; its headings and steps beside it, its versions, two of them compared, a
version written while it is read, Copy and Save as Markdown…, the plan's question answered from it, an older version restored (WP-418), and when it closes. A
real window over a real engine, the host's chat scripted; the file chooser is stood in for. Needs a display."""
from gettext import gettext as _, ngettext
import os
import shutil
import tempfile
import threading
import unittest
from unittest.mock import patch

from gi.repository import Gdk, Gio, GLib, Graphene, Gtk

from src import markdown_view, plan_compare
from src.engine import events as ev
from src.engine import records as rec
from src.settings_policy import PLAN_FIRST
from src.widgets import plan_window as pw
from src.widgets import timeline as tl
from src.widgets.plan_question import plan_question
from test_agent_view import WAIT, AgentCase
from test_chat_view import answer, calls
from test_plan_page import plan_call, texts, words
from test_ui import pump_until

LONG = '# Tidy the notes\n\nThe goal.\n\n' + '\n\n'.join(
    f'## Part {n}\n\n' + f'What part {n} does, and why. ' * 30 for n in range(1, 9)) + '\n\n### The end\n\nDone.\n'
FIRST = '# Tidy\n\nThe notes are in three places.\n\n## Approach\n\nRead them.\n\nThe risk is small.'
SECOND = '# Tidy\n\nThe notes are in four places.\n\n## Approach\n\nRead them.\n\n```\nls -l\n```\n'


def write(text):
    """A call of `write_plan` with the whole document."""
    return {'function': {'name': 'write_plan', 'arguments': {'content': text}}}


class PlanWindowCase(AgentCase):

    def tab(self, window):
        tab = self.opened(window.new_agent_tab())
        tab.switches.files_switch.set_active(False)  # no folder needed
        pump_until(lambda: tab.folder_chosen() and not tab.switches.files_on() and not tab.tools_unread(),
                   timeout=WAIT)
        return tab

    def scripted(self, *replies, hold=None):
        """The host's replies in turn, by how many the model gave before; `hold`: (a turn, an event waited for before it)."""
        def chat(**kwargs):
            turn = sum(1 for message in kwargs.get('messages') or () if message.get('role') == 'assistant')
            if hold is not None and turn == hold[0] and not hold[1].wait(WAIT * 4):
                raise RuntimeError('the turn was never let go')
            return replies[min(turn, len(replies) - 1)](**kwargs)
        self.chat.side_effect = chat

    def written(self, *versions):
        """A tab whose run wrote each of `versions` in turn and ended, and the plan's window opened from its page."""
        window, _first = self.window()
        tab = self.tab(window)
        self.scripted(*(calls(write(text)) for text in versions), answer('Written.'))
        self.begin(tab, 'Plan it.')
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        return tab, self.open_from_page(tab, len(versions))

    def open_from_page(self, tab, version):
        self.show_panel(tab, 'plan')
        page = tab.plan_page
        pump_until(lambda: page.document is not None and page.document['version'] == version, timeout=WAIT)
        self.click(page.open)
        return self.shows(tab, version)

    def shows(self, tab, version, against=None):
        """The plan's window of the tab, once it has drawn a version, and the list of versions is read."""
        pump_until(lambda: tab.rows.plan_window is not None and tab.rows.plan_window.drawn == (version, against)
                   and tab.rows.plan_window.versions and tab.rows.plan_window.get_mapped(), timeout=WAIT)
        return tab.rows.plan_window

    def asked(self, tab, version):
        """The plan's question about `version`, once it waits: its row."""
        def found():
            return next((row for row in self.rows(tab, tl.INTERRUPT) if plan_question(row.fields)
                         and row.fields['metadata']['planApproval']['version'] == version
                         and row.fields.get('state') == 'open'), None)
        pump_until(lambda: found() is not None, timeout=WAIT)
        return found()

    def choose(self, choice, number):
        """A version picked in a drop-down, as the person picks it."""
        pump_until(lambda: number in [each for each, _words in choice.listed], timeout=WAIT)
        choice.set_selected([each for each, _words in choice.listed].index(number))

    def top(self, plan, widget_or_heading):
        """How far from the top of the view a heading's line or a block is, in pixels."""
        if isinstance(widget_or_heading, Gtk.Widget):
            widget, y = widget_or_heading, 0
        else:
            widget = widget_or_heading.label
            y = widget.get_layout_offsets()[1] + widget.get_layout().index_to_pos(widget_or_heading.at).y / 1024
        found, point = widget.compute_point(plan.scrolled, Graphene.Point().init(0, y))
        return point.y if found else None

    def in_view(self, plan, what):
        """`what` at the top of the view, or the view at its end with it in sight."""
        top, adjustment = self.top(plan, what), plan.scrolled.get_vadjustment()
        at_end = adjustment.get_value() >= adjustment.get_upper() - adjustment.get_page_size() - 1
        return top is not None and (abs(top) <= 2 or at_end and 0 <= top < plan.scrolled.get_height())

    def holds_the_rest(self):
        """From here on a document of more than a thousand characters is long, and its rest is drawn only once the test says so, by what this answers, of the window: `pump_until` would
        draw it all at once."""
        rests = pw.PlanWindow._draw_rest

        def waits(window):
            window._resting = 0
            return GLib.SOURCE_REMOVE

        def goes_on(window):
            self.assertFalse(window.whole)
            window._resting = GLib.idle_add(lambda: rests(window))
            pump_until(lambda: window.whole, timeout=WAIT)
        for patching in (patch.object(pw.PlanWindow, '_draw_rest', waits), patch.multiple(pw, AT_ONCE=1000, FIRST=500, STEP=500), patch.object(markdown_view, 'NEAR', 500)):
            patching.start()
            self.addCleanup(patching.stop)
        return goes_on

    def planned(self, *after):
        """A run that plans first, waiting for its plan's approval, and the window opened on it; `after`: its replies
        once it is answered."""
        self.storage.db.settings.set(PLAN_FIRST, True)
        window, _first = self.window()
        tab = self.tab(window)
        self.scripted(calls(write(FIRST)), calls(write(SECOND)), answer('It is ready.'), *after)
        self.begin(tab, 'Tidy the notes.')
        row = self.asked(tab, 2)
        self.click(self.widget(tab, row).planned.open)
        plan = self.shows(tab, 2)
        pump_until(lambda: plan.answers.get_mapped() and plan.approve.get_sensitive(), timeout=WAIT)
        return tab, row, plan

    def settled_by(self, tab, row, plan, payload):
        """The question answered once, with `payload`: on its card, in the store, and gone from the window's bar."""
        pump_until(lambda: row.fields.get('state') == ev.RESOLVED and not plan.answers.get_mapped()
                   and not tab._answering, timeout=WAIT)
        self.assertEqual(row.fields['payload'], payload)
        card = self.widget(tab, row).planned
        pump_until(lambda: card.answered.get_visible() and not card.actions.get_visible(), timeout=WAIT)
        self.assertFalse(plan.failure.get_visible())


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class PlanWindowTests(PlanWindowCase):

    def test_it_opens_from_the_card_the_line_and_the_page_at_the_right_version_and_is_one_window(self):
        self.storage.db.settings.set(PLAN_FIRST, True)
        window, _first = self.window()
        tab = self.tab(window)
        self.scripted(calls(write(FIRST), plan_call(('Read', 'completed'), ('Sort', 'pending'))), answer('Ready.'),
                      calls(write(SECOND)), answer('Ready again.'), answer('Done.'))
        self.begin(tab, 'Tidy the notes.')
        first = self.asked(tab, 1)
        card = self.widget(tab, first).planned
        self.assertEqual(card.open.get_label(), _('Open Plan'))
        self.click(card.open)
        plan = self.shows(tab, 1)
        self.assertIsNot(plan, window)
        self.assertIsNone(plan.get_transient_for())
        self.assertEqual(plan.get_title(), _('Plan · {title}').format(
            title=self.runtime.engine.get_session({'contextId': tab.strategy.chat_id})['title']))
        self.assertIs(plan.get_focus(), plan.scrolled)
        self.assertIn('three places', words(plan.view))
        self.assertEqual([heading.words for heading in plan.headings], ['Tidy', 'Approach'])
        self.assertEqual(plan.steps.shown(), [('✓', _('Done'), 'Read'), ('○', _('Pending'), 'Sort')])
        self.assertEqual(plan.steps.count.get_text(), _('{0} of {1} done').format(1, 2))
        # The plan sent back, a second version: the line of the timeline opens it, in the same window.
        pump_until(lambda: card.buttons[1].get_sensitive(), timeout=WAIT)
        self.click(card.buttons[1])
        self.asked(tab, 2)
        line = next(row for row in self.rows(tab, tl.NOTE) if row.fields.get('activityType') == 'planDocument')
        note = self.widget(tab, line)
        pump_until(lambda: note.version == 2 and note.open.get_mapped(), timeout=WAIT)
        self.assertEqual(plan.shown, 1)
        self.click(note.open)
        self.assertIs(self.shows(tab, 2), plan)
        # The first card, answered, still opens its own version; the page opens the newest.
        card = self.widget(tab, first).planned
        self.click(card.open)
        self.assertIs(self.shows(tab, 1), plan)
        self.assertIs(self.open_from_page(tab, 2), plan)
        self.assertEqual([each for each in Gtk.Window.list_toplevels() if isinstance(each, pw.PlanWindow)
                          and not each.closed], [plan])
        plan.close()
        self.assertIsNone(tab.rows.plan_window)
        self.assertIsNot(self.open_from_page(tab, 2), plan)

    def test_a_long_document_is_drawn_whole_and_a_heading_s_row_brings_it_into_view(self):
        _tab, plan = self.written(LONG)
        self.assertIn('What part 8 does', words(plan.view))
        self.assertEqual([(heading.level, heading.words) for heading in plan.headings],
                         [(0, 'Tidy the notes')] + [(0, f'Part {n}') for n in range(1, 9)] + [(1, 'The end')])
        adjustment = plan.scrolled.get_vadjustment()
        pump_until(lambda: adjustment.get_upper() > 2 * adjustment.get_page_size() > 0, timeout=WAIT)
        self.assertEqual(adjustment.get_value(), 0)
        for index in (4, 9, 0):
            row = plan.contents.get_row_at_index(index)
            self.assertTrue(row.get_focusable() and row.get_activatable())
            row.activate()  # as Enter on the row does

            # A jump is made once, by the layout as it is then. On a slow machine the document's height is still
            # growing as its labels are measured (it timed out once on CI's ARM runner), so the row is activated
            # again until the layout has settled and the heading is where the jump put it. The wait ends only with
            # the heading in view: what activating a row answers is not read.
            def there(index=index, row=row):
                if self.in_view(plan, plan.headings[index]):
                    return True
                row.activate()
                return False
            pump_until(there, timeout=WAIT)
        # No checklist: no steps.
        self.assertFalse(plan.steps.get_visible())

    def test_two_versions_are_compared_block_by_block_and_the_changes_gone_through(self):
        tab, plan = self.written(FIRST, SECOND)
        self.assertEqual([said for _number, said in plan.choice.listed],
                         [_('Version {n} ({words})').format(n=2, words=_('newest')), _('Version {n}').format(n=1)])
        self.assertEqual([said for _number, said in plan.compared.listed], [_('None'), _('Version {n}').format(n=1)])
        self.assertFalse(plan.compare_line.get_visible() or plan.changes)
        self.choose(plan.compared, 1)
        self.shows(tab, 2, 1)
        said = ', '.join(ngettext(f'{{n}} {word}', f'{{n}} {word}', 1).format(n=1) for word in ('added', 'removed', 'changed'))
        self.assertEqual(plan.counted.get_text(), _('Compared with version {n}: {counts}').format(n=1, counts=said))
        self.assertEqual([(change.entry.mark, change.mark) for change in plan.changes],
                         [(plan_compare.CHANGED, _('Changed')), (plan_compare.REMOVED, _('Removed')),
                          (plan_compare.ADDED, _('Added'))])
        for change in plan.changes:
            self.assertEqual(texts(change)[0], change.mark)  # in words, not by the bar's colour alone
            self.assertEqual(change.get_accessible_role(), Gtk.AccessibleRole.GROUP)
            self.assertTrue(Gtk.test_accessible_has_property(change, Gtk.AccessibleProperty.LABEL))
        first, removed, added = plan.changes
        self.assertIn('four places', words(first.view))
        self.assertIn('The risk is small.', words(removed))
        self.assertEqual(added.entry.text, '```\nls -l\n```')
        # As it was, folded.
        self.assertFalse(first.before.get_expanded())
        first.before.set_expanded(True)
        pump_until(lambda: first.before.get_child() is not None and 'three places' in words(first.before.get_child()),
                   timeout=WAIT)
        self.assertIsNone(removed.before)
        self.assertEqual([heading.words for heading in plan.headings], ['Tidy', 'Approach'])
        # Next and Previous.
        self.assertFalse(plan.previous.get_sensitive())
        self.assertFalse(plan.place.get_visible())
        for at in (0, 1, 2):
            self.click(plan.next)
            pump_until(lambda at=at: plan.at == at and plan.place.get_visible()
                       and self.in_view(plan, plan.changes[at]), timeout=WAIT)
            self.assertEqual(plan.place.get_text(), _('Change {n} of {count}: {mark}').format(
                n=at + 1, count=3, mark=plan.changes[at].mark))
        self.assertFalse(plan.next.get_sensitive())
        self.click(plan.previous)
        self.assertEqual(plan.at, 1)
        # The other way round: what was added was removed.
        self.choose(plan.choice, 1)
        self.shows(tab, 1)
        self.assertIn('three places', words(plan.view))
        self.choose(plan.compared, 2)
        self.shows(tab, 1, 2)
        self.assertEqual([change.entry.mark for change in plan.changes],
                         [plan_compare.CHANGED, plan_compare.REMOVED, plan_compare.ADDED])
        self.assertIn('The risk is small.', words(plan.changes[2]))
        self.choose(plan.compared, None)
        self.shows(tab, 1)
        self.assertFalse(plan.changed.get_visible() or plan.compare_line.get_visible())

    def test_two_versions_with_the_same_blocks_have_no_differences(self):
        tab, plan = self.written(FIRST, FIRST + '\n\n')
        self.choose(plan.compared, 1)
        self.shows(tab, 2, 1)
        self.assertEqual(plan.counted.get_text(), _('No differences'))
        self.assertFalse(plan.next.get_visible() or plan.previous.get_visible())

    def test_a_comparison_left_before_it_was_made_is_not_drawn(self):
        tab, plan = self.written(FIRST, SECOND)
        self.choose(plan.compared, 1)
        self.shows(tab, 2, 1)
        self.choose(plan.compared, None)
        self.shows(tab, 2)
        go, begun, ended = threading.Event(), threading.Event(), threading.Event()
        self.addCleanup(go.set)
        real = plan_compare.compare

        def slow(old, new):
            begun.set()
            go.wait(WAIT)
            try:
                return real(old, new)
            finally:
                ended.set()
        with patch.object(plan_compare, 'compare', slow):
            self.choose(plan.compared, 1)
            pump_until(begun.is_set, timeout=WAIT)
            self.choose(plan.compared, None)
            go.set()
            pump_until(ended.is_set, timeout=WAIT)
        # Its answer has come by the time another read, asked for after it, has.
        came: list = []
        tab.rows.call(lambda: None, lambda _result, _error: came.append(True))
        pump_until(lambda: bool(came), timeout=WAIT)
        self.assertEqual((plan.drawn, plan.changed.get_visible(), plan.view.get_visible()), ((2, None), False, True))

    def test_a_version_written_while_it_is_read_is_offered_and_moves_nothing(self):
        go = threading.Event()
        self.addCleanup(go.set)
        window, _first = self.window()
        tab = self.tab(window)
        self.scripted(calls(write(LONG)), calls(write(SECOND)), answer('Written.'), hold=(1, go))
        self.begin(tab, 'Plan it.')
        self.status(tab, 'running')
        plan = self.open_from_page(tab, 1)
        self.assertFalse(plan.banner.get_revealed())
        adjustment = plan.scrolled.get_vadjustment()
        pump_until(lambda: adjustment.get_upper() > 2 * adjustment.get_page_size() > 0, timeout=WAIT)
        plan.go_to(plan.headings[3])
        place = adjustment.get_value()
        self.assertGreater(place, 0)
        go.set()
        pump_until(lambda: plan.banner.get_revealed(), timeout=WAIT)
        self.assertEqual(plan.banner.get_title(), _('Version {n} has been written.').format(n=2))
        self.assertEqual((plan.drawn, plan.choice.listed[plan.choice.get_selected()][0]), ((1, None), 1))
        self.assertEqual(adjustment.get_value(), place)
        self.assertIn('What part 8 does', words(plan.view))
        plan.banner.emit('button-clicked')
        self.shows(tab, 2)
        self.assertFalse(plan.banner.get_revealed())
        self.assertIn('four places', words(plan.view))
        self.settled(tab)
        # An older one chosen now brings no banner: the newest is known of.
        self.choose(plan.choice, 1)
        self.shows(tab, 1)
        self.assertFalse(plan.banner.get_revealed())

    def test_copy_and_save_take_the_version_shown_as_it_was_written(self):
        text = '# Notes: a/b é\n\n- one  \n- two\n\n\n[x]: https://example.org/\n'
        tab, plan = self.written(text, SECOND)
        self.choose(plan.choice, 1)
        self.shows(tab, 1)
        read: list = []
        clipboard = plan.copy.get_clipboard()
        self.click(plan.copy)
        pump_until(lambda: clipboard.get_content() is not None, timeout=WAIT)
        clipboard.read_text_async(None, lambda found, result: read.append(found.read_text_finish(result)))
        pump_until(lambda: bool(read), timeout=WAIT)
        self.assertEqual(read, [text])
        folder = tempfile.mkdtemp(prefix='tureen-plan-', dir=os.environ['HOME'])
        self.addCleanup(shutil.rmtree, folder, True)
        path, offered, said = os.path.join(folder, 'kept.md'), [], []

        def save(dialog, parent, cancel, done):
            offered.append((dialog.get_initial_name(), parent))
            done(dialog, None)
        with patch.object(Gtk.FileDialog, 'save', save), patch.object(pw, 'toast', lambda widget, told: said.append(told)), \
                patch.object(Gtk.FileDialog, 'save_finish', lambda dialog, result: Gio.File.new_for_path(path)):
            self.click(plan.save)
            pump_until(lambda: bool(said), timeout=WAIT)
            self.assertEqual(offered, [('Notes: a_b é.md', plan)])
            self.assertEqual(said, [_('Plan saved')])
            with open(path, 'rb') as kept:
                self.assertEqual(kept.read(), text.encode('utf-8'))
            # A place that cannot be written is said in words.
            path = os.path.join(folder, 'no such folder', 'kept.md')
            self.click(plan.save)
            pump_until(lambda: len(said) == 2, timeout=WAIT)
        self.assertTrue(said[1].startswith(_('The plan could not be saved: {0}').split('{')[0]))

        def dismissed(dialog, result):
            raise GLib.Error('Dismissed by user')
        with patch.object(Gtk.FileDialog, 'save', save), patch.object(Gtk.FileDialog, 'save_finish', dismissed), \
                patch.object(pw, 'choose_save', wraps=pw.choose_save) as asked:
            self.click(plan.save)
            asked.assert_called_once()

    def test_approve_in_the_window_settles_the_card_and_the_run_goes_on(self):
        tab, row, plan = self.planned(answer('Done.'))
        self.assertEqual(plan.asks.get_text(), _('Approve the plan, version {n}?').format(n=2))
        self.assertEqual([button.get_label() for button in (plan.stop, plan.revise, plan.approve)],
                         [_('Stop'), _('Send Back With Words…'), _('Approve')])
        self.assertFalse(plan.other.get_visible() or plan.words_box.get_visible())
        # At another version none is offered, and the way back is.
        self.choose(plan.choice, 1)
        self.shows(tab, 1)
        self.assertFalse(plan.answers.get_visible())
        self.assertEqual(plan.other_words.get_text(), _('The question is about version {n}.').format(n=2))
        self.click(plan.other_button)
        self.shows(tab, 2)
        self.click(plan.approve)
        self.assertFalse(plan.approve.get_sensitive())  # one press
        self.settled_by(tab, row, plan, {'optionId': 'plan_approve', 'version': 2})
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        pump_until(lambda: not plan.bar.get_visible() and plan.choice.listed[0][1] == _('Version {n} ({words})').format(
            n=2, words=', '.join((_('newest'), _('approved')))), timeout=WAIT)
        self.assertEqual(len(self.answers(tab)), 1)

    def test_send_back_with_words_in_the_window_sends_the_words_and_the_next_version_is_asked_about(self):
        tab, row, plan = self.planned(calls(write(FIRST + '\n\nShorter.')), answer('Again.'))
        self.click(plan.revise)
        pump_until(lambda: plan.words_box.get_mapped(), timeout=WAIT)
        self.assertEqual(row.fields.get('state'), 'open')  # nothing sent yet
        plan.words.set_text(' Make it shorter. ')
        self.click(plan.send)
        pump_until(lambda: row.fields.get('state') == ev.RESOLVED, timeout=WAIT)
        self.assertEqual(row.fields['payload'], {'optionId': 'plan_revise', 'version': 2, 'message': 'Make it shorter.'})
        self.asked(tab, 3)
        # The window stays at the version read: it offers the new one, and no answer until it is shown.
        words = _('The question is about version {n}.').format(n=3)
        pump_until(lambda: plan.banner.get_revealed() and plan.other.get_visible() and plan.other_words.get_text() == words,
                   timeout=WAIT)
        self.assertEqual((plan.drawn, plan.answers.get_visible()), ((2, None), False))
        self.click(plan.other_button)
        self.shows(tab, 3)
        pump_until(lambda: plan.answers.get_mapped() and plan.approve.get_sensitive(), timeout=WAIT)
        self.assertFalse(plan.words_box.get_visible() or plan.words.get_text() or plan.banner.get_revealed())

    def test_stop_in_the_window_ends_the_run(self):
        tab, row, plan = self.planned(answer('Never said.'))
        self.click(plan.stop)
        self.settled_by(tab, row, plan, {'optionId': 'plan_stop', 'version': 2})
        self.settled(tab)
        self.assertIn(self.reach(tab, *rec.TERMINAL)['status']['state'], rec.TERMINAL)
        pump_until(lambda: not plan.bar.get_visible(), timeout=WAIT)

    def test_answered_on_its_card_the_bar_goes_from_the_window(self):
        tab, row, plan = self.planned(answer('Done.'))
        card = self.widget(tab, row).planned
        pump_until(lambda: card.buttons[0].get_sensitive(), timeout=WAIT)
        self.click(card.buttons[0])
        self.settled_by(tab, row, plan, {'optionId': 'plan_approve', 'version': 2})
        self.settled(tab)
        pump_until(lambda: not plan.bar.get_visible(), timeout=WAIT)
        self.assertEqual(len(self.answers(tab)), 1)

    def test_an_answer_for_an_older_version_is_refused_in_words_and_the_question_stands(self):
        tab, row, plan = self.planned(answer('Done.'))
        found = tab.answers.newest()
        item, = [each for each in pw.open_questions(found) if plan_question(each.fields)]
        kept = item.fields['metadata']
        # The window still holds a question about version 1, as one drawn before the newer was asked about.
        item.fields['metadata'] = {**kept, 'planApproval': {**kept['planApproval'], 'version': 1}}
        self.choose(plan.choice, 1)
        self.shows(tab, 1)
        pump_until(lambda: plan.answers.get_mapped() and plan.approve.get_sensitive(), timeout=WAIT)
        self.click(plan.approve)
        pump_until(lambda: plan.failure.get_visible() and not tab._answering, timeout=WAIT)
        self.assertIn('2', plan.failure.get_text())
        self.assertEqual(plan.failure.get_text(), tab.error)
        self.assertEqual(row.fields.get('state'), 'open')
        item.fields['metadata'] = kept
        plan.moved()
        self.click(plan.other_button)
        self.shows(tab, 2)
        self.click(plan.approve)
        self.settled_by(tab, row, plan, {'optionId': 'plan_approve', 'version': 2})
        self.settled(tab)

    def test_where_another_answers_the_bar_says_who_and_offers_nothing(self):
        tab, _row, plan = self.planned(answer('Done.'))
        note = _('The MCP client asks its own user; only the client can answer.')
        with patch('src.widgets.answering.asks_client', return_value=True):
            plan.moved()
            self.assertTrue(plan.bar.get_visible())
            self.assertFalse(plan.answers.get_visible() or plan.other.get_visible())
            self.assertEqual((plan.note.get_text(), plan.note.get_visible()), (note, True))
        plan.moved()
        self.assertFalse(plan.note.get_visible())

    def test_a_version_that_cleared_the_document_says_so_and_one_kept_from_an_answer_too(self):
        self.storage.db.settings.set(PLAN_FIRST, True)
        window, _first = self.window()
        tab = self.tab(window)
        self.scripted(answer(FIRST), calls(write('')), answer('Other work.'))
        self.begin(tab, 'Tidy the notes.')
        row = self.asked(tab, 1)
        self.click(self.widget(tab, row).planned.open)
        plan = self.shows(tab, 1)
        pump_until(lambda: plan.approve.get_mapped() and plan.approve.get_sensitive(), timeout=WAIT)
        self.assertEqual([said for _number, said in plan.choice.listed], [
            _('Version {n} ({words})').format(n=1, words=', '.join((_('newest'), _('from the answer'))))])
        self.click(plan.approve)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        cleared = _('Version {n} ({words})').format(n=2, words=_('cleared'))
        pump_until(lambda: plan.choice.listed[0] == (2, cleared), timeout=WAIT)
        self.assertEqual(plan.drawn, (1, None))
        self.choose(plan.choice, 2)
        self.shows(tab, 2)
        self.assertEqual((plan.nothing.get_text(), plan.view.get_visible()), (_('The plan was cleared here.'), False))
        self.assertFalse(plan.copy.get_sensitive() or plan.save.get_sensitive() or plan.toggle.get_visible())
        self.choose(plan.compared, 1)
        self.shows(tab, 2, 1)
        self.assertEqual({change.entry.mark for change in plan.changes}, {plan_compare.REMOVED})
        # No Open on the timeline's line of a document cleared; Open Plan on the page opens the last text (WP-418).
        line = next(row for row in self.rows(tab, tl.NOTE) if row.fields.get('activityType') == 'planDocument')
        note = self.widget(tab, line)
        pump_until(lambda: note.title.get_text() == _('Plan document cleared') and not note.open.get_visible(), timeout=WAIT)
        self.show_panel(tab, 'plan')
        self.click(tab.plan_page.open)
        self.shows(tab, 1)
        # What the engine says of a version whose turn was made again.
        self.assertEqual(plan.version_words({'version': 4, 'size': 9, 'superseded': True}, 3, set()),
                         _('Version {n} ({words})').format(n=4, words=_('from a replaced turn')))

    def test_cleared_by_the_person_the_open_window_says_what_it_says_after_the_agent_s_clearing(self):
        tab, plan = self.written(FIRST)
        self.runtime.engine.clear_plan_document({'contextId': tab.strategy.chat_id})
        cleared = _('Version {n} ({words})').format(n=2, words=_('cleared'))
        pump_until(lambda: plan.choice.listed[0] == (2, cleared) and plan.banner.get_revealed(), timeout=WAIT)
        self.assertEqual(plan.banner.get_title(), _('Version {n} has been written.').format(n=2))
        self.assertEqual((plan.drawn, plan.view.get_visible()), ((1, None), True))  # nothing moved
        self.choose(plan.choice, 2)
        self.shows(tab, 2)
        self.assertEqual((plan.nothing.get_text(), plan.view.get_visible()), (_('The plan was cleared here.'), False))
        self.choose(plan.choice, 1)
        self.shows(tab, 1)
        self.assertIn('three places', words(plan.view))
        pump_until(lambda: tab.plan_page.version_line.get_visible() and tab.plan_page.open.get_visible(), timeout=WAIT)

    def test_a_version_restored_is_the_newest_in_the_window_and_on_the_page(self):
        tab, plan = self.written(FIRST, SECOND)
        session = {'contextId': tab.strategy.chat_id}
        engine = self.runtime.engine
        self.assertFalse(plan.restore.get_visible())  # it is the session's document
        engine.clear_plan_document(session)
        pump_until(lambda: plan.choice.listed[0][0] == 3 and plan.restore.get_visible(), timeout=WAIT)
        self.choose(plan.choice, 3)
        self.shows(tab, 3)
        self.assertFalse(plan.restore.get_visible())  # no text
        self.choose(plan.choice, 1)
        self.shows(tab, 1)
        self.assertEqual((plan.restore.get_label(), plan.restore.get_sensitive(), plan.restore.get_tooltip_text()),
                         (_('Restore This Version'), True, None))
        with patch.object(engine, 'restore_plan_document', wraps=engine.restore_plan_document) as asked:
            self.click(plan.restore)
            self.shows(tab, 4)
            asked.assert_called_once_with({**session, 'version': 1})
        newest = _('Version {n} ({words})').format(n=4, words=_('newest'))
        pump_until(lambda: plan.choice.listed[0] == (4, newest), timeout=WAIT)
        self.assertEqual([number for number, _words in plan.choice.listed], [4, 3, 2, 1])
        self.assertIn('three places', words(plan.view))
        self.assertFalse(plan.restore.get_visible() or plan.banner.get_revealed())
        page = tab.plan_page
        pump_until(lambda: page.document is not None and page.document['version'] == 4
                   and 'three places' in words(page.document_text) and page.clear.get_visible(), timeout=WAIT)
        self.assertFalse(page.version_line.get_visible())

    def test_no_version_is_restored_while_a_run_works_and_a_refusal_is_said(self):
        tab, plan = self.written(FIRST, SECOND)
        self.choose(plan.choice, 1)
        self.shows(tab, 1)
        pump_until(lambda: plan.restore.get_visible() and plan.restore.get_sensitive(), timeout=WAIT)
        busy = _('A run of this session is at work or waits for an answer. Stop it or answer it first, then restore the version.')
        go = threading.Event()
        self.addCleanup(go.set)

        def chat(**kwargs):
            go.wait(WAIT * 4)
            return answer('Fine.')(**kwargs)
        self.chat.side_effect = chat
        self.begin(tab, 'Go on.')
        pump_until(lambda: not plan.restore.get_sensitive(), timeout=WAIT)
        self.assertEqual((plan.restore.get_visible(), plan.restore.get_tooltip_text()), (True, busy))
        # Pressed as the run began, before the window knew of it.
        said: list = []
        with patch.object(plan.toast_overlay, 'add_toast', side_effect=said.append):
            plan._restore()
            pump_until(lambda: bool(said), timeout=WAIT)
        self.assertEqual([toast.get_title() for toast in said], [_('The version was not restored: {0}').format(busy)])
        self.assertEqual(plan.drawn, (1, None))
        go.set()
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        pump_until(lambda: plan.restore.get_sensitive() and plan.restore.get_tooltip_text() is None, timeout=WAIT)

    def test_it_closes_once_the_session_is_removed(self):
        tab, plan = self.written(FIRST)
        self.runtime.engine.delete_session({'contextId': tab.strategy.chat_id})  # as another client removes it
        pump_until(lambda: plan.closed and tab.rows.plan_window is None and not plan.get_visible(), timeout=WAIT)
        self.assertFalse(tab._disposed)

    def test_it_closes_with_its_tab_and_by_escape_s_and_control_w_s_shortcuts(self):
        tab, plan = self.written(FIRST)
        controllers = plan.observe_controllers()
        found = [each for each in (controllers.get_item(n) for n in range(controllers.get_n_items()))
                 if isinstance(each, Gtk.ShortcutController)]
        triggers = {each.get_item(n).get_trigger().to_string(): each.get_item(n) for each in found
                    for n in range(each.get_n_items())}
        self.assertLessEqual({'Escape', '<Control>w'}, set(triggers))
        triggers['Escape'].get_action().activate(0, plan, None)
        self.assertTrue(plan.closed)
        plan = self.open_from_page(tab, 1)
        self.close_agent(tab)
        self.assertTrue(plan.closed)

    def test_at_the_narrowest_the_column_folds_away_and_nothing_is_cut_off(self):
        tab, _row, plan = self.planned(answer('Done.'))
        self.choose(plan.compared, 1)
        self.shows(tab, 2, 1)
        self.click(plan.revise)
        least = pw.LEAST[0]
        self.assertEqual(least, 360)
        plan.set_default_size(least, 700)
        pump_until(lambda: plan.split.get_collapsed() and 0 < plan.get_width() <= least, timeout=WAIT)
        self.assertLessEqual(plan.toast_overlay.measure(Gtk.Orientation.HORIZONTAL, -1).minimum, least)
        pump_until(lambda: not plan.split.get_show_sidebar(), timeout=WAIT)

        def inside(widget):
            found, bounds = widget.compute_bounds(plan)
            return found and bounds.get_width() > 0 and bounds.get_x() >= 0 \
                and bounds.get_x() + bounds.get_width() <= plan.get_width()
        controls = (plan.toggle, plan.choice, plan.compared, plan.copy, plan.save, plan.previous, plan.next, plan.words,
                    plan.send, plan.stop, plan.revise, plan.approve)
        pump_until(lambda: all(control.get_mapped() and inside(control) for control in controls), timeout=WAIT)
        self.assertGreater(plan.scrolled.get_height(), 100)
        # The column over the document, and gone again once a heading is chosen.
        self.click(plan.toggle)
        plan.toggle.set_active(True)
        pump_until(lambda: plan.split.get_show_sidebar() and plan.contents.get_mapped(), timeout=WAIT)
        plan.contents.get_row_at_index(1).activate()
        pump_until(lambda: not plan.split.get_show_sidebar() and self.in_view(plan, plan.headings[1]), timeout=WAIT)


if __name__ == '__main__':
    unittest.main()
