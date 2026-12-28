"""The quick ask window (step 8, WP-209): a small window with no header bar, a question, and its answer streamed
beneath it as Markdown, the earlier questions of the same session above. Enter sends, Escape closes, Stop stops.

Its session is a quick ask's (WP-208): every question is a plain chat, `chat_run.send_params(..., quick=True)`, in a
session whose id the window chooses as it first sends, so it is known before the engine answers. No tools, no
attachments, no approvals. Each run is followed as a tab follows one (`reader.Follower`), on the engine's threads; the
main loop only draws what was read. A run that fails, or ends waiting for an answer, is said in words with Retry, which
asks the same question again in place of the failed turn (`supersedes`).

The model is `quick_ask.model`, else `default_model` on the default host; with neither, the window says which
Preferences row to fill and offers to open Preferences. The picker lists the models a tab may use
(`allowedModels/list`'s `applies`, as a role's picker) and writes `quick_ask.model`; each question reads the setting
again as it is sent.

**Continue in Tureen** (once a question has been taken) makes the session an ordinary chat (`sessions/update` with
origin `window`) and opens it in the main window (`app.open-session`), which is built on this window's context if
there is none; quick ask then closes without deleting. **Closing** (Escape, the window manager, the application
quitting) deletes the session (`sessions/delete`, which stops a run that is working first): the window stays, unable
to be used, until the delete has been made or `CLOSE_SECONDS` have passed. It then lets go of its context unless the
main window holds it, and the application lets go of it (`closed`).

A lost connection is said in words. With no main window, the next question attaches again first
(`WindowContext.reattach`); with one, the main window's link does. A daemon that started again in between has swept
the session: the next question starts a new one, which the window says."""
import threading
import time
import uuid
import weakref
from gettext import gettext as _
from typing import Any, Callable, Optional

from gi.repository import Adw, GLib, Gtk

from . import chat_run
from .attach_failure import explain
from .drafts import writing
from .engine import attach
from .engine import reader as rd
from .engine import records as rec
from .markdown_view import MarkdownView
from .records import ModelTarget, RequestSettings
from .settings_registry import DEFAULT_MODEL as DEFAULT, QUICK_ASK_MODEL
from .widgets.role_picker import RolePicker, entries_of

# How long closing waits for the session's delete before the window goes all the same; the daemon's next start
# sweeps a session left behind.
CLOSE_SECONDS = 15.0
# The profile whose allowed models the picker offers: a tab's, which quick ask's runs are.
PROFILE = 'tab'
# The Preferences page that holds the two rows.
PAGE = 'general'
DEFAULT_MODEL = DEFAULT.key


class NoModel(Exception):
    """Neither setting names a model."""


def chosen(values: dict, directory) -> Optional[tuple]:
    """(host id, model) a question is asked of: `quick_ask.model`, else `default_model` on the default host (the
    first with none marked, as Preferences shows it); None with neither."""
    quick = values.get(QUICK_ASK_MODEL)
    if isinstance(quick, dict) and quick.get('hostId') and quick.get('model'):
        return quick['hostId'], quick['model']
    model, host = values.get(DEFAULT_MODEL), directory.default()
    if isinstance(model, str) and model and host is not None:
        return host['id'], model
    return None


def answer_of(reader) -> tuple:
    """What a run's reader holds, as the window draws it: (answer text, state, error, truncated)."""
    texts = []
    for stretch in reader.root.children:
        for item in stretch.children:
            if item.kind == rd.MESSAGE and item.fields.get('role') == 'assistant' and item.fields.get('owner') is None:
                texts.append(item.fields.get('text') or '')
    fields = reader.root.fields
    error = fields.get('error') or fields.get('statusMessage') or fields.get('fault')
    return '\n\n'.join(text for text in texts if text), fields.get('state'), error, bool(fields.get('truncated'))


