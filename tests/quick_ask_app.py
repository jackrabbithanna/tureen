"""A test double of the application for `tureen quick-ask` (WP-210), run as a process of its own on the test's private
bus (`notify_service.PrivateBus`) by `test_quick_ask_command`: the real `TureenApplication` and its real quick ask
window, under the application's own id on that bus, which only the test's processes reach. It writes what it saw to
MARKER, one JSON object a line, and ends by itself: once quick ask has been shown and closed, or at its deadline.

    quick_ask_app.py MARKER primary           Tureen already running, as `tureen --gapplication-service` starts it
                                              (no window), as the bus does for a desktop action
    quick_ask_app.py MARKER primary --main    Tureen running with its main window, over an engine in process in a
                                              folder of the test's (the providers scripted)
    quick_ask_app.py MARKER launch LAUNCHER   the launcher itself, as `LAUNCHER quick-ask`, its application this double

With no main window, quick ask's attach is refused at once (`REFUSED`), so it says so in words: no daemon is reached.
Nothing is sent to a model. `quick_ask` and `do_activate` are counted."""
import json
import os
import runpy
import sys
import tempfile
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# How long it may live, whatever happens; a last resort ends it a little after.
DEADLINE = 60
REFUSED = 'a test double attaches nothing'


def report(marker, **fields):
    with open(marker, 'a', encoding='utf-8') as file:
        file.write(json.dumps(fields) + '\n')


def resources():
    import gi
    gi.require_version('Gtk', '4.0')
    gi.require_version('Adw', '1')
    from gi.repository import Gio
    Gio.Resource.load(os.environ['TUREEN_TEST_RESOURCE'])._register()


def doubled(main, marker, open_context=None):
    """`main.TureenApplication` counting `quick_ask` and `do_activate`, reporting quick ask once it is shown, then
    closing it and ending."""
    from gi.repository import GLib

    def refused():
        raise RuntimeError(REFUSED)

    class Double(main.TureenApplication):
        def __init__(self, *args, **named):
            super().__init__(*args, **named)
            self.open_context = open_context or refused
            self.asked = self.activated = 0
            GLib.timeout_add_seconds(DEADLINE, lambda: self.quit() or False)

        def do_activate(self):
            self.activated += 1
            super().do_activate()

        def quick_ask(self, *args):
            self.asked += 1
            super().quick_ask(*args)
            if self.asked == 1:
                GLib.timeout_add(50, self._shown)

        def state(self, event):
            main_window = self.main_window()
            quick = self.quick
            return dict(event=event, pid=os.getpid(), asked=self.asked, activated=self.activated,
                        windows=sorted(type(window).__name__ for window in self.get_windows()),
                        main=main_window is not None and main_window.get_mapped(),
                        quick=quick is not None and quick.get_mapped(),
                        beside=quick is not None and main_window is not None and quick.context is main_window.context,
                        said=quick.status_label.get_text() if quick is not None else '')

        def _shown(self):
            quick = self.quick
            if quick is None or not quick.get_mapped() or quick._attaching:
                return True
            report(marker, **self.state('quick'))
            quick.close()
            GLib.timeout_add(50, self._closed)
            return False

        def _closed(self):
            if self.quick is not None:
                return True
            self.quit()
            return False
    return Double


def primary(marker, with_main):
    sys.path[:0] = [ROOT, os.path.join(ROOT, 'tests')]
    resources()
    from gi.repository import GLib
    from src import main
    runtime = None
    if with_main:
        from provider_fixture import provider_patch
        import runner_home
        from src.runtime import Runtime
        runner_home.skills_of_a_child()
        for name, value in [('list_models', ['test']), ('show_model', {'capabilities': ['completion']}),
                            ('list_decision_models', []), ('list_image_models', []), ('running', [])]:
            provider_patch(name, return_value=value).start()
        provider_patch('chat', side_effect=AssertionError('a model was asked')).start()
        runtime = Runtime(tempfile.mkdtemp(dir=os.environ['XDG_DATA_HOME'])).start()
    app = doubled(main, marker, runtime.window_context if runtime else None)('0.0-test')

    def ready():
        if with_main and (app.main_window() is None or not app.main_window().get_mapped()):
            return True
        report(marker, **app.state('ready'))
        return False

    def started(*args):
        GLib.timeout_add(50, ready)
        if not with_main:
            app.hold()  # as a service: until quick ask has come and gone
    app.connect('startup', started)
    status = app.run([sys.argv[0]] if with_main else [sys.argv[0], '--gapplication-service'])
    if runtime is not None:
        runtime.stop()
    return status


def launch(marker, launcher):
    package = os.path.dirname(launcher)
    sys.path.insert(1, package)  # where the launcher looks: its `tureen` is this checkout's `src`
    resources()
    from tureen import main
    main.TureenApplication = doubled(main, marker)
    sys.argv = [launcher, 'quick-ask']
    runpy.run_path(launcher, run_name='__main__')  # ends with the launcher's own exit status


if __name__ == '__main__':
    last = threading.Timer(DEADLINE + 15, lambda: os._exit(3))
    last.daemon = True
    last.start()
    marker, mode = sys.argv[1], sys.argv[2]
    if mode == 'primary':
        sys.exit(primary(marker, '--main' in sys.argv[3:]))
    launch(marker, sys.argv[3])
