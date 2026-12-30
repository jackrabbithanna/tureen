"""The window where the host of a model has changed (step 23, WP-445b): the question as the person answers a run that waits, in a chat, in an
agent's tab, in a paused conversation and in the Activity window; and that a tab which opens on such a host asks it nothing of any kind before the
person says yes, nor do a comparison and a conversation as they are sent, while one on a host that is what it was asks what it asked before.

The hosts' answers are scripted, and the far address is a name under `.invalid`, which nothing connects to. Needs a display."""
from gettext import gettext as _
import uuid
import unittest
from unittest.mock import patch

from gi.repository import Gdk

import test_activity_window
import test_chat_view
import test_decision_view
import test_recipe_view
import test_sent_for_window
from src import project_models
from src.agent.request import request_message
from src.engine import records as rec
from src.engine.models import LISTED
from src.providers import ProviderError
from src.providers.transport import Transport
from src.settings_registry import SUMMARY_MODEL
from src.widgets import timeline as tl
from src.widgets.chat_view import ChatTab
from src.widgets.comparison_view import ComparisonTab
from src.widgets.host_look import held_words, unsure_words
from test_agent_view import made, pick
from test_chat_view import ToolCase, ViewCase, answer, call as weather, calls, script
from test_plan_window import PlanWindowCase
from test_recipe_view import steps
from test_project_asking import AWAY, FAR, AskingCase
from test_session_projects import WAIT
from test_ui import pump_until

THIRD, SINCE, TWO_WAYS = test_sent_for_window.THIRD, test_sent_for_window.SINCE, test_sent_for_window.TWO_WAYS
URL = 'https://example.org/'
LIST = LISTED['chat']  # what a list of a host's models is asked by
FETCHES = (calls(made('kit_network', url=URL)), answer('Fetched.'))


