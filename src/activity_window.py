"""The Activity window: what commands and outside MCP clients did (step 4, decisions 8 and 11; UI5; step 5, WP-136
and WP-138), apart from the history.

A window of the application, one at a time, opened from the main menu, and by a link or a notice's Open on a
command's or an outside client's session (`TureenWindow.open_session`). It lists the activity record's sessions
(`sessions/list` by both origins of `history.ACTIVITY`, a command's `cli` and an outside client's `mcp`, their tool
runs among them), newest made first, a page at a time with Show more, and above them, with the first page, every
session of an outside client whose run waits for an answer in Tureen (`ListTasks` by each waiting state), each once:
each by its title, from where (its origin, read from the session), when it was started, how its newest run ended or
where it stands, and what its runs cost, in the words `tureen history` uses (`run_words`). A command's says what ran
(its kind, a tool run by its tool's title); an outside client's, titled by the client's name ("MCP: …"), how many
calls it made and how they ended, but for an agent's run the client started (WP-359), which is a session of its own and
says what a command's agent run does. A run that waits says so; a run whose client asks its own user (WP-137) says that
it waits for the client's user, and nothing here answers it. The list is read again whenever the engine says a
session was made, changed or removed, or a run moved (the notices the sidebars follow, `WindowLink`).

A row opens its session on a page of its own, read-only, in the shared `Timeline`: nothing is sent from it but an
answer. A command's run that waits for the window (`--ask-window`, WP-108) shows its question as the large card the
Agents tab draws, answered the same way (`answering`), the window being a window client; so does an outside client's
call that waits for the window, its page titled by the session's, which names the client ("MCP: …"). A run that works
is followed as it goes, and once a page has loaded what came of its session is read (`sessions/seen`); a run whose client asks its own user shows its question with no answer to give. A run with
sub-agents (WP-262) says how many and how many work, and lists them above its timeline, each with its state and Stop
while it works (`runs/stopSubagent`), as its timeline draws each under the call that started it. Keep in
History moves a command's session of a kind the history lists to the history (`sessions/update`, origin `cli` to
`window`), where its section's sidebar lists it; a tool run's session, an outside client's among them, has no section
and is not offered it. Delete removes it, after the question the history asks; an outside client's next call then
starts a new session.

The foot says how long the activity is kept (`activity.keep_days`, one value for both origins, as the sweep reads
it)."""
from gettext import gettext as _, ngettext
import logging
from types import SimpleNamespace

from gi.repository import Adw, Gio, GLib, Gtk, Pango

from .engine import reader as rd
from .engine import records as rec
from .engine.reader import SessionReader
from .history import ACTIVITY, HISTORY, LISTED, display_chat_title
from . import run_words
from .run_words import cost_words, is_compact, read_runs, spending, state_words, when
from .settings_registry import KEEP_DAYS
from .widgets import timeline as tl
from .widgets.agent_view import AgentRows, AgentsList
from .widgets.answering import Answering, asks_client, newest, waits
from .widgets.project_defaults import AsksModels

log = logging.getLogger(__name__)

# How many sessions a page of the list holds, and the most one read may ask for (`own.PAGE_MOST`).
PAGE = 20
MOST = 100
# The activity's origins the list is read by: a command's and an outside client's.
ORIGIN = ACTIVITY[0]
OUTSIDE = ACTIVITY[1]
# The profile a command's runs resolve their settings for, the activity's keeping among them.
PROFILE = 'cli'
# A run's states, as its log reads, in which it may still be stopped.
LIVE = (rd.NEW, rd.WORKING, rd.WAITING, rd.PENDING)


def kind_words(kind, tool_title=None):
    """What ran, in words: the session's kind, a tool run by its tool's title."""
    if kind == 'tool':
        return tool_title or _('Tool Run')
    return {'chat': _('Chat'), 'decision': _('Decision'), 'image': _('Image'), 'agent': _('Agent Run')}.get(
        kind, tl.plain(kind))


def counts_calls(session) -> bool:
    """Whether a session is an outside client's calls, one run for each, said by how many there are and how they ended.
    An agent's run the client started (`run_agent`, WP-359) is a session of its own, said as any agent's run."""
    return session.get('origin') == OUTSIDE and session.get('kind') != 'agent'


