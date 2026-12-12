"""A private D-Bus session bus and fake notification services on it, for the notifications' tests (WP-109).

`PrivateBus` starts a `dbus-daemon` of the test's own, with a configuration that activates nothing (no service
folders, so nothing real starts on it), and ends it by its own process id. Given a folder of the test's own, it
activates what that folder's service files name, and only that, each started in the environment given, whose bus
address is always the private bus's. `FakeServices` serves, on a connection of
its own to that bus and on a thread of its own, any of: the notification portal (`org.freedesktop.portal.Desktop`,
`org.freedesktop.portal.Notification`), the classic service (`org.freedesktop.Notifications`), GNOME Shell's own
(`org.gtk.Notifications`), the application (`org.freedesktop.Application` under the application's id), and the
portal's Global Shortcuts with the host registry (WP-211: `shortcuts`, on the portal's object), and records each call
made to them, with its caller's unique name.

Nothing here reads `DBUS_SESSION_BUS_ADDRESS`: the address is the private bus's, and `PrivateBus` refuses to give the
one the environment names.
"""
import os
import shutil
import subprocess
import tempfile
import threading
import time

from gi.repository import Gio, GLib

APP_ID = 'io.github.jackrabbithanna.Tureen'
WAIT = 10.0
CONFIG = """<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig>
  <type>session</type>
  <listen>{listen}</listen>
  <auth>EXTERNAL</auth>
  <policy context="default">
    <allow send_destination="*" eavesdrop="true"/>
    <allow eavesdrop="true"/>
    <allow own="*"/>
  </policy>{services}
</busconfig>
"""
SERVICES = '\n  <servicedir>{folder}</servicedir>'
PORTAL_XML = """<node><interface name="org.freedesktop.portal.Notification">
  <method name="AddNotification"><arg type="s" direction="in"/><arg type="a{sv}" direction="in"/></method>
  <method name="RemoveNotification"><arg type="s" direction="in"/></method>
  <signal name="ActionInvoked"><arg type="s"/><arg type="s"/><arg type="av"/></signal>
  <property name="version" type="u" access="read"/>
</interface></node>"""
CLASSIC_XML = """<node><interface name="org.freedesktop.Notifications">
  <method name="Notify"><arg type="s" direction="in"/><arg type="u" direction="in"/><arg type="s" direction="in"/>
    <arg type="s" direction="in"/><arg type="s" direction="in"/><arg type="as" direction="in"/>
    <arg type="a{sv}" direction="in"/><arg type="i" direction="in"/><arg type="u" direction="out"/></method>
  <method name="CloseNotification"><arg type="u" direction="in"/></method>
  <method name="GetCapabilities"><arg type="as" direction="out"/></method>
  <method name="GetServerInformation"><arg type="s" direction="out"/><arg type="s" direction="out"/>
    <arg type="s" direction="out"/><arg type="s" direction="out"/></method>
  <signal name="ActionInvoked"><arg type="u"/><arg type="s"/></signal>
  <signal name="NotificationClosed"><arg type="u"/><arg type="u"/></signal>
</interface></node>"""
GTK_XML = """<node><interface name="org.gtk.Notifications">
  <method name="AddNotification"><arg type="s" direction="in"/><arg type="s" direction="in"/>
    <arg type="a{sv}" direction="in"/></method>
  <method name="RemoveNotification"><arg type="s" direction="in"/><arg type="s" direction="in"/></method>
</interface></node>"""
REGISTRY_XML = """<node><interface name="org.freedesktop.host.portal.Registry">
  <method name="Register"><arg type="s" direction="in"/><arg type="a{sv}" direction="in"/></method>
</interface></node>"""
SHORTCUTS_XML = """<node><interface name="org.freedesktop.portal.GlobalShortcuts">
  <method name="CreateSession"><arg type="a{sv}" direction="in"/><arg type="o" direction="out"/></method>
  <method name="BindShortcuts"><arg type="o" direction="in"/><arg type="a(sa{sv})" direction="in"/>
    <arg type="s" direction="in"/><arg type="a{sv}" direction="in"/><arg type="o" direction="out"/></method>
  <method name="ListShortcuts"><arg type="o" direction="in"/><arg type="a{sv}" direction="in"/>
    <arg type="o" direction="out"/></method>
  <signal name="Activated"><arg type="o"/><arg type="s"/><arg type="t"/><arg type="a{sv}"/></signal>
  <signal name="Deactivated"><arg type="o"/><arg type="s"/><arg type="t"/><arg type="a{sv}"/></signal>
  <property name="version" type="u" access="read"/>
</interface></node>"""
SESSION_XML = """<node><interface name="org.freedesktop.portal.Session">
  <method name="Close"/>
  <signal name="Closed"><arg type="a{sv}"/></signal>
</interface></node>"""
PORTAL_NAME, PORTAL_PATH = 'org.freedesktop.portal.Desktop', '/org/freedesktop/portal/desktop'
# What the portal answers a caller it will not take.
NOT_ALLOWED = 'org.freedesktop.portal.Error.NotAllowed'
# How the fake's desktop answers a bind that would show its dialog (`FakeServices.bind`): the shortcut given, the
# dialog cancelled, or no answer at all; one it remembers is given at once, with no dialog.
BOUND, CANCELLED, NEVER = 'bound', 'cancelled', 'never'
# The key the fake's desktop gives, in its words.
TRIGGER = 'Press <Control><Alt>q'
# What GNOME Shell answers for an application it has no desktop file of.
INVALID_APP = 'org.gtk.Notifications.InvalidApp'
APPLICATION_XML = """<node><interface name="org.freedesktop.Application">
  <method name="Activate"><arg type="a{sv}" direction="in"/></method>
  <method name="Open"><arg type="as" direction="in"/><arg type="a{sv}" direction="in"/></method>
  <method name="ActivateAction"><arg type="s" direction="in"/><arg type="av" direction="in"/>
    <arg type="a{sv}" direction="in"/></method>
</interface></node>"""


