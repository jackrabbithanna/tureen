import faulthandler
import gettext
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest

sys.dont_write_bytecode = True
# A run ended by a fault (a segfault inside GTK, say) says what every thread was doing; without this it ends with nothing said.
faulthandler.enable(all_threads=True)
root = Path(sys.argv[1])
sys.path.insert(0, str(root))
sys.path.insert(0, str(root / 'tests'))
with tempfile.TemporaryDirectory(prefix='tureen-tests-', ignore_cleanup_errors=True) as temp:
    import runner_home
    runner_home.take(temp)
    os.environ['XDG_DATA_HOME'] = temp
    os.environ['XDG_CONFIG_HOME'] = temp
    # Settings live in memory only, never in the user's dconf; the schema is the one compiled into the build.
    os.environ['GSETTINGS_BACKEND'] = 'memory'
    os.environ['GSETTINGS_SCHEMA_DIR'] = str(Path(sys.argv[2]).resolve().parents[1] / 'data')
    gettext.install('tureen')
    import gi
    gi.require_version('Gtk', '4.0')
    gi.require_version('Adw', '1')
    from gi.repository import Gio, Gtk, Adw
    # Named for a test that starts a process of the application's own (`test_window_imports`).
    os.environ['TUREEN_TEST_RESOURCE'] = str(Path(sys.argv[2]).resolve())
    resource = Gio.Resource.load(sys.argv[2])
    resource._register()
    Gtk.init()
    Adw.init()
    if os.environ.get('TUREEN_REQUIRE_DISPLAY') == '1':
        from gi.repository import Gdk
        if Gdk.Display.get_default() is None:
            raise RuntimeError('Required GTK display is unavailable')
    # The tests run in the Flatpak's build folder, which has the sandbox's file: not in the Flatpak (CF4) unless a test
    # says it is, with a file of its own (`flatpak.FLATPAK_INFO`).
    from src import flatpak
    flatpak.FLATPAK_INFO = os.path.join(temp, 'no-flatpak-info')
    runner_home.no_system_skills()
    runner_home.no_builtin_skills()
    from src.window_state import window_settings
    window_state = window_settings()

    # Seconds by test file, for the list the run ends with: meson's log gives one time for the suite whole.
    spent = {}
    mark = [time.monotonic()]
    # A test at work longer than this hangs: the run ends there, with what every thread was doing, not at meson's limit
    # an hour later with nothing said.
    hung = float(os.environ.get('TUREEN_TEST_HUNG', 600))

    class Result(unittest.TextTestResult):
        """Each test starts with the window state at its defaults, whatever an earlier window saved."""
        def startTest(self, test):
            super().startTest(test)
            faulthandler.dump_traceback_later(hung, exit=True)

        def stopTest(self, test):
            faulthandler.cancel_dump_traceback_later()
            super().stopTest(test)
            if window_state is not None:
                for key in window_state.props.settings_schema.list_keys():
                    window_state.reset(key)
            # From the test before's end, so that a class's and a module's own setting up count for their file.
            now = time.monotonic()
            name = type(test).__module__
            spent[name] = spent.get(name, 0.0) + now - mark[0]
            mark[0] = now

    # One glob of files, or several with spaces between.
    suite = unittest.TestSuite(child for pattern in os.environ.get('TUREEN_TEST_PATTERN', 'test*.py').split()
                               for child in unittest.defaultTestLoader.discover(str(root / 'tests'), pattern=pattern))
    # One part of the suite, where CI runs it as several jobs; every file is in exactly one part (`suite_parts`).
    if os.environ.get('TUREEN_TEST_PART'):
        import suite_parts
        try:
            part, parts = suite_parts.parse(os.environ['TUREEN_TEST_PART'])
        except ValueError as error:
            sys.exit(str(error))
        suite, kept, names = suite_parts.select(suite, part, parts)
        sys.stderr.write(f'Part {part} of {parts}: {len(kept)} of {len(names)} test files\n')
    # Only the tests named, where a few of a long file are wanted (`suite_parts.named`); none found is a mistake.
    if os.environ.get('TUREEN_TEST_NAMES'):
        import suite_parts
        asked = os.environ['TUREEN_TEST_NAMES']
        suite, found = suite_parts.named(suite, suite_parts.words(asked))
        if not found:
            sys.exit(f'TUREEN_TEST_NAMES is "{asked}": no test has such a name')
        sys.stderr.write(f'Named tests: {found}\n')
    mark[0] = time.monotonic()
    result = unittest.TextTestRunner(verbosity=2, resultclass=Result).run(suite)
    slowest = sorted(spent.items(), key=lambda item: item[1], reverse=True)
    if len(spent) > 1:
        sys.stderr.write('Seconds by test file, the slowest first:\n')
        sys.stderr.write(''.join(f'{seconds:9.1f}  {name}\n' for name, seconds in slowest))
    required_skips = os.environ.get('TUREEN_REQUIRE_DISPLAY') == '1' and any(
        'display' in reason.lower() for test, reason in result.skipped)
    sys.exit(not result.wasSuccessful() or required_skips)
