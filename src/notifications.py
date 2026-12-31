"""Desktop notifications (step 4, WP-109; an agent's own message, step 17, WP-372): what each says, and how the daemon
sends its own. Headless: Gio's D-Bus and no toolkit.

Who sends: the window while one is attached, through its application (`window_notices`); the daemon only when none
is (`Notices`), as it asks whether somebody can be told of a question (`Daemon.notify_waiting`) and as runs finish with
nobody attached. Nothing on the bus answers a question (C38): the one action is Open, the application's
`app.open-session` with the session's id, which presents the window and opens the session.

The daemon's sender (`Sender`) owns a thread of its own with its own main context, on which every call to the bus is
made, each with a deadline (`CALL_SECONDS`), in this order: outside a Flatpak, the desktop's own `org.gtk.Notifications`
(GNOME Shell's, the one GLib's `GNotification` uses there), when its name has an owner, never started; then the
freedesktop portal's `org.freedesktop.portal.Notification`; then the classic `org.freedesktop.Notifications`. A service
is there only if the call to it succeeded. The desktop's own service comes first because the portal identifies its
caller by `/proc/<pid>/root`, which it cannot open for the daemon, a process that is not dumpable by decision: outside
a Flatpak the portal refuses every notice of the daemon's. Inside one that service is never asked. It and the portal
deliver Open to the application itself, by its id, starting it if need be, and keep the notice once the daemon has
gone. The classic service tells the daemon, which activates the application's action over
`org.freedesktop.Application` on the application's name: the application is D-Bus activatable, so this starts it when
it is not running. A classic notice's Open therefore works only while the daemon lives: a question's notice is
withdrawn before the daemon goes, and a notice of a run finished with nobody attached, sent as the daemon is about to
go, offers no Open on the classic service. A notice is sent one way at a time: sent another way, the earlier one is
withdrawn. With no session bus the daemon never starts one (no autolaunch): nothing is sent.
"""
import logging
import os
import stat
import threading
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from gettext import gettext as _, ngettext
from typing import Any, Callable, Optional

from . import flatpak
from .asked_together import question_words
from .engine import events as ev
from .engine import names
from .engine import records as rec
from .settings_registry import NOTIFY_APPROVAL, NOTIFY_REPLY_FINISHED, NOTIFY_RUN_FINISHED

log = logging.getLogger(__name__)

APP_ID = 'io.github.jackrabbithanna.Tureen'
# The application action Open activates (`main.TureenApplication`, WP-06), with the session's id.
# The application's action that opens a session (WP-06); hyphenated, as GLib takes no underscore in an action a
# notification names.
ACTION = 'open-session'
# How long one call to the bus may take; and the most the engine waits to learn whether a question was told.
CALL_SECONDS = 2.0
TOLD_SECONDS = 4 * CALL_SECONDS
# The most characters of a notice's body.
BODY = 200
# The fewest characters of what a call is for, and of each name in its question, that a notice keeps where it is cut to fit.
CUT_LEAST = 12
GTK = ('org.gtk.Notifications', '/org/gtk/Notifications', 'org.gtk.Notifications')
PORTAL = ('org.freedesktop.portal.Desktop', '/org/freedesktop/portal/desktop', 'org.freedesktop.portal.Notification')
CLASSIC = ('org.freedesktop.Notifications', '/org/freedesktop/Notifications', 'org.freedesktop.Notifications')
APPLICATION = 'org.freedesktop.Application'
BUS = ('org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus')
# How long the classic service may take to start the application, which happens after the notice was clicked.
ACTIVATE_SECONDS = 30.0

# Characters a model's or a server's text may hold that would change how the rest reads: controls but the newline
# and the tab, the bidirectional embeddings, overrides and isolates, and the marks that set a direction (left-to-right,
# right-to-left, the Arabic letter mark). Each is shown as U+FFFD.
UNSAFE_CODES = (*range(0x00, 0x09), 0x0b, 0x0c, *range(0x0e, 0x20), *range(0x7f, 0xa0), 0x061c, 0x200e, 0x200f,
                *range(0x202a, 0x202f), *range(0x2066, 0x206a))
