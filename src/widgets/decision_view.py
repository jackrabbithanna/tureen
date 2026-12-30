"""A decision session: a state, the questions asked about it, and the answers of each run.

Everything shown of a run comes from its events: a page of the session's log read into a `SessionReader`, and a
run being sent followed into the same reader by a `Follower`. Runs are started with `engine.send` and stopped with
`engine.cancel_task`.
"""
from gettext import gettext as _
import base64
from functools import partial
from types import SimpleNamespace
from gi.repository import Gtk, GObject, GLib
from ..comparison import EngineTargets
from ..decision import box_size_hint, check_request
from ..decision_run import prepare, run_from_tree, send_params
from ..drafts import DraftController, attach, read_draft, read_image
from ..engine.errors import EngineError, ProjectModelsError, TaskNotCancelableError
from ..engine.reader import MESSAGE, Follower, SessionReader, find
from ..engine import records as rec
from ..records import DecisionSettings, ModelTarget
from .chat_input import ChatInput
from .decision_answers import RunView
from .decision_form import QuestionForm
from .decision_images import load
from .json_view import buffer_text, code_view, editor_frame
from .host_look import HostLook
from .model_target import TargetPicker
from .project_button import ProjectButton
from .project_defaults import PickerTab
from .queued_run import QueuedRun, last_run

# Runs read from the log at a time.
PAGE = 50


