"""Quick ask's key through the desktop's Global Shortcuts portal (step 8, WP-211), against a fake portal on a private
bus of the test's own (`notify_service`): whether it is offered, the host registry told first natively and not in the
Flatpak, a bind that is given, cancelled, refused or unanswered, one session a connection, the key's `Activated` with
its token, and closing. The real portal is never called: the client is always given the private bus's address.
Needs no display; a bus is started only where `dbus-daemon` is installed, else these skip."""
import os
import tempfile
import time
import unittest
from unittest.mock import patch

from gi.repository import GLib

import notify_service
from notify_service import CANCELLED, NEVER, TRIGGER
from src import flatpak
from src import global_shortcut as gs

WAIT = 10.0


def pump_until(predicate, seconds=WAIT):
    """Run the main loop's default context until `predicate()` holds; AssertionError after `seconds`."""
    context, end = GLib.MainContext.default(), time.monotonic() + seconds
    while not predicate():
        if time.monotonic() > end:
            raise AssertionError('Timed out waiting for the bus')
        while context.pending():
            context.iteration(False)
        time.sleep(0.005)


def pump_for(seconds):
    context, end = GLib.MainContext.default(), time.monotonic() + seconds
    while time.monotonic() < end:
        while context.pending():
            context.iteration(False)
        time.sleep(0.005)


