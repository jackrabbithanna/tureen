"""A comparison session: the prompt and the targets it is sent to, and each target's answer in a column.

Everything shown of a run comes from its events: a page of the session's log read into a `SessionReader`, and a
run being sent followed into the same reader by a `Follower`. Runs are started with `engine.send`, stopped with
`engine.cancel_task`, and one column with `engine.stop_subagent`. Streamed text is drawn at most every
`DRAW_MS`, each column taking only what it has not shown yet.
"""
from gettext import gettext as _
import base64
import copy
import json
import uuid
from dataclasses import replace
from functools import partial
from types import SimpleNamespace
from gi.repository import Adw, Gtk, GObject, GLib, Gio, Pango
from ..bubbles import AiBubble
from ..comparison import EngineTargets, check_targets, run_from_tree, send_params, settings_from_record, targets_of
from ..context import describe_context
from ..drafts import DraftController, attach, read_draft, read_image
from ..engine import records as rec
from ..engine.errors import EngineError, ProjectModelsError, TaskNotCancelableError
from ..engine.reader import MESSAGE, Follower, SessionReader, find
from ..records import ModelTarget, RequestSettings
from ..sending import ComposerInput
from ..structured import InvalidSchema
from ..tab import ChatEditor
from .host_look import HostLook, asked_first
from .model_target import TargetPicker
from .project_button import ProjectButton
from .project_defaults import Choices
from .queued_run import QueuedRun, last_run
from .run_split import RUN_AREA_LEAST
from .source_views import SourcesView

# Runs read from the log at a time.
PAGE = 50
# How often streamed text is drawn, in milliseconds.
DRAW_MS = 100


def asking(reader):
    """Whether a run says what it asked. One refused before it began has no message: it leaves the editor as it
    was."""
    return bool(reader.root.fields['request'] and find(reader.tree(), MESSAGE, role='user'))


class _ColumnView:
    """One target's answer: its title, its bubble, and its own Stop. Drawn again only by what is new."""

    def __init__(self, context, column, wire, stop):
        self.context, self.column = context, column
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, hexpand=True)
        self.title = Gtk.Label(wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, selectable=True)
        self.box.append(self.title)
        self.bubble = AiBubble(model_name=column['model'], output_format=wire.format, hexpand=True,
                               host_name=column['host_name'])
        self.box.append(self.bubble)
        self.stop = Gtk.Button(label=_('Stop response'), visible=False)
        self.stop.connect('clicked', lambda *args: stop(self.column['id']))
        self.box.append(self.stop)
        self.wire = wire
        self.ended = False
        self._details(column)

    def _details(self, column):
        self.title.set_label(column['model'] + ('\n' + column['host_url'] if column.get('host_url') else ''))
        target = ModelTarget(column['host_id'], column.get('host_url'), column['model'], column['host_name'])
        self.bubble.set_api_details(RequestSettings(target, self.wire).api_details())

    def update(self, column, live, show_stats, run):
        """Draw what is new of `column`; once it has ended, its figures and sources, once."""
        if (column['host_name'], column.get('host_url')) != (self.column['host_name'], self.column.get('host_url')):
            self._details(column)
        self.column = column
        bubble = self.bubble
        # What is shown is added to while it begins what the reader holds; when it does not (a follower that
        # joined again cuts what is open back to where it began), it is drawn again whole.
        if not column['thinking'].startswith(bubble.thinking_text):
            bubble.thinking_text = ''
            bubble.thinking_label.set_label('')
        bubble.append_thinking(column['thinking'][len(bubble.thinking_text):])
        if not column['text'].startswith(bubble.full_text):
            bubble.full_text = ''
            bubble.markdown_view.update('')
        bubble.append_text(column['text'][len(bubble.full_text):])
        running = column['status'] in ('running', 'queued')
        self.stop.set_visible(live and column['status'] == 'running')
        if running or self.ended:
            return
        self.ended = True
        if column['logprobs']:
            self.bubble.append_logprobs(column['logprobs'])
        self.bubble.show_response_metadata(column['response_metadata'], show_stats)
        if run['retrieval']:
            self.box.append(SourcesView(run['retrieval'], self.context))
        if run['context_estimate']:
            self.box.append(Gtk.Expander(label=_('Context estimate'), child=Gtk.Label(
                label=describe_context(run['context_estimate']), wrap=True, xalign=0)))


