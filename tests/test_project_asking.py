"""A project's default that is gone or leads elsewhere, in the window (step 23, WP-436, `widgets.project_defaults`), over a real engine: what
a new tab says and what it has, and the question before a message goes to a model that is now far or paid, answered each way, for a chat,
a decision, an image and an agent with its roles; what is kept as nothing is sent; a draft opened again; the person's own choice; a tab
moved from project to project; a second window; and a chat whose message is compacted for first.

The hosts' answers are scripted, and `Transport.response`, through which every request leaves, records and refuses: the far address is a
name under `.invalid`, which nothing connects to. Needs a display."""
from gettext import gettext as _, ngettext
import unittest
from unittest.mock import patch

from gi.repository import Gdk

import test_decision_view
from engine_kind import until
from src import project_models
from src.agent import saved
from src.engine import records as rec
from src.engine.connection import ConnectionClosed
from src.providers import OllamaProvider, ProviderError
from src.providers.transport import Transport
from test_autocompact_tab import HeldCase
from test_chat_view import GIF, answer
from test_compact_tab import SAID
from test_project_giving import GivingCase
from test_session_projects import MARKUP, WAIT
from test_ui import pump_until

FAR = 'https://models.invalid/v1'
FIRST = _('This is not what the project’s default was saved with. Nothing has been sent.')
AWAY, PAID = _('This is not on your computer or network.'), _('This host is marked as paid.')
CHOSE = _('This is not what it was when you chose it. Nothing has been sent.')
GONE = _('The project’s model {model} on {host} is gone. {model2} on {host2} is used.')


