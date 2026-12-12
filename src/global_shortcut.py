"""Quick ask's key through the desktop's Global Shortcuts portal (step 8, WP-211): one shortcut, `quick-ask`, which
the desktop binds to a key the user chooses in its own dialog and reports as pressed, with an activation token, for
as long as the session that asked for it lives. Headless: Gio's D-Bus and no toolkit.

What the trial of 2026-12-11 found, and what follows here. The session is the connection's, so the key reaches Tureen
only while it runs; a new session has no shortcut until it asks again, and asking for one the desktop remembers is
answered at once with no dialog. A session asked to bind is asked once: one whose bind does not end bound is closed
and forgotten, so that a late answer to a dialog left open binds nothing Tureen listens to, and the next bind makes a
new session. Natively the portal knows Tureen by the id the host registry is given, which must be
the connection's first call to the portal: so the client makes a connection of its own (`address`, by default the
session bus's) and registers on it before anything else; in the Flatpak the sandbox's id is used and nothing is
registered. Whether the portal offers the interface is read from the object's introspection, never from its version
(which reads 1 though later methods are there). Every call is made with `NO_AUTO_START`, after the portal's name is
found owned: nothing is started where there is no portal.

Nothing blocks: every call is Gio's asynchronous one on the default main context, each with a deadline
(`CALL_SECONDS`), the dialog's answer with a long one of its own (`DIALOG_SECONDS`, the user choosing a key), and
every callback comes on the main loop. None comes after `close`."""
import itertools
import logging
import os
from gettext import gettext as _
from typing import Any, Callable, Optional

from gi.repository import Gio, GLib

from . import flatpak
from .notifications import session_address

log = logging.getLogger(__name__)

SHORTCUT = 'quick-ask'
TRIGGER = 'CTRL+ALT+q'
PORTAL = 'org.freedesktop.portal.Desktop'
PATH = '/org/freedesktop/portal/desktop'
SHORTCUTS = 'org.freedesktop.portal.GlobalShortcuts'
REQUEST = 'org.freedesktop.portal.Request'
SESSION = 'org.freedesktop.portal.Session'
REGISTRY = 'org.freedesktop.host.portal.Registry'
INTROSPECTABLE = 'org.freedesktop.DBus.Introspectable'
BUS = ('org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus')
CALL_SECONDS = 10.0
DIALOG_SECONDS = 300.0
# How a bind ended: `done(state, words)`, the words the desktop's for the key when bound, an error's when failed.
BOUND, CANCELLED, FAILED, NO_ANSWER = 'bound', 'cancelled', 'failed', 'no-answer'


def _words(error: GLib.Error) -> str:
    """An error's own words, without the D-Bus error's name that GDBus puts before them."""
    remote = Gio.DBusError.get_remote_error(error)
    words = error.message or ''
    if remote and words.startswith(f'GDBus.Error:{remote}: '):
        words = words[len(f'GDBus.Error:{remote}: '):]
    return words or _('Error occurred.')


