"""The approval card alone (`approval_card.ApprovalCard`): what it shows of a question of the executor's, from the
question's fields and its call's, and what its buttons say; no engine. Needs a display."""
from gettext import gettext as _, ngettext
import json
import unittest
import uuid
from unittest.mock import patch

from gi.repository import Gdk, Gtk

from src.artifact_ids import artifact_url
from src.engine import events as ev
from src.engine import reader as rd
from src.rule_words import covers_diagram_words, risk_words
from src.widgets import timeline as tl
from src.widgets import tool_view
from src.widgets.approval_card import ApprovalCard, chosen, executors, expires_words, fact_lines, options_of
from test_timeline import all_widgets, find_labels, shown
from test_ui import pump_until

DISPLAY = Gdk.Display.get_default()
WAIT = 30
OPTIONS = [ev.permission_option('allow_once', 'Allow Once', ev.ALLOW_ONCE),
           ev.permission_option('allow_run', 'Allow for This Run', ev.ALLOW_ALWAYS),
           ev.permission_option('allow_site', 'Always Allow This Site', ev.ALLOW_ALWAYS),
           ev.permission_option('reject_once', 'No', ev.REJECT_ONCE),
           ev.permission_option('reject_always', 'Never Allow', ev.REJECT_ALWAYS)]
HOSTILE = '<b>bold</b>‮ <a href="javascript:alert(1)">x</a>'


def approval(**changed):
    """An approval's fields as the reader gives its interrupt item, waiting."""
    fields = {'interruptId': 'i-1', 'reason': ev.APPROVAL, 'message': 'Allow Visit to reach example.org?',
              'toolCallId': 'c-1', 'expiresAt': '2026-12-03T10:05:00Z', 'options': OPTIONS, 'risk': 'network',
              'state': rd.OPEN, 'payload': None, 'metadata': {'asker': 'executor', 'tool': 'kit_site',
                                                              'alwaysAsk': False, 'site': 'example.org',
                                                              'hostId': None, 'model': None}}
    fields.update(changed)
    return fields


def limit(**changed):
    fields = {'interruptId': 'i-2', 'reason': ev.LIMIT, 'toolCallId': None, 'state': rd.OPEN, 'payload': None,
              'message': 'This run has reached its limit of tool calls: 3. Allow 3 more?',
              'options': [ev.permission_option('limit_raise', 'Allow More', ev.ALLOW_ONCE),
                          ev.permission_option('limit_finish', 'Finish Here', ev.REJECT_ONCE)],
              'metadata': {'asker': 'executor', 'limit': {'key': 'limits.max_tool_calls', 'value': 3, 'raise': 3},
                           'calls': ['c-2']}}
    fields.update(changed)
    return fields


CALL = {'name': 'kit_site', 'arguments': json.dumps({'url': 'https://example.org/page?q=1', 'depth': 2})}


