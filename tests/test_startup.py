"""The start-up window: the window's engine reached on a thread of its own, and why it could not be, with Retry."""
import json
import os
import tempfile
import threading
import time
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import patch
from gi.repository import Adw, Gdk, Gio, GLib
from src import startup
from src.engine import attach
from src.engine.errors import VersionNotSupportedError
from src.window_context import OtherVersion, engine_of
from test_ui import pump_until


def pump(seconds):
    """Run the main loop for a while, whatever happens in it."""
    end = time.monotonic() + seconds
    pump_until(lambda: time.monotonic() >= end, timeout=seconds + 1)


class Opened:
    """What `open_context` hands the start-up window: a context with a directory to load, closed if let go."""

    def __init__(self):
        self.loaded = self.closed = False
        self.directory = SimpleNamespace(ensure_loaded=self.load)

    def load(self):
        self.loaded = True

    def close(self):
        self.closed = True


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK smoke tests require a display')
class StartupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app = Adw.Application(application_id='io.github.jackrabbithanna.Tureen.Test' + uuid.uuid4().hex,
                                   flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.window = None
        self.ready = []

    def tearDown(self):
        if self.window:
            self.window.destroy()

    def open_window(self, open_context):
        self.window = startup.StartupWindow(self.app, open_context, self.ready.append, data=self.temp.name)
        self.window.present()
        return self.window

    def test_attaching_happens_off_the_main_thread_and_a_long_wait_is_said(self):
        started, release = threading.Event(), threading.Event()
        main_thread = threading.get_ident()
        opened = Opened()

        def opening():
            self.assertNotEqual(threading.get_ident(), main_thread)
            started.set()
            release.wait(4)
            return opened
        with patch.object(startup, 'SLOW_SECONDS', 0):
            window = self.open_window(opening)
            try:
                pump_until(lambda: started.is_set() and window.page.get_description() == 'Still opening the database…')
                self.assertTrue(window.busy)
                self.assertEqual(self.ready, [])
            finally:
                release.set()
            pump_until(lambda: not window.busy)
        self.assertEqual(self.ready, [opened])
        self.assertTrue(opened.loaded)
        self.assertFalse(opened.closed)

    def test_what_the_daemon_says_it_does_is_shown_and_the_generic_line_only_without_it(self):
        started, release = threading.Event(), threading.Event()

        def opening():
            started.set()
            release.wait(4)
            raise TimeoutError('slow')
        with patch.object(startup, 'SLOW_SECONDS', 1):
            window = self.open_window(opening)
            try:
                pump_until(started.is_set)
                window.show_progress('Upgrading the database to version 20…')
                pump_until(lambda: window.page.get_description() == 'Upgrading the database to version 20…')
                pump(1.3)  # the slow line's timer has passed: it says nothing over it
                self.assertEqual(window.page.get_description(), 'Upgrading the database to version 20…')
            finally:
                release.set()
            pump_until(lambda: not window.busy)

    def test_the_closing_of_another_builds_service_is_shown(self):
        # The words as `engine_of` says them, over a daemon that then refuses.
        words = 'Another build of Tureen 0.0-test is running: closing its background service…'
        connection = SimpleNamespace(server={'serverInfo': {'version': '0.0-test'}, 'build': 'aaaa1111'})
        engine = SimpleNamespace(connection=connection, close=lambda: None)
        release = threading.Event()

        def held(*args, **named):
            release.wait(4)
            raise attach.TakeOverFailed('0.0-test', True)
        with patch.object(attach, 'BUILD', 'bbbb2222'), patch('src.engine.client.attached', return_value=engine), \
                patch('src.window_context.take_over', held):
            window = self.open_window(lambda: engine_of(
                '0.0-test', progress=lambda said: GLib.idle_add(lambda: self.window.show_progress(said))))
            try:
                pump_until(lambda: window.page.get_description() == words)
            finally:
                release.set()
            pump_until(lambda: not window.busy)

    def test_a_retry_is_not_told_the_last_attempts_slow_line(self):
        release = threading.Event()
        attempts = []

        def opening():
            attempts.append(True)
            if len(attempts) == 1:
                raise TimeoutError('slow')
            release.wait(4)
            return Opened()
        with patch.object(startup, 'SLOW_SECONDS', 1):
            window = self.open_window(opening)
            pump_until(lambda: not window.busy)
        with patch.object(startup, 'SLOW_SECONDS', 5):
            window.retry.emit('clicked')
            try:
                pump(1.5)  # past the first attempt's timer
                self.assertEqual(window.page.get_description(), 'Checking the database…')
            finally:
                release.set()
            pump_until(lambda: not window.busy)

    def refusals(self):
        """Each way attaching is refused, with what the window must say of it."""
        record = os.path.join(self.temp.name, 'recorded')
        os.makedirs(record)
        with open(attach.failure_path(record), 'w', encoding='utf-8') as file:
            json.dump({'message': 'The database is damaged.', 'backupPath': '/tmp/recovery.bak'}, file)
        return [
            (attach.NoRuntimeFolder('no folder'), self.temp.name, 'Could Not Start Tureen', 'XDG_RUNTIME_DIR'),
            (attach.WrongDataFolder('another'), self.temp.name, 'Could Not Start Tureen', 'another data folder'),
            (attach.DaemonFailed(5), self.temp.name, 'Could Not Start Tureen', 'Another Tureen engine is using'),
            (attach.DaemonFailed(1), record, 'Could Not Open the Database', 'Database backup: /tmp/recovery.bak'),
            (attach.DaemonFailed(1), self.temp.name, 'Could Not Start Tureen', 'daemon.log'),
            (OtherVersion('0.20.0', '0.21.0'), self.temp.name, 'Could Not Start Tureen',
             'Tureen 0.20.0 is still running in the background. Wait until its work ends'),
            (OtherVersion('0.22.0', '0.21.0'), self.temp.name, 'Could Not Start Tureen',
             'Tureen was updated to version 0.22.0 while this window was open. Close Tureen and start it again.'),
            (OtherVersion('0.21.0-dev', '0.21.0'), self.temp.name, 'Could Not Start Tureen',
             'Tureen 0.21.0-dev is running in the background, and which version is the later cannot be told.'),
            (attach.TakeOverFailed('0.20.0', False, 40.0), self.temp.name, 'Could Not Start Tureen',
             'Tureen 0.20.0 is still running in the background and did not exit to make way for this version '
             'within 40 seconds.'),
            (VersionNotSupportedError('protocol'), self.temp.name, 'Could Not Start Tureen', 'Another version'),
            (TimeoutError('slow'), self.temp.name, 'Could Not Start Tureen', 'did not answer in time'),
        ]

    def test_each_refusal_says_why_and_retry_attaches_again(self):
        for error, data, title, said in self.refusals():
            with self.subTest(error=type(error).__name__, said=said):
                def refused(error=error):
                    raise error
                self.window = startup.StartupWindow(self.app, refused, self.ready.append, data=data)
                self.window.present()
                pump_until(lambda: not self.window.busy)
                self.assertEqual(self.window.page.get_title(), title)
                self.assertIn(said, self.window.page.get_description())
                self.assertNotIn('Traceback', self.window.page.get_description())
                self.assertTrue(self.window.retry.get_visible())
                self.assertEqual(self.ready, [])
                self.window.destroy()
        opened, attempts = Opened(), []

        def second_time():
            attempts.append(True)
            if len(attempts) == 1:
                raise TimeoutError('slow')
            return opened
        window = self.open_window(second_time)
        pump_until(lambda: not window.busy)
        window.retry.emit('clicked')
        pump_until(lambda: not window.busy)
        self.assertEqual(self.ready, [opened])

    def test_closing_while_attaching_closes_at_once_and_lets_go_of_the_context(self):
        started, release = threading.Event(), threading.Event()
        opened = Opened()
        threads = []

        def opening():
            threads.append(threading.current_thread())
            started.set()
            release.wait(4)
            return opened
        window = self.open_window(opening)
        quit_asked = []
        self.app.main_window = lambda: None  # as the application has, with no main window yet
        try:
            with patch.object(self.app, 'quit', lambda: quit_asked.append(True)):
                pump_until(started.is_set)
                window.close()
                self.assertTrue(window.closing)
                self.assertFalse(window.get_visible())
                # The application quits at once; the thread attaching does not hold the process.
                pump_until(lambda: quit_asked)
                self.assertTrue(threads[0].daemon)
        finally:
            release.set()
        pump_until(lambda: opened.closed)
        self.assertEqual(self.ready, [])


if __name__ == '__main__':
    unittest.main()
