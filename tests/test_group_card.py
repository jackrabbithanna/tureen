"""Several calls of one outside tool answered as one question in the windows (WP-461, step 24): the card alone, over fields as
the reader gives them (`group_card.GroupCard`): its lines, its buttons, its height with many calls and its least width in
English and in German; then in the Agents tab, the Activity window and a chat over the runtime's engine, a stand-in for the
server's connection: a call refused by itself, one message, the choice taken back, one rule, a tab opened again, a
sub-agent's name, and the way to When to Ask. Needs a display."""
import gettext as catalogues
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from gi.repository import Gtk

from src.engine import events as ev
from src.engine import reader as rd
from src.engine import records as rec
from src.widgets import group_card
from src.widgets import timeline as tl
from src.widgets.approval_card import ApprovalCard
from src.widgets.group_card import GroupCard
from src.widgets.mcp_servers import McpServers
from test_approval_card import DISPLAY, approval
from test_chat_view import ToolCase, ViewCase, answer, calls, texts
from test_agent_view import WAIT, made
from test_mcp_runs_view import OutsideViewCase
from test_timeline import find_labels, shown
from test_ui import pump_until

OUTSIDE = ' This tool comes from outside Tureen.'
SCHEMA = {'type': 'object', 'properties': {'url': {'type': 'string'}}, 'required': ['url']}
SITES = ('www.pbs.org', 'gbh.org', 'example.com', 'example.net')
OPTIONS = [ev.permission_option('allow_once', 'Allow Once', ev.ALLOW_ONCE),
           ev.permission_option('allow_run', 'Allow for This Run', ev.ALLOW_ALWAYS),
           ev.permission_option('allow_always', 'Always Allow', ev.ALLOW_ALWAYS),
           ev.permission_option('reject_once', 'No', ev.REJECT_ONCE),
           ev.permission_option('reject_always', 'Never Allow', ev.REJECT_ALWAYS)]
GROUPED = ['Allow These 4', 'Allow for This Run', 'Always Allow', 'No to All', 'Never Allow']


def fetch(name='fetch'):
    return {'name': name, 'description': 'Reads a page.', 'inputSchema': SCHEMA, 'annotations': {'readOnlyHint': True}}


def asked(number, words=None, server='alpha', tool='fetch', **more):
    facts = {'asker': 'executor', 'tool': f'{server}__{tool}', 'risk': 'network', 'alwaysAsk': False, 'site': None,
             'serverId': 's', 'server': server, 'serverTool': tool, 'round': 'r',
             **({'subject': {'kind': 'site', 'words': words}} if words else {}), **more}
    return approval(interruptId=f'i-{number}', toolCallId=f'c-{number}', options=OPTIONS, metadata=facts,
                    message=f'Allow {tool} of the outside server {server} for {words}?{OUTSIDE}')


def group(*fields, refused=()):
    return [{'interruptId': each['interruptId'], 'fields': each, 'refused': each['interruptId'] in refused,
             'call': {'name': 'x', 'arguments': json.dumps({'url': f'https://{number}.example/<b>&'})}}
            for number, each in enumerate(fields)]