def origin_words(origin):
    """Where a session came from, in words."""
    return {ORIGIN: _('From a command'), OUTSIDE: _('From an MCP client')}.get(origin, tl.plain(origin))


def calls_words(count):
    """How many calls an outside client's session holds, in words."""
    return ngettext('{0} call', '{0} calls', count).format(count)


def run_state(reader):
    """How a run ended or where it stands, in words; one whose outside client asks its own user, that it waits for
    that user."""
    if waits(reader) and asks_client(reader):
        return _('waiting for the client’s user')
    return state_words(reader.root.fields)


def endings_words(readers) -> str:
    """How a session's runs ended, in words: each ending and how many ended so, in the order first met."""
    counted: dict = {}
    for reader in readers:
        words = run_state(reader)
        counted[words] = counted.get(words, 0) + 1
    return ', '.join(_('{0}: {1}').format(words, count) for words, count in counted.items())


def waiting_outside(engine):
    """The sessions of outside clients whose run waits for an answer in Tureen, newest made first, read off the main
    loop. A run whose client asks its own user (WP-137) is the client's alone to answer, and does not count."""
    found, read = {}, {}
    for state in rec.WAITING:
        for task in engine.list_tasks({'status': state, 'pageSize': MOST})['tasks']:
            context_id = task.get('contextId')
            if not context_id or context_id in found:
                continue
            if context_id not in read:
                read[context_id] = engine.get_session({'contextId': context_id})
            session = read[context_id]
            if session is None or session.get('origin') != OUTSIDE:
                continue
            row = engine.get_run({'taskId': task['id']})
            if row is None or not rec.asks_client(row.get('request')):
                found[context_id] = session
    return sorted(found.values(), key=lambda session: session.get('createdAt') or '', reverse=True)


def kept_words(days):
    """How long the activity is kept, in words; None when the setting does not read as a number of days."""
    if isinstance(days, bool) or not isinstance(days, int) or days < 0:
        return None
    if days == 0:
        return _('Kept for ever: nothing here is removed by its age.')
    return ngettext('Kept for {0} day after it was last active, then removed.',
                    'Kept for {0} days after it was last active, then removed.', days).format(days)


def summary(engine, session):
    """What the list says of a session, read off the main loop: its record, its runs folded, the newest run's
    fields and tool, whether it waits, and what its runs cost."""
    runs = read_runs(engine.read_session, session['contextId'])
    readers = SessionReader.fold(runs)
    last = next((reader for reader in reversed(readers) if not is_compact(reader.root.fields)), None)
    known, unknown = None, False
    for reader in readers:
        spent, missing = spending(reader)
        if spent is not None:
            known = (known or 0) + spent
        unknown = unknown or missing
    request = (last.root.fields.get('request') or {}) if last is not None else {}
    return SimpleNamespace(session=session, fields=last.root.fields if last is not None else None,
                           tool=request.get('name') if isinstance(request.get('name'), str) else None,
                           waits=last is not None and waits(last) and not asks_client(last), known=known,
                           unknown=unknown, calls=len(readers), endings=endings_words(readers),
                           ending=run_state(last) if last is not None else '')


class ActivityRow(Adw.ActionRow):
    """A session of the list: its title, what ran (a command's) or how many calls and how they ended (an outside
    client's), from where, when and its cost under it, and how its newest run ended."""

    def __init__(self, found, tool_title):
        session = found.session
        super().__init__(activatable=True, use_markup=False)
        self.session_id = session['contextId']
        self.kind = kind_words(session['kind'], tool_title)
        self.set_title(tl.plain(display_chat_title(session.get('title') or '')) or self.kind)
        ran = ([calls_words(found.calls), found.endings] if counts_calls(session) else [self.kind])
        self.words = [*ran, origin_words(session.get('origin')), when(session.get('createdAt')),
                      cost_words(found.known, found.unknown)]
        self.set_subtitle(' · '.join(word for word in self.words if word))
        self.ending = found.ending
        self.waits = found.waits
        # One line: the words of an ending are short, and cut at the end if they must be.
        self.state = Gtk.Label(label=self.ending, xalign=1, valign=Gtk.Align.CENTER, ellipsize=Pango.EllipsizeMode.END,
                               css_classes=['accent' if self.waits else 'dim-label'])
        self.add_suffix(self.state)
        self.add_suffix(Gtk.Image(icon_name='go-next-symbolic'))


