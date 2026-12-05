"""An outside MCP server's question in a window (step 6, WP-159): its card alone (`server_question.
ServerQuestionCard`), what it shows and what its buttons answer, and, in the Agents tab's and the chat's rows, the
card told apart from an approval of Tureen's. No engine. Needs a display."""
from gettext import gettext as _
import unittest

from gi.repository import Gdk, Gtk

from src.engine import events as ev
from src.engine import reader as rd
from src.engine import records as rec
from src.engine.reader import SessionReader
from src.widgets import timeline as tl
from src.widgets.approval_card import ApprovalCard, ApprovalRow, executors
from src.widgets.chat_view import SearchQuestionRow
from src.widgets.server_question import ServerQuestionCard, server_question
from test_approval_card import OPTIONS
from test_timeline import Log, all_widgets, find_labels, shown
from test_ui import pump_until

DISPLAY = Gdk.Display.get_default()
WAIT = 30
FORM = {'type': 'object', 'properties': {
    'name': {'type': 'string', 'title': 'Name', 'description': 'Who to greet.', 'minLength': 1},
    'count': {'type': 'integer', 'title': 'How many', 'minimum': 1, 'maximum': 9, 'default': 2},
    'loud': {'type': 'boolean', 'title': 'Loud'},
    'colour': {'type': 'string', 'title': 'Colour', 'oneOf': [{'const': 'r', 'title': 'Red'},
                                                              {'const': 'g', 'title': 'Green'}]},
    'tags': {'type': 'array', 'title': 'Tags', 'items': {'type': 'string', 'enum': ['a', 'b']}}},
    'required': ['name']}
WORDS = 'Please <b>sign</b> here‮ now'
MESSAGE = 'The MCP server notes asks a question during the call of its tool write.'


def metadata(**changed) -> dict:
    found = {'serverId': 's1', 'server': 'notes', 'tool': 'write', 'words': WORDS, 'requestedSchema': FORM}
    found.update(changed)
    return {'asker': 'server', 'elicitation': found}


def question(**changed) -> dict:
    """A server's question's fields as the reader gives its interrupt item, waiting."""
    fields = {'interruptId': 'q-1', 'reason': ev.ELICITATION, 'message': MESSAGE, 'toolCallId': 'c-1',
              'expiresAt': '2026-12-05T10:05:00Z', 'options': None, 'risk': None, 'state': rd.OPEN, 'payload': None,
              'metadata': metadata()}
    fields.update(changed)
    return fields