class Exchange:
    """One question and its answer: the widgets, the run and what was last read of it."""

    def __init__(self, prompt: str):
        self.prompt = prompt
        self.task_id: Optional[str] = None
        self.reader: Optional[rd.RunReader] = None
        self.follower: Optional[rd.Follower] = None
        self.state: Optional[str] = rd.NEW
        self.stop_asked = False
        self.read = ('', rd.NEW, None, False)
        self._lock = threading.Lock()
        self._drawing = False
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.question = Gtk.Label(label=prompt, wrap=True, xalign=0, selectable=True, css_classes=['heading'])
        self.answer = MarkdownView()
        self.answer.update_property([Gtk.AccessibleProperty.LABEL], [_('Answer')])
        self.note = Gtk.Label(wrap=True, xalign=0, visible=False, selectable=True)
        self.retry = Gtk.Button(label=_('Retry'), halign=Gtk.Align.START, visible=False)
        for widget in (self.question, self.answer, self.note, self.retry):
            self.box.append(widget)

    @property
    def working(self) -> bool:
        return self.state in (rd.NEW, rd.WORKING)

    def say(self, words: str, error: bool = True, retry: bool = True) -> None:
        self.note.set_text(words)
        self.note.set_visible(bool(words))
        for name in ('error', 'dim-label'):
            self.note.remove_css_class(name)
        if words:
            self.note.add_css_class('error' if error else 'dim-label')
        self.retry.set_visible(retry and bool(words) and error)