class SessionPage(Adw.NavigationPage):
    """A session of the activity, read-only: its timeline, what it is in words, its waiting run's card, and Keep in
    History and Delete."""

    def __init__(self, window, session_id):
        super().__init__(title=_('Activity'))  # no tag: one popped keeps its tag until its transition ends
        self.window, self.session_id = window, session_id
        self.engine, self.context = window.engine, window.context
        self.session = None
        self.closed = False
        self.error = ''
        self._stopping = False
        self._shown_state = None
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.facts = Gtk.Label(wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, xalign=0, margin_start=12,
                               margin_end=12, margin_top=6, css_classes=['dim-label'])
        # Drawn as the Agents tab draws a session, whatever its kind; nothing is opened from it.
        self.rows = AgentRows(self.engine, self.context.directory, self._submit)
        self.timeline = self.rows.make_timeline(vexpand=True)
        self.asks = AsksModels(self, self.engine, self.context.directory)
        # Closing the page leaves its run as it is: an answer in flight goes on, and nothing is stopped.
        self.answers = self.rows.answers = Answering(
            self.engine, self.context.directory, self.timeline, window.call, session=lambda: self.session_id,
            profile=PROFILE, closing=lambda: False, blocked=lambda: self.closed, gone=lambda: self.closed,
            said=self._said, refresh=self._refresh, cancel=self._cancel, ask=self.asks.ask_answer)
        self.timeline.connect('answer', lambda _timeline, task_id, interrupt_id, payload:
                              self.answers.answered(task_id, interrupt_id, payload))
        self.timeline.connect('stop', lambda *args: self.stop())
        # An outside server's start for a run, cancelled alone (`runs/stopSubagent`).
        self.timeline.connect('stop-subagent', lambda _timeline, task_id, subagent: window.call(
            lambda: self.engine.stop_subagent({'taskId': task_id, 'subagentRunId': subagent})))
        self.timeline.connect('run-changed', lambda *args: self._run_changed())
        self.timeline.connect('loaded', lambda *args: self._loaded())
        self.notice = Gtk.Label(wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, xalign=0, selectable=True,
                                margin_start=12, margin_end=12, visible=False, css_classes=['error'])
        # The newest run's sub-agents (WP-262), each with Stop while it works.
        self.agents = AgentsList(lambda task_id, agent, failed: window.call(
            lambda: self.engine.stop_subagent({'taskId': task_id, 'subagentRunId': agent}),
            lambda _result, error: failed() if error is not None and not self.closed else None))
        for child in (self.facts, self.agents, self.timeline, self.notice):
            box.append(child)
        view.set_content(box)
        actions = Gtk.Box(spacing=6, margin_start=12, margin_end=12, margin_top=6, margin_bottom=6)
        # The newest run's file changes put back, once asked, as the Agents tab does (`reverting`).
        self.revert_all_button = Gtk.Button(label=_('Revert All…'), visible=False)
        self.revert_all_button.connect('clicked', lambda *args: self.rows.reverting.revert_all(newest(self.timeline)))
        self.rows.changes_read = self._refresh
        # What the run at work has changed so far; its line comes as it ends (WP-377).
        self.show_changes_button = Gtk.Button(label=_('Show Changes'), visible=False)
        self.show_changes_button.connect('clicked',
                                         lambda *_args: self.rows.open_changes(self.rows.show_changes_run()))
        # The newest run, once it has ended, drawn by Tureen (WP-402).
        self.run_diagram_button = Gtk.Button(label=_('Show as Diagram'), visible=False)
        self.run_diagram_button.connect('clicked', lambda *_args: self.rows.show_run(
            self.run_diagram_button, self._diagram_failed))
        actions.append(self.run_diagram_button)
        actions.append(self.show_changes_button)
        actions.append(self.revert_all_button)
        self.keep_button = Gtk.Button(label=_('Keep in History'), visible=False)
        self.keep_button.connect('clicked', lambda *args: self.keep())
        self.delete_button = Gtk.Button(label=_('Delete'), css_classes=['destructive-action'])
        self.delete_button.connect('clicked', lambda *args: self.delete())
        actions.append(self.keep_button)
        actions.append(self.delete_button)
        view.add_bottom_bar(actions)
        self.set_child(view)
        self.timeline.open(self.engine, session_id)
        self._read()

    def _submit(self, work):
        try:
            self.context.services.control.submit(work)
            return True
        except RuntimeError:
            return False

    def _read(self):
        """The session's record: its title, and whether it may be kept in the history."""
        def read(session, error):
            if self.closed:
                return
            if error is not None:
                self._said(str(error))
            self.session = session
            if session is not None:
                self.set_title(tl.plain(display_chat_title(session.get('title') or '')) or _('Activity'))
            self.keep_button.set_visible(session is not None and session.get('origin') == ORIGIN
                                         and session.get('kind') in LISTED)
            self._refresh()
        self.window.call(lambda: self.engine.get_session({'contextId': self.session_id}), read)

    def _said(self, words):
        self.error = words

    def _diagram_failed(self, words):
        if not self.closed:
            self._said(words)
            self._refresh()

    def _cancel(self, task_id):
        def stopped(_result, error):
            if error is not None and not self.closed:
                self._stopping = False
                self._refresh()
        self.window.call(lambda: self.engine.cancel_task({'id': task_id}), stopped)

    def stop(self):
        """Stop Run on the card: the newest run stopped, as the tab's Stop does."""
        reader = newest(self.timeline)
        if reader is None or self._stopping or self.closed or reader.root.fields.get('state') not in LIVE:
            return
        self._stopping = True
        self._cancel(reader.task_id)
        self._refresh()

    def _loaded(self):
        """The person sees the session: what came of it is read (`sessions/seen`). It is in no tab, and one of a project that failed would
        stay under Needs attention on that one's page."""
        if not self.closed:
            self.window.main.mark_seen(self.session_id)
        self._run_changed()

    def _run_changed(self):
        if self.closed:
            return
        self.rows.runs_changed()
        reader = newest(self.timeline)
        state = (reader.task_id, reader.root.fields.get('state'), len(reader.root.children)) if reader else None
        changed = state != self._shown_state
        self._shown_state = state
        if changed and reader is not None and waits(reader) and self.timeline.following:
            self.timeline.go_to_end()  # a question has come: its card is the stretch's last row
        if reader is None or reader.root.fields.get('state') not in LIVE:
            self._stopping = False
        self.answers.moved(reader, changed)
        self._refresh()

    def facts_words(self):
        """What the session is, in the list's words: what ran, from where, when, how its newest run ended or where
        it stands, and what its runs cost."""
        session = self.session or {}
        found = self.timeline.session
        readers = list(found.runs.values()) if found is not None else []
        reader = newest(self.timeline)
        known, unknown = None, False
        for each in readers:
            spent, missing = spending(each)
            if spent is not None:
                known = (known or 0) + spent
            unknown = unknown or missing
        request = (reader.root.fields.get('request') or {}) if reader is not None else {}
        tool = self.context.directory.tool(request.get('name')) if isinstance(request.get('name'), str) else None
        if counts_calls(session):
            # An outside client's: how many calls it made and how they ended, oldest first.
            ordered = [found.runs[child.fields.get('taskId')] for child in found.root.children
                       if child.fields.get('taskId') in found.runs] if found is not None else []
            words = [calls_words(len(ordered)), endings_words(ordered), origin_words(OUTSIDE),
                     when(session.get('createdAt')), cost_words(known, unknown)]
        else:
            words = [kind_words(session.get('kind'), tool['title'] if tool else None) if session else '',
                     origin_words(session.get('origin')) if session else '', when(session.get('createdAt')),
                     run_state(reader) if reader is not None else '',
                     run_words.agents_words(list(self.rows.agents_of(reader).values())) if reader is not None else '',
                     cost_words(known, unknown)]
        return ' · '.join(word for word in words if word)

    def _refresh(self):
        if self.closed:
            return
        self.timeline.relabel()
        self.rows.plan_moved()
        self.show_changes_button.set_visible(self.rows.show_changes_run() is not None)
        self.run_diagram_button.set_visible(self.rows.diagram_run() is not None)
        can, left = self.rows.reverting.run_state(newest(self.timeline))
        self.revert_all_button.set_visible(bool(left))
        self.revert_all_button.set_sensitive(can)
        self.revert_all_button.set_tooltip_text(self.rows.reverting.why_not())
        self.facts.set_text(self.facts_words())
        self.agents.show(newest(self.timeline))
        self.notice.set_text(self.error)
        self.notice.set_visible(bool(self.error))

    def keep(self):
        """Keep in History: the session moved to the history, where its section's sidebar lists it."""
        def kept(_result, error):
            if error is not None:
                if not self.closed:
                    self._said(str(error))
                    self._refresh()
                return
            self.window.moved_away(self.session_id, _('Kept in the history'))
            self.window.main.load_history_sidebar()
        self.window.call(lambda: self.engine.update_session({'contextId': self.session_id, 'origin': HISTORY}),
                         kept)

    def delete(self):
        """Delete, once confirmed as the history confirms a delete; the question, for tests."""
        from .window import delete_question
        title = self.session.get('title') if self.session else None
        dialog = delete_question(display_chat_title(title) if title else None, self._delete_confirmed)
        dialog.present(self.window)
        return dialog

    def _delete_confirmed(self):
        if self.closed:
            return

        def deleted(_result, error):
            if error is not None:
                log.warning('A session of the activity could not be deleted: %s', error)
            self.window.moved_away(self.session_id, None)
        self.timeline.close()
        self.window.call(lambda: self.engine.delete_session({'contextId': self.session_id}), deleted)

    def rejoin(self):
        if not self.closed:
            self.rows.rejoined()
            self.timeline.rejoin()

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.asks.close()
        self.rows.close()
        self.timeline.close()
        self.answers.close()