@unittest.skipUnless(DISPLAY, 'GTK tests require a display')
class CardTests(unittest.TestCase):
    def card(self, said=None, **changed):
        self.answers, self.stops = [], []
        card = ServerQuestionCard(self.answers.append, lambda: self.stops.append(True))
        shown(self, card, width=700, height=900)
        card.draw(question(**changed), dict({'ready': True}, **(said or {})))
        pump_until(lambda: card.get_mapped() and card.form.get_visible() == bool(card.fields), WAIT)
        return card

    def field(self, card, name):
        return next(each for each in card.fields if each.name == name)

    def labels(self, card):
        return [button.get_label() for button in card.buttons]

    def test_the_card_is_the_server_s_and_shows_its_words_as_outside_text(self):
        card = self.card()
        pump_until(lambda: card.kind.get_text() == _('Question from the MCP server {0}').format('notes'), WAIT)
        self.assertEqual(card.kind.get_text(), _('Question from the MCP server {0}').format('notes'))
        self.assertEqual((card.title.get_text(), card.state.get_text()), ('write', _('Waiting for an answer')))
        self.assertEqual(card.message.get_text(), MESSAGE)
        self.assertEqual(card.words_heading.get_text(), _('The server’s words'))
        # Plain: no markup taken, the direction mark gone.
        self.assertEqual(card.words.get_text(), 'Please <b>sign</b> here� now')
        self.assertFalse(card.words.get_use_markup())
        self.assertNotIn(_('Approval needed'), [label.get_text() for label in find_labels(card)])
        self.assertEqual(self.labels(card), [_('Send'), _('Decline'), _('Cancel'), _('Stop Run')])

    def test_each_field_by_its_kind_and_send_answers_with_the_form_filled_in(self):
        card = self.card()
        pump_until(lambda: len(card.fields) == 5, WAIT)
        kinds = {each.name: type(each.widget) for each in card.fields}
        # Not required, no default: left empty until set. Not required, a default: given unless left empty.
        self.assertTrue(self.field(card, 'loud').empty.get_active())
        self.assertFalse(self.field(card, 'count').empty.get_active())
        self.assertIsNone(self.field(card, 'name').empty)
        self.assertEqual(kinds, {'name': Gtk.Entry, 'count': Gtk.SpinButton, 'loud': Gtk.Switch,
                                 'colour': Gtk.DropDown, 'tags': Gtk.Box})
        labels = [label.get_text() for label in find_labels(card.form)]
        self.assertIn(_('{0} (required)').format('Name'), labels)
        self.assertIn('Who to greet.', labels)
        # Nothing typed in a required field: said, and nothing sent.
        card.buttons[0].emit('clicked')
        pump_until(lambda: card.wrong.get_visible(), WAIT)
        self.assertEqual(self.answers, [])
        self.field(card, 'name').widget.set_text('Ann')
        self.field(card, 'colour').widget.set_selected(2)  # after "None"
        self.field(card, 'tags').checks[1].set_active(True)
        card.buttons[0].emit('clicked')
        pump_until(lambda: self.answers, WAIT)
        self.assertEqual(self.answers, [{'action': 'accept', 'content': {
            'name': 'Ann', 'count': 2, 'colour': 'g', 'tags': ['b']}}])  # Loud not set: left out
        self.assertFalse(card.wrong.get_visible())
        # One press answers: the buttons wait for the owner.
        self.assertFalse(any(button.get_sensitive() for button in card.buttons[:3]))

    def test_a_field_not_set_is_left_out_and_a_required_choice_starts_with_none_chosen(self):
        form = {'type': 'object', 'properties': {
            'n': {'type': 'number', 'title': 'N'}, 'on': {'type': 'boolean', 'title': 'On'},
            'pick': {'type': 'string', 'title': 'Pick', 'enum': ['x', 'y']},
            'count': {'type': 'integer', 'title': 'Count', 'minimum': 1, 'default': 3}},
            'required': ['pick'], 'additionalProperties': False}
        card = self.card(metadata=metadata(requestedSchema=form))
        pump_until(lambda: len(card.fields) == 4, WAIT)
        pick = self.field(card, 'pick').widget
        self.assertEqual(pick.get_selected(), 0)  # "None": nothing chosen yet
        self.assertEqual(pick.get_model().get_string(0), _('None'))
        # Nothing chosen in a required choice: said, and nothing sent.
        card.buttons[0].emit('clicked')
        pump_until(lambda: card.wrong.get_visible(), WAIT)
        self.assertIn('pick', card.wrong.get_text())
        self.assertEqual(self.answers, [])
        pick.set_selected(2)
        card.buttons[0].emit('clicked')
        pump_until(lambda: self.answers, WAIT)
        self.assertEqual(self.answers, [{'action': 'accept', 'content': {'pick': 'y', 'count': 3}}])
        # Changed, a field is given; left empty again, it is not.
        card = self.card(metadata=metadata(requestedSchema=form))
        pump_until(lambda: len(card.fields) == 4, WAIT)
        self.field(card, 'pick').widget.set_selected(1)
        self.field(card, 'n').widget.set_value(2.5)
        self.field(card, 'on').widget.set_active(True)
        self.assertFalse(self.field(card, 'n').empty.get_active())
        self.field(card, 'count').empty.set_active(True)
        card.buttons[0].emit('clicked')
        pump_until(lambda: self.answers, WAIT)
        self.assertEqual(self.answers, [{'action': 'accept', 'content': {'pick': 'x', 'n': 2.5, 'on': True}}])

    def test_decline_and_cancel_answer_with_the_action_alone(self):
        for index, action in ((1, 'decline'), (2, 'cancel')):
            with self.subTest(action=action):
                card = self.card()
                pump_until(lambda: len(card.buttons) == 4, WAIT)
                card.buttons[index].emit('clicked')
                pump_until(lambda: self.answers, WAIT)
                self.assertEqual(self.answers, [{'action': action}])

    def test_a_choice_kept_is_marked_and_once_answered_it_says_how_with_no_form(self):
        card = self.card({'choice': 'decline', 'chosen': 'Chosen.'})
        pump_until(lambda: card.chosen.get_visible(), WAIT)
        self.assertTrue(card.buttons[1].has_css_class('timeline-chosen'))
        card.draw(question(state=ev.RESOLVED, payload={'action': 'accept', 'content': {'name': 'A'}}), {})
        pump_until(lambda: not card.form.get_visible() and card.answered.get_visible(), WAIT)
        self.assertEqual(card.answered.get_text(), _('Answered: {0}').format(_('Sent')))
        self.assertEqual(card.buttons, [])
        card.draw(question(state=ev.CANCELLED), {})
        pump_until(lambda: card.answered.get_text() == _('Not answered'), WAIT)
        self.assertEqual(card.answered.get_text(), _('Not answered'))

    def test_not_offered_here_shows_the_form_s_question_with_no_buttons(self):
        card = self.card({'offer': False})
        pump_until(lambda: not card.actions.get_visible() or self.labels(card) == [_('Stop Run')], WAIT)
        self.assertEqual(self.labels(card), [_('Stop Run')])
        self.assertEqual(card.fields, [])

    def test_reading(self):
        self.assertTrue(server_question(question()))
        self.assertTrue(executors(question()))  # answered with the executor's questions, as one
        self.assertFalse(server_question(question(reason=ev.QUESTION)))
        self.assertFalse(server_question(question(metadata={'asker': 'executor', 'elicitation': {}})))


