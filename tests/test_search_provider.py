"""The desktop search's provider (WP-202): GNOME Shell's `org.gnome.Shell.SearchProvider2`, served by
`tureen search-provider` on a private bus of the test's own (`notify_service.PrivateBus`), which starts it by name from
a service file the test wrote, against a database the test made in a temporary folder through the real stores. The
application it opens a session in is a fake (`FakeServices`). Needs no display and no GTK; a bus is started only where
`dbus-daemon` is installed, else those tests skip.

Every provider runs with the test's own folders (home, data, runtime) and the private bus's address, and ends by its
idle time or when the bus goes; one still there at the end is ended by its exact process (a pidfd)."""
import configparser
import json
import os
import select
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from gi.repository import Gio, GLib

from src import search_provider as provider
from src import search_reader, session_links
from src.cli import names
from src.connections import ConnectionProvider
from src.database import DatabaseManager
from src.search_reader import ENABLED, MESSAGE_TEXT
from src.settings_store import SettingsDatabase
from test_run_derived import Run, user

import notify_service

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'data'
WAIT = 20.0
# The providers' idle time here, in seconds, given as the hidden `--idle`.
IDLE = 2
FOLDERS = (('HOME', 'home'), ('XDG_DATA_HOME', 'data'), ('XDG_CONFIG_HOME', 'config'), ('XDG_CACHE_HOME', 'cache'),
           ('XDG_STATE_HOME', 'state'), ('XDG_RUNTIME_DIR', 'runtime'), ('TMPDIR', 'tmp'))
OWN = {'tureen', 'tureen.cli', 'tureen.cli.names', 'tureen.history', 'tureen.search_provider', 'tureen.search_reader',
       'tureen.session_links'}
# Run in a fresh interpreter: the real launcher, as the bus would start it; what it loaded is printed as it ends.
MODULES_SCRIPT = '''import atexit, json, runpy, sys
def report():
    import gi
    print(json.dumps({"modules": sorted(sys.modules),
                      "namespaces": sorted(gi.Repository.get_default().get_loaded_namespaces())}), flush=True)
atexit.register(report)
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
'''


def closed(connection):
    """`connection` closed, if the bus has not closed it already."""
    if not connection.is_closed():
        try:
            connection.close_sync(None)
        except GLib.Error:
            pass


class Process:
    """A provider's process by its exact id, which need not be this test's child (the bus starts most): a pidfd."""

    def __init__(self, pid: int):
        self.pid = pid
        self.fd = os.pidfd_open(pid)

    def gone(self, seconds: float = 0.0) -> bool:
        poller = select.poll()
        poller.register(self.fd, select.POLLIN)
        return bool(poller.poll(int(seconds * 1000)))

    def end(self):
        """Ended, by its own pidfd, if it is still there."""
        if not self.gone():
            signal.pidfd_send_signal(self.fd, signal.SIGTERM)
            self.gone(WAIT)
        os.close(self.fd)


