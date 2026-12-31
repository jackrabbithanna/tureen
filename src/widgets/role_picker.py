"""A host and model picker for a role, limited to the models a run may use: two drop-downs, the host's and its models of
the role's kind, which offer only what the allowed list lets (`allowedModels/list`'s `applies`, set with
`set_allowed`). Light by design: no options, no capabilities, nothing a chat's picker (`model_target`) asks a model.

With `default` (words), the host's drop-down offers it first, for no binding of its own (the one a farther layer has).
`selection()` is the (host id, model) chosen, or None: none chosen, or the default. `select` shows a binding without
telling anyone; a person's choice of a model, or of the default, emits `changed`. A binding the lists do not offer
(its host's list is not had yet, or it is no longer allowed) is still shown as it is, so a picker never says something
other than what is stored.

The hosts are the window's (`Directory.hosts`), followed as they change; a host's models are its list of the kind
(`models/list`), asked in its server's lane and shared with other askers, as a chat's picker asks it."""
from gettext import gettext as _
from typing import Callable, List, Optional, Union

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango

from .. import project_models
from ..providers import RequestCancelled
from .host_look import chosen_look
from .timeline import plain
from . import chatgpt

# The least a narrow picker's drop-down shows of longer words, in characters.
CUT_CHARS = 18
# The most characters' width a row of an open list of folders takes: about the width of `note_rows.NoteDialog`.
PATH_CHARS = 60


def allows(entries: Optional[list], host_id: str, model: Optional[str] = None) -> bool:
    """Whether the allowed `entries` (each (host id or None, model or None); None for no limit) let `host_id` (with any
    of its models when `model` is None) or that host's `model`."""
    if entries is None:
        return True
    for entry_host, entry_model in entries:
        if entry_host is None or (entry_host == host_id and (entry_model is None or model is None
                                                               or entry_model == model)):
            return True
    return False


def entries_of(listed: Optional[list]) -> Optional[list]:
    """`allowedModels/list`'s entries (`{hostId, model}`) as (host id, model) pairs; None stays None."""
    if listed is None:
        return None
    return [(entry.get('hostId'), entry.get('model')) for entry in listed if isinstance(entry, dict)]


def ticked_rows(dropdown: Union[Gtk.DropDown, Adw.ComboRow], **shape) -> Gtk.SignalListItemFactory:
    """The rows of `dropdown`'s open list, for one whose own `factory` cuts its words: each choice's words, whole or as
    `shape` (properties of their label) has them, and a tick at the one chosen, as GTK's own rows have."""
    chosen = [dropdown.get_selected()]
    ticks: dict = {}  # each row in use -> its tick

    def setup(_factory, item) -> None:
        row = Gtk.Box(spacing=6)
        row.append(Gtk.Label(xalign=0, hexpand=True, **shape))
        row.append(Gtk.Image(icon_name='object-select-symbolic', accessible_role=Gtk.AccessibleRole.PRESENTATION))
        item.set_child(row)

    def bind(_factory, item) -> None:
        row = item.get_child()
        row.get_first_child().set_text(item.get_item().get_string())
        ticks[item] = row.get_last_child()
        ticks[item].set_opacity(item.get_position() == chosen[0])

    def selected(changed, _spec) -> None:
        chosen[0] = changed.get_selected()
        for item, tick in ticks.items():
            tick.set_opacity(item.get_position() == chosen[0])
    factory = Gtk.SignalListItemFactory()
    factory.connect('setup', setup)
    factory.connect('bind', bind)
    factory.connect('unbind', lambda _factory, item: ticks.pop(item, None))
    dropdown.connect('notify::selected', selected)
    return factory


def cut_paths(dropdown: Union[Gtk.DropDown, Adw.ComboRow], least: int = -1) -> None:
    """Have `dropdown`, whose choices are folders' paths, cut one too long for its room at its front, its last parts whole:
    in the closed row, and in the open list, to `PATH_CHARS`. `least`, for a drop-down that may be narrow: the fewest
    characters its closed row shows; its open list is then as wide as its choices need, up to that many."""
    closed = Gtk.SignalListItemFactory()
    closed.connect('setup', lambda _factory, item: item.set_child(
        Gtk.Label(ellipsize=Pango.EllipsizeMode.START, xalign=0, width_chars=least)))
    closed.connect('bind', lambda _factory, item: item.get_child().set_text(item.get_item().get_string()))
    dropdown.set_factory(closed)
    opened = ticked_rows(dropdown, ellipsize=Pango.EllipsizeMode.START, max_width_chars=PATH_CHARS)
    if least > 0:
        opened.connect('bind', lambda _factory, item: item.get_child().get_first_child().set_width_chars(
            min(len(item.get_item().get_string()), PATH_CHARS)))
    dropdown.set_list_factory(opened)