_UNSAFE = {code: '�' for code in UNSAFE_CODES}


def plain(text: Any) -> str:
    """Text written by a model or a server, safe to set in a label: every control character but the newline and
    the tab, every bidirectional override and every direction mark, shown as U+FFFD."""
    return str(text or '').translate(_UNSAFE)


def _short(text: Any) -> str:
    said = ' '.join(plain(text).split())
    return said if len(said) <= BODY else said[:BODY - 1] + '…'


@dataclass(frozen=True)
class Notice:
    """One notification: its id (a repeat of the same id replaces it), its words, the session Open shows, and whether
    it has an Open button beside its default action (a click on the notice itself)."""
    id: str
    title: str
    body: str
    session_id: str
    button: bool = False


@dataclass(frozen=True)
class Question:
    """A run's open question that a person may be told of: one with an expiry (an approval, a limit, a role's
    model), not a pause. `closing` is the sequence of the event that asked it, which a later question of the run
    does not share. `ask_client`: the outside client that started the run asks its own user (WP-137). `quick`: a run
    of a quick ask's session, which the quick ask's window shows and nothing else tells of. `started_for`: of an agent an
    outside client started, the client's name and the agent's (WP-360). `facts`: Tureen's of the question `words`
    ask; `more`: how many more questions wait beside it (WP-461)."""
    task_id: str
    session_id: str
    closing: int
    words: str
    profile: str
    ask_window: bool
    ask_client: bool = False
    quick: bool = False
    started_for: Optional[tuple] = None
    facts: Optional[dict] = None
    more: int = 0


def question_id(task_id: str, closing: int) -> str:
    return f'question-{task_id}-{closing}'


def finished_id(task_id: str) -> str:
    return f'finished-{task_id}'


def message_id(task_id: str, number: int) -> str:
    return f'message-{task_id}-{number}'


def waiting_question(engine, task_id: str) -> Optional[Question]:
    """The question run `task_id` waits on now, or None: not waiting, or waiting with no expiry (a pause)."""
    row = engine.get_run({'taskId': task_id})
    if row is None or row['state'] not in rec.WAITING or not row['last_sequence']:
        return None
    rows = engine.read_events({'taskId': task_id, 'after': row['last_sequence'] - 1, 'limit': 1})
    event = rows[0]['event'] if rows else {}
    outcome = event.get('outcome') or {} if event.get('type') == ev.RUN_FINISHED else {}
    asked = [item for item in outcome.get('interrupts') or () if outcome.get('type') == 'interrupt'
             and item.get('expiresAt')]
    if not asked:
        return None
    request = row['request'] if isinstance(row['request'], dict) else {}
    first: dict = next((item for item in asked if item.get('message')), {})
    facts = (first.get('metadata') or {}).get(ev.TUREEN) or {}
    return Question(task_id, row['session_id'], row['last_sequence'], first.get('message', ''), rec.profile_of(request),
                    request.get('askWindow') is True, rec.asks_client(request), rec.is_quick(request),
                    rec.started_for(request), facts, len(asked) - 1)


