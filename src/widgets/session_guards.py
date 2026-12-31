"""The guardrails of one session, drawn in three panels (Models, Asking and Limits in the side pane of an agent's
tab): the model each role uses, the models the session may use, when to ask, and the session's limits. A panel of its
own, which needs only the engine, the window's `Directory`, a way to make a call on a worker (`call(work, done)`) and
the profile its runs start from; its owner places `models_page`, `asking_page`, `limits_page` and `notice`, the last
error, whose panel is `place` ('models', 'asking' or 'limits', 'plan' for Plan first, 'instructions' for the texts, '' for
an error of none of them).

- **Roles**: each role with a host and model picker limited to the allowed models of its kind (`RolePicker`), first
  offering "Default", the binding every session has (`roles/list`'s `binding`, named in its words). A choice writes
  the session's own binding (`roles/set` or `roles/clear` with `contextId`).
- **Models**: the session's narrowing of the allowed models (`allowedModels/list`'s `own`): none, or whole hosts
  and host and model pairs among those every session of the profile may use; written whole (`allowedModels/set`
  with `contextId`).
- **Asking**: the per-class `approval.*` values for this session, as its `overrides` (`OVERRIDES`), in Preferences'
  rows (`SettingRow` writing the session's layer); a session may set them either way, looser or tighter. Plan first
  (`approval.plan_first`, WP-285) is one of them, though its row (`plan_first`) is placed by the owner on the Plan panel.
- **Limits** (step 14, WP-328): Preferences' five groups of limits with their rows (`LIMITS`), compacting first, all but a
  chat's rounds of tool calls and its Autocompact, which an agent's run never reads; among the `overrides` and written
  as the asking rows are. A limit that may be unlimited has its warning under it where a person emptied it (`UnstoppedNotes`), by the values the
  session's runs would have.
- **Instructions** (step 22, WP-431): the four texts an agent is given that a person may change (`words`, `SessionWords`
  in `words_list`, which the owner places in the tab's Instructions panel), among the `overrides` too; one emptied is
  taken away. The person's own instructions for every agent are read beside them (`values_of`), to be shown there.

Before there is a session the choices are the draft's (`values`, `restore`, and `changed` when one is made), sent
with the first run as the settings of the session it makes (`sessionSettings`), so its first run reads them as
every later one does. The session's writes are made one at a time, in order (`queue`), and the owner
queues its own writes of the session's settings there too, so none is lost between another's read and write. What is
shown is read again after each write, and on every notice of the roles, the allowed models or a setting of
these panels, and told as it is drawn (`shown`). A part of the session's settings is written alone (`change_parts`),
never the whole read and written back.
A saved agent chosen in the tab puts all three at once (`replace`, WP-272). The session's own overrides are kept
whole: those the panel has no row for are kept as they are, and written back with them."""
from functools import partial
from gettext import gettext as _
from typing import Any, Callable, Optional

from gi.repository import Adw, GObject, Gtk

from ..allowed_entries import merged
from ..settings_policy import CHAT_TOOL_ROUNDS, HOST_SEARCH_ASKING, PLAN_FIRST, PROJECT_PLANS_ASKING, UNLIMITED
from ..settings_registry import (CHAT_AUTOCOMPACT, LIMIT_ROWS, OWN_INSTRUCTIONS, SUMMARY_LIMITS, default_registry,
                                 words_of)
from .given_words import SECTIONS, SessionWords
from .host_look import chosen_look
from .role_picker import RolePicker, entries_of
from .setting_rows import ModelSettingRow, SettingRow, UnstoppedNotes
from .timeline import plain
from .tool_switches import boxed

# The classes of risk a session's panel, and an outside client's page, say when to ask about.
RISK_ASKING = tuple(f'approval.{name}' for name in ('paid', 'read', 'write', 'execute', 'network'))
# And the search a model's host runs, a setting of the window's alone (`settings_policy.HOST_SEARCH_ASKING`, WP-410), and the
# plans of the session's project (`settings_policy.PROJECT_PLANS_ASKING`, WP-466).
ASKING = (*RISK_ASKING, HOST_SEARCH_ASKING, PROJECT_PLANS_ASKING)
# The built-in role whose row says what the change of model at a plan's approval costs (`settings_store.PLANNER`, named
# here so that the window loads no store).
PLANNER = 'planner'
# The limits a chat alone goes by, which an agent's run never reads.
CHAT_LIMITS = (CHAT_AUTOCOMPACT, CHAT_TOOL_ROUNDS)
# The limits a session may have of its own: each group with its keys, compacting first and the others in
# Preferences' order (WP-420).
LIMITS = tuple((group, tuple(key for key in keys if key not in CHAT_LIMITS))
               for group, keys in sorted(LIMIT_ROWS, key=lambda row: row[0] is not SUMMARY_LIMITS))