class Made(unittest.TestCase):
    """The test's folders, its database there, the real launcher and a private bus that starts the provider."""

    def setUp(self):
        self.base = tempfile.mkdtemp(prefix='tsp')
        self.addCleanup(shutil.rmtree, self.base, True)
        self.env = {'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'LANG': 'C.UTF-8', 'PYTHONDONTWRITEBYTECODE': '1'}
        for key, short in FOLDERS:
            self.env[key] = os.path.join(self.base, short)
            os.makedirs(self.env[key], 0o700)
        self.path = os.path.join(self.env['XDG_DATA_HOME'], 'tureen', 'tureen.db')
        self.assertEqual(search_reader.database_path(self.env), self.path)
        os.makedirs(os.path.dirname(self.path))
        self.clock, self.events, self.ids = 1000.0, [], {}
        self.db = DatabaseManager(self.path)
        self.runs = self.db.runs
        try:
            self.seed()
        finally:
            self.db.close()
        self.switch(ENABLED)
        self.switch(MESSAGE_TEXT)
        self.launcher = self.make_launcher()
        self.processes: list = []

    # What `Run` asks of its test.

    def tick(self):
        self.clock += 1
        return self.clock

    def check(self, session):
        pass

    def session(self, name, title, kind='chat', origin='window', asked=None, answered='Fairly.'):
        self.ids[name] = session = str(uuid.uuid4())
        self.runs.create_session(session, kind, title, origin=origin, at=self.tick())
        if asked:
            run = Run(self, session, kind=kind)
            run.start(user(str(uuid.uuid4()), asked))
            run.text(str(uuid.uuid4()), answered, role='assistant')
            run.finish()
        return session

    def seed(self):
        self.session('chat', 'Solar chat', asked='Is the solar wind strong?')
        self.session('weather', 'Weather notes', asked='What about the wombats?', answered='Wombats are marsupials.')
        self.session('new', 'New Chat', asked='Tell me about quokkas')
        self.session('decision', 'Solar decision', 'decision', asked='Should I plant lilies?', answered='Yes.')
        self.session('comparison', 'Solar comparison', 'comparison')
        self.session('cli', 'Solar command', origin='cli', asked='Solar wombats from a command')

    def switch(self, key, value=True):
        """A switch set as Preferences sets it, through the settings store, on connections closed after it."""
        connections = ConnectionProvider(self.path)
        try:
            SettingsDatabase(connections).set(key, value)
        finally:
            connections.close()

    def make_launcher(self):
        """`tureen.in` filled in as the build does, beside a `tureen` package that is the source (test_cli's way)."""
        package = os.path.join(self.base, 'launcher')
        os.makedirs(package)
        os.symlink(ROOT / 'src', os.path.join(package, 'tureen'))
        text = (ROOT / 'src' / 'tureen.in').read_text()
        for key, value in (('@PYTHON@', sys.executable), ('@VERSION@', '0.0-test'), ('@pkgdatadir@', package),
                           ('@localedir@', os.path.join(package, 'locale')),
                           ('@bindir@', os.path.join(self.base, 'no-bin'))):
            text = text.replace(key, value)
        launcher = os.path.join(package, 'launch')
        Path(launcher).write_text(text)
        return launcher

    def bus(self, idle=IDLE):
        """A private bus that starts the provider, by the launcher at `idle`, when its name is first called."""
        services = os.path.join(self.base, 'services')
        os.makedirs(services, exist_ok=True)
        Path(services, provider.NAME + '.service').write_text(
            f'[D-BUS Service]\nName={provider.NAME}\n'
            f'Exec={sys.executable} {self.launcher} {names.SEARCH_PROVIDER} --idle {idle}\n')
        made = notify_service.PrivateBus(services=services, environment=self.env).start()
        self.address = made.address
        flags = Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION
        self.conn = Gio.DBusConnection.new_for_address_sync(made.address, flags, None, None)
        # Last, after the bus is gone: every provider it started has ended, or is ended by its own pidfd.
        self.addCleanup(self.end_all)
        self.addCleanup(made.stop)
        self.addCleanup(closed, self.conn)
        # First of all: whoever owns the name at the end is watched too, though the test never asked.
        self.addCleanup(self.last_owner)
        return made

    def last_owner(self):
        try:
            self.owner()
        except GLib.Error:
            pass  # the bus is gone already

    def plain_bus(self):
        """A private bus that activates nothing, for a provider in this process."""
        made = notify_service.PrivateBus().start()
        self.addCleanup(made.stop)
        self.address = made.address
        flags = Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION
        self.conn = Gio.DBusConnection.new_for_address_sync(made.address, flags, None, None)
        self.addCleanup(closed, self.conn)
        return made

    def end_all(self):
        left = [each.pid for each in self.processes if not each.gone(WAIT)]
        for each in self.processes:
            each.end()
        self.assertEqual(left, [], 'A provider did not end with its bus')

    def application(self):
        fake = notify_service.FakeServices(self.address, application=True).start()
        self.addCleanup(fake.stop)
        return fake

    def call(self, method, signature=None, arguments=(), reply='()'):
        return self.conn.call_sync(provider.NAME, provider.PATH, provider.INTERFACE, method,
                                   GLib.Variant(signature, arguments) if signature else None,
                                   GLib.VariantType.new(reply), Gio.DBusCallFlags.NONE, int(WAIT * 1000),
                                   None).unpack()

    def initial(self, *terms):
        return self.call('GetInitialResultSet', '(as)', (list(terms),), '(as)')[0]

    def subsearch(self, previous, *terms):
        return self.call('GetSubsearchResultSet', '(asas)', (list(previous), list(terms)), '(as)')[0]

    def metas(self, *ids):
        return self.call('GetResultMetas', '(as)', (list(ids),), '(aa{sv})')[0]

    def activate(self, identifier, *terms):
        return self.call('ActivateResult', '(sasu)', (identifier, list(terms), 0))

    def launch_search(self, *terms):
        return self.call('LaunchSearch', '(asu)', (list(terms), 0))

    def bus_call(self, method, arguments, reply):
        return self.conn.call_sync('org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus', method,
                                   arguments, GLib.VariantType.new(reply), Gio.DBusCallFlags.NONE, 5000,
                                   None).unpack()[0]

    def owner(self):
        """The provider that owns the name now, watched; None when nobody does."""
        if not self.bus_call('NameHasOwner', GLib.Variant('(s)', (provider.NAME,)), '(b)'):
            return None
        pid = self.bus_call('GetConnectionUnixProcessID', GLib.Variant('(s)', (provider.NAME,)), '(u)')
        found = next((each for each in self.processes if each.pid == pid), None)
        if found is None:
            found = Process(pid)
            self.processes.append(found)
        return found

    def started(self, *argv, stdout=subprocess.DEVNULL):
        """A provider this test starts itself, as the bus would, with the bus's address; once it owns the name."""
        child = subprocess.Popen([sys.executable, *argv], stdin=subprocess.DEVNULL, stdout=stdout,
                                 stderr=subprocess.PIPE, text=True, cwd=self.base,
                                 env={**self.env, 'DBUS_SESSION_BUS_ADDRESS': self.address})
        self.processes.append(Process(child.pid))
        self.addCleanup(lambda: child.poll() is None or child.communicate(timeout=WAIT))
        return child


@unittest.skipUnless(notify_service.available(), 'dbus-daemon is not installed')
class ProviderTests(Made):
    def test_the_first_query_starts_the_provider_by_name_and_is_answered(self):
        self.bus()
        self.assertIsNone(self.owner())
        self.assertEqual(self.initial('solar'),
                         [self.ids['comparison'], self.ids['decision'], self.ids['chat']])
        started = self.owner()
        self.assertIsNotNone(started)
        with open(f'/proc/{started.pid}/cmdline', 'rb') as file:
            line = file.read().split(b'\0')
        self.assertEqual(line[1:4], [self.launcher.encode(), b'search-provider', b'--idle'])

    def test_a_subsearch_runs_the_query_again(self):
        self.bus()
        self.assertEqual(self.initial('so'), [self.ids['comparison'], self.ids['decision'], self.ids['chat']])
        # Not narrowed from the list given: a session the Shell did not have is found too.
        self.assertEqual(self.subsearch([self.ids['chat']], 'solar', 'dec'), [self.ids['decision']])
        self.assertEqual(self.subsearch([self.ids['chat']], 'wombats'), [self.ids['weather']])
        self.assertEqual(self.subsearch([], 'nothing-like-it'), [])

    def test_the_metas_name_the_session_and_say_what_found_it(self):
        self.bus()
        self.assertEqual(self.initial('wombats'), [self.ids['weather']])
        self.initial('solar')
        self.initial('quokkas')
        found = self.metas(self.ids['weather'], self.ids['chat'], str(uuid.uuid4()), 'not-an-id', self.ids['cli'],
                           self.ids['new'], self.ids['decision'], self.ids['comparison'])
        self.assertEqual([meta['id'] for meta in found], [self.ids[name] for name in (
            'weather', 'chat', 'new', 'decision', 'comparison')])
        by = {meta['id']: meta for meta in found}
        weather = by[self.ids['weather']]
        self.assertEqual(weather['name'], 'Weather notes')
        self.assertIn('Wombats', weather['description'])
        self.assertLessEqual(len(weather['description']), search_reader.SNIPPET)
        self.assertEqual(by[self.ids['chat']]['description'], 'Chat')
        self.assertEqual((by[self.ids['new']]['name'], by[self.ids['new']]['description']),
                         ('New Chat', 'Tell me about quokkas'))
        self.assertEqual(by[self.ids['decision']]['description'], 'Decision')
        self.assertEqual(by[self.ids['comparison']]['description'], 'Comparison')
        for meta in found:
            self.assertEqual(set(meta), {'id', 'name', 'description', 'gicon'})
            self.assertEqual(meta['gicon'], 'io.github.jackrabbithanna.Tureen')
        # Found by its title the next time: its kind in words, not the snippet the earlier search kept.
        self.switch(MESSAGE_TEXT, False)
        self.assertEqual(self.initial('weather'), [self.ids['weather']])
        self.assertEqual(self.metas(self.ids['weather'])[0]['description'], 'Chat')
        self.assertEqual(self.metas(), [])

    def test_the_icon_is_one_the_theme_is_given(self):
        installed = (DATA / 'icons' / 'hicolor' / 'scalable' / 'apps' / (provider.ICON + '.svg'))
        self.assertTrue(installed.is_file())
        self.assertIn("('@0@.svg').format(application_id)", (DATA / 'icons' / 'meson.build').read_text())

    def test_a_result_opens_its_session_in_the_application_and_nothing_else(self):
        self.bus()
        fake = self.application()
        self.assertEqual(self.initial('solar')[-1], self.ids['chat'])
        # Ids that are no listed session's: nothing is called. A call made for any of them would come first.
        for identifier in (str(uuid.uuid4()), 'not-an-id', self.ids['cli'], self.ids['chat'].upper(),
                           self.ids['chat'] + '/x', ''):
            with self.subTest(identifier=identifier):
                self.assertEqual(self.activate(identifier, 'solar'), ())
        self.assertEqual(self.activate(self.ids['chat'], 'solar', 'chat'), ())
        # Sent after them all, on the same connection: what reaches the fake before it is all that was sent.
        self.assertEqual(self.launch_search(), ())
        fake.wait_for(lambda calls: len(calls) >= 2)
        self.assertEqual(fake.calls, [('application', 'Open', ([session_links.link(self.ids['chat'])], {})),
                                      ('application', 'Activate', ({},))])
        self.assertEqual(fake.calls[0][2][0], [f"tureen://session/{self.ids['chat']}"])

    def test_launch_search_activates_the_application_once(self):
        self.bus()
        fake = self.application()
        self.assertEqual(self.launch_search('solar'), ())
        # An Open after it, on the same connection: what reaches the fake before it is all Launch Search sent.
        self.assertEqual(self.activate(self.ids['chat']), ())
        fake.wait_for(lambda calls: len(calls) >= 2)
        self.assertEqual(fake.calls, [('application', 'Activate', ({},)),
                                      ('application', 'Open', ([session_links.link(self.ids['chat'])], {}))])

    def test_with_no_application_a_result_is_still_answered(self):
        self.bus()
        self.assertEqual(self.activate(self.ids['chat']), ())
        self.assertEqual(self.launch_search('solar'), ())
        self.assertEqual(self.initial('solar')[-1], self.ids['chat'])

    def test_it_ends_after_its_idle_time_and_stays_while_called(self):
        self.bus()
        self.initial('solar')
        running = self.owner()
        end = time.monotonic() + IDLE * 2.5
        while time.monotonic() < end:
            self.assertFalse(running.gone(0.5))
            self.metas(self.ids['chat'])
        began = time.monotonic()
        self.assertTrue(running.gone(IDLE + 8))
        self.assertGreaterEqual(time.monotonic() - began, IDLE - 1)
        self.assertIsNone(self.owner())

    def test_it_ends_when_the_bus_goes(self):
        made = self.bus(idle=120)
        self.initial('solar')
        running = self.owner()
        made.stop()
        self.assertTrue(running.gone(10))

    def test_a_second_provider_ends_quietly_and_the_first_keeps_the_name(self):
        self.bus()
        self.initial('solar')
        first = self.owner()
        second = self.started(self.launcher, names.SEARCH_PROVIDER, '--idle', str(IDLE))
        out, err = second.communicate(timeout=WAIT)
        self.assertEqual((second.returncode, err), (0, ''))
        self.assertIs(self.owner(), first)
        self.assertEqual(self.initial('solar')[-1], self.ids['chat'])

    def test_off_another_version_or_no_database_answers_nothing(self):
        self.bus()
        fake = self.application()

        def nothing():
            for words in (('solar',), ('wombats',), ('so',)):
                self.assertEqual(self.initial(*words), [])
                self.assertEqual(self.subsearch([self.ids['chat']], *words), [])
            self.assertEqual(self.metas(self.ids['chat'], self.ids['weather']), [])
            self.assertEqual(self.activate(self.ids['chat'], 'solar'), ())
        self.switch(ENABLED, False)
        with self.subTest('off'):
            nothing()
        self.switch(ENABLED)
        conn = sqlite3.connect(self.path)
        conn.execute(f'PRAGMA user_version={search_reader.SCHEMA_VERSION + 1}')
        conn.close()
        with self.subTest('another version'):
            nothing()
        os.rename(self.path, self.path + '.away')
        with self.subTest('no database'):
            nothing()
            self.assertFalse(os.path.exists(self.path))
        # A round trip to the application's fake, after the provider's: no Open was sent before it.
        self.assertEqual(self.launch_search(), ())
        fake.wait_for(lambda calls: calls)
        self.assertEqual([name for _service, name, _arguments in fake.calls], ['Activate'])

    def test_a_query_is_read_to_its_first_terms_and_characters(self):
        self.bus()
        found = [self.ids['comparison'], self.ids['decision'], self.ids['chat']]
        # Unread past the cap, a word that matches nothing would make the answer empty.
        self.assertEqual(self.initial(*(['solar'] * provider.MOST_TERMS + ['nomatch'] * 2000)), found)
        self.assertEqual(self.initial('solar', 'solar' + ' ' * provider.LONGEST_QUERY + 'nomatch'), found)
        self.assertEqual(self.initial('solar', 'nomatch'), [])

    def test_a_damaged_database_answers_nothing(self):
        self.bus()
        Path(self.path).write_bytes(b'not a database at all' * 64)
        for each in ('-wal', '-shm'):
            if os.path.exists(self.path + each):
                os.remove(self.path + each)
        self.assertEqual(self.initial('solar'), [])
        self.assertEqual(self.metas(self.ids['chat']), [])

    def test_a_fresh_interpreter_loads_the_reader_and_no_toolkit(self):
        self.bus()
        script = os.path.join(self.base, 'modules.py')
        Path(script).write_text(MODULES_SCRIPT)
        child = self.started(script, self.launcher, names.SEARCH_PROVIDER, '--idle', str(IDLE),
                             stdout=subprocess.PIPE)
        end = time.monotonic() + WAIT
        while self.owner() is None and child.poll() is None and time.monotonic() < end:
            time.sleep(0.05)
        self.assertEqual(self.initial('solar')[-1], self.ids['chat'])
        self.assertEqual(self.metas(self.ids['chat'])[0]['name'], 'Solar chat')
        out, err = child.communicate(timeout=WAIT)
        self.assertEqual((child.returncode, err), (0, ''))
        found = json.loads(out.splitlines()[-1])
        modules = found['modules']
        for name in ('gi.repository.Gtk', 'gi.repository.Gdk', 'gi.repository.Adw', 'gi.repository.GdkPixbuf'):
            self.assertNotIn(name, modules)
        for namespace in ('Gtk', 'Gdk', 'Adw', 'GdkPixbuf', 'Gsk', 'Pango'):
            self.assertNotIn(namespace, found['namespaces'])
        self.assertEqual({name for name in modules if name == 'tureen' or name.startswith('tureen.')}, OWN)
        self.assertEqual([name for name in modules if name == 'src' or name.startswith('src.')], [])


class InProcess:
    """The provider in this process, on a connection of its own and a thread with its own main context, so that the
    reader can be patched."""

    def __init__(self, address: str, idle: float = WAIT * 6):
        self.address, self.idle = address, idle
        self.loop = self.context = self.thread = None

    def start(self) -> 'InProcess':
        ready = threading.Event()

        def run():
            self.context = GLib.MainContext()
            self.context.push_thread_default()
            self.loop = GLib.MainLoop(self.context)
            flags = Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION
            connection = Gio.DBusConnection.new_for_address_sync(self.address, flags, None, None)
            served = provider.Provider(connection, self.idle, self.loop.quit)
            started = served.start()
            ready.set()
            if started:
                self.loop.run()
            served.stop()
            try:
                connection.flush_sync(None)  # as `main` does: closing sends nothing that still waits to be written
            except GLib.Error:
                pass
            connection.close_sync(None)
            self.context.pop_thread_default()
        self.thread = threading.Thread(target=run, name='SearchProvider', daemon=True)
        self.thread.start()
        if not ready.wait(WAIT):
            raise RuntimeError('The provider did not start')
        return self

    def stop(self):
        source = GLib.idle_source_new()
        source.set_callback(lambda *_args: self.loop.quit() or False)
        source.attach(self.context)
        self.thread.join(WAIT)


@unittest.skipUnless(notify_service.available(), 'dbus-daemon is not installed')
class FailureTests(Made):
    """A reader that raises (it never does): every method still answers, empty, and the log says what kind of error."""

    def test_a_failure_is_an_empty_answer_and_a_line_in_the_log(self):
        made = self.plain_bus()  # activates nothing: the provider is this process's
        fake = self.application()
        failure = ValueError('solar wombats in /home/someone')
        with patch.object(search_reader, 'database_path', return_value=self.path), \
                patch.object(search_reader, 'search', side_effect=failure), \
                patch.object(search_reader, 'sessions', side_effect=failure), \
                self.assertLogs('src.search_provider', 'WARNING') as logged:
            served = InProcess(made.address).start()
            self.addCleanup(served.stop)
            self.assertEqual(self.initial('solar'), [])
            self.assertEqual(self.subsearch([], 'solar'), [])
            self.assertEqual(self.metas(self.ids['chat']), [])
            self.assertEqual(self.activate(self.ids['chat'], 'solar'), ())
        self.assertEqual(len(logged.output), 4)
        for line in logged.output:
            self.assertIn('ValueError', line)
            for word in ('solar', 'wombats', '/home', self.base):
                self.assertNotIn(word, line)
        # Served as before once the reader answers again; no Open was sent for the failed activation.
        with patch.object(search_reader, 'database_path', return_value=self.path):
            self.assertEqual(self.initial('solar')[-1], self.ids['chat'])
            self.assertEqual(self.activate(self.ids['chat']), ())
            fake.wait_for(lambda calls: calls)
        self.assertEqual([name for _service, name, _arguments in fake.calls], ['Open'])

    def test_the_hidden_option_is_a_positive_number_of_at_most_a_day(self):
        for argv in (['--idle', '0'], ['--idle', '-1'], ['--idle', 'x'], ['--idle', 'inf'], ['--idle', 'nan'],
                     ['--idle', '86401'], ['--idle', '1e30'], ['--help'], ['extra']):
            with self.subTest(argv=argv), patch('sys.stderr'):
                self.assertEqual(provider.main(argv, '0.0-test'), 2)
        self.assertEqual(provider.parse(['--idle', '86400']).idle, provider.MOST_IDLE)
        self.assertEqual(provider.parse([]).idle, provider.IDLE_SECONDS)

    def test_a_query_is_its_first_terms_and_characters(self):
        self.assertEqual(provider.query(['a'] * 40), ' '.join(['a'] * provider.MOST_TERMS))
        self.assertEqual(provider.query(['b' * 1000]), 'b' * provider.LONGEST_QUERY)
        self.assertEqual(provider.query(['solar', 'wind']), 'solar wind')


@unittest.skipUnless(notify_service.available(), 'dbus-daemon is not installed')
class IdleEndTests(Made):
    """At its idle end the provider releases its name, answers what was sent before, then unregisters: a call never
    meets a provider that is going."""

    def watch(self, order, before_release=None):
        real_bus, real_stop = provider.Provider._bus, provider.Provider.stop

        def bus(served, method, parameters):
            if method == 'ReleaseName' and before_release is not None:
                before_release()
            order.append(method)
            return real_bus(served, method, parameters)

        def stop(served):
            order.append('unregistered' if served._registered is not None else 'stopped')
            real_stop(served)
        return patch.object(provider.Provider, '_bus', bus), patch.object(provider.Provider, 'stop', stop)

    def run_until_idle(self, order, before_release=None):
        watched_bus, watched_stop = self.watch(order, before_release)
        with patch.object(search_reader, 'database_path', return_value=self.path), watched_bus, watched_stop:
            served = InProcess(self.address, idle=1).start()
            self.addCleanup(served.stop)
            self.assertEqual(self.initial('solar')[-1], self.ids['chat'])
            served.thread.join(WAIT)
        self.assertFalse(served.thread.is_alive())
        self.assertFalse(self.bus_call('NameHasOwner', GLib.Variant('(s)', (provider.NAME,)), '(b)'))

    def test_the_name_is_released_before_the_object_is_unregistered(self):
        self.plain_bus()
        order: list = []
        self.run_until_idle(order)
        self.assertEqual(order, ['RequestName', 'ReleaseName', 'unregistered'])

    def test_a_call_sent_as_the_idle_end_begins_is_answered(self):
        self.plain_bus()
        order: list = []
        answers: list = []
        context = GLib.MainContext()

        def answered(connection, result, *_args):
            try:
                answers.append(connection.call_finish(result).unpack()[0])
            except GLib.Error as error:
                answers.append(error.message)

        def send():
            # Sent while the provider still owns the name; the bus's answer to `GetId`, on the same connection,
            # comes after it has routed the call, so the call is the provider's before it asks for the release.
            context.push_thread_default()
            try:
                self.conn.call(provider.NAME, provider.PATH, provider.INTERFACE, 'GetInitialResultSet',
                               GLib.Variant('(as)', (['solar'],)), GLib.VariantType.new('(as)'),
                               Gio.DBusCallFlags.NO_AUTO_START, int(WAIT * 1000), None, answered)
            finally:
                context.pop_thread_default()
            self.bus_call('GetId', None, '(s)')
        self.run_until_idle(order, send)
        end = time.monotonic() + WAIT
        while not answers and time.monotonic() < end:
            context.iteration(False)
            time.sleep(0.01)
        self.assertEqual(answers, [[self.ids['comparison'], self.ids['decision'], self.ids['chat']]])
        self.assertEqual(order, ['RequestName', 'ReleaseName', 'unregistered'])


class RefusalTests(unittest.TestCase):
    """A bus that would start a provider is refused, and none is started, unless what it starts has a home and a
    data folder of the test's own and its service folder is a temporary one."""

    def test_each_refusal(self):
        with tempfile.TemporaryDirectory() as base:
            good = {'PATH': '/usr/bin:/bin', 'HOME': os.path.join(base, 'h'), 'XDG_DATA_HOME': os.path.join(base, 'd')}
            cases = {'no environment': (base, None),
                     'no home': (base, {key: value for key, value in good.items() if key != 'HOME'}),
                     'an empty home': (base, {**good, 'HOME': ''}),
                     'no data folder': (base, {key: value for key, value in good.items() if key != 'XDG_DATA_HOME'}),
                     'a relative data folder': (base, {**good, 'XDG_DATA_HOME': 'd'}),
                     'services outside the temporary folder': (str(ROOT / 'data'), good)}
            before = sorted(os.listdir(tempfile.gettempdir()))
            for case, (services, environment) in cases.items():
                with self.subTest(case), \
                        patch.object(notify_service.subprocess, 'Popen', side_effect=AssertionError('started')):
                    with self.assertRaises(ValueError):
                        notify_service.PrivateBus(services=services, environment=environment)
            self.assertEqual(sorted(os.listdir(tempfile.gettempdir())), before)
            notify_service.refused(base, good)  # what the tests give is taken


class InstalledFilesTests(unittest.TestCase):
    """The two files installed for the provider, read as text, and where the build puts them."""

    def read(self, name):
        parser = configparser.ConfigParser(interpolation=None)
        parser.optionxform = str
        parser.read_string((DATA / name).read_text())
        return {section: dict(parser[section]) for section in parser.sections()}

    def test_the_shell_s_file_names_the_desktop_file_the_name_and_the_path(self):
        found = self.read('io.github.jackrabbithanna.Tureen.search-provider.ini')
        desktop = 'io.github.jackrabbithanna.Tureen.desktop'
        self.assertTrue((DATA / (desktop + '.in')).is_file())
        self.assertEqual(found, {'Shell Search Provider': {
            'DesktopId': desktop, 'BusName': provider.NAME, 'ObjectPath': provider.PATH, 'Version': '2'}})

    def test_the_bus_s_file_starts_the_launcher_s_hidden_branch(self):
        found = self.read('io.github.jackrabbithanna.Tureen.SearchProvider.service.in')
        self.assertEqual(found, {'D-BUS Service': {'Name': provider.NAME,
                                                   'Exec': f'@bindir@/tureen {names.SEARCH_PROVIDER}'}})
        self.assertEqual(names.branch([names.SEARCH_PROVIDER]), names.PROVIDER)
        self.assertTrue(provider.NAME.startswith(provider.APP_ID + '.'))

    def test_both_are_installed_where_the_bus_and_the_shell_look(self):
        text = (DATA / 'meson.build').read_text()
        service = text[text.index("input: 'io.github.jackrabbithanna.Tureen.SearchProvider.service.in'"):]
        self.assertIn("install_dir: get_option('datadir') / 'dbus-1' / 'services'", service[:service.index(')\n')])
        shell = text[text.index("install_data('io.github.jackrabbithanna.Tureen.search-provider.ini'"):]
        self.assertIn("install_dir: get_option('datadir') / 'gnome-shell' / 'search-providers'",
                      shell[:shell.index(')\n')])
        # Whatever the switch: neither is inside a condition.
        before = text[:text.index("input: 'io.github.jackrabbithanna.Tureen.SearchProvider.service.in'")]
        self.assertEqual(before.count('\nif '), before.count('\nendif'))


if __name__ == '__main__':
    unittest.main()
