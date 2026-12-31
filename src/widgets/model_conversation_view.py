"""A model-to-model conversation session: its set-up, then its turns on the shared timeline, and its controls.

Everything shown of a run comes from its events: the timeline reads the session's log and follows a run that
works. Runs are started, steered, resumed and continued with `engine.send`, paused with `engine.pause`, and
stopped with `engine.cancel_task`, each on a worker; the checks a host is asked for are made on a worker before a
run is sent, and one that refuses leaves a notice and stores nothing. A conversation that ended before its last
round (stopped, failed, or cut off by a restart) is continued by a new run of the session that names the last.
Closing the tab stops a run that works, keeping what it said, to be continued when the session is opened again.
"""
from gettext import gettext as _
import copy
import json
import uuid
from functools import partial
from types import SimpleNamespace
from gi.repository import Adw, GLib, GObject, Gio, Gtk, Pango
from ..bubbles import format_statistics
from .project_button import ProjectButton
from .project_defaults import Choices
from .queued_run import QueuedRun, last_run
from ..comparison import EngineTargets
from ..context import describe_context
from ..drafts import DraftController
from ..engine import events as ev
from ..engine import records as rec
from ..engine.errors import ProjectModelsError
from ..markdown_view import MarkdownView
from ..model_conversation import (began, check_prompt, continue_params, continues, label, participants_of,
                                  send_params, status_of, steer_params, validate_participants)
from . import timeline as tl
from .chat_input import ChatInput
from .host_look import HostLook, asked_first
from .model_target import TargetPicker

ROUNDS = 5


