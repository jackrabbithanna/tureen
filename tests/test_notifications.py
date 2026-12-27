"""The daemon's notifications (WP-109, WP-204a): the words of each notice, the sender's three services and its
deadlines, and
which question and which finished run the daemon tells of, against fake services on a private bus of the test's own
(`notify_service`). Needs no display; a bus is started only where `dbus-daemon` is installed, else those tests skip.
The daemon itself is tested in test_daemon.py, the window's notices in test_window_notices.py."""
import gettext
import socket
import tempfile
import threading
import time
import unittest
import os
from unittest import mock

from src import notifications as notes
from src.engine import events as ev
from src.engine import records as rec
from src.settings_registry import NOTIFY_APPROVAL, NOTIFY_RUN_FINISHED

import notify_service

gettext.install('tureen')
WAIT = 10.0


def notice(**fields):
    given = dict(id='question-t-3', title='A Run Waits for an Answer', body='Allow Note to run?', session_id='s1',
                 button=True)
    given.update(fields)
    return notes.Notice(**given)


@unittest.skipUnless(notify_service.available(), 'dbus-daemon is not installed')
class BusCase(unittest.TestCase):
    """A private bus, and a sender on it."""

    def setUp(self):
        self.bus = notify_service.PrivateBus().start()
        self.addCleanup(self.bus.stop)
        self.sender = notes.Sender(self.bus.address).start()
        self.addCleanup(self.sender.close)

    def services(self, **wanted):
        made = notify_service.FakeServices(self.bus.address, **wanted).start()
        self.addCleanup(made.stop)
        return made

    def add(self, given, opens=True):
        return self.sender.run(self.sender.add, given, opens)


class SenderTests(BusCase):
    def test_the_bus_is_the_tests_own(self):
        self.assertNotEqual(self.bus.address, os.environ.get('DBUS_SESSION_BUS_ADDRESS'))
        self.assertIn(self.bus.folder, self.bus.address)

    def test_the_portal_is_used_first_and_offers_open_only(self):
        fake = self.services(portal=True, classic=True)
        self.assertTrue(self.add(notice()))
        (identifier, given), = fake.named('portal', 'AddNotification')
        self.assertEqual(identifier, 'question-t-3')
        self.assertEqual(given, {'title': 'A Run Waits for an Answer', 'body': 'Allow Note to run?',
                                 'default-action': 'app.open-session', 'default-action-target': 's1',
                                 'buttons': [{'label': 'Open', 'action': 'app.open-session', 'target': 's1'}]})
        self.assertEqual(fake.named('classic', 'Notify'), [])
        self.sender.run(self.sender.remove, 'question-t-3')
        self.assertEqual(fake.named('portal', 'RemoveNotification'), [('question-t-3',)])
        # Withdrawn once: a notice no longer standing is not withdrawn again.
        self.sender.run(self.sender.remove, 'question-t-3')
        self.assertEqual(len(fake.named('portal', 'RemoveNotification')), 1)

    def test_a_notice_without_a_button_has_only_its_default_action(self):
        fake = self.services(portal=True)
        self.assertTrue(self.add(notice(id='finished-t', button=False)))
        (_identifier, given), = fake.named('portal', 'AddNotification')
        self.assertNotIn('buttons', given)
        self.assertEqual(given['default-action'], 'app.open-session')

    def test_with_no_portal_the_classic_service_is_used_and_its_open_opens_the_session(self):
        fake = self.services(classic=True, application=True)
        self.assertTrue(self.add(notice()))
        (sent,) = fake.named('classic', 'Notify')
        self.assertEqual(sent, ('Tureen', 0, notes.APP_ID, 'A Run Waits for an Answer', 'Allow Note to run?',
                                ['default', 'Open', 'open', 'Open'], {'desktop-entry': notes.APP_ID}, -1))
        number = fake.named('classic', 'Notify')[0][1] or 1
        fake.invoke(number, 'open', token='token-1')
        fake.wait_for(lambda calls: any(name == 'ActivateAction' for _s, name, _a in calls))
        self.assertEqual(fake.named('application', 'ActivateAction'),
                         [('open-session', ['s1'], {'activation-token': 'token-1'})])
        # Sent again under the same id, it replaces; withdrawn, it is closed.
        self.assertTrue(self.add(notice(body='Again?')))
        self.assertEqual(fake.named('classic', 'Notify')[-1][1], number)
        self.sender.run(self.sender.remove, 'question-t-3')
        self.assertEqual(fake.named('classic', 'CloseNotification'), [(number,)])

    def test_a_classic_notice_that_cannot_open_offers_nothing_and_a_click_does_nothing(self):
        fake = self.services(classic=True, application=True)
        self.assertTrue(self.add(notice(id='finished-t', button=False), opens=False))
        self.assertEqual(fake.named('classic', 'Notify')[0][5], [])
        fake.invoke(1)
        time.sleep(0.3)  # a call that would come has had time to; none must
        self.assertEqual(fake.named('application', 'ActivateAction'), [])

    def test_markup_is_escaped_where_the_classic_service_reads_it(self):
        fake = notify_service.FakeServices(self.bus.address, classic=True)
        fake.classic_capabilities = ['actions', 'body', 'body-markup']
        fake.start()
        self.addCleanup(fake.stop)
        self.assertTrue(self.add(notice(body='Allow <b>x</b> & y?')))
        self.assertEqual(fake.named('classic', 'Notify')[0][4], 'Allow &lt;b&gt;x&lt;/b&gt; &amp; y?')

    def test_with_no_service_nothing_is_sent_at_once(self):
        start = time.monotonic()
        self.assertFalse(self.add(notice()))
        self.assertLess(time.monotonic() - start, notes.CALL_SECONDS)