class ChangedCase(AskingCase):
    alone, two = test_sent_for_window.TabTests.alone, test_sent_for_window.TabTests.two
    turn, switch, cards, button, card_of = ToolCase.turn, ToolCase.switch, ToolCase.cards, ToolCase.button, ToolCase.card

    shown, drawn, tools, knowledge = ViewCase.shown, ViewCase.drawn, ViewCase.tools, ViewCase.knowledge
    result, round_view, search_failed, choose = (getattr(test_chat_view.ChatViewTests, name) for name in ('result', 'round_view', 'search_failed', 'choose'))

    press = test_activity_window.AgentCase.press  # a card's; a project's test has another

    def touched(self):
        """From now on, every request of any kind to a host, by the catalogue, a provider's scripted call or a transport."""
        asked = []

        def noting(name, call):
            def noted(*args, **named):
                asked.append(name)
                return call(*args, **named)
            return noted
        catalog = self.context.services.catalog
        for name in dir(catalog):
            if name in ('models', 'details') or name.startswith('request_'):
                self.stack.enter_context(patch.object(catalog, name, noting(name, getattr(catalog, name))))

        def response(_transport, url, *_args, **_kwargs):
            asked.append(url() if callable(url) else url)
            raise ProviderError('Nothing leaves a test.')
        self.stack.enter_context(patch.object(Transport, 'response', response))
        return asked

    def picker(self, tab):
        return tab.chat_input if tab.mode == 'chat' else tab.picker.input

    def state(self, task_id):
        return self.engine.get_task({'id': task_id})['status']['state']

    def newest_task(self, tab):
        """The id of the tab's newest run, of any kind of tab, once there is one."""
        def tasks():
            return tab.strategy.chat_id is not None and self.engine.list_tasks({'contextId': tab.strategy.chat_id})['tasks']
        pump_until(tasks, timeout=WAIT)
        return tasks()[0]['id']

    def reach(self, tab, *states):
        task_id = self.newest_task(tab)
        pump_until(lambda: self.state(task_id) in states, timeout=WAIT)

    def sent_for(self, task_id):
        return self.storage.db.runs.get_run(task_id)['request'][project_models.SENT]

    def closed(self, window, tab):
        section = window.section_of(tab)
        section.tab_view.close_page(section.tab_view.get_page(tab))
        pump_until(lambda: tab._disposed and window.section_of(tab) is None, timeout=WAIT)

    def again(self, window, session):
        """The session opened from the history."""
        window.open_session(session)

        def found():
            return next((tab for tab in window.tabs() if tab.strategy.chat_id == session and not tab.closing), None)
        pump_until(lambda: found() is not None, timeout=WAIT)
        tab = found()
        (self.agents if tab.mode == 'agent' else self.tabs).append(tab)
        return tab


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class AnswerTests(ChangedCase):
    def waiting(self, window, mode, project=None, *replies):
        """A tab whose run waits for an approval, its host near; its host is then far."""
        tab = self.new(window, mode, project) if project else self.alone(window, mode)
        self.kit['kit_network'].calls.clear()
        if mode == 'chat':
            self.turn(tab, 'Fetch it.', *(replies or FETCHES))
        else:
            self.begin(tab, 'Fetch it.', *(replies or FETCHES), tools=('kit_network',))
        task_id = self.newest_task(tab)
        pump_until(lambda: self.state(task_id) in rec.WAITING, timeout=WAIT)
        self.host_is(window, url=FAR)
        return tab, task_id

    def allow(self, tab, words=None):
        words = words or _('Allow Once')
        if tab.mode == 'chat':
            self.click(self.button(self.card_of(tab, 'kit_network'), words))
        else:
            self.press(self.question(tab).large, words)

    def test_a_card_is_as_it_was_after_no_and_the_tool_runs_after_yes_with_a_project_and_without(self):
        window, _tab = self.opens()
        for mode, project in (('chat', None), ('agent', None), ('chat', 'Garden')):
            with self.subTest(mode=mode, project=project):
                self.host_is(window, url=self.near)
                self.chat.reset_mock()
                ways = TWO_WAYS
                if project:
                    project, ways = self.put(project, defaults={'models': {'chat': self.model()}}), ('cancel', 'from-now-on', 'yes')
                tab, task_id = self.waiting(window, mode, project)
                self.allow(tab)
                _heading, parts = self.asked(tab, 'cancel', ways)
                self.assertEqual((parts[0], parts[1].split('\n')[-1]), (SINCE, AWAY))
                pump_until(lambda: not tab.answers.answering and self.context.services.idle, timeout=WAIT)
                self.assertIn(self.state(task_id), rec.WAITING)
                self.assertEqual((self.reached(), self.kit['kit_network'].calls, tab.error), ([self.near], [], ''))
                self.allow(tab)  # the card offers it as before
                self.asked(tab, 'yes', ways)
                pump_until(lambda: self.state(task_id) == rec.COMPLETED, timeout=WAIT)
                self.assertEqual((self.reached(), self.kit['kit_network'].calls), ([self.near, FAR], [{'url': URL}]))
                self.assertEqual([kept['address'] for kept in self.sent_for(task_id)], [FAR])
                pump_until(lambda: self.engine.idle and self.context.services.idle, timeout=WAIT)

    def test_changed_again_while_the_question_is_open_it_is_asked_again(self):
        window, _tab = self.opens()
        tab, task_id = self.waiting(window, 'agent')
        self.allow(tab)
        giving = tab.project.giving
        pump_until(lambda: giving.question is not None and giving.question.get_mapped(), timeout=WAIT)
        first = giving.question
        self.host_is(window, url=THIRD)
        self.ended(first, 'yes')
        pump_until(lambda: giving.question is not None and giving.question is not first, timeout=WAIT)
        self.assertIn(THIRD, self.asked(tab, 'yes', TWO_WAYS)[1][1])
        pump_until(lambda: self.state(task_id) == rec.COMPLETED, timeout=WAIT)
        self.assertEqual(self.reached(), [self.near, THIRD])
        self.settled(tab)

    def test_after_no_the_run_can_be_stopped(self):
        window, _tab = self.opens()
        tab, task_id = self.waiting(window, 'agent')
        self.allow(tab)
        self.asked(tab, 'cancel', TWO_WAYS)
        pump_until(lambda: not tab.answers.answering, timeout=WAIT)
        self.press(self.question(tab).large, _('Stop Run'))
        pump_until(lambda: self.state(task_id) == rec.CANCELED, timeout=WAIT)
        self.assertEqual(self.reached(), [self.near])
        self.settled(tab)

    def test_no_keeps_what_was_chosen_for_the_other_questions(self):
        window, _tab = self.opens()
        tab, task_id = self.waiting(window, 'agent', None, calls(made('kit_network', url=URL), made('kit_network', url=URL + 'b')),
                                    answer('Fetched.'))

        def cards():
            return [self.widget(tab, row).large for row in self.rows(tab, tl.INTERRUPT)]
        pump_until(lambda: len(self.rows(tab, tl.INTERRUPT)) == 2, timeout=WAIT)
        self.press(cards()[0], _('Allow Once'))
        kept = dict(tab.answers.choices[task_id])
        self.assertEqual(len(kept), 1)
        self.press(cards()[1], _('Allow Once'))
        self.asked(tab, 'cancel', TWO_WAYS)
        pump_until(lambda: not tab.answers.answering, timeout=WAIT)
        self.assertEqual(tab.answers.choices[task_id], kept)
        self.press(cards()[1], _('Allow Once'))
        self.asked(tab, 'yes', TWO_WAYS)
        pump_until(lambda: self.state(task_id) == rec.COMPLETED, timeout=WAIT)
        self.assertEqual(len(self.kit['kit_network'].calls), 2)
        self.settled(tab)

    def test_a_paused_conversation_is_asked_before_it_goes_on(self):
        window, _tab = self.opens()
        tab = self.two(window, 'conversation')
        tab.rounds.set_value(1)
        tries = []

        def replies(**kwargs):
            tries.append(kwargs)
            if len(tries) == 2:
                raise ProviderError('Down.')
            return iter([{'message': {'content': 'Said.'}, 'done': True}])
        self.chat.side_effect = replies
        self.click(tab.chat_input.send_button)
        pump_until(lambda: tab.run is not None and tab.run['status'] == 'paused' and self.engine.idle, timeout=WAIT)
        self.host_is(window, url=FAR)
        tab.resume()
        self.assertEqual(self.asked(tab, 'cancel', TWO_WAYS)[1][0], SINCE)
        pump_until(lambda: not tab._answering, timeout=WAIT)
        self.assertEqual((tab.error, len(tries), tab.run['status']), ('', 2, 'paused'))
        tab.resume()
        self.asked(tab, 'yes', TWO_WAYS)
        pump_until(lambda: tab.run['status'] == 'complete', timeout=WAIT)
        self.assertEqual(self.reached()[-1], FAR)


    def test_results_typed_by_hand_are_asked_about_and_a_round_given_up_is_not(self):
        window, _tab = self.opens()
        for given_up in (False, True):
            with self.subTest(given_up=given_up):
                self.host_is(window, url=self.near)
                tab = self.alone(window, 'chat')
                self.chat.reset_mock()
                self.tools(tab)
                self.chat.side_effect = calls(weather('Leeds'))
                self.send(tab, 'Weather?')
                self.reach(tab, rec.INPUT_REQUIRED)
                self.idle(tab)
                task_id = self.newest_task(tab)
                self.host_is(window, url=FAR)
                view = self.round_view(tab)
                self.chat.side_effect = answer('It rains.')
                if given_up:
                    pump_until(view.cancel_button.get_sensitive, timeout=WAIT)
                    self.click(view.cancel_button)
                    pump_until(lambda: self.state(task_id) == rec.CANCELED, timeout=WAIT)
                    self.assertIsNone(tab.project.giving.question)
                    self.assertEqual(self.reached(), [self.near])
                    continue
                self.result(tab, 0, 'Rain')
                for response, ended in (('cancel', rec.WAITING), ('yes', (rec.COMPLETED,))):
                    view = self.round_view(tab)
                    pump_until(view.continue_button.get_sensitive, timeout=WAIT)
                    self.click(view.continue_button)
                    self.asked(tab, response, TWO_WAYS)
                    pump_until(lambda ended=ended: not tab.answers.answering and self.state(task_id) in ended, timeout=WAIT)
                    self.assertIn('Rain', view.displays[0].get_text())
                self.assertEqual(self.reached(), [self.near, FAR])
                self.idle(tab)

    def test_sources_open_after_a_failed_search_with_no_question_and_nothing_sent(self):
        window, _tab = self.opens()
        tab = self.alone(window, 'chat')
        with patch.object(self.context.knowledge, 'retrieve', side_effect=ValueError('index is missing')):
            card = self.search_failed(tab, 'Adjust')
            self.host_is(window, url=FAR)
            self.choose(card, 'Adjust Sources')
            pump_until(lambda: tab.knowledge_control.dialog is not None and tab.chat_input.entry.read_draft() == 'Adjust', timeout=WAIT)
        tab.knowledge_control.close_dialog()
        self.idle(tab)
        self.assertEqual((tab.project.giving.question, self.reached()), (None, []))


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class PlanAnswerTests(PlanWindowCase):
    """The question comes in the window the plan is approved in, though the tab is another one's."""

    def test_a_plan_approved_in_its_window_is_asked_about_there(self):
        tab, row, plan = self.planned(answer('Tidied.'))
        giving, sent = tab.project.giving, self.chat.call_count
        host = self.storage.get_all_hosts()[0]['id']
        self.runtime.engine.update_host({'id': host, 'url': FAR})

        def question():
            self.click(plan.approve)
            pump_until(lambda: giving.question is not None and giving.question.get_mapped(), timeout=WAIT)
            self.assertIs(giving.question.get_root(), plan)
            self.assertTrue(giving.question.get_body().startswith(SINCE))
            return giving.question

        def as_it_was():
            pump_until(lambda: not tab.answers.answering and giving.question is None, timeout=WAIT)
            self.assertEqual((self.chat.call_count, row.fields.get('state')), (sent, 'open'))
        question().force_close()  # Cancel
        as_it_was()
        pump_until(lambda: plan.answers.get_mapped() and all(each.get_sensitive() for each in (plan.approve, plan.revise, plan.stop)), timeout=WAIT)
        self.assertFalse(plan.failure.get_visible())
        # The window closed with the question open is a Cancel too, and the plan is answered in it once it is open again.
        question()
        plan.close()
        as_it_was()
        self.click(self.widget(tab, row).planned.open)
        plan = self.shows(tab, 2)
        pump_until(lambda: plan.answers.get_mapped() and plan.approve.get_sensitive(), timeout=WAIT)
        asked = question()
        asked.set_close_response('yes')
        asked.force_close()
        self.settled_by(tab, row, plan, {'optionId': 'plan_approve', 'version': 2})
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class ActivityAnswerTests(test_activity_window.AgentCase):
    helpers = test_activity_window.ActivityTests
    close_activity, command_client, activity, listed = helpers.close_activity, helpers.command_client, helpers.activity, helpers.listed
    row, page, question_of = helpers.row, helpers.page, helpers.question
    del helpers

    def test_a_command_s_run_is_answered_in_its_page_after_a_yes(self):
        self.host = self.storage.get_all_hosts()[0]
        self.opened_windows = []
        self.addCleanup(self.close_activity)
        client = self.command_client()
        self.chat.side_effect = script(*FETCHES)
        task = client.send(rec.send_params(request_message('Fetch it.'), rec.request_record(
            'agent', target=rec.target(self.host['id'], 'test'), tools=['kit_network'], ask_window=True)))

        def state():
            return client.get_task({'id': task['id']})['status']['state']
        pump_until(lambda: state() in rec.WAITING, timeout=WAIT)
        window, _tab = self.window()
        page = self.page(self.activity(window), task['contextId'])
        self.runtime.engine.update_host({'id': self.host['id'], 'url': FAR})
        for response, ended in (('cancel', rec.WAITING), ('yes', (rec.COMPLETED,))):
            self.press(self.question_of(page).large, _('Allow Once'))
            pump_until(lambda: page.asks.question is not None and page.asks.question.get_mapped(), timeout=WAIT)
            question = page.asks.question
            self.assertIs(question.get_root(), page.get_root())  # the window it is answered in
            self.assertIsNot(question.get_root(), window)
            self.assertFalse(question.has_response('from-now-on'))
            self.assertTrue(question.get_body().startswith(SINCE))
            question.set_close_response(response)
            question.force_close()
            pump_until(lambda: not page.answers.answering and state() in ended, timeout=WAIT)
        self.assertEqual(len(self.kit['kit_network'].calls), 1)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class OpeningTests(ChangedCase):
    KINDS = (('chat', 'zeta'), ('agent', 'zeta'), ('decision', 'blind'), ('image', 'painter'))

    def garden(self):
        return self.put('Garden', defaults={'agent': self.agent(target=self.model(), roles={'writer': self.model('test')}), 'models': {
            'chat': self.model(), 'decision': self.model('blind'), 'image': self.model('painter')}})

    def test_a_project_s_tab_asks_the_changed_host_nothing_says_so_and_asks_the_person_as_it_is_sent(self):
        window, _tab = self.opens()
        project = self.garden()
        self.host_is(window, url=FAR)
        pump_until(lambda: self.context.services.idle, timeout=WAIT)
        asked = self.touched()
        for mode, model in self.KINDS:
            with self.subTest(mode=mode):
                tab = self.new(window, mode, project)
                picker = self.picker(tab)
                if mode == 'agent':
                    pump_until(lambda: 'writer' in tab.guards.pickers and tab.guards.pickers['writer'].held, timeout=WAIT)
                    self.assertEqual(tab.guards.pickers['writer'].selection(), (self.host, 'test'))
                self.assertEqual((self.chosen(tab), picker.held, picker.model_dropdown.get_model().get_n_items(), asked), (model, True, 1, []))
                self.assertIn(held_words(), picker.capability_notice.get_text())
                if mode == 'chat':
                    self.send(tab)
                    self.asked(tab, 'cancel')
                    self.idle(tab)
                    self.assertEqual((asked, self.reached(), picker.held), ([], [], True))
                    self.chat.side_effect = answer('Hello.')
                    self.presses(tab)
                    self.asked(tab, 'yes')
                    self.sent(tab)
                    self.settles(tab)
                    self.assertEqual((picker.held, picker.model_dropdown.get_model().get_n_items(), LIST in asked), (False, 2, True))
                    asked.clear()

    def test_a_session_from_the_history_asks_it_nothing_and_one_whose_host_is_what_it_was_asks_what_it_did(self):
        window, first = self.opens()
        self.host_is(window, url=FAR)  # far all along: chosen so
        for mode in ('chat', 'agent'):
            with self.subTest(mode=mode):
                self.host_is(window, url=FAR)
                tab = self.alone(window, mode)
                if mode == 'agent':
                    self.begin(tab, 'Look.', answer('Looked.'))
                    self.reach(tab, rec.COMPLETED)
                else:
                    self.send(tab)
                pump_until(lambda: tab.strategy.chat_id is not None, timeout=WAIT)
                self.idle(tab)
                session, model = tab.strategy.chat_id, self.chosen(tab)
                self.closed(window, tab)
                asked = self.touched()
                tab = self.settles(self.again(window, session))
                self.assertEqual((self.picker(tab).held, LIST in asked), (False, True))
                self.closed(window, tab)
                self.host_is(window, url=THIRD)
                pump_until(lambda: self.context.services.idle, timeout=WAIT)
                asked.clear()
                tab = self.settles(self.again(window, session))
                self.assertEqual((self.picker(tab).held, self.chosen(tab), asked), (True, model, []))
                # With no model to have, the host is judged by what the newest of its runs kept of it, which the run's row alone has.
                run = self.context.engine.read_session({'contextId': session})['runs'][-1]
                kept = run['request'][project_models.SENT][0]
                for address, words in ((THIRD, held_words()), (kept['address'], '')):
                    said = []
                    facts = {**{name: kept[name] for name in project_models.FACTS}, 'address': address}
                    tab.host_look._judge(kept['hostId'], None, facts, {}, None, said.append)
                    pump_until(lambda said=said: said, timeout=WAIT)
                    self.assertEqual((said, asked), ([words], []))
                if first is not None:  # new, with nothing its host was: it asks as the hosts change
                    self.closed(window, first)
                    first = None
                asked.clear()
                # A notice of the hosts nobody here caused has it look again, and hold again.
                self.host_is(window, name=f'Renamed {mode}')
                self.settles(tab)
                self.assertEqual((self.picker(tab).held, asked), (True, []))
                # Where the engine cannot say, it is held, and no change is claimed.
                with patch.object(self.engine, 'get_session', side_effect=ProviderError('Down.')):
                    self.host_is(window, name=f'Renamed again {mode}')
                    pump_until(lambda tab=tab: unsure_words() in self.picker(tab).capability_notice.get_text(), timeout=WAIT)
                self.assertNotIn(held_words(), self.picker(tab).capability_notice.get_text())
                self.assertEqual((self.picker(tab).held, asked), (True, []))
                self.picker(tab)._retry_empty_models()  # as a press of the list does
                self.settles(tab)
                self.assertEqual((self.picker(tab).held, LIST in asked, self.chosen(tab)), (False, True, model))
                self.closed(window, tab)

    def test_a_session_of_every_other_kind_asks_it_nothing_as_it_opens_from_the_history(self):
        window, _tab = self.opens()
        project = self.garden()
        for mode in ('decision', 'image', 'comparison', 'conversation'):
            with self.subTest(mode=mode):
                self.host_is(window, url=self.near)
                several = mode in ('comparison', 'conversation')
                tab = self.two(window, mode) if several else self.new(window, mode, project)
                if mode == 'conversation':
                    tab.rounds.set_value(1)
                if several:
                    self.click(tab.chat_input.send_button)
                else:
                    if mode == 'decision':
                        tab.form.load(test_decision_view.QUESTIONS)
                    self.send(tab, 'The invoice was charged twice.')
                pump_until(lambda tab=tab: tab.strategy.chat_id is not None, timeout=WAIT)
                self.idle(tab)
                session = tab.strategy.chat_id
                self.closed(window, tab)
                self.host_is(window, url=FAR)
                pump_until(lambda: self.context.services.idle, timeout=WAIT)
                asked = self.touched()
                tab = self.again(window, session)
                pickers = [each.input for each in tab.targets] if several else [self.picker(tab)]
                pump_until(lambda pickers=pickers: all(each.held for each in pickers) and self.context.services.idle, timeout=WAIT)
                self.assertEqual((asked, self.left), ([], []))
                self.assertTrue(all(held_words() in each.capability_notice.get_text() for each in pickers))
                self.closed(window, tab)

    def limited(self, tab):
        return tab.guards.limits[SUMMARY_MODEL].picker

    def test_model_for_compact_on_a_changed_host_is_asked_nothing_as_an_agent_s_session_opens(self):
        """Set in Preferences and for the session; and one that is far, and was so when a run was sent for it, is asked for its list."""
        window, _tab = self.opens()
        other = self.second_host()
        pump_until(lambda: window.context.directory.host(other) is not None, timeout=WAIT)
        named = {'hostId': other, 'model': 'test'}
        for where in ('preferences', 'session'):
            with self.subTest(where=where):
                self.host_is(window, host=other, url=self.near)
                self.storage.db.settings.set(SUMMARY_MODEL, named if where == 'preferences' else None)
                tab = self.alone(window, 'agent')
                if where == 'session':
                    tab.guards._override(SUMMARY_MODEL, named)
                self.begin(tab, 'Look.', answer('Looked.'))
                self.reach(tab, rec.COMPLETED)
                self.idle(tab)
                session = tab.strategy.chat_id
                self.assertIn(other, [each['hostId'] for each in self.sent_for(self.newest_task(tab))])
                self.closed(window, tab)
                self.host_is(window, host=other, url=FAR)
                pump_until(lambda: self.context.services.idle, timeout=WAIT)
                self.asked_of(window, other)
                tab = self.settles(self.again(window, session))
                pump_until(lambda tab=tab: self.limited(tab).held, timeout=WAIT)
                picker = self.limited(tab)
                self.assertEqual((picker.selection(), self.hosts_asked), ((other, 'test'), []))
                self.assertEqual((picker.reason.get_visible(), picker.reason.get_text()), (True, held_words()))
                picker.read_held()  # as a press of its list does
                pump_until(lambda: other in self.hosts_asked and picker.models.get_model().get_n_items() > 2, timeout=WAIT)
                self.assertEqual((picker.held, picker.reason.get_visible()), (False, False))
                self.closed(window, tab)

    def asked_of(self, _window, host):
        """From now on, each list or details of a model `host` is asked for, as its id, in `self.hosts_asked`."""
        self.hosts_asked = asked = []
        catalog = self.context.services.catalog

        def noting(call):
            def noted(connection, *args, **named):
                if getattr(connection, 'host_id', None) == host:
                    asked.append(host)
                return call(connection, *args, **named)
            return noted
        for name in [each for each in dir(catalog) if each in ('models', 'details') or each.startswith('request_')]:
            self.stack.enter_context(patch.object(catalog, name, noting(getattr(catalog, name))))

    def test_a_role_s_picker_is_judged_as_that_role_is_and_not_as_the_session_s_own_model(self):
        window, _tab = self.opens()
        other = self.second_host()
        pump_until(lambda: window.context.directory.host(other) is not None, timeout=WAIT)
        writer = {'hostId': other, 'model': 'test'}
        for named in ('project', 'none'):
            with self.subTest(session=named):
                self.host_is(window, host=other, url=FAR)  # far as it was put, and never changed
                if named == 'project':
                    tab = self.new(window, 'agent', self.put('Garden', defaults={
                        'agent': self.agent(target=self.model(), roles={'writer': writer})}))
                else:
                    tab = self.alone(window, 'agent')
                    tab.guards._bound('writer', (other, 'test'))
                self.begin(tab, 'Look.', answer('Looked.'))
                self.reach(tab, rec.COMPLETED)
                self.idle(tab)
                session = tab.strategy.chat_id
                self.closed(window, tab)
                self.asked_of(window, other)
                tab = self.settles(self.again(window, session))
                pump_until(lambda tab=tab: 'writer' in tab.guards.pickers and other in self.hosts_asked, timeout=WAIT)
                picker = tab.guards.pickers['writer']
                self.assertEqual((picker.held, picker.selection()), (False, (other, 'test')))
                self.closed(window, tab)
                self.host_is(window, host=other, url=THIRD)
                pump_until(lambda: self.context.services.idle, timeout=WAIT)
                self.hosts_asked.clear()
                tab = self.settles(self.again(window, session))
                pump_until(lambda tab=tab: 'writer' in tab.guards.pickers and tab.guards.pickers['writer'].held, timeout=WAIT)
                self.assertEqual((tab.guards.pickers['writer'].reason.get_text(), self.hosts_asked), (held_words(), []))
                self.assertFalse(self.picker(tab).held)  # the session's own is near, as it was
                self.closed(window, tab)

    listed, run_recipe = test_recipe_view.RecipeViewTests.listed, test_recipe_view.RecipeViewTests.run_recipe

    def test_a_role_s_picker_in_a_recipe_s_form_is_held_as_its_host_moves_before_a_run_and_after(self):
        """The form is the open tab's alone, and shows only what the person chose in it: a session opened again has none."""
        window, _tab = self.opens()
        other = self.second_host()
        pump_until(lambda: window.context.directory.host(other) is not None, timeout=WAIT)
        self.engine.put_recipe({'document': steps(('kit_read', {'key': 'a'}), name='Read', roles={'writer': None})})
        tab = self.run_recipe(window, 'Read')
        self.use(tab, 'kit_read')
        pump_until(lambda: 'kit_read' in tab.form.session_tools and 'writer' in tab.form.pickers, timeout=WAIT)
        picker = tab.form.pickers['writer']
        pick(picker, 'Other', 'test')
        self.asked_of(window, other)
        for address in (FAR, self.near):
            self.host_is(window, host=other, url=address)
            pump_until(lambda address=address: picker.held == (address == FAR) and self.context.services.idle, timeout=WAIT)
            self.assertEqual((picker.selection(), other in self.hosts_asked), ((other, 'test'), address != FAR))
        self.click(tab.run_button)
        self.reach(tab, rec.COMPLETED)
        self.idle(tab)
        self.assertIn(other, [each['hostId'] for each in self.sent_for(self.newest_task(tab))])
        self.hosts_asked.clear()
        self.host_is(window, host=other, url=THIRD)
        pump_until(lambda: picker.held and self.context.services.idle, timeout=WAIT)
        self.assertEqual((picker.models.get_tooltip_text(), self.hosts_asked), (held_words(), []))

    def test_a_yes_in_one_tab_lets_go_of_no_other_s(self):
        """Each session is judged by what its own runs were sent for: the other one's next message asks, so its host is held until then."""
        window, _tab = self.opens()
        tabs = []
        for _each in range(2):
            tab = self.alone(window, 'chat')
            self.chat.side_effect = answer('Hello.')
            self.send(tab)
            pump_until(lambda tab=tab: tab.strategy.chat_id is not None, timeout=WAIT)
            self.idle(tab)
            tabs.append(tab)
        self.host_is(window, url=FAR)
        for tab in tabs:
            self.settles(tab)
            pump_until(lambda tab=tab: tab.chat_input.held, timeout=WAIT)
        self.chat.side_effect = answer('Again.')
        section = window.section_of(tabs[0])
        section.tab_view.set_selected_page(section.tab_view.get_page(tabs[0]))
        self.send(tabs[0])
        self.asked(tabs[0], 'yes', TWO_WAYS)
        self.sent(tabs[0])
        for tab in tabs:
            self.settles(tab)
        self.assertEqual([tab.chat_input.held for tab in tabs], [False, True])
        self.assertEqual(tabs[1].chat_input.model_dropdown.get_model().get_n_items(), 1)

    def test_a_draft_s_model_is_held_and_a_host_chosen_by_hand_is_not(self):
        window, _tab = self.opens()
        other = self.second_host()
        pump_until(lambda: window.context.directory.host(other) is not None, timeout=WAIT)
        tab = self.alone(window, 'chat')
        self.picker(tab).model_dropdown.set_selected(1)
        self.settles(tab)
        draft = {**tab.draft.snapshot(), 'id': str(uuid.uuid4()), 'text': 'Kept'}
        self.closed(window, tab)
        self.host_is(window, url=FAR)
        pump_until(lambda: self.context.services.idle, timeout=WAIT)
        asked = self.touched()
        again = ChatTab(self.context, self.engine, draft=draft)
        window._add_tab(again)
        self.tabs.append(again)
        self.settles(again)
        self.assertEqual((again.chat_input.held, self.chosen(again), asked), (True, 'zeta', []))
        panel = again.options_panel
        for host in (other, self.host):
            asked.clear()
            panel.host_dropdown.set_selected([each['id'] for each in panel.host_list].index(host))
            self.settles(again)
            self.assertEqual((again.chat_input.held, LIST in asked), (False, True))

    def test_a_comparison_s_draft_and_its_send_ask_it_nothing_before_a_yes(self):
        window, _tab = self.opens()
        tab = self.two(window, 'comparison')
        draft = {**tab.draft.snapshot(), 'id': str(uuid.uuid4())}
        self.closed(window, tab)
        self.host_is(window, url=FAR)
        pump_until(lambda: self.context.services.idle, timeout=WAIT)
        asked = self.touched()
        tab = ComparisonTab(self.context, self.engine, draft=draft)
        window._add_tab(tab)
        self.tabs.append(tab)
        pump_until(lambda: all(each.input.get_selected_model() and not each.input._models_loading for each in tab.targets)
                   and self.context.services.idle, timeout=WAIT)
        self.assertEqual(([each.input.held for each in tab.targets], asked), ([True, True], []))
        self.assertEqual([each.input.get_selected_model() for each in tab.targets], [each['model'] for each in draft['targets']])

    def test_a_comparison_and_a_conversation_ask_a_changed_host_nothing_as_they_are_sent(self):
        window, _tab = self.opens()
        for mode in ('comparison', 'conversation'):
            with self.subTest(mode=mode):
                self.host_is(window, url=self.near)
                tab = self.two(window, mode)
                self.host_is(window, url=FAR)
                pump_until(self.ready, timeout=WAIT)
                asked = self.touched()
                self.click(tab.chat_input.send_button)
                self.asked(tab, 'cancel', TWO_WAYS)
                pump_until(lambda: tab.request is None and self.context.services.idle, timeout=WAIT)
                self.assertEqual((asked, self.reached(), tab.error), ([], [], ''))
