"""Importing the settings file (step 9, WP-228): `settings/import`, `settings/imports` and `settings/confirmImport`.

`settings/import` (Write: a command may, a command the agent started may not) is given a file the client wrote as an
artifact, and its name alone, which is never opened. The artifact is read once and let go, unless something took it,
as `documents/extract` lets its file go. The file is checked whole before anything is applied (`settings_changes.read`
and `check`): one larger than 1 MiB is refused before it is read, and a fault anywhere refuses it all, in words, by the
field's path (`ImportRefusedError`, `data.field`). Then, against what the stores hold (`settings_changes.plan`), the
settings whose descriptors say `imports='apply'` are set at once, recorded as set by `import` with the file's name;
everything else the file would change waits, listed with how it is now and what it becomes, under an `importId`, and
each window connected is told (`notifications/settings/import_waiting`, with the count). An import with nothing waiting
keeps nothing, and its `importId` is null.

**Waiting imports** are this engine's, in memory: at most `MOST_WAITING`, kept until a window confirms or dismisses
each, or the engine stops, or nothing of one is left to change (every change it waited on came to be so meanwhile):
that one is let go when the imports are listed and before room is counted for another. One more that would leave
changes waiting where `MOST_WAITING` still do is refused before anything of it is applied (`ImportRefusedError`,
`data.reason` `waiting`). `settings/imports` (the window's) lists them, their changes worked out again against the
stores as they are now; each import keeps the action of each change and what it named as it was last answered
(`answered`).

**Confirming** (`settings/confirmImport`, the window's): `accept` names the changes to apply, each one the import waits
on (an id it does not is refused, the import kept, nothing applied); none dismisses it. The import is gone once
confirmed. The changes are worked out again against the stores now, a kind at a time in `settings_changes.KINDS`'
order, so that a host or a server the file adds is there for what names it: one that is no change by then is
`unchanged`; one whose action or what it names is not as last answered (an add where a change was shown, a folder
whose path now leads elsewhere) is `refused`, as changed in Tureen since: the file is imported again to see it; one
that is not importable here, or still names a host or a server that is not here, is `refused` with why; each other is
applied through the call that makes it, with that call's checks, notices and keyring rules (`_apply`), a folder
granted as the folder dialog grants, refused should its path no longer lead to the folder shown. A refusal of one
leaves the rest to go on, its words given: a call's own, or for anything else general words, logged by the change's id
and the exception's type alone. A kind whose changes cannot be worked out refuses each of its ids so. The answer is
always given."""
import copy
import logging
import os
import threading
import time
import uuid
from dataclasses import dataclass, field
from gettext import gettext as _
from typing import Any, Optional

from .. import flatpak, mcp_servers, settings_changes
from ..agent_folders import HOME, FolderRefused, check_path
from ..artifact_ids import ArtifactDamaged, ArtifactMissing
from ..mcp_servers import ServerRefused
from ..providers.registry import PROVIDERS
from ..settings_descriptors import SettingRefused
from ..settings_file import FileRefused, WHOLE
from . import own
from . import records as rec
from .servers import FIELDS as SERVER_COLUMNS
from .errors import ArtifactNotFoundError, EngineError, HostNotFoundError, ImportNotFoundError, ImportRefusedError

log = logging.getLogger(__name__)

# The most imports that wait at once.
MOST_WAITING = 8
# Each kind of change by the member of the file its id names.
KIND_OF = {member: kind for kind, member in settings_changes.MEMBERS.items()}


def kind_of(change_id: str) -> Optional[str]:
    """The kind of a change from its id (`hosts[2]`: `host`)."""
    return KIND_OF.get(change_id.split('[', 1)[0])


@dataclass
class Waiting:
    """An import that waits: its file, read and checked, its name, when it was imported (seconds since the epoch), the
    settings it set then, the ids of the changes it waited on then, and the action of each change and what it named,
    as it was last answered, by import or by a listing."""
    id: str
    filename: str
    at: float
    document: dict
    applied: list = field(default_factory=list)
    ids: list = field(default_factory=list)
    answered: dict = field(default_factory=dict)