@unittest.skipUnless(DISPLAY, 'GTK tests require a display')
class CardTests(unittest.TestCase):
    def card(self, **size):
        self.given, self.stops = [], []
        card = GroupCard(lambda *given: self.given.append(given), lambda: self.stops.append(True), lambda *_given: None)
        shown(self, card, **{'width': 700, 'height': 700, **size})
        return card

    def test_the_tool_and_its_server_once_a_line_for_each_call_and_the_answers_of_all(self):
        fields = [asked(1, 'gbh.org'), asked(2, '<b>a</b>&\u202e'), asked(3)]
        card = self.card()
        card.draw(fields[0], {'group': group(*fields), 'title': '<b>fetch</b> & co', 'ready': True})
        pump_until(card.scroller.get_mapped, timeout=WAIT)
        self.assertEqual(card.message.get_text(), f'Allow 3 calls of <b>fetch</b> & co of the outside server alpha?{OUTSIDE}')
        self.assertEqual([line.words.get_text() for line in card.lines],
                         ['1. gbh.org', '2. <b>a</b>&\ufffd', '3. See its arguments'])
        self.assertFalse(any(label.get_use_markup() for label in find_labels(card)))
        self.assertFalse(any('Address' in label.get_text() for label in find_labels(card)))
        self.assertEqual([button.get_label() for button in card.buttons], ['Allow These 3', *GROUPED[1:], 'Stop Run'])
        card.lines[1].no.set_active(True)
        self.assertEqual(self.given.pop(), ('i-2', {'refuse': True}))
        card.draw(fields[0], {'group': group(*fields, refused=('i-2', 'i-1')), 'ready': True})
        self.assertEqual((self.given, [line.no.get_active() for line in card.lines]), ([], [True, True, False]))
        self.assertEqual(card.buttons[0].get_label(), 'Allow 1 Call')
        # Each refused by itself: nothing is left to allow, and No to All sends it.
        card.draw(fields[0], {'group': group(*fields, refused=('i-1', 'i-2', 'i-3')), 'ready': True})
        self.assertEqual([button.get_sensitive() for button in card.buttons], [False, False, False, True, True, True])
        card.buttons[3].emit('clicked')
        self.assertEqual(self.given, [('i-1', {'optionId': 'reject_once', 'together': True})])
        self.assertFalse(any(button.get_sensitive() for button in card.buttons[:-1]))  # one press answers
        card.buttons[-1].emit('clicked')
        self.assertEqual(self.stops, [True])
        # Its arguments, as they were written.
        card.lines[0].arguments.set_expanded(True)
        self.assertTrue(any('https://0.example/<b>&' in words for words in texts(card.lines[0])))

    def test_the_list_scrolls_past_its_bound_and_the_buttons_stay_in_view(self):
        fields = [asked(number, f'{number}.example') for number in range(1, 17)]
        card = self.card()
        card.draw(fields[0], {'group': group(*fields[:3]), 'title': 'fetch', 'ready': True})
        pump_until(card.scroller.get_mapped, timeout=WAIT)
        few = card.measure(Gtk.Orientation.VERTICAL, 680).natural
        card.draw(fields[0], {'group': group(*fields), 'title': 'fetch', 'ready': True})
        pump_until(lambda: card.scroller.get_vadjustment().get_upper() > card.scroller.get_vadjustment().get_page_size() + 50,
                   timeout=WAIT)
        many = card.measure(Gtk.Orientation.VERTICAL, 680).natural
        self.assertLessEqual(card.scroller.get_height(), group_card.LIST_HEIGHT)
        self.assertLess(many, few + group_card.LIST_HEIGHT)
        self.assertLess(many, 640)
        found, bounds = card.stop_button.compute_bounds(card.get_root())
        self.assertTrue(found and bounds.get_y() + bounds.get_height() <= 700)

    def test_a_focused_line_that_goes_hands_the_focus_on(self):
        fields = [asked(1, 'gbh.org'), asked(2, 'example.com')]
        card = self.card()
        card.draw(fields[0], {'group': group(*fields), 'title': 'fetch', 'ready': True})
        pump_until(lambda: card.lines[1].no.get_mapped(), timeout=WAIT)
        self.assertTrue(card.lines[1].no.grab_focus())
        card.draw(asked(4, 'a.example'), {'group': group(asked(4, 'a.example'), asked(5, 'b.example')), 'ready': True})
        self.assertIsNone(card.get_root().get_focus())

    def test_its_least_width_is_no_more_than_the_single_card_s_in_english_and_german(self):
        po = Path(os.environ['TUREEN_TEST_RESOURCE']).parents[1] / 'po'
        domain, folder = catalogues.textdomain(), catalogues.bindtextdomain('tureen')
        self.addCleanup(catalogues.textdomain, domain)
        self.addCleanup(catalogues.bindtextdomain, 'tureen', folder)
        catalogues.bindtextdomain('tureen', str(po))
        catalogues.textdomain('tureen')
        long = 'm' * 60
        for language, words in (('en', 'When to Ask…'), ('de', 'Wann nachfragen…')):
            with self.subTest(language=language), patch.dict(os.environ, LANGUAGE=language):
                alone = ApprovalCard(lambda _payload: None, lambda: None)
                first = asked(1, 'a.' * 45 + 'example.com', server=long)
                alone.draw(first, {'name': 'x', 'arguments': '{}'}, {'title': 'fetch', 'ready': True})
                least = alone.measure(Gtk.Orientation.HORIZONTAL, -1).minimum
                self.assertEqual((alone.settings.get_label(), alone.settings.get_visible()), (words, True))
                alone.settings.set_visible(False)
                before = alone.measure(Gtk.Orientation.HORIZONTAL, -1).minimum
                card = GroupCard(lambda *_given: None, lambda: None, lambda *_given: None)
                card.draw(first, {'group': group(first, asked(2, 'gbh.org')), 'title': 'fetch', 'ready': True})
                together = card.measure(Gtk.Orientation.HORIZONTAL, -1).minimum
                self.assertEqual(least, before)
                self.assertLessEqual(together, before)