def _cut_question(words: str, facts: Any, room: int) -> str:
    """The question of an outside server's tool in `room` characters: made again from its parts, of which what the call is
    for is cut first (a site at its start, as its end says whose it is), then the tool's, the server's and the asking agent's
    names, so that nothing else of the sentence is; as it is where it is another question, or was asked in another language."""
    facts = facts if isinstance(facts, dict) else {}
    subject, server, agent = facts.get('subject'), facts.get('server'), facts.get('agent')
    if not isinstance(subject, dict) or not isinstance(subject.get('words'), str) or not isinstance(server, str):
        return words
    asker = plain(agent.get('name')) if isinstance(agent, dict) else None

    def made(parts: list) -> str:
        said = question_words(parts[1], parts[2], {'subject': {**subject, 'words': parts[0]}})
        return said if parts[3] is None else _('Sub-agent {0}: {1}').format(parts[3], said)
    before, _mark, after = made([subject['words'], '\0', server, asker]).partition('\0')
    if not (words.startswith(before) and words.endswith(after)):
        return words
    parts = [subject['words'], words[len(before):len(words) - len(after)], server, asker]
    if made(parts) != words:
        return words
    for place, least in ((0, CUT_LEAST), (1, CUT_LEAST), (2, CUT_LEAST), (3, CUT_LEAST), (0, 1)):
        whole = ' '.join((parts[place] or '').strip('…').split())
        for size in range(len(whole) - 1, least - 1, -1):
            if len(' '.join(made(parts).split())) <= room:
                break
            parts[place] = '…' + whole[-size:] if place == 0 and subject.get('kind') == 'site' else whole[:size] + '…'
    return made(parts)


def _question_body(question: Question) -> str:
    """A question's words within `BODY` characters, with how many more wait: what is cut to fit is never the number, nor of
    an outside tool's question anything but its parts (`_cut_question`)."""
    more = ' ' + ngettext('{0} more question waits.', '{0} more questions wait.', question.more).format(
        question.more) if question.more > 0 else ''
    room = BODY - len(more)
    said = ' '.join(plain(question.words).split())
    if len(said) > room:
        said = ' '.join(plain(_cut_question(question.words, question.facts, room)).split())
    said = said or _('Open Tureen to answer it.')
    return (said if len(said) <= room else said[:room - 1] + '…') + more


def told_of(question: Question) -> bool:
    """Whether a person may be told of a question: a window's run, or a command's that waits for the window
    (`askWindow`). Another command's run is answered on its terminal or not at all, an outside client's that asks
    its own user (`ask_client`) by that client alone, and a quick ask's in its own window alone."""
    return (not question.ask_client and not question.quick
            and (question.profile != 'cli' or question.ask_window))


def question_notice(question: Question) -> Notice:
    title = _('A Run Waits for an Answer')
    if question.started_for is not None:
        client, agent = (_short(name) for name in question.started_for)
        title = _asks_words(client, agent)
    return Notice(question_id(question.task_id, question.closing), title,
                  _question_body(question), question.session_id, button=True)


def window_run(row: dict) -> bool:
    """Whether a run is one a window started (the profiles `tab` and `agent`) whose end may be told: not a tool's
    alone, nor a compact between runs, nor a quick ask's, which its own window shows."""
    request = row.get('request') if isinstance(row.get('request'), dict) else {}
    return rec.profile_of(request) in ('tab', 'agent') and row.get('kind') not in ('tool', rec.COMPACT) and not rec.is_quick(request)


def finished_setting(kind: str) -> str:
    """Which switch says whether a finished run of `kind` is told: an agent's is a run, any other a reply."""
    return NOTIFY_RUN_FINISHED if kind in names.AGENT_KINDS else NOTIFY_REPLY_FINISHED


def finished_notice(row: dict, title: Any, alone: bool = False) -> Optional[Notice]:
    """The notice of a run that ended (its stored row), in the session called `title`; None for one stopped, which a
    person or Tureen did. `alone`: it finished with nobody attached. A run failed as interrupted is told of as any
    failed one; the daemon told to end tells of none of the runs it closes so (`Notices.hush`)."""
    failed = row['state'] in (rec.FAILED, rec.REJECTED)
    if row['state'] != rec.COMPLETED and not failed:
        return None
    if alone:
        heading = _('A Run Failed in the Background') if failed else _('A Run Finished in the Background')
    elif row.get('kind') in names.AGENT_KINDS:
        heading = _('Agent Run Failed') if failed else _('Agent Run Finished')
    else:
        heading = _('Reply Failed') if failed else _('Reply Finished')
    return Notice(finished_id(row['id']), heading, _short(title), row['session_id'])