@unittest.skipUnless(notify_service.available(), 'dbus-daemon is not installed')
class GlobalShortcutTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        # Native unless a test says otherwise: the tests run in the Flatpak's build folder, which has the file.
        self.native()
        self.activated: list = []

    def native(self, flatpak_file=False):
        path = os.path.join(self.temp.name, 'flatpak-info')
        if flatpak_file:
            with open(path, 'w', encoding='utf-8') as file:
                file.write('[Application]\nname=io.github.jackrabbithanna.Tureen\n')
        patcher = patch.object(flatpak, 'FLATPAK_INFO', path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def bus(self, **wanted):
        """The private bus, never the session's, and the fake portal on it, served as `wanted` says."""
        bus = notify_service.PrivateBus().start()
        self.addCleanup(bus.stop)
        self.assertTrue(bus.address)
        self.assertNotEqual(bus.address, os.environ.get('DBUS_SESSION_BUS_ADDRESS'))
        self.fake = notify_service.FakeServices(bus.address, **wanted).start() if wanted else None
        if self.fake is not None:
            self.addCleanup(self.fake.stop)
        return bus

    def client(self, bus, **options):
        made = gs.GlobalShortcut(bus.address, activated=self.activated.append, **options)
        self.addCleanup(made.close)
        return made

    def available(self, client):
        found: list = []
        client.available(found.append)
        pump_until(lambda: found)
        return found[0]

    def bind(self, client):
        found: list = []
        client.bind(lambda state, words: found.append((state, words)))
        pump_until(lambda: found)
        self.assertEqual(len(found), 1)
        return found[0]

    def mine(self, client):
        """The calls this client's connection made to the fake, in order, as (service, method)."""
        name = client._bus.get_unique_name()
        return [(service, method) for (service, method, _arguments), caller
                in zip(self.fake.calls, self.fake.callers) if caller == name]

    def named(self, method):
        return [arguments for service, name, arguments in self.fake.calls if name == method and service != 'dialog']

    def test_the_connection_is_the_module_s_own_to_the_address_given(self):
        bus = self.bus(shortcuts=True)
        client = self.client(bus)
        self.assertTrue(self.available(client))
        self.assertEqual(self.bind(client), (gs.BOUND, TRIGGER))
        # Every call the fake saw came from the client's own connection to the private bus.
        self.assertEqual(set(self.fake.callers), {client._bus.get_unique_name()})
        self.assertNotEqual(client._bus.get_unique_name(), None)

    def test_with_no_portal_it_is_not_offered_and_nothing_is_started(self):
        # A bus that would start the portal by its name, by a program that leaves a mark: nothing asks it to.
        services = os.path.join(self.temp.name, 'services')
        os.makedirs(services)
        marker = os.path.join(self.temp.name, 'started')
        with open(os.path.join(services, 'portal.service'), 'w', encoding='utf-8') as file:
            file.write(f'[D-BUS Service]\nName={notify_service.PORTAL_NAME}\nExec=/usr/bin/touch {marker}\n')
        environment = {'HOME': self.temp.name, 'XDG_DATA_HOME': self.temp.name, 'PATH': '/usr/bin:/bin'}
        bus = notify_service.PrivateBus(services=services, environment=environment).start()
        self.addCleanup(bus.stop)
        self.assertNotEqual(bus.address, os.environ.get('DBUS_SESSION_BUS_ADDRESS'))
        client = self.client(bus)
        self.assertFalse(self.available(client))
        state, words = self.bind(client)
        self.assertEqual((state, words), (gs.FAILED, 'The desktop offers no global shortcuts.'))
        pump_for(0.3)
        self.assertFalse(os.path.exists(marker))
        # With no bus at all, the same.
        self.assertFalse(self.available(gs.GlobalShortcut('')))

    def test_a_portal_without_global_shortcuts_is_not_offered(self):
        bus = self.bus(portal=True)
        self.assertFalse(self.available(self.client(bus)))

    def test_natively_the_host_registry_is_told_first(self):
        bus = self.bus(shortcuts=True)
        client = self.client(bus)
        self.assertTrue(self.available(client))
        self.assertEqual(self.bind(client), (gs.BOUND, TRIGGER))
        self.assertEqual(self.mine(client), [('registry', 'Register'), ('shortcuts', 'CreateSession'),
                                             ('shortcuts', 'BindShortcuts'), ('dialog', 'BindShortcuts')])
        self.assertEqual(self.named('Register'), [(flatpak.APP_ID, {})])

    def test_in_the_flatpak_nothing_is_registered(self):
        self.native(flatpak_file=True)
        self.assertTrue(flatpak.in_flatpak())
        bus = self.bus(shortcuts=True)
        client = self.client(bus)
        self.assertEqual(self.bind(client), (gs.BOUND, TRIGGER))
        self.assertEqual(self.mine(client), [('shortcuts', 'CreateSession'), ('shortcuts', 'BindShortcuts'),
                                             ('dialog', 'BindShortcuts')])

    def test_a_registration_refused_is_logged_and_the_rest_is_tried(self):
        bus = self.bus(shortcuts=True, registry_refuses=True)
        client = self.client(bus)
        with self.assertLogs('src.global_shortcut', 'WARNING') as said:
            self.assertEqual(self.bind(client), (gs.BOUND, TRIGGER))
        self.assertIn('Registration refused', '\n'.join(said.output))

    def test_bound_with_the_desktop_s_words_once_and_a_second_bind_makes_no_second_session(self):
        bus = self.bus(shortcuts=True)
        client = self.client(bus)
        self.assertEqual(self.bind(client), (gs.BOUND, TRIGGER))
        self.assertEqual(client.trigger, TRIGGER)
        shortcut, = self.named('BindShortcuts')[0][1]
        self.assertEqual(shortcut[0], 'quick-ask')
        self.assertEqual(shortcut[1], {'description': 'Open quick ask', 'preferred_trigger': 'CTRL+ALT+q'})
        self.assertEqual(self.named('BindShortcuts')[0][2], '')  # no parent window
        self.assertEqual(self.bind(client), (gs.BOUND, TRIGGER))
        pump_for(0.2)
        self.assertEqual(len(self.named('CreateSession')), 1)
        self.assertEqual(len(self.named('BindShortcuts')), 1)
        self.assertEqual(len(self.fake.named('dialog', 'BindShortcuts')), 1)

    def test_two_binds_at_once_are_answered_by_one(self):
        bus = self.bus(shortcuts=True)
        client = self.client(bus)
        found: list = []
        client.bind(lambda *answer: found.append(answer))
        client.bind(lambda *answer: found.append(answer))
        pump_until(lambda: len(found) == 2)
        self.assertEqual(found, [(gs.BOUND, TRIGGER)] * 2)
        self.assertEqual((len(self.named('CreateSession')), len(self.named('BindShortcuts'))), (1, 1))

    def test_a_shortcut_the_desktop_remembers_is_bound_at_once_with_no_dialog(self):
        bus = self.bus(shortcuts=True, remembered=('quick-ask',))
        client = self.client(bus)
        self.assertEqual(self.bind(client), (gs.BOUND, TRIGGER))
        self.assertEqual(self.fake.named('dialog', 'BindShortcuts'), [])

    def test_cancelled_by_the_user(self):
        bus = self.bus(shortcuts=True, bind=CANCELLED)
        client = self.client(bus)
        self.assertEqual(self.bind(client), (gs.CANCELLED, None))
        self.assertIsNone(client.trigger)
        # The session asked once is closed; asked again, a new one is made, and bound.
        self.assertEqual(len(self.named('CreateSession')), 1)
        pump_until(lambda: self.fake.named('session', 'Close'))
        self.assertEqual(self.fake.sessions, [])
        self.fake.bind = notify_service.BOUND
        self.assertEqual(self.bind(client), (gs.BOUND, TRIGGER))
        self.assertEqual(len(self.named('CreateSession')), 2)
        self.assertEqual(len(self.fake.sessions), 1)

    def test_a_session_refused_and_a_bind_refused_are_said_in_the_portal_s_words(self):
        bus = self.bus(shortcuts=True, create_refuses=True)
        self.assertEqual(self.bind(self.client(bus)), (gs.FAILED, 'This caller may not have global shortcuts'))
        bus = self.bus(shortcuts=True, bind_refuses=True)
        client = self.client(bus)
        self.assertEqual(self.bind(client), (gs.FAILED, 'Shortcuts refused'))
        self.assertIsNone(client.trigger)
        # The session refused is closed, and the next bind makes a new one.
        pump_until(lambda: self.fake.named('session', 'Close'))
        self.assertEqual(self.fake.sessions, [])
        self.fake.bind_refuses = False
        self.assertEqual(self.bind(client), (gs.BOUND, TRIGGER))
        self.assertEqual(len(self.named('CreateSession')), 2)

    def test_no_answer_within_the_deadline_and_nothing_else_waits_for_it(self):
        bus = self.bus(shortcuts=True, bind=NEVER)
        client = self.client(bus, dialog_seconds=1.0)
        found: list = []
        started = time.monotonic()
        client.bind(lambda *answer: found.append(answer))
        pump_until(lambda: self.fake.named('dialog', 'BindShortcuts'))
        # The dialog waits; the client answers what else is asked meanwhile.
        self.assertTrue(self.available(client))
        self.assertEqual(found, [])
        pump_until(lambda: found)
        self.assertEqual(found, [(gs.NO_ANSWER, None)])
        self.assertGreaterEqual(time.monotonic() - started, 0.9)
        self.assertIsNone(client.trigger)
        # The session is closed, and a late key in it calls nothing.
        session, = [arguments[0] for arguments in self.named('BindShortcuts')]
        pump_until(lambda: self.fake.named('session', 'Close'))
        self.assertEqual(self.fake.sessions, [])
        self.fake.activate(session, token='late')
        pump_for(0.5)
        self.assertEqual(self.activated, [])

    def test_the_key_calls_back_with_its_token_and_nothing_after_closing(self):
        bus = self.bus(shortcuts=True)
        client = self.client(bus)
        self.bind(client)
        session, = self.fake.sessions
        self.fake.activate(session, token='gnome-shell//token-1')
        pump_until(lambda: self.activated)
        self.assertEqual(self.activated, ['gnome-shell//token-1'])
        # With no token; another shortcut's, and another session's, are not this one's.
        self.fake.activate(session)
        self.fake.activate(session, shortcut='other', token='x')
        self.fake.activate(session + 'x', token='y')
        pump_until(lambda: len(self.activated) == 2)
        pump_for(0.3)
        self.assertEqual(self.activated, ['gnome-shell//token-1', None])
        client.close()
        self.fake.activate(session, token='late')
        pump_for(0.5)
        self.assertEqual(self.activated, ['gnome-shell//token-1', None])

    def test_close_closes_the_session_and_may_be_called_again(self):
        bus = self.bus(shortcuts=True)
        client = self.client(bus)
        self.bind(client)
        session, = self.fake.sessions
        client.close()
        pump_until(lambda: self.fake.named('session', 'Close'))
        self.assertEqual(self.fake.sessions, [])
        self.assertEqual(self.mine(client)[-1], ('session', 'Close'))
        client.close()
        pump_until(lambda: client._bus.is_closed())
        found: list = []
        client.bind(lambda *answer: found.append(answer))
        client.available(found.append)
        pump_for(0.3)
        self.assertEqual(found, [])
        self.assertEqual(len(self.fake.named('session', 'Close')), 1)

    def test_a_close_while_the_dialog_waits_answers_nothing(self):
        bus = self.bus(shortcuts=True, bind=NEVER)
        client = self.client(bus, dialog_seconds=0.5)
        found: list = []
        client.bind(lambda *answer: found.append(answer))
        pump_until(lambda: self.fake.named('dialog', 'BindShortcuts'))
        client.close()
        pump_for(1.0)
        self.assertEqual(found, [])

    def test_unbind_closes_the_session_and_a_later_bind_makes_a_new_one_with_no_dialog(self):
        bus = self.bus(shortcuts=True)
        client = self.client(bus)
        self.bind(client)
        first, = self.fake.sessions
        client.unbind()
        self.assertIsNone(client.trigger)
        pump_until(lambda: self.fake.named('session', 'Close'))
        self.fake.activate(first, token='gone')
        self.assertEqual(self.bind(client), (gs.BOUND, TRIGGER))
        second, = self.fake.sessions
        self.assertNotEqual(first, second)
        self.assertEqual(len(self.fake.named('dialog', 'BindShortcuts')), 1)
        self.assertEqual(self.activated, [])
        # The connection's first call was its one registration.
        self.assertEqual(self.mine(client).count(('registry', 'Register')), 1)


if __name__ == '__main__':
    unittest.main()