class AgentGroupTests(OutsideViewCase):
    def asking(self, *more, count=4, names=('alpha__fetch',)):
        self.alpha = self.serve('alpha', fetch(), fetch('other'))
        self.runtime.engine.update_server({'id': self.alpha, 'trust': 'ask'})
        self.held(running=True)
        self.shown_window, _first = self.window()
        tab = self.conductor(self.shown_window)
        super().group(tab.switches, self.alpha)
        self.begin(tab, 'Read them.', calls(*(made('alpha__fetch', url=f'https://{site}/') for site in SITES[:count]), *more),
                   answer('Read.'), tools=names)
        self.assertEqual(self.reach(tab, rec.AUTH_REQUIRED)['status']['state'], rec.AUTH_REQUIRED)
        self.settled(tab)
        return tab

    def cards(self, tab):
        self.question(tab)
        return [self.widget(tab, row) for row in self.rows(tab, tl.INTERRUPT)]

    def redrawn(self, tab, wanted):
        """The one card, once `wanted(card)`; looked up again each time, as rows are made anew."""
        def found():
            row = self.rows(tab, tl.INTERRUPT)[0]
            widget = tab.timeline.row_widget(row.id)
            return widget is not None and widget.group is not None and wanted(widget.group)
        pump_until(found, timeout=WAIT)
        return tab.timeline.row_widget(self.rows(tab, tl.INTERRUPT)[0].id).group

    def endings(self, tab):
        return [item['fields']['ending'] for item in rd.find_all(self.stored(tab.strategy.chat_id)[-1], rd.TOOL_CALL)]

    def test_four_calls_are_one_card_one_refused_and_the_other_three_run(self):
        tab = self.asking()
        row, = self.cards(tab)
        card = row.group
        self.assertEqual([line.words.get_text() for line in card.lines],
                         [f'{number}. {site}' for number, site in enumerate(SITES, 1)])
        self.assertFalse(row.large.get_visible())
        self.click(card.lines[2].no)
        card = self.redrawn(tab, lambda each: each.buttons[0].get_label() == 'Allow These 3')
        self.assertEqual(self.answers(tab), [])
        self.press(card, 'Allow These 3')
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual([payload['optionId'] for payload in self.answers(tab)[0].values()],
                         ['allow_once', 'allow_once', 'reject_once', 'allow_once'])
        self.assertEqual((len(self.answers(tab)), self.endings(tab), self.rules()), (1, ['ok', 'ok', 'refused', 'ok'], []))

    def test_a_tab_opened_again_shows_the_same_card_and_always_allow_writes_one_rule(self):
        tab = self.asking()
        session = tab.strategy.chat_id
        self.close_agent(tab)
        tab = self.reopen(self.shown_window, session)
        row, = self.cards(tab)
        self.assertEqual([button.get_label() for button in row.group.buttons], [*GROUPED, 'Stop Run'])
        self.press(row.group, 'Always Allow')
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual([payload['optionId'] for payload in self.answers(tab)[0].values()],
                         ['allow_always', 'allow_once', 'allow_once', 'allow_once'])
        self.assertEqual((self.rules(), self.endings(tab)), ([('mcp_tool', 'allow', 'fetch', None)], ['ok'] * 4))

    def test_another_tool_s_question_is_a_card_beside_it_and_a_choice_is_taken_back(self):
        tab = self.asking(made('alpha__other', url='https://gbh.org/'), count=2, names=('alpha__fetch', 'alpha__other'))
        first, second = self.cards(tab)
        self.assertEqual((len(first.group.lines), second.group), (2, None))
        self.assertEqual(second.large.message.get_text(),
                         f'Allow other of the outside server alpha for gbh.org?{OUTSIDE}')
        self.press(first.group, 'Allow for This Run')
        card = self.redrawn(tab, lambda each: each.chosen.get_visible())
        self.assertEqual(card.chosen.get_text(), 'Chosen: Allow for This Run. Sent once every question here is answered.')
        self.click(card.lines[0].no)  # refused after all: the step before is chosen no longer
        card = self.redrawn(tab, lambda each: not each.chosen.get_visible() and each.lines[0].no.get_active()
                            and each.buttons[1].get_sensitive())
        self.press(card, 'Allow for This Run')
        self.redrawn(tab, lambda each: each.chosen.get_visible())
        self.assertEqual(self.answers(tab), [])
        self.press(self.cards(tab)[1].large, 'Allow Once')
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual([payload['optionId'] for payload in self.answers(tab)[0].values()],
                         ['reject_once', 'allow_run', 'allow_once'])

    def sent(self, tab):
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        given, = self.answers(tab)  # one message
        return [payload['optionId'] for payload in given.values()]

    def test_a_question_that_offers_once_or_no_alone_is_a_card_beside_the_group(self):
        tab = self.asking(made('kit_site', url='http://10.0.0.5/'), count=3, names=('alpha__fetch', 'kit_site'))
        first, second = self.cards(tab)
        self.assertEqual((len(first.group.lines), second.group), (3, None))
        self.assertEqual([button.get_label() for button in second.large.buttons], ['Allow Once', 'No', 'Stop Run'])
        self.press(second.large, 'No')
        self.redrawn(tab, lambda each: each.buttons[0].get_sensitive())
        self.press(self.cards(tab)[0].group, 'Allow These 3')
        self.assertEqual(self.sent(tab), ['allow_once'] * 3 + ['reject_once'])

    def test_two_groups_wait_at_once_and_a_step_undone_goes_back_whole(self):
        tab = self.asking(*(made('alpha__other', url=f'https://{site}/') for site in SITES[2:]), count=2,
                          names=('alpha__fetch', 'alpha__other'))
        first, second = self.cards(tab)
        self.assertEqual([len(each.group.lines) for each in (first, second)], [2, 2])
        self.press(first.group, 'Always Allow')
        self.redrawn(tab, lambda each: each.chosen.get_visible())
        task_id, answers = self.newest(tab), tab.answers
        before = (dict(answers.choices[task_id]), dict(answers.together[task_id]))
        self.assertEqual(list(before[0].values()), ['allow_always', 'allow_once'])
        # The person says no to a model whose host is another now: the step pressed last goes back, all of it.
        with patch.object(answers, 'answer') as given:
            self.press(self.cards(tab)[1].group, 'Allow for This Run')
            pump_until(lambda: given.called, timeout=WAIT)
        given.call_args.kwargs['undone']()
        self.assertEqual((answers.choices[task_id], answers.together[task_id]), before)
        tab.timeline.relabel()
        second = self.cards(tab)[1].group
        pump_until(lambda: second.buttons[1].get_sensitive() and not second.chosen.get_visible(), timeout=WAIT)
        self.assertEqual(self.answers(tab), [])
        self.press(second, 'No to All')
        self.assertEqual(self.sent(tab), ['allow_always', 'allow_once', 'reject_once', 'reject_once'])
        self.assertEqual((self.rules(), self.endings(tab)),
                         ([('mcp_tool', 'allow', 'fetch', None)], ['ok', 'ok', 'refused', 'refused']))

    def test_never_allow_on_a_group_is_sent_once_and_writes_one_rule(self):
        tab = self.asking()
        self.press(self.cards(tab)[0].group, 'Never Allow')
        self.assertEqual(self.sent(tab), ['reject_always', 'reject_once', 'reject_once', 'reject_once'])
        self.assertEqual((self.rules(), self.endings(tab)), ([('mcp_tool', 'deny', 'fetch', None)], ['refused'] * 4))

    def test_the_run_s_closing_note_stands_under_the_group_s_card(self):
        self.storage.db.settings.set('approval.wait_seconds', 1)
        alpha = self.serve('alpha', fetch())
        self.runtime.engine.update_server({'id': alpha, 'trust': 'ask'})
        self.held(running=True)
        window, _first = self.window()
        tab = self.conductor(window)
        super().group(tab.switches, alpha)
        self.begin(tab, 'Read them.', calls(*(made('alpha__fetch', url=f'https://{site}/') for site in SITES)), answer('No.'),
                   tools=('alpha__fetch',))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        words = 'Stopped: a question about a tool call was not answered.'

        def noted(rows, timeline):
            row, = [each for each in timeline.store if each.kind == tl.INTERRUPT and not rows.hidden(each)]
            timeline.show_row(row.id)

            def there():
                widget = timeline.row_widget(row.id)
                return (widget is not None and widget.group is not None and widget.note is not None
                        and widget.note.get_visible() and widget.note.get_text() == words)
            pump_until(there, timeout=WAIT)
        noted(tab.rows, tab.timeline)
        session = tab.strategy.chat_id
        self.close_agent(tab)
        activity = window.show_activity()
        self.addCleanup(activity.close)
        pump_until(lambda: not activity._reading and self.context.services.idle, timeout=WAIT)
        activity.open_session(session)
        pump_until(lambda: activity.page is not None and activity.page.timeline is not None and activity.page.timeline.complete,
                   timeout=WAIT)
        noted(activity.page.rows, activity.page.timeline)

    def test_a_sub_agent_s_calls_are_a_card_with_its_name_in_the_question(self):
        from test_agent_subagents import spawn, wait
        alpha = self.serve('alpha', fetch())
        self.runtime.engine.update_server({'id': alpha, 'trust': 'ask'})
        self.held(running=True)
        parent = iter([calls(spawn('Read two.', name='scout')), calls(wait(seconds=30))])
        child = iter([calls(*(made('alpha__fetch', url=f'https://{site}/') for site in SITES[:2])), answer('Read.')])

        def chat(**kwargs):
            offered = [each['function']['name'] for each in kwargs.get('tools') or ()]
            return (next(parent, answer('All done.')) if 'spawn_agent' in offered else next(child))(**kwargs)
        window, _first = self.window()
        tab = self.conductor(window)
        super().group(tab.switches, alpha)
        tab.agent_switches.switch.set_active(True)
        self.chat.side_effect = chat
        self.begin(tab, 'Look for it.', tools=('alpha__fetch',))
        self.assertEqual(self.reach(tab, rec.AUTH_REQUIRED)['status']['state'], rec.AUTH_REQUIRED)
        self.settled(tab)
        row, = self.cards(tab)
        self.assertEqual(row.group.message.get_text(), f'Sub-agent scout: Allow 2 calls of fetch of the outside server alpha?{OUTSIDE}')
        self.assertEqual([line.words.get_text() for line in row.group.lines], ['1. www.pbs.org', '2. gbh.org'])
        self.press(row.group, 'Allow These 2')
        self.assertEqual(self.sent(tab), ['allow_once'] * 2)

    def test_when_to_ask_opens_the_server_s_page_at_its_tools(self):
        tab = self.asking()
        row, = self.cards(tab)
        self.click(row.group.settings)

        def page():
            dialog = self.shown_window.preferences
            found = next((each for each in dialog.column_rows if isinstance(each, McpServers)), None) if dialog else None
            return found.editor if found is not None and found.editor is not None else None
        pump_until(lambda: page() is not None and page().server['id'] == self.alpha and page().tools
                   and page().switches.switches[page().tools[0]['name']].get_mapped(), timeout=WAIT)
        first = page().switches.switches[page().tools[0]['name']]

        def there():
            focus = first.get_root().get_focus()
            return focus is not None and (focus is first or focus.is_ancestor(first))
        pump_until(there, timeout=WAIT)
        self.assertEqual(self.answers(tab), [])
        self.shown_window.preferences.force_close()
        pump_until(lambda: self.shown_window.preferences is None, timeout=WAIT)

    def test_the_activity_window_shows_and_answers_the_one_card(self):
        tab = self.asking()
        session = tab.strategy.chat_id
        self.close_agent(tab)  # the run waits on, with no tab of its own
        activity = self.shown_window.show_activity()
        self.addCleanup(activity.close)
        pump_until(lambda: not activity._reading and self.context.services.idle, timeout=WAIT)
        activity.open_session(session)
        pump_until(lambda: activity.page is not None and activity.page.timeline is not None and activity.page.timeline.complete, timeout=WAIT)
        page = activity.page

        def rows():
            return [row for row in page.timeline.store if row.kind == tl.INTERRUPT and not page.rows.hidden(row)]
        pump_until(rows, timeout=WAIT)
        row, = rows()
        page.timeline.show_row(row.id)
        pump_until(lambda: page.timeline.row_widget(row.id) is not None and page.timeline.row_widget(row.id).group is not None,
                   timeout=WAIT)
        card = page.timeline.row_widget(row.id).group
        self.assertEqual(len(card.lines), 4)
        with patch.object(self.shown_window, 'show_preferences') as opened:
            card.settings.emit('clicked')
        opened.return_value.show_server.assert_called_once_with(self.alpha, tools=True)
        self.press(card, 'No to All')
        pump_until(lambda: self.runtime.engine.list_tasks({'status': rec.AUTH_REQUIRED})['tasks'] == [], timeout=WAIT)
        pump_until(lambda: self.runtime.engine.idle, timeout=WAIT)
        ended = [item['fields']['ending'] for item in rd.find_all(self.stored(session)[-1], rd.TOOL_CALL)]
        self.assertEqual((ended, self.rules()), (['refused'] * 4, []))


