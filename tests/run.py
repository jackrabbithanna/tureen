import gettext
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
root = Path(sys.argv[1])
sys.path.insert(0, str(root))
sys.path.insert(0, str(root / 'tests'))
with tempfile.TemporaryDirectory(prefix='tureen-tests-') as temp:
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
    from src.window_state import window_settings
    window_state = window_settings()

    class Result(unittest.TextTestResult):
        """Each test starts with the window state at its defaults, whatever an earlier window saved."""
        def stopTest(self, test):
            super().stopTest(test)
            if window_state is not None:
                for key in window_state.props.settings_schema.list_keys():
                    window_state.reset(key)

    suite = unittest.defaultTestLoader.discover(str(root / 'tests'), pattern=os.environ.get('TUREEN_TEST_PATTERN', 'test*.py'))
    result = unittest.TextTestRunner(verbosity=2, resultclass=Result).run(suite)
    required_skips = os.environ.get('TUREEN_REQUIRE_DISPLAY') == '1' and any(
        'display' in reason.lower() for test, reason in result.skipped)
    sys.exit(not result.wasSuccessful() or required_skips)
