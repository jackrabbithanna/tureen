"""Rejoining a run on opening (WP-207): for each kind of tab, a run started in it, the window quit with "Quit" while
the run works, and the application started again on the same daemon, its window showing the run still going, caught
up from its events, and then its end, nothing twice. A window that opens shows one new chat and no other tab, so the
session is opened by its id (`open_session`), as its row in the sidebar or a link opens it. Then a run that finished
while no window was open, shown finished once, and a question that waits, shown as a question and answered in the
window opened after.

The daemon is `daemon_child.py --app` as `test_window_daemon` starts it (its folders, its helpers, its module's
set up and tear down), with decisions and images scripted (`--models`) and the kit's tools (`--kit`). The model
`test` says `Partial` and waits at the gate (`open` in the data folder) before it says ` answer`; with `chat.json` in
the data folder it takes tools, and its replies are those scripted there, then the one that waits. A decision and an
image wait at the gate too while the data folder holds `models-gate`. Needs a display."""
import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from gi.repository import Gdk

import notify_service
from src.engine import reader as rd
from src.providers import OllamaProvider
from src.engine import records as rec
from src.widgets import timeline as tl
from test_chat_view import done, piece
from test_daemon import gone
from test_decision_view import QUESTIONS
from test_image_view import IMAGING
from test_ui import pump_until, wait_for_model
from test_window_daemon import WAIT, DaemonCase, said, setUpModule, tearDownModule, texts  # noqa: F401

# The daemon ends itself after this long whatever happens.
LIFE = 150
# What makes a decision and an image wait at the gate (`daemon_child.MODELS_GATE`).
MODELS_GATE = 'models-gate'


def shown(tab) -> str:
    """What the tab shows: the texts of its widgets on screen."""
    return ' '.join(text for _kind, text in seen(tab))


def seen(widget) -> list:
    """Each text a widget on screen shows, and the widget's type: those not mapped (hidden, or kept spare by a
    list) are not seen."""
    if not widget.get_mapped():
        return []
    # A label's label and its text are one text.
    found = [(type(widget).__name__, text) for text in dict.fromkeys(own_texts(widget))]
    child = widget.get_first_child()
    while child is not None:
        found += seen(child)
        child = child.get_next_sibling()
    return found


def own_texts(widget) -> list:
    """The texts of `widget` itself, not of those inside it (`texts`, one level)."""
    child, said = widget.get_first_child(), texts(widget)
    while child is not None:
        for text in texts(child):
            said.remove(text)
        child = child.get_next_sibling()
    return said