@unittest.skipUnless(DISPLAY, 'GTK tests require a display')
class ApprovalCardTests(unittest.TestCase):
    def card(self):
        self.answers, self.stops = [], []
        card = ApprovalCard(self.answers.append, lambda: self.stops.append(True))
        shown(self, card, width=700, height=700)
        return card

    def labels(self, card):
        return [button.get_label() for button in card.buttons]

    def test_a_read_of_an_outside_server_s_resource_shows_the_server_and_the_address(self):
        """WP-366: `read_resource`'s card, for a list and for one address, a mark that turns a line shown by its code."""
        for address, said in ((None, []), ('doc://a\u202eb', [_('Address: {0}').format('doc://a⟨U+202E⟩b')])):
            with self.subTest(address=address):
                reads = {'serverId': 's', 'server': 'docs', **({'address': address} if address else {})}
                fields = {'reason': ev.APPROVAL, 'risk': 'network', 'metadata': {'reads': reads}}
                self.assertEqual(fact_lines(fields), [_('Class: {0}').format(risk_words('network')),
                                                      _('Server: {0}').format('docs'), *said])

    def test_an_approval_shows_the_tool_its_facts_its_arguments_and_each_option_offered(self):
        card = self.card()
        card.draw(approval(), CALL, {'title': 'Visit', 'ready': True})
        self.assertEqual((card.kind.get_text(), card.title.get_text(), card.state.get_text()),
                         (_('Approval needed'), 'Visit', _('Waiting for approval')))
        self.assertEqual(card.message.get_text(), 'Allow Visit to reach example.org?')
        self.assertEqual(card.facts.get_text().split('\n'), [_('Class: {0}').format(risk_words('network')),
                                                             _('Address: {0}').format('example.org')])
        # The arguments as written, pretty, and read-only.
        self.assertTrue(card.arguments.get_visible())
        self.assertIn('{\n  "url": "https://example.org/page?q=1",\n  "depth": 2\n}', [
            label.get_text() for label in find_labels(card.arguments)])
        self.assertFalse(any(isinstance(widget, (Gtk.Entry, Gtk.Text)) or (
            isinstance(widget, Gtk.TextView) and widget.get_editable()) for widget in all_widgets(card)))
        # Each option the question gives, by its own name, then Stop Run; styled by kind.
        self.assertEqual(self.labels(card), [option['name'] for option in OPTIONS] + [_('Stop Run')])
        self.assertEqual([button.has_css_class('suggested-action') for button in card.buttons],
                         [True, False, False, False, False, False])
        self.assertEqual([button.has_css_class('destructive-action') for button in card.buttons],
                         [False, False, False, True, True, False])
        self.assertEqual(card.expires.get_text(), expires_words(approval()['expiresAt']))
        self.assertTrue(card.expires.get_text().startswith(_('Answer by {0}').format('')))
        # A press answers with the option's id, and the answers are insensitive until drawn ready again.
        card.buttons[2].emit('clicked')
        self.assertEqual(self.answers, ['allow_site'])
        self.assertFalse(any(button.get_sensitive() for button in card.buttons[:-1]))
        self.assertTrue(card.stop_button.get_sensitive())
        card.stop_button.emit('clicked')
        self.assertEqual(self.stops, [True])

    def test_an_outside_tool_s_question_names_its_server_and_its_name_there(self):
        card = self.card()
        message = 'Allow change of the outside server files to run? This tool comes from outside Tureen.'
        card.draw(approval(message=message, risk='write',
                           metadata={'asker': 'executor', 'tool': 'files__change', 'alwaysAsk': False, 'site': None,
                                     'hostId': None, 'model': None, 'serverId': 'srv-1', 'server': 'files',
                                     'serverTool': 'change' + HOSTILE}),
                  {'name': 'files__change', 'arguments': '{}'}, {'title': 'change', 'ready': True})
        pump_until(lambda: card.facts.get_text() != '', WAIT)
        self.assertEqual(card.message.get_text(), message)
        self.assertEqual(card.facts.get_text().split('\n'), [
            _('Class: {0}').format(risk_words('write')),
            _('From outside Tureen: the server {0}, its tool {1}').format('files', tl.plain('change' + HOSTILE))])
        self.assertFalse(card.facts.get_use_markup())

    def plan_card(self, facts, arguments):
        """A card with the question of a change of a project's plan, and its texts."""
        card = self.card()
        message = ' '.join(['Allow it?', *(note['text'] for note in facts.get('notes') or ())])
        card.draw(approval(message=message, risk='write', metadata={'asker': 'executor', 'tool': 'write_project_plan', **facts}),
                  {'name': 'write_project_plan', 'arguments': json.dumps(arguments)}, {'title': 'Write Project Plan', 'ready': True})
        pump_until(lambda: card.details.get_visible(), WAIT)
        self.assertFalse(card.arguments.get_visible())
        labels = find_labels(card.details)
        self.assertFalse(any(label.get_use_markup() for label in labels))
        return card, [label.get_text() for label in labels]

    def test_a_change_of_a_project_s_plan_is_shown_as_a_diff_or_a_new_plan_and_opens_whole(self):
        """WP-466."""
        diff = '--- version 1\n+++ as it would be\n@@ -1 +1 @@\n-<b>a</b> & b\n+c'
        card, said = self.plan_card({'planChange': {'diff': diff, 'lines': 5, 'added': 1, 'removed': 1}}, {'plan': 1, 'old_text': 'a', 'new_text': 'c'})
        self.assertIn('-<b>a</b> & b', '\n'.join(said))
        self.assertFalse([widget for widget in all_widgets(card.details) if isinstance(widget, Gtk.Button)])
        whole = '# <b>L</b> & M\n\n' + 'Line.\n' * 200
        card, said = self.plan_card({'planChange': {'new': True, 'text': '# <b>L</b> & M', 'lines': 202, 'headings': ['# <b>L</b> & M'], 'moreHeadings': 2}},
                                    {'new_plan': 'L', 'content': whole + '\u202e'})
        for words in (_('A new plan.'), _('Its headings:'), '# <b>L</b> & M', ngettext('{0} more heading', '{0} more headings', 2).format(2), _('It begins:'),
                      ngettext('{0} more line is not shown.', '{0} more lines are not shown.', 201).format(201)):
            self.assertIn(words, said)
        button, = [widget for widget in all_widgets(card.details) if isinstance(widget, Gtk.Button) and widget.get_label() == _('Open')]
        made = []
        keep = tool_view.WholeText.present
        with patch.object(tool_view.WholeText, 'present', lambda dialog, parent: (made.append(dialog), keep(dialog, parent))):
            button.emit('clicked')
        pump_until(lambda: made and made[0].loaded, WAIT)
        self.assertEqual(made[0].text, whole + '⟨U+202E⟩')
        made[0].force_close()

    def test_a_diagram_of_the_project_is_shown_with_the_plans_that_show_it_and_opens_whole(self):
        """WP-468."""
        name = '<b>A</b> & B'
        plans = {'plans': [{'name': name, 'approved': 2}, {'name': 'Two', 'approved': None}], 'morePlans': 3}
        source = 'flowchart LR\n' + '  A --> B\n' * 200
        text = '\n'.join(source.split('\n')[:3])
        covers = covers_diagram_words(None)
        card, said = self.plan_card({'diagramChange': {'what': 'new', 'removedIn': 4, 'title': name, 'text': text, 'lines': 201, **plans}, 'covers': True, 'notes': [{'kind': 'info', 'text': covers}]},
                                    {'name': 'flow', 'title': name, 'source': source})
        for words in (_('Title: {0}').format(name), _('Shown in the plan “{0}”, which was approved with version {1} of it.').format(name, 2), _('Shown in the plan “{0}”.').format('Two'),
                      ngettext('Shown in {0} more plan.', 'Shown in {0} more plans.', 3).format(3),
                      ngettext('{0} more line is not shown.', '{0} more lines are not shown.', 198).format(198), covers):
            self.assertIn(words, said)
        self.assertEqual(said[0], _('You removed this diagram in version {0}.').format(4))
        button, = [widget for widget in all_widgets(card.details) if isinstance(widget, Gtk.Button) and widget.get_label() == _('Open')]
        made = []
        keep = tool_view.WholeText.present
        with patch.object(tool_view.WholeText, 'present', lambda dialog, parent: (made.append(dialog), keep(dialog, parent))):
            button.emit('clicked')
        pump_until(lambda: made and made[0].loaded, WAIT)
        self.assertEqual((made[0].text, made[0].get_title()), (source, _('Draw Project Diagram')))
        made[0].force_close()
        diff = f'--- version 1\n+++ as it would be\n@@ -1 +0 @@\n-{name}'
        card, said = self.plan_card({'diagramChange': {'what': 'removed', 'title': name, 'was': 'Before', 'diff': diff, 'lines': 4, 'added': 0, 'removed': 1, 'plans': []}}, {'name': 'flow', 'source': ''})
        self.assertEqual(said[:2], [_('Title: {0}').format(name), _('Title before: {0}').format('Before')])
        self.assertIn(f'-{name}', '\n'.join(said))
        self.assertFalse([widget for widget in all_widgets(card.details) if isinstance(widget, Gtk.Button)])

    def test_a_change_of_a_project_s_tasks_is_a_line_for_each_change(self):
        """WP-466."""
        name = '<b>A</b> & B'
        _card, said = self.plan_card({'planTasks': [{'text': name}, {'number': 2, 'was': name, 'status': 'done', 'result': 'Did ' + name}], 'moreTasks': 3}, {'plan': 1})
        self.assertEqual('\n'.join(said).split('\n'), [
            _('New task: {words}').format(words=name), _('Task {number} is marked done: {words}').format(number=2, words=name),
            _('Result of task {number}: {words}').format(number=2, words='Did ' + name),
            ngettext('{0} more change is not shown.', '{0} more changes are not shown.', 3).format(3)])

    def test_what_is_put_in_for_a_handle_stands_above_the_arguments_and_opens_the_stored_text(self):
        first, second = str(uuid.uuid4()), str(uuid.uuid4())
        entries = [{'handle': 'text#3', 'characters': 7744, 'count': 1, 'artifactUrl': artifact_url(first)},
                   {'handle': 'decision#1', 'path': '.<b>a</b>&amp;\u202eb', 'characters': 1, 'count': 2,
                    'artifactUrl': artifact_url(second)}]
        opened = []
        card = ApprovalCard(lambda payload: None, lambda: None, opens=lambda *given: opened.append(given))
        shown(self, card, width=700, height=700)
        asked = approval()

        def draw(**facts):
            card.draw(dict(asked, metadata={**asked['metadata'], **facts}), CALL, {'title': 'Visit', 'ready': True})
        draw(putIn=entries, putInMore=3)
        pump_until(card.put_in.get_mapped, WAIT)
        self.assertEqual(card.put_in.texts(), [
            _('Puts in {0} ({1})').format('text#3', '7,744 characters'),
            ngettext('Puts in {0} ({1}), {2} time', 'Puts in {0} ({1}), {2} times', 2).format(
                tl.plain('decision#1.<b>a</b>&amp;\u202eb'), '1 character', 2),
            ngettext('Puts in {0} more text', 'Puts in {0} more texts', 3).format(3)])
        self.assertFalse(any(button.get_child().get_use_markup() for button in card.put_in.lines))
        # Above the arguments, and in no part of its own that scrolls.
        self.assertIs(card.put_in.get_next_sibling(), card.arguments_heading)
        self.assertIs(card.put_in.get_parent(), card)
        # A press, or the keyboard's, opens the text; what names none is only read.
        self.assertEqual([button.get_focusable() for button in card.put_in.lines], [True, True, False])
        card.put_in.lines[0].emit('clicked')
        card.put_in.lines[1].activate()
        pump_until(lambda: len(opened) == 2, WAIT)
        self.assertEqual(opened, [('text#3', first), ('decision#1', second)])
        # Drawn again with fewer, and with none, as an older log has it.
        draw(putIn=entries[:1])
        self.assertEqual(([button.get_visible() for button in card.put_in.lines], len(card.put_in.texts())),
                         ([True, False, False], 1))
        draw()
        self.assertFalse(card.put_in.get_visible())
        self.assertEqual(card.put_in.texts(), [])
        self.assertTrue(card.arguments.get_visible())

    def test_many_lines_of_what_is_put_in_wrap_at_the_least_width_and_widen_nothing(self):
        heights = {}
        for count in (0, 1, 5, 20):
            card = self.card()
            entries = [{'handle': f'text#{n + 1}', 'characters': 7744, 'count': 1,
                        'artifactUrl': artifact_url(str(uuid.uuid4()))} for n in range(count)]
            asked = approval()
            card.draw(dict(asked, metadata={**asked['metadata'], 'putIn': entries}), CALL, {'title': 'Visit', 'ready': True})
            least = card.measure(Gtk.Orientation.HORIZONTAL, -1)[0]
            heights[count] = (least, card.measure(Gtk.Orientation.VERTICAL, max(least, 300))[1],
                              card.put_in.measure(Gtk.Orientation.VERTICAL, 300)[1] if count else 0)
        self.assertEqual({least for least, _height, _lines in heights.values()}, {heights[0][0]})
        self.assertLess(heights[20][2], 20 * 40)

    def test_a_choice_kept_is_marked_and_can_be_changed(self):
        card = self.card()
        said = {'title': 'Visit', 'ready': True, **chosen({'i-1': 'allow_once'}, 'i-1', OPTIONS)}
        card.draw(approval(), CALL, said)
        self.assertEqual([button.has_css_class('timeline-chosen') for button in card.buttons],
                         [True] + [False] * 5)
        self.assertTrue(all(Gtk.test_accessible_has_state(button, Gtk.AccessibleState.PRESSED)
                            for button in card.buttons[:-1]), 'each option says whether it is the one pressed')
        self.assertEqual(card.chosen.get_text(),
                         _('Chosen: {0}. Sent once every question here is answered.').format('Allow Once'))
        self.assertTrue(all(button.get_sensitive() for button in card.buttons))
        buttons = list(card.buttons)
        card.draw(approval(), CALL, {'title': 'Visit', 'ready': True, **chosen({'i-1': 'reject_once'}, 'i-1', OPTIONS)})
        self.assertEqual(card.buttons, buttons)
        self.assertEqual([button.has_css_class('timeline-chosen') for button in card.buttons],
                         [False, False, False, True, False, False])

    def test_an_always_ask_call_a_paid_model_and_the_options_it_gives(self):
        card = self.card()
        local = approval(options=[OPTIONS[0], OPTIONS[3]], metadata={
            'asker': 'executor', 'tool': 'kit_site', 'alwaysAsk': True, 'site': '127.0.0.1', 'hostId': None,
            'model': None})
        card.draw(local, CALL, {'title': 'Visit', 'ready': True})
        self.assertEqual(self.labels(card), ['Allow Once', 'No', _('Stop Run')])
        self.assertIn(_('Asked about every time: it can be allowed for this call only.'), card.facts.get_text())
        paid = approval(risk='paid', message='Allow Choose to use m on Cloud?', metadata={
            'asker': 'executor', 'tool': 'kit_choose', 'alwaysAsk': False, 'site': None, 'hostId': 'h-1',
            'model': 'm'})
        card.draw(paid, {'name': 'kit_choose', 'arguments': '{"prompt": "Hi"}'}, {'title': 'Choose', 'host': 'Cloud'})
        self.assertEqual(card.facts.get_text().split('\n'), [_('Class: {0}').format(risk_words('paid')),
                                                             _('Model: {0}').format('m'),
                                                             _('Host: {0}').format('Cloud')])
        self.assertFalse(any(button.get_sensitive() for button in card.buttons[:-1]), 'not ready: not pressable')

    def test_the_start_of_a_sub_agent_says_its_thinking_beside_its_model(self):
        card = self.card()
        for kept, words in ((False, 'Thinking: Off'), ('high', 'Thinking: High'), ('default', 'Thinking: Model default')):
            with self.subTest(kept=kept):
                asked = approval(risk='paid', message='Allow Start a Sub-agent to use m on Cloud?', metadata={
                    'asker': 'executor', 'tool': 'spawn_agent', 'alwaysAsk': False, 'site': None, 'hostId': 'h-1',
                    'model': 'm', 'thinking': kept})
                card.draw(asked, {'name': 'spawn_agent', 'arguments': '{"task": "Go."}'}, {'host': 'Cloud'})
                self.assertEqual(card.facts.get_text().split('\n')[1:], ['Model: m', words, 'Host: Cloud'])

    def test_a_model_named_otherwise_shows_the_name_given_as_a_line_of_its_own(self):
        # WP-276: the question names the model it will ask; its note says the name the call gave.
        card = self.card()
        note = ('The call named the model “Luna”. gpt-6-luna is the only model of OpenAI this run may use with '
                'that in its name.')
        named = approval(risk='paid', message=f'Allow Generate Text to use gpt-6-luna on OpenAI? {note}', metadata={
            'asker': 'executor', 'tool': 'generate_text', 'alwaysAsk': False, 'site': None, 'hostId': 'h-1',
            'model': 'gpt-6-luna', 'namedModel': 'Luna', 'notes': [{'kind': 'named', 'text': note}]})
        card.draw(named, {'name': 'generate_text', 'arguments': '{"prompt": "Hi"}'},
                  {'title': 'Generate Text', 'host': 'OpenAI', 'ready': True})
        pump_until(lambda: card.details.get_visible() and note in [label.get_text()
                                                                   for label in find_labels(card.details)], WAIT)
        self.assertEqual(card.message.get_text(), 'Allow Generate Text to use gpt-6-luna on OpenAI?')
        line, = [label for label in find_labels(card.details) if label.get_text() == note]
        self.assertTrue(line.has_css_class('warning'))
        self.assertIn(_('Model: {0}').format('gpt-6-luna'), card.facts.get_text().split('\n'))

    def test_a_limit_offers_more_or_finish_here_and_no_stop(self):
        card = self.card()
        card.draw(limit(), None, {'ready': True})
        self.assertEqual((card.kind.get_text(), card.title.get_visible(), card.facts.get_visible(),
                          card.arguments.get_visible()), (_('Limit reached'), False, False, False))
        self.assertIn('3', card.message.get_text())
        self.assertEqual(self.labels(card), ['Allow More', 'Finish Here'])
        self.assertIsNone(card.stop_button)
        card.buttons[0].emit('clicked')
        self.assertEqual(self.answers, ['limit_raise'])

    def test_answered_and_unanswered_show_how_with_no_buttons(self):
        card = self.card()
        card.draw(approval(), CALL, {'title': 'Visit', 'ready': True})
        card.draw(approval(state=ev.RESOLVED, payload={'optionId': 'allow_run'}), CALL, {'title': 'Visit'})
        self.assertEqual(card.buttons, [])
        self.assertFalse(card.actions.get_visible() or card.expires.get_visible() or card.arguments.get_visible())
        self.assertEqual(card.answered.get_text(), _('Answered: {0}').format('Allow for This Run'))
        self.assertEqual(card.state.get_text(), '')
        card.draw(approval(state=ev.CANCELLED), CALL, {'title': 'Visit'})
        self.assertEqual(card.answered.get_text(), _('Not answered'))
        # Open, but its run ended first (stopped, or cut off): not answered either.
        card.draw(approval(ended='cancelled'), CALL, {'title': 'Visit', 'ready': True})
        self.assertEqual((card.buttons, card.answered.get_text()), ([], _('Not answered')))

    def test_what_came_from_outside_is_plain(self):
        card = self.card()
        hostile = approval(message=HOSTILE, options=[dict(OPTIONS[0], name=HOSTILE)],
                           metadata=dict(approval()['metadata'], site=HOSTILE))
        card.draw(hostile, {'name': 'kit_site', 'arguments': json.dumps({'url': HOSTILE})}, {'title': HOSTILE})
        labels = find_labels(card)
        self.assertTrue(labels)
        self.assertFalse(any(label.get_use_markup() for label in labels))
        self.assertNotIn('‮', ''.join(label.get_text() for label in labels))
        self.assertEqual(card.buttons[0].get_label(), tl.plain(HOSTILE))
        self.assertFalse(any(isinstance(widget, Gtk.LinkButton) for widget in all_widgets(card)))
        # A long argument shows its start, the whole behind Show more.
        card.draw(approval(), {'name': 'kit_site', 'arguments': json.dumps({'url': 'x' * 5000})}, {})
        long, = [widget for widget in all_widgets(card.arguments) if isinstance(widget, tl.LongText)]
        self.assertLess(len(long.preview.get_text()), 5000)
        pump_until(lambda: card.get_mapped(), WAIT)

    def test_reading(self):
        self.assertTrue(executors(approval()) and executors(limit()))
        self.assertFalse(executors(approval(metadata={'asker': 'kind'})))
        self.assertFalse(executors({'reason': ev.PAUSED, 'metadata': {'asker': 'executor'}}))
        self.assertEqual([option.id for option in options_of(OPTIONS + ['not an option'])],
                         [option['optionId'] for option in OPTIONS])
        self.assertIsNone(expires_words('not a time'))
        self.assertIsNone(expires_words(None))
        self.assertEqual(chosen({}, 'i-1', OPTIONS), {})