class ChatGroupTests(OutsideViewCase, ToolCase):
    def asking(self, count=3, *more, names=('alpha__fetch',), marked=True):
        alpha = self.serve('alpha', fetch() if marked else {**fetch(), 'annotations': {}})
        if not marked:  # a chat's all the same, as the person trusts it for chats (WP-463)
            self.runtime.engine.trust_server_tool({'id': alpha, 'tool': 'fetch', 'fingerprint': 'alpha-fetch', 'trusted': True})
        self.runtime.engine.update_server({'id': alpha, 'trust': 'ask'})
        self.held(running=True)
        _window, chat = self.window()
        super().group(chat.options_panel.tool_switches, alpha)
        self.turn(chat, 'Read them.', calls(*(made('alpha__fetch', url=f'https://{site}/') for site in SITES[:count]), *more),
                  answer('Read.'), names=names)
        self.waiting(chat)
        rows = self.card(chat, 'alpha__fetch', count)
        pump_until(lambda: rows[-1].buttons and rows[0].no.get_sensitive(), timeout=WAIT)
        return chat, rows

    def test_each_call_keeps_its_row_with_its_own_no_and_the_last_has_the_answers_of_all(self):
        chat, rows = self.asking()
        self.assertEqual([row.question.get_text() for row in rows],
                         [f'Allow fetch of the outside server alpha for {site}?{OUTSIDE}' for site in SITES[:3]])
        self.assertEqual([(row.no.get_visible(), row.together.get_visible(), row.settings.get_visible(), len(row.buttons))
                          for row in rows], [(True, False, False, 0), (True, False, False, 0), (True, True, True, 5)])
        self.assertEqual(rows[2].together.get_text(), f'Allow 3 calls of fetch of the outside server alpha?{OUTSIDE}')
        self.click(rows[0].no)
        self.click(self.button(rows[2], 'Allow These 2'))
        self.reach(chat, rec.COMPLETED)
        ViewCase.settled(self, chat)
        self.assertEqual([payload['optionId'] for payload in self.answers(chat)[0].values()],
                         ['reject_once', 'allow_once', 'allow_once'])
        pump_until(lambda: not any(row.no.get_visible() for row in self.cards(chat, 'alpha__fetch')), timeout=WAIT)

    def test_calls_of_a_tool_trusted_for_chats_are_offered_together_no_lasting_allow(self):
        """As one call of it is (`test_chat_trust`)."""
        chat, rows = self.asking(marked=False)
        self.assertEqual([button.get_label() for button in rows[-1].buttons],
                         ['Allow These 3', 'Allow for This Run', 'No to All', 'Never Allow'])
        self.click(self.button(rows[-1], 'Allow for This Run'))
        self.reach(chat, rec.COMPLETED)
        ViewCase.settled(self, chat)
        self.assertEqual(sorted(payload['optionId'] for payload in self.answers(chat)[0].values()),
                         ['allow_once', 'allow_once', 'allow_run'])
        self.assertEqual(self.storage.db.rules.rules(), [])

    def test_a_no_takes_a_choice_back_and_always_allow_writes_one_rule(self):
        chat, _rows = self.asking(3, made('kit_network', url='https://example.org/'), names=('alpha__fetch', 'kit_network'))

        # The calls' rows are looked up at each step and a button is pressed in the look that finds it: on CI a row taken
        # before a choice was drawn was no longer the one on the page (2026-12-31).
        def rows():
            return self.cards(chat, 'alpha__fetch')

        def press(found, index):
            # The call's row is scrolled to first, as the person would: on CI's smaller screen a row above the last was
            # bound and not on the screen, and its button never mapped (2026-12-31). A wait that ends says what it saw.
            # Pressed once: `pump_until` asks again while the loop has work, and a second press of a No would undo it.
            seen, done = [], []

            def pressed():
                if done:
                    return True
                calls = rows()
                button = found(calls) if len(calls) == 3 else None
                if button is None:
                    seen[:] = [('rows', len(calls))]
                    return False
                if not button.get_mapped():
                    chat.timeline.show_row(calls[index].row.id)
                seen[:] = [(type(widget).__name__, widget.get_visible(), widget.get_sensitive(), widget.get_mapped())
                           for widget in (button, button.get_parent(), calls[index])]
                if not (button.get_mapped() and button.get_sensitive()):
                    return False
                button.emit('clicked')
                done.append(True)
                return True
            try:
                pump_until(pressed, timeout=WAIT)
            except AssertionError:
                raise AssertionError(f'The button of call {index} was not to be pressed: {seen}') from None

        def always(calls):
            return next((button for button in calls[-1].buttons if button.get_label() == 'Always Allow'), None)
        press(always, -1)
        pump_until(lambda: len(rows()) == 3 and rows()[-1].chosen.get_visible() and rows()[1].no.get_sensitive(), timeout=WAIT)
        self.assertEqual(rows()[-1].chosen.get_text(), 'Chosen: Always Allow. Sent once every question here is answered.')
        press(lambda calls: calls[1].no, 1)
        pump_until(lambda: len(rows()) == 3 and not rows()[-1].chosen.get_visible()
                   and rows()[-1].buttons[0].get_label() == 'Allow These 2' and rows()[-1].buttons[2].get_sensitive(),
                   timeout=WAIT)
        self.assertFalse(any(button.has_css_class('timeline-chosen') for button in rows()[-1].buttons))
        self.assertEqual(self.answers(chat), [])
        press(always, -1)
        pump_until(lambda: len(rows()) == 3 and rows()[-1].chosen.get_visible(), timeout=WAIT)
        other = self.card(chat, 'kit_network')
        chat.timeline.show_row(other.row.id)  # the view was moved to a row above
        self.click(self.button(self.card(chat, 'kit_network'), 'No'))
        self.reach(chat, rec.COMPLETED)
        ViewCase.settled(self, chat)
        given, = self.answers(chat)
        self.assertEqual([payload['optionId'] for payload in given.values()],
                         ['allow_always', 'reject_once', 'allow_once', 'reject_once'])
        self.assertEqual(self.rules(), [('mcp_tool', 'allow', 'fetch', None)])

    def answers(self, tab):
        return ToolCase.answers(self, tab)

    def reach(self, tab, *states):
        return ViewCase.reach(self, tab, *states)

    def card(self, tab, name, count=1):
        return ToolCase.card(self, tab, name, count)


if __name__ == '__main__':
    unittest.main()