@unittest.skipUnless(DISPLAY, 'GTK tests require a display')
class RowTests(unittest.TestCase):
    """In a timeline: the server's question on its own card, an approval of Tureen's on the approval card."""

    def timeline(self, row):
        log = Log('q', 'q').start(ev.user_message('q-u', 'Ask'))
        log.finish(ev.interrupted([
            ev.interrupt('q-i', ev.ELICITATION, MESSAGE, 'c-1', {'type': 'object'}, metadata=metadata()),
            ev.interrupt('q-a', ev.APPROVAL, 'Allow Write to change notes?', 'c-2', ev.approval_schema(OPTIONS),
                         options=OPTIONS, risk='write', metadata={'asker': 'executor', 'tool': 'kit_write'})]))
        timeline = tl.Timeline(row_widgets={tl.INTERRUPT: row}, labels=lambda row: {'ready': True, 'offered': True})
        timeline.apply(SessionReader('q').add_page([log.run(rec.INPUT_REQUIRED)], None))
        shown(self, timeline, width=700, height=900)
        rows = [row_id for row_id, kind in timeline.rows() if kind == tl.INTERRUPT]
        for row_id in rows:
            timeline.show_row(row_id)
        pump_until(lambda: all(timeline.row_widget(row_id) is not None for row_id in rows), WAIT)
        return [timeline.row_widget(row_id) for row_id in rows]

    def test_the_agents_tab_s_row_tells_the_server_s_card_from_an_approval(self):
        asked, approval = self.timeline(ApprovalRow)
        pump_until(lambda: asked.server is not None and asked.server.get_visible()
                   and not asked.large.get_visible() and approval.large.get_visible(), WAIT)
        self.assertIsInstance(asked.server, ServerQuestionCard)
        self.assertEqual(asked.server.kind.get_text(), _('Question from the MCP server {0}').format('notes'))
        self.assertIsNone(approval.server)
        self.assertEqual(approval.large.kind.get_text(), _('Approval needed'))
        self.assertNotIn(_('Approval needed'), [label.get_text() for label in find_labels(asked.server)])

    def test_the_call_waiting_on_its_server_says_so_and_a_question_put_to_nobody_shows_the_server_s_words(self):
        log = Log('w', 'w').start(ev.user_message('w-u', 'Ask'))
        log.add(ev.tool_call_start('c-1', 'notes__write')).add(ev.tool_call_end('c-1'))
        log.add(ev.tool_call_start('c-2', 'notes__read')).add(ev.tool_call_end('c-2'))
        log.add(ev.subagent_started('q-s', 'notes', parent_tool_call_id='c-2', metadata=ev.tureen_metadata(
            elicitation={'serverId': 's1', 'server': 'notes', 'tool': 'read', 'words': 'Your name?',
                         'requestedSchema': FORM})))
        log.add(ev.subagent_error('q-s', 'The question was declined: nobody was there to answer it.', 'nobody'))
        log.finish(ev.interrupted([
            ev.interrupt('q-i', ev.ELICITATION, MESSAGE, 'c-1', {'type': 'object'}, metadata=metadata())]))
        timeline = tl.Timeline(labels=lambda row: {'ready': True, 'offered': True})
        timeline.apply(SessionReader('w').add_page([log.run(rec.INPUT_REQUIRED)], None))
        shown(self, timeline, width=700, height=900)
        rows = [row_id for row_id, _kind in timeline.rows()]
        for row_id in rows:
            timeline.show_row(row_id)
        pump_until(lambda: all(timeline.row_widget(row_id) is not None for row_id in rows), WAIT)
        tools = [timeline.row_widget(row_id) for row_id, kind in timeline.rows() if kind == tl.TOOL]
        self.assertEqual([row.state.get_text() for row in tools], [_('Waiting for an answer'), _('Running')])
        asked, = [timeline.row_widget(row_id) for row_id, kind in timeline.rows() if kind == tl.SUBAGENT]
        self.assertEqual(asked.name.get_text(), _('Question from the MCP server {0}').format('notes'))
        self.assertEqual(asked.words.get_text(), _('The server’s words: {0}').format('Your name?'))
        self.assertTrue(asked.words.get_visible())
        self.assertFalse(asked.words.get_use_markup())

    def test_the_chat_s_row_tells_them_apart_too(self):
        asked, approval = self.timeline(SearchQuestionRow)
        pump_until(lambda: asked.server is not None and asked.server.get_visible() and not asked.card.get_visible()
                   and approval.card.get_visible(), WAIT)
        self.assertEqual(asked.server.kind.get_text(), _('Question from the MCP server {0}').format('notes'))
        self.assertEqual(approval.title.get_text(), _('Approval needed'))
        self.assertFalse(any(isinstance(widget, ApprovalCard) and widget.get_visible()
                             for widget in all_widgets(asked)))


if __name__ == '__main__':
    unittest.main()