class GlobalShortcut:
    """The portal's client for quick ask's one shortcut, on a connection of its own to the bus at `address` (None:
    the session bus's; '' none at all). `available(done)` says whether the portal offers global shortcuts;
    `bind(done, parent)` asks for the shortcut, in a session made for it (kept while bound); `activated(token)` is called when the key is
    pressed; `unbind` closes the session, so that the key stops arriving; `close` ends it all. `trigger` is the key
    as the desktop words it while bound."""

    def __init__(self, address: Optional[str] = None, app_id: str = flatpak.APP_ID,
                 activated: Optional[Callable[[Optional[str]], Any]] = None, dialog_seconds: float = DIALOG_SECONDS,
                 call_seconds: float = CALL_SECONDS):
        self.address, self.app_id, self.activated = address, app_id, activated
        self.dialog_seconds, self.call_seconds = dialog_seconds, call_seconds
        self.trigger: Optional[str] = None
        self.offered = False  # once the portal has been seen to offer the interface
        self.closed = False
        self._bus: Any = None
        self._connecting = False
        self._preparing = False
        self._registered = False
        self._waiting: list = []  # what waits for the connection, registered: then(words of why not, or None)
        self._session: Optional[str] = None
        self._binding: list = []  # the callbacks of the bind in flight
        self._round = 0  # raised by `unbind` and `close`: what was asked before is answered no more
        self._requests: list = []
        self._activations: Optional[int] = None
        self._tokens = itertools.count(1)

    # The connection, made and registered once.

    def _ready(self, then: Callable[[Optional[str]], Any]):
        if self.closed:
            return
        if self._bus is not None and self._registered:
            then(None)
            return
        self._waiting.append(then)
        if self._bus is None and not self._connecting:
            self._connect()
        elif self._bus is not None and not self._preparing:
            self._prepare()

    def _flush(self, words: Optional[str]):
        waiting, self._waiting = self._waiting, []
        for then in waiting:
            if not self.closed:
                then(words)

    def _connect(self):
        address = session_address() if self.address is None else self.address
        if not address:
            self._flush(_('The desktop offers no global shortcuts.'))
            return
        self._connecting = True
        cancel = Gio.Cancellable()
        timer = GLib.timeout_add(int(self.call_seconds * 1000), lambda *args: cancel.cancel() or False)
        flags = Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION

        def made(_source, result):
            if not cancel.is_cancelled():
                GLib.source_remove(timer)
            self._connecting = False
            try:
                bus = Gio.DBusConnection.new_for_address_finish(result)
            except GLib.Error as error:
                log.info('No session bus for the global shortcut: %s', error.message)
                self._flush(_('The desktop offers no global shortcuts.'))
                return
            if self.closed:
                bus.close(None, None, None)
                return
            bus.set_exit_on_close(False)
            self._bus = bus
            self._activations = bus.signal_subscribe(PORTAL, SHORTCUTS, 'Activated', PATH, None,
                                                     Gio.DBusSignalFlags.NONE, self._activated)
            self._prepare()
        Gio.DBusConnection.new_for_address(address, flags, None, cancel, made)

    def _prepare(self):
        """The portal's name owned (nothing started), then natively the host registry told the application's id,
        as the connection's first call to the portal; refused, it is logged and the rest tried all the same."""
        self._preparing = True

        def owned(found, words):
            if self.closed:
                return
            if words is not None or not found[0]:
                self._preparing = False
                self._flush(_('The desktop offers no global shortcuts.'))
                return
            if flatpak.in_flatpak():
                registered(None, None)
                return
            self._call(REGISTRY, PATH, 'Register', GLib.Variant('(sa{sv})', (self.app_id, {})), None, registered)

        def registered(_found, words):
            if words is not None:
                log.warning('The host registry refused %s: %s', self.app_id, words)
            self._preparing = False
            self._registered = True
            self._flush(None)
        self._call(BUS[2], BUS[1], 'NameHasOwner', GLib.Variant('(s)', (PORTAL,)), '(b)', owned, name=BUS[0])

    def _call(self, interface: str, path: str, method: str, parameters, reply: Optional[str],
              then: Callable, name: str = PORTAL):
        """One call, never starting a name, for at most `call_seconds`: then((values), None) or then(None, words).
        Nothing is called on once closed."""
        def finished(bus, result):
            try:
                found = bus.call_finish(result)
            except GLib.Error as error:
                if not self.closed:
                    then(None, _words(error))
                return
            if not self.closed:
                then(found.unpack() if found is not None else (), None)
        self._bus.call(name, path, interface, method, parameters, GLib.VariantType.new(reply) if reply else None,
                       Gio.DBusCallFlags.NO_AUTO_START, int(self.call_seconds * 1000), None, finished)

    def _request(self, method: str, parameters: Callable[[str], Any], seconds: float, answered: Callable):
        """A portal request, whose answer comes as its `Response` signal, watched for before it is asked on the path
        made from this connection's name and the token, and on the handle returned if that differs. answered(code,
        results), answered(FAILED, words) or answered(NO_ANSWER, None) after `seconds`."""
        bus = self._bus
        token = f'tureen{os.getpid()}_{next(self._tokens)}'
        sender = bus.get_unique_name()[1:].replace('.', '_')
        expected = f'{PATH}/request/{sender}/{token}'
        request: dict = {'watching': [], 'timer': None, 'done': False}

        def finish(code, value):
            if request['done']:
                return
            request['done'] = True
            self._forget(request)
            if not self.closed:
                answered(code, value)

        def response(_bus, _sender, _path, _interface, _signal, values):
            code, results = values.unpack()
            finish(code, results)

        def watch(path):
            request['watching'].append(bus.signal_subscribe(PORTAL, REQUEST, 'Response', path, None,
                                                            Gio.DBusSignalFlags.NONE, response))

        def expired(*args):
            request['timer'] = None
            finish(NO_ANSWER, None)
            return False

        def replied(found, words):
            if words is not None:
                finish(FAILED, words)
            elif found[0] != expected and not request['done']:
                watch(found[0])
        watch(expected)
        request['timer'] = GLib.timeout_add(int(seconds * 1000), expired)
        self._requests.append(request)
        self._call(SHORTCUTS, PATH, method, parameters(token), '(o)', replied)

    def _forget(self, request: dict):
        for each in request['watching']:
            self._bus.signal_unsubscribe(each)
        request['watching'] = []
        if request['timer'] is not None:
            GLib.source_remove(request['timer'])
            request['timer'] = None
        if request in self._requests:
            self._requests.remove(request)

    # What the application and Preferences ask.

    def available(self, done: Callable[[bool], Any]):
        """done(True) when the portal's object offers global shortcuts, read from its introspection."""
        if self.offered:
            done(True)
            return

        def ready(words):
            if words is not None:
                done(False)
                return
            self._call(INTROSPECTABLE, PATH, 'Introspect', None, '(s)', introspected)

        def introspected(found, words):
            if words is not None:
                log.info('The desktop portal could not be read: %s', words)
            self.offered = words is None and f'"{SHORTCUTS}"' in found[0]
            done(self.offered)
        self._ready(ready)

    def bind(self, done: Callable[[str, Optional[str]], Any], parent: str = ''):
        """Ask for the shortcut: a session made for it, then `BindShortcuts`, which the desktop answers after its
        dialog, or at once if it remembers the shortcut. Bound, the session is kept until `unbind`; not bound
        (cancelled, failed, unanswered), it is closed and forgotten. done(state, words); a bind asked while one is in
        flight is answered with it, and one asked while bound at once."""
        if self.closed:
            return
        if self.trigger is not None:
            done(BOUND, self.trigger)
            return
        self._binding.append(done)
        if len(self._binding) > 1:
            return
        round_ = self._round

        def ready(words):
            if round_ != self._round:
                return
            if words is not None:
                self._bound(FAILED, words)
            elif self._session is not None:
                ask()
            else:
                self._request('CreateSession', lambda token: GLib.Variant('(a{sv})', ({
                    'handle_token': GLib.Variant('s', token),
                    'session_handle_token': GLib.Variant('s', token)},)), self.call_seconds, made)

        def made(code, results):
            session = results.get('session_handle') if code == 0 else None
            if round_ != self._round:
                if session:
                    self._close_session(str(session))
                return
            if session:
                self._session = str(session)
                ask()
            else:
                self._ended(code, results)

        def ask():
            shortcut = (SHORTCUT, {'description': GLib.Variant('s', _('Open quick ask')),
                                   'preferred_trigger': GLib.Variant('s', TRIGGER)})
            session = self._session
            self._request('BindShortcuts', lambda token: GLib.Variant('(oa(sa{sv})sa{sv})', (
                session, [shortcut], parent, {'handle_token': GLib.Variant('s', token)})), self.dialog_seconds,
                answered)

        def answered(code, results):
            if round_ != self._round:
                return
            given = dict(results.get('shortcuts') or []) if code == 0 else {}
            if SHORTCUT not in given:
                session, self._session = self._session, None
                if session is not None:
                    self._close_session(session)  # asked once: a late answer binds nothing listened to
                if code == 0:
                    self._bound(CANCELLED, None)
                else:
                    self._ended(code, results)
                return
            self.trigger = str(given[SHORTCUT].get('trigger_description') or '')
            self._bound(BOUND, self.trigger)
        self._ready(ready)

    def _ended(self, code, value):
        """A request that did not give what was asked: cancelled by the user (1), ended another way, failed (its
        words), or unanswered."""
        if code == 1:
            self._bound(CANCELLED, None)
        elif code == NO_ANSWER:
            self._bound(NO_ANSWER, None)
        elif code == FAILED:
            self._bound(FAILED, value)
        else:
            self._bound(FAILED, _('The desktop ended the request.'))

    def _bound(self, state: str, words: Optional[str]):
        if state != BOUND:
            log.info('The global shortcut was not bound: %s %s', state, words or '')
        binding, self._binding = self._binding, []
        for done in binding:
            if not self.closed:
                done(state, words)

    def _activated(self, _bus, _sender, _path, _interface, _signal, values):
        session, shortcut, _timestamp, options = values.unpack()
        if self.closed or session != self._session or shortcut != SHORTCUT or self.activated is None:
            return
        token = options.get('activation_token')
        self.activated(token if isinstance(token, str) and token else None)

    def unbind(self):
        """Close the session, so that the key stops arriving; a bind in flight is answered no more. The desktop
        keeps the shortcut: a later bind is answered by it."""
        self._round += 1
        self._binding = []
        self.trigger = None
        session, self._session = self._session, None
        if session is not None:
            self._close_session(session)

    def _close_session(self, session: str, then: Optional[Callable] = None):
        def finished(bus, result):
            try:
                bus.call_finish(result)
            except GLib.Error as error:
                log.info('The global shortcut\'s session could not be closed: %s', error.message)
            if then is not None:
                then()
        self._bus.call(PORTAL, session, SESSION, 'Close', None, None, Gio.DBusCallFlags.NO_AUTO_START,
                       int(self.call_seconds * 1000), None, finished)

    def close(self):
        """The session closed, every signal let go and the connection closed once that is answered. Safe to call
        again; nothing is called back after it."""
        if self.closed:
            return
        self.closed = True
        self._round += 1
        self._binding, self._waiting = [], []
        self.trigger = None
        bus = self._bus
        if bus is None:
            return
        for request in list(self._requests):
            self._forget(request)
        if self._activations is not None:
            bus.signal_unsubscribe(self._activations)
            self._activations = None
        session, self._session = self._session, None
        if session is not None:
            self._close_session(session, lambda: bus.close(None, None, None))
        else:
            bus.close(None, None, None)