def _answered(changes) -> dict:
    """Each change's action and what it named, by its id."""
    return {change.id: copy.deepcopy((change.action, change.named)) for change in changes}


class SettingImportCalls(own.Part):
    """The engine's calls that import the settings file (`Engine` is made of this)."""

    _host_record: Any
    _setting_write: Any
    _store_write: Any
    _forget_artifact: Any
    _secrets_given: Any
    _add_folder: Any
    add_host: Any
    update_host: Any
    add_server: Any
    update_server: Any
    update_folder: Any
    set_role: Any

    def _init_setting_imports(self):
        self._imports: dict = {}  # importId -> Waiting, in the order imported
        self._import_lock = threading.Lock()  # one confirmation at a time, so that two never apply the same change

    # What the stores hold, and what a file would change in them.

    def _stores_held(self) -> settings_changes.Held:
        store = self.settings_store
        return settings_changes.Held(
            settings=store.rows(), rules=self.rule_store.rules(),
            allowed={profile: store.allowed_models(profile) for profile in ('tab', 'cli', 'mcp', 'agent')},
            roles=store.roles(), hosts=[self._host_record(row) for row in self.storage.get_all_hosts()],
            servers=self.server_store.servers(), folders=self.folder_store.folders(),
            types={kind: {'requiresKey': bool(cls.requires_key), 'keyOptional': bool(cls.key_optional)}
                   for kind, cls in PROVIDERS.items()})

    def _place_of(self, path: str) -> tuple:
        """A folder's real path here and, where `folders/add` would refuse it, why: one that holds the home folder is
        Preferences' alone to grant, after its second confirmation, which an import does not give."""
        store = self.folder_store
        try:
            return check_path(path, False, store.environ, store.data, workspace=store.workspace()), None
        except FolderRefused as exc:
            real = os.path.realpath(path) if os.path.isabs(path) else path
            if exc.reason == HOME:
                return real, _('{path} holds your whole home folder: only Preferences grants it, once you confirm '
                               'it there.').format(path=exc.path or real)
            return real, str(exc)

    def _resets(self, row: dict, given: dict) -> bool:
        """Whether `servers/update` given `given` makes the server whose row is `row` another program, by the store's
        own test (`mcp_servers.resets`); one the update would refuse changes nothing."""
        try:
            fields, _secrets = self._secrets_given(given, row)
            made = self.server_store.check(dict({column: row[column] for column in SERVER_COLUMNS.values()}, **fields),
                                           row['id'])
        except (EngineError, ServerRefused):
            return False
        return mcp_servers.resets(row, made)

    def _plan(self, document: dict) -> settings_changes.Plan:
        return settings_changes.plan(document, self.settings_store.registry, self._stores_held(), self._place_of,
                                     flatpak.in_flatpak(), self._resets)

    def _left_empty(self) -> None:
        """Let go of each import that waits on nothing now (see the module); the import lock is held."""
        with self._lock:
            imports = list(self._imports.values())
        for waiting in imports:
            if not self._plan(waiting.document).changes:
                with self._lock:
                    self._imports.pop(waiting.id, None)

    # The calls.

    def import_settings(self, params: Any) -> dict:
        """`settings/import`: the settings set at once (`applied`), the changes that wait (`waiting`) and the import
        they wait under (`importId`, null when none do). See the module."""
        params = own.params('settings/import', self._in(params))
        artifact_id, filename = params['artifactId'], params['filename']
        row = self.artifact_store.get(artifact_id)
        if row is None:
            raise ArtifactNotFoundError('There is no such artifact', {'artifactId': artifact_id})
        try:
            if row['size'] > settings_changes.MOST_BYTES:
                raise ImportRefusedError(_('{field}: a settings file is at most 1 MiB; this one is larger.').format(
                    field=WHOLE), {'field': WHOLE})
            try:
                _row, raw = self.artifact_store.read_piece(artifact_id)
            except (KeyError, ArtifactMissing, ArtifactDamaged):
                raise ImportRefusedError(_('This file cannot be read. Choose it again.'), {'field': WHOLE}) from None
        finally:
            self._forget_artifact(artifact_id)
        try:
            document = settings_changes.read(raw)
            settings_changes.check(document, self.settings_store.registry)
        except FileRefused as exc:
            raise ImportRefusedError(str(exc), {'field': exc.field}) from None
        plan = self._plan(document)
        waiting = None
        if plan.changes:
            waiting = Waiting(str(uuid.uuid4()), filename, time.time(), document,
                              ids=[change.id for change in plan.changes],
                              answered=_answered(plan.changes))
            with self._import_lock:  # room is held before anything is applied, so a refusal changes nothing
                self._left_empty()
                with self._lock:
                    if len(self._imports) >= MOST_WAITING:
                        raise ImportRefusedError(_('As many imports as Tureen keeps wait to be confirmed already: '
                                                   'confirm or dismiss one in Tureen’s window first.'),
                                                 {'reason': 'waiting'})
                    self._imports[waiting.id] = waiting
        applied = []
        try:
            for entry in plan.apply:
                self._setting_write(lambda entry=entry: self.settings_store.set(
                    entry['key'], entry['stored'], entry['profile'], set_by='import', set_ref=filename), entry['key'])
                applied.append({'key': entry['key'], 'profile': entry['profile'], 'value': entry['value']})
        except BaseException:
            if waiting is not None:
                with self._lock:
                    self._imports.pop(waiting.id, None)
            raise
        if waiting is not None:
            waiting.applied = applied
            self._changed(own.IMPORT_WAITING, {'importId': waiting.id, 'filename': filename,
                                               'waiting': len(plan.changes)})
        return self._out({'applied': copy.deepcopy(applied), 'waiting': [change.public() for change in plan.changes],
                          'importId': None if waiting is None else waiting.id})

    def waiting_imports(self, params: Any = None) -> dict:
        """`settings/imports`: each import that waits, its changes worked out against the stores now, their actions
        kept as answered; one whose changes have all come to be so meanwhile is let go, and not listed."""
        own.params('settings/imports', self._in(params or {}))
        listed = []
        with self._import_lock:
            with self._lock:
                imports = list(self._imports.values())
            for waiting in imports:
                changes = self._plan(waiting.document).changes
                if not changes:
                    with self._lock:
                        self._imports.pop(waiting.id, None)
                    continue
                waiting.answered = _answered(changes)
                listed.append({'importId': waiting.id, 'filename': waiting.filename, 'at': rec.timestamp(waiting.at),
                               'applied': copy.deepcopy(waiting.applied),
                               'waiting': [change.public() for change in changes]})
        return self._out({'imports': listed})

    def confirm_import(self, params: Any) -> dict:
        """`settings/confirmImport`: apply the changes `accept` names; `applied`, `refused` (each with why) and
        `unchanged`, by id. See the module."""
        params = own.params('settings/confirmImport', self._in(params))
        import_id, accept = params['importId'], params['accept']
        with self._import_lock:
            with self._lock:
                waiting = self._imports.get(import_id)
            if waiting is None:
                raise ImportNotFoundError(_('This import no longer waits: it was confirmed or dismissed, or Tureen '
                                            'has stopped since.'), {'importId': import_id})
            known = set(waiting.ids)
            if accept:
                known.update(change.id for change in self._plan(waiting.document).changes)
            for index, change_id in enumerate(accept):
                if change_id not in known:
                    raise own.invalid(_('This import does not wait on {id}.').format(id=change_id), ('accept', index))
            with self._lock:
                self._imports.pop(import_id, None)
            applied: list = []
            refused: list = []
            unchanged: list = []
            for kind in settings_changes.KINDS:
                ids = [change_id for change_id in accept if kind_of(change_id) == kind]
                if not ids:
                    continue
                try:
                    plan = self._plan(waiting.document)
                except Exception as exc:  # noqa: BLE001 - each of the kind's changes is refused, and the rest go on
                    log.warning('The imported changes of kind %s could not be worked out (%s)', kind,
                                type(exc).__name__)
                    refused.extend({'id': change_id, 'reason': _('Error occurred.')} for change_id in ids)
                    continue
                for change_id in ids:
                    change = plan.change(change_id)
                    if change is None:
                        unchanged.append(change_id)
                    elif waiting.answered.get(change_id) != (change.action, change.named):
                        refused.append({'id': change_id, 'reason': _(
                            'This changed in Tureen since the import was listed: import the file again to see what it '
                            'would change now.')})
                    elif not change.importable:
                        refused.append({'id': change_id, 'reason': change.reason})
                    elif change.needs:
                        refused.append({'id': change_id, 'reason': settings_changes.needs_words(change.needs)})
                    else:
                        refused_why = self._applied(change, waiting.filename)
                        if refused_why is None:
                            applied.append(change_id)
                        else:
                            refused.append({'id': change_id, 'reason': refused_why})
        return self._out({'applied': applied, 'refused': refused, 'unchanged': unchanged})

    def _applied(self, change: settings_changes.Change, filename: str) -> Optional[str]:
        """Apply one change; None, or why it was refused: a call's own words, or general ones for anything else."""
        try:
            self._apply(change, filename)
        except (EngineError, SettingRefused) as exc:
            log.info('An imported change %s was refused', change.id)
            return str(exc) or _('Error occurred.')
        except Exception as exc:  # noqa: BLE001 - one change's fault refuses that change alone
            log.warning('An imported change %s failed (%s)', change.id, type(exc).__name__)
            return _('Error occurred.')
        return None

    # Applying a change, each through the call that makes it.

    def _apply(self, change: settings_changes.Change, filename: str) -> None:
        given = change.given
        if change.kind == 'host':
            if change.action == settings_changes.ADD:
                self.add_host(given)
            else:
                self.update_host(given)
        elif change.kind == 'server':
            if change.action == settings_changes.ADD:
                self.add_server(dict(given, importedFrom=filename))  # kept off, added by import
            else:
                self.update_server(given)
        elif change.kind == 'folder':
            if change.action == settings_changes.ADD:
                self._add_folder(own.params('folders/add', self._in(given)), 'import', filename)
            else:
                self.update_folder(given)
        elif change.kind == 'setting':
            self._setting_write(lambda: self.settings_store.set(given['key'], given['value'], given['profile'],
                                                                set_by='import', set_ref=filename), given['key'])
        elif change.kind == 'rule':
            try:  # an allow never takes a deny's place, should one have come since the change was worked out
                self.write(lambda: self.rule_store.add(**given, added_by='import', added_ref=filename,
                                                       keep_deny=True))
            except KeyError:
                raise HostNotFoundError(_('A host or a server this rule names was removed.')) from None
        elif change.kind == 'allowedModels':
            self._store_write(lambda: self.settings_store.set_allowed_models(
                given['profile'], given['entries'], added_by='import', added_ref=filename), given['profile'])
        else:
            self._apply_role(given)

    def _apply_role(self, given: dict) -> None:
        """A role: one not here is added, then bound as `roles/set` binds it; refused, it is removed again."""
        store = self.settings_store
        if given.get('add'):
            self._store_write(lambda: store.add_role(given['name'], given['kind']), given['name'])
        if 'model' not in given:
            return
        try:
            self.set_role({'name': given['name'], 'hostId': given['hostId'], 'model': given['model']})
        except BaseException:
            if given.get('add'):
                self._store_write(lambda: store.remove_role(given['name']), given['name'])
            raise