class RejoinCase(DaemonCase):
    """The daemon of these tests, and the story every kind of tab is told."""
    extra: tuple = ()

    def command(self, *extra):
        return super().command('--models', '--kit', '--life', str(LIFE), *self.extra, *extra)

    # The story, the same for every kind.

    def gate(self):
        Path(self.data, 'open').touch()

    def script(self, *replies):
        """The model takes tools, and gives `replies` (each a list of the host's chunks), then the one that waits."""
        os.makedirs(self.data, 0o700, exist_ok=True)
        Path(self.data, 'chat.json').write_text(json.dumps(list(replies)))

    def quit_waiting(self, window):
        """Quit while a tab shows a run waiting for an answer: the window says so, and is answered Quit."""
        presented = []
        with patch('src.window_link.Adw.AlertDialog.present', lambda dialog, parent: presented.append(dialog)):
            window.request_shutdown()
            pump_until(lambda: presented, timeout=WAIT)
        dialog, = presented
        self.assertEqual(dialog.get_heading(), 'Quit While Runs Wait for an Answer?')
        dialog.emit('response', 'quit')
        pump_until(lambda: window._allow_close, timeout=WAIT)

    def reopened(self, session):
        """The application started again: its window, and the tab of `session` opened in it."""
        window = self.window(self.start())
        self.assertEqual([tab.strategy.chat_id for tab in window.tabs()], [None])  # one new chat, nothing reopened
        window.open_session(session)
        pump_until(lambda: any(getattr(tab.strategy, 'chat_id', None) == session for tab in window.tabs()),
                   timeout=WAIT)
        return window, next(tab for tab in window.tabs() if getattr(tab.strategy, 'chat_id', None) == session)

    def story(self, start, working, ended, said_before, said_after, while_closed=None, said_again=None):
        """A run started in a tab (`start(window)`, its tab once it shows the run working), the window quit with
        Quit, `while_closed()` done, and the session opened in the window started again on the same daemon:
        `working(tab)` and what it said so far, as `said_before(tab)` asserts (or `said_again`, when it said more
        while the window was closed), then once the gate opens `ended(tab)` and `said_after(tab)`."""
        window = self.window(self.start())
        pid = self.daemon_pid(window)
        tab = start(window)
        session = tab.strategy.chat_id
        task_id, = window.working_runs()
        said_before(tab)
        self.quit_with(window, 'quit')
        self.assertTrue(window.context.closed)
        if while_closed is not None:
            while_closed()
        again, tab = self.reopened(session)
        self.assertEqual(self.daemon_pid(again), pid)
        engine = again.context.engine
        self.assertEqual(engine.get_task({'id': task_id, 'historyLength': 0})['status']['state'], rec.WORKING)
        pump_until(lambda: working(tab) and again.working_runs() == [task_id], timeout=WAIT)
        (said_again or said_before)(tab)
        self.gate()
        pump_until(lambda: ended(tab) and not again.working_runs(), timeout=WAIT)
        said_after(tab)
        self.assertEqual(engine.get_task({'id': task_id, 'historyLength': 0})['status']['state'], rec.COMPLETED)
        self.assertEqual([run['id'] for run in engine.read_session({'contextId': session})['runs']], [task_id])
        self.quit_now(again)

    def counted(self, tab, words, count):
        """`words` shown `count` times in the tab."""
        try:
            pump_until(lambda: shown(tab).count(words) == count, timeout=WAIT)
        except AssertionError:
            self.fail(f'{words!r} not shown {count} times: {[found for found in seen(tab) if words in found[1]]}')

    def until(self, predicate, describe):
        """`predicate` holds within the wait; if it does not, the failure says `describe()`."""
        try:
            pump_until(predicate, timeout=WAIT)
        except AssertionError:
            self.fail(f'Not so: {describe()}')

    def sensitive(self, button, notice):
        """`button` can be pressed; if it cannot, what `notice` says why."""
        try:
            pump_until(button.get_sensitive, timeout=WAIT)
        except AssertionError:
            self.fail(f'{button.get_label()} cannot be pressed: {notice.get_text()!r}')

    def opened(self, tab):
        """An agent's tab, its model and tools read."""
        pump_until(lambda: tab.picker.input.get_selected_model() == 'test' and not tab.picker.input._models_loading
                   and not tab.picker.input.capabilities_loading and not tab.loading and not tab.tools_unread(),
                   timeout=WAIT)
        return tab

    def conductor(self, window):
        """A new agent tab with no folder and its file tools off, as a Conductor's ran (WP-268)."""
        tab = self.opened(window.new_agent_tab())
        tab.switches.files_switch.set_active(False)
        pump_until(lambda: tab.folder_chosen(), timeout=WAIT)
        return tab


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK smoke tests require a display')
class RejoinTests(RejoinCase):
    # Chat.

    def start_chat(self, window):
        tab = window.tabs()[0]
        wait_for_model(tab)
        tab.chat_input.entry.restore_draft('Question')
        tab.send()
        pump_until(lambda: tab.state == rd.WORKING and 'Partial' in shown(tab), timeout=WAIT)
        return tab

    @staticmethod
    def chat_working(tab):
        button = tab.chat_input.send_button
        return (tab.state == rd.WORKING and button.get_tooltip_text() == 'Stop response' and button.get_sensitive()
                and button.get_mapped())

    @staticmethod
    def chat_ended(tab):
        button = tab.chat_input.send_button
        return (tab.state == rd.FINISHED_STATE and button.get_tooltip_text() == 'Send Message'
                and tab.chat_input.entry.get_sensitive())

    def chat_said(self, tab, words):
        reader = tab.timeline.session.runs[tab.task_id]
        pump_until(lambda: said(reader) == words, timeout=WAIT)
        self.counted(tab, words, 1)

    def test_a_chat(self):
        # The model says more while no window is open: shown with what it said before, once, in order.
        os.makedirs(self.data, 0o700, exist_ok=True)
        Path(self.data, 'halfway').touch()

        def while_closed():
            Path(self.data, 'go-on').touch()
            pump_until(Path(self.data, 'said-meanwhile').exists, timeout=WAIT)
        self.story(self.start_chat, self.chat_working, self.chat_ended,
                   lambda tab: (self.chat_said(tab, 'Partial'), self.counted(tab, 'Partial', 1)),
                   lambda tab: (self.chat_said(tab, 'Partial meanwhile answer'), self.counted(tab, 'Partial', 1)),
                   while_closed,
                   lambda tab: (self.chat_said(tab, 'Partial meanwhile'), self.counted(tab, 'Partial', 1)))

    # A comparison, of two columns.

    def start_comparison(self, window):
        # Each column a model of its own: the model `test` of a second host.
        window.context.engine.add_host({'name': 'Second', 'url': 'http://second:11434', 'provider': 'ollama'})
        pump_until(lambda: len(window.context.directory.hosts) == 2, timeout=WAIT)
        tab = window.new_comparison_tab()
        pump_until(lambda: len(tab.targets) == 2 and len(tab.targets[1].panel.host_list) == 2, timeout=WAIT)
        tab.targets[1].panel.host_dropdown.set_selected(
            [host['name'] for host in tab.targets[1].panel.host_list].index('Second'))
        pump_until(lambda: all(target.input.get_selected_model() == 'test' and not target.input.capabilities_loading
                               for target in tab.targets), timeout=WAIT)
        tab.chat_input.entry.restore_draft('Compare this')
        pump_until(tab.chat_input.send_button.get_sensitive, timeout=WAIT)
        tab.chat_input.send_button.emit('clicked')
        self.until(lambda: self.columns(tab) == ['Partial', 'Partial'],
                   lambda: (self.columns(tab), tab.request, tab.error))
        return tab

    @staticmethod
    def columns(tab):
        return [view[1].full_text for view in tab.results.values()]

    @staticmethod
    def comparison_working(tab):
        button = tab.chat_input.send_button
        return (tab.request is not None and button.get_tooltip_text() == 'Stop All' and button.get_sensitive()
                and button.get_mapped())

    @staticmethod
    def comparison_ended(tab):
        return tab.request is None and tab.again_button.get_visible()

    def test_a_comparison(self):
        self.story(self.start_comparison, self.comparison_working, self.comparison_ended,
                   lambda tab: self.until(lambda: self.columns(tab) == ['Partial', 'Partial'],
                                          lambda: self.columns(tab)),
                   lambda tab: self.until(lambda: self.columns(tab) == ['Partial answer', 'Partial answer'],
                                          lambda: self.columns(tab)))

    # A conversation of two models, one round.

    def start_conversation(self, window):
        tab = window.new_model_conversation_tab()
        pump_until(lambda: all(target.input.get_selected_model() == 'test' and not target.input.capabilities_loading
                               for target in tab.targets), timeout=WAIT)
        tab.chat_input.entry.restore_draft('Discuss the plan')
        tab.rounds.set_value(1)
        pump_until(tab.chat_input.send_button.get_sensitive, timeout=WAIT)
        tab.chat_input.send_button.emit('clicked')
        pump_until(lambda: tab.run is not None and tab.run['status'] == 'running' and 'Partial' in shown(tab),
                   timeout=WAIT)
        return tab

    @staticmethod
    def conversation_working(tab):
        return (tab.run is not None and tab.run['status'] == 'running' and tab.stop_button.get_visible()
                and tab.stop_button.get_sensitive())

    @staticmethod
    def conversation_ended(tab):
        return tab.run is not None and tab.run['status'] == 'complete' and tab.again_button.get_visible()

    def test_a_model_conversation(self):
        # Each of the two turns says `Partial answer`; the first waits at the gate.
        self.story(self.start_conversation, self.conversation_working, self.conversation_ended,
                   lambda tab: self.counted(tab, 'Partial', 1),
                   lambda tab: (self.counted(tab, 'Partial answer', 2), self.counted(tab, 'Partial', 2)))

    # A decision.

    def start_decision(self, window):
        Path(self.data, MODELS_GATE).touch()
        tab = window.new_decision_tab()
        pump_until(lambda: tab.picker.input.get_selected_model() is not None and not tab.loading, timeout=WAIT)
        tab.picker.input.select_model('blind')
        tab.form.load(QUESTIONS)
        tab.chat_input.entry.restore_draft('The invoice was charged twice.')
        self.sensitive(tab.run_button, tab.notice)
        tab.run_button.emit('clicked')
        pump_until(lambda: tab.request is not None and tab.request.task_id is not None and len(tab.runs) == 1,
                   timeout=WAIT)
        return tab

    @staticmethod
    def decision_working(tab):
        return (tab.request is not None and tab.run_button.get_label() == 'Stop' and tab.run_button.get_sensitive()
                and len(tab.runs) == 1 and next(iter(tab.runs.values())).spinner.get_visible())

    @staticmethod
    def decision_ended(tab):
        return (tab.request is None and tab.run_button.get_label() == 'Run' and len(tab.runs) == 1
                and not next(iter(tab.runs.values())).spinner.get_visible())

    def test_a_decision(self):
        def before(tab):
            self.assertEqual([len(view.answers()) for view in tab.runs.values()], [0])

        def after(tab):
            task_id, = tab.runs
            self.assertEqual(tab.run_record(task_id)['status'], 'done')
            self.until(lambda: [answer.type for answer in tab.runs[task_id].answers()] == ['noul', 'choice', 'score'],
                       lambda: [answer.type for answer in tab.runs[task_id].answers()])
        self.story(self.start_decision, self.decision_working, self.decision_ended, before, after)

    # An image.

    def start_image(self, window):
        # The window asks its own provider's class whether the host makes images, as the daemon's says it does.
        self.addCleanup(patch.stopall)
        patch.object(OllamaProvider, 'capabilities', IMAGING).start()
        Path(self.data, MODELS_GATE).touch()
        tab = window.new_image_tab()
        pump_until(lambda: tab.picker.input.get_selected_model() == 'painter' and not tab.loading, timeout=WAIT)
        tab.chat_input.entry.restore_draft('A lighthouse at dusk')
        self.sensitive(tab.run_button, tab.notice)
        tab.run_button.emit('clicked')
        pump_until(lambda: tab.request is not None and tab.request.task_id is not None and len(tab.runs) == 1,
                   timeout=WAIT)
        return tab

    @staticmethod
    def image_working(tab):
        return (tab.request is not None and tab.run_button.get_label() == 'Stop' and tab.run_button.get_sensitive()
                and [view.run['status'] for view in tab.runs.values()] == ['running']
                and next(iter(tab.runs.values())).spinner.get_visible())

    @staticmethod
    def image_ended(tab):
        return (tab.request is None and tab.run_button.get_label() == 'Generate'
                and [view.run['status'] for view in tab.runs.values()] == ['done'])

    def test_an_image(self):
        def before(tab):
            self.assertEqual([len(view.cards) for view in tab.runs.values()], [0])

        def after(tab):
            self.assertEqual([len(view.cards) for view in tab.runs.values()], [1])
            self.assertFalse(next(iter(tab.runs.values())).spinner.get_visible())
        self.story(self.start_image, self.image_working, self.image_ended, before, after)

    # Agents: a Conductor, and a New Agent working in a folder granted to it.

    def run_agent(self, tab, task):
        tab.chat_input.entry.restore_draft(task)
        tab.draft.changed()
        pump_until(lambda: tab.run_button.get_mapped() and tab.run_button.get_sensitive(), timeout=WAIT)
        tab.run_button.emit('clicked')
        self.until(lambda: tab._newest() is not None and tab._status(tab._newest()) == 'running'
                   and 'Partial' in shown(tab), lambda: self.agent_state(tab))
        return tab

    def agent_state(self, tab):
        """What an agent's tab and its daemon say of a run, for a failure's words."""
        reader = tab._newest()
        try:
            logged = Path(self.data, 'daemon.log').read_text(errors='replace')[-3000:]
        except OSError as error:
            logged = str(error)
        return {'status': reader and tab._status(reader), 'error': tab.error, 'sending': tab.sending is not None,
                'folder': tab._folder, 'shown': shown(tab)[-1500:], 'log': logged}

    def start_conductor(self, window):
        return self.run_agent(self.conductor(window), 'Do it.')

    def new_agent(self, window):
        work = os.path.join(self.base, 'work')
        os.makedirs(work, exist_ok=True)
        window.context.engine.add_folder({'path': work, 'trust': 'ask'})
        tab = self.opened(window.new_agent_tab())
        pump_until(lambda: tab.folders.loaded and tab.folders.working_choice.get_model().get_n_items() == 2,
                   timeout=WAIT)
        tab.folders.working_choice.set_selected(1)
        pump_until(lambda: tab.folder_chosen(), timeout=WAIT)
        return tab

    def start_new_agent(self, window):
        return self.run_agent(self.new_agent(window), 'Tidy the notes.')

    @staticmethod
    def agent_working(tab):
        return (tab._newest() is not None and tab._status(tab._newest()) == 'running'
                and tab.stop_button.get_visible() and tab.stop_button.get_sensitive())

    @staticmethod
    def agent_ended(tab):
        return (tab._newest() is not None and tab._status(tab._newest()) == 'complete'
                and not tab.stop_button.get_visible() and tab.chat_input.entry.get_sensitive())

    def agent_said(self, words):
        return lambda tab: (self.counted(tab, words, 1), self.counted(tab, 'Partial', 1))

    def test_a_conductor(self):
        self.script()
        self.story(self.start_conductor, self.agent_working, self.agent_ended, self.agent_said('Partial'),
                   self.agent_said('Partial answer'))

    def test_a_new_agent(self):
        self.script()
        self.story(self.start_new_agent, self.agent_working, self.agent_ended, self.agent_said('Partial'),
                   self.agent_said('Partial answer'))

    # A run that finished while no window was open.

    def finished_while_closed(self, start, ended, said_after):
        window = self.window(self.start())
        pid = self.daemon_pid(window)
        tab = start(window)
        session = tab.strategy.chat_id
        task_id, = window.working_runs()
        self.quit_with(window, 'quit')
        # The run ends with no window, and the daemon with it.
        self.gate()
        pump_until(lambda: gone(pid), timeout=WAIT)
        again, tab = self.reopened(session)
        self.assertNotEqual(self.daemon_pid(again), pid)
        pump_until(lambda: ended(tab), timeout=WAIT)
        said_after(tab)
        self.assertEqual(again.working_runs(), [])
        engine = again.context.engine
        self.assertEqual([(run['id'], run['state']) for run in engine.read_session({'contextId': session})['runs']],
                         [(task_id, rec.COMPLETED)])
        self.quit_now(again)

    def test_a_chat_that_finished_while_no_window_was_open(self):
        self.finished_while_closed(self.start_chat, self.chat_ended,
                                   lambda tab: (self.chat_said(tab, 'Partial answer'),
                                                self.counted(tab, 'Partial', 1)))

    def test_a_new_agent_run_that_finished_while_no_window_was_open(self):
        self.script()
        self.finished_while_closed(self.start_new_agent, self.agent_ended, self.agent_said('Partial answer'))


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK smoke tests require a display')
class WaitingTests(RejoinCase):
    """A question that waits outlives the window only where it can be told of (PM7): the daemon's notices go to a
    fake portal on a bus of the test's own (`notify_service`)."""

    def setUp(self):
        if not notify_service.available():
            self.skipTest('dbus-daemon is not installed')
        super().setUp()
        self.bus = notify_service.PrivateBus().start()
        self.addCleanup(self.bus.stop)
        self.notices = notify_service.FakeServices(self.bus.address, portal=True).start()
        self.addCleanup(self.notices.stop)
        self.extra = ('--bus', self.bus.address)

    def question(self, tab):
        """The open question's card, drawn."""
        def found():
            return next((row for row in tab.timeline.store if row.kind == tl.INTERRUPT
                         and row.fields.get('state') == rd.OPEN and not tab.rows.hidden(row)), None)
        pump_until(lambda: found() is not None, timeout=WAIT)
        row = found()
        tab.timeline.show_row(row.id)
        pump_until(lambda: tab.timeline.row_widget(row.id) is not None, timeout=WAIT)
        return tab.timeline.row_widget(row.id).large

    def test_a_question_that_waits_is_shown_and_answered_in_the_window_opened_after(self):
        call = {'function': {'name': 'kit_network', 'arguments': {'url': 'https://example.org/'}}}
        self.script([{'message': {'content': '', 'tool_calls': [call]}, 'done': False}, done()],
                    [piece('Fetched.'), done()])
        window = self.window(self.start())
        pid = self.daemon_pid(window)
        tab = self.conductor(window)
        switch = tab.switches.switches['kit_network']
        pump_until(lambda: switch.get_sensitive() and tab.tools_list.get_sensitive(), timeout=WAIT)
        switch.set_active(True)
        tab.chat_input.entry.restore_draft('Fetch it.')
        tab.draft.changed()
        pump_until(lambda: tab.run_button.get_mapped() and tab.run_button.get_sensitive(), timeout=WAIT)
        tab.run_button.emit('clicked')
        pump_until(lambda: tab._newest() is not None and tab._status(tab._newest()) == 'waiting', timeout=WAIT)
        self.question(tab)
        session, task_id = tab.strategy.chat_id, tab._newest().task_id
        self.assertEqual(window.waiting_runs(), [task_id])
        self.quit_waiting(window)
        # Nobody attached may answer: the daemon tells of the question, and keeps it open.
        self.notices.wait_for(lambda calls: self.notices.named('portal', 'AddNotification'), WAIT)
        again, tab = self.reopened(session)
        self.assertEqual(self.daemon_pid(again), pid)
        engine = again.context.engine
        self.assertIn(engine.get_task({'id': task_id, 'historyLength': 0})['status']['state'], rec.WAITING)
        pump_until(lambda: tab._newest() is not None and tab._status(tab._newest()) == 'waiting', timeout=WAIT)
        self.assertEqual(again.waiting_runs(), [task_id])
        asked = self.question(tab)
        self.assertEqual(asked.title.get_text(), 'Fetch')
        pump_until(lambda: 'Allow Once' in [button.get_label() for button in asked.buttons]
                   and all(button.get_sensitive() for button in asked.buttons), timeout=WAIT)
        next(button for button in asked.buttons if button.get_label() == 'Allow Once').emit('clicked')
        pump_until(lambda: tab._status(tab._newest()) == 'complete' and 'Fetched.' in shown(tab), timeout=WAIT)
        self.assertEqual(shown(tab).count('Fetched.'), 1)
        self.assertEqual(engine.get_task({'id': task_id, 'historyLength': 0})['status']['state'], rec.COMPLETED)
        self.quit_now(again)