class Pickers:
    """The pickers of a tab's role questions, one for each question by its interrupt id, kept by the tab while the
    question waits: a card drawn again, or bound to another row widget, shows the same picker, a host chosen and its
    model not yet chosen included, and asks for the allowed models once. A question no longer waiting has its picker
    disposed (`keep`), so it no longer follows the hosts; all are, when the tab closes (`close`)."""

    def __init__(self, make: Callable[[str, str], 'RolePicker']) -> None:
        self._make = make
        self.made: dict = {}  # interrupt id -> RolePicker

    def get(self, kind: str, role: str, interrupt_id: str) -> 'RolePicker':
        picker = self.made.get(interrupt_id)
        if picker is None:
            picker = self.made[interrupt_id] = self._make(kind, role)
        return picker

    def keep(self, interrupt_ids) -> None:
        """Dispose the pickers of every question but `interrupt_ids`."""
        for interrupt_id in [key for key in self.made if key not in interrupt_ids]:
            self.made.pop(interrupt_id).dispose_picker()

    def close(self) -> None:
        self.keep(())


def session_picker(directory, engine, call: Callable, kind: str, role: str, session: Optional[str],
                   profile: str) -> 'RolePicker':
    """A picker for a role's question in a session's timeline: the allowed models of `kind` its runs may use
    (`allowedModels/list`'s `applies`), read with `call(work, then)` on a worker."""
    picker = RolePicker(directory, kind, role)
    picker.look = chosen_look
    params = {'profile': profile, **({'contextId': session} if session else {})}
    call(lambda: engine.list_allowed_models(params),
         lambda result, error: picker.set_allowed(entries_of(result['applies'])) if result else None)
    return picker