def available() -> bool:
    return shutil.which('dbus-daemon') is not None


def refused(services, environment):
    """ValueError unless what a bus would start runs with a home and a data folder given as absolute paths (else the
    reader would find the user's real database), from a service folder under the temporary folder."""
    if environment is None:
        raise ValueError('A bus that starts services needs their environment')
    for key in ('HOME', 'XDG_DATA_HOME'):
        if not os.path.isabs(environment.get(key) or ''):
            raise ValueError(f'The services\' {key} is not an absolute path')
    temporary = os.path.realpath(tempfile.gettempdir())
    if os.path.commonpath([os.path.realpath(services), temporary]) != temporary:
        raise ValueError('The service folder is not under the temporary folder')


class PrivateBus:
    """A session bus of the test's own; `address` once started. `stop` ends exactly the process it started.

    With `services`, a folder of the test's own, the bus activates the names its `.service` files give (and nothing
    else), starting each in `environment` with `DBUS_SESSION_BUS_ADDRESS` set to this bus: it listens then on a socket
    whose path is known before it starts. `environment` must set `HOME` and `XDG_DATA_HOME` to folders of the
    test's own, and `services` lie under the temporary folder (`refused`). Without, it activates nothing."""

    def __init__(self, services=None, environment=None):
        if services is not None:
            refused(services, environment)
        self.folder = tempfile.mkdtemp(prefix='tureen-bus-')
        self.services, self.environment = services, environment
        self.process = None
        self.address = ''

    def start(self) -> 'PrivateBus':
        config = os.path.join(self.folder, 'bus.conf')
        listen, environment, services = f'unix:dir={self.folder}', None, ''
        if self.services is not None:
            listen = 'unix:path=' + os.path.join(self.folder, 'bus')
            environment = {**(self.environment or {}), 'DBUS_SESSION_BUS_ADDRESS': listen}
            services = SERVICES.format(folder=self.services)
        with open(config, 'w', encoding='utf-8') as file:
            file.write(CONFIG.format(listen=listen, services=services))
        self.process = subprocess.Popen(['dbus-daemon', '--config-file', config, '--nofork', '--print-address=1'],
                                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                        text=True, env=environment)
        found: list = []
        reader = threading.Thread(target=lambda: found.append(self.process.stdout.readline().strip()), daemon=True)
        reader.start()
        reader.join(WAIT)
        if not found or not found[0]:
            self.stop()
            raise RuntimeError('The private bus did not start')
        self.address = found[0]
        if self.address == os.environ.get('DBUS_SESSION_BUS_ADDRESS') or self.folder not in self.address:
            self.stop()
            raise RuntimeError(f'Not a private bus: {self.address}')
        return self

    def stop(self):
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(WAIT)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(WAIT)
        if self.process is not None and self.process.stdout is not None:
            self.process.stdout.close()
        shutil.rmtree(self.folder, True)


