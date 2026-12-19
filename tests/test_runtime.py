"""The runtime: starting and stopping the context and its stores in a process with no window."""
import subprocess
import sys
import tempfile
import threading
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from gi.repository import GLib

from src import runtime as runtime_module
from src.app_context import AppContext
from src.artifact_store import ArtifactDatabase
from src.credentials import CredentialStore
from src.database import DatabaseManager
from src.run_store import RunChange, RunDatabase
from src.engine.lock import FolderInUse
from src.runtime import Runtime
from test_run_store import WORKING, started, status

ROOT = Path(__file__).resolve().parents[1]
FAILED = 'TASK_STATE_FAILED'


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-runtime-')
        self.addCleanup(temp.cleanup)
        self.folder = temp.name
        self.made = []

    def runtime(self):
        """A runtime over the test's folder whose context the test can see, even when start fails."""
        def make(*args, **kwargs):
            self.made.append(AppContext(*args, **kwargs))
            return self.made[-1]
        opening = patch.object(runtime_module, 'AppContext', side_effect=make)
        opening.start()
        self.addCleanup(opening.stop)
        runtime = Runtime(self.folder)
        self.addCleanup(runtime.stop)
        return runtime

    def prepare(self):
        """A folder left by a process that stopped mid-run: a working run, and a file no row names."""
        db = DatabaseManager(str(Path(self.folder) / 'tureen.db'))
        session, run_id, stretch = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
        db.runs.create_session(session, 'chat', 'A session')
        db.runs.start_run(session, run_id, 'chat', {'text': 'Why?'}, status('TASK_STATE_SUBMITTED'))
        db.runs.append_event(run_id, stretch, started(session, stretch), at=1.0, change=RunChange(status(WORKING), WORKING))
        db.close()
        stray_id = str(uuid.uuid4())
        stray = Path(self.folder) / 'artifacts' / stray_id[:2] / stray_id
        stray.parent.mkdir(parents=True)
        stray.write_bytes(b'stray')
        return run_id, stray

    def test_starts_and_stops_with_no_display(self):
        code = ("import sys\n"
                "from src.runtime import Runtime\n"
                "runtime = Runtime(sys.argv[1]).start()\n"
                "writer = runtime.context.storage.writer\n"
                "runtime.stop()\n"
                "assert writer.closed\n"
                "loaded = [m for m in ('gi.repository.Gtk', 'gi.repository.Adw', 'gi.repository.Gdk') if m in sys.modules]\n"
                "assert not loaded, loaded\n")
        result = subprocess.run([sys.executable, '-c', code, self.folder], cwd=ROOT, capture_output=True, text=True,
                                timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_start_passes_its_arguments_and_stop_closes_everything(self):
        credentials, messages = CredentialStore(), []
        runtime = Runtime(self.folder, progress=messages.append, credentials=credentials)
        self.addCleanup(runtime.stop)
        runtime.start()
        context = runtime.context
        self.assertIs(context.credentials, credentials)
        self.assertEqual(context.storage.storage_dir, self.folder)
        runtime.stop()
        self.assertTrue(runtime.stopped)
        self.assertTrue(context.storage.writer.closed)
        self.assertTrue(context.knowledge.closed)
        self.assertTrue(context.services.inference.closed)
        # Stopping again does nothing.
        runtime.stop()

    def test_stop_waits_for_a_kept_command_asked_to_end_just_before_and_ends_it(self):
        """WP-266: a command kept running (one that ignores SIGTERM and ends by itself within eight seconds), asked to
        end as its run was released, is ended by the time the runtime has stopped."""
        from src.tools import runner, running
        from test_runner import ended
        holder = running.Holder()
        held = patch.object(running, '_holder', holder)
        held.start()
        self.addCleanup(held.stop)
        runtime = Runtime(self.folder)
        self.addCleanup(runtime.stop)
        runtime.start()
        name = str(Path(self.folder) / 'deaf.pid')
        commands = running.commands('run', None, lambda: 0)
        ran = runner.run(f"echo $$ > {name}; trap '' TERM; for i in $(seq 80); do sleep 0.1; done", self.folder,
                         seconds=0.3, life=20, keep=lambda one: commands.keep(
                             one, command='deaf', folder=self.folder, where='here', risk=None, report=lambda made: made))
        self.assertTrue(ran.running)
        pid = int(Path(name).read_text())
        running.release('run')
        runtime.stop()
        self.assertTrue(ended(pid), 'The runtime stopped before the command was ended')

    def test_start_closes_interrupted_runs_and_sweeps_the_artifacts_in_order_on_the_writer(self):
        run_id, stray = self.prepare()
        calls = []
        close_interrupted, sweep = RunDatabase.close_interrupted, ArtifactDatabase.sweep
        def closing(store):
            calls.append(('close_interrupted', threading.current_thread().name))
            return close_interrupted(store)
        def sweeping(store):
            calls.append(('sweep', threading.current_thread().name))
            return sweep(store)
        with patch.object(RunDatabase, 'close_interrupted', closing), patch.object(ArtifactDatabase, 'sweep', sweeping):
            runtime = self.runtime().start()
        self.assertEqual([name for name, _thread in calls], ['close_interrupted', 'sweep'])
        self.assertTrue(all(thread.startswith('TureenStorage') for _name, thread in calls), calls)
        runs = runtime.context.storage.db.runs
        self.assertEqual([run['id'] for run in runs.runs_in_state(FAILED)], [run_id])
        self.assertEqual(runs.runs_in_state(WORKING), [])
        self.assertFalse(stray.exists())

    def test_a_failure_in_either_is_a_failed_start_that_can_still_be_stopped(self):
        for target, name in ((RunDatabase, 'close_interrupted'), (ArtifactDatabase, 'sweep')):
            with self.subTest(step=name), patch.object(target, name, side_effect=OSError('disk full')):
                self.made.clear()
                runtime = self.runtime()
                with self.assertRaisesRegex(OSError, 'disk full'):
                    runtime.start()
                with self.assertRaises(RuntimeError):
                    runtime.context
                context, = self.made
                # The writer was left clean, so stopping closes it.
                self.assertIsNone(context.storage.writer.error)
                runtime.stop()
                runtime.stop()
                self.assertTrue(context.storage.writer.closed)
                with self.assertRaises(RuntimeError):
                    runtime.start()

    def test_a_stop_that_fails_lets_go_of_the_data_folder(self):
        runtime = self.runtime().start()
        with patch.object(Runtime, '_settle', side_effect=OSError('disk full')):
            with self.assertRaisesRegex(OSError, 'disk full'):
                runtime.stop()
        self.assertFalse(runtime.stopped)
        again = Runtime(self.folder)
        again.start()  # the folder's lock is free: a retried start is not refused by the first
        again.stop()
        runtime.stop()
        self.assertTrue(runtime.stopped)

    def test_a_second_runtime_on_the_folder_is_refused_while_the_first_runs(self):
        first = self.runtime().start()
        with self.assertRaises(FolderInUse):
            Runtime(self.folder).start()
        first.stop()
        again = Runtime(self.folder).start()
        again.stop()

    def test_a_failed_open_leaves_nothing_to_stop(self):
        runtime = Runtime(self.folder)
        with patch.object(runtime_module, 'AppContext', side_effect=OSError('cannot open')):
            with self.assertRaisesRegex(OSError, 'cannot open'):
                runtime.start()
        runtime.stop()
        self.assertTrue(runtime.stopped)

    def test_it_starts_once_and_is_not_used_before(self):
        runtime = self.runtime()
        with self.assertRaises(RuntimeError):
            runtime.context
        with self.assertRaises(RuntimeError):
            runtime.run()
        runtime.start()
        with self.assertRaises(RuntimeError):
            runtime.start()
        self.assertEqual(len(self.made), 1)
        runtime.stop()
        with self.assertRaises(RuntimeError):
            runtime.start()
        with self.assertRaises(RuntimeError):
            runtime.run()

    def test_stop_waits_for_unsaved_changes(self):
        runtime = self.runtime().start()
        release, saved = threading.Event(), []
        def save():
            release.wait(4)
            saved.append(True)
        runtime.context.storage.submit(save)
        threading.Timer(0.1, release.set).start()
        runtime.stop()
        self.assertEqual(saved, [True])
        self.assertTrue(runtime.context.storage.writer.closed)

    def run_until_quit(self, runtime, quit_after):
        timed_out = []
        def guard():
            timed_out.append(True)
            runtime._end_loop()
            return False
        source = GLib.timeout_add(5000, guard)
        timer = threading.Timer(quit_after, runtime.quit)
        timer.start()
        runtime.run()
        timer.join(5)
        if not timed_out:
            GLib.source_remove(source)
        self.assertEqual(timed_out, [])

    def test_run_returns_after_quit_from_another_thread_and_has_stopped(self):
        runtime = self.runtime().start()
        self.run_until_quit(runtime, 0.1)
        self.assertTrue(runtime.stopped)
        self.assertTrue(runtime.context.storage.writer.closed)
        self.assertTrue(runtime.context.knowledge.closed)

    def test_quit_before_run_ends_it_at_once(self):
        runtime = self.runtime().start()
        runtime.quit()
        self.run_until_quit(runtime, 0)
        self.assertTrue(runtime.stopped)


if __name__ == '__main__':
    unittest.main()