class RolePicker(Gtk.Box):
    """See the module. `directory` is the window's; `kind` the role's (chat, decision, image, embedding); `name` the
    role's, for the drop-downs' accessible names. `narrow`, for a page that may be narrow: one drop-down over the other,
    each with its words cut where they do not fit; its open list has them whole."""

    __gsignals__ = {'changed': (GObject.SignalFlags.RUN_FIRST, None, ())}

    def __init__(self, directory, kind: str, name: str = '', default: Optional[str] = None,
                 *, plans: bool = True, explicit: bool = False, narrow: bool = False) -> None:
        super().__init__(spacing=6, hexpand=True, orientation=Gtk.Orientation.VERTICAL if narrow
                         else Gtk.Orientation.HORIZONTAL)
        self.directory, self.kind, self.default = directory, kind, default
        self.plans, self.explicit = plans, explicit
        self.allowed: Optional[list] = None
        self.hosts = Gtk.DropDown(model=Gtk.StringList(), hexpand=True)
        self.models = Gtk.DropDown(model=Gtk.StringList(), hexpand=True)
        for dropdown, words in ((self.hosts, _('Host for {0}')), (self.models, _('Model for {0}'))):
            dropdown.update_property([Gtk.AccessibleProperty.LABEL], [words.format(plain(name))])
            dropdown.set_valign(Gtk.Align.CENTER)
            if narrow:
                factory = Gtk.SignalListItemFactory()
                factory.connect('setup', lambda _factory, item: item.set_child(
                    Gtk.Label(ellipsize=Pango.EllipsizeMode.END, xalign=0)))
                factory.connect('bind', self._bind_cut)
                dropdown.set_factory(factory)
                dropdown.set_list_factory(ticked_rows(dropdown))
            self.append(dropdown)
        self.list_plan = Gtk.Button(icon_name='view-refresh-symbolic', visible=False,
                                    tooltip_text=_('Refresh models list'))
        self.list_plan.connect('clicked', self._list_models)
        self.append(self.list_plan)
        self._host_ids: List[Optional[str]] = []  # by position; None for the default
        self._model_names: List[Optional[str]] = []  # by position; None for "choose"
        self._binding: Optional[tuple] = None  # what is shown: (host id, model), or None
        self._setting = False
        self._disposed = False
        self._cancel: Optional[Gio.Cancellable] = None
        self._asked = 0
        # As `chat_input.ChatInput` has them; `place`, what a tab's model here is for (`host_look.HostLook`); and what the person chose themselves here,
        # by which a host with no model yet is judged: (its host's id, None, what the host was then).
        self.look: Optional[Callable[..., None]] = None
        self.place: Optional[dict] = None
        self.picked: Callable[[], Optional[tuple]] = lambda: None
        self._by_hand: Optional[tuple] = None
        # Under the drop-downs of a narrow picker, why its host is asked nothing; a wide one's says it on its models alone.
        self.reason: Optional[Gtk.Label] = None
        if narrow:
            self.reason = Gtk.Label(wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, xalign=0, visible=False, max_width_chars=CUT_CHARS * 2,
                                    css_classes=['dim-label', 'caption'])
            self.append(self.reason)
        self.held = False
        self._let: Optional[tuple] = None
        click = Gtk.GestureClick()
        click.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        click.connect('pressed', lambda *_args: self.read_held())
        self.models.add_controller(click)
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect('key-pressed', self._key_pressed)
        self.models.add_controller(keys)
        self.hosts.connect('notify::selected', self._host_chosen)
        self.models.connect('notify::selected', self._model_chosen)
        self._disconnect: Callable[[], None] = directory.connect('hosts', self._fill_hosts)
        self.connect('destroy', lambda *_args: self.dispose_picker())
        self._fill_hosts()

    @staticmethod
    def _bind_cut(_factory, item) -> None:
        """A drop-down's words, cut to no less than `CUT_CHARS` whatever stands beside it."""
        words = item.get_item().get_string()
        item.get_child().set_text(words)
        item.get_child().set_width_chars(min(len(words), CUT_CHARS))

    def dispose_picker(self) -> None:
        """Stop following the hosts and asking for models: once, however often it is called."""
        if self._disposed:
            return
        self._disposed = True
        self._disconnect()
        if self._cancel is not None:
            self._cancel.cancel()

    # What it shows.

    def set_allowed(self, entries: Optional[list]) -> None:
        """Offer only what `entries` (pairs, or None for no limit) allow; what is shown stays shown."""
        if entries != self.allowed:
            self.allowed = entries
            self._fill_hosts()

    def set_default(self, words: str) -> None:
        """The default's words (it names the binding a farther layer has), what is shown staying shown."""
        if words != self.default:
            self.default = words
            self._fill_hosts()

    def select(self, binding: Optional[tuple]) -> None:
        """Show `binding` ((host id, model), or None for the default or nothing), telling no one. Shown already, a
        host chosen and its model not yet stays chosen."""
        binding = tuple(binding) if binding else None
        if binding == self._binding:
            return
        self._binding = binding
        self._fill_hosts()

    def selection(self) -> Optional[tuple]:
        return self._binding

    def _fill_hosts(self, *_args) -> None:
        hosts = [host for host in self.directory.hosts if allows(self.allowed, host['id'])
                 and (self.plans or host.get('provider') != 'chatgpt')]
        # The binding's host; with none, the host chosen whose model is not chosen yet, while it is still offered.
        shown = self._binding[0] if self._binding else self._chosen_host() if self._host_ids else None
        if shown is not None and not any(host['id'] == shown for host in hosts):
            found = self.directory.host(shown)
            if not self.plans and found and found.get('provider') == 'chatgpt':
                shown = self._binding = None
            else:
                hosts.append(found if found is not None else {'id': shown, 'name': shown})
        ids: List[Optional[str]] = [None] if self.default is not None else []
        names = [plain(self.default)] if self.default is not None else []
        if self.default is None and shown is None:
            ids, names = [None], [_('Choose a Host')]
        for host in hosts:
            ids.append(host['id'])
            names.append(plain(host.get('name') or host['id']))
        self._setting = True
        try:
            self._host_ids = ids
            self.hosts.set_model(Gtk.StringList.new(names))
            self.hosts.set_selected(ids.index(shown) if shown in ids else 0)
        finally:
            self._setting = False
        self._fill_models(self._chosen_host())

    def _chosen_host(self) -> Optional[str]:
        index = self.hosts.get_selected()
        return self._host_ids[index] if 0 <= index < len(self._host_ids) else None

    def _fill_models(self, host_id: Optional[str], names: Optional[list] = None, labels=None, person: bool = False) -> None:
        """The models of the chosen host the kind lists and the list allows; asked for when `names` is None. `person`: they just chose the host."""
        shown = self._binding[1] if self._binding and self._binding[0] == host_id else None
        host = self.directory.host(host_id) if host_id else None
        plan = host and host.get('provider') == 'chatgpt'
        self.list_plan.set_visible(bool(host and (self.explicit or self.plans and plan and self.kind == 'chat')))
        if host_id is None or names is None:
            self._hold('')
        if host_id is not None and names is None and (plan or not self.explicit):
            if host is None or self.look is None or person or self._let == (host_id, project_models.seen(host)):
                self._ask(host_id)
            else:
                self._look(host, shown)
        offered = [model for model in names or () if allows(self.allowed, host_id, model)] if host_id else []
        if shown is not None and shown not in offered:
            offered.append(shown)
        models: List[Optional[str]] = [None, *offered]
        self._setting = True
        try:
            self._model_names = models
            choices = [plain((labels or {}).get(model) or model) for model in offered]
            self.models.set_model(Gtk.StringList.new([_('Choose a Model'), *choices]))
            self.models.set_selected(models.index(shown) if shown in models else 0)
            self.models.set_sensitive(host_id is not None)
        finally:
            self._setting = False

    def _look(self, host: dict, model: Optional[str]) -> None:
        self._asked += 1
        asked = self._asked
        assert self.look is not None
        self.look(self, host, lambda: model, lambda: asked == self._asked and not self._disposed and self._chosen_host() == host['id'],
                  lambda words: self._hold(words) if words else self._ask(host['id']), place=self.place,
                  picked=lambda: self._by_hand if model is None or self.look is chosen_look else self.picked())

    def _hold(self, words: str) -> None:
        """Why the host is asked nothing yet, '' where it may be: the model is shown as it was kept, and why there are no others."""
        self.held = bool(words)
        self.models.set_tooltip_text(words or None)
        if self.reason is not None:
            self.reason.set_text(words)
            self.reason.set_visible(bool(words))

    def read_held(self) -> None:
        """The person opened the list of a host that is held: it is read."""
        host = self.directory.host(self._chosen_host()) if self.held else None
        if host is not None:
            self._let = (host['id'], project_models.seen(host))
            self._chosen_now()
            self._hold('')
            self._ask(host['id'])

    def look_again(self) -> None:
        """They said yes to a model of the host."""
        if self.held and not self._disposed:
            self._fill_hosts()

    def _key_pressed(self, _controller, key, _code, _state) -> bool:
        if key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_space, Gdk.KEY_Down, Gdk.KEY_F4):
            self.read_held()
        return False

    def _list_models(self, *_args):
        host_id = self._chosen_host()
        host = self.directory.host(host_id)
        if host and host.get('provider') != 'chatgpt':
            self._ask(host_id)
        elif host:
            chatgpt.discover(self, self.directory, host, 'list', lambda _result: self._ask(host_id),
                             lambda: not self._disposed and self._chosen_host() == host_id)

    def _ask(self, host_id: str) -> None:
        host = self.directory.host(host_id)
        if host is None:
            return
        if self._cancel is not None:
            self._cancel.cancel()
        cancel = self._cancel = Gio.Cancellable()
        self._asked += 1
        asked = self._asked
        params = {'hostId': host_id, 'kind': self.kind}
        generation = self.directory.model_generation(host)

        def deliver(names, labels):
            if (asked == self._asked and not cancel.is_cancelled() and self._chosen_host() == host_id
                    and self.directory.current_models(host, generation)):
                self._fill_models(host_id, names, labels)
            return False

        def finished(future):
            labels = {}
            try:
                listing = future.result()
                names = [tag['name'] for tag in listing.get('models') or () if isinstance(tag, dict)
                         and isinstance(tag.get('name'), str)]
                if generation is None:
                    names.sort(key=str.casefold)
                else:
                    labels = {tag['name']: tag.get('display_name') for tag in listing['models']}
            except RequestCancelled:
                return
            except Exception:
                # Not had: what the allowed list names of the host is still offered.
                names = [] if generation is not None else [
                    model for entry_host, model in self.allowed or () if entry_host == host_id and model]
            GLib.idle_add(deliver, names, labels)
        if generation is not None:
            from concurrent.futures import Future
            future: Future = Future()
            future.set_result((self.directory.plan_list(host) or {}) if self.plans and self.kind == 'chat' else {})
            finished(future)
            return
        self.directory.shared(host, ('models/list', host_id, self.kind, False),
                              lambda: self.directory.engine.list_models(params), cancel).add_done_callback(finished)

    # A person's choice.

    def _chosen_now(self) -> None:
        """They chose the host, or a model of it: as the host is now."""
        host_id = self._chosen_host()
        facts = project_models.seen(self.directory.host(host_id)) if host_id else None
        self._by_hand = (host_id, None, facts) if host_id and facts is not None else None

    def _host_chosen(self, *_args) -> None:
        if self._setting:
            return
        host_id = self._chosen_host()
        if host_id is None:
            had, self._binding = self._binding, None
            self._fill_models(None)
            if self.default is not None and had is not None:
                self.emit('changed')
            return
        self._chosen_now()
        self._fill_models(host_id, person=True)
        if self.explicit and (self.directory.host(host_id) or {}).get('provider') != 'chatgpt':
            self._ask(host_id)

    def _model_chosen(self, *_args) -> None:
        if self._setting:
            return
        index, host_id = self.models.get_selected(), self._chosen_host()
        model = self._model_names[index] if 0 <= index < len(self._model_names) else None
        if host_id is None or model is None:
            return
        if self._binding == (host_id, model):
            return
        self._binding = (host_id, model)
        self._chosen_now()
        self.emit('changed')