class ComparisonTab(Gtk.Box):
    __gsignals__ = {'chat-updated': (GObject.SignalFlags.RUN_FIRST, None, (str, str)),
                    'request-changed': (GObject.SignalFlags.RUN_FIRST, None, ())}
    title = GObject.Property(type=str, default='')

    def __init__(self, context, engine, saved=None, draft=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.context, self.engine, self.mode = context, engine, 'comparison'
        self.strategy = SimpleNamespace(chat_id=saved['id'] if saved else None, deleted=False)
        self.title = saved['title'] if saved else _('New Comparison')
        self.closing = self._disposed = self._close_saving = False
        self._close_callback = None
        self._discard_on_close = False
        self._page_loading = False
        self.session = SessionReader(saved['id']) if saved else None
        self._before = None
        # Each run's place in the session; each column's view, by (task id, column id), in the session's order.
        self._positions = {}
        self.results = {}
        self._columns = {}
        # Each host's (name, address), by id, as read on a worker.
        self._hosts = {}
        # The runs whose events came since they were last drawn, and the timeout that draws them.
        self._dirty = set()
        self._draw_source = None
        # The run being sent and followed, from Send until it ends.
        self.request = None
        self.error = ''
        self.loading = bool(saved)
        self._found = None
        self._wide = None
        self.targets = []
        self.host_look = HostLook(self)
        self.choices = Choices(self)  # the models the person chose for them
        # The targets as last chosen, once every picker has settled on a model; None until then.
        self._chosen = None
        self.editor = ChatEditor(context, 'comparison', discover_models=False)  # no tools; its targets are here
        self.chat_input, self.options_panel = self.editor.chat_input, self.editor.options_panel
        self.chat_input.cancel_fetches()
        self.chat_input.discovery_enabled = False
        self.chat_input.reset_thinking_options()
        self.options_panel.set_capabilities(self.context.directory.capabilities(None))
        self.knowledge_control = self.editor.knowledge_control
        self.chat_input.send_button.connect('clicked', self.send_or_stop)
        self.chat_input.entry.connect('activate', self.send_or_stop)
        self.chat_input.connect('attachments-ready', lambda *args: self._changed())
        self.editor.discard_button.connect('clicked', self.discard_draft)
        self.target_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.target_controls = Gtk.Box(spacing=6)
        self.add_target_button = Gtk.Button(label=_('Add Target'))
        self.add_target_button.connect('clicked', lambda *args: self.add_target())
        self.remove_target_button = Gtk.Button(label=_('Remove Target'))
        self.remove_target_button.connect('clicked', self.remove_target)
        for button in (self.add_target_button, self.remove_target_button):
            self.target_controls.append(button)
        self.project_line = Adw.WrapBox(child_spacing=6, line_spacing=6)
        self.project_line.append(self.target_controls)
        self.notice = Gtk.Label(wrap=True, xalign=0, selectable=True, visible=False)
        self.older = Gtk.Button(label=_('Load earlier runs'), halign=Gtk.Align.START, visible=False)
        self.older.connect('clicked', self.load_older)
        self.result_selector = Gtk.DropDown(visible=False)
        self.result_selector.connect('notify::selected', lambda *args: self._layout_results(force=True))
        self.result_grid = Gtk.Grid(column_spacing=12, row_spacing=12, column_homogeneous=True, hexpand=True)
        self.result_scroll = Gtk.ScrolledWindow(child=self.result_grid, vexpand=True,
                                                hscrollbar_policy=Gtk.PolicyType.NEVER, visible=False)
        self.result_scroll.set_size_request(-1, RUN_AREA_LEAST)
        self.result_scroll.add_tick_callback(self._layout_results)
        self.again_button = Gtk.Button(label=_('Run Again'), visible=False)
        self.again_button.connect('clicked', self.run_again)
        self.queued = QueuedRun(engine, context.services.control.submit, lambda: last_run(self.session),
                                lambda: self.strategy.chat_id)
        # The targets, or the answers, and under them the editor, whose handle parts them.
        top = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for child in (self.target_box, self.project_line, self.notice, self.queued, self.older, self.result_selector,
                      self.result_scroll, self.again_button):
            top.append(child)
        self.editor.fold(saved is not None)
        self.append(self.editor.place_under(top))
        self.draft = DraftController(engine, 'comparison', self.read_draft, id=draft['id'] if draft else None,
                                     chat_id=saved['id'] if saved else None)
        # Which project the tab is in: on the targets' own line under them, which costs no height, and over the answers once
        # there are any, when the targets are away.
        self.project = ProjectButton(self, saved)
        self.project_line.prepend(self.project)
        self.editor.draft = self.draft
        self.chat_input.entry.connect('changed', self.draft.changed)
        self.options_panel.watch_draft(self.draft.changed)
        self.draft.restoring = True
        if draft:
            self.editor.restore_draft(draft)
            self.draft.restored(draft)
        for target in (draft or {}).get('targets') or [None, None]:
            self.add_target(target)
        self.draft.restoring = False
        if saved:
            self._open()
        self._changed()

    # The editor.

    def _local_options(self):
        return self.editor.local_options()

    def read_draft(self):
        value = self.editor.read_draft()
        value['targets'] = self.choices.drafted()
        return value

    def restore_draft(self, draft):
        # An open editor keeps edits more recent than the saved draft.
        if self.draft.dirty or self.request:
            return
        self.draft.restoring = True
        self._chosen = None
        try:
            self.editor.restore_draft(draft)
            self.draft.restored(draft)
            chosen = draft.get('targets') or []
            while len(self.targets) < min(4, len(chosen)):
                self.add_target()
            for picker, target in zip(self.targets, chosen):
                if target:
                    picker.select(target)
        finally:
            self.draft.restoring = False
        self._changed()

    def discard_draft(self, *args):
        if self.request:
            return
        self.draft.consumed()
        self.draft.delete()
        self.draft.restoring = True
        self.editor.clear_draft(query=False)  # the text and the images, as before; the sources' query stays
        self.draft.restoring = False
        self.error = ''
        self.emit('chat-updated', '', '')
        self._changed()

    def add_target(self, target=None):
        if len(self.targets) >= 4:
            return
        picker = TargetPicker(self.context, self._targets_changed, target, look=self.host_look)
        self.choices.watch(picker)
        self.targets.append(picker)
        self.target_box.append(picker)
        self._targets_changed()

    def remove_target(self, *args):
        if len(self.targets) > 2:
            picker = self.targets.pop()
            picker.input.cancel_fetches()
            self.target_box.remove(picker)
            self._targets_changed()

    def _targets_changed(self):
        values = [picker.value() for picker in self.targets]
        # While a list is on its way to the model it was asked for, or selects its first model, it is not a choice:
        # what the pickers first settle on is not an edit of the draft.
        if values and all(value['model'] and not picker.input.pending_model_selection
                          for picker, value in zip(self.targets, values)):
            if self._chosen is not None and values != self._chosen:
                self.draft.changed()
            self._chosen = values
        self._show_limits()
        if hasattr(self, 'again_button'):
            self._changed()

    def _show_limits(self):
        """One request goes to every target, so the shared panel offers what all of them take."""
        records = [record for record in (picker.capabilities() for picker in self.targets) if record is not None]
        shared = records[0] if records else self.context.directory.capabilities(None)
        for record in records[1:]:
            shared = shared.both(record)
        self.options_panel.set_capabilities(shared, reason=_('Not available for every target.'))

    def _shown(self):
        """Whether the session has a run that asked: its columns are shown, and the editor is not."""
        return any(column for column in self._columns.values())

    def _changed(self):
        if self._disposed:
            return
        self.queued.look()
        busy = self.request is not None
        editing = not busy and not self.closing and not self.loading
        self.notice.set_text(self.error)
        self.notice.set_visible(bool(self.error))
        self.add_target_button.set_sensitive(editing and len(self.targets) < 4)
        self.remove_target_button.set_sensitive(editing and len(self.targets) > 2)
        self.chat_input.set_running(busy)
        if busy:
            self.chat_input.send_button.set_tooltip_text(_('Stop All'))
        self.chat_input.send_button.set_sensitive(busy or (editing and not self.chat_input.pending_imports
            and len(self.targets) >= 2
            and all(p.input.get_selected_model() and not p.input.capabilities_loading for p in self.targets)))
        self.chat_input.attach_button.set_sensitive(editing)
        self.chat_input.capability_notice.set_visible(False)
        # Nothing is edited while the session is read, or while a run is sent: what comes would replace it.
        for widget in (self.chat_input.entry, self.target_box, self.knowledge_control):
            widget.set_sensitive(editing)
        self.editor.set_editing(editing)
        shown = self._shown()
        for widget in (self.target_box, self.target_controls):
            widget.set_visible(not shown)
        # While a run is sent, checked or answered, Stop All is there: of the editor, only it once a run shows.
        self.editor.set_visible(busy or not shown)
        if shown:
            self.editor.fold()
        for widget in (self.chat_input.entry, self.chat_input.attach_button, self.editor.row):
            widget.set_visible(not shown)
        self.result_scroll.set_visible(shown)
        self.again_button.set_visible(shown and not busy)
        self.emit('request-changed')
        self._finish_close()

    # Running.

    def send_or_stop(self, *args):
        if self.request:
            self.stop()
            return
        prompt = self.chat_input.entry.read_draft()
        if self.closing or self.loading or self.chat_input.pending_imports or not prompt.strip():
            return
        if len(self.targets) < 2 or any(p.input.capabilities_loading for p in self.targets):
            return
        try:
            panel = self.options_panel
            settings = ComposerInput(
                request=panel.get_request_settings(), options=panel.get_options_from_ui(),
                system=panel.system_prompt_entry.read_draft() or None,
                thinking=self.chat_input.get_thinking_value(), logprobs=panel.logprobs_enabled(),
                top_logprobs=panel.get_logprobs(), show_stats=panel.stats_check.get_active(),
                unsent=panel.get_unsent(),
                knowledge=self.knowledge_control.options, query_override=self.knowledge_control.query.get_text(),
            ).settings()
            settings = replace(settings, wire=replace(settings.wire, tools=None))
            # What is not sent and is kept for Run Again: what the panel holds for options a target lacks, and the
            # editor as a draft holds it.
            editor = dict(showStats=settings.view.show_stats, settings=self.editor.read_draft()['settings'],
                          **({'unsent': settings.view.unsent} if settings.view.unsent else {}))
            if len(json.dumps(editor, ensure_ascii=False).encode('utf-8')) > rec.EDITOR_BYTES:
                # Too much to keep (long tools or a schema typed in): Run Again reads the run's own settings.
                editor = dict(showStats=settings.view.show_stats)
            images = self.chat_input.get_images()
            targets = [p.value() for p in self.targets]
        except Exception as exc:
            if isinstance(exc, InvalidSchema):
                self.editor.show_page('settings')
            self.error = str(exc) or _('Error occurred.')
            self._changed()
            return
        self.draft.flush()
        session, draft_id, revision = self.strategy.chat_id, self.draft.id, self.draft.revision
        project = self.project.begins()
        request = self.request = SimpleNamespace(task_id=None, follower=None, stop=False, cancel=Gio.Cancellable(),
                                                 says=self.choices.says())
        self.error = ''
        self._changed()

        def work():
            # Whatever happens here is handed back, so the tab is never left sending.
            sent = SimpleNamespace(task=None, error='', title=None, hosts={}, params=None, asked=None)
            try:
                if session and self.engine.get_session({'contextId': session}) is None:
                    raise ValueError(_('Conversation no longer exists.'))
                # Refused here, nothing is stored and the editor stays as it is. The sources are searched once,
                # by the run; what can be checked without a host is checked here. Where the person is asked first the engine refuses
                # below, before any host is asked, and the run checks the targets itself.
                if not asked_first(self.engine, session, [(target['host_id'], target['model']) for target in targets], request.says.chosen):
                    check_targets(EngineTargets(self.context.engine), targets, settings.wire, images, request.cancel)
                if settings.view.knowledge.get('enabled'):
                    self.context.engine.check_sources({'options': settings.view.knowledge,
                                                       'query': settings.view.query_override or prompt})
                if request.stop:
                    return
                self.draft.settle()  # the draft's writes asked before are stored first
                attached = attach(self.engine, images, session, draft_id)
                sent.hosts = self._read_hosts(target['host_id'] for target in targets)
                # The run consumes the draft it was written in, in the transaction that stores it.
                sent.params = send_params(settings, targets, prompt, attached, session, draft=(draft_id, revision),
                                          project_id=project, editor=editor)
                sent.task = self.engine.send(request.says.of(sent.params))
                made = self.engine.get_session({'contextId': sent.task['contextId']})
                sent.title = made['title'] if made else None
            except Exception as exc:
                sent.asked = exc if isinstance(exc, ProjectModelsError) else None
                sent.error = str(exc) or _('Error occurred.')
            finally:
                GLib.idle_add(self._sent, request, sent, draft_id, revision)
        self.context.services.control.submit(work)

    def _read_hosts(self, host_ids):
        """Each host's (name, address), by id: read on a worker."""
        hosts = {}
        for host_id in host_ids:
            if host_id and host_id not in hosts:
                host = self.context.engine.get_host({'id': host_id})
                hosts[host_id] = (host['name'], host['url']) if host else (None, None)
        return hosts

    def _sent(self, request, sent, draft_id, revision):
        if sent.asked is not None and not self._disposed and not request.stop:
            # Nothing of it is stored: the person is asked first, and the tab stays sending until they have answered.
            self.project.giving.ask_models(sent, request.says, partial(self._sent, request, sent, draft_id, revision))
            return False
        task = sent.task
        if task is None:
            self.request = None
            if not request.stop:
                self.error = sent.error
            self._changed()
            return False
        self._hosts.update(sent.hosts)
        if self.draft.revision == revision:
            self.draft.consumed()  # the run consumed it; edits made since stay, and are saved
        session = task['contextId']
        if self.strategy.chat_id is None:
            self.strategy.chat_id = session
            self.session = SessionReader(session)
            self.title = sent.title or self.title
            # From here on a draft is the session's, kept under its id.
            self.draft.id = self.draft.chat_id = session
            if draft_id != session:
                self.draft.delete(draft_id)
            if self.draft.revision != revision:
                self.draft.dirty = True
        rejected = task['status']['state'] == rec.REJECTED
        if rejected:
            # Refused: the form is kept as it was sent, now the session's draft.
            said = task['status'].get('message') or {}
            self.error = ''.join(part.get('text', '') for part in said.get('parts', [])) or _('Error occurred.')
            self.draft.dirty = True
        else:
            self.choices.sent()
            if not request.stop:
                self.editor.fold()  # the message is taken
        if self.draft.dirty:
            self.draft.flush()
        request.task_id = task['id']
        self._positions[task['id']] = max(self._positions.values(), default=-1) + 1
        self.session.add_run(task['id'])
        self._follow(request)
        if request.stop:
            self.stop()
        self.emit('chat-updated', session, self.title)
        return False

    def _follow(self, request):
        """Follow the run of `request` into its reader, drawing it as its events arrive."""
        task_id = request.task_id
        reader = self.session.run(task_id)
        request.follower = Follower(self.engine, task_id, reader=reader, observer=lambda changes: self._mark(task_id),
                                    ended=lambda state: self._ended(request), main_loop=True)
        self._draw(task_id)
        request.follower.start()

    def _ended(self, request):
        if request.follower is not None and request.follower.state == Follower.TRUNCATED:
            self._cut = request  # the connection was lost: followed again once attached (`rejoin`)
        if self.request is request:
            self.request = None
        if not self._disposed:
            self._draw(request.task_id)
            self.emit('chat-updated', self.strategy.chat_id, self.title)
            self._changed()

    def stop(self):
        """Stop the run being sent: at once if the engine has it, as soon as it has if not."""
        request = self.request
        if request is None:
            return
        request.stop = True
        request.cancel.cancel()
        if request.task_id is None:
            return
        def cancel():
            try:
                self.engine.cancel_task({'id': request.task_id})
            except (TaskNotCancelableError, EngineError):
                pass  # it ended first, or the engine has stopped and the restart closes it
        self.context.services.control.submit(cancel)

    def stop_column(self, task_id, subagent):
        """Stop one target's answer; the others go on."""
        def stop():
            try:
                self.engine.stop_subagent({'taskId': task_id, 'subagentRunId': subagent})
            except EngineError:
                pass  # it ended first
        self.context.services.control.submit(stop)

    # Results: each run drawn from its reader.

    def _mark(self, task_id):
        """Events came for a run: drawn with whatever else comes in the next `DRAW_MS`."""
        self._dirty.add(task_id)
        if self._draw_source is None:
            self._draw_source = GLib.timeout_add(DRAW_MS, self._draw_marked)

    def _draw_marked(self):
        self._draw_source = None
        dirty, self._dirty = self._dirty, set()
        for task_id in sorted(dirty, key=lambda task_id: self._positions.get(task_id, 0)):
            self._draw(task_id)
        return False

    def run_record(self, task_id):
        def host_name(host_id):
            return self._hosts.get(host_id, (None, None))[0]
        run = run_from_tree(self.session.run(task_id).tree(), self._positions.get(task_id, 0), host_name)
        for column in run['columns']:
            column['host_url'] = self._hosts.get(column['host_id'], (None, None))[1]
        return run

    def _draw(self, task_id):
        if self._disposed or self.session is None or self.session.run(task_id) is None:
            return
        run = self.run_record(task_id)
        reader = self.session.run(task_id)
        if not asking(reader):
            if run['status'] in ('failed', 'cancelled') and run['error'] and not self._shown():
                self.error = run['error']
            return
        settings = settings_from_record(run['record'])
        live = self.request is not None and self.request.task_id == task_id
        views = self._columns.setdefault(task_id, {})
        added = False
        for index, column in enumerate(run['columns']):
            key = (task_id, index)
            view = views.get(index)
            if view is None:
                view = views[index] = _ColumnView(self.context, column, settings.wire,
                                                  lambda subagent, task_id=task_id: self.stop_column(task_id, subagent))
                self.results[key] = (view.box, view.bubble, view.stop)
                added = True
            view.update(column, live, settings.view.show_stats, run)
        if added:
            order = sorted(self.results, key=lambda key: (self._positions.get(key[0], 0), key[1]))
            self.results = {key: self.results[key] for key in order}
            names = [self._columns[key[0]][key[1]].column['model'] for key in order]
            self.result_selector.set_model(Gtk.StringList.new(names))
            self._layout_results(force=True)
            self._changed()
        self.older.set_visible(self._before is not None)

    def _layout_results(self, *args, force=False):
        wide = self.get_width() >= 720
        if wide == self._wide and not force:
            return True
        self._wide = wide
        for box, _bubble, _stop in self.results.values():
            if box.get_parent():
                self.result_grid.remove(box)
        for index, (box, _bubble, _stop) in enumerate(self.results.values()):
            if wide or index == self.result_selector.get_selected():
                self.result_grid.attach(box, index % 2 if wide else 0, index // 2 if wide else 0, 1, 1)
        self.result_selector.set_visible(not wide and len(self.results) > 1)
        return True

    def _read_page(self, before, done):
        """Read a page of the session's runs on a worker, folded into readers, with their hosts, and hand it to
        `done` on the main context; one read at a time."""
        if self._page_loading or self.session is None:
            return
        self._page_loading = True
        session_id = self.session.session_id
        def work():
            try:
                read = self.engine.read_session({'contextId': session_id, 'limit': PAGE,
                                                 **({'before': before} if before is not None else {})})
                readers = SessionReader.fold(read['runs'])
                hosts = self._read_hosts(target['host_id'] for reader in readers
                                         for target in targets_of(reader.root.fields['request'] or {}))
                page, error = SimpleNamespace(runs=read['runs'], readers=readers, before=read['before'],
                                              hosts=hosts), None
            except Exception as exc:
                page, error = None, str(exc) or _('Error occurred.')
            GLib.idle_add(ready, page, error)
        def ready(page, error):
            self._page_loading = False
            if self._disposed or self.closing:
                return False
            if error:
                self.error, self.loading = error, False
                self._changed()
            else:
                done(page)
            return False
        self.context.services.control.submit(work)

    def _add_page(self, page):
        self._hosts.update(page.hosts)
        for run in page.runs:
            self._positions[run['id']] = run['ordinal'] - 1
        self.session.add_folded(page.readers, page.before)
        self._before = page.before
        for reader in page.readers:
            self._draw(reader.task_id)

    def _open(self):
        """Read the session's last page, and take up a run still working, or the session's draft."""
        session_id = self.session.session_id
        revision = self.draft.revision
        def done(page):
            self._add_page(page)
            if page.readers and page.runs[-1]['state'] not in rec.TERMINAL and self.request is None:
                self.request = SimpleNamespace(task_id=page.runs[-1]['id'], follower=None, stop=False,
                                               cancel=Gio.Cancellable())
                self._follow(self.request)
            self.loading = False
            def read():
                kept = read_draft(self.engine, session_id)
                GLib.idle_add(lambda: self.restore_draft(kept) if kept and self.draft.revision == revision else None)
            self.context.services.control.submit(read)
            self._changed()
            if not self._shown():
                self.editor.fold(False)  # a draft with no answer yet, as a new comparison
            if self._found:
                self.show_message(self._found)
        self._read_page(None, done)

    def load_older(self, *args, then=None):
        if self._before is None:
            return
        def done(page):
            self._add_page(page)
            if then is not None:
                then()
        self._read_page(self._before, done)

    def show_message(self, uid):
        """Bring the column of a search hit, by its message's id, into view, reading earlier pages until it is."""
        if self.loading:
            self._found = uid
            return
        for task_id in self._columns:
            run = self.run_record(task_id)
            if uid in run['messages'] or uid in run['answers']:
                index = next((i for i, column in enumerate(run['columns']) if column['message_id'] == uid), 0)
                key = list(self.results).index((task_id, index)) if (task_id, index) in self.results else 0
                self.result_selector.set_selected(key)
                return
        if self._before is not None:
            self.load_older(then=lambda: self.show_message(uid))

    def run_again(self, *args):
        """A new comparison tab holding the last run's prompt, attachments, settings and targets."""
        if not self._columns or self.session is None:
            return
        task_id = max(self._columns, key=lambda task_id: self._positions.get(task_id, 0))
        run = self.run_record(task_id)
        record = run['record']
        settings = settings_from_record(record)
        draft_settings = settings.view.draft_settings
        if not draft_settings:
            # A run another client started: its settings are loaded into the panel and read back as a draft, and
            # the panel is put back as it was. None of it is an edit of this session's draft.
            before, system = self.editor.read_draft()['settings'], self.options_panel.system_prompt_entry.read_draft()
            self.draft.restoring = True
            try:
                self.options_panel.load_options(settings.wire, settings.view)
                self.options_panel.system_prompt_entry.restore_draft(settings.wire.system or '')
                self.knowledge_control.load(settings.view.knowledge)
                self.knowledge_control.query.set_text(settings.view.query_override or '')
                draft_settings = self.editor.read_draft()['settings']
            finally:
                self.options_panel.restore_draft(before['panel'])
                self.options_panel.system_prompt_entry.restore_draft(system)
                self.knowledge_control.load(before['knowledge'])
                self.knowledge_control.query.set_text(before['query_override'])
                self.editor._configured = before['_configured']
                self.draft.restoring = False
        values = dict(text=run['prompt'], settings=copy.deepcopy(draft_settings), targets=targets_of(record))
        references = run['references']
        def read():
            images = []
            for artifact_id in references:
                try:
                    images.append(base64.b64encode(read_image(self.engine, artifact_id)).decode('ascii'))
                except (KeyError, OSError):
                    pass  # one whose file is gone is left out
            GLib.idle_add(opened, images)
        def opened(images):
            root = self.get_root()
            if root is not None and not self._disposed:
                root._add_tab(ComparisonTab(self.context, self.engine, draft=dict(
                    values, images=images, id=str(uuid.uuid4()), mode='comparison', revision=0,
                    project_id=self.project.carried())))
            return False
        self.context.services.control.submit(read)

    # Hosts, shutdown, and closing.

    def on_host_changed(self):
        self.update_hosts()

    def update_hosts(self):
        for picker in self.targets:
            picker.panel.update_hosts()

    def rejoin(self):
        """Attached again after a lost connection: the run cut off as it was followed is followed again from the
        last event read, and is the tab's run again until it ends."""
        request, self._cut = getattr(self, '_cut', None), None
        if request is None or self._disposed or self.closing or self.request is not None:
            return
        reader = self.session.run(request.task_id)
        if reader is not None:
            reader.resume()
        self.request, request.follower = request, None
        self._follow(request)
        self._changed()

    def working_runs(self):
        """The run working, once the engine has it."""
        return [self.request.task_id] if self.request is not None and self.request.task_id else []

    def prepare_shutdown(self, keep_runs=False):
        """Stop work and close dialogs so the application can quit; a run the engine has carries on where it
        outlives the window (`keep_runs`)."""
        self.draft.flush()
        self.chat_input.cancel_fetches()
        for picker in self.targets:
            picker.input.cancel_fetches()
        self.knowledge_control.close_dialog()
        self.options_panel.close_dialogs()
        if not keep_runs:
            self.stop()

    def close_session(self, on_done, delete=False):
        self.closing, self._discard_on_close = True, delete
        self._close_callback = on_done
        self.editor.close()
        self.prepare_shutdown()
        self._changed()

    def _finish_close(self):
        if (self.closing and self.request is None and self._close_callback and not self._close_saving
                and not self.chat_input.pending_imports):
            self._close_saving = True
            if self._draw_source is not None:
                GLib.source_remove(self._draw_source)
                self._draw_source = None
            self.draft.close(discard=self._discard_on_close)
            def complete():
                callback, self._close_callback = self._close_callback, None
                self._disposed = True
                self.project.close()
                callback()
            self.draft.after(complete)  # once the draft's writes asked so far are stored