class NoBusTests(unittest.TestCase):
    def test_no_address_sends_nothing_at_once(self):
        sender = notes.Sender('').start()
        self.addCleanup(sender.close)
        start = time.monotonic()
        self.assertFalse(sender.run(sender.add, notice()))
        self.assertLess(time.monotonic() - start, 1.0)

    def test_the_session_address_is_never_an_autolaunch(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(notes.session_address({'XDG_RUNTIME_DIR': folder}))
            self.assertIsNone(notes.session_address({}))
            self.assertEqual(notes.session_address({'DBUS_SESSION_BUS_ADDRESS': 'unix:path=/x'}), 'unix:path=/x')
            path = os.path.join(folder, 'bus')
            listening = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.addCleanup(listening.close)
            listening.bind(path)
            self.assertEqual(notes.session_address({'XDG_RUNTIME_DIR': folder}), f'unix:path={path}')

    def test_a_bus_that_never_answers_is_given_up_at_its_deadline(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'mute')
            mute = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.addCleanup(mute.close)
            mute.bind(path)
            mute.listen(4)
            sender = notes.Sender(f'unix:path={path}').start()
            self.addCleanup(sender.close)
            start = time.monotonic()
            self.assertFalse(sender.run(sender.add, notice(), seconds=WAIT))
            took = time.monotonic() - start
            self.assertGreaterEqual(took, notes.CALL_SECONDS - 0.5)
            self.assertLess(took, notes.CALL_SECONDS + 3.0)

    def test_a_closed_sender_sends_nothing(self):
        sender = notes.Sender('').start()
        sender.close()
        self.assertIsNone(sender.run(sender.add, notice()))


GIVEN = {'title': 'A Run Waits for an Answer', 'body': 'Allow Note to run?', 'default-action': 'app.open-session',
         'default-action-target': 's1', 'buttons': [{'label': 'Open', 'action': 'app.open-session', 'target': 's1'}]}


class DesktopCase(BusCase):
    """The desktop's own service (`org.gtk.Notifications`), outside a Flatpak unless a test says otherwise: by patching,
    never by where the suite runs. `asked` holds the service of every call the sender makes."""

    def setUp(self):
        super().setUp()
        self.flatpak = False
        patcher = mock.patch.object(notes.flatpak, 'in_flatpak', side_effect=lambda: self.flatpak)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.asked: list = []
        call = self.sender._call

        def recorded(target, method, *args, **options):
            self.asked.append((target[0], method))
            return call(target, method, *args, **options)
        self.sender._call = recorded

    def gtk_asked(self):
        return [each for each in self.asked if each[0] == notes.GTK[0]]


class DesktopServiceTests(DesktopCase):
    def test_outside_a_flatpak_the_desktops_own_service_is_used_first(self):
        fake = self.services(gtk=True, portal=True, classic=True)
        self.assertTrue(self.add(notice()))
        self.assertEqual(fake.named('gtk', 'AddNotification'), [(notes.APP_ID, 'question-t-3', GIVEN)])
        self.assertEqual(fake.named('portal', 'AddNotification'), [])
        self.assertEqual(fake.named('classic', 'Notify'), [])
        # A finished run's notice, which may not offer Open on the classic service, still opens the session here:
        # the Shell activates the application's action, after this process has gone.
        self.assertTrue(self.add(notice(id='finished-t', button=False), opens=False))
        (app_id, identifier, given) = fake.named('gtk', 'AddNotification')[-1]
        self.assertEqual((app_id, identifier, given['default-action'], given['default-action-target']),
                         (notes.APP_ID, 'finished-t', 'app.open-session', 's1'))
        self.assertNotIn('buttons', given)

    def test_its_refusal_falls_to_the_portal_with_one_line_that_says_no_words_of_the_notice(self):
        fake = self.services(gtk=True, gtk_refuses=True, portal=True, classic=True)
        with self.assertLogs(notes.log, 'INFO') as said:
            self.assertTrue(self.add(notice()))
        self.assertEqual(len(fake.named('gtk', 'AddNotification')), 1)
        self.assertEqual(fake.named('portal', 'AddNotification'), [('question-t-3', GIVEN)])
        self.assertEqual(fake.named('classic', 'Notify'), [])
        line, = said.output
        self.assertIn('desktop\'s own notification service did not take a notice', line)
        self.assertIn('InvalidApp', line)
        self.assertNotIn('A Run Waits', line)
        self.assertNotIn('Allow Note', line)
        # Withdrawn from where it went.
        self.sender.run(self.sender.remove, 'question-t-3')
        self.assertEqual(fake.named('portal', 'RemoveNotification'), [('question-t-3',)])
        self.assertEqual(fake.named('gtk', 'RemoveNotification'), [])

    def test_its_refusal_with_no_portal_falls_to_the_classic_service(self):
        fake = self.services(gtk=True, gtk_refuses=True, classic=True)
        with self.assertLogs(notes.log, 'INFO') as said:
            self.assertTrue(self.add(notice()))
        self.assertEqual(len(fake.named('gtk', 'AddNotification')), 1)
        self.assertEqual(len(fake.named('classic', 'Notify')), 1)
        desktop = [line for line in said.output if 'desktop\'s own' in line]
        self.assertEqual(len(desktop), 1)
        for line in said.output:
            self.assertNotIn('Allow Note', line)

    def test_with_no_owner_of_its_name_nothing_is_asked_of_it(self):
        fake = self.services(portal=True)
        self.assertTrue(self.add(notice()))
        self.assertEqual(fake.named('portal', 'AddNotification'), [('question-t-3', GIVEN)])
        self.assertEqual(self.gtk_asked(), [])
        self.assertIn(('org.freedesktop.DBus', 'NameHasOwner'), self.asked)

    def test_inside_a_flatpak_it_is_never_asked_even_when_it_is_there(self):
        self.flatpak = True
        fake = self.services(gtk=True, portal=True)
        self.assertTrue(self.add(notice()))
        self.sender.run(self.sender.remove, 'question-t-3')
        self.assertEqual(len(fake.named('portal', 'AddNotification')), 1)
        self.assertEqual([call for call in fake.calls if call[0] == 'gtk'], [])
        self.assertNotIn(('org.freedesktop.DBus', 'NameHasOwner'), self.asked)
        self.assertEqual(self.gtk_asked(), [])

    def test_it_withdraws_by_the_application_and_the_notice_and_replaces_by_the_id(self):
        fake = self.services(gtk=True)
        self.assertTrue(self.add(notice()))
        self.assertTrue(self.add(notice(body='Again?')))
        self.assertEqual([each[:2] for each in fake.named('gtk', 'AddNotification')],
                         [(notes.APP_ID, 'question-t-3')] * 2)
        self.sender.run(self.sender.remove, 'question-t-3')
        self.assertEqual(fake.named('gtk', 'RemoveNotification'), [(notes.APP_ID, 'question-t-3')])
        self.sender.run(self.sender.remove, 'question-t-3')
        self.assertEqual(len(fake.named('gtk', 'RemoveNotification')), 1)

    def test_a_classic_notice_of_the_same_id_is_closed_when_it_is_sent_again_this_way(self):
        classic = self.services(classic=True)
        self.assertTrue(self.add(notice()))
        (sent,) = classic.named('classic', 'Notify')
        number = sent[1] or 1
        desktop = self.services(gtk=True)
        self.assertTrue(self.add(notice(body='Again?')))
        self.assertEqual(len(desktop.named('gtk', 'AddNotification')), 1)
        self.assertEqual(classic.named('classic', 'CloseNotification'), [(number,)])
        self.assertEqual(len(classic.named('classic', 'Notify')), 1)

    def test_it_counts_as_a_service_outside_a_flatpak_only(self):
        self.services(gtk=True)
        self.assertTrue(self.sender.run(self.sender.has_service))
        self.flatpak = True
        self.assertFalse(self.sender.run(self.sender.has_service))


class WordsTests(unittest.TestCase):
    def question(self, words='Allow Note to run?', profile='tab', ask_window=False):
        return notes.Question('t', 's1', 7, words, profile, ask_window)

    def test_a_questions_notice_says_its_words_plainly_and_short(self):
        made = notes.question_notice(self.question('Allow ‮Note\x1b to\nrun?  ' + 'x' * 400))
        self.assertEqual(made.id, 'question-t-7')
        self.assertEqual(made.title, 'A Run Waits for an Answer')
        self.assertTrue(made.body.startswith('Allow �Note� to run? xx'))
        self.assertEqual(len(made.body), notes.BODY)
        self.assertTrue(made.button)
        self.assertEqual(notes.question_notice(self.question('')).body, 'Open Tureen to answer it.')

    def test_a_question_of_an_agent_an_outside_client_started_is_titled_by_both_names(self):
        # WP-360: the client's name is a stranger's text.
        made = notes.question_notice(notes.Question('t', 's1', 7, 'Allow Note to run?', 'mcp', False,
                                                    started_for=('An\u202e\nEditor', 'Reviewer')))
        self.assertEqual((made.title, made.body), ('An\ufffd Editor: Reviewer asks', 'Allow Note to run?'))

    def test_who_is_told_of_a_question(self):
        self.assertTrue(notes.told_of(self.question(profile='tab')))
        self.assertTrue(notes.told_of(self.question(profile='agent')))
        self.assertTrue(notes.told_of(self.question(profile='cli', ask_window=True)))
        self.assertFalse(notes.told_of(self.question(profile='cli')))

    def test_a_finished_runs_notice_by_how_it_ended(self):
        def row(kind, state):
            return {'id': 't', 'session_id': 's1', 'kind': kind, 'state': state, 'request': {'profile': 'tab'}}
        cases = [('agent', rec.COMPLETED, False, 'Agent Run Finished'), ('agent', rec.FAILED, False, 'Agent Run Failed'),
                 ('chat', rec.COMPLETED, False, 'Reply Finished'), ('image', rec.REJECTED, False, 'Reply Failed'),
                 ('agent', rec.COMPLETED, True, 'A Run Finished in the Background'),
                 ('chat', rec.FAILED, True, 'A Run Failed in the Background')]
        for kind, state, alone, title in cases:
            with self.subTest(kind=kind, state=state, alone=alone):
                made = notes.finished_notice(row(kind, state), 'Plan \x07the trip', alone)
                self.assertEqual((made.id, made.title, made.body, made.session_id, made.button),
                                 ('finished-t', title, 'Plan �the trip', 's1', False))
        self.assertIsNone(notes.finished_notice(row('agent', rec.CANCELED), 'x'))
        self.assertEqual(notes.finished_setting('agent'), NOTIFY_RUN_FINISHED)
        self.assertFalse(notes.window_run({'kind': 'tool', 'request': {'profile': 'tab'}}))
        self.assertFalse(notes.window_run({'kind': 'compact', 'request': {'profile': 'agent'}}))
        self.assertFalse(notes.window_run({'kind': 'chat', 'request': {'profile': 'cli'}}))
        self.assertTrue(notes.window_run({'kind': 'chat', 'request': {'profile': 'agent'}}))


class FakeEngine:
    """What `Notices` reads of the engine: runs by id, their last events, the switches and the sessions' titles."""

    def __init__(self):
        self.runs: dict = {}
        self.events: dict = {}
        self.settings = {NOTIFY_APPROVAL: True, NOTIFY_RUN_FINISHED: True}
        self.listeners: list = []

    def get_run(self, params):
        return self.runs.get(params['taskId'])

    def read_events(self, params):
        return [row for row in self.events.get(params['taskId'], []) if row['sequence'] > params.get('after', 0)][:1]

    def get_settings(self, params):
        return {'values': {key: {'value': self.settings.get(key)} for key in params['keys']}}

    def get_session(self, params):
        return {'title': 'The session'}

    def listen(self, deliver):
        self.listeners.append(deliver)
        return 1

    def unsubscribe(self, subscription):
        pass

    def ask(self, task_id, sequence, profile='tab', expires=True, ask_window=False):
        item = ev.interrupt(f'i{sequence}', ev.APPROVAL, 'Allow Note to run?',
                            expires_at='2030-01-01T00:00:00Z' if expires else None)
        self.events[task_id] = [{'sequence': sequence, 'event': {'type': ev.RUN_FINISHED,
                                                                 'outcome': {'type': 'interrupt',
                                                                             'interrupts': [item]}}}]
        request = {'profile': profile, **({'askWindow': True} if ask_window else {})}
        self.runs[task_id] = {'id': task_id, 'session_id': 's-' + task_id, 'kind': 'agent',
                              'state': rec.AUTH_REQUIRED, 'last_sequence': sequence, 'request': request}

    def move(self, task_id, state):
        self.runs[task_id] = {**self.runs[task_id], 'state': state,
                              'last_sequence': self.runs[task_id]['last_sequence'] + 1}
        for deliver in self.listeners:
            deliver({'taskId': task_id})


@unittest.skipUnless(notify_service.available(), 'dbus-daemon is not installed')
class NoticesTests(BusCase):
    def setUp(self):
        super().setUp()
        self.engine = FakeEngine()
        self.alone = True
        self.notices = notes.Notices(self.engine, self.sender, lambda: self.alone)
        self.notices.start()
        self.addCleanup(self.notices.close)

    def drained(self):
        self.sender.run(lambda: None)

    def test_a_question_is_told_once_however_often_it_is_asked_and_withdrawn_once_it_moves(self):
        fake = self.services(portal=True)
        self.engine.ask('t', 5)
        for _time in range(3):
            self.assertTrue(self.notices.waiting('t'))
        (identifier, given), = fake.named('portal', 'AddNotification')
        self.assertEqual((identifier, given['body'], given['default-action-target']),
                         ('question-t-5', 'Allow Note to run?', 's-t'))
        self.engine.move('t', rec.WORKING)
        fake.wait_for(lambda calls: ('portal', 'RemoveNotification', ('question-t-5',)) in calls)
        # A later question of the same run is told again.
        self.engine.ask('t', 9)
        self.assertTrue(self.notices.waiting('t'))
        self.assertEqual([each[0] for each in fake.named('portal', 'AddNotification')],
                         ['question-t-5', 'question-t-9'])

    def test_nothing_told_says_no(self):
        self.engine.ask('t', 5)
        self.assertFalse(self.notices.waiting('t'))  # no service on the bus
        fake = self.services(portal=True)
        self.engine.ask('p', 5, expires=False)
        self.assertFalse(self.notices.waiting('p'))  # a pause
        self.engine.ask('c', 5, profile='cli')
        self.assertFalse(self.notices.waiting('c'))  # a command's run, answered on its terminal or not at all
        self.engine.ask('w', 5, profile='cli', ask_window=True)
        self.assertTrue(self.notices.waiting('w'))
        self.engine.settings[NOTIFY_APPROVAL] = False
        self.engine.ask('o', 5)
        self.assertFalse(self.notices.waiting('o'))
        self.assertFalse(self.notices.waiting('missing'))
        self.assertEqual([each[0] for each in fake.named('portal', 'AddNotification')], ['question-w-5'])

    def test_a_window_run_that_finishes_with_nobody_attached_is_told_once(self):
        fake = self.services(portal=True)
        self.engine.runs['t'] = {'id': 't', 'session_id': 's-t', 'kind': 'agent', 'state': rec.SUBMITTED,
                                 'last_sequence': 1, 'request': {'profile': 'agent'}}
        self.engine.runs['c'] = {**self.engine.runs['t'], 'id': 'c', 'request': {'profile': 'cli'}}
        for task_id in ('t', 'c'):
            for state in (rec.WORKING, rec.COMPLETED):
                self.engine.move(task_id, state)
                self.drained()
        self.notices.finished_alone()
        self.drained()
        (identifier, given), = fake.named('portal', 'AddNotification')
        self.assertEqual((identifier, given['title'], given['body']),
                         ('finished-t', 'A Run Finished in the Background', 'The session'))

    def test_a_run_that_finishes_while_somebody_is_attached_is_not_the_daemons(self):
        fake = self.services(portal=True)
        self.alone = False
        self.engine.runs['t'] = {'id': 't', 'session_id': 's-t', 'kind': 'agent', 'state': rec.WORKING,
                                 'last_sequence': 1, 'request': {'profile': 'tab'}}
        for state in (rec.WORKING, rec.COMPLETED):
            self.engine.move('t', state)
            self.drained()
        self.notices.finished_alone()
        self.drained()
        self.assertEqual(fake.named('portal', 'AddNotification'), [])

    def test_the_switch_keeps_a_finished_run_untold(self):
        fake = self.services(portal=True)
        self.engine.settings[NOTIFY_RUN_FINISHED] = False
        self.engine.runs['t'] = {'id': 't', 'session_id': 's-t', 'kind': 'agent', 'state': rec.WORKING,
                                 'last_sequence': 1, 'request': {'profile': 'tab'}}
        for state in (rec.WORKING, rec.COMPLETED):
            self.engine.move('t', state)
            self.drained()
        self.notices.finished_alone()
        self.drained()
        self.assertEqual(fake.named('portal', 'AddNotification'), [])

    def test_waiting_is_answered_from_another_thread_while_the_sender_works(self):
        self.services(portal=True)
        self.engine.ask('t', 5)
        told: list = []
        askers = [threading.Thread(target=lambda: told.append(self.notices.waiting('t'))) for _each in range(4)]
        for asker in askers:
            asker.start()
        for asker in askers:
            asker.join(WAIT)
        self.assertEqual(told, [True] * 4)


class DesktopNoticesTests(DesktopCase):
    """`Notices` through the desktop's own service, outside a Flatpak."""

    def setUp(self):
        super().setUp()
        self.engine = FakeEngine()
        self.notices = notes.Notices(self.engine, self.sender, lambda: True)
        self.notices.start()
        self.addCleanup(self.notices.close)

    def drained(self):
        self.sender.run(lambda: None)

    def test_a_run_that_finishes_with_nobody_attached_is_told_through_it(self):
        fake = self.services(gtk=True, portal=True)
        self.engine.runs['t'] = {'id': 't', 'session_id': 's-t', 'kind': 'agent', 'state': rec.SUBMITTED,
                                 'last_sequence': 1, 'request': {'profile': 'agent'}}
        for state in (rec.WORKING, rec.COMPLETED):
            self.engine.move('t', state)
            self.drained()
        self.notices.finished_alone()
        self.drained()
        (app_id, identifier, given), = fake.named('gtk', 'AddNotification')
        self.assertEqual((app_id, identifier, given['title'], given['body'], given['default-action'],
                          given['default-action-target']),
                         (notes.APP_ID, 'finished-t', 'A Run Finished in the Background', 'The session',
                          'app.open-session', 's-t'))
        self.assertEqual(fake.named('portal', 'AddNotification'), [])

    def test_a_question_is_told_and_withdrawn_through_it(self):
        fake = self.services(gtk=True, portal=True)
        self.engine.ask('t', 5)
        self.assertTrue(self.notices.waiting('t'))
        (app_id, identifier, given), = fake.named('gtk', 'AddNotification')
        self.assertEqual((app_id, identifier, given['default-action-target'], given['buttons'][0]['label']),
                         (notes.APP_ID, 'question-t-5', 's-t', 'Open'))
        self.engine.move('t', rec.WORKING)
        fake.wait_for(lambda calls: ('gtk', 'RemoveNotification', (notes.APP_ID, 'question-t-5')) in calls)
        self.assertEqual(fake.named('portal', 'AddNotification'), [])


if __name__ == '__main__':
    unittest.main()
