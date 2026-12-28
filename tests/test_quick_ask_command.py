"""`tureen quick-ask` (step 8, WP-210): the word the launcher sends to the window's process, which opens quick ask on
the Tureen already running, beside its main window or alone, and ends having printed nothing; or, with none running,
is Tureen with quick ask alone. And the desktop action that the bus starts Tureen for.

Every process runs on a private bus of the test's own (`notify_service.PrivateBus`), which activates nothing but what
a test's own service file names, with the test's own folders (home, data, config, cache, state, runtime: the display's
socket alone is linked into it) and an in-memory settings backend. On that bus the application's own id is owned by a
test double of the application (`quick_ask_app.py`: the real application and its real quick ask window, which
attaches to no daemon and asks no model) and by nothing else, so the real launcher's word is tried unchanged. Every
process ends by itself at a deadline, and one still there at the end is ended by its exact process (a pidfd). Needs a
display and `dbus-daemon`."""
import json
import os
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from gi.repository import Gdk, Gio, GLib

import notify_service
import test_quick_ask as windows
from src.cli import names

ROOT = Path(__file__).resolve().parents[1]
DOUBLE = ROOT / 'tests' / 'quick_ask_app.py'
APP_ID = 'io.github.jackrabbithanna.Tureen'
APP_PATH = '/io/github/jackrabbithanna/Tureen'
WAIT = 30.0
FOLDERS = (('HOME', 'home'), ('XDG_DATA_HOME', 'data'), ('XDG_CONFIG_HOME', 'config'), ('XDG_CACHE_HOME', 'cache'),
           ('XDG_STATE_HOME', 'state'), ('XDG_RUNTIME_DIR', 'runtime'), ('TMPDIR', 'tmp'))
# What the display needs from the environment, passed on as it is. `XAUTHORITY`: an X server that asks for its
# cookie (the build machines' xvfb-run) is told where it is, the children's home being the test's own.
DISPLAY = ('GDK_BACKEND', 'BROADWAY_DISPLAY', 'WAYLAND_DISPLAY', 'DISPLAY', 'XAUTHORITY', 'GSK_RENDERER',
           'GSETTINGS_SCHEMA_DIR', 'TUREEN_TEST_RESOURCE')
# Run in a fresh interpreter: the real launcher, unchanged; what its process loaded and built, written as it ends.
LOADED_SCRIPT = '''import atexit, json, os, runpy, sys
def report():
    from gi.repository import Gtk
    with open(os.environ["QUICK_ASK_LOADED"], "w", encoding="utf-8") as file:
        json.dump({"modules": sorted(name for name in sys.modules if name == "tureen" or name.startswith("tureen.")),
                   "windows": len(Gtk.Window.list_toplevels())}, file)
atexit.register(report)
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
'''


class Process:
    """A process by its exact id, which need not be this test's child (the bus starts one): a pidfd."""

    def __init__(self, pid: int):
        self.pid = pid
        try:
            self.fd = os.pidfd_open(pid)
        except ProcessLookupError:
            self.fd = None  # gone already

    def gone(self, seconds: float = 0.0) -> bool:
        if self.fd is None:
            return True
        poller = select.poll()
        poller.register(self.fd, select.POLLIN)
        return bool(poller.poll(int(seconds * 1000)))

    def end(self):
        if self.fd is None:
            return
        if not self.gone():
            signal.pidfd_send_signal(self.fd, signal.SIGTERM)
            self.gone(WAIT)
        os.close(self.fd)
        self.fd = None


