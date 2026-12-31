"""A host that is another than the person knew it as, in the window (step 23, WP-445), in sessions of no project: what each kind of tab says
of the model the person chose, the question before a first message and a later one, and what is kept as nothing is sent; a comparison and
a model conversation, each model by its own choice, and Continue; a recipe run again; Compact…, Autocompact's way out, and Count Exactly.

The hosts' answers are scripted, and the far address is a name under `.invalid`, which nothing connects to. Needs a display."""
from gettext import gettext as _, ngettext
import unittest
from unittest.mock import patch

from gi.repository import Gdk

import test_decision_view
from src import project_models
from src.drafts import DraftController
from src.engine import records as rec
from src.engine.errors import ProjectModelsError
from src.providers import ProviderError
from src.run_words import compact_unasked_words
from src.settings_registry import SUMMARY_MODEL
from test_autocompact_tab import HeldCase
from test_chat_view import answer
from test_compact_tab import SAID
from test_exact_count_window import SAID as COUNTED, CountCase
from test_project_asking import AWAY, CHOSE, FAR, PAID, AskingCase
from test_session_projects import WAIT
from test_ui import pump_until

THIRD = 'https://third.invalid/v1'
SINCE = _('This is not what it was when the last message was sent. Nothing has been sent.')
TWO_WAYS = ('cancel', 'yes')
MAKE = {'chat': 'new_chat_tab', 'agent': 'new_agent_tab', 'decision': 'new_decision_tab', 'image': 'new_image_tab',
        'comparison': 'new_comparison_tab', 'conversation': 'new_model_conversation_tab'}


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class TabTests(AskingCase):
    def alone(self, window, mode):
        """A new tab of no project, its models listed, and what it sends kept in `self.params`."""
        getattr(window, MAKE[mode])()
        tab = self.taken_tab(window, mode)
        self.params = []
        if mode in ('comparison', 'conversation'):
            return tab
        if mode == 'agent':  # with no folder, as a run then needs none
            tab.switches.files_switch.set_active(False)
            tab.agent_switches.switch.set_active(False)
        return self.settles(tab)

    def noting(self, tab):
        """Every message the tab sends from now on, in `self.params`."""
        send = self.engine.send

        def noted(params, *args, **kwargs):
            self.params.append(params)
            return send(params, *args, **kwargs)
        return patch.object(self.engine, 'send', noted)

    def said(self, key=project_models.CHOSEN):
        return ((self.params[-1]['message'].get('metadata') or {}).get(rec.EXT) or {}).get(key)

    def facts(self, model, address=None):
        return {'hostId': self.host, 'model': model, 'hostType': 'ollama', 'address': address or self.near, 'near': address is None,
                'paid': False}

    def pick(self, tab, position):
        dropdown = (tab.chat_input if tab.mode == 'chat' else tab.picker.input).model_dropdown
        dropdown.set_selected(position)
        self.settles(tab)

    def test_each_kind_of_tab_says_the_model_the_person_chose_and_is_asked_where_its_host_moved(self):
        window, _tab = self.opens()
        for mode, operation in (('chat', None), ('agent', None), ('decision', 'decide'), ('image', 'generate_image')):
            with self.subTest(mode=mode):
                self.host_is(window, url=self.near)
                self.chat.reset_mock()
                tab = self.alone(window, mode)
                before = self.chosen(tab)
                picker = tab.chat_input if mode == 'chat' else tab.picker.input
                self.pick(tab, 1 if picker.model_dropdown.get_selected() == 0 else 0)
                model = self.chosen(tab)
                self.assertNotEqual(model, before)
                self.host_is(window, url=FAR)
                self.settles(tab)
                if mode == 'decision':
                    tab.form.load(test_decision_view.QUESTIONS)
                with self.noting(tab):
                    if mode == 'agent':
                        self.begin(tab, 'Look.', answer('Looked.'))
                    else:
                        self.send(tab, 'Words.')
                    heading, parts = self.asked(tab, 'cancel', TWO_WAYS)
                    self.idle(tab)
                    self.assertEqual((heading, parts[0]), (ngettext('Use This Model?', 'Use These Models?', 1), CHOSE))
                    self.assertEqual(parts[1].split('\n')[-1], AWAY)
                    self.assertEqual((self.said(), tab.strategy.chat_id, self.reached()), (self.facts(model), None, []))
                    self.assertTrue(tab.draft.read()['text'])
                    self.assertIsNone(self.said(project_models.PART))
                    if mode == 'agent':
                        self.click(tab.run_button)
                    else:
                        self.presses(tab)
                    self.asked(tab, 'yes', TWO_WAYS)
                    pump_until(lambda: tab.strategy.chat_id is not None, timeout=WAIT)
                    self.idle(tab)
                    self.assertEqual(self.said(project_models.AGREED)[0]['address'], FAR)
                self.assertIsNone(tab.draft.own)
                kept, = self.storage.db.runs.list_runs(session_id=tab.strategy.chat_id)[0]
                self.assertIn(self.facts(model, FAR), self.storage.db.runs.get_run(kept['id'])['request'][project_models.SENT])

    def test_a_later_message_is_asked_once_and_the_choice_is_kept_with_a_draft_of_no_project(self):
        window, _tab = self.opens()
        tab = self.alone(window, 'chat')
        self.send(tab)
        self.assertEqual(self.sent(tab), [self.near])
        self.host_is(window, url=FAR)
        self.settles(tab)
        self.send(tab, 'Again')
        self.assertEqual(self.asked(tab, 'cancel', TWO_WAYS)[1][0], SINCE)
        self.idle(tab)
        self.assertEqual((self.reached(), tab.draft.read()['text']), ([self.near], 'Again'))
        self.presses(tab)
        self.asked(tab, 'yes', TWO_WAYS)
        pump_until(lambda: self.chat.call_count == 2, timeout=WAIT)
        self.idle(tab)
        self.send(tab, 'And again')
        pump_until(lambda: self.chat.call_count == 3, timeout=WAIT)  # not asked
        self.idle(tab)
        self.host_is(window, url=THIRD)
        self.settles(tab)
        self.assertTrue(tab.chat_input.held)
        tab.chat_input.read_held()  # as the list is opened
        self.settles(tab)
        self.pick(tab, 1 - tab.chat_input.model_dropdown.get_selected())  # chosen as it is now
        self.assertIn('modelPicked', tab.draft.snapshot()['settings'])
        self.send(tab, 'To that')
        pump_until(lambda: self.chat.call_count == 4, timeout=WAIT)
        self.idle(tab)
        self.assertEqual(self.reached(), [self.near, FAR, FAR, THIRD])
        other = self.alone(window, 'chat')
        self.pick(other, 1 - other.chat_input.model_dropdown.get_selected())
        self.assertEqual(tuple(other.draft.snapshot()['settings']['modelPicked']), other.draft.own)  # in no session yet

    def two(self, window, mode):
        """A comparison or a conversation of no project, its second model chosen by the person."""
        tab = self.alone(window, mode)

        def ready():
            return all(each.input.get_selected_model() and not each.input.capabilities_loading and not each.input._models_loading
                       for each in tab.targets) and self.context.services.idle
        pump_until(ready, timeout=WAIT)
        self.assertEqual([each.picked for each in tab.targets], [None, None])  # no list chooses for the person
        second = tab.targets[1].input
        second.model_dropdown.set_selected(1 - second.model_dropdown.get_selected())
        pump_until(ready, timeout=WAIT)
        self.assertNotEqual(*[each.input.get_selected_model() for each in tab.targets])
        tab.chat_input.entry.restore_draft('Go')
        tab.draft.changed()
        self.ready = ready
        return tab

    def test_a_comparison_and_a_conversation_say_each_choice_and_are_asked(self):
        window, _tab = self.opens()
        for mode in ('comparison', 'conversation'):
            with self.subTest(mode=mode):
                self.host_is(window, url=self.near)
                self.chat.reset_mock()
                tab = self.two(window, mode)
                model = tab.targets[1].input.get_selected_model()
                picked = [target.get('picked') for target in tab.draft.snapshot()['targets']]
                self.assertEqual(picked, [None, [self.host, model, {name: self.facts(model)[name] for name in project_models.FACTS}]])
                self.host_is(window, url=FAR)
                pump_until(self.ready, timeout=WAIT)
                with self.noting(tab):
                    self.click(tab.chat_input.send_button)
                    _heading, parts = self.asked(tab, 'cancel', TWO_WAYS)
                    pump_until(lambda: tab.request is None, timeout=WAIT)
                    self.assertEqual((parts[0], self.said(), tab.strategy.chat_id), (CHOSE, [self.facts(model)], None))
                    self.assertTrue(parts[1].startswith(_('A model of this session: {model} on {host}, at {address}').format(
                        model=model, host=self.engine.get_host({'id': self.host})['name'], address=FAR)))
                    self.assertEqual(self.reached(), [])
                    self.assertNotIn('picked', str(self.params[-1]['metadata']))
                    self.click(tab.chat_input.send_button)
                    self.asked(tab, 'yes', TWO_WAYS)
                pump_until(lambda: tab.strategy.chat_id is not None and tab.request is None and self.engine.idle, timeout=WAIT)
                self.assertEqual((set(self.reached()), tab.error, tab.targets[1].picked), ({FAR}, '', None))

    def test_a_draft_of_two_models_has_its_choice_again(self):
        window, _tab = self.opens()
        tab = self.two(window, 'comparison')
        draft = tab.draft.snapshot()
        self.host_is(window, url=FAR)
        other = self.alone(window, 'comparison')
        other.draft.dirty = False
        other.restore_draft(draft)
        self.assertEqual([each.picked for each in other.targets], [each.picked for each in tab.targets])

    def test_continue_asks_of_a_conversation_whose_host_moved_and_no_keeps_it_as_it_is(self):
        window, _tab = self.opens()
        tab = self.two(window, 'conversation')
        tab.rounds.set_value(1)
        calls = []

        def replies(**kwargs):
            calls.append(kwargs)
            if len(calls) == 2:
                raise ProviderError('Down.')
            return iter([{'message': {'content': 'Said.'}, 'done': True}])
        self.chat.side_effect = replies
        self.click(tab.chat_input.send_button)
        pump_until(lambda: tab.run is not None and tab.run['status'] == 'paused', timeout=WAIT)
        tab.stop()
        pump_until(lambda: tab.run['status'] == 'stopped' and self.engine.idle, timeout=WAIT)
        self.host_is(window, url=FAR)
        tab.resume()
        self.assertEqual(self.asked(tab, 'cancel', TWO_WAYS)[1][0], SINCE)
        pump_until(lambda: not tab._answering, timeout=WAIT)
        self.assertEqual((tab.error, len(calls)), ('', 2))
        tab.resume()
        self.asked(tab, 'yes', TWO_WAYS)
        pump_until(lambda: tab.run['status'] == 'complete', timeout=WAIT)
        self.assertEqual(self.reached()[-1], FAR)

    def test_a_recipe_run_again_in_its_session_is_asked(self):
        recipe = self.engine.put_recipe({'document': {'format': 1, 'name': 'Sum', 'prompt': 'Sum it up.'}})['recipe']['id']
        window, _tab = self.opens()
        self.chat.side_effect = lambda **_kwargs: iter([{'message': {'content': 'Summed.'}, 'done': True}])
        window.recipes.run(recipe)
        tab = self.taken_tab(window, 'agent')
        self.click(tab.run_button)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.host_is(window, url=FAR)
        pump_until(lambda: tab.run_button.get_sensitive(), timeout=WAIT)
        for response, reached in (('cancel', [self.near]), ('yes', [self.near, FAR])):
            tab._start_recipe()
            self.assertEqual(self.asked(tab, response, TWO_WAYS)[1][0], SINCE)
            pump_until(lambda: tab.sending is None, timeout=WAIT)
            self.settled(tab)
            self.assertEqual(self.reached(), reached)

    def bind(self, picker, host, model='test'):
        """The person chooses the model of the host in a role's picker."""
        picker.hosts.set_selected(picker._host_ids.index(host))
        pump_until(lambda: model in picker._model_names, timeout=WAIT)
        picker.models.set_selected(picker._model_names.index(model))
        self.assertEqual(picker.selection(), (host, model))

    def role(self, host, address, model='test'):
        return {'role': 'writer', 'hostId': host, 'model': model, 'hostType': 'ollama', 'address': address, 'near': address == self.near, 'paid': False}

    def test_a_role_bound_in_an_agent_s_tab_goes_by_what_its_host_was_then_before_its_first_run_and_between_two(self):
        window, _tab = self.opens()
        other = self.second_host()
        self.near = self.engine.get_host({'id': other})['url']
        pump_until(lambda: window.context.directory.host(other) is not None, timeout=WAIT)
        tab = self.alone(window, 'agent')
        pump_until(lambda: 'writer' in tab.guards.pickers, timeout=WAIT)
        self.bind(tab.guards.pickers['writer'], other)
        kept = tab.draft.snapshot()
        self.assertEqual(kept['settings']['rolesPicked'], {'writer': [other, 'test', {
            'hostType': 'ollama', 'address': self.near, 'near': True, 'paid': False}]})
        again = DraftController(self.engine, 'agent', tab.draft.read)
        again.restored(kept)
        self.assertEqual(again.roles, tab.draft.roles)
        for number, reached in ((1, 1), (2, 2)):
            with self.subTest(run=number):
                if number == 2:
                    self.host_is(window, host=other, url=self.near)
                    pump_until(lambda: 'writer' in tab.guards.pickers and not tab.guards.writing, timeout=WAIT)
                    self.bind(tab.guards.pickers['writer'], other, 'zeta')
                    pump_until(lambda: not tab.guards.writing, timeout=WAIT)
                model = 'test' if number == 1 else 'zeta'
                self.host_is(window, host=other, url=FAR)
                self.settles(tab)
                with self.noting(tab):
                    self.begin(tab, 'Look.', answer('Looked.'))
                    parts = self.asked(tab, 'cancel', TWO_WAYS)[1]
                    self.idle(tab)
                    self.assertEqual((parts[0], self.said()), (CHOSE, [self.role(other, self.near, model)]))
                    self.assertTrue(parts[1].startswith(self.line(model, 'Other', FAR, 'writer')), parts)
                    self.click(tab.run_button)
                    self.asked(tab, 'yes', TWO_WAYS)
                    pump_until(lambda: self.chat.call_count == reached, timeout=WAIT)
                    self.reach(tab, rec.COMPLETED)
                    self.settled(tab)
                self.assertEqual(tab.draft.roles, {})

    def test_a_role_s_model_chosen_in_a_recipe_s_form_does_too(self):
        recipe = self.engine.put_recipe({'document': {
            'format': 1, 'name': 'Write', 'steps': [{'tool': 'generate_text', 'args': {'prompt': 'Hi', 'role': 'writer'}}],
            'roles': {'writer': None}}})['recipe']['id']
        window, _tab = self.opens()
        other = self.second_host()
        self.near = self.engine.get_host({'id': other})['url']
        pump_until(lambda: window.context.directory.host(other) is not None, timeout=WAIT)
        window.recipes.run(recipe)
        tab = self.taken_tab(window, 'agent')
        pump_until(lambda: tab.form is not None and 'writer' in tab.form.pickers, timeout=WAIT)
        self.bind(tab.form.pickers['writer'], other)
        self.host_is(window, host=other, url=FAR)
        pump_until(lambda: tab.run_button.get_sensitive(), timeout=WAIT)
        self.chat.side_effect = lambda **_kwargs: iter([{'message': {'content': 'Hello.'}, 'done': True}])
        self.params = []
        with self.noting(tab):
            for response in ('cancel', 'yes'):
                self.click(tab.run_button)
                parts = self.asked(tab, response, TWO_WAYS)[1]
                self.assertEqual((parts[0], parts[1].startswith(self.line('test', 'Other', FAR, 'writer'))), (CHOSE, True), parts)
                pump_until(lambda: tab.sending is None, timeout=WAIT)
                self.assertEqual(self.said(), [self.role(other, self.near)])
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual((self.reached(), tab.form.picked), ([FAR], {}))
        tab._start_recipe()  # chosen before that run: it is judged by what the run kept
        pump_until(lambda: self.chat.call_count == 2, timeout=WAIT)
        self.settled(tab)

    def test_an_agent_s_compact_is_asked(self):
        window, _tab = self.opens()
        tab = self.alone(window, 'agent')
        self.begin(tab, 'Look.', answer('Looked.'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.host_is(window, url=FAR)
        said = []

        def compacts(params, **_kwargs):
            said.append(params)
            if project_models.AGREED in params:
                return {'state': 'nothing', 'figures': {'tokens': 1, 'older': 0, 'least': 1}}
            raise ProjectModelsError('Asked.', {'project': None, 'models': [
                {'role': None, **self.facts('test', FAR), 'hostName': 'Local', 'typeName': 'Ollama', 'sent': True, 'was': self.facts('test')}]})
        with patch.object(self.engine, 'compact_session', compacts):
            for response, count in (('cancel', 1), ('yes', 3)):
                tab._compact_with('')
                self.assertTrue(tab._compact_asking)
                self.asked(tab, response, TWO_WAYS)
                pump_until(lambda: not tab._compact_asking, timeout=WAIT)
                self.assertEqual(len(said), count)
        self.assertEqual(said[-1][project_models.AGREED], [{'role': None, **self.facts('test', FAR)}])


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class CompactTests(HeldCase):
    ON = False

    def test_compact_in_a_chat_is_asked_first(self):
        _window, tab = self.talk()
        self.storage.db.settings.set_paid(self.sized['hostId'], True)
        self.chat.side_effect = answer(SAID)
        asked = self.chat.call_count
        for response in ('cancel', 'yes'):
            tab._compact_with('')
            giving = tab.project.giving
            pump_until(lambda: giving.question is not None and giving.question.get_mapped(), timeout=WAIT)
            question = giving.question
            self.assertEqual(question.get_body().split('\n')[0], SINCE)
            self.assertIn(PAID, question.get_body())
            self.assertEqual((self.chat.call_count, tab._compact_asking), (asked, True))
            question.set_close_response(response)
            question.force_close()
            pump_until(lambda: not tab._compact_asking, timeout=WAIT)
        pump_until(lambda: self.chat.call_count == asked + 1, timeout=WAIT)
        self.settled(tab)

    def test_with_a_model_for_compact_the_chat_s_own_which_would_write_in_its_place_is_asked_about(self):
        _window, tab = self.talk()
        engine = self.runtime.engine
        other = engine.add_host({'name': 'Other', 'url': 'http://127.0.0.1:9', 'provider': 'ollama'})['id']
        engine.set_setting({'key': SUMMARY_MODEL, 'value': {'hostId': other, 'model': 'tiny'}})
        self.storage.db.settings.set_paid(self.sized['hostId'], True)
        asked = self.chat.call_count
        tab._compact_with('')
        giving = tab.project.giving
        pump_until(lambda: giving.question is not None and giving.question.get_mapped(), timeout=WAIT)
        question = giving.question
        parts = question.get_body().split('\n\n')
        self.assertEqual((len(parts), parts[0]), (2, SINCE))
        self.assertIn(self.sized['model'], parts[1])
        question.set_close_response('cancel')
        question.force_close()
        pump_until(lambda: not tab._compact_asking, timeout=WAIT)
        self.assertEqual(self.chat.call_count, asked)


    def test_a_rebuild_in_the_dialog_says_why_it_is_not_known_how_many_requests_it_takes(self):
        _window, tab = self.talk()
        host = self.sized['hostId']
        self.chat.side_effect = answer(SAID)
        self.ask(tab)
        self.compacted(tab, 5)
        catalog, asked = self.context.services.catalog, []
        for name in ('models', 'details'):
            real = getattr(catalog, name)
            self.enterContext(patch.object(catalog, name, lambda *args, _real=real, **named: asked.append(args) or _real(*args, **named)))
        self.settled(tab)
        self.storage.db.settings.set_paid(host, True)
        asked.clear()
        dialog = self.dialog(tab)
        dialog.again.set_active(True)
        self.assertEqual((dialog.requests.get_text(), dialog.requests.get_visible(), asked), (compact_unasked_words(), True, []))
        dialog.force_close()
        pump_until(lambda: tab.compact_dialog is None, timeout=WAIT)
        self.storage.db.settings.set_paid(host, False)
        dialog = self.dialog(tab)
        dialog.again.set_active(True)
        self.assertNotIn(dialog.requests.get_text(), ('', compact_unasked_words()))
        dialog.force_close()
        pump_until(lambda: tab.compact_dialog is None, timeout=WAIT)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class ExactTests(CountCase):
    def test_count_exactly_is_asked_first(self):
        _window, tab = self.window()
        self.send(tab, 'First')
        self.settled(tab)
        self.type(tab, 'How long is it?')
        tab.editor.show_page('context')
        self.says(tab, 'Estimated text')
        told = tab.update_hosts
        with patch.object(tab, 'update_hosts', side_effect=told) as heard:
            self.storage.db.settings.set_paid(self.storage.get_all_hosts()[0]['id'], True)
            pump_until(lambda: heard.called and self.context.services.idle, timeout=WAIT)  # a host edited drops a count
        for response in ('cancel', 'yes'):
            self.click(tab.editor.count_button)
            giving = tab.project.giving
            pump_until(lambda: giving.question is not None and giving.question.get_mapped(), timeout=WAIT)
            question = giving.question
            self.count.assert_not_called()
            question.set_close_response(response)
            question.force_close()
            self.says(tab, 'Estimated text' if response == 'cancel' else COUNTED)
            pump_until(lambda: not tab._counting, timeout=WAIT)
        self.count.assert_called_once()


if __name__ == '__main__':
    unittest.main()