class FakeServices:
    """What `portal`, `classic`, `gtk` and `application` ask for, served on the bus at `address` until `stop`. `calls`
    holds each call as (service, method, arguments unpacked); `classic_capabilities` what the classic service says it
    can; `gtk_refuses`: the Shell's service answers `AddNotification` with `INVALID_APP`, as for an application it does
    not know (the call is recorded still).

    `shortcuts`: the portal's `GlobalShortcuts` and the host registry, on the portal's object (services `registry`,
    `shortcuts`, and `session` for a session's `Close`; `dialog` records each bind that would show the desktop's
    dialog). `registry_refuses` and `create_refuses` answer `Register` and `CreateSession` with `NOT_ALLOWED`;
    `bind` is how a dialog is answered (`BOUND`, `CANCELLED`, `NEVER`), `bind_refuses` answers `BindShortcuts` with
    `NOT_ALLOWED`; `remembered`, the ids the desktop already has, answered at once. `callers[i]` is the unique name
    that made `calls[i]`; `activate` sends a key's `Activated`."""

    def __init__(self, address: str, portal=False, classic=False, application=False, app_id=APP_ID, gtk=False,
                 gtk_refuses=False, shortcuts=False, registry_refuses=False, create_refuses=False, bind=BOUND,
                 bind_refuses=False, remembered=()):
        self.address, self.app_id = address, app_id
        self.wanted = {'portal': portal, 'classic': classic, 'gtk': gtk, 'application': application,
                       'registry': shortcuts, 'shortcuts': shortcuts}
        self.registry_refuses, self.create_refuses, self.bind_refuses = registry_refuses, create_refuses, bind_refuses
        self.bind = bind
        self.refusal = 'Shortcuts refused'  # the words `bind_refuses` answers with
        self.remembered = set(remembered)
        self.sessions: list = []  # the sessions' paths, as made
        self.calls: list = []
        self.callers: list = []
        self.classic_capabilities = ['actions', 'body']
        self.gtk_refuses = gtk_refuses
        self._cond = threading.Condition()
        self._numbers = 0
        self._loop = None
        self._context = None
        self.connection = None
        self._thread = None

    def start(self) -> 'FakeServices':
        ready = threading.Event()
        failed: list = []

        def run():
            self._context = GLib.MainContext()
            self._context.push_thread_default()
            self._loop = GLib.MainLoop(self._context)
            try:
                self._serve()
            except Exception as error:
                failed.append(error)
                ready.set()
                return
            ready.set()
            self._loop.run()
            self.connection.close_sync(None)
            self._context.pop_thread_default()
        self._thread = threading.Thread(target=run, name='FakeNotifications', daemon=True)
        self._thread.start()
        if not ready.wait(WAIT) or failed:
            raise RuntimeError(f'The fake services did not start: {failed}')
        return self

    def _serve(self):
        flags = Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION
        self.connection = Gio.DBusConnection.new_for_address_sync(self.address, flags, None, None)
        served = [('portal', PORTAL_NAME, PORTAL_PATH, PORTAL_XML),
                  ('classic', 'org.freedesktop.Notifications', '/org/freedesktop/Notifications', CLASSIC_XML),
                  ('gtk', 'org.gtk.Notifications', '/org/gtk/Notifications', GTK_XML),
                  ('application', self.app_id, '/' + self.app_id.replace('.', '/'), APPLICATION_XML),
                  ('registry', PORTAL_NAME, PORTAL_PATH, REGISTRY_XML),
                  ('shortcuts', PORTAL_NAME, PORTAL_PATH, SHORTCUTS_XML)]
        names = set()
        for service, name, path, xml in served:
            if not self.wanted[service]:
                continue
            info = Gio.DBusNodeInfo.new_for_xml(xml).interfaces[0]
            self.connection.register_object(path, info, self._called(service), self._property, None)
            if name in names:
                continue
            names.add(name)
            owned = self.connection.call_sync('org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus',
                                              'RequestName', GLib.Variant('(su)', (name, 4)),
                                              GLib.VariantType.new('(u)'), Gio.DBusCallFlags.NONE, 5000, None)
            if owned.unpack()[0] != 1:
                raise RuntimeError(f'{name} is not ours')

    def _property(self, _connection, _sender, _path, _interface, name):
        return GLib.Variant('u', 1) if name == 'version' else None

    def _called(self, service):
        def method(_connection, sender, path, _interface, name, parameters, invocation):
            arguments = parameters.unpack()
            if service in ('registry', 'shortcuts', 'session'):
                self._portal(service, sender, path, name, arguments, invocation)
                return
            reply = None
            if service == 'classic' and name == 'Notify':
                with self._cond:
                    self._numbers += 1
                    number = arguments[1] or self._numbers
                reply = GLib.Variant('(u)', (number,))
            elif service == 'classic' and name == 'GetCapabilities':
                reply = GLib.Variant('(as)', (self.classic_capabilities,))
            elif service == 'classic' and name == 'GetServerInformation':
                reply = GLib.Variant('(ssss)', ('fake', 'tests', '1', '1.2'))
            self._record(service, name, arguments, sender)
            if service == 'gtk' and name == 'AddNotification' and self.gtk_refuses:
                invocation.return_dbus_error(INVALID_APP, f'The app by ID "{arguments[0]}" could not be found')
                return
            invocation.return_value(reply)
        return method

    def _record(self, service, name, arguments, sender):
        with self._cond:
            self.calls.append((service, name, arguments))
            self.callers.append(sender)
            self._cond.notify_all()

    def _portal(self, service, sender, path, name, arguments, invocation):
        """The host registry, Global Shortcuts and a session, as the portal answers them: a request's answer as its
        `Response` signal on the path made from the caller's name and the token, after the method's reply."""
        self._record(service, name, arguments, sender)
        caller = sender[1:].replace('.', '_')
        if (service, name) == ('registry', 'Register'):
            if self.registry_refuses:
                invocation.return_dbus_error(NOT_ALLOWED, 'Registration refused')
            else:
                invocation.return_value(None)
            return
        if service == 'session':
            if path in self.sessions:
                self.sessions.remove(path)
            invocation.return_value(None)
            return
        options = arguments[-1]
        request = f'{PORTAL_PATH}/request/{caller}/{options.get("handle_token", "t")}'
        if name == 'CreateSession':
            if self.create_refuses:
                invocation.return_dbus_error(NOT_ALLOWED, 'This caller may not have global shortcuts')
                return
            session = f'{PORTAL_PATH}/session/{caller}/{options["session_handle_token"]}'
            info = Gio.DBusNodeInfo.new_for_xml(SESSION_XML).interfaces[0]
            self.connection.register_object(session, info, self._called('session'), self._property, None)
            self.sessions.append(session)
            invocation.return_value(GLib.Variant('(o)', (request,)))
            self._respond(request, 0, {'session_handle': GLib.Variant('s', session)})
            return
        if name == 'BindShortcuts':
            if self.bind_refuses:
                invocation.return_dbus_error(NOT_ALLOWED, self.refusal)
                return
            ids = [shortcut for shortcut, _facts in arguments[1]]
            invocation.return_value(GLib.Variant('(o)', (request,)))
            if not set(ids) <= self.remembered:
                self._record('dialog', name, ids, sender)
                if self.bind == NEVER:
                    return
                if self.bind == CANCELLED:
                    self._respond(request, 1, {})
                    return
                self.remembered.update(ids)
            given = [(shortcut, {'description': GLib.Variant('s', facts['description']),
                                 'trigger_description': GLib.Variant('s', TRIGGER)})
                     for shortcut, facts in arguments[1]]
            self._respond(request, 0, {'shortcuts': GLib.Variant('a(sa{sv})', given)})
            return
        invocation.return_value(GLib.Variant('(o)', (request,)))
        self._respond(request, 0, {'shortcuts': GLib.Variant('a(sa{sv})', [])})

    def _respond(self, request, code, results):
        self.connection.emit_signal(None, request, 'org.freedesktop.portal.Request', 'Response',
                                    GLib.Variant('(ua{sv})', (code, results)))

    def activate(self, session: str, shortcut: str = 'quick-ask', token: str = ''):
        """The desktop says the key of `shortcut` in `session` was pressed, with `token` as its activation token."""
        def emit(*_):  # an older PyGObject hands the callback its user data
            options = {'activation_token': GLib.Variant('s', token)} if token else {}
            self.connection.emit_signal(None, PORTAL_PATH, 'org.freedesktop.portal.GlobalShortcuts', 'Activated',
                                        GLib.Variant('(osta{sv})', (session, shortcut, 1, options)))
            return False
        source = GLib.idle_source_new()
        source.set_callback(emit)
        source.attach(self._context)

    def wait_for(self, predicate, seconds=WAIT):
        """The calls once `predicate(calls)` holds; AssertionError after `seconds`."""
        end = time.monotonic() + seconds
        with self._cond:
            while not predicate(list(self.calls)):
                left = end - time.monotonic()
                if left <= 0:
                    raise AssertionError(f'Not called as expected: {self.calls}')
                self._cond.wait(left)
            return list(self.calls)

    def named(self, service, method):
        with self._cond:
            return [arguments for each, name, arguments in self.calls if (each, name) == (service, method)]

    def invoke(self, number: int, key: str = 'default', token: str = ''):
        """The classic service says its notice `number` was clicked (`default`) or its button `key` pressed."""
        def emit(*_):  # an older PyGObject hands the callback its user data
            path, interface = '/org/freedesktop/Notifications', 'org.freedesktop.Notifications'
            if token:
                self.connection.emit_signal(None, path, interface, 'ActivationToken',
                                            GLib.Variant('(us)', (number, token)))
            self.connection.emit_signal(None, path, interface, 'ActionInvoked', GLib.Variant('(us)', (number, key)))
            return False
        source = GLib.idle_source_new()
        source.set_callback(emit)
        source.attach(self._context)

    def stop(self):
        if self._loop is not None:
            source = GLib.idle_source_new()
            source.set_callback(lambda *args: self._loop.quit() or False)
            source.attach(self._context)
        if self._thread is not None:
            self._thread.join(WAIT)