class DecisionTab(PickerTab, Gtk.Box):
    __gsignals__ = {'chat-updated': (GObject.SignalFlags.RUN_FIRST, None, (str, str)),
                    'request-changed': (GObject.SignalFlags.RUN_FIRST, None, ())}
    title = GObject.Property(type=str, default='')

    def __init__(self, context, engine, saved=None, draft=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.context, self.engine, self.mode = context, engine, 'decision'
        self.strategy = SimpleNamespace(chat_id=saved['id'] if saved else None, deleted=False)
        self.title = saved['title'] if saved else _('New Decision')
        self.closing = self._disposed = self._close_saving = False
        self._close_callback = None
        self._discard_on_close = False
        self._page_loading = False
        # The session's runs read so far, the newest page first and older ones before it; `_before` reads the
        # page before them, None once the first run is read.
        self.session = SessionReader(saved['id']) if saved else None
        self._before = None
        # Each run's view, its place in the session, and the images named by the runs, as base64 by artifact id.
        self.runs = {}
        self._positions = {}
        self._images = {}
        # Each host's name, by id, as read on a worker for a page or for the run being sent.
        self._hosts = {}
        # The run being sent and followed, from Run until it ends: its task id once the engine has it.
        self.request = None
        self.error = ''
        # A page being read when the tab opens; a search hit to bring up once it is.
        self.loading = bool(saved)
        self._found = None
        # The host and model the draft knows of. A list that arrives selects a model, which is no edit.
        self._target = None
        # The size of each attached image a box question may be asked about; () until it is read, or if it cannot be.
        self._sizes = {}
        self.draft = DraftController(engine, self.mode, self.read_draft, id=draft['id'] if draft else None,
                                     chat_id=saved['id'] if saved else None)
        # Which project the tab is in, over everything else, which changes as a run is made and scrolls.
        self.project = ProjectButton(self, saved)
        for side in ('start', 'end', 'top'):
            self.project.set_property('margin-' + side, 12 if side != 'top' else 6)
        self.prepend(self.project)
        self.draft.restoring = True
        # What the editor holds when it has no draft: a session's last run, or nothing.
        self._saved = (DecisionSettings(), '', [])
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                          margin_start=12, margin_end=12, margin_top=12, margin_bottom=12)
        self.scroll = Gtk.ScrolledWindow(child=content, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.append(self.scroll)
        self.host_look = HostLook(self)
        self.picker = TargetPicker(context, self._target_changed, kind='decision', look=self.host_look)
        self.project.giving.watch(self.picker.panel, self.picker.input)
        content.append(self.picker)
        content.append(self.project.giving.note)

        state_head = Gtk.Box(spacing=6)
        state_head.append(Gtk.Label(label=_('State'), xalign=0, hexpand=True, css_classes=['heading']))
        self.text_toggle = Gtk.ToggleButton(label=_('Text'), active=True)
        self.json_toggle = Gtk.ToggleButton(label=_('JSON'), group=self.text_toggle,
                                            tooltip_text=_('Send the state as the JSON it holds, not as text.'))
        modes = Gtk.Box(css_classes=['linked'])
        modes.append(self.text_toggle)
        modes.append(self.json_toggle)
        state_head.append(modes)
        content.append(state_head)
        # The state as text. Its host and model controls are the picker's, and Run is this tab's own.
        self.chat_input = ChatInput()
        self.chat_input.services = context.services
        self.chat_input.discovery_enabled = False
        self.chat_input.connection_box.set_visible(False)
        self.chat_input.send_button.set_visible(False)
        self.chat_input.entry.send_on_enter = False
        self.chat_input.entry.set_placeholder_text(_('Enter what the questions are asked about.'))
        # Its own margins would set the state in from the rest of the tab.
        inner = self.chat_input.entry.get_parent().get_parent()
        for side in ('start', 'end', 'top', 'bottom'):
            inner.set_property('margin-' + side, 0)
        content.append(self.chat_input)
        # The state as JSON; whichever of the two shows holds the text.
        self.json_view = code_view(editable=True)
        self.json_view.update_property([Gtk.AccessibleProperty.LABEL], [_('State')])
        self.json_frame = editor_frame(self.json_view, min_content_height=80, max_content_height=240,
                                       propagate_natural_height=True, visible=False)
        content.append(self.json_frame)
        # Images go with the state however it is written, so their controls sit below both editors.
        self.attachments = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for widget in (self.chat_input.image_preview_scrolled, self.chat_input.attach_button.get_parent(),
                       self.chat_input.capability_notice):
            widget.get_parent().remove(widget)
            for side in ('start', 'end', 'bottom'):
                widget.set_property('margin-' + side, 0)
            self.attachments.append(widget)
        content.append(self.attachments)
        # Advice on the attached images, which blocks nothing.
        self.hint = Gtk.Label(wrap=True, xalign=0, visible=False, css_classes=['dim-label'])
        content.append(self.hint)

        self.form = QuestionForm(self._edited)
        content.append(self.form)
        self.notice = Gtk.Label(wrap=True, xalign=0, selectable=True, visible=False)
        content.append(self.notice)
        self.queued = QueuedRun(engine, context.services.control.submit, lambda: last_run(self.session),
                                lambda: self.strategy.chat_id)
        content.append(self.queued)
        actions = Gtk.Box(spacing=6)
        self.run_button = Gtk.Button(css_classes=['suggested-action'])
        self.run_button.connect('clicked', self.run_or_stop)
        self.discard_button = Gtk.Button(label=_('Discard Draft'))
        self.discard_button.connect('clicked', self.discard_draft)
        actions.append(self.run_button)
        actions.append(self.discard_button)
        content.append(actions)

        self.results_title = Gtk.Label(label=_('Results'), xalign=0, css_classes=['title-3'], visible=False)
        content.append(self.results_title)
        self.older = Gtk.Button(label=_('Load earlier runs'), halign=Gtk.Align.START, visible=False)
        self.older.connect('clicked', self.load_older)
        content.append(self.older)
        self.results = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        content.append(self.results)

        self.chat_input.entry.connect('changed', self._edited)
        # An image being read holds a run back until it is attached.
        self.chat_input.connect('attachments-ready', lambda *args: self._changed())
        self.chat_input.entry.connect('activate', self.run)
        self.json_view.get_buffer().connect('changed', self._edited)
        self.json_toggle.connect('toggled', self._mode_toggled)
        self._load(*self._saved)
        if saved:
            self._open()
        elif draft:
            self._apply_draft(draft)
        self.draft.restoring = False
        self._show_capabilities()
        self._changed()

    # The editor.

    def _show_capabilities(self):
        """Offer images and box questions as far as the selected model takes them.

        Images already attached and questions that already ask for a box stay; `_problem` says what holds them back.
        """
        capabilities = self.picker.decision_capabilities() if self.picker.input.get_selected_model() else None
        refusal = check_request((), ('image',), capabilities) if capabilities else ''
        self.chat_input.set_image_support(capabilities is not None and not refusal, refusal)
        self.form.offer_boxes(bool(capabilities and capabilities.decision_boxes))

    def images(self):
        """The images sent beside the state, as base64."""
        return self.chat_input.get_images()

    def _show_hint(self):
        """Advise on attached images that some models refuse a box question about; read their sizes once for it."""
        images = self.images() if self.form.asks_box() else []
        asked = self._sizes
        self._sizes = {image: asked.get(image, ()) for image in images}
        for image in images:
            if image not in asked:
                load(image, lambda seen, image=image: self._measured(image, seen), self.context.services.control.submit)
        text = box_size_hint(bool(images), [size for size in self._sizes.values() if size])
        self.hint.set_text(text)
        self.hint.set_visible(bool(text))

    def _measured(self, image, seen):
        if seen and not self._disposed and image in self._sizes and not self._sizes[image]:
            self._sizes[image] = (seen.width, seen.height)
            self._show_hint()

    def _mode(self):
        return 'json' if self.json_toggle.get_active() else 'text'

    def state_text(self):
        return buffer_text(self.json_view) if self._mode() == 'json' else self.chat_input.entry.read_draft()

    def _set_state(self, text, mode):
        restoring, self.draft.restoring = self.draft.restoring, True
        self.json_toggle.set_active(mode == 'json')
        self.text_toggle.set_active(mode != 'json')
        self.chat_input.set_visible(mode != 'json')
        self.json_frame.set_visible(mode == 'json')
        self.chat_input.entry.restore_draft('' if mode == 'json' else text)
        self.json_view.get_buffer().set_text(text if mode == 'json' else '')
        self.draft.restoring = restoring

    def _mode_toggled(self, *args):
        if self.draft.restoring:
            return
        # The text moves to the editor now shown.
        mode = self._mode()
        text = self.chat_input.entry.read_draft() if mode == 'json' else buffer_text(self.json_view)
        self._set_state(text, mode)
        self._edited()

    def settings(self):
        """What the editor asks, and of which model."""
        target = self.picker.value()
        return DecisionSettings(ModelTarget(target['host_id'], model=target['model']), self.form.value(), self._mode())

    def _load(self, settings, text, images=()):
        restoring, self.draft.restoring = self.draft.restoring, True
        self.form.load(settings.questions)
        self._set_state(text, settings.state_mode)
        self.chat_input.restore_images(images)
        if settings.target is not None:
            self._target = dict(host_id=settings.target.host_id, model=settings.target.model)
            self.picker.select(self._target)
        self.draft.restoring = restoring

    def read_draft(self):
        settings = self.settings().to_stored()
        settings['questions'] = self.form.draft()
        return dict(text=self.state_text(), images=self.images(), settings=settings)

    def _apply_draft(self, draft):
        self._load(DecisionSettings.from_stored(draft.get('settings')), draft.get('text', ''), draft.get('images') or [])
        self.draft.restored(draft)

    def restore_draft(self, draft):
        # An open editor keeps edits more recent than the saved draft.
        if self.draft.dirty or self.request:
            return
        restoring, self.draft.restoring = self.draft.restoring, True
        self._apply_draft(draft)
        self.draft.restoring = restoring
        self._changed()

    def discard_draft(self, *args):
        if self.request:
            return
        self.draft.consumed()
        self.draft.delete()
        self._load(*self._saved)
        self.error = ''
        self.emit('chat-updated', '', '')
        self._changed()

    def _target_changed(self, *args):
        if not hasattr(self, 'run_button'):
            return
        self._show_capabilities()
        value = self.picker.value()
        # While a list is on its way to the model it was asked for, what it selects first is not a choice.
        if value['model'] and value != self._target and not self.picker.input.pending_model_selection:
            chosen, self._target = self._target is not None, value
            if chosen:
                self.draft.chose()
        self._changed()

    def _edited(self, *args):
        self.draft.changed()
        self.error = ''
        if hasattr(self, 'run_button'):
            self._changed()

    # Running.

    def _problem(self):
        """Why the editor's request cannot be sent, or ''. The form shows its own errors, and the picker its host's."""
        if self.form.error or not self.picker.input.get_selected_model():
            return ''
        try:
            # The host's type only is asked of: a connection here can send nothing.
            prepare(EngineTargets(self.engine), self.picker.panel.get_selected_host(), self.settings(),
                    self.state_text(), self.images(), self.picker.input.selected_details())
        except ValueError as exc:
            return str(exc)
        return ''

    def _ready(self):
        return bool(not self.closing and not self.loading and not self.project.giving.taking and not self.form.error
                    and self.picker.input.get_selected_model() and not self.chat_input.pending_imports
                    and (self.state_text().strip() or self.images()))

    def run_or_stop(self, *args):
        if self.request:
            self.stop()
        else:
            self.run()

    def run(self, *args):
        """Send the editor's request: its images become artifacts, then the engine starts the run."""
        if self.request or not self._ready() or self._problem():
            return
        settings, text, images = self.settings(), self.state_text(), self.images()
        self.draft.flush()
        session, draft_id, revision = self.strategy.chat_id, self.draft.id, self.draft.revision
        project = self.project.begins()
        request = self.request = SimpleNamespace(task_id=None, follower=None, stop=False)
        target = settings.target
        says = request.says = self.project.giving.says(session, target.host_id if target else None, target.model if target else None)
        self.error = ''
        self._changed()

        def work():
            # Whatever happens here is handed back, so the tab is never left sending.
            sent = SimpleNamespace(task=None, attached=[], error='', title=None, host=None, params=None, asked=None)
            try:
                if session and self.engine.get_session({'contextId': session}) is None:
                    raise ValueError(_('Conversation no longer exists.'))
                self.draft.settle()  # the draft's writes asked before are stored first
                sent.attached = attach(self.engine, images, session, draft_id)
                # The run consumes the draft it was written in, in the transaction that stores it.
                host = self.context.engine.get_host({'id': settings.target.host_id}) if settings.target else None
                sent.host = host['name'] if host else None
                sent.params = send_params(settings, text, sent.attached, session,
                                          draft=(draft_id, revision), project_id=project)
                sent.task = self.engine.send(says.of(sent.params))
                made = self.engine.get_session({'contextId': sent.task['contextId']})
                sent.title = made['title'] if made else None
            except Exception as exc:
                sent.asked = exc if isinstance(exc, ProjectModelsError) else None
                sent.error = str(exc) or _('Error occurred.')
            finally:
                GLib.idle_add(self._sent, request, settings, text, images, sent, draft_id, revision)
        self.context.services.control.submit(work)

    def _sent(self, request, settings, text, images, sent, draft_id, revision):
        if sent.asked is not None and not self._disposed and not request.stop:
            # Nothing of it is stored: the person is asked first, and the tab stays sending until they have answered.
            self.project.giving.ask_models(sent, request.says, partial(
                self._sent, request, settings, text, images, sent, draft_id, revision))
            return False
        task = sent.task
        if task is None:
            self.request, self.error = None, sent.error
            self._changed()
            return False
        self._saved = (settings, text, images)
        self._images.update((artifact_id, image) for (artifact_id, _type), image in zip(sent.attached, images))
        if settings.target is not None:
            self._hosts[settings.target.host_id] = sent.host
        if self.draft.revision == revision:
            self.draft.consumed()  # the run consumed it; edits made since stay, and are saved
        session = task['contextId']
        if self.strategy.chat_id is None:
            self.strategy.chat_id = session
            self.session = SessionReader(session)
            self.title = sent.title or self.title
            # From here on a draft is the session's, kept under its id; one saved under the tab's own id while
            # this was sent is the session's now.
            self.draft.id = self.draft.chat_id = session
            if draft_id != session:
                self.draft.delete(draft_id)
            if self.draft.revision != revision:
                self.draft.dirty = True  # edits since the send, saved under the tab's id or not yet: the session's
            if self.draft.dirty:
                self.draft.flush()
        request.task_id = task['id']
        self._positions[task['id']] = max(self._positions.values(), default=-1) + 1
        self.session.add_run(task['id'])
        self._follow(request, reveal=True)
        if request.stop:
            self.stop()
        if task['status']['state'] == rec.REJECTED:
            said = task['status'].get('message') or {}
            self.error = ''.join(part.get('text', '') for part in said.get('parts', []))
        else:
            self.project.giving.sent(request.says)
        self.emit('chat-updated', session, self.title)
        return False

    def _follow(self, request, reveal=False):
        """Follow the run of `request` into its reader, drawing it as its events arrive."""
        task_id = request.task_id
        reader = self.session.run(task_id)
        request.follower = Follower(self.engine, task_id, reader=reader, observer=lambda changes: self._draw(task_id),
                                    ended=lambda state: self._ended(request), main_loop=True)
        self._draw(task_id, reveal=reveal)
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
        if request.task_id is None:
            return
        def cancel():
            try:
                self.engine.cancel_task({'id': request.task_id})
            except (TaskNotCancelableError, EngineError):
                pass  # it ended first, or the engine has stopped and the restart closes it
        self.context.services.control.submit(cancel)

    def _changed(self):
        if self._disposed:
            return
        self.queued.look()
        busy = self.request is not None
        problem = '' if busy else self._problem()
        text = problem or self.error
        self.notice.set_text(text)
        self.notice.set_visible(bool(text))
        self.run_button.set_label(_('Stop') if busy else _('Run'))
        self.run_button.set_sensitive(busy or (self._ready() and not problem))
        # Nothing is edited while the session is read: what it reads would replace it.
        for widget in (self.picker, self.chat_input, self.json_frame, self.attachments, self.form, self.text_toggle,
                       self.json_toggle):
            widget.set_sensitive(not busy and not self.closing and not self.loading)
        self._show_hint()
        self.discard_button.set_sensitive(not busy)
        self.emit('request-changed')
        self._finish_close()

    # Results: each run drawn from its reader.

    def run_record(self, task_id):
        """The run as its view shows it, from its reader, with its images as base64 and its host's name, as read
        on a worker."""
        run = run_from_tree(self.session.run(task_id).tree(), self._positions[task_id])
        run['target']['host_name'] = self._hosts.get(run['target']['host_id'])
        run['images'] = [self._images[artifact_id] for artifact_id in run['images'] if artifact_id in self._images]
        return run

    def _draw(self, task_id, reveal=False):
        if self._disposed or self.session is None or self.session.run(task_id) is None:
            return
        run = self.run_record(task_id)
        view = self.runs.get(task_id)
        if view is not None and view.run['images'] == run['images']:
            view.update(run)
            return
        made = RunView(run, self.context.services.control.submit)
        self.runs[task_id] = made
        order = sorted(self.runs, key=self._positions.get)
        if view is not None:
            self.results.insert_child_after(made, view)
            self.results.remove(view)
        else:
            index = order.index(task_id)
            sibling = self.runs[order[index - 1]] if index else None
            self.results.insert_child_after(made, sibling)
        # In the order of the session.
        self.runs = {key: self.runs[key] for key in order}
        self.results_title.set_visible(True)
        self._show_pages()
        if reveal:
            self._reveal(made)

    def _reveal(self, view):
        def scroll():
            valid, bounds = view.compute_bounds(self.scroll.get_child())
            if valid and not self._disposed:
                self.scroll.get_vadjustment().set_value(bounds.get_y())
            return False
        GLib.idle_add(scroll)

    def _read_page(self, before, done):
        """Read a page of the session's runs on a worker, folded into readers with their images, and hand it to
        `done` on the main context; one read at a time."""
        if self._page_loading or self.session is None:
            return
        self._page_loading = True
        session_id = self.session.session_id
        def work():
            try:
                read = self.engine.read_session({'contextId': session_id, 'limit': PAGE,
                                                 **({'before': before} if before is not None else {})})
                runs, earlier = read['runs'], read['before']
                readers = SessionReader.fold(runs)
                images, hosts = {}, {}
                for reader in readers:
                    tree = reader.tree()
                    for artifact_id in tree['fields']['artifacts']:
                        images[artifact_id] = self._image(artifact_id)
                    host_id = ((tree['fields']['request'] or {}).get('target') or {}).get('hostId')
                    if host_id and host_id not in hosts:
                        host = self.context.engine.get_host({'id': host_id})
                        hosts[host_id] = host['name'] if host else None
                page = SimpleNamespace(runs=runs, readers=readers, before=earlier, images=images, hosts=hosts)
                error = None
            except Exception as exc:
                page, error = None, str(exc)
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

    def _image(self, artifact_id):
        try:
            return base64.b64encode(read_image(self.engine, artifact_id)).decode('ascii')
        except (KeyError, OSError):
            return ''  # drawn without it

    def _add_page(self, page):
        self._images.update((key, value) for key, value in page.images.items() if value)
        self._hosts.update(page.hosts)
        for run in page.runs:
            self._positions[run['id']] = run['ordinal'] - 1
        self.session.add_folded(page.readers, page.before)
        self._before = page.before
        for reader in page.readers:
            self._draw(reader.task_id)
        self._show_pages()

    def _open(self):
        """Read the session's last page, fill the editor from its last run, and take up its draft, or a run still
        working."""
        session_id = self.session.session_id
        revision = self.draft.revision
        def done(page):
            self._add_page(page)
            # The editor holds the last run that says what it asked. A run refused before it began has no message,
            # and one with no request no questions: either leaves the editor as the run before it left it.
            asked = [reader for reader in page.readers
                     if reader.root.fields['request'] and find(reader.tree(), MESSAGE, role='user')]
            if asked:
                last = self.run_record(asked[-1].task_id)
                settings = DecisionSettings(ModelTarget(last['target']['host_id'], model=last['target']['model']),
                                            last['questions'], last['state_mode'])
                self._saved = (settings, last['state'], last['images'])
                self._load(*self._saved)
            if page.readers:
                if page.runs[-1]['state'] not in rec.TERMINAL and self.request is None:
                    self.request = SimpleNamespace(task_id=page.runs[-1]['id'], follower=None, stop=False)
                    self._follow(self.request)
            self.loading = False
            def read():
                kept = read_draft(self.engine, session_id)
                GLib.idle_add(lambda: self.restore_draft(kept) if kept and self.draft.revision == revision else None)
            self.context.services.control.submit(read)
            self._changed()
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

    def _show_pages(self):
        self.older.set_visible(self._before is not None)

    def show_message(self, uid):
        """Bring the run of a search hit, by its message's id, into view, reading earlier pages until it is shown."""
        if self.loading:
            self._found = uid
            return
        task_id = next((task_id for task_id in self.runs if uid in self.run_record(task_id)['messages']), None)
        if task_id is not None:
            self._reveal(self.runs[task_id])
        elif self._before is not None:
            self.load_older(then=lambda: self.show_message(uid))

    # Hosts, shutdown, and closing.

    def on_host_changed(self):
        self.update_hosts()

    def update_hosts(self):
        self.picker.panel.update_hosts()
        self.picker.refresh()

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
        self.picker.close()
        self.chat_input.cancel_fetches()
        self.form.close_dialog()
        if not keep_runs:
            self.stop()

    def close_session(self, on_done, delete=False):
        self.closing, self._discard_on_close = True, delete
        self._close_callback = on_done
        self.prepare_shutdown()
        self._changed()

    def _finish_close(self):
        if (self.closing and self.request is None and self._close_callback and not self._close_saving
                and not self.chat_input.pending_imports):
            self._close_saving = True
            self.draft.close(discard=self._discard_on_close)
            def complete():
                callback, self._close_callback = self._close_callback, None
                self._disposed = True
                self.project.close()
                callback()
            self.draft.after(complete)  # once the draft's writes asked so far are stored
