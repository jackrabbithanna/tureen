"""What the window shows of a plan that would take, or took, the place of a version its agent had not read whole (step 25, WP-477): the card of an answer that is no version yet, with Compare; the
plan's window at that answer, beside the version, answered there, on the card and by another, and what the entry comes to; and the timeline's line of such a version. A real window over a real engine,
the host's chat scripted. Needs a display."""
from gettext import gettext as _, ngettext
from time import monotonic
import unittest

from gi.repository import Gdk, Gtk

from src.diagram_block import DiagramBlock
from src.engine import events as ev
from src.engine import reader as rd
from src.engine import records as rec
from src.settings_policy import PLAN_FIRST
from src.settings_registry import MAX_RESULT
from src.widgets import plan_window as pw
from src.widgets import timeline as tl
from src.widgets.plan_comment_list import selectable
from src.widgets.plan_question import PlanQuestionCard, plan_question
from test_agent_view import WAIT
from test_chat_view import answer, calls, find
from test_diagram_block import fenced
from test_diagram_versions import FLOW, WIDE, draw
from test_engine import answer as answering
from test_plan_page import texts, words
from test_plan_window import FIRST, LONG, SECOND, PlanWindowCase, write
from test_ui import pump_until

# The answer: the third version with its goal changed and a part more, longer than what a question carries of one that is a version; and as it is kept, and shown, cleaned.
PLANNED = LONG.replace('The goal.', 'Another goal & more.') + '\n## More\n\nAnd this.\u202e'

TAKES = _('This takes the place of version {0}, of which the agent saw a part.').format(3)
TOOK = _('A new plan took the place of version {0}, which the agent had not read whole.').format(3)


def shown(text):
    """The answer `text` as it is kept and shown: the mark that turns its direction taken out."""
    return text.replace('\u202e', '\ufffd')


