"""The desktop search's provider: GNOME Shell's `org.gnome.Shell.SearchProvider2`, in a small process of its own that
the bus starts by name (`tureen search-provider`, which no help lists).

It answers the Shell from the read-only reader (`search_reader`) alone: it never connects to the daemon, never
builds a window and loads nothing of GTK, the engine or the providers. A result chosen is the session's link handed to
the application's `org.freedesktop.Application.Open`, which starts the window if it is closed; Launch Search only
activates the application. Nothing else is ever called, and nothing it is asked approves or changes anything (C38).
With `search.enabled` off the reader gives nothing, so every answer is empty. Anything that goes wrong is an empty
answer and one line in the log, never an error to the Shell. It ends after `IDLE_SECONDS` with no call (releasing
its name first and answering what was already sent to it, so that a later call starts a new provider), when its bus
goes, or at once when another process owns its name."""
import argparse
import logging
import math
import sys
from collections import OrderedDict
from gettext import gettext as _
from typing import Callable, Dict, List, Optional

from gi.repository import Gio, GLib

from . import search_reader, session_links
from .history import display_chat_title

NAME = 'io.github.jackrabbithanna.Tureen.SearchProvider'
PATH = '/io/github/jackrabbithanna/Tureen/SearchProvider'
INTERFACE = 'org.gnome.Shell.SearchProvider2'
# The application, D-Bus activatable, and the icon the theme has under its id.
APP_ID = 'io.github.jackrabbithanna.Tureen'
APP_PATH = '/io/github/jackrabbithanna/Tureen'
APPLICATION = 'org.freedesktop.Application'
ICON = APP_ID
IDLE_SECONDS = 30.0
# The longest idle time `--idle` takes, and the most of a query read: its first terms, then its first characters.
MOST_IDLE = 86400.0
MOST_TERMS = 16
LONGEST_QUERY = 256
# The most pending events served once the name is released at the idle end.
DRAINED = 1000
# How long a call to the application may take (it may be starting), and how many snippets are remembered.
CALL_SECONDS = 25
REMEMBERED = 100
# As GNOME Shell's `org.gnome.ShellSearchProvider2.xml` has it.
XML = '''<node><interface name="org.gnome.Shell.SearchProvider2">
  <method name="GetInitialResultSet"><arg type="as" name="terms" direction="in"/>
    <arg type="as" name="results" direction="out"/></method>
  <method name="GetSubsearchResultSet"><arg type="as" name="previous_results" direction="in"/>
    <arg type="as" name="terms" direction="in"/><arg type="as" name="results" direction="out"/></method>
  <method name="GetResultMetas"><arg type="as" name="identifiers" direction="in"/>
    <arg type="aa{sv}" name="metas" direction="out"/></method>
  <method name="ActivateResult"><arg type="s" name="identifier" direction="in"/>
    <arg type="as" name="terms" direction="in"/><arg type="u" name="timestamp" direction="in"/></method>
  <method name="LaunchSearch"><arg type="as" name="terms" direction="in"/>
    <arg type="u" name="timestamp" direction="in"/></method>
</interface></node>'''
# What each method answers when it has nothing, or when something went wrong.
EMPTY = {'GetInitialResultSet': '(as)', 'GetSubsearchResultSet': '(as)', 'GetResultMetas': '(aa{sv})'}

_log = logging.getLogger(__name__)


def query(terms: List[str]) -> str:
    """The query the Shell's `terms` make: the first `MOST_TERMS`, joined, cut to `LONGEST_QUERY` characters."""
    return ' '.join(terms[:MOST_TERMS])[:LONGEST_QUERY]


def kind_words(kind: str) -> str:
    """A listed session's kind, in words: the description of a result found by its title."""
    return {'chat': _('Chat'), 'comparison': _('Comparison'), 'conversation': _('Model to Model Conversation'),
            'decision': _('Decision'), 'image': _('Image'), 'agent': _('Agent Run')}.get(kind, '')