def agent_question(**changed):
    """The agent's two questions (`ask_user`, WP-290) as the reader gives their interrupt item, waiting: the first
    recommends its second option, the second none."""
    from src.agent import ask_user as asks
    questions = asks.checked({'questions': [
        {'question': 'Which database?', 'recommended': 'Postgres',
         'options': [{'label': 'SQLite', 'description': 'One file.'},
                     {'label': 'Postgres', 'description': 'A server.'}]},
        {'question': HOSTILE, 'options': [{'label': 'Here', 'description': 'This computer.'},
                                          {'label': 'There', 'description': 'Elsewhere.'}]}]})
    made = asks.question(questions)
    fields = {'interruptId': 'i-ask', 'reason': ev.QUESTION, 'message': made.message, 'toolCallId': 'c-ask',
              'expiresAt': '2026-12-03T10:05:00Z', 'state': rd.OPEN, 'payload': None,
              'metadata': {**made.facts, 'asker': 'executor', 'question': 'call', 'tool': asks.NAME}}
    fields.update(changed)
    return fields


@unittest.skipUnless(DISPLAY, 'GTK tests require a display')
class AskQuestionCardTests(unittest.TestCase):
    def card(self):
        from src.widgets.ask_question import AskQuestionCard
        self.answers, self.stops = [], []
        card = AskQuestionCard(self.answers.append, lambda: self.stops.append(True))
        shown(self, card, width=700, height=700)
        return card

    def test_options_to_pick_words_that_win_send_off_until_each_has_an_answer_and_stop(self):
        from src.widgets.ask_question import ask_question
        fields = agent_question()
        self.assertTrue(ask_question(fields))
        self.assertFalse(ask_question(approval()))
        card = self.card()
        card.draw(fields, {'ready': True})
        pump_until(lambda: card.get_mapped(), WAIT)
        labels = [label.get_text() for label in find_labels(card)]
        for text in (_('Question'), _('Waiting for an answer'), 'Which database?', 'SQLite', 'One file.', 'Postgres',
                     _('Recommended'), tl.plain(HOSTILE)):
            self.assertIn(text, labels)
        self.assertFalse(any(label.get_use_markup() for label in find_labels(card)))
        first, second = card.asked
        self.assertEqual(len(first.buttons), 2)
        self.assertFalse(card.send.get_sensitive())
        first.buttons[1].set_active(True)
        self.assertFalse(card.send.get_sensitive())  # the second has no answer yet
        second.buttons[0].set_active(True)
        self.assertTrue(card.send.get_sensitive())
        second.buttons[1].set_active(True)
        self.assertFalse(second.buttons[0].get_active())  # a choice of one
        # Words written win: the options are not to be chosen, and the line says so.
        first.words.set_text('  MariaDB, please.  ')
        self.assertFalse(any(button.get_sensitive() for button in first.buttons))
        self.assertTrue(first.sent.get_visible())
        self.assertEqual(first.sent.get_text(), _('Your words are sent in place of an option.'))
        card.send.emit('clicked')
        self.assertEqual(self.answers, [{'answers': [{'words': 'MariaDB, please.'}, {'label': 'There'}]}])
        self.assertFalse(card.send.get_sensitive())  # one press answers
        card.stop.emit('clicked')
        self.assertEqual(self.stops, [True])
        # Not ready (another question of the run's answered first): nothing may be pressed.
        card.draw(fields, {'ready': False})
        self.assertFalse(card.send.get_sensitive())
        self.assertFalse(first.words.get_sensitive())

    def test_a_screen_reader_is_told_each_question_its_options_and_which_is_recommended(self):
        card = self.card()
        card.draw(agent_question(), {'ready': True})
        first, second = card.asked
        for widget, words in ((first.box, 'Which database?'), (second.box, tl.plain(HOSTILE)),
                              (first.buttons[0], 'SQLite'), (first.buttons[1], _('{0}, recommended').format('Postgres')),
                              (first.words, _('Your own answer to: {0}').format('Which database?'))):
            with self.subTest(words=words):
                self.assertTrue(Gtk.test_accessible_has_property(widget, Gtk.AccessibleProperty.LABEL))
        self.assertTrue(Gtk.test_accessible_has_property(first.buttons[1], Gtk.AccessibleProperty.DESCRIPTION))

    def test_answered_it_says_each_answer_and_offers_nothing(self):
        card = self.card()
        payload = {'answers': [{'label': 'Postgres'}, {'words': 'Over there.'}]}
        card.draw(agent_question(state=ev.RESOLVED, payload=payload), {})
        self.assertFalse(card.actions.get_visible())
        self.assertFalse(card.form.get_visible())
        self.assertEqual(card.answered.get_text().split('\n'), [
            _('{question} — {answer}').format(question='Which database?', answer='Postgres'),
            _('{question} — in your words: {answer}').format(question=tl.plain(HOSTILE), answer='Over there.')])


if __name__ == '__main__':
    unittest.main()