# The settings the panel writes to the session's layer: the asking rows, the limits, Plan first, whose row is on the
# Plan panel, and the four texts an agent is given.
OVERRIDES = (*ASKING, *(key for _group, keys in LIMITS for key in keys), PLAN_FIRST, *SECTIONS)


def kind_words(kind: str) -> str:
    """A role's kind, in words."""
    return {'chat': _('Chat'), 'decision': _('Decision'), 'image': _('Image'),
            'embedding': _('Embedding')}.get(kind, plain(kind))


def role_words(role: dict) -> str:
    """What a role's row says under its name, in Preferences' roles and in the agent tab's Models panel alike: its
    kind, and for the built-in planner (`settings_store.PLANNER`, WP-289) what the change of model at a plan's
    approval costs."""
    said = kind_words(role['kind'])
    if role.get('builtin') and role['name'] == PLANNER:
        said += '\n' + _('Used while a run plans first. At the approval the orchestrator’s model takes over, and the '
                         'prompt cache and the planner’s reasoning are not carried over.')
    return said


def _pairs(listed: Optional[list]) -> Optional[list]:
    return None if listed is None else [(entry['hostId'], entry['model']) for entry in listed]


def _listed(pairs: Optional[list]) -> Optional[list]:
    return None if pairs is None else [{'hostId': host_id, 'model': model} for host_id, model in pairs]


def _group(title: str, child: Gtk.Widget) -> Gtk.Box:
    """A heading over `child`."""
    made = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    made.append(Gtk.Label(label=title, xalign=0, wrap=True, css_classes=['heading']))
    made.append(child)
    return made