class Provider:
    """The provider's object on `connection`, served on the thread's main context when `start` is called (the
    connection's own, as it was made); `quit` is called when its idle time passes with no call, or when the
    connection closes."""

    def __init__(self, connection: Gio.DBusConnection, idle: float, quit: Callable[[], None]):
        self.connection, self.idle, self.quit = connection, idle, quit
        self._registered: Optional[int] = None
        self._timer: Optional[GLib.Source] = None
        self._context: Optional[GLib.MainContext] = None
        self._leaving = False
        self._snippets: 'OrderedDict[str, str]' = OrderedDict()

    def start(self) -> bool:
        """Serve, then own the name, so that the call that started this process is answered. False, with nothing
        served, when the name is another's or cannot be had."""
        self._context = GLib.MainContext.ref_thread_default()
        self.connection.set_exit_on_close(False)
        self.connection.connect('closed', lambda *_args: self.quit())
        info = Gio.DBusNodeInfo.new_for_xml(XML).interfaces[0]
        self._registered = self.connection.register_object(PATH, info, self._called, None, None)
        owned = self._bus('RequestName', GLib.Variant('(su)', (NAME, 4)))  # 4: do not queue; 1: the primary owner
        if owned != 1:
            self.stop()
            return False
        self._wait()
        return True

    def _bus(self, method: str, parameters: GLib.Variant) -> int:
        """The bus's answer to `RequestName` or `ReleaseName`; 0 when it gives none."""
        try:
            return self.connection.call_sync(
                'org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus', method, parameters,
                GLib.VariantType.new('(u)'), Gio.DBusCallFlags.NONE, CALL_SECONDS * 1000, None).unpack()[0]
        except GLib.Error:
            return 0

    def leave(self):
        """At the idle end: the name released, so that the bus sends nothing more here, then what was sent before
        the release answered with the object still served. `stop` unregisters it after."""
        self._leaving = True
        self._bus('ReleaseName', GLib.Variant('(s)', (NAME,)))
        served = 0
        while served < DRAINED and self._context is not None and self._context.pending():
            self._context.iteration(False)
            served += 1

    def stop(self):
        if self._timer is not None:
            self._timer.destroy()
            self._timer = None
        if self._registered is not None:
            self.connection.unregister_object(self._registered)
            self._registered = None

    def _wait(self):
        """The idle time again, from now."""
        if self._timer is not None:
            self._timer.destroy()

        def over(*_args) -> bool:  # PyGObject before 3.52 hands a source's callback its user data
            self._timer = None
            self.leave()
            self.quit()
            return False
        self._timer = GLib.timeout_source_new(max(1, int(self.idle * 1000)))
        self._timer.set_callback(over)
        self._timer.attach(self._context)

    def _called(self, _connection, _sender, _path, _interface, method, parameters, invocation):
        if not self._leaving:
            self._wait()
        reply = None
        try:
            arguments = parameters.unpack()
            if method == 'GetInitialResultSet':
                reply = GLib.Variant('(as)', (self.search(arguments[0]),))
            elif method == 'GetSubsearchResultSet':
                reply = GLib.Variant('(as)', (self.search(arguments[1]),))
            elif method == 'GetResultMetas':
                reply = GLib.Variant('(aa{sv})', (self.metas(arguments[0]),))
            elif method == 'ActivateResult':
                self.activate(arguments[0])
            elif method == 'LaunchSearch':
                self._application('Activate', GLib.Variant('(a{sv})', ({},)))
        except Exception as error:
            # Its kind alone: an error's text may hold the query, a title or a path.
            _log.warning('The search provider answered %s with nothing: %s', method, type(error).__name__)
            reply = GLib.Variant(EMPTY[method], ([],)) if method in EMPTY else None
        invocation.return_value(reply)

    def search(self, terms: List[str]) -> List[str]:
        """The ids of the sessions the reader finds for `terms`, each found again rather than narrowed from a list
        the Shell had; the snippet of each found by its text is kept for its description."""
        found = search_reader.search(query(terms))
        for result in found:
            self._snippets.pop(result.session_id, None)
            if result.snippet:
                self._snippets[result.session_id] = ' '.join(result.snippet.split())
        while len(self._snippets) > REMEMBERED:
            self._snippets.popitem(last=False)
        return [result.session_id for result in found]

    def metas(self, ids: List[str]) -> List[Dict[str, GLib.Variant]]:
        """For each of `ids` that is a listed session's: its title, the snippet of the last search that found it or
        its kind in words, and Tureen's icon. Nothing for any other id."""
        return [{'id': GLib.Variant('s', result.session_id),
                 'name': GLib.Variant('s', display_chat_title(result.title)),
                 'description': GLib.Variant('s', self._snippets.get(result.session_id) or kind_words(result.kind)),
                 'gicon': GLib.Variant('s', ICON)} for result in search_reader.sessions(ids)]

    def activate(self, identifier: str):
        """Open the session `identifier` names in the application, if it is a listed session's; else nothing."""
        if not session_links.SESSION_ID.fullmatch(identifier) or not search_reader.sessions([identifier]):
            return
        # The Shell's terms and timestamp are not passed on: whether the window comes forward is the desktop's.
        self._application('Open', GLib.Variant('(asa{sv})', ([session_links.link(identifier)], {})))

    def _application(self, method: str, parameters: GLib.Variant):
        def done(connection, result, *_args):
            try:
                connection.call_finish(result)
            except GLib.Error as error:
                _log.warning('The search provider could not reach Tureen: %s',
                             Gio.dbus_error_get_remote_error(error) or GLib.quark_to_string(error.domain))
        self.connection.call(APP_ID, APP_PATH, APPLICATION, method, parameters, None, Gio.DBusCallFlags.NONE,
                             CALL_SECONDS * 1000, None, done)


def parse(argv) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog='tureen search-provider', add_help=False)
    # For tests, as the daemon's `--grace`: seconds to stay with no call.
    parser.add_argument('--idle', type=float, default=IDLE_SECONDS, help=argparse.SUPPRESS)
    options = parser.parse_args(argv)
    if not (math.isfinite(options.idle) and 0 < options.idle <= MOST_IDLE):
        parser.error('--idle')
    return options


def main(argv, version: str) -> int:
    """Serve on the session bus until idle, the bus gone or the name another's; the exit status."""
    try:
        options = parse(argv)
    except SystemExit as exit_:
        return 2 if exit_.code else 0
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING, format='%(levelname)s %(name)s: %(message)s')
    try:
        connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except GLib.Error as error:
        _log.warning('The search provider found no session bus: %s', GLib.quark_to_string(error.domain))
        return 1
    loop = GLib.MainLoop()
    provider = Provider(connection, options.idle, loop.quit)
    if not provider.start():
        return 0
    loop.run()
    provider.stop()
    try:
        connection.flush_sync(None)  # a call to the application made just before the end is sent
    except GLib.Error:
        pass
    return 0