class ModelConversationTab(Gtk.Box):
    __gsignals__ = {'chat-updated': (GObject.SignalFlags.RUN_FIRST, None, (str, str)),
                    'request-changed': (GObject.SignalFlags.RUN_FIRST, None, ())}
    title = GObject.Property(type=str, default='')

    def __init__(self, context, engine, saved=None, draft=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.context, self.engine, self.mode = context, engine, 'conversation'
        self.strategy = SimpleNamespace(chat_id=saved['id'] if saved else None, deleted=False)
        self.title = saved['title'] if saved else _('New Model to Model Conversation')
        self.closing = self._disposed = self._close_saving = False
        self._close_callback = None
        self._discard_on_close = False
        self._wide = None
        # A saved session is read before anything is shown of it, or can be sent into it.
        self.loading = saved is not None
        # Quitting: a run working is the engine's to stop, not the tab's to wait for.
        self._shutting_down = False
        # The run being sent, from Start until the engine has it; the conversation, as its controls read it.
        self.sending = None
        self.run = None
        self.error = ''
        # A pause asked (and whether the engine has taken it), a stop asked, and an answer or a continue in flight.
        self._pausing = self.pause_taken = self._stopping = self._answering = False
        self._found = None
        self._summarized = None
        # Each host's name, by id, read on a worker once a run names it.
        self._hosts = dict()
        self._hosts_asked = set()
        self.targets = []
        self.host_look = HostLook(self)
        self.choices = Choices(self)  # the models the person chose for them
        self.draft = DraftController(engine, self.mode, self.read_draft, id=draft['id'] if draft else None,
                                     chat_id=saved['id'] if saved else None)
        # Which project the tab is in, over everything else, which changes as a run is made and scrolls.
        self.project = ProjectButton(self, saved)
        for side in ('start', 'end', 'top'):
            self.project.set_property('margin-' + side, 12 if side != 'top' else 6)
        self.prepend(self.project)
        self.draft.restoring = True
        # The set-up.
        self.setup = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                             margin_start=12, margin_end=12, margin_top=12, margin_bottom=12)
        self.setup_scroll = Gtk.ScrolledWindow(child=self.setup, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.target_grid = Gtk.Grid(column_spacing=12, row_spacing=12, column_homogeneous=True, hexpand=True)
        self.target_grid.add_tick_callback(self._layout)
        self.setup.append(self.target_grid)
        rounds_box = Gtk.Box(spacing=12)
        self.rounds = Gtk.SpinButton.new_with_range(1, 100, 1)
        self.rounds.set_value(ROUNDS)
        self.rounds.set_numeric(True)
        rounds_box.append(Gtk.Label(label=_('Rounds'), xalign=0, mnemonic_widget=self.rounds))
        rounds_box.append(self.rounds)
        self.setup.append(rounds_box)
        self.setup.append(Gtk.Label(label=_('One round includes one response from each model. Model A starts.'),
                                    wrap=True, xalign=0))
        self.setup.append(Gtk.Label(label=_('Opening prompt'), xalign=0))
        self.chat_input = ChatInput()
        self.chat_input.discovery_enabled = False
        self.chat_input.connection_box.set_visible(False)
        self.chat_input.attach_button.get_parent().set_visible(False)
        self.chat_input.send_button.set_tooltip_text(_('Start conversation'))
        self.chat_input.entry.set_placeholder_text(_('Give Model A a topic or task to begin the exchange.'))
        self.chat_input.send_button.connect('clicked', self.start)
        self.chat_input.entry.connect('activate', self.start)
        self.setup.append(self.chat_input)
        self.discard_button = Gtk.Button(label=_('Discard Draft'), halign=Gtk.Align.START)
        self.discard_button.connect('clicked', self.discard_draft)
        self.setup.append(self.discard_button)
        # The run.
        self.summary = Gtk.Expander(label=_('Conversation settings'), visible=False, margin_start=12, margin_end=12)
        self.notice = Gtk.Label(wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, xalign=0, selectable=True,
                                margin_start=12, margin_end=12, visible=False)
        self.queued = QueuedRun(engine, context.services.control.submit, lambda: last_run(self.timeline.session),
                                lambda: self.strategy.chat_id, self._changed)
        self.progress = Gtk.Label(wrap=True, xalign=0, margin_start=12, margin_end=12, visible=False)
        self.timeline = tl.Timeline(labels=self._labels, visible=False, vexpand=True)
        self.timeline.connect('run-changed', lambda _timeline, task_id: self._run_changed())
        self.timeline.connect('loaded', lambda *args: self._loaded())
        self.timeline.connect('answer', lambda _timeline, task_id, interrupt_id, payload:
                              self.resume(interrupt_id=interrupt_id, payload=payload))
        self.timeline.connect('stop', lambda *args: self.stop())
        self.steer_box = Gtk.Box(spacing=6, margin_start=12, margin_end=12, visible=False)
        self.steer_entry = Gtk.Entry(hexpand=True, placeholder_text=_('Say something to both models'))
        self.steer_entry.update_property([Gtk.AccessibleProperty.LABEL], [_('Say something to both models')])
        self.steer_entry.connect('activate', self.steer)
        self.steer_button = Gtk.Button(label=_('Send Message'))
        self.steer_button.connect('clicked', self.steer)
        self.steer_box.append(self.steer_entry)
        self.steer_box.append(self.steer_button)
        self.controls = Adw.WrapBox(child_spacing=6, line_spacing=6, margin_start=12, margin_end=12, margin_bottom=8,
                                    visible=False)
        self.pause_button = Gtk.Button(label=_('Pause'))
        self.resume_button = Gtk.Button(label=_('Resume'))
        self.stop_button = Gtk.Button(label=_('Stop'))
        self.again_button = Gtk.Button(label=_('Run Again'))
        for button, callback in ((self.pause_button, self.pause), (self.resume_button, lambda *a: self.resume()),
                                 (self.stop_button, lambda *a: self.stop()), (self.again_button, self.run_again)):
            button.connect('clicked', callback)
            self.controls.append(button)
        for child in (self.setup_scroll, self.summary, self.notice, self.progress, self.timeline, self.steer_box,
                      self.controls):
            self.append(child)
        values = (draft or {}).get('targets') or [None, None]
        for index in range(2):
            picker = TargetPicker(context, self._draft_changed, values[index] if index < len(values) else None,
                                  participant=True, look=self.host_look)
            self.choices.watch(picker)
            picker.panel.settings_title = label(index) + ' · ' + _('Advanced settings…')
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, hexpand=True)
            card.append(Gtk.Label(label=label(index), xalign=0, css_classes=['title-3']))
            card.append(picker)
            picker.card = card
            self.targets.append(picker)
        self._layout(force=True)
        if draft:
            self.chat_input.entry.restore_draft(draft.get('text', ''))
            self.rounds.set_value(draft.get('settings', {}).get('rounds', ROUNDS))
            self.draft.restored(draft)
        self.chat_input.entry.connect('changed', self._draft_changed)
        self.rounds.connect('value-changed', self._draft_changed)
        self.draft.restoring = False
        if saved:
            self.timeline.open(engine, saved['id'])
        self._changed()

    @property
    def request(self):
        """The run being sent or working, while it is; a closed tab's run, or one working as the application
        quits, is the engine's, no longer the tab's."""
        if self.closing or self._shutting_down:
            return self.sending
        return self.sending or (self.run if self.run is not None and self.run['status'] == 'running' else None)

    # The set-up.

    def _layout(self, *args, force=False):
        wide = self.get_width() >= 720
        if wide == self._wide and not force:
            return True
        self._wide = wide
        for target in self.targets:
            if target.card.get_parent():
                self.target_grid.remove(target.card)
        for index, target in enumerate(self.targets):
            self.target_grid.attach(target.card, index if wide else 0, 0 if wide else index, 1, 1)
        return True

    def read_draft(self):
        return dict(text=self.chat_input.entry.read_draft(), settings=dict(rounds=self.rounds.get_value_as_int()),
                    targets=self.choices.drafted())

    def restore_draft(self, draft):
        # An open editor keeps edits more recent than the saved draft.
        if self.draft.dirty or self.request or self._shown() or self.loading:
            return
        self.draft.restoring = True
        self.chat_input.entry.restore_draft(draft.get('text', ''))
        self.rounds.set_value(draft.get('settings', {}).get('rounds', ROUNDS))
        self.draft.restored(draft)
        self.draft.restoring = False

    def _draft_changed(self, *args):
        self.draft.changed()
        if hasattr(self, 'controls'):
            self._changed()

    def discard_draft(self, *args):
        if self.request or self._shown() or self.loading:
            return
        self.draft.consumed()
        self.draft.delete()
        self.draft.restoring = True
        self.chat_input.entry.clear_draft()
        self.rounds.set_value(ROUNDS)
        for target in self.targets:
            target.panel.restore_draft({'fields': dict.fromkeys(target.panel.field_errors, '')})
            target.system_entry.clear_draft()
            target.input.load_thinking_val(None)
        self.draft.restoring = False
        self.error = ''
        self.emit('chat-updated', '', '')
        self._changed()

    def _ready(self):
        return (len(self.targets) == 2 and bool(self.chat_input.entry.read_draft().strip())
                and all(p.input.get_selected_model() and not p.input.capabilities_loading for p in self.targets))

    def _chain(self):
        """The conversation, as its runs in order: the session's last run that began, and back from it each run
        it continues, to the one that began it."""
        session = self.timeline.session
        if session is None:
            return []
        readers = (session.runs.get(child.fields['taskId']) for child in session.root.children)
        began_runs = [reader for reader in readers if reader is not None and began(reader.root)]
        chain = began_runs[-1:]
        while chain and continues(chain[0].root) in session.runs and len(chain) <= len(began_runs):
            chain.insert(0, session.runs[continues(chain[0].root)])
        return chain

    def _shown(self):
        """Whether the session has a run that began: its turns are shown, and the set-up is not."""
        return bool(self._chain())

    # Running.

    def start(self, *args):
        if self.closing or self.loading or self.request or self._shown() or not self._ready():
            return
        prompt = self.chat_input.entry.read_draft()
        try:
            self.rounds.update()
            rounds = self.rounds.get_value_as_int()
            check_prompt(prompt, rounds)
            participants = [p.request_settings() for p in self.targets]
            # Kept for the view and for Run Again, not sent: whether each participant's figures are shown, and the
            # set-up as its draft holds it, unless that is too much to keep.
            shown = [settings.view.show_stats for settings in participants]
            editor = dict(self.read_draft(), showStats=shown, targets=[p.value() for p in self.targets])
            if len(json.dumps(editor, ensure_ascii=False).encode('utf-8')) > rec.EDITOR_BYTES:
                editor = dict(showStats=shown)  # Run Again then reads the run's own settings
        except Exception as exc:
            self.error = str(exc) or _('Error occurred.')
            self._changed()
            return
        self.draft.flush()
        session, draft_id, revision = self.strategy.chat_id, self.draft.id, self.draft.revision
        project = self.project.begins()
        sending = self.sending = SimpleNamespace(cancel=Gio.Cancellable(), says=self.choices.says())
        self.error = ''
        self._changed()

        def work():
            # Whatever happens here is handed back, so the tab is never left sending.
            sent = SimpleNamespace(task=None, error='', title=None, params=None, asked=None)
            try:
                if session and self.engine.get_session({'contextId': session}) is None:
                    raise ValueError(_('Conversation no longer exists.'))
                # Refused here, nothing is stored and the set-up stays as it is. Where the person is asked first the engine refuses
                # below, before any host is asked, and the run checks the participants itself.
                if not asked_first(self.engine, session, [(each.target.host_id, each.target.model) for each in participants],
                                   sending.says.chosen):
                    validate_participants(EngineTargets(self.engine), participants, sending.cancel)
                if sending.cancel.is_cancelled():
                    return
                # The run consumes the draft it was written in, in the transaction that stores it.
                self.draft.settle()  # the draft's writes asked before are stored first
                sent.params = send_params(participants, rounds, prompt, session, draft=(draft_id, revision),
                                          project_id=project, editor=editor)
                sent.task = self.engine.send(sending.says.of(sent.params))
                made = self.engine.get_session({'contextId': sent.task['contextId']})
                sent.title = made['title'] if made else None
            except Exception as exc:
                sent.asked = exc if isinstance(exc, ProjectModelsError) else None
                sent.error = str(exc) or _('Error occurred.')
            finally:
                GLib.idle_add(self._sent, sending, sent, draft_id, revision)
        self.context.services.control.submit(work)

    def _sent(self, sending, sent, draft_id, revision):
        if sent.asked is not None and not self._disposed and not sending.cancel.is_cancelled():
            # Nothing of it is stored: the person is asked first, and the tab stays sending until they have answered.
            self.project.giving.ask_models(sent, sending.says, partial(self._sent, sending, sent, draft_id, revision))
            return False
        if self.sending is sending:
            self.sending = None
        task = sent.task
        if task is not None and (self.closing or self._shutting_down) and task['status']['state'] not in rec.TERMINAL:
            self._cancel(task['id'])  # closed while it was sent: stopped once it exists
        if self._disposed:
            return False
        if task is None:
            if not sending.cancel.is_cancelled():
                self.error = sent.error
            self._changed()
            return False
        if self.draft.revision == revision:
            self.draft.consumed()  # the run consumed it; edits made since stay, and are saved
        session = task['contextId']
        if self.strategy.chat_id is None:
            self.strategy.chat_id = session
            self.title = sent.title or self.title
            # From here on a draft is the session's, kept under its id.
            self.draft.id = self.draft.chat_id = session
            if draft_id != session:
                self.draft.delete(draft_id)
            if self.draft.revision != revision:
                self.draft.dirty = True
            if not self.closing:
                self.timeline.open(self.engine, session)
        if task['status']['state'] == rec.REJECTED:
            # Refused: the set-up is kept as it was sent, now the session's draft.
            said = task['status'].get('message') or {}
            self.error = ''.join(part.get('text', '') for part in said.get('parts', [])) or _('Error occurred.')
            self.draft.dirty = True
        else:
            self.choices.sent()
        if self.draft.dirty:
            self.draft.flush()
        if not self.closing:
            self.timeline.follow(task['id'])
        self._run_changed()
        self.emit('chat-updated', session, self.title)
        self._changed()
        return False

    def _call(self, call, then=None):
        """An engine call on a worker; `then` on the main loop after it, with what it returned and what it raised
        (None if nothing). Whatever it raises is handed back, so no control is left waiting."""
        def work():
            result = error = None
            try:
                result = call()
            except Exception as exc:
                error = exc  # the run ended or moved on first: what it is now is drawn from its events
            finally:
                if then is not None:
                    GLib.idle_add(lambda: then(result, error) and False)
        self.context.services.control.submit(work)

    def _cancel(self, task_id):
        self._call(lambda: self.engine.cancel_task({'id': task_id}))

    def _done(self, error):
        """After a control's call: a call that worked clears what the last one said; one refused says why."""
        if self._disposed:
            return
        self.error = str(error) if error is not None else ''
        self._changed()

    def pause(self, *args):
        run = self.run
        if run is None or run['status'] != 'running' or self._pausing:
            return
        self._pausing, self.pause_taken = True, False
        self._changed()

        def paused(_result, error):
            if self._disposed or self.run is None or self.run['id'] != run['id']:
                return
            # Taken, the run waits after the turn it is in; refused, the run had ended or waits already.
            self.pause_taken = error is None
            self._pausing = self._pausing and error is None
            self._changed()
        self._call(lambda: self.engine.pause({'taskId': run['id']}), paused)

    def resume(self, *args, interrupt_id=None, payload=None):
        """Carry the conversation on: answer the pause or the failed turn it waits on (from the controls or its
        card), or continue one that ended before its last round. One at a time, whichever asks."""
        run = self.run
        if run is None or self.closing or self._answering or self.loading:
            return
        sending: dict = {}  # the params as sent, for the same again with a yes
        if run['status'] == 'paused':
            interrupt_id = interrupt_id or run['interrupt']
            if interrupt_id is None:
                return
            task_id = run['id']

            def answer():
                # Sent as the run is now: one that has moved on since refuses it.
                task = self.engine.get_task({'id': task_id})
                entries = [ev.resume_entry(interrupt_id, payload=payload)]
                sending['params'] = rec.send_params(rec.resume_message(str(uuid.uuid4()), task_id, entries),
                                                    if_generation_match=int(task['generation']))
                return self.engine.send(sending['params'])
            call = answer
        elif run['continued']:
            params = sending['params'] = continue_params(run['record'], run['id'], self.strategy.chat_id, _('Continue'))

            def call():
                return self.engine.send(params)
        else:
            return
        self._answering = True
        self._changed()

        def answered(task, error):
            if isinstance(error, ProjectModelsError) and not self._disposed and not self.closing:
                # Nothing of it is stored, or taken: the person is asked first, and no control answers until they have.
                self.project.giving.ask_answer(sending['params'], error, answered)
                return
            self._answering = False
            if self._disposed:
                return
            if task is not None:
                self.timeline.follow(task['id'])
            self._done(error)
        self._call(call, answered)

    def stop(self):
        if self.sending is not None:
            self.sending.cancel.cancel()
        run = self.run
        if run is None or run['status'] not in ('running', 'paused') or self._stopping:
            return
        self._stopping = True
        self._changed()

        def stopped(_result, error):
            # Done, the run's events say it stopped; refused (it had ended first), the control is free again.
            if not self._disposed and error is not None:
                self._stopping = False
                self._changed()
        self._call(lambda: self.engine.cancel_task({'id': run['id']}), stopped)

    def steer(self, *args):
        run, text = self.run, self.steer_entry.get_text()
        if run is None or run['status'] != 'running' or not text.strip():
            return
        self.steer_entry.set_text('')

        def sent(_result, error):
            if self._disposed:
                return
            if error is not None and not self.steer_entry.get_text():
                self.steer_entry.set_text(text)  # refused: what was typed is there to send again
            self._done(error)
        self._call(lambda: self.engine.send(steer_params(run['id'], self.strategy.chat_id, text)), sent)

    # What the timeline shows.

    def _run_changed(self):
        chain = self._chain()
        if not chain or self.loading:
            return
        before = self.run
        self.run = status_of([reader.root for reader in chain])
        if before is None or before['id'] != self.run['id'] or before['status'] != self.run['status']:
            self._pausing = self.pause_taken = self._stopping = False
            if self.run['status'] != 'paused':
                self.emit('chat-updated', self.strategy.chat_id or '', self.title)
        self._read_hosts(self.run['record'])
        self._summarize(self.run)
        self._changed()

    def _loaded(self):
        self.loading = False
        self._run_changed()
        if self._found:
            uid, self._found = self._found, None
            self.show_message(uid)
        self._changed()

    def _read_hosts(self, record):
        """Ask a worker for the names of the hosts a run names, once each; the rows say them when they come."""
        wanted = {participant['target']['hostId'] for participant in record.get('participants') or []}
        wanted -= self._hosts_asked
        if not wanted:
            return
        self._hosts_asked |= wanted

        def work():
            names = {}
            for host_id in wanted:
                try:
                    host = self.context.engine.get_host({'id': host_id})
                except Exception:
                    host = None
                names[host_id] = host['name'] if host else None
            GLib.idle_add(read, names)

        def read(names):
            if not self._disposed:
                self._hosts.update(names)
                self.timeline.relabel()
                if self.run is not None:
                    self._summarized = None
                    self._summarize(self.run)
            return False
        self.context.services.control.submit(work)

    def _target(self, record, participant):
        """A participant's host and model as the person reads them: "Host / model", or the model alone."""
        participants = record.get('participants') or []
        if participant >= len(participants):
            return ''
        target = participants[participant]['target']
        host = self._hosts.get(target['hostId'])
        return f"{host} / {target['model']}" if host else target['model']

    def _summarize(self, run):
        record = run['record']
        key = (json.dumps(record, sort_keys=True), json.dumps(run['usage']), tuple(sorted(self._hosts.items(), key=str)))
        if key == self._summarized:
            return
        self._summarized = key
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        content.append(Gtk.Label(label=_('Rounds: {0}').format(run['rounds']), xalign=0))
        for index, settings in enumerate(participants_of(record)):
            content.append(Gtk.Label(label=label(index) + ' · ' + self._target(record, index), wrap=True,
                                     wrap_mode=Pango.WrapMode.WORD_CHAR, xalign=0, selectable=True))
            content.append(Gtk.Label(label=settings.wire.system or _('No system prompt'), wrap=True,
                                     wrap_mode=Pango.WrapMode.WORD_CHAR, xalign=0, selectable=True))
            content.append(Gtk.Expander(label=_('Advanced settings…'), child=MarkdownView(
                '```json\n' + json.dumps(record['participants'][index], indent=2, ensure_ascii=False) + '\n```',
                wrap_code=True)))
        # What the whole conversation used, every run of it, by model.
        for usage in run['usage'] or []:
            counts = [text.format(usage[key]) for key, text in (('inputTokens', _('Input: {0} tokens')),
                                                                ('outputTokens', _('Generated: {0} tokens')))
                      if usage.get(key) is not None]
            if counts:
                content.append(Gtk.Label(label=usage['model'] + ' · ' + ' · '.join(counts), wrap=True,
                                         wrap_mode=Pango.WrapMode.WORD_CHAR, xalign=0, selectable=True,
                                         css_classes=['dim-label']))
        self.summary.set_child(Gtk.ScrolledWindow(child=content, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                                  min_content_height=80, max_content_height=300,
                                                  propagate_natural_height=True))

    def _labels(self, row):
        """A turn's heading, figures and context estimate, and a failed turn's card's title, from the row's own
        fields, the run's record the reader holds, and the host names read at load."""
        session = self.timeline.session
        reader = session.runs.get(row.task_id) if session is not None else None
        record = (reader.root.fields.get('request') if reader is not None else None) or {}
        if row.kind == tl.STEP:
            number = (row.fields.get('name') or '').rpartition('-')[2]
            if not number.isdigit() or not record.get('rounds'):
                return None
            return {'heading': _('Round {0} of {1}').format((int(number) - 1) // 2 + 1, record['rounds'])}
        if row.kind == tl.INTERRUPT:
            # A turn that failed, or a host that could not be had, waits to be retried: it failed, it is not paused.
            return {'heading': _('Failed')} if row.fields.get('options') else None
        if row.kind != tl.ASSISTANT:
            return None
        ours = (row.fields.get('metadata') or {}).get(ev.TUREEN) or {}
        if 'turn' not in ours:
            return None
        participant = ours.get('participant', ours['turn'] % 2)
        target = self._target(record, participant)
        heading = _('Round {0} · {1} · Attempt {2}').format(ours['turn'] // 2 + 1, label(participant),
                                                            ours.get('attempt', 1)) + (' · ' + target if target else '')
        shown = ((record.get('editor') or {}).get('showStats') or [True, True])
        show_stats = shown[participant] if participant < len(shown) else True
        lines = []
        if ours.get('status') == 'failed':
            lines.append(_('Failed') + (': ' + ours['error'] if ours.get('error') else ''))
        elif not ours.get('status') and row.fields.get('ended'):
            lines.append(_('Stopped') if row.fields['ended'] == 'cancelled' else _('Interrupted'))
        if show_stats and ours.get('metrics'):
            lines.append(format_statistics(ours['metrics'], ours.get('elapsedSeconds'), ours.get('firstTokenSeconds')))
        estimate = ours.get('contextEstimate')
        if (estimate or {}).get('warning'):
            lines.append(_('History is approaching the context size this estimate goes by.'))
        said = {'heading': heading, 'footer': '\n'.join(line for line in lines if line)}
        if estimate:
            said['more'] = (_('Context estimate'), describe_context(estimate))
        return said

    def _changed(self):
        if self._disposed:
            return
        run, shown = self.run, self._shown()
        sending = self.sending is not None
        status = run['status'] if run is not None and shown and not self.loading else None
        editing = not sending and not shown and not self.closing and not self.loading
        self.setup_scroll.set_visible(not shown and not self.loading)
        self.setup.set_sensitive(editing)
        self.chat_input.send_button.set_sensitive(editing and self._ready())
        self.timeline.set_visible(shown)
        self.summary.set_visible(shown)
        self.notice.set_text(self.error)
        self.notice.set_visible(bool(self.error))
        self.controls.set_visible(status is not None)
        working = status == 'running'
        busy = self._answering or self._stopping
        continued = bool(run and run['continued'])
        self.pause_button.set_visible(working)
        self.pause_button.set_sensitive(not self._pausing and not self._stopping)
        self.stop_button.set_visible(status in ('running', 'paused'))
        self.stop_button.set_sensitive(not self._stopping)
        self.resume_button.set_visible(status == 'paused' or (continued and not working))
        self.resume_button.set_sensitive(not busy)
        if status == 'paused':
            self.resume_button.set_label(_('Retry turn') if run['retry'] else _('Resume'))
        else:
            self.resume_button.set_label(_('Continue'))
        self.again_button.set_visible(status in ('complete', 'stopped', 'failed', 'interrupted'))
        self.steer_box.set_visible(working)
        self.steer_box.set_sensitive(not self._stopping)
        labels = {'paused': _('Paused'), 'stopped': _('Stopped'), 'complete': _('Complete'), 'failed': _('Failed'),
                  'interrupted': _('Interrupted')}
        text = _('Preparing conversation…') if sending else labels.get(status or '', '')
        if status == 'paused' and run['retry']:
            text = _('Failed') + (': ' + run['reason'] if run.get('reason') else '')
        if working:
            text = _('Round {0} of {1} · {2} responding').format(run['next_turn'] // 2 + 1, run['rounds'],
                                                                label(run['next_turn'] % 2))
        text = self.queued.now() or text
        if working:
            if self._pausing:
                text = _('Pausing after this response…')
            if self._stopping:
                text = _('Stopping…')
        self.progress.set_text(text)
        self.progress.set_visible(bool(text))
        self.emit('request-changed')
        self._finish_close()

    def show_message(self, uid):
        """Bring a search hit, by its message's id, into view, once the page holding it is in."""
        session = self.timeline.session
        for task_id in (session.runs if session is not None else {}):
            if self.timeline.show_row(f'{task_id}/message:{uid}'):
                return
        if not self.timeline.complete:
            self._found = uid

    def run_again(self, *args):
        """A new conversation tab holding the conversation's set-up."""
        run = self.run
        if run is None or self.get_root() is None:
            return
        values = copy.deepcopy(run['record'].get('editor') or {})
        values.pop('showStats', None)
        if 'targets' not in values:
            values = dict(text=run['prompt'], settings=dict(rounds=run['rounds']),
                          targets=[dict(host_id=p.target.host_id, model=p.target.model)
                                   for p in participants_of(run['record'])])
        self.get_root()._add_tab(ModelConversationTab(self.context, self.engine, draft=dict(
            values, id=str(uuid.uuid4()), mode=self.mode, revision=0, project_id=self.project.carried())))

    # Hosts, shutdown, and closing.

    def on_host_changed(self):
        self.update_hosts()

    def update_hosts(self):
        if not self._shown():
            for target in self.targets:
                target.panel.update_hosts()

    def rejoin(self):
        """Attached again after a lost connection: the runs cut off as they were followed are followed again."""
        if not self._disposed and not self.closing:
            self.timeline.rejoin()

    def working_runs(self):
        """The run working, not one paused."""
        return [self.run['id']] if self.run is not None and self.run['status'] == 'running' else []

    def prepare_shutdown(self, keep_runs=False):
        """Stop work and close dialogs so the application can quit; a run working is the engine's, which carries
        it on (`keep_runs`) or stops it, as the chat tab's."""
        self._shutting_down = True
        self.draft.flush()
        for target in self.targets:
            target.close()
        if self.sending is not None:
            self.sending.cancel.cancel()
        self._changed()

    def cancel_shutdown(self):
        """The application stays open after all (Keep Open, when its changes could not be saved): a run working
        is the tab's again, to be stopped, and a run sent is followed."""
        if self._shutting_down:
            self._shutting_down = False
            self._changed()

    def close_session(self, on_done, delete=False):
        """Close the tab. A run working is stopped, keeping what it said, to be continued when the session is
        opened again; the engine is asked first, since one that has come to pause or ended since the tab last read
        it stays as it is. One closed before it is read, or while it is sent, is stopped as it is found."""
        session = self.strategy.chat_id
        if not delete:
            if self.run is not None and self.run['status'] == 'running':
                task_id = self.run['id']

                def stop_if_working():
                    if self.engine.get_task({'id': task_id, 'historyLength': 0})['status']['state'] in (
                            rec.SUBMITTED, rec.WORKING):
                        self.engine.cancel_task({'id': task_id})
                self._call(stop_if_working)
            elif self.loading and session:
                def stop_working():
                    for task in self.engine.list_tasks({'contextId': session, 'status': rec.WORKING})['tasks']:
                        try:
                            self.engine.cancel_task({'id': task['id']})
                        except Exception:
                            pass  # it ended first
                self._call(stop_working)
        self.closing, self._discard_on_close = True, delete
        self._close_callback = on_done
        self.prepare_shutdown()
        self._changed()

    def _finish_close(self):
        if self.closing and self.sending is None and self._close_callback and not self._close_saving:
            self._close_saving = True
            self.timeline.close()
            self.draft.close(discard=self._discard_on_close)

            def complete():
                callback, self._close_callback = self._close_callback, None
                self._disposed = True
                self.project.close()
                callback()
            self.draft.after(complete)  # once the draft's writes asked so far are stored