@Gtk.Template(resource_path='/io/github/jackrabbithanna/Tureen/quick_ask.ui')
class QuickAskWindow(Adw.ApplicationWindow):
    """See the module. `context` is the main window's when there is one; with none, the window makes its own with
    `open_context` (the application's, off the main loop, as the start-up window does; `data` names the folder in
    what it says when it cannot). `closed(window)` is told once the window has gone."""
    __gtype_name__ = 'TureenQuickAskWindow'

    entry = Gtk.Template.Child()
    answers = Gtk.Template.Child()
    scroller = Gtk.Template.Child()
    status = Gtk.Template.Child()
    status_label = Gtk.Template.Child()
    status_button = Gtk.Template.Child()
    picker_box = Gtk.Template.Child()
    continue_button = Gtk.Template.Child()
    stop_button = Gtk.Template.Child()
    content_box = Gtk.Template.Child()

    def __init__(self, context=None, open_context: Optional[Callable] = None, data=None,
                 closed: Optional[Callable] = None, **kwargs):
        super().__init__(**kwargs)
        self.context: Any = None  # the window's context (`WindowContext`), once attached
        self.open_context, self._closed_callback = open_context, closed
        self.data = data or attach.data_folder()  # named in what a failed attach says, as the start-up window names it
        self.exchanges: list = []
        self.session: Optional[str] = None  # the session's id, once the engine has taken a question
        self._made: list = []  # every session id handed to the engine, taken or not: what closing deletes
        self.sending: Optional[Exchange] = None
        self.values: dict = {}  # the two settings, as last read
        self.picker: Optional[RolePicker] = None
        self.preferences = None
        self.lost = False
        self.closing = False
        self.continued = False
        self._done = False
        self._deleting = 0  # deletes asked and not yet answered
        self._delete_asked = False
        self._closing_since = self._delete_since = 0.0
        self._continuing = False  # a Continue asked and not yet answered
        self._attaching = False
        self._action: Optional[Callable] = None  # what the status's button does
        self._disconnect: list = []
        self.entry.connect('activate', lambda *args: self.send())
        self.stop_button.connect('clicked', lambda *args: self.stop())
        self.continue_button.connect('clicked', lambda *args: self.continue_in_tureen())
        self.status_button.connect('clicked', lambda *args: self._action() if self._action else None)
        escape = Gtk.ShortcutController(scope=Gtk.ShortcutScope.MANAGED)
        escape.add_shortcut(Gtk.Shortcut(trigger=Gtk.ShortcutTrigger.parse_string('Escape'),
                                         action=Gtk.CallbackAction.new(lambda *args: self.close() or True)))
        self.add_controller(escape)
        self.connect('close-request', self._close_requested)
        self.set_focus(self.entry)
        if context is not None:
            self._ready(context)
        else:
            self._attach()

    # The context.

    def _attach(self):
        """Make the context on a thread of its own, as the start-up window does; said meanwhile, and Retry if not."""
        if self._attaching or self.closing:
            return
        self._attaching = True
        self._say(_('Opening Tureen'))

        def work():
            context, error = None, None
            try:
                context = self.open_context()
                context.directory.ensure_loaded()
            except Exception as exc:
                error = exc
            GLib.idle_add(self._attached, context, error)
        threading.Thread(target=work, name='TureenQuickAskStart', daemon=True).start()

    def _attached(self, context, error):
        self._attaching = False
        if self.closing:
            if context is not None:
                context.close()
            if self._delete_asked:
                self._finish()
            return False
        if error is not None:
            if context is not None:
                context.close()
            title, text = explain(error, self.data)
            self._say(f'{title}\n{text}', _('Retry'), self._attach)
            return False
        self._ready(context)
        return False

    def _ready(self, context):
        self.context = context
        self.picker = RolePicker(context.directory, 'chat', _('Quick Ask'), _('Default model'), plans=False)
        self.picker.connect('changed', self._picked)
        self.picker_box.append(self.picker)
        directory = context.directory
        self._disconnect = [directory.connect('settings', self._settings_noticed),
                            directory.connect('roles', lambda *args: self._read_settings()),
                            directory.connect('hosts', lambda *args: self._show_model())]
        mine = weakref.ref(self)

        def lost(reason):
            window = mine()
            if window is not None:
                GLib.idle_add(window._lost)
        context.on_lost(lost)
        self._say('')
        self._read_settings()
        app = self.get_application()
        if app is not None and hasattr(app, 'context_made'):
            app.context_made(context)  # quick ask's key, bound again if the user set it (WP-211)

    def _lost(self):
        if not self.closing and not self._done:
            self.lost = True
            self._say(_('The connection to Tureen’s background service was lost. The next question connects again.'))
        return False

    def _submit(self, work) -> bool:
        try:
            self.context.services.control.submit(work)
            return True
        except RuntimeError:  # the workers were shut down as the application quit
            return False

    # What the status says: opening, no model, a lost connection; with a button where there is something to do.

    def _say(self, words: str, button: Optional[str] = None, action: Optional[Callable] = None):
        self.status_label.set_text(words)
        self.status.set_visible(bool(words))
        self.status_button.set_visible(button is not None)
        if button is not None:
            self.status_button.set_label(button)
        self._action = action

    # The model.

    def _settings_noticed(self, keys):
        if QUICK_ASK_MODEL in keys or DEFAULT_MODEL in keys:
            self._read_settings()

    def _read_settings(self):
        if self.context is None or self.closing:
            return
        engine = self.context.engine

        def work():
            found = None
            try:
                values = engine.get_settings({'keys': [QUICK_ASK_MODEL, DEFAULT_MODEL]})['values']
                allowed = engine.list_allowed_models({'profile': PROFILE})['applies']
                found = ({key: value['value'] for key, value in values.items()}, allowed)
            except Exception:
                pass  # said when a question is sent
            GLib.idle_add(self._settings_read, found)
        self._submit(work)

    def _settings_read(self, found):
        if found is None or self.closing or self._done:
            return False
        self.values, allowed = found
        self.picker.set_allowed(entries_of(allowed))
        self._show_model()
        return False

    def _show_model(self):
        if self.picker is None or self._done:
            return
        quick = self.values.get(QUICK_ASK_MODEL)
        default = self.values.get(DEFAULT_MODEL)
        self.picker.set_default(_('Default model ({0})').format(default) if default else _('Default model'))
        self.picker.select((quick['hostId'], quick['model']) if isinstance(quick, dict) else None)
        if chosen(self.values, self.context.directory) is None:
            self._no_model()
        elif self._action == self.open_preferences:
            self._say('')

    def _no_model(self):
        self._say(_('No model is set for quick ask. Choose one below, or fill “Quick ask model” or “Default model” '
                    'in Preferences, under General.'), _('Open Preferences'), self.open_preferences)

    def _picked(self, picker):
        """A model chosen, or the default: `quick_ask.model` written, or cleared."""
        selection, engine = picker.selection(), self.context.engine
        if selection is None:
            self.values.pop(QUICK_ASK_MODEL, None)
        else:
            self.values[QUICK_ASK_MODEL] = {'hostId': selection[0], 'model': selection[1]}
        value = self.values.get(QUICK_ASK_MODEL)

        def work():
            try:
                if value is None:
                    engine.clear_setting({'key': QUICK_ASK_MODEL})
                else:
                    engine.set_setting({'key': QUICK_ASK_MODEL, 'value': value})
            except Exception as exc:
                GLib.idle_add(self._refused, str(exc) or _('Error occurred.'))
        self._submit(work)
        self._show_model()

    def _refused(self, words):
        """A choice the engine refused: said, and the picker shown what is stored again."""
        if not self._done and not self.closing:
            self._say(words)
            self._read_settings()
        return False

    def open_preferences(self):
        """Preferences over this window, at the page with the two models' rows."""
        if self.context is None or self.closing:
            return
        if self.preferences is None:
            from .preferences import PreferencesDialog
            app = self.get_application()
            self.preferences = PreferencesDialog(self.context, shortcut=getattr(app, 'global_shortcut', None))
            self.preferences.connect('closed', lambda *args: setattr(self, 'preferences', None))
        self.preferences.set_visible_page_name(PAGE)
        self.preferences.present(self)

    # Asking.

    def send(self, retry: Optional[Exchange] = None):
        """Ask what the entry holds (or, with `retry`, that exchange's question again in its place); one at a time."""
        if (self.context is None or self.closing or self.sending is not None
                or any(exchange.working for exchange in self.exchanges if exchange is not retry)):
            return
        if retry is None:
            prompt = self.entry.get_text().strip()
            if not prompt:
                return
            exchange = Exchange(prompt)
            exchange.retry.connect('clicked', lambda *args: self.send(retry=exchange))
            for earlier in self.exchanges:
                earlier.retry.set_visible(False)  # only the last question is asked again
            self.exchanges.append(exchange)
            self.answers.append(exchange.box)
            self.entry.set_text('')
        else:
            exchange = retry
            exchange.answer.update('')
            exchange.say('')
        supersedes = chat_run.turn_of(retry.reader.tree())[2] if retry is not None and retry.reader else None
        # The run asked before is followed no more: what its follower still says is not this one's.
        old, exchange.follower = exchange.follower, None
        if old is not None:
            self._submit(old.close)
        with exchange._lock:
            exchange.reader, exchange._drawing = None, False
        exchange.state, exchange.stop_asked, exchange.task_id = rd.NEW, False, None
        self.sending = exchange
        self._controls()
        self._scroll()
        context, directory = self.context, self.context.directory
        engine, alone = context.engine, self._main_context() is not context
        # Asked whether the session is still there only after a lost connection: a daemon started again sweeps it.
        session, lost = self.session, self.lost
        # A new session's id, remembered before it is sent: closing deletes it even if the answer never comes.
        fresh = str(uuid.uuid4())
        if session is None or lost:
            self._made.append(fresh)

        def work():
            sent = {'task': None, 'error': None, 'session': session, 'restarted': False}
            try:
                if context.lost is not None and alone:
                    context.reattach()  # quick ask alone: the main window's link attaches it otherwise
                values = {key: found['value'] for key, found in engine.get_settings(
                    {'keys': [QUICK_ASK_MODEL, DEFAULT_MODEL]})['values'].items()}
                sent['values'] = values
                target = chosen(values, directory)
                if target is None:
                    raise NoModel()
                if session is not None and lost and engine.get_session({'contextId': session}) is None:
                    sent['restarted'] = True  # swept by a daemon that started again
                    sent['session'] = None
                made = sent['session'] or fresh
                sent['session'] = made
                host = directory.host(target[0]) or {}
                settings = RequestSettings(target=ModelTarget(target[0], host.get('hostname'), target[1],
                                                              host.get('name')))
                sent['task'] = engine.send(chat_run.send_params(
                    settings, exchange.prompt, (), made, supersedes=None if sent['restarted'] else supersedes,
                    quick=True))
            except Exception as exc:
                sent['error'] = exc
            GLib.idle_add(self._sent, exchange, sent)
        if not self._submit(work):
            self.sending = None
            exchange.state = rd.FAILED
            self._controls()

    def _main_context(self):
        app = self.get_application()
        main = app.main_window() if app is not None and hasattr(app, 'main_window') else None
        return main.context if main is not None else None

    def _sent(self, exchange, sent):
        self.sending = None
        if self._delete_asked and sent['session'] is not None:
            # Closed while it was sent: the delete may have come first, so it is asked again now.
            self._delete([sent['session']])
        if 'values' in sent:
            self.values = sent['values']
        task, error = sent['task'], sent['error']
        if task is not None and (self.closing or exchange.stop_asked) and task['status']['state'] not in rec.TERMINAL:
            # Stopped while it was sent: stopped now the engine has it. Closing deletes it all the same.
            self._submit(lambda: self._cancel(task['id']))
        if self._done:
            return False
        if isinstance(error, NoModel):
            self._forget(exchange)
            self._show_model()
            self._controls()
            return False
        if sent['restarted']:
            self._say(_('Tureen’s background service started again, and the questions before were lost with it. '
                        'This one starts afresh.'))
        elif error is None and self.lost:
            self.lost = False
            self._say('')
            self._show_model()
        if error is not None:
            exchange.state = rd.FAILED
            exchange.say(str(error) or _('Error occurred.'))
            self._controls()
            return False
        self.session = task['contextId']
        exchange.task_id = task['id']
        if task['status']['state'] == rec.REJECTED:
            said = task['status'].get('message') or {}
            exchange.state = rd.REJECTED
            exchange.say(''.join(part.get('text', '') for part in said.get('parts', [])) or _('Error occurred.'))
        else:
            self._follow(exchange)
        self._controls()
        return False

    def _forget(self, exchange):
        """A question that was never sent: its words go back into the entry."""
        if exchange in self.exchanges:
            self.exchanges.remove(exchange)
            self.answers.remove(exchange.box)
        if not self.entry.get_text():
            self.entry.set_text(exchange.prompt)

    def _follow(self, exchange):
        """Follow the run on a worker and the engine's threads; each change read is drawn on the main loop."""
        reader = rd.RunReader(exchange.task_id)
        exchange.reader = reader

        def observed(_changes):
            with exchange._lock:
                if exchange.reader is not reader:
                    return  # a run asked again: this one is no longer shown
                exchange.read = answer_of(reader)
                if exchange._drawing:
                    return
                exchange._drawing = True
            GLib.idle_add(self._draw, exchange, False, reader)
        reader.observer = observed
        follower = exchange.follower = rd.Follower(
            self.context.engine, exchange.task_id, reader=reader,
            ended=lambda state: GLib.idle_add(self._draw, exchange, True, reader))

        def work():
            try:
                follower.start()
            except Exception as exc:
                follower.close()
                words = str(exc) or _('Error occurred.')
                GLib.idle_add(self._unfollowed, exchange, words, reader)
        self._submit(work)

    def _unfollowed(self, exchange, words, reader):
        if exchange.reader is not reader:
            return False
        exchange.follower = None
        if not self._done:
            exchange.state = rd.FAILED
            exchange.say(words)
            self._controls()
        return False

    def _draw(self, exchange, ended, reader):
        """Draw what `reader` read of `exchange`'s run; nothing if the exchange has been asked again since."""
        with exchange._lock:
            if exchange.reader is not reader:
                return False
            exchange._drawing = False
            text, state, error, truncated = exchange.read
        if ended:
            exchange.follower = None
        if self._done or self.closing:
            return False
        # A stream that ended with the run still going was cut off: the connection went, or the reader failed.
        exchange.state = rd.FAILED if truncated or ended and state in (rd.NEW, rd.WORKING) else state
        exchange.answer.update(text, streaming=exchange.working)
        if truncated:
            exchange.say(_('Interrupted'))
        elif exchange.state in (rd.FAILED, rd.REJECTED):
            exchange.say(error or _('Error occurred.'))
        elif exchange.state in (rd.WAITING, rd.PENDING):
            exchange.say(_('The answer stopped to wait for an answer of yours, which quick ask cannot take. Continue '
                           'in Tureen to answer it.'), retry=False)
        elif exchange.state == rd.CANCELLED:
            exchange.say(_('Stopped'), error=False)
        else:
            exchange.say('')
        self._controls()
        self._scroll()
        return False

    def stop(self):
        """Stop the question being answered: once the engine has it, if it is still being sent."""
        exchange = self.sending or next((found for found in reversed(self.exchanges) if found.working), None)
        if exchange is None or exchange.stop_asked:
            return
        exchange.stop_asked = True
        if exchange.task_id is not None:
            task_id = exchange.task_id
            self._submit(lambda: self._cancel(task_id))
        self._controls()

    def _cancel(self, task_id):
        try:
            self.context.engine.cancel_task({'id': task_id})
        except Exception:
            pass  # it ended first, or the connection went: what it says comes by its events

    def _controls(self):
        working = self.sending is not None or any(exchange.working and exchange.task_id for exchange in self.exchanges)
        stopping = any(exchange.stop_asked and exchange.working for exchange in self.exchanges)
        self.stop_button.set_visible(working)
        self.stop_button.set_sensitive(not stopping)
        self.continue_button.set_visible(self.session is not None)
        self.continue_button.set_sensitive(self.session is not None and self.sending is None and not self.closing)

    def _scroll(self):
        adjustment = self.scroller.get_vadjustment()
        GLib.idle_add(lambda: adjustment.set_value(adjustment.get_upper() - adjustment.get_page_size()) or False)

    # Continue in Tureen.

    def continue_in_tureen(self):
        """The session to the history, as an ordinary chat, then shown in the main window; this window closes and
        deletes nothing."""
        if self.session is None or self.sending is not None or self.closing or self.continued:
            return
        session, engine = self.session, self.context.engine
        self.continued = self._continuing = True
        self.continue_button.set_sensitive(False)

        def work():
            error = None
            try:
                engine.update_session({'contextId': session, 'origin': 'window'})
            except Exception as exc:
                error = str(exc) or _('Error occurred.')
            GLib.idle_add(self._continued, session, error)
        if not self._submit(work):
            self.continued = self._continuing = False

    def _continued(self, session, error):
        """The session moved, or not. Closing waits for this: moved, it is opened all the same and not deleted;
        not moved, closing deletes it as it deletes any."""
        self._continuing = False
        if self._done:
            return False
        if error is not None:
            self.continued = False
            if not self.closing:
                self._say(error)
                self._controls()
            return False
        self._unfollow()
        app = self.get_application()
        if app is not None:
            app.activate_action('open-session', GLib.Variant('s', session))
        self.close()
        return False

    def _unfollow(self):
        """Stop following every run: on a worker, since it tells the engine."""
        for exchange in self.exchanges:
            follower, exchange.follower = exchange.follower, None
            if follower is not None:
                self._submit(follower.close)  # refused: the workers are gone, and the connection with them

    # Closing.

    def _close_requested(self, *args):
        if self._done:
            return False
        self._begin_close()
        return True

    def _begin_close(self):
        if self.closing:
            return
        self.closing = True
        self._closing_since = time.monotonic()
        self.content_box.set_sensitive(False)
        if self.preferences is not None:
            self.preferences.force_close()
        if self.context is None:
            # Still attaching, or it could not: nothing was asked. A context made after all is let go as it comes.
            self._delete_asked = True
            if not self._attaching:
                self._finish()
            return
        GLib.timeout_add(50, self._poll_close)

    def _poll_close(self):
        """Wait for a question being sent and a Continue being asked, as long as `CLOSE_SECONDS`; then ask the delete
        of every session id handed to the engine (but one continued), and wait for it as long again."""
        now = time.monotonic()
        if not self._delete_asked:
            if (self.sending is not None or self._continuing) and now - self._closing_since < CLOSE_SECONDS:
                return True
            self._delete_asked, self._delete_since = True, now
            self._unfollow()
            self._delete([made for made in self._made if not (self.continued and made == self.session)])
            return True
        if (self._deleting or writing()) and now - self._delete_since < CLOSE_SECONDS:
            return True
        self._finish()
        return False

    def _delete(self, sessions):
        """`sessions/delete` for each, on a worker; one never made is refused, which is nothing to say."""
        if not sessions:
            return
        engine = self.context.engine
        self._deleting += 1

        def delete():
            try:
                for session in sessions:
                    try:
                        engine.delete_session({'contextId': session})
                    except Exception:
                        pass  # never made, or the connection went: the daemon's next start sweeps it
            finally:
                GLib.idle_add(self._delete_answered)
        if not self._submit(delete):
            self._deleting -= 1

    def _delete_answered(self):
        self._deleting -= 1
        return False

    def _finish(self):
        """Let go of the context unless the main window holds it, then go, from the main loop's next turn."""
        if self._done:
            return
        self._done = True
        for disconnect in self._disconnect:
            disconnect()
        if self.picker is not None:
            self.picker.dispose_picker()
        context = self.context
        if context is not None and self._main_context() is not context:
            context.close()
        GLib.idle_add(self._gone)

    @property
    def finished(self) -> bool:
        """Whether it has let go of its context and is going."""
        return self._done

    def _gone(self):
        self.close()
        if self._closed_callback is not None:
            self._closed_callback(self)
        return False
