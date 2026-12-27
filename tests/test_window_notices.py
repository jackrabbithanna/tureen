"""The window's notifications (WP-109), from a real window of a registered application over a real engine, the host
scripted and the kit's tools registered as in test_agent_view.py: which notice is given when, what it says, that it
is withdrawn, and that its Open shows the session. The notices are taken where the window hands them to its
application (`WindowNotices.show` and `withdraw`), and in one test on to a fake notification portal on the test's
bus. The daemon's own notices are in test_daemon.py and test_notifications.py. Needs a display."""
from gettext import gettext as _
import os
import threading
import time
import uuid
from unittest.mock import patch

from gi.repository import Gio, GLib

import notify_service
import test_ui
from src import window_notices
from src.engine import messages
from src.engine import reader as rd
from src.engine import records as rec
from src.main import TureenApplication
from src.settings_registry import NOTIFY_APPROVAL, NOTIFY_REPLY_FINISHED, NOTIFY_RUN_FINISHED
from src.tools import notify
from src.window import TureenWindow
from test_agent_view import AgentCase, made
from test_chat_view import answer, calls, texts
from test_ui import pump_until

WAIT = 15
FETCH = (calls(made('kit_network', url='https://example.org/')), answer('Fetched.'))


def held(text, gate):
    """A host that answers `text` once `gate` is set: the run works until the test lets it end."""
    def chat(**kwargs):
        gate.wait(WAIT)
        yield from answer(text)(**kwargs)
    return chat