def _asks_words(client: str, agent: str) -> str:
    # Translators: a notification's title; {client} is the MCP client that started the agent {agent}.
    return _('{client}: {agent} asks').format(client=client, agent=agent)


def _like_a_question(title: str) -> bool:
    """Whether a message's title could be that of a question an MCP client's agent asks, whatever the two are called."""
    before, between, after = _asks_words('\0', '\0').split('\0')
    return title.startswith(before) and between in title and title.endswith(after)


def message_notice(task_id: str, number: int, session_id: str, agent: Any, message: Any, title: Any = None) -> Notice:
    """The notice of a message an agent sends in the middle of its run (`tools.notify`, WP-372), the run's `number`th.
    `agent` is the saved agent's name, or its session's title. Its title is Tureen's own form, in which the model's words only
    follow the agent's name; where they would make it read as a question's, they are left out. Its id is its own, so nothing
    of the run's withdraws it."""
    named, given = _short(agent) or _('An Agent'), _short(title)
    # Translators: a notification's title; {agent} is the name of the agent that sends it.
    heading = _('Message from {agent}').format(agent=named)
    if given:
        # Translators: a notification's title; {agent} is the name of the agent that sends it, {title} its own words.
        said = _('{agent}: {title}').format(agent=named, title=given)
        heading = heading if _like_a_question(said) else said
    return Notice(message_id(task_id, number), heading, _short(message), session_id, button=True)


def _switched_on(engine, key: str) -> bool:
    try:
        return engine.get_settings({'keys': [key]})['values'][key]['value'] is not False
    except Exception:
        log.warning('The setting %s could not be read: taken as on', key, exc_info=True)
        return True


def session_address(environ=os.environ) -> Optional[str]:
    """The session bus's address, as the environment gives it or as the user's runtime folder holds it; None with
    neither. Never an autolaunch, which would start a bus."""
    address = environ.get('DBUS_SESSION_BUS_ADDRESS')
    if address:
        return address
    folder = environ.get('XDG_RUNTIME_DIR')
    path = os.path.join(folder, 'bus') if folder else None
    try:
        if path is not None and stat.S_ISSOCK(os.stat(path).st_mode):
            return f'unix:path={path}'
    except OSError:
        pass
    return None