def display_runtime(folder):
    """Link the display's socket, which lies in the runtime folder, into `folder`, the test's own runtime folder."""
    real = GLib.get_user_runtime_dir()
    shown = os.environ.get('BROADWAY_DISPLAY', '')
    names_ = []
    if shown.startswith(':') and shown[1:].isdigit():
        names_.append(f'broadway{int(shown[1:]) + 1}.socket')
    wayland = os.environ.get('WAYLAND_DISPLAY', '')
    if wayland and not os.path.isabs(wayland):
        names_.append(wayland)
    for name in names_:
        if os.path.exists(os.path.join(real, name)):
            os.symlink(os.path.join(real, name), os.path.join(folder, name))


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
@unittest.skipUnless(notify_service.available(), 'dbus-daemon is not installed')
class QuickAskCommandTests(unittest.TestCase):
    def setUp(self):
        self.base = tempfile.mkdtemp(prefix='tqa')
        self.addCleanup(shutil.rmtree, self.base, True)
        self.env = {'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'LANG': 'C.UTF-8', 'PYTHONDONTWRITEBYTECODE': '1',
                    'GSETTINGS_BACKEND': 'memory', 'GTK_A11Y': 'none'}
        self.env.update({key: os.environ[key] for key in DISPLAY if key in os.environ})
        for key, short in FOLDERS:
            self.env[key] = os.path.join(self.base, short)
            os.makedirs(self.env[key], 0o700)
        display_runtime(self.env['XDG_RUNTIME_DIR'])
        self.marker = os.path.join(self.base, 'marker')
        self.launcher = self.make_launcher()
        self.processes: list = []
        # Last: every process ended, the bus with them.
        self.addCleanup(self.end_all)

    def make_launcher(self):
        """`tureen.in` filled in as the build does, beside a `tureen` package that is the source and the build's
        resources (test_cli's way)."""
        package = os.path.join(self.base, 'launcher')
        os.makedirs(package)
        os.symlink(ROOT / 'src', os.path.join(package, 'tureen'))
        os.symlink(os.environ['TUREEN_TEST_RESOURCE'], os.path.join(package, 'tureen.gresource'))
        text = (ROOT / 'src' / 'tureen.in').read_text()
        for key, value in (('@PYTHON@', sys.executable), ('@VERSION@', '0.0-test'), ('@pkgdatadir@', package),
                           ('@localedir@', os.path.join(package, 'locale')),
                           ('@bindir@', os.path.join(self.base, 'no-bin'))):
            text = text.replace(key, value)
        launcher = os.path.join(package, 'launch')
        Path(launcher).write_text(text)
        return launcher

    def bus(self, services=None):
        """The private bus; with `services`, a folder of service files it starts by name, in the test's folders."""
        made = notify_service.PrivateBus(services=services, environment=dict(self.env) if services else None).start()
        self.addCleanup(made.stop)
        self.assertNotEqual(made.address, os.environ.get('DBUS_SESSION_BUS_ADDRESS'))
        self.env['DBUS_SESSION_BUS_ADDRESS'] = made.address
        return made

    def end_all(self):
        left = [each.pid for each in self.processes if not each.gone(WAIT)]
        for each in self.processes:
            each.end()
        self.assertEqual(left, [], 'A process did not end by itself')

    def started(self, *argv):
        """A process of the test's, on the private bus, its output kept in a file of the test's."""
        out = open(os.path.join(self.base, f'out-{len(self.processes)}'), 'w+')
        self.addCleanup(out.close)
        child = subprocess.Popen([sys.executable, *argv], stdin=subprocess.DEVNULL, stdout=out, stderr=out,
                                 cwd=self.base, env=self.env)
        self.processes.append(Process(child.pid))
        self.addCleanup(lambda: child.poll() is None or child.wait(WAIT))
        return child, out

    def events(self):
        try:
            return [json.loads(line) for line in Path(self.marker).read_text().splitlines()]
        except FileNotFoundError:
            return []

    def event(self, name, child=None, out=None):
        """The double's report `name`, once written; it fails, with what the double said, if it never is."""
        end = time.monotonic() + WAIT
        while time.monotonic() < end:
            found = [each for each in self.events() if each['event'] == name]
            if found:
                return found[0]
            if child is not None and child.poll() is not None and not found:
                break
            time.sleep(0.05)
        said = ''
        if out is not None:
            out.seek(0)
            said = out.read()
        self.fail(f'No {name} from the double: {self.events()}\n{said}')

    def word(self):
        """`tureen quick-ask` through the real launcher, unchanged, to its end: (the process, what it loaded)."""
        script = os.path.join(self.base, 'loaded.py')
        Path(script).write_text(LOADED_SCRIPT)
        loaded = os.path.join(self.base, 'loaded.json')
        made = subprocess.run([sys.executable, script, self.launcher, names.QUICK_ASK], stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, cwd=self.base, timeout=WAIT,
                              env={**self.env, 'QUICK_ASK_LOADED': loaded})
        return made, json.loads(Path(loaded).read_text())

    def double_ended(self, child, out):
        try:
            child.wait(WAIT)
        except subprocess.TimeoutExpired:
            pass
        out.seek(0)
        self.assertEqual(child.returncode, 0, out.read())

    def assert_light(self, made, loaded):
        """The word handed over and ended: status 0, nothing printed, no window built, quick ask not loaded: what a
        link's hand-over loads (the application's module, `main`, and what it imports, GTK with it)."""
        self.assertEqual((made.returncode, made.stdout, made.stderr), (0, '', ''))
        self.assertEqual(loaded['windows'], 0)
        # Nor the desktop portal's client for quick ask's key (WP-211): that is the primary's alone.
        for name in ('tureen.quick_ask', 'tureen.chat_run', 'tureen.runtime', 'tureen.storage', 'tureen.database',
                     'tureen.global_shortcut'):
            self.assertNotIn(name, loaded['modules'])
        self.assertIn('tureen.main', loaded['modules'])

    def test_with_tureen_running_and_no_window_the_word_opens_quick_ask_there_alone(self):
        self.bus()
        child, out = self.started(str(DOUBLE), self.marker, 'primary')
        ready = self.event('ready', child, out)
        self.assertEqual((ready['windows'], ready['activated']), ([], 0))
        made, loaded = self.word()
        self.assert_light(made, loaded)
        shown = self.event('quick', child, out)
        self.assertEqual((shown['asked'], shown['activated']), (1, 0))
        self.assertEqual((shown['windows'], shown['quick'], shown['main']), (['QuickAskWindow'], True, False))
        self.assertEqual(shown['pid'], child.pid)
        # Its own attach, which the double refuses: said in words, no daemon reached.
        self.assertIn('a test double attaches nothing', shown['said'])
        self.double_ended(child, out)

    def test_with_a_main_window_the_word_opens_quick_ask_beside_it(self):
        self.bus()
        child, out = self.started(str(DOUBLE), self.marker, 'primary', '--main')
        ready = self.event('ready', child, out)
        self.assertEqual((ready['windows'], ready['activated'], ready['main']), (['TureenWindow'], 1, True))
        made, loaded = self.word()
        self.assert_light(made, loaded)
        shown = self.event('quick', child, out)
        self.assertEqual((shown['asked'], shown['activated']), (1, 1))
        self.assertEqual(shown['windows'], ['QuickAskWindow', 'TureenWindow'])
        self.assertEqual((shown['quick'], shown['main'], shown['beside']), (True, True, True))
        self.double_ended(child, out)

    def test_with_none_running_the_word_starts_tureen_with_quick_ask_alone(self):
        self.bus()
        child, out = self.started(str(DOUBLE), self.marker, 'launch', self.launcher)
        shown = self.event('quick', child, out)
        self.assertEqual((shown['asked'], shown['activated']), (1, 0))
        self.assertEqual((shown['windows'], shown['quick'], shown['main']), (['QuickAskWindow'], True, False))
        self.assertEqual(shown['pid'], child.pid)
        # The word's own process was Tureen, for as long as quick ask was open, and ended with 0 when it closed.
        self.double_ended(child, out)
        out.seek(0)
        self.assertEqual(out.read(), '')

    def test_the_desktop_action_the_bus_starts_tureen_for_opens_quick_ask_alone(self):
        # As a launcher activates the desktop action of a D-Bus activatable application: `ActivateAction` on the
        # application's name, which the bus starts from its service file (here the double, as a service).
        services = os.path.join(self.base, 'services')
        os.makedirs(services)
        Path(services, APP_ID + '.service').write_text(
            f'[D-BUS Service]\nName={APP_ID}\nExec={sys.executable} {DOUBLE} {self.marker} primary\n')
        made = self.bus(services)
        flags = Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION
        connection = Gio.DBusConnection.new_for_address_sync(made.address, flags, None, None)
        self.addCleanup(lambda: connection.is_closed() or connection.close_sync(None))
        connection.call_sync(APP_ID, APP_PATH, 'org.freedesktop.Application', 'ActivateAction',
                             GLib.Variant('(sava{sv})', (names.QUICK_ASK, [], {})), None, Gio.DBusCallFlags.NONE,
                             int(WAIT * 1000), None)
        ready = self.event('ready')
        self.processes.append(Process(ready['pid']))
        shown = self.event('quick')
        self.assertEqual((shown['asked'], shown['activated']), (1, 0))
        self.assertEqual((shown['windows'], shown['quick'], shown['main']), (['QuickAskWindow'], True, False))
        self.assertEqual(shown['pid'], ready['pid'])


class PlanCommandTests(windows.QuickCase):
    def test_plan_command_opens_and_focuses_without_sending(self):
        self.plan()
        self.assertEqual(self.app.quick_ask_from_command(), 0)
        quick = self.app.quick
        windows.pump_until(lambda: quick.plan_use and quick.plan_use.using.get_mapped()
                           and windows.SLUG in quick.plan_use.using.words.get_text(), timeout=windows.WAIT)
        self.assertEqual(self.app.quick_ask_from_command(), 0)
        self.assertIs(self.app.quick, quick)
        self.assertIsNone(self.app.main_window())
        self.read_key.assert_not_called()
        self.sent.assert_not_called()
        self.assertEqual(self.quick_sessions(), [])
        quick.close()
        self.gone(quick)


if __name__ == '__main__':
    unittest.main()