class AskingCase(GivingCase):
    """What a test of the question does; `test_sent_for_window`'s too."""

    def setUp(self):
        self.left = left = []

        def response(_transport, url, *_args, **_kwargs):
            left.append(url() if callable(url) else url)
            raise ProviderError('Nothing leaves a test.')
        super().setUp()
        self.stack.enter_context(patch.object(Transport, 'response', response))
        self.near = self.engine.get_host({'id': self.host})['url']

    # Helpers.

    def second_host(self, name='Other'):
        return self.engine.add_host({'name': name, 'url': 'http://127.0.0.1:9', 'provider': 'ollama'})['id']

    def host_is(self, window, host=None, **fields):
        host = host or self.host
        self.engine.update_host({'id': host, **fields})
        directory = window.context.directory
        pump_until(lambda: all(directory.host(host)[{'url': 'hostname'}.get(name, name)] == value
                               for name, value in fields.items() if name in ('url', 'name')), timeout=WAIT)

    def send(self, tab, words='Hello'):
        entry = tab.chat_input.entry
        entry.restore_draft(words)
        tab.draft.changed()
        self.presses(tab)

    def presses(self, tab):
        self.click(tab.chat_input.send_button if tab.mode == 'chat' else tab.run_button)

    def asked(self, tab, response, answers=('cancel', 'from-now-on', 'yes')):
        """The question, answered; its heading and the parts of its body."""
        giving = tab.project.giving
        pump_until(lambda: giving.question is not None and giving.question.get_mapped(), timeout=WAIT)
        question = giving.question
        self.assertEqual((question.get_default_response(), question.get_close_response()), ('cancel', 'cancel'))
        self.assertEqual([each for each in ('cancel', 'from-now-on', 'yes') if question.has_response(each)], list(answers))
        heading, body = self.ended(question, response)
        return heading, body.split('\n\n')

    def idle(self, tab):
        pump_until(lambda: tab.request is None and getattr(tab, 'sending', None) is None and self.engine.idle
                   and self.context.services.idle, timeout=WAIT)

    def sent(self, tab, mock=None):
        """The message is answered; the addresses it was sent to."""
        pump_until(lambda: tab.strategy.chat_id is not None, timeout=WAIT)
        self.idle(tab)
        self.assertIsNone(tab.project.giving.question)
        self.assertEqual(self.left, [])
        return self.reached(mock)

    def reached(self, mock=None):
        return [(call.kwargs.get('host') or call.args[0]).url for call in (mock or self.chat).call_args_list]

    def sessions(self):
        with self.storage.db._get_conn() as conn:
            return conn.execute('SELECT count(*) FROM sessions').fetchone()[0]

    def note(self, tab):
        note = tab.project.giving.note
        self.assertFalse(note.get_use_markup())
        self.assertEqual(note.get_visible(), bool(note.get_text()))
        return note.get_text()

    @staticmethod
    def line(model, host, address, role=None):
        words = _('The model of this session: {model} on {host}, at {address}') if role is None else _(
            'The role {role}: {model} on {host}, at {address}')
        return words.format(role=role, model=model, host=host, address=address)

    def one(self):
        return ngettext('Use This Model?', 'Use These Models?', 1)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class AskingTests(AskingCase):
    # Gone.

    def test_a_model_that_is_gone_is_said_and_the_app_s_own_is_asked_only_where_it_is_worse(self):
        window, _tab = self.opens()
        other = self.second_host(MARKUP)
        project = self.put('Garden', defaults={'models': {'chat': {'hostId': other, 'model': 'gone'}}})
        name = self.engine.get_host({'id': self.host})['name']
        said = GONE.format(model='gone', host=MARKUP, model2='test', host2=name)
        tab = self.new(window, 'chat', project)
        self.assertEqual((self.chosen(tab), self.note(tab)), ('test', said))
        self.send(tab)
        self.assertEqual((self.sent(tab), self.note(tab)), ([self.near], ''))  # near and free: said, not asked
        for paid, address, words in ((False, FAR, AWAY), (True, self.near, PAID)):
            with self.subTest(words=words):
                self.chat.reset_mock()
                self.storage.db.settings.set_paid(self.host, paid)
                self.host_is(window, url=address)
                tab, before = self.new(window, 'chat', project), self.sessions()
                self.assertEqual(self.note(tab), said)
                self.send(tab)
                found = self.asked(tab, 'cancel')
                self.assertEqual(found, (self.one(), [FIRST, '\n'.join((
                    self.line('test', name, address), _('In place of {model} on {host}.').format(model='gone', host=MARKUP), words))]))
                self.idle(tab)
                self.assertEqual((self.reached(), self.left, self.sessions(), tab.strategy.chat_id), ([], [], before, None))
                self.assertEqual((tab.draft.read()['text'], self.note(tab)), ('Hello', said))
                self.presses(tab)
                self.asked(tab, 'yes')
                self.assertEqual(self.sent(tab), [address])

    def test_a_host_that_was_removed_is_as_a_model_that_is_gone(self):
        window, _tab = self.opens()
        other = self.second_host()
        project = self.put('Garden', defaults={'models': {'chat': {'hostId': other, 'model': 'zeta'}}})
        self.engine.delete_host({'id': other})
        self.host_is(window, url=FAR)
        tab = self.new(window, 'chat', project)
        name = self.engine.get_host({'id': self.host})['name']
        self.assertEqual(self.note(tab), GONE.format(model='zeta', host='http://127.0.0.1:9', model2='test', host2=name))
        tab.chat_input.entry.restore_draft('Hello')
        tab.chat_input.entry.emit('activate')  # sent by the keyboard
        self.assertIn(_('In place of {model} on {host}.').format(model='zeta', host='http://127.0.0.1:9'), self.asked(tab, 'cancel')[1][1])
        self.idle(tab)
        self.assertEqual(self.reached(), [])

    # Elsewhere.

    def test_what_changed_of_its_host_is_said_and_nothing_where_it_was_only_renamed(self):
        window, _tab = self.opens()
        project = self.put('Garden', defaults={'models': {'chat': self.model()}})
        self.host_is(window, name=MARKUP)
        self.assertEqual(self.note(self.new(window, 'chat', project)), '')
        self.host_is(window, url='http://localhost:9')
        tab = self.new(window, 'chat', project)
        note = self.note(tab)
        self.assertTrue(note.startswith(MARKUP))
        self.assertIn(self.near, note)
        self.assertIn('http://localhost:9', note)
        self.send(tab)
        self.assertEqual(self.sent(tab), ['http://localhost:9'])  # near as before: not asked

    def test_a_host_moved_as_the_tab_is_open_is_asked_at_the_send_and_a_yes_is_the_session_s(self):
        window, _tab = self.opens()
        project = self.put('Garden', defaults={'models': {'chat': self.model()}})
        tab = self.new(window, 'chat', project)
        self.assertEqual(self.note(tab), '')
        self.host_is(window, url=FAR, name=MARKUP)
        self.settles(tab)
        tab.chat_input.restore_images([GIF])
        self.send(tab)
        body = '\n'.join((self.line('zeta', MARKUP, FAR), _('In place of the same model at {address}.').format(address=self.near), AWAY))
        self.assertEqual(self.asked(tab, 'cancel'), (self.one(), [FIRST, body]))
        self.idle(tab)
        found = tab.draft.read()
        self.assertEqual((found['text'], found['images'], self.reached(), tab.strategy.chat_id), ('Hello', [GIF], [], None))
        self.presses(tab)
        self.asked(tab, 'yes')
        self.assertEqual(self.sent(tab), [FAR])
        self.send(tab, 'Again')
        pump_until(lambda: self.chat.call_count == 2, timeout=WAIT)  # its later runs are not asked
        self.idle(tab)
        again = self.new(window, 'chat', project)
        self.send(again)  # and another new session is
        self.asked(again, 'cancel')
        self.idle(again)
        self.assertEqual(self.reached(), [FAR, FAR])

    def test_from_now_on_makes_it_the_project_s_and_the_next_session_is_not_asked(self):
        window, _tab = self.opens()
        project = self.put('Garden', defaults={'models': {'chat': self.model()}})
        self.host_is(window, url=FAR)
        tab = self.new(window, 'chat', project)
        self.send(tab)
        self.asked(tab, 'from-now-on')
        self.assertEqual(self.sent(tab), [FAR])
        kept = self.defaults(project)['models']['chat']
        self.assertEqual((kept['model'], kept['address'], kept['near']), ('zeta', FAR, False))
        again = self.new(window, 'chat', project)
        self.assertEqual(self.note(again), '')
        self.send(again)
        self.assertEqual(self.sent(again), [FAR, FAR])

    def test_from_now_on_over_a_default_changed_meanwhile_is_refused_in_words_and_the_message_is_sent(self):
        window, _tab = self.opens()
        project = self.put('Garden', defaults={'models': {'chat': self.model()}})
        self.host_is(window, url=FAR)
        tab = self.new(window, 'chat', project)
        self.send(tab)
        pump_until(lambda: tab.project.giving.question is not None and tab.project.giving.question.get_mapped(), timeout=WAIT)
        self.engine.put_project({'id': project, 'defaults': {'models': {'chat': self.model('test')}}})
        said = []
        with patch.object(tab.project.giving, '_refused', said.append):
            self.asked(tab, 'from-now-on')
            self.assertEqual(self.sent(tab), [FAR])
        self.assertEqual([error.data['reason'] for error in said], ['changed'])
        self.assertEqual(self.defaults(project)['models']['chat']['model'], 'test')

    def test_from_now_on_is_of_what_was_shown_and_asks_again_where_the_host_moved_meanwhile(self):
        window, _tab = self.opens()
        project = self.put('Garden', defaults={'models': {'chat': self.model()}})
        kept, elsewhere = self.defaults(project), 'https://other.invalid/v1'
        self.host_is(window, url=FAR)
        tab = self.new(window, 'chat', project)
        self.send(tab)
        pump_until(lambda: tab.project.giving.question is not None and tab.project.giving.question.get_mapped(), timeout=WAIT)
        self.host_is(window, url=elsewhere)
        said = []
        with patch.object(tab.project.giving, '_refused', said.append):
            self.asked(tab, 'from-now-on')
            name = self.engine.get_host({'id': self.host})['name']
            self.assertEqual(self.asked(tab, 'cancel')[1][1].split('\n')[0], self.line('zeta', name, elsewhere))
        self.idle(tab)
        self.assertEqual([error.data['reason'] for error in said], ['moved'])
        self.assertEqual((self.reached(), self.defaults(project)), ([], kept))

    def test_the_question_comes_in_the_window_that_sends(self):
        window, _tab = self.opens()
        project = self.put('Garden', defaults={'models': {'chat': self.model()}})
        tab = self.new(window, 'chat', project)
        self.send(tab)
        self.assertEqual(self.sent(tab), [self.near])
        other, _first = self.window()
        before = set(other.tabs())
        other.open_session(tab.strategy.chat_id)
        pump_until(lambda: len(set(other.tabs()) - before) == 1, timeout=WAIT)
        there, = set(other.tabs()) - before
        self.tabs.append(there)
        self.settles(there)
        self.host_is(other, url=FAR)
        self.host_is(window, url=FAR)
        self.settles(there)
        self.send(there, 'Again')
        self.asked(there, 'yes')
        pump_until(lambda: self.chat.call_count == 2, timeout=WAIT)
        self.idle(there)
        self.assertEqual((self.reached(), tab.project.giving.question), ([self.near, FAR], None))

    def test_a_yes_whose_answer_was_lost_is_found_and_sent_once(self):
        window, _tab = self.opens()
        project = self.put('Garden', defaults={'models': {'chat': self.model()}, 'agent': self.agent(target=self.model())})
        self.host_is(window, url=FAR)
        for mode in ('chat', 'agent'):
            with self.subTest(mode=mode):
                self.chat.reset_mock()
                tab = self.new(window, mode, project)
                real = tab.engine.send
                self.send(tab)
                pump_until(lambda: tab.project.giving.question is not None and tab.project.giving.question.get_mapped(), timeout=WAIT)

                def lost(params, _real=real):
                    _real(params)
                    until(lambda: self.chat.call_count, WAIT)  # the message is read back from the run once that has begun
                    raise ConnectionClosed('lost')
                with patch.object(tab.engine.current, 'send', lost):
                    self.asked(tab, 'yes')
                    pump_until(lambda: tab.strategy.chat_id is not None, timeout=WAIT)
                self.idle(tab)
                self.assertEqual((self.reached(), tab.draft.led), ([FAR], None))

    # The person's own choice, and a draft.

    def test_a_model_the_person_chose_in_the_tab_is_not_asked_and_a_draft_opened_again_still_is(self):
        window, _tab = self.opens()
        project = self.put('Garden', defaults={'models': {'chat': self.model()}})
        self.host_is(window, url=FAR)
        tab = self.new(window, 'chat', project)
        self.assertNotEqual(self.note(tab), '')
        tab.chat_input.read_held()  # as the list is opened
        self.settles(tab)
        tab.chat_input.model_dropdown.set_selected(0)
        self.assertEqual((self.chosen(tab), self.note(tab)), ('test', ''))
        self.send(tab)
        self.assertEqual(self.sent(tab), [FAR])
        tab = self.new(window, 'chat', project)
        tab.chat_input.entry.restore_draft('Words')
        tab.draft.changed()
        self.kept(tab, project, 'Words')
        draft, section = tab.draft.id, window.section_of(tab)
        section.tab_view.close_page(section.tab_view.get_page(tab))
        pump_until(lambda: window.section_of(tab) is None and self.context.services.idle and draft in window.draft_rows, timeout=WAIT)
        window.open_draft(draft)
        again = self.settles(self.taken_tab(window, 'chat'))
        self.assertEqual(again.draft.id, draft)
        self.presses(again)
        self.asked(again, 'cancel')
        self.idle(again)
        self.assertEqual(self.reached(), [FAR])

    def test_a_tab_moved_in_with_a_model_of_the_person_s_own_keeps_it_and_says_so(self):
        window, _tab = self.opens()
        project = self.put('Garden', defaults={'models': {'chat': self.model('gone')}})
        self.named(window)
        tab = window.new_chat_tab()
        self.tabs.append(tab)
        self.settles(tab)
        tab.chat_input.model_dropdown.set_selected(1)
        self.settles(tab)
        near = {'hostType': 'ollama', 'address': self.near, 'near': True, 'paid': False}
        self.assertEqual((tab.draft.own, self.chosen(tab)), ((self.host, 'zeta', near), 'zeta'))
        self.move(window, tab, project)
        name = self.engine.get_host({'id': self.host})['name']
        words = _('The project’s model {model} on {host} is gone. This tab keeps its own model.').format(model='gone', host=name)
        pump_until(lambda: self.note(tab) == words, timeout=WAIT)
        self.assertEqual(self.chosen(tab), 'zeta')
        self.host_is(window, url=FAR)
        self.settles(tab)
        self.send(tab)  # nothing of the default is in it, and the model is the person's own, chosen while its host was near
        self.assertEqual(self.asked(tab, 'yes', ('cancel', 'yes'))[1][0], CHOSE)
        self.assertEqual(self.sent(tab), [FAR])

    def test_a_model_chosen_while_near_is_asked_where_its_host_moved_as_the_draft_lay(self):
        window, _tab = self.opens()
        project = self.put('Garden', defaults={'models': {'chat': self.model()}})
        tab = self.new(window, 'chat', project)
        tab.chat_input.model_dropdown.set_selected(0)
        self.assertEqual(self.chosen(tab), 'test')
        tab.chat_input.entry.restore_draft('Words')
        tab.draft.changed()
        self.kept(tab, project, 'Words')
        draft, section = tab.draft.id, window.section_of(tab)
        section.tab_view.close_page(section.tab_view.get_page(tab))
        pump_until(lambda: window.section_of(tab) is None and self.context.services.idle and draft in window.draft_rows, timeout=WAIT)
        self.host_is(window, url=FAR)
        window.open_draft(draft)
        again = self.settles(self.taken_tab(window, 'chat'))
        self.assertEqual((again.draft.id, self.chosen(again)), (draft, 'test'))
        self.presses(again)
        name = self.engine.get_host({'id': self.host})['name']
        self.assertEqual(self.asked(again, 'cancel', ('cancel', 'yes')), (self.one(), [CHOSE, '\n'.join((
            self.line('test', name, FAR), _('In place of the same model at {address}.').format(address=self.near), AWAY))]))
        self.idle(again)
        self.assertEqual(self.reached(), [])

    def test_a_tab_moved_on_to_a_project_that_names_no_model_is_asked_by_the_first_one_s(self):
        window, _tab = self.opens()
        first = self.put('Garden', defaults={'agent': self.agent(target=self.model())})
        second = self.put('Heron', defaults={'agent': self.agent(tools=['kit_read'])})
        self.named(window)
        tab = self.new(window, 'agent', first)
        self.move(window, tab, second)
        pump_until(lambda: tab.agent_fields()['tools'] == ['kit_read'] and not tab.project.giving.taking, timeout=WAIT)
        self.assertEqual((self.chosen(tab), tab.draft.led['project'], tab.draft.led['target']['model']), ('zeta', second, 'zeta'))
        self.host_is(window, url=FAR)
        self.settles(tab)
        self.begin(tab, 'Look.', answer('Looked.'))
        self.asked(tab, 'cancel', ('cancel', 'yes'))  # the second project has no such default to change
        self.idle(tab)
        self.assertEqual((self.reached(), tab.strategy.chat_id), ([], None))

    # Each other kind.

    def test_a_decision_and_an_image_are_asked_before_they_leave(self):
        window, _tab = self.opens()
        project = self.put('Garden', defaults={'models': {'decision': self.model('blind'), 'image': self.model('painter')}})
        self.storage.db.settings.set_paid(self.host, True)
        for mode, operation in (('decision', 'decide'), ('image', 'generate_image')):
            with self.subTest(mode=mode):
                seen, call = [], getattr(OllamaProvider, operation)

                def asked_of(provider, *args, _call=call, _seen=seen, **kwargs):
                    _seen.append(provider.url)
                    return _call(provider, *args, **kwargs)
                with patch.object(OllamaProvider, operation, asked_of):
                    tab = self.new(window, mode, project)
                    if mode == 'decision':
                        tab.form.load(test_decision_view.QUESTIONS)
                    self.send(tab, 'The invoice was charged twice.')
                    self.assertEqual(self.asked(tab, 'cancel')[1][1].split('\n')[-1], PAID)
                    self.idle(tab)
                    self.assertEqual((seen, tab.strategy.chat_id, tab.draft.read()['text']), ([], None, 'The invoice was charged twice.'))
                    self.presses(tab)
                    self.asked(tab, 'yes')
                    self.sent(tab)
                    self.assertEqual(seen, [self.near])

    def test_an_agent_s_model_and_its_role_s_are_one_question_and_its_task_stays(self):
        window, _tab = self.opens()
        other = self.second_host(MARKUP)
        project = self.put('Garden', defaults={'agent': self.agent(target=self.model(), tools=['kit_read'], roles={
            'writer': {'hostId': other, 'model': 'test'}})})
        tab = self.new(window, 'agent', project)
        name = self.engine.get_host({'id': self.host})['name']
        self.host_is(window, url=FAR)
        self.host_is(window, other, url=FAR)
        self.settles(tab)
        self.begin(tab, 'Look.', answer('Looked.'))
        heading, parts = self.asked(tab, 'cancel')
        self.assertEqual((heading, parts[0], len(parts)), (ngettext('Use This Model?', 'Use These Models?', 2), FIRST, 3))
        self.assertEqual([part.split('\n')[0] for part in parts[1:]], [
            self.line('zeta', name, FAR), self.line('test', MARKUP, FAR, 'writer')])
        self.idle(tab)
        self.assertEqual((self.reached(), tab.strategy.chat_id, tab.draft.read()['text']), ([], None, 'Look.'))
        self.click(tab.run_button)
        self.asked(tab, 'from-now-on')
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual(self.reached(), [FAR])
        document = self.defaults(project)['agent']['document']
        self.assertEqual([document['target']['near'], document['roles']['writer']['near']], [False, False])
        self.assertEqual(document['tools'], ['kit_read'])

    def test_an_agent_that_is_gone_gives_the_built_in_one_with_what_differs_and_is_asked_no_more_by_it(self):
        window, _tab = self.opens()
        kept = self.engine.put_agent({'document': {'format': 1, 'name': MARKUP, 'system': 'Be brief.'}})['agent']
        project = self.put('Garden', defaults={'agent': {'agentId': kept['id'], 'preset': None, 'document': {
            'format': 1, 'name': MARKUP, 'target': self.model(), 'settings': {'limits.max_turns': 7}}}})
        self.engine.delete_agent({'id': kept['id']})
        self.host_is(window, url=FAR)
        tab = self.new(window, 'agent', project)
        self.assertIn(_('The project’s agent “{agent}” is gone. The built-in agent “{builtin}” is used.').format(
            agent=MARKUP, builtin=saved.BUILT_IN), self.note(tab))
        self.assertEqual((tab._agent, self.chosen(tab), tab.agent_fields()['settings']), (None, 'zeta', {'limits.max_turns': 7}))
        self.begin(tab, 'Look.', answer('Looked.'))
        self.asked(tab, 'yes', ('cancel', 'yes'))  # its agent is gone, so the default is set in a tab, not here
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual((self.reached(), self.note(tab)), ([FAR], ''))


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class AutocompactTests(HeldCase):
    def test_one_question_is_of_the_compact_and_of_the_message_after_it(self):
        _window, tab = self.talk()
        near, session = self.engine.get_host({'id': self.sized['hostId']})['url'], tab.session_id
        entry = {**self.sized, 'hostType': 'ollama', 'address': near, 'near': True, 'paid': False}
        self.storage.db.runs.set_session_settings(session, {project_models.PART: project_models.part('p1', entry)})
        self.storage.db.settings.set_paid(self.sized['hostId'], True)
        self.chat.side_effect = answer(SAID)
        for response in ('cancel', 'yes'):
            with self.subTest(response=response):
                asked = self.chat.call_count
                self.type(tab, 'And next?')
                self.click(tab.chat_input.send_button)
                giving = tab.project.giving
                pump_until(lambda: giving.question is not None and giving.question.get_mapped(), timeout=WAIT)
                self.assertEqual((self.chat.call_count, tab.sending is not None), (asked, True))
                question = giving.question
                question.set_close_response(response)
                question.force_close()
                if response == 'cancel':
                    pump_until(lambda: tab.sending is None, timeout=WAIT)
                    self.settled(tab)
                    self.assertEqual((self.chat.call_count, tab.chat_input.entry.read_draft(), tab.error), (asked, 'And next?', ''))
        pump_until(lambda: self.chat.call_count == asked + 2, timeout=WAIT)  # the summary, then the message
        self.settled(tab)
        self.assertIn(SAID, self.given()[0]['content'])
        self.assertEqual((self.given()[-1]['content'], giving.question, len(self.tasks(tab))), ('And next?', None, 6))
        kept = self.engine.get_session({'contextId': session})['settings'][project_models.PART]['target']
        self.assertEqual((kept['paid'], kept['yes']), (True, True))


if __name__ == '__main__':
    unittest.main()