def passage(old, new):
    """A call of `write_plan` that changes one passage."""
    return {'function': {'name': 'write_plan', 'arguments': {'old_text': old, 'new_text': new}}}


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class PlanAnswerWindowTests(PlanWindowCase):

    # The scene.

    def over_a_part(self, *after, answered=PLANNED, third=LONG, before=()):
        """A session with three versions, whose run plans first, was given the last, `third`, by a handle alone, and ends planning with `answered`; `after`: its replies once it is answered;
        `before`: what else the run before it called. The tab, and the question's row."""
        window, _first = self.window()
        tab = self.tab(window)
        self.scripted(calls(write(FIRST)), calls(write(SECOND)), *(calls(each) for each in before), answer('Written.'), answer(answered), *after)
        self.begin(tab, 'Plan it.')
        task = self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.storage.db.runs.write_plan_document(task['contextId'], task['id'], lambda _newest: third)
        self.storage.db.settings.set(PLAN_FIRST, True)
        self.storage.db.settings.set(MAX_RESULT, 512)
        self.begin(tab, 'Plan it again.')
        return tab, self.asked_about_it(tab, answered)

    def asked_about_it(self, tab, text=PLANNED):
        """The question about the answer `text`, once it waits: its row."""
        def found():
            return next((row for row in self.rows(tab, tl.INTERRUPT) if plan_question(row.fields) and row.fields.get('state') == rd.OPEN
                         and row.fields['metadata']['planApproval']['answer'] == text), None)
        pump_until(lambda: found() is not None, timeout=WAIT)
        self.assertEqual({key: value for key, value in found().fields['metadata']['planApproval'].items() if key in ('version', 'replaces')}, {'replaces': 3})
        return found()

    def compared(self, tab, row):
        """The window, opened with the card's Compare, once it may be answered there."""
        self.click(self.widget(tab, row).planned.open)
        plan = self.shows(tab, pw.ANSWER, 3)
        self.may_answer(plan)
        return plan

    def at_rest(self, plan, holds=lambda: True, again=lambda: None):
        """Wait until the document's layout has stayed as it is for half a second and `holds()`; where it rests and that does not hold, `again()` and wait on. On a slow machine the labels are
        still measured when the first look finds what it wants, and what was in view then is not where it was a moment later."""
        adjustment, seen = plan.scrolled.get_vadjustment(), [None, 0.0]

        def rests():
            now = adjustment.get_upper(), adjustment.get_page_size(), adjustment.get_value()
            if now != seen[0]:
                seen[:] = now, monotonic()
            if monotonic() - seen[1] < 0.5 or not adjustment.get_upper() > adjustment.get_page_size() > 0:  # as long as it is not laid out at all, it rests too
                return False
            if holds():
                return True
            seen[1] = monotonic()
            again()
            return False
        pump_until(rests, timeout=WAIT)

    def in_sight(self, plan, what):
        """Whether `what` is within the view. Not at the same pixel: as the question is answered its bar goes and Comment comes, which may take a line of its own, and near the end of the text the
        view moves with its height."""
        top = self.top(plan, what)
        return top is not None and -2 <= top < plan.scrolled.get_height()

    def may_answer(self, plan):
        pump_until(lambda: plan.answers.get_mapped() and plan.approve.get_sensitive(), timeout=WAIT)

    def listed(self, plan):
        return [number for number, _words in plan.choice.listed]

    def line(self, tab):
        """The timeline's line of the run's versions, drawn: its words, and those under it."""
        row = [row for row in self.rows(tab, tl.NOTE) if row.fields.get('activityType') == 'planDocument'][-1]
        note = self.widget(tab, row)
        return note.title.get_text(), note.content.get_text() if note.content.get_visible() else ''

    def kept(self, tab, plan, against=None):
        """The window at the fourth version, which the answer became, without having been drawn anew."""
        self.shows(tab, 4, against)
        pump_until(lambda: self.listed(plan) == [4, 3, 2, 1] and plan.approved == 4 and not plan.bar.get_visible(), timeout=WAIT)
        self.assertEqual(plan.choice.listed[0][1], _('Version {n} ({words})').format(n=4, words=', '.join((_('newest'), _('approved'), _('from the answer')))))
        self.assertEqual((plan.text(), plan.choice.get_selected(), plan.banner.get_revealed(), plan.comment.get_visible()), (shown(PLANNED), 0, False, True))

    # The card.

    def test_the_card_says_what_it_takes_the_place_of_and_compare_opens_it_beside_that_and_it_is_approved_there(self):
        tab, row = self.over_a_part(calls(passage('And this.', 'And that.')), answer('Done.'))
        card = self.widget(tab, row).planned
        self.assertEqual((card.heading.get_text(), card.replaces_words.get_text(), card.replaces_words.get_visible(), card.open.get_label()), (_('Approve the plan?'), TAKES, True, _('Compare')))
        drawn = words(card.view)
        self.assertEqual([each in drawn for each in ('The goal', 'Another goal & more.', 'What part 8 does', 'And this.')], [False, True, True, True], drawn[:300])
        plan = self.compared(tab, row)
        self.assertEqual((plan.choice.listed[0], self.listed(plan), plan.compared.listed[0][0]), ((pw.ANSWER, _('The answer')), [pw.ANSWER, 3, 2, 1], None))
        self.assertEqual((plan.choice.get_selected(), plan.compared.listed[plan.compared.get_selected()][0]), (0, 3))
        # What is added and changed, gone through.
        counts = ', '.join((ngettext('{n} added', '{n} added', 2).format(n=2), ngettext('{n} changed', '{n} changed', 1).format(n=1)))
        self.assertEqual(plan.counted.get_text(), _('Compared with version {n}: {counts}').format(n=3, counts=counts))
        self.assertEqual([change.mark for change in plan.changes], [_('Changed'), _('Added'), _('Added')])
        self.click(plan.next)
        self.click(plan.next)
        self.assertEqual(plan.place.get_text(), _('Change {n} of {count}: {mark}').format(n=2, count=3, mark=_('Added')))
        # It is no version: nothing restores it or comments on it, and its text is there to copy.
        self.assertEqual((plan.restore.get_visible(), plan.comment.get_visible(), plan.listed.get_visible(), plan.copy.get_sensitive(), plan.save.get_sensitive()), (False, False, False, True, True))
        self.assertEqual((plan.text(), plan.headings[-1].words), (shown(PLANNED), 'More'))
        self.assertEqual((plan.asks.get_text(), plan.other.get_visible()), (_('Approve the plan?'), False))
        # Approved, it is the fourth version, in the place it was read at.
        changes = plan.changes
        self.at_rest(plan, lambda: self.in_sight(plan, changes[1]), lambda: plan._go(1))
        self.click(plan.approve)
        self.settled_by(tab, row, plan, {'optionId': 'plan_approve'})
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        pump_until(lambda: plan.drawn == (4, 3) and plan.banner.get_revealed(), timeout=WAIT)
        self.assertEqual(plan.banner.get_title(), _('Version {n} has been written.').format(n=5))  # the passage the agent changed since
        self.at_rest(plan)
        self.assertEqual((plan.text(), plan.changes is changes, plan.at, self.in_sight(plan, changes[1])), (shown(PLANNED), True, 1, True))
        self.assertEqual((plan.counted.get_text(), self.listed(plan), plan.comment.get_visible(), plan.listed.get_visible()),
                         (_('Compared with version {n}: {counts}').format(n=3, counts=counts), [5, 4, 3, 2, 1], True, True))
        self.assertEqual(self.answers(tab), [{row.fields['interruptId']: {'optionId': 'plan_approve'}}])
        # The run has one line for its versions, the last's, which still says what the plan took the place of.
        pump_until(lambda: self.line(tab) == (_('Plan written, version {0}: {1}').format(5, 'Tidy the notes'), TOOK), timeout=WAIT)
        card = self.widget(tab, row).planned
        self.assertEqual((card.open.get_visible(), card.replaces_words.get_visible()), (False, True))

    # Its window.

    def test_another_version_is_chosen_and_the_bar_leads_back_and_it_is_approved_on_the_card(self):
        tab, row = self.over_a_part(answer('Done.'))
        plan = self.open_from_page(tab, 3)
        about = _('The question is about the answer.')
        pump_until(lambda: plan.other.get_mapped(), timeout=WAIT)
        self.assertEqual((plan.other_words.get_text(), plan.answers.get_visible(), self.listed(plan)), (about, False, [pw.ANSWER, 3, 2, 1]))
        self.click(plan.other_button)
        self.shows(tab, pw.ANSWER)
        self.may_answer(plan)
        self.assertIn('Another goal', words(plan.view))
        self.assertFalse(plan.other.get_visible())
        # It is compared with whatever is chosen, and whatever is chosen with it.
        self.choose(plan.compared, 1)
        self.shows(tab, pw.ANSWER, 1)
        self.choose(plan.compared, None)
        self.choose(plan.choice, 3)
        self.choose(plan.compared, pw.ANSWER)
        self.shows(tab, 3, pw.ANSWER)
        self.assertEqual(plan.counted.get_text(), _('Compared with the answer: {counts}').format(counts=', '.join(
            (ngettext('{n} removed', '{n} removed', 2).format(n=2), ngettext('{n} changed', '{n} changed', 1).format(n=1)))))
        self.assertEqual((plan.other_words.get_text(), plan.other.get_visible()), (about, True))
        changes, card = plan.changes, self.widget(tab, row).planned
        pump_until(lambda: card.buttons[0].get_sensitive(), timeout=WAIT)
        self.click(card.buttons[0])
        self.settled_by(tab, row, plan, {'optionId': 'plan_approve'})
        self.settled(tab)
        self.shows(tab, 3, 4)
        self.assertEqual((plan.changes is changes, self.listed(plan), plan.banner.get_revealed()), (True, [4, 3, 2, 1], False))
        self.assertIn(_('Compared with version {n}: {counts}').format(n=4, counts=''), plan.counted.get_text())
        pump_until(lambda: self.line(tab) == (_('Plan kept from the answer, version {0}: {1}').format(4, 'Tidy the notes'), TOOK), timeout=WAIT)

    def test_sent_back_with_words_the_entry_goes_and_the_next_answer_is_one_of_its_own(self):
        other = PLANNED + '\n\nShorter.'
        tab, row = self.over_a_part(answer(other))
        plan = self.compared(tab, row)
        self.click(plan.revise)
        pump_until(lambda: plan.words_box.get_mapped(), timeout=WAIT)
        plan.words.set_text(' Make it shorter. ')
        self.click(plan.send)
        pump_until(lambda: row.fields.get('state') == ev.RESOLVED, timeout=WAIT)
        self.assertEqual(row.fields['payload'], {'optionId': 'plan_revise', 'message': 'Make it shorter.'})
        # The newest version is shown, which the document still is, and the bar says where the next question's plan is.
        again = self.asked_about_it(tab, other)
        self.shows(tab, 3)
        pump_until(lambda: plan.other.get_mapped(), timeout=WAIT)
        self.assertEqual((plan.other_words.get_text(), plan.answers.get_visible(), self.listed(plan)), (_('The question is about the answer.'), False, [pw.ANSWER, 3, 2, 1]))
        self.click(plan.other_button)
        self.shows(tab, pw.ANSWER)
        self.may_answer(plan)
        self.assertEqual(plan.text(), shown(other))
        self.click(plan.stop)
        self.settled_by(tab, again, plan, {'optionId': 'plan_stop'})
        self.settled(tab)
        self.shows(tab, 3)
        self.assertEqual((self.listed(plan), plan.bar.get_visible(), plan.banner.get_revealed()), ([3, 2, 1], False, False))

    def answer_elsewhere(self, tab, *entry, **more):
        """The question answered by another client of the engine, or abandoned, as the engine does once its time is over."""
        task = self.runtime.engine.get_task({'id': self.newest(tab)})
        item, = pw.open_questions(tab.answers.newest())
        self.runtime.engine.send(answering(task['id'], [ev.resume_entry(item.fields['interruptId'], *entry, **more)], int(task['generation'])))

    def test_approved_by_another_while_the_window_is_open(self):
        tab, row = self.over_a_part(answer('Done.'))
        plan = self.compared(tab, row)
        self.choose(plan.compared, None)
        self.shows(tab, pw.ANSWER)
        self.may_answer(plan)
        heading = plan.headings[4]
        self.at_rest(plan, lambda: self.in_view(plan, heading), lambda: plan.go_to(heading))
        self.answer_elsewhere(tab, payload={'optionId': 'plan_approve'})
        self.settled_by(tab, row, plan, {'optionId': 'plan_approve'})
        self.settled(tab)
        self.kept(tab, plan)
        self.assertIs(plan.headings[4], heading)
        self.at_rest(plan)
        self.assertTrue(self.in_sight(plan, heading))

    def test_kept_with_another_text_than_it_was_shown_with_the_version_is_drawn_as_any(self):
        tab, row = self.over_a_part(answer('Done.'))
        plan = self.compared(tab, row)
        plan.texts[pw.ANSWER] += ' And what was cut.'  # as one over the document's bound is
        changes = plan.changes
        self.click(plan.approve)
        self.settled(tab)
        self.kept(tab, plan, 3)
        self.assertIsNot(plan.changes, changes)

    def test_not_answered_in_time_the_entry_goes_and_the_document_stays(self):
        tab, row = self.over_a_part(answer('Never said.'))
        plan = self.compared(tab, row)
        self.answer_elsewhere(tab, ev.CANCELLED)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.shows(tab, 3)
        pump_until(lambda: self.listed(plan) == [3, 2, 1] and not plan.bar.get_visible(), timeout=WAIT)
        self.assertEqual((plan.text(), plan.against, plan.banner.get_revealed()), (LONG, None, False))
        self.assertEqual(row.fields.get('state'), ev.CANCELLED)

    def test_closed_and_opened_while_it_waits_and_read_at_another_version_as_it_is_approved(self):
        tab, row = self.over_a_part(answer('Done.'))
        plan = self.compared(tab, row)
        plan.close()
        self.assertIsNone(tab.rows.plan_window)
        again = self.compared(tab, row)
        self.assertIsNot(again, plan)
        # Compare brings the window back to it from another version.
        self.choose(again.compared, None)
        self.choose(again.choice, 2)
        self.shows(tab, 2)
        self.assertIs(self.compared(tab, row), again)
        self.choose(again.choice, 2)
        self.choose(again.compared, None)
        self.shows(tab, 2)
        self.answer_elsewhere(tab, payload={'optionId': 'plan_approve'})
        self.settled(tab)
        pump_until(lambda: again.banner.get_revealed() and self.listed(again) == [4, 3, 2, 1], timeout=WAIT)
        self.assertEqual((again.drawn, again.banner.get_title()), ((2, None), _('Version {n} has been written.').format(n=4)))

    def test_comments_on_a_version_wait_while_the_question_is_about_the_answer(self):
        tab, row = self.over_a_part(answer('Done.'))
        plan = self.open_from_page(tab, 3)
        tab.rows.comments.add({'quote': 'The goal.', 'heading': 'Tidy the notes', 'version': 3, 'text': 'Which?'})
        send = plan.listed.send
        pump_until(lambda: send.get_mapped(), timeout=WAIT)
        self.assertEqual((send.get_sensitive(), plan.listed.send_words.get_text(), plan.listed.note.get_text()),
                         (False, _('Send Comments'), _('They can be sent once the run goes on or has ended.')))
        self.compared(tab, row)
        self.assertFalse(plan.listed.get_visible() or plan.can_comment.get_enabled())
        self.choose(plan.choice, 3)
        self.shows(tab, 3)
        self.assertEqual((plan.listed.get_visible(), len(plan.listed.rows), len(tab.rows.comments.all)), (True, 1, 1))

    def test_a_diagram_is_commented_on_at_a_version_and_not_on_the_answer(self):
        # Drawn whole, the answer is drawn in the view of the version before it, and its diagram in the block of that one's.
        tab, _row = self.over_a_part(answer('Done.'), third=f'{LONG}\n\n{fenced(FLOW)}', answered=f'{LONG}\n\n{fenced(WIDE)}')
        plan = self.open_from_page(tab, 3)
        block, = find(plan.view, DiagramBlock)
        self.assertEqual((block.source, block.offered.get_label()), (FLOW, _('Comment')))
        pump_until(lambda: plan.other.get_mapped(), timeout=WAIT)
        self.click(plan.other_button)
        self.shows(tab, pw.ANSWER)
        self.assertEqual((find(plan.view, DiagramBlock), block.source, block.offered), ([block], WIDE, None))
        self.assertNotIn(_('Comment'), [button.get_label() for button in find(block.bar, Gtk.Button)])
        self.assertEqual([part for part in selectable(plan._views) if part.get_extra_menu() is not None], [])
        plan._comment_on(block)
        self.assertFalse(plan.form.get_visible() or tab.rows.comments.all)
        self.choose(plan.choice, 3)
        self.shows(tab, 3)
        self.assertEqual((find(plan.view, DiagramBlock), block.source, block.offered.get_label()), ([block], FLOW, _('Comment')))
        self.assertIn(plan.menu, [part.get_extra_menu() for part in selectable(plan._views)])
        plan._comment_on(block)
        pump_until(lambda: plan.form.get_mapped(), timeout=WAIT)

    def test_sent_back_with_the_focus_in_it_the_focus_is_handed_on_before_it_is_drawn_anew(self):
        """GTK 4.22 reads a focused widget that was taken out and freed, where the next one forward is a label that can be selected (`plan_comment_list.handed_on`)."""
        tab, row = self.over_a_part(answer(PLANNED + '\n\nShorter.'))
        plan = self.compared(tab, row)
        self.choose(plan.compared, 1)
        self.shows(tab, pw.ANSWER, 1)
        paragraph = next(part for part in selectable(plan._views) if 'Another goal' in part.get_text())
        self.assertTrue(paragraph.grab_focus())
        self.assertIs(plan.get_focus(), paragraph)
        card = self.widget(tab, row).planned
        pump_until(lambda: card.buttons[1].get_sensitive(), timeout=WAIT)
        self.click(card.buttons[1])
        self.shows(tab, 3, 1)
        self.assertIsNone(paragraph.get_root())
        self.assertIs(plan.get_focus(), plan.scrolled)

    def test_a_diagram_it_names_is_looked_up_as_the_newest_version_s(self):
        drawn = PLANNED + '\n\n```diagram\nflow\n```\n'
        tab, row = self.over_a_part(answer('Done.'), answered=drawn, before=(draw(FLOW), draw(WIDE)))
        plan = self.compared(tab, row)
        found = plan.names[pw.ANSWER]['flow']
        self.assertEqual((found.version, found.source, found.newer), (2, WIDE, None))
        self.assertEqual([block.shown for block in find(plan.changed, DiagramBlock)], [found])
        self.click(plan.stop)
        self.settled(tab)
        self.shows(tab, 3)
        self.assertEqual((plan.names.get(pw.ANSWER), plan.texts.get(pw.ANSWER)), (None, None))

    def test_approved_while_it_is_compared_and_drawn_its_diagrams_further_down_are_drawn(self):
        tab, row = self.over_a_part(answer('Done.'), answered=PLANNED + '\n\n```diagram\nflow\n```\n', before=(draw(FLOW),))
        goes_on = self.holds_the_rest()
        plan = self.compared(tab, row)
        self.click(plan.approve)
        self.settled(tab)
        self.shows(tab, 4, 3)
        self.assertEqual(find(plan.changed, DiagramBlock), [])
        goes_on(plan)
        self.assertEqual([block.shown and block.shown.source for block in find(plan.changed, DiagramBlock)], [FLOW])

    def test_the_activity_window_s_card_opens_it_too_and_takes_no_comments(self):
        tab, row = self.over_a_part(answer('Done.'))
        activity = tab.get_root().show_activity(tab.strategy.chat_id)
        self.addCleanup(lambda: (activity.page.close(), activity.close()))
        pump_until(lambda: activity.page is not None and activity.page.timeline.complete and activity.navigation.get_visible_page() is activity.page, timeout=WAIT)
        page = activity.page
        page.timeline.show_row(row.id)
        pump_until(lambda: page.timeline.row_widget(row.id) is not None and page.timeline.row_widget(row.id).planned is not None, timeout=WAIT)
        card = page.timeline.row_widget(row.id).planned
        self.assertEqual((card.replaces_words.get_text(), card.open.get_label()), (TAKES, _('Compare')))
        self.click(card.open)
        pump_until(lambda: page.rows.plan_window is not None and page.rows.plan_window.drawn == (pw.ANSWER, 3), timeout=WAIT)
        plan = page.rows.plan_window
        self.assertIsNone(tab.rows.plan_window)
        self.may_answer(plan)
        self.click(plan.approve)
        pump_until(lambda: plan.drawn == (4, 3) and not plan.bar.get_visible(), timeout=WAIT)
        self.assertEqual((row.fields['payload'], plan.comment.get_visible()), ({'optionId': 'plan_approve'}, False))
        self.settled(tab)

    # The card and the line alone.

    def test_a_card_as_its_owner_tells_it(self):
        sent: list = []
        opened: list = []
        card = PlanQuestionCard(sent.append, lambda version: opened.append(('open', version)), lambda version: opened.append(('compare', version)))

        def fields(answer='A.', **named):
            return {'reason': ev.QUESTION, 'state': rd.OPEN, 'metadata': {'planApproval': {'plan': {'steps': []}, 'answer': answer, 'messageId': 'm', **named}}}
        whole = '\n\n'.join(f'Part {number} of it & more.' for number in range(900))
        card.draw(fields(whole + '\u202e', replaces=3), {'ready': True})
        drawn = words(card.view)
        self.assertEqual([each in drawn for each in ('Part 0 of it & more.', 'Part 899 of it & more.', '\u202e')], [True, True, False], drawn[:300])
        self.assertEqual((card.replaces_words.get_text(), card.open.get_visible(), card.open.get_label(), card.heading.get_text()), (TAKES, True, _('Compare'), _('Approve the plan?')))
        card.open.emit('clicked')
        card.buttons[0].emit('clicked')
        self.assertEqual((opened, sent), ([('compare', 3)], [{'optionId': 'plan_approve'}]))
        # Answered, it is no entry of the window's any more.
        card.draw({**fields(whole, replaces=3), 'state': ev.RESOLVED, 'payload': {'optionId': 'plan_stop'}}, {})
        self.assertEqual((card.open.get_visible(), card.replaces_words.get_text()), (False, TAKES))
        # One of an older build, which names neither, and one with a version: as ever.
        card.draw(fields(), {'ready': True})
        self.assertEqual((card.open.get_visible(), card.replaces_words.get_visible(), texts(card.view)), (False, False, ['A.']))
        card.draw(fields(version=2), {'ready': True, 'document': 'The whole.'})
        self.assertEqual((card.open.get_visible(), card.open.get_label(), card.replaces_words.get_visible(), texts(card.view)), (True, _('Open Plan'), False, ['The whole.']))
        card.open.emit('clicked')
        self.assertEqual(opened[1:], [('open', 2)])

    def test_the_line_of_a_version_that_took_the_place_of_one_not_read_whole(self):
        timeline = tl.Timeline()  # held: the row keeps it weakly
        note = tl.NoteRow(timeline)
        content = {'version': 4, 'size': 9, 'title': 'Tidy <b>the</b> & notes', 'callId': 'c', 'replaces': 3}
        fields = {'activityType': 'planDocument', 'content': content, 'replaces': 3}
        note.bind(tl.Row('t/activity:planDocument', tl.NOTE, 't', fields))
        asked: list = []
        timeline.connect('open-plan', lambda _timeline, version: asked.append(version))
        note.open.emit('clicked')
        self.assertEqual((note.title.get_text(), note.content.get_text(), note.content.get_visible(), asked),
                         (_('Plan written, version {0}: {1}').format(4, 'Tidy <b>the</b> & notes'), TOOK, True, [4]))
        self.assertTrue(note.content.has_css_class('dim-label'))
        note.draw({**fields, 'content': {**content, 'size': 0}})
        self.assertEqual((note.title.get_text(), note.content.get_text(), note.open.get_visible()),
                         (_('Plan document cleared'), _('It took away version {0}, which the agent had not read whole.').format(3), False))
        note.draw({'activityType': 'planDocument', 'content': {key: value for key, value in content.items() if key != 'replaces'}})
        self.assertFalse(note.content.get_visible())
        # The steps' list says nothing of the kind.
        row = tl.PlanRow(timeline)
        row.bind(tl.Row('plan:t/activity:plan', tl.PLAN, 't', {'activityType': 'plan', 'content': {'steps': [{'step': 'Read', 'status': 'pending'}], 'replaces': 12}}))
        self.assertEqual([text for text in texts(row) if '12' in text], [])


if __name__ == '__main__':
    unittest.main()
