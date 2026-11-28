import tempfile
import threading
import unittest
import uuid
from unittest.mock import patch
from gi.repository import Adw, Gdk, Gio
from src import runtime, startup
from src.database import DatabaseUpgradeError
from src.app_context import AppContext
from test_ui import pump_until


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK smoke tests require a display')
class StartupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = Adw.Application(application_id='io.github.jackrabbithanna.Tureen.Test' + uuid.uuid4().hex,
                                   flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.window = None
        self.context = None
        self.ready = []

    def tearDown(self):
        if self.window:
            self.window.destroy()
        for opened in self.ready:  # a runtime handed over is the test's to stop, with its engine
            opened.stop()
        if self.context and not self.ready:
            self.context.shutdown()
        self.temp.cleanup()

    def test_open_happens_off_main_thread_and_reports_progress(self):
        started, release = threading.Event(), threading.Event()
        main_thread = threading.get_ident()
        def opening(storage_dir=None, progress=None, credentials=None):
            self.assertNotEqual(threading.get_ident(), main_thread)
            progress('Checking saved vectors')
            started.set()
            release.wait(4)
            self.context = AppContext(self.temp.name, progress=progress)
            return self.context
        ready = self.ready
        with patch.object(runtime, 'AppContext', side_effect=opening):
            self.window = startup.StartupWindow(self.app, ready.append)
            self.window.present()
            try:
                pump_until(lambda: started.is_set() and self.window.page.get_description() == 'Checking saved vectors')
                self.assertTrue(self.window.busy)
                self.assertEqual(ready, [])
            finally:
                release.set()
            pump_until(lambda: not self.window.busy)
        self.assertEqual([opened.context for opened in ready], [self.context])

    def test_error_shows_backup_and_retry_does_not_replace_database(self):
        ready = self.ready
        def opening(storage_dir=None, progress=None, credentials=None):
            self.context = AppContext(self.temp.name, progress=progress)
            return self.context
        with patch.object(runtime, 'AppContext', side_effect=DatabaseUpgradeError('disk full', '/tmp/recovery.bak')):
            self.window = startup.StartupWindow(self.app, ready.append)
            self.window.present()
            pump_until(lambda: not self.window.busy)
        self.assertTrue(self.window.retry.get_visible())
        self.assertIn('/tmp/recovery.bak', self.window.page.get_description())
        self.assertEqual(ready, [])
        with patch.object(runtime, 'AppContext', side_effect=opening):
            self.window.retry.emit('clicked')
            pump_until(lambda: not self.window.busy)
        self.assertEqual([opened.context for opened in ready], [self.context])

    def test_close_during_upgrade_waits_and_disposes_context(self):
        started, release = threading.Event(), threading.Event()
        def opening(storage_dir=None, progress=None, credentials=None):
            started.set()
            release.wait(4)
            self.context = AppContext(self.temp.name, progress=progress)
            return self.context
        ready = self.ready
        with patch.object(runtime, 'AppContext', side_effect=opening):
            self.window = startup.StartupWindow(self.app, ready.append)
            self.window.present()
            try:
                pump_until(started.is_set)
                self.window.close()
                self.assertTrue(self.window.closing)
                self.assertTrue(self.window.busy)
            finally:
                release.set()
            pump_until(lambda: not self.window.busy)
        self.assertEqual(ready, [])
        self.assertTrue(self.context.storage.writer.closed)
        self.assertTrue(self.context.knowledge.closed)