class Sender:
    """The daemon's notices on the session bus: `add` sends one (True when a service took it), `remove` withdraws it.
    Three ways, tried in turn: outside a Flatpak the desktop's own `org.gtk.Notifications` when its name is owned (the
    portal cannot identify this process, which is not dumpable), then the portal, then the classic service.
    Both are called on its own thread (`run`, `post`), which `start` makes and `close` ends. `address` is the bus's,
    '' for none at all; None takes the session's (`session_address`)."""

    def __init__(self, address: Optional[str] = None, app_id: str = APP_ID):
        self.address, self.app_id = address, app_id
        self._context: Any = None
        self._loop: Any = None
        self._thread: Optional[threading.Thread] = None
        self._bus: Any = None
        self._sent: dict = {}  # notice id -> ('gtk', None), ('portal', None) or ('classic', the service's number)
        self._classic: dict = {}  # the classic service's number -> (notice, whether it offers Open)
        self._tokens: dict = {}  # the classic service's number -> the activation token it gave
        self._capabilities: Optional[list] = None
        self._unseen_said: Optional[str] = None  # why `has_service` last could not look, as last logged

    # The thread.

    def start(self) -> 'Sender':
        if self._thread is not None:
            return self
        from gi.repository import GLib
        ready = threading.Event()

        def run():
            self._context = GLib.MainContext()
            self._context.push_thread_default()
            self._loop = GLib.MainLoop(self._context)
            ready.set()
            self._loop.run()
            if self._bus is not None:
                try:
                    self._bus.close_sync(None)
                except Exception:
                    pass
                self._bus = None
            self._context.pop_thread_default()
        self._thread = threading.Thread(target=run, name='TureenNotices', daemon=True)
        self._thread.start()
        ready.wait(CALL_SECONDS)
        return self

    def post(self, function: Callable, *args) -> Future:
        """Call `function(*args)` on the sender's thread; its result, or its exception, in the future returned."""
        from gi.repository import GLib
        future: Future = Future()

        def job(*_: object) -> bool:  # PyGObject before 3.52 hands a source's callback its user data
            if future.set_running_or_notify_cancel():
                try:
                    future.set_result(function(*args))
                except BaseException as error:
                    log.exception('A notification could not be handled')
                    future.set_exception(error)
            return False
        if self._thread is None or self._context is None:
            future.set_result(None)  # not started, or closed: nothing is sent
            return future
        if threading.current_thread() is self._thread:
            job()
            return future
        source = GLib.idle_source_new()
        source.set_callback(job)
        source.attach(self._context)
        return future

    def run(self, function: Callable, *args, seconds: float = TOLD_SECONDS) -> Any:
        """`post`, waited for at most `seconds`: None when it took longer or failed."""
        try:
            return self.post(function, *args).result(seconds)
        except FutureTimeout:
            log.warning('A notification took longer than %s s', seconds)
        except Exception:
            pass
        return None

    def close(self, seconds: float = CALL_SECONDS):
        """End the thread once what was posted before is done, waiting `seconds` at most."""
        if self._thread is None:
            return
        self.run(lambda: None, seconds=seconds)
        loop = self._loop
        if loop is not None:
            self.post(loop.quit)
        self._thread.join(seconds)
        self._thread = None

    # The bus, on the sender's thread.

    def _connection(self) -> Any:
        if self._bus is not None and not self._bus.is_closed():
            return self._bus
        self._bus = None
        address = session_address() if self.address is None else self.address
        if not address:
            return None
        from gi.repository import Gio, GLib
        found: list = []
        cancel = Gio.Cancellable()
        flags = Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION

        def made(_source, result):
            try:
                found.append(Gio.DBusConnection.new_for_address_finish(result))
            except GLib.Error as error:
                found.append(error)
        # Waited for in a context of its own, so that no job of the sender's runs meanwhile.
        waiting = GLib.MainContext()
        waiting.push_thread_default()
        try:
            Gio.DBusConnection.new_for_address(address, flags, None, cancel, made)
            late: list = []
            timer = GLib.timeout_source_new(int(CALL_SECONDS * 1000))

            def expired(*args):
                late.append(True)
                return False
            timer.set_callback(expired)
            timer.attach(waiting)
            while not found and not late:
                waiting.iteration(True)
            timer.destroy()
            if not found:
                cancel.cancel()
                while waiting.pending():
                    waiting.iteration(False)
        finally:
            waiting.pop_thread_default()
        if not found:
            log.warning('The session bus did not answer within %s s', CALL_SECONDS)
            return None
        if isinstance(found[0], GLib.Error):
            log.info('No session bus for notifications: %s', found[0].message)
            return None
        self._bus = found[0]
        self._bus.set_exit_on_close(False)
        bus, path, interface = CLASSIC
        self._bus.signal_subscribe(None, interface, 'ActionInvoked', path, None, Gio.DBusSignalFlags.NONE,
                                   self._invoked)
        self._bus.signal_subscribe(None, interface, 'ActivationToken', path, None, Gio.DBusSignalFlags.NONE,
                                   self._token)
        self._bus.signal_subscribe(None, interface, 'NotificationClosed', path, None, Gio.DBusSignalFlags.NONE,
                                   self._closed)
        self._capabilities = None
        return self._bus

    def _call(self, target: tuple, method: str, parameters, reply: Optional[str], started: bool = True):
        """One call, waited for at most `CALL_SECONDS`. `started`: the bus may start the name if nobody owns it."""
        from gi.repository import Gio, GLib
        bus = self._connection()
        if bus is None:
            raise ConnectionError('no session bus')
        name, path, interface = target
        flags = Gio.DBusCallFlags.NONE if started else Gio.DBusCallFlags.NO_AUTO_START
        return bus.call_sync(name, path, interface, method, parameters,
                             GLib.VariantType.new(reply) if reply else None, flags, int(CALL_SECONDS * 1000), None)

    def _desktop_owned(self) -> bool:
        """Whether the desktop's own service is one to try: outside a Flatpak, its name owned now. Never starts it."""
        from gi.repository import GLib
        if flatpak.in_flatpak():
            return False
        try:
            owned, = self._call(BUS, 'NameHasOwner', GLib.Variant('(s)', (GTK[0],)), '(b)').unpack()
        except Exception:
            return False
        return bool(owned)

    def add(self, notice: Notice, opens: bool = True) -> bool:
        """Send `notice`, replacing one of its id: by the desktop's own service (outside a Flatpak), else by the
        portal, else by the classic service. `opens`: whether it may offer Open where only this process can act on it
        (the classic service); the other two always offer it, as the application acts on it there."""
        from gi.repository import GLib
        target = GLib.Variant('s', notice.session_id)
        action = 'app.' + ACTION
        given = {'title': GLib.Variant('s', notice.title), 'body': GLib.Variant('s', notice.body),
                 'default-action': GLib.Variant('s', action), 'default-action-target': target}
        if notice.button:
            given['buttons'] = GLib.Variant('aa{sv}', [{'label': GLib.Variant('s', _('Open')),
                                                        'action': GLib.Variant('s', action), 'target': target}])
        if self._desktop_owned():
            try:
                self._call(GTK, 'AddNotification', GLib.Variant('(ssa{sv})', (self.app_id, notice.id, given)), None,
                           started=False)
                self._forget(notice.id, 'gtk')
                self._sent[notice.id] = ('gtk', None)
                return True
            except Exception as error:
                log.info('The desktop\'s own notification service did not take a notice: %s', _error_words(error))
        try:
            self._call(PORTAL, 'AddNotification', GLib.Variant('(sa{sv})', (notice.id, given)), None)
            self._forget(notice.id, 'portal')
            self._sent[notice.id] = ('portal', None)
            return True
        except Exception as error:
            log.info('The notification portal did not take a notice: %s', _error_words(error))
        if self._bus is None:
            return False
        try:
            capabilities = self._classic_capabilities()
            body = GLib.markup_escape_text(notice.body) if 'body-markup' in capabilities else notice.body
            actions = ['default', _('Open')] + (['open', _('Open')] if notice.button else []) \
                if opens and 'actions' in capabilities else []
            earlier = self._sent.get(notice.id)
            replaces = earlier[1] if earlier is not None and earlier[0] == 'classic' else 0
            number, = self._call(CLASSIC, 'Notify', GLib.Variant('(susssasa{sv}i)', (
                'Tureen', replaces, self.app_id, notice.title, body, actions,
                {'desktop-entry': GLib.Variant('s', self.app_id)}, -1)), '(u)').unpack()
        except Exception as error:
            log.info('No notification service took a notice: %s', _error_words(error))
            return False
        self._forget(notice.id, 'classic')
        self._sent[notice.id] = ('classic', number)
        self._classic[number] = (notice, bool(actions))
        return True

    def _classic_capabilities(self) -> list:
        if self._capabilities is None:
            self._capabilities = list(self._call(CLASSIC, 'GetCapabilities', None, '(as)').unpack()[0])
        return self._capabilities

    def has_service(self) -> bool:
        """Whether a notice could be sent now, without sending one: outside a Flatpak the desktop's own service's name
        owned on the bus; the portal's or the classic service's owned, or one the bus would start. On the sender's
        thread."""
        try:
            owned, = self._call(BUS, 'ListNames', None, '(as)').unpack()
            startable, = self._call(BUS, 'ListActivatableNames', None, '(as)').unpack()
        except Exception as error:
            # Said once for each reason: an outside client calling again and again would fill the log with it.
            words = _error_words(error)
            if words != self._unseen_said:
                self._unseen_said = words
                log.info('Whether a notification service is there could not be found: %s', words)
            return False
        self._unseen_said = None
        desktop = not flatpak.in_flatpak() and GTK[0] in owned  # owned only: it is never started
        return desktop or any(service[0] in owned or service[0] in startable for service in (PORTAL, CLASSIC))

    def remove(self, notice_id: str):
        """Withdraw a notice this sender sent, if it still stands."""
        sent = self._sent.pop(notice_id, None)
        if sent is not None:
            self._withdraw(notice_id, sent)

    def _withdraw(self, notice_id: str, sent: tuple):
        from gi.repository import GLib
        try:
            if sent[0] == 'gtk':
                self._call(GTK, 'RemoveNotification', GLib.Variant('(ss)', (self.app_id, notice_id)), None,
                           started=False)
            elif sent[0] == 'portal':
                self._call(PORTAL, 'RemoveNotification', GLib.Variant('(s)', (notice_id,)), None)
            else:
                self._classic.pop(sent[1], None)
                self._call(CLASSIC, 'CloseNotification', GLib.Variant('(u)', (sent[1],)), None)
        except Exception as error:
            log.info('A notice could not be withdrawn: %s', _error_words(error))

    def _forget(self, notice_id: str, way: str):
        """The notice of this id was just sent `way`: one sent before another way is withdrawn, so that no second
        stands; one sent the classic way is replaced by number and forgotten."""
        sent = self._sent.pop(notice_id, None)
        if sent is None:
            return
        if sent[0] != way:
            self._withdraw(notice_id, sent)
        elif sent[0] == 'classic':
            self._classic.pop(sent[1], None)

    # The classic service's signals, on the sender's thread.

    def _token(self, _bus, _sender, _path, _interface, _signal, parameters):
        number, token = parameters.unpack()
        if number in self._classic:
            self._tokens[number] = token

    def _closed(self, _bus, _sender, _path, _interface, _signal, parameters):
        number, _reason = parameters.unpack()
        shown = self._classic.pop(number, None)
        self._tokens.pop(number, None)
        if shown is not None and self._sent.get(shown[0].id, (None, None))[1] == number:
            del self._sent[shown[0].id]

    def _invoked(self, _bus, _sender, _path, _interface, _signal, parameters):
        """Open on a classic notice: the application's action, over the bus, by its name, which starts it if needed.
        Not waited for: the call goes on as the thread does other work."""
        from gi.repository import Gio, GLib
        number, key = parameters.unpack()
        shown = self._classic.get(number)
        if shown is None or not shown[1] or key not in ('default', 'open') or self._bus is None:
            return
        notice = shown[0]
        token = self._tokens.pop(number, None)
        platform = {'activation-token': GLib.Variant('s', token)} if token else {}
        path = '/' + self.app_id.replace('.', '/')

        def done(bus, result):
            try:
                bus.call_finish(result)
            except GLib.Error as error:
                log.warning('Tureen could not be opened from a notice: %s', error.message)
        self._bus.call(self.app_id, path, APPLICATION, 'ActivateAction',
                       GLib.Variant('(sava{sv})', (ACTION, [GLib.Variant('s', notice.session_id)], platform)),
                       None, Gio.DBusCallFlags.NONE, int(ACTIVATE_SECONDS * 1000), None, done)