class GuardPanel(GObject.Object):
    """See the module."""

    __gsignals__ = {'changed': (GObject.SignalFlags.RUN_FIRST, None, ()),
                    'shown': (GObject.SignalFlags.RUN_FIRST, None, ()),
                    'said': (GObject.SignalFlags.RUN_FIRST, None, ()),  # `notice` and `place` are set
                    # A setting written to the session: its key, and why it was refused, '' where it was not.
                    'overridden': (GObject.SignalFlags.RUN_FIRST, None, (str, str))}

    def __init__(self, engine, directory, call: Callable, profile: str = 'agent', look: Any = None) -> None:
        super().__init__()
        self.engine, self.directory, self._call, self.profile = engine, directory, call, profile
        self.session: Optional[str] = None
        self.roles: Optional[list] = None  # as `roles/list` gave them; None until read
        self.allowed: Optional[list] = None  # the profile's list, as pairs
        self.applies: Optional[list] = None  # what the session's runs may use, as pairs
        self.role_bound: Callable[[str, Optional[tuple]], None] = lambda _role, _binding: None  # told as the person binds a role
        self.look = look  # the tab's `host_look.HostLook`, for the pickers of the roles and of Model for Compact
        self.own_roles: dict = {}  # the session's own bindings: name -> {hostId, model}
        self.own_allowed: Optional[list] = None  # the session's narrowing, as pairs; None for none
        self.own_overrides: dict = {}  # the session's own overrides: of `OVERRIDES`, and any other it holds
        self.values_of: dict = {}  # each of those keys' value and layer for the profile (`settings/get`)
        self.error, self.place = '', ''
        self.closed = False
        self._drawing = False
        self._reading = self._again = False
        self._jobs: list = []
        self._busy = False
        self._writes = 0  # the session's writes finished, so a read made before one is known to be stale
        self.roles_list = boxed(_('Roles'))
        self.models_list = boxed(_('Allowed Models'))
        self.asking_list = boxed(_('Asking'))
        # The Models panel: the roles, then the models the session may use; the Asking panel: its rows;
        # the Limits panel: a list for each group.
        self.models_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_start=12, margin_end=12)
        self.models_page.append(_group(_('Roles'), self.roles_list))
        self.models_page.append(_group(_('Allowed Models'), self.models_list))
        self.asking_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_start=12, margin_end=12)
        self.asking_page.append(self.asking_list)
        self.notice = Gtk.Label(wrap=True, xalign=0, visible=False, css_classes=['error'])
        self.pickers: dict = {}  # a role's name -> its RolePicker
        # The session's narrowing: limited or not, a check for each host's every model, the pairs, and one to add.
        self.limited = Adw.SwitchRow(title=_('Only These Models'),
                                     subtitle=_('This session may use only the models chosen here.'))
        self.limited.connect('notify::active', self._limited)
        self.whole: dict = {}  # host id -> its check
        self.removers: dict = {}  # (host id, model) -> its remove button
        self.adding = RolePicker(directory, 'chat', _('the model to add'), narrow=True)
        self.adding.look = chosen_look
        self.adding.connect('changed', lambda *_args: self._addable())
        self.add_button = Gtk.Button(label=_('Add Model'), sensitive=False, halign=Gtk.Align.END)
        self.add_button.connect('clicked', self._add)
        add = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=6, margin_bottom=6, margin_start=12,
                      margin_end=12)
        add.append(self.adding)
        add.append(self.add_button)
        self.add_row = Gtk.ListBoxRow(child=add, activatable=False)
        self._registry = default_registry()
        self.asking = {key: self._setting_row(key) for key in (*ASKING, PLAN_FIRST)}
        for key in ASKING:
            self.asking_list.append(self.asking[key].row)
        self.limits: dict = {}  # a limit's key -> its row
        self.limits_lists: dict = {}  # a group's id -> its list
        self.unstopped = UnstoppedNotes()
        self.limits_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_start=12, margin_end=12)
        for group, keys in LIMITS:
            listed = self.limits_lists[group.id] = boxed(group.title())
            for key in keys:
                self.limits[key] = self._setting_row(key)
                listed.append(self.limits[key].row)
                if key in UNLIMITED:
                    listed.append(self.unstopped.note(key))
            self.limits_page.append(_group(group.title(), listed))
        self.words = {key: SessionWords(self._registry.get(key), partial(self._word, key)) for key in SECTIONS}
        self.words_list = boxed(_('Instructions'))
        for words in self.words.values():
            self.words_list.append(words.row)
        # Plan first's row, for the owner to place (the agent tab's Plan panel).
        self.plan_first = self.asking[PLAN_FIRST]
        self._heard = [directory.connect('roles', lambda *_args: self.load()),
                       directory.connect('hosts', lambda *_args: self.load()),
                       directory.connect('settings', self._settings_changed)]
        self.load()

    def _settings_changed(self, keys) -> None:
        """Settings changed below the session, here or elsewhere: what it inherits is read again."""
        if any(key in OVERRIDES or key == OWN_INSTRUCTIONS for key in keys):
            self.load()

    def _setting_row(self, key: str) -> SettingRow:
        """The row of `key`, which writes the session's own value."""
        descriptor = self._registry.get(key)

        def made(*given, **more):
            return ModelSettingRow(self.directory, *given, look=self.look, **more) if descriptor.kind == 'model' else \
                SettingRow(*given, **more)
        return made(self.engine, lambda work: None, descriptor, write=lambda value: self._override(key, value),
                    clear=lambda: self._override(key, None, clear=True), layer='session')

    def flush(self) -> None:
        """As the tab closes or the application quits: write the rows' waiting edits, to the session or the draft."""
        for row in [*self.asking.values(), *self.limits.values(), *self.words.values()]:
            row.flush(quiet=True)

    @property
    def writing(self) -> bool:
        """Whether a write of the session's is being made or waits for the one before it."""
        return self._busy or bool(self._jobs)

    def close(self, discard: bool = False) -> None:
        """The tab closes: its rows' waiting edits are written, or dropped with `discard`, the session deleted."""
        for row in [*self.asking.values(), *self.limits.values(), *self.words.values()]:
            row.close(discard)
        self.closed = True
        for disconnect in self._heard:
            disconnect()
        for picker in [*self.pickers.values(), self.adding]:
            picker.dispose_picker()

    def _model_rows(self) -> list:
        return [row for row in self.limits.values() if isinstance(row, ModelSettingRow)]

    # The draft's values, before a session.

    def values(self) -> dict:
        """The choices made before there is a session, as a session's settings hold them: `roles`, `allowedModels`
        and `overrides`, each left out when none is."""
        made: dict = {}
        if self.own_roles:
            made['roles'] = {name: dict(binding) for name, binding in self.own_roles.items()}
        if self.own_allowed is not None:
            made['allowedModels'] = _listed(self.own_allowed)
        if self.own_overrides:
            made['overrides'] = dict(self.own_overrides)
        return made

    def restore(self, values: Optional[dict]) -> None:
        """A draft's choices, shown; for a tab with no session."""
        if self.session is not None:
            return
        self._take(values)
        self._draw()

    def _take(self, values: Optional[dict]) -> None:
        """The panel's own choices made `values` (as `values` gives them; a part left out is none)."""
        values = values if isinstance(values, dict) else {}
        roles = values.get('roles')
        self.own_roles = {name: dict(binding) for name, binding in roles.items()
                          if isinstance(binding, dict)} if isinstance(roles, dict) else {}
        allowed = values.get('allowedModels')
        self.own_allowed = _pairs([entry for entry in allowed if isinstance(entry, dict)]) \
            if isinstance(allowed, list) else None
        overrides = values.get('overrides')
        self.own_overrides = dict(overrides) if isinstance(overrides, dict) else {}

    def replace(self, values: Optional[dict], parts: Optional[dict] = None, done: Optional[Callable] = None) -> None:
        """The session's own roles, allowed models and overrides made `values` (as `values` gives them; a part left
        out is none), as a saved agent chosen in the tab puts them (WP-272), and shown: before there is a session, the
        draft's (`changed`); in one, written in one change with the owner's other `parts` of its settings
        (`change_parts`)."""
        self._take(values)
        self._draw()
        if self.session is None:
            self.emit('changed')
            return
        self.change_parts({'roles': dict(self.own_roles) or None, 'allowedModels': _listed(self.own_allowed),
                           'overrides': dict(self.own_overrides) or None, **(parts or {})}, done)

    # The session.

    def set_session(self, context_id: Optional[str]) -> None:
        """Follow `context_id`'s own values, read from it."""
        self.session = context_id
        self.load()

    def queue(self, job: Callable, done: Optional[Callable] = None) -> None:
        """Make `job()` on a worker after every job queued before it, then `done(result, error)` on the main loop."""
        self._jobs.append((job, done))
        self._next()

    def _next(self) -> None:
        if self._busy or not self._jobs:
            return
        self._busy = True
        job, done = self._jobs.pop(0)

        def finished(result, error):
            self._busy = False
            self._writes += 1
            if done is not None:
                done(result, error)
            self._next()
        self._call(job, finished)

    def change_parts(self, parts: dict, done: Optional[Callable] = None, place: str = '') -> None:
        """Give the session's settings' `parts` their values (None removes one), in the engine's one transaction
        (`sessions/update`'s `settingsChange`), so a part another writes meanwhile is kept; queued after the writes
        asked before it, and the panel read again. `place`, where a refusal is said to be of."""
        session, engine = self.session, self.engine
        self.queue(lambda: engine.update_session({'contextId': session, 'settingsChange': dict(parts)}),
                   lambda result, error: self._written(error, done, result, place))

    def _written(self, error, done=None, result=None, place: str = '') -> None:
        if self.closed:
            return
        self._say(str(error) if error is not None else '', place)
        if done is not None:
            done(result, error)
        self.load()

    def _say(self, words: str, place: str = '') -> None:
        self.error, self.place = words, place if words else ''
        self.notice.set_text(plain(words))
        self.notice.set_visible(bool(words))
        self.emit('said')

    # Reading.

    def load(self) -> None:
        """Read the roles, the allowed models, the settings' values and the session's own on a worker; drawn when they
        come. One read at a time; asked during one, another follows it."""
        if self.closed:
            return
        if self._reading:
            self._again = True
            return
        self._reading, self._again = True, False
        session, engine, profile, writes = self.session, self.engine, self.profile, self._writes
        own = {'contextId': session} if session else {}

        def work():
            found = {'roles': engine.list_roles({'profile': profile, **own})['roles'],
                     'allowed': engine.list_allowed_models({'profile': profile, **own}),
                     'values': engine.get_settings({'keys': [*OVERRIDES, OWN_INSTRUCTIONS], 'profile': profile})['values']}
            if session:
                made = engine.get_session({'contextId': session})
                found['settings'] = (made or {}).get('settings') or {}
            return found

        def read(found, error):
            self._reading = False
            if self.closed:
                return
            if self._again:
                self.load()
            if error is not None or found is None:
                self._say(str(error) if error is not None else '')
                return
            if session != self.session:
                return  # read for a session the panel no longer follows: the read after it is drawn
            if writes != self._writes or self._busy or self._jobs:
                # A write finished or waits since: what was read may be older than what is shown, and a read
                # follows each write.
                return
            self.roles = found['roles']
            self.allowed = _pairs(found['allowed']['allowed'])
            self.values_of = found['values']
            if session:
                settings = found['settings']
                self.own_roles = {name: dict(binding) for name, binding in (settings.get('roles') or {}).items()}
                self.own_allowed = _pairs(settings.get('allowedModels'))
                self.own_overrides = dict(settings.get('overrides') or {})
                self.applies = _pairs(found['allowed']['applies'])
            self._draw()
        self._call(work, read)

    # Drawing.

    def _draw(self) -> None:
        if self.session is None:
            self.applies = None if self.allowed is None else merged(self.allowed, self.own_allowed)
        self._draw_roles()
        self._draw_models()
        self._draw_settings()
        self.emit('shown')

    def _default_words(self, role: dict) -> str:
        binding = role.get('binding')
        if not binding:
            return _('Default: none')
        host = (self.directory.host(binding['hostId']) or {}).get('name') or binding['hostId']
        return _('Default: {0} on {1}').format(plain(binding['model']), plain(host))

    def _draw_roles(self) -> None:
        names = [role['name'] for role in self.roles or ()]
        if list(self.pickers) != names:
            self.roles_list.remove_all()
            for picker in self.pickers.values():
                picker.dispose_picker()
            self.pickers = {}
            for role in self.roles or ():
                picker = RolePicker(self.directory, role['kind'], role['name'], self._default_words(role),
                                    narrow=True)
                picker.look, picker.place = self.look, {'role': role['name']}
                picker.set_margin_top(6)
                picker.set_margin_bottom(6)
                picker.set_valign(Gtk.Align.CENTER)
                picker.connect('changed', lambda made, name=role['name']: self._bound(name, made.selection()))
                self.pickers[role['name']] = picker
                row = Adw.ActionRow(title=plain(role['name']), subtitle=role_words(role), use_markup=False)
                row.add_suffix(picker)
                self.roles_list.append(row)
        for role in self.roles or ():
            picker = self.pickers[role['name']]
            picker.set_allowed(self.applies)
            picker.set_default(self._default_words(role))
            own = self.own_roles.get(role['name'])
            picker.select((own['hostId'], own['model']) if own else None)

    def _draw_models(self) -> None:
        self.models_list.remove_all()
        self.whole, self.removers = {}, {}
        limited = self.own_allowed is not None
        self.limited.freeze_notify()
        self._drawing = True
        try:
            self.limited.set_active(limited)
        finally:
            self.limited.thaw_notify()
            self._drawing = False
        self.models_list.append(self.limited)
        own = self.own_allowed or []
        for host in self.directory.hosts:
            if self.allowed is not None and not any(entry[0] in (None, host['id']) for entry in self.allowed):
                continue
            check = Gtk.CheckButton(active=(host['id'], None) in own, sensitive=limited, valign=Gtk.Align.CENTER)
            check.connect('toggled', lambda button, host_id=host['id']: self._whole(host_id, button.get_active()))
            check.update_property([Gtk.AccessibleProperty.LABEL],
                                  [_('Every model of {0}').format(plain(host.get('name') or host['id']))])
            row = Adw.ActionRow(title=plain(host.get('name') or host['id']), subtitle=_('Every model'),
                               activatable_widget=check, use_markup=False)
            row.add_prefix(check)
            self.whole[host['id']] = check
            self.models_list.append(row)
        for host_id, model in own:
            if model is None:
                continue
            host = (self.directory.host(host_id) or {}).get('name') or host_id
            remove = Gtk.Button(icon_name='list-remove-symbolic', tooltip_text=_('Remove'), valign=Gtk.Align.CENTER,
                                css_classes=['flat'])
            remove.update_property([Gtk.AccessibleProperty.LABEL], [_('Remove {0} on {1}').format(plain(model), plain(host))])
            remove.connect('clicked', lambda _button, pair=(host_id, model): self._remove(pair))
            row = Adw.ActionRow(title=plain(model), subtitle=plain(host), use_markup=False)
            row.add_suffix(remove)
            self.removers[(host_id, model)] = remove
            self.models_list.append(row)
        self.adding.set_allowed(self.allowed)
        self.models_list.append(self.add_row)
        self.add_row.set_sensitive(limited)
        self._addable()

    def _draw_settings(self) -> None:
        """The asking rows, the limits and the texts, each with the session's own value, or the one it would have without."""
        for row in self._model_rows():
            row.set_allowed(self.applies)
        for key, row in {**self.asking, **self.limits}.items():
            if key in self.own_overrides:
                row.refresh(self.own_overrides[key], 'session')
            elif key in self.values_of:
                row.refresh(self.values_of[key]['value'], self.values_of[key]['layer'])
        for key, words in self.words.items():
            if key in self.values_of:
                own, below = self.own_overrides.get(key), self.values_of[key]
                # Stored empty, a session's text is Tureen's (`words_of`), whatever there is for every agent.
                value = None if isinstance(own, str) and not own.strip() else below['value']
                words.refresh(own, words_of({key: value}, key),
                              below['layer'] != 'default' and isinstance(value, str) and bool(value.strip()))
        self.unstopped.told({**self.values_of, **{key: {'value': value, 'layer': 'session'}
                                                  for key, value in self.own_overrides.items()}})

    # A person's choices.

    def _bound(self, name: str, binding: Optional[tuple]) -> None:
        self.role_bound(name, binding)
        if binding is None:
            self.own_roles.pop(name, None)
        else:
            self.own_roles[name] = {'hostId': binding[0], 'model': binding[1]}
        if self.session is None:
            self._draw()
            self.emit('changed')
            return
        session, engine = self.session, self.engine
        if binding is None:
            self.queue(lambda: engine.clear_role({'name': name, 'contextId': session}),
                       lambda _result, error: self._written(error, place='models'))
        else:
            self.queue(lambda: engine.set_role({'name': name, 'hostId': binding[0], 'model': binding[1],
                                                'contextId': session}),
                       lambda _result, error: self._written(error, place='models'))

    def _set_allowed(self, pairs: Optional[list]) -> None:
        self.own_allowed = pairs
        if self.session is None:
            self._draw()
            self.emit('changed')
            return
        session, engine = self.session, self.engine
        self._draw()
        self.queue(lambda: engine.set_allowed_models({'models': _listed(pairs), 'contextId': session}),
                   lambda _result, error: self._written(error, place='models'))

    def _limited(self, *_args) -> None:
        if getattr(self, '_drawing', False):
            return
        active = self.limited.get_active()
        if active == (self.own_allowed is not None):
            return
        self._set_allowed([] if active else None)

    def _whole(self, host_id: str, on: bool) -> None:
        own = list(self.own_allowed or [])
        if on and (host_id, None) not in own:
            own.append((host_id, None))
        elif not on and (host_id, None) in own:
            own.remove((host_id, None))
        else:
            return
        self._set_allowed(own)

    def _remove(self, pair: tuple) -> None:
        self._set_allowed([entry for entry in self.own_allowed or [] if entry != pair])

    def _addable(self) -> None:
        chosen = self.adding.selection()
        self.add_button.set_sensitive(self.own_allowed is not None and chosen is not None
                                      and chosen not in (self.own_allowed or []))

    def _add(self, *_args) -> None:
        chosen = self.adding.selection()
        if chosen is None or self.own_allowed is None or chosen in self.own_allowed:
            return
        self.adding.select(None)
        self._set_allowed([*self.own_allowed, chosen])

    def _word(self, key: str, value: Optional[str]) -> None:
        self._override(key, value, clear=value is None)

    def _override(self, key: str, value, clear: bool = False) -> None:
        """A row's value written to the session's layer, None among them (the most a reply may be long's
        Automatic); `clear`, the session's own taken away."""
        if clear:
            self.own_overrides.pop(key, None)
        else:
            self.own_overrides[key] = value
        if self.session is None:
            self._draw_settings()
            self.emit('changed')
            return

        row = self.asking.get(key) or self.limits.get(key) or self.words[key]

        def written(_result, error):
            if error:
                row.refused(error)
            self.emit('overridden', key, str(error) if error else '')
        place = 'plan' if key == PLAN_FIRST else 'asking' if key in self.asking else \
            'instructions' if key in self.words else 'limits'
        self.change_parts({'overrides': dict(self.own_overrides) or None}, written, place)


__all__ = ['ASKING', 'GuardPanel', 'LIMITS', 'OVERRIDES', 'PLANNER', 'RISK_ASKING', 'entries_of', 'kind_words', 'role_words']