@Gtk.Template(resource_path='/io/github/jackrabbithanna/Tureen/activity_window.ui')
class ActivityWindow(Adw.Window):
    """See the module. Made by the main window (`TureenWindow.show_activity`), with its context and engine."""
    __gtype_name__ = 'TureenActivityWindow'

    toasts = Gtk.Template.Child()
    navigation = Gtk.Template.Child()
    stack = Gtk.Template.Child()
    rows = Gtk.Template.Child()
    more = Gtk.Template.Child()
    failure = Gtk.Template.Child()
    retention = Gtk.Template.Child()

    def __init__(self, main, **kwargs):
        super().__init__(application=main.get_application(), **kwargs)
        self.main, self.context, self.engine = main, main.context, main.context.engine
        self.closed = False
        # The main window's action a refused request's notice opens the model's setting with (`timeline.RefusedNotice`).
        actions = Gio.SimpleActionGroup()
        actions.add_action(main.lookup_action('context_size'))
        actions.add_action(main.lookup_action('server_settings'))  # an outside server's, from the step of its start (WP-456)
        actions.add_action(main.lookup_action('server_tools'))  # and at its tools, from a question about one (WP-461)
        actions.add_action(main.lookup_action('memory'))  # Preferences' page of notes, from a run's head (WP-375)
        self.insert_action_group('win', actions)
        # The rows shown, in order, and where the next page starts (None: there is none).
        self.shown = []
        self._cursor = None
        # One read of the list at a time: a reload asked during one is made after it.
        self._reading = False
        self._again = False
        self.page = None
        self.rows.connect('row-activated', lambda _box, row: self.open_session(row.session_id))
        self.more.connect('clicked', lambda *args: self.show_more())
        self.navigation.connect('popped', self._popped)
        self.connect('close-request', self._closing)
        self.reload()

    def call(self, call, then=None):
        """An engine call on a worker; `then` on the main loop with what it returned and what it raised."""
        def work():
            result = error = None
            try:
                result = call()
            except Exception as exc:
                error = exc
            if then is not None:
                GLib.idle_add(lambda: then(result, error) and False)
        try:
            self.context.services.control.submit(work)
        except RuntimeError as exc:  # the workers were shut down as the application quit
            refused = exc
            if then is not None:
                GLib.idle_add(lambda: then(None, refused) and False)

    # The list.

    def reload(self):
        """Read the list again from its newest, as many sessions as are shown (a page at least)."""
        if self.closed:
            return
        if self._reading:
            self._again = True
            return
        self._read(None, min(MOST, max(PAGE, len(self.shown))), replace=True)

    def show_more(self):
        if self.closed or self._reading or self._cursor is None:
            return
        self._read(self._cursor, PAGE, replace=False)

    def _read(self, cursor, limit, replace):
        self._reading = True
        engine = self.engine

        def read():
            params = {'origin': list(ACTIVITY), 'limit': limit, **({'cursor': cursor} if cursor else {})}
            listed = engine.list_sessions(params)
            # The waiting calls of outside clients come first, with the first page.
            waiting = [] if cursor else [summary(engine, session) for session in waiting_outside(engine)]
            found = [*(each for each in waiting if each.waits),
                     *(summary(engine, session) for session in listed.get('sessions') or [])]
            days = None
            try:
                value = engine.get_settings({'keys': [KEEP_DAYS], 'profile': PROFILE})['values'][KEEP_DAYS]['value']
                days = value if isinstance(value, int) else None
            except Exception:
                log.debug('How long the activity is kept could not be read', exc_info=True)
            return found, listed.get('nextCursor'), days
        self.call(read, lambda result, error: self._listed(result, error, replace))

    def _listed(self, result, error, replace):
        self._reading = False
        if self.closed:
            return
        if error is not None:
            log.warning('The activity could not be read: %s', error)
            self.failure.set_text(_('The activity could not be read: {0}').format(error))
            self.failure.set_visible(True)
        else:
            found, self._cursor, days = result
            self.failure.set_visible(False)
            if replace:
                self.shown.clear()
                self.rows.remove_all()
            for each in found:
                if self.row(each.session['contextId']) is not None:
                    continue  # a waiting outside client's, listed above its place
                tool = self.context.directory.tool(each.tool) if each.session['kind'] == 'tool' and each.tool else None
                row = ActivityRow(each, tool['title'] if tool else None)
                self.shown.append(row)
                self.rows.append(row)
            kept = kept_words(days)
            self.retention.set_text(kept or '')
            self.retention.set_visible(bool(kept))
        self.more.set_visible(self._cursor is not None)
        self.stack.set_visible_child_name('list' if self.shown or error is not None else 'empty')
        if self._again:
            self._again = False
            self.reload()

    def row(self, session_id):
        """The row of a session, or None."""
        return next((row for row in self.shown if row.session_id == session_id), None)

    # A session's page.

    def open_session(self, session_id):
        """Show a session's page, in place of one shown."""
        if self.closed:
            return
        if (self.page is not None and self.page.session_id == session_id and not self.page.closed
                and self.navigation.get_visible_page() is self.page):
            return  # in view already; one being left (its back transition still running) is made again
        self._close_page()
        self.page = SessionPage(self, session_id)
        self.navigation.replace([self.navigation.find_page('list'), self.page])

    def shows(self, session_id) -> bool:
        """Whether a person sees the session's page now: this window focused, the page in view."""
        return (self.is_active() and self.page is not None and self.page.session_id == session_id
                and self.navigation.get_visible_page() is self.page)

    def moved_away(self, session_id, words):
        """A session kept in the history or deleted: its page closed and the list read again; `words` said."""
        if self.closed:
            return
        if self.page is not None and self.page.session_id == session_id:
            self.navigation.pop_to_tag('list')
            self._close_page()
        if words:
            self.toasts.add_toast(Adw.Toast(title=words))
        self.reload()

    def _popped(self, _navigation, page):
        if page is self.page:
            self._close_page()

    def _close_page(self):
        page, self.page = self.page, None
        if page is not None:
            page.close()

    def rejoin(self):
        """Attached again after a lost connection: the list read again, and a page's runs followed again."""
        if self.page is not None:
            self.page.rejoin()
        self.reload()

    def _closing(self, *args):
        self.closed = True
        self._close_page()
        if getattr(self.main, 'activity', None) is self:
            self.main.activity = None
        return False