def _error_words(error: BaseException) -> str:
    return getattr(error, 'message', None) or str(error) or type(error).__name__


class Notices:
    """The daemon's notices, made on its sender's thread: a question nobody attached can see (`waiting`, the engine's
    `notifier`), withdrawn once it is answered, expires or its run ends; and a run of a window that finished with
    nobody attached (`alone()`), once. Follows the engine's runs (`engine.listen`) from `start`."""

    def __init__(self, engine, sender: Sender, alone: Callable[[], bool]):
        self.engine, self.sender, self.alone = engine, sender, alone
        self._questions: dict = {}  # task id -> (closing, notice id)
        self._working: set = set()
        self._subscription: Optional[int] = None
        self.hushed = False  # `hush`: no run's end is told of any more

    def hush(self) -> None:
        """No notice of a run's end from now on: the daemon told to end (SIGTERM, SIGINT) closes its working runs as
        interrupted, as a session goes away, and tells nobody of them (`daemon.Daemon.stop`). A question's notice is
        still withdrawn as its run ends."""
        self.hushed = True

    def start(self) -> 'Notices':
        self.sender.start()
        self._subscription = self.engine.listen(lambda item: self.sender.post(self._moved, item.get('taskId')))
        return self

    def waiting(self, task_id: str) -> bool:
        """Whether a person was told that run `task_id` waits: told now, or already for this very question."""
        return bool(self.sender.run(self._waiting, task_id))

    def can_tell(self) -> bool:
        """Whether a person could be told now of a question nobody attached can see, before it is asked: a service
        on the bus (`Sender.has_service`), and `notify.approval` on. What an outside client's call has somebody to ask
        by with no window attached (`Engine.teller`)."""
        return bool(self.sender.run(self._can_tell))

    def message(self, notice: Notice) -> bool:
        """Send an agent's message to the person (`Engine.messenger`): whether a service took it. It is never withdrawn."""
        return bool(self.sender.run(self.sender.add, notice))

    def _can_tell(self) -> bool:
        return _switched_on(self.engine, NOTIFY_APPROVAL) and self.sender.has_service()

    def _waiting(self, task_id: str) -> bool:
        question = waiting_question(self.engine, task_id)
        if question is None or not told_of(question) or not _switched_on(self.engine, NOTIFY_APPROVAL):
            return False
        standing = self._questions.get(task_id)
        if standing is not None and standing[0] == question.closing:
            return True
        if standing is not None:
            self.sender.remove(standing[1])
        notice = question_notice(question)
        if not self.sender.add(notice):
            self._questions.pop(task_id, None)
            return False
        self._questions[task_id] = (question.closing, notice.id)
        return True

    def _moved(self, task_id: Optional[str]):
        if not task_id:
            return
        row = self.engine.get_run({'taskId': task_id})
        standing = self._questions.get(task_id)
        if standing is not None and (row is None or row['state'] not in rec.WAITING
                                     or row['last_sequence'] != standing[0]):
            del self._questions[task_id]
            self.sender.remove(standing[1])
        if row is None:
            self._working.discard(task_id)
        elif row['state'] in (rec.SUBMITTED, rec.WORKING):
            if window_run(row):
                self._working.add(task_id)
        elif row['state'] in rec.TERMINAL and task_id in self._working:
            if self.alone():
                self._finished(row)
            self._working.discard(task_id)

    def _finished(self, row: dict):
        self._working.discard(row['id'])
        if self.hushed or not _switched_on(self.engine, NOTIFY_RUN_FINISHED):
            return
        try:
            title = (self.engine.get_session({'contextId': row['session_id']}) or {}).get('title')
        except Exception:
            title = None
        notice = finished_notice(row, title, alone=True)
        if notice is not None:
            self.sender.add(notice, opens=False)

    def finished_alone(self):
        """The runs in progress when the last client left have finished: each not yet told of is told now, after
        what the sender has still to do."""
        def rest():
            for task_id in list(self._working):
                row = self.engine.get_run({'taskId': task_id})
                if row is not None and row['state'] in rec.TERMINAL and self.alone():
                    self._finished(row)
                if row is None or row['state'] in rec.TERMINAL:
                    self._working.discard(task_id)
        self.sender.run(rest)

    def close(self):
        if self._subscription is not None:
            try:
                self.engine.unsubscribe(self._subscription)
            except Exception:
                pass
            self._subscription = None
        self.sender.close()