class WindowNoticeTests(AgentCase):
    def setUp(self):
        super().setUp()
        self.app = TureenApplication('0.0.0')
        # Its own name, so that the test never reaches a running Tureen.
        self.app.set_application_id('io.github.jackrabbithanna.Tureen.Test' + uuid.uuid4().hex)
        self.app.set_flags(Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.shown: list = []
        self.withdrawn: list = []
        self.active = True

    def window(self, record=True):
        window = TureenWindow(application=self.app, context=self.runtime.window_context())
        self.windows.append(window)
        window.present()
        tab = window.tab_view.get_nth_page(0).get_child()
        self.tabs.append(tab)
        test_ui.wait_for_model(tab)
        self.stack.enter_context(patch.object(window, 'is_active', lambda: self.active))
        if record:
            self.stack.enter_context(patch.object(window.notices, 'show', self.shown.append))
            self.stack.enter_context(patch.object(window.notices, 'withdraw', self.withdrawn.append))
        return window, tab

    def handled(self, window, task_id):
        """The window has read and decided on the run's latest move (heard from the daemon's notices, which may come
        late), and every read has come back."""
        def caught_up():
            row = self.runtime.engine.get_run({'taskId': task_id})
            return (row is not None and window.notices._seen.get(task_id) == row['last_sequence']
                    and window.notices.reading == 0 and self.context.services.idle)
        pump_until(caught_up, timeout=WAIT)

    def working(self, window, task_id, gate):
        """Once the window has seen the run working, `gate` lets it end: its end is then told from that start."""
        pump_until(lambda: task_id in window.notices._working, timeout=WAIT)
        gate.set()

    def set(self, key, value):
        self.storage.db.settings.set(key, value)

    def question_id(self, tab):
        task = self.runtime.engine.get_run({'taskId': self.newest(tab)})
        return f"question-{task['id']}-{task['last_sequence']}"

    def again(self, tab, task, *replies):
        """Another run in the tab, once it is the tab's newest."""
        before = self.newest(tab)
        self.begin(tab, task, *replies)
        pump_until(lambda: self.newest(tab) != before, timeout=WAIT)

    def asked(self, window, tab):
        self.reach(tab, *rec.WAITING)
        self.status(tab, 'waiting')
        self.handled(window, self.newest(tab))

    def selected(self, window):
        page = window.visible_section().tab_view.get_selected_page()
        return page.get_child() if page else None

    def test_an_approval_whose_tab_is_not_shown_is_told_opens_its_session_and_goes_once_answered(self):
        window, first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Fetch it.', *FETCH, tools=('kit_network',))
        window.select_tab(first)
        self.asked(window, tab)
        notice, = self.shown
        self.assertEqual((notice.id, notice.title, notice.body, notice.session_id, notice.button),
                         (self.question_id(tab), _('A Run Waits for an Answer'), _('Allow {0} to run?').format('Fetch'),
                          tab.strategy.chat_id, True))
        # Open, as the notice activates it: the window shows the session's tab, where its card is.
        self.assertTrue(Gio.action_name_is_valid('app.' + window_notices.notes.ACTION))
        self.assertIsNotNone(self.app.lookup_action(window_notices.notes.ACTION))
        self.assertIsInstance(window_notices.as_gio(notice), Gio.Notification)
        self.app.activate_action('open-session', GLib.Variant('s', notice.session_id))
        pump_until(lambda: self.selected(window) is tab, timeout=WAIT)
        self.assertEqual(window.section_stack.get_visible_child_name(), 'agents')
        self.press(self.question(tab).large, _('Allow Once'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.handled(window, self.newest(tab))
        self.assertEqual(self.withdrawn, [notice.id])
        self.assertEqual(len(self.shown), 1)  # a run that ended in view of a focused window is not told

    def test_an_approval_in_view_is_not_told_and_one_in_a_window_not_focused_is(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Fetch it.', *FETCH, tools=('kit_network',))
        self.asked(window, tab)
        self.assertEqual(self.shown, [])
        self.press(self.question(tab).large, _('Allow Once'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.active = False
        self.again(tab, 'Fetch it again.', *FETCH)
        self.asked(window, tab)
        notice, = self.shown
        self.assertEqual(notice.id, self.question_id(tab))
        self.assertEqual(self.withdrawn, [])

    def test_a_notice_goes_when_its_question_expires(self):
        self.set('approval.wait_seconds', 1)
        window, _first = self.window()
        self.active = False
        tab = self.conductor(window)
        self.begin(tab, 'Fetch it.', *FETCH, tools=('kit_network',))
        pump_until(lambda: len(self.shown) == 1, timeout=WAIT)
        notice = self.shown[0]
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.handled(window, self.newest(tab))
        self.assertEqual(self.withdrawn, [notice.id])

    def test_switched_off_an_approval_is_not_told(self):
        self.set(NOTIFY_APPROVAL, False)
        window, first = self.window()
        self.active = False
        tab = self.conductor(window)
        self.begin(tab, 'Fetch it.', *FETCH, tools=('kit_network',))
        self.asked(window, tab)
        self.assertEqual(self.shown, [])

    def test_closing_the_window_withdraws_its_questions(self):
        window, first = self.window()
        self.active = False
        tab = self.conductor(window)
        self.begin(tab, 'Fetch it.', *FETCH, tools=('kit_network',))
        self.asked(window, tab)
        notice, = self.shown
        window.notices.close()
        self.assertEqual(self.withdrawn, [notice.id])
        # Closed, it tells of nothing more.
        window.notices.noticed({'taskId': self.newest(tab)})
        self.assertEqual(window.notices.reading, 0)

    def test_a_run_that_worked_a_while_and_ended_while_the_window_was_not_focused_is_told(self):
        window, _first = self.window()
        tab = self.conductor(window)
        # Ended quickly, it is not told, focused or not.
        self.active = False
        self.begin(tab, 'Plan the trip.', answer('Planned.'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.handled(window, self.newest(tab))
        self.assertEqual(self.shown, [])
        with patch.object(window_notices, 'FINISHED_SECONDS', 0.0):
            gate = threading.Event()
            self.again(tab, 'Plan it again.', held('Planned again.', gate))
            self.working(window, self.newest(tab), gate)
            task = self.reach(tab, rec.COMPLETED)
            self.settled(tab)
            self.handled(window, self.newest(tab))
            notice, = self.shown
            self.assertEqual((notice.id, notice.title, notice.body, notice.session_id, notice.button),
                             (f"finished-{task['id']}", _('Agent Run Finished'), 'Plan the trip.',
                              tab.strategy.chat_id, False))
            # In a focused window it is not; nor with its switch off.
            self.active = True
            self.again(tab, 'Once more.', answer('Again.'))
            self.reach(tab, rec.COMPLETED)
            self.settled(tab)
            self.handled(window, self.newest(tab))
            self.active = False
            self.set(NOTIFY_RUN_FINISHED, False)
            self.again(tab, 'And again.', answer('Again.'))
            self.reach(tab, rec.COMPLETED)
            self.settled(tab)
            self.handled(window, self.newest(tab))
        self.assertEqual(len(self.shown), 1)

    def test_a_reply_is_told_only_with_its_switch_on(self):
        window, chat = self.window()
        self.active = False
        with patch.object(window_notices, 'FINISHED_SECONDS', 0.0):
            self.chat.side_effect = answer('First.')
            self.send(chat, 'Ask something')
            pump_until(lambda: self.tasks(chat) and self.tasks(chat)[0]['status']['state'] == rec.COMPLETED,
                       timeout=WAIT)
            first = self.tasks(chat)[0]['id']
            self.handled(window, first)
            self.assertEqual(self.shown, [])
            self.set(NOTIFY_REPLY_FINISHED, True)
            gate = threading.Event()
            self.chat.side_effect = held('Second.', gate)
            # The tab is ready for another once its first reply has come in and its send button works again.
            pump_until(lambda: chat.sending is None and chat.request is None and chat.state not in (rd.NEW, rd.WORKING)
                       and self.context.services.idle, timeout=WAIT)
            self.send(chat, 'Ask again')
            pump_until(lambda: len(self.tasks(chat)) == 2, timeout=WAIT)
            self.working(window, next(task['id'] for task in self.tasks(chat) if task['id'] != first), gate)
            pump_until(lambda: len(self.tasks(chat)) == 2
                       and all(task['status']['state'] == rec.COMPLETED for task in self.tasks(chat)), timeout=WAIT)
            self.handled(window, next(task['id'] for task in self.tasks(chat) if task['id'] != first))
        notice, = self.shown
        self.assertEqual((notice.title, notice.session_id), (_('Reply Finished'), chat.strategy.chat_id))

    def messages(self, window):
        """The window's notices kept in `self.shown` as sent: the application of these tests may have no bus."""
        self.stack.enter_context(patch.object(window.notices, 'show', lambda notice: self.shown.append(notice) or True))

    def given(self, tab):
        """What the agent of the tab's newest run was told of its message."""
        return self.chat.call_args.kwargs['messages'][-1]['content']

    def test_a_message_of_an_agent_whose_tab_is_not_shown_is_sent_opens_its_session_and_stays(self):
        window, first = self.window()
        self.messages(window)
        tab = self.conductor(window)
        gate = threading.Event()

        def later(**kwargs):
            gate.wait(WAIT)
            yield from calls(made('notify', title='Tests', message='The tests pass.'))(**kwargs)
        self.begin(tab, 'Run the tests.', later, answer('Carried on.'), tools=('notify',))
        window.select_tab(first)
        with patch.object(window_notices, 'FINISHED_SECONDS', 0.0):
            self.newest(tab)
            self.active = False  # the run's end is told of too
            self.working(window, self.newest(tab), gate)
            task = self.reach(tab, rec.COMPLETED)
            self.settled(tab)
            self.handled(window, self.newest(tab))
        message, finished = self.shown
        self.assertEqual((message.id, message.title, message.body, message.session_id, message.button),
                         (f"message-{task['id']}-1", _('{agent}: {title}').format(agent='Run the tests.', title='Tests'),
                          'The tests pass.', tab.strategy.chat_id, True))
        self.assertEqual((finished.id, self.withdrawn), (f"finished-{task['id']}", []))
        self.assertEqual(self.given(tab), notify.WAS_SENT)
        # Open, as the notice activates it, shows the session, whose card says what the notification said.
        self.assertIsInstance(window_notices.as_gio(message), Gio.Notification)
        self.app.activate_action('open-session', GLib.Variant('s', message.session_id))
        pump_until(lambda: self.selected(window) is tab, timeout=WAIT)
        card = self.card(tab, 'notify')
        pump_until(lambda: {'Tests', 'The tests pass.', notify.WAS_SENT} <= set(texts(card)), timeout=WAIT)
        window.notices.close()
        self.assertEqual(self.withdrawn, [])

    def test_a_message_of_the_session_in_view_is_not_sent_and_the_agent_is_told_so(self):
        window, _first = self.window()
        self.messages(window)
        tab = self.conductor(window)
        self.begin(tab, 'Run the tests.', calls(made('notify', message='The tests pass.')), answer('Carried on.'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual((self.shown, self.given(tab)), ([], notify.IN_VIEW))
        # The same session, the window not focused: sent.
        self.active = False
        self.again(tab, 'Once more.', calls(made('notify', message='They pass again.')), answer('Carried on.'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        notice, = self.shown
        self.assertEqual((notice.body, self.given(tab)), ('They pass again.', notify.WAS_SENT))

    def test_a_window_that_can_send_none_or_listens_no_more_says_so_at_once(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.active = False
        said = []
        for number in range(2):  # no application to send it through; then its notices closed, as a quick ask alone has none
            started = time.monotonic()
            with patch.object(window.notices, 'show', lambda notice: False):
                run = self.begin if not number else self.again
                run(tab, f'Run {number}.', calls(made('notify', message='The tests pass.')), answer('Carried on.'))
                self.reach(tab, rec.COMPLETED)
                self.settled(tab)
            said.append((self.given(tab), time.monotonic() - started < messages.TELL_SECONDS))
            window.notices.close()
        self.assertEqual(said, [(notify.NO_SERVICE, True)] * 2)  # and this engine has no daemon to send it

    def test_the_applications_notice_reaches_the_portal_and_its_open_shows_the_session(self):
        address = os.environ.get('DBUS_SESSION_BUS_ADDRESS', '')
        if not address or self.app.get_dbus_connection() is None:
            self.skipTest('no session bus of the test runner')
        if not (os.path.exists('/.flatpak-info') or os.environ.get('GIO_USE_PORTALS') == '1'):
            self.skipTest('GLib sends to the portal only in a sandbox')
        # The runner's own bus (dbus-run-session), never the desktop's.
        self.assertNotIn(os.path.join(os.environ.get('XDG_RUNTIME_DIR') or '/run/user', 'bus'), address)
        self.assertFalse(address.startswith('unix:path=/run/user'), address)
        fake = notify_service.FakeServices(address, portal=True, app_id=self.app.get_application_id())
        fake.start()
        self.addCleanup(fake.stop)
        window, first = self.window(record=False)
        tab = self.conductor(window)
        self.active = False
        self.begin(tab, 'Fetch it.', *FETCH, tools=('kit_network',))
        window.select_tab(first)
        self.asked(window, tab)
        pump_until(lambda: fake.named('portal', 'AddNotification'), timeout=WAIT)
        (identifier, given), = fake.named('portal', 'AddNotification')
        self.assertEqual(identifier, self.question_id(tab))
        self.assertEqual((given['title'], given['body'], given['default-action'], given['default-action-target']),
                         (_('A Run Waits for an Answer'), _('Allow {0} to run?').format('Fetch'), 'app.open-session',
                          tab.strategy.chat_id))
        self.assertEqual([(button['label'], button['action'], button['target']) for button in given['buttons']],
                         [(_('Open'), 'app.open-session', tab.strategy.chat_id)])
        action = given['default-action'].removeprefix('app.')
        self.app.activate_action(action, GLib.Variant('s', given['default-action-target']))
        pump_until(lambda: self.selected(window) is tab, timeout=WAIT)
        self.press(self.question(tab).large, _('Allow Once'))
        pump_until(lambda: fake.named('portal', 'RemoveNotification'), timeout=WAIT)
        self.assertEqual(fake.named('portal', 'RemoveNotification'), [(identifier,)])
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
