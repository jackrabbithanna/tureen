"""Tureen's own calls on projects (step 23, WP-432), as the engine makes them in process: listing and reading them, putting
one (new, or changing one by its id: renamed, archived, its folders or its collections) and deleting one. This is the record a
person makes (`project_store`), and no folder's own project, whose skills are read (`agent.project_skills`).

**Who may:** the window makes and changes them; a command lists and reads them, and may start a session in one; an outside MCP
client is told of none, and no session of its is in one. A session is moved by `sessions/update`, the window's alone for that.

**A folder** is checked as a path as `folders/add` checks one (`agent_folders.check_path`: refused with the same reasons, the
home folder without `homeConfirmed` among them) and kept by its real path. It is not granted, and no grant is looked for. One
the project has already is not looked at again, so that one gone since stands in the way of nothing.

**Deleting** one deletes no session, no draft and no collection. It is refused while a run that began in it is not finished,
wherever its session is now (`ProjectBusyError`, which names the runs): a run keeps to its project's rules to its end.

Each change is told to every listener of `listen_changes` as `notifications/projects/list_changed` with the project's id."""
import unicodedata
from gettext import gettext as _
from typing import Any, List, Optional

from ..agent.recipe import MOST_NAME
from ..agent_folders import FolderRefused, check_path
from ..project_store import CollectionGone, NameTaken, ProjectArchived, ProjectBusy, ProjectError, ProjectGone, further
from . import own
from . import records as rec
from .errors import (ClientNotPermittedError, EngineError, KnowledgeNotFoundError, ProjectBusyError, ProjectNotFoundError,
                     ProjectRefusedError)
from .folders import _refused as folder_refused
from .names import WINDOW

# The longest a description may be, in characters, and how many folders a project may have beside its main one. Its name is
# as long as a saved agent's or a recipe's may be. The window's dialog holds what is typed to the same.
MOST_DESCRIPTION, MOST_FOLDERS = own.PROJECT_DESCRIPTION, own.PROJECT_FOLDERS


def row(found: dict) -> dict:
    """A project as a list shows it."""
    def when(value):
        return None if value is None else rec.timestamp(value)
    return {'id': found['id'], 'name': found['name'], 'description': found['description'], 'folder': found['folder'],
            'folders': found['folders'], 'archivedAt': when(found['archived_at']), 'createdAt': when(found['created_at']),
            'updatedAt': when(found['updated_at']), 'lastActiveAt': when(found['last_active_at'])}


def whole(found: dict) -> dict:
    """A project with its defaults, its collections, and how much is in it: what a deletion leaves in none."""
    return {**row(found), 'defaults': found['defaults'], 'collectionIds': found['collections'],
            'counts': {'sessions': found['sessions'], 'drafts': found['drafts'], 'collections': len(found['collections'])}}


def refused(exc: ProjectError) -> EngineError:
    """What the store refused, as a call says it."""
    if isinstance(exc, ProjectGone):
        return ProjectNotFoundError(_('There is no such project.'), {'id': exc.id})
    if isinstance(exc, ProjectArchived):
        return ProjectRefusedError(_('The project {name} is archived. Make it active again first.').format(name=exc.name),
                                   {'reason': 'archived', 'id': exc.id})
    if isinstance(exc, ProjectBusy):
        return ProjectBusyError(
            _('Runs that began in this project are not finished, so it cannot be deleted yet. You can archive it instead.'),
            {'id': exc.id, 'runs': [{'taskId': run['id'], 'contextId': run['session_id'], 'title': run['title'],
                                     'kind': run['kind'], 'origin': run['origin'], 'state': run['state']} for run in exc.runs]})
    if isinstance(exc, CollectionGone):
        return KnowledgeNotFoundError(_('The collection was deleted.'), {'collectionId': exc.id})
    raise exc


def move_refusal(caller) -> Optional[ClientNotPermittedError]:
    """Why `caller` may not move a session to a project or out of one, or None when it may: a window alone may (in process,
    with no caller, the window's own engine), since a project decides what the session's runs may do."""
    if caller is None or caller.kind == WINDOW:
        return None
    return ClientNotPermittedError('Only the window may move a session to a project or out of one')


def _fault(field: str, words: str, reason: Optional[str] = None, **facts: Any) -> ProjectRefusedError:
    """A put refused at `field`; with `reason`, for a caller with words of its own, the `facts` go with it in `data`."""
    return ProjectRefusedError(words.format(field=field, **facts),
                               {'field': field, **({'reason': reason, **facts} if reason else {})})


def check_words(given: dict) -> None:
    """The name and the description a put gives, held to what a saved agent's are; ProjectRefusedError naming the field."""
    name = given.get('name')
    if name is not None:
        if not name.strip():
            raise _fault('name', _('{field}: must not be empty.'))
        if len(name.splitlines()) > 1 or name.splitlines()[0] != name:
            raise _fault('name', _('{field}: must be one line.'))
        if len(name) > MOST_NAME:
            raise _fault('name', _('{field}: must hold at most {most} characters.'), most=MOST_NAME)
        if name != name.strip():
            raise _fault('name', _('{field}: must not begin or end with a space.'))
        if unicodedata.normalize('NFC', name) != name:
            raise _fault('name', _('{field}: is not in Unicode’s composed form (NFC). Save it again as NFC.'))
    if len(given.get('description', '')) > MOST_DESCRIPTION:
        raise _fault('description', _('{field}: must hold at most {most} characters.'), most=MOST_DESCRIPTION)


class ProjectCalls(own.Part):
    """The engine's calls on projects (`Engine` is made of this)."""

    def list_projects(self, params: Any = None) -> dict:
        """`projects/list`: every project, the active ones by name and then the archived by name, case set aside: `{id, name,
        description, folder, folders, archivedAt, createdAt, updatedAt, lastActiveAt}`, the last when a session of it was last
        active, null for one with none."""
        own.params('projects/list', self._in(params or {}))
        return self._out({'projects': [row(found) for found in self.project_store.projects()]})

    def get_project(self, params: Any) -> Optional[dict]:
        """`projects/get`: the project of `id`, or of `name` (case set aside), with its `defaults`, its `collectionIds` and
        its `counts` (`{sessions, drafts, collections}`: every session, a command's too, and the drafts with no session); null
        where there is none."""
        params = own.params('projects/get', self._in(params))
        found = self.project_store.get(params['id']) if 'id' in params else self.project_store.named(params['name'])
        return self._out(None if found is None else whole(found))

    def put_project(self, params: Any) -> dict:
        """`projects/put`: keep a project, new, or with `id` that one changed, where what is left out stays as it is;
        `{project, created}`. ProjectRefusedError, in words, for a name another has or one that does not fit, and for too many
        folders, `data.reason` `taken` and `data.name` the other's for a name; FolderRefusedError for a folder, `data.path` which; KnowledgeNotFoundError for a collection there is none of;
        ProjectNotFoundError for an id no project has. Nothing is then kept."""
        params = own.params('projects/put', self._in(params))
        project_id, store = params.get('id'), self.project_store
        old = store.get(project_id) if project_id is not None else None
        if project_id is not None and old is None:
            raise refused(ProjectGone(project_id))
        if old is None and 'name' not in params:
            raise _fault('name', _('{field}: this field is needed.'))
        check_words(params)
        fields = {field: params[field] for field in ('name', 'description') if field in params}
        fields.update(self._project_folders(params, old))
        try:
            found, created = self.write(lambda: store.put(fields, project_id, params.get('archived'),
                                                          params.get('collectionIds')))
        except NameTaken as exc:
            raise _fault('name', _('{field}: another project is named {name}.'), reason='taken', name=exc.name) from None
        except ProjectError as exc:
            raise refused(exc) from None
        self._changed(own.PROJECTS_CHANGED, {'projectIds': [found['id']]})
        return self._out({'project': whole(found), 'created': created})

    def _project_folders(self, params: dict, old: Optional[dict]) -> dict:
        """The `folder` and `folders` a put gives, each by its real path, checked but where the project has it already."""
        kept = {old['folder'], *old['folders']} if old is not None else set()
        store = self.folder_store

        def real(path: str) -> str:
            if path in kept:
                return path
            try:
                return check_path(path, params.get('homeConfirmed') is True, store.environ, store.data,
                                  workspace=store.workspace())
            except FolderRefused as exc:
                error = folder_refused(exc)
                error.data = {**(error.data or {}), 'path': exc.path or path}  # which of the put's folders it was
                raise error from None
        fields: dict = {}
        if 'folder' in params:
            fields['folder'] = None if params['folder'] is None else real(params['folder'])
        if 'folders' in params:
            main = fields['folder'] if 'folder' in fields else old['folder'] if old is not None else None
            found: List[str] = further(main, [real(path) for path in params['folders']])
            if len(found) > MOST_FOLDERS:
                raise _fault('folders', _('{field}: may hold at most {most} items.'), most=MOST_FOLDERS)
            fields['folders'] = found
        return fields

    def delete_project(self, params: Any) -> dict:
        """`projects/delete`: forget a project; whether there was one. Its sessions, drafts and runs are then in none, and its
        collections stay in the library. ProjectBusyError, `data.runs` naming them, while runs that began in it are not
        finished."""
        project_id = own.params('projects/delete', self._in(params))['id']
        try:
            deleted = bool(self.write(lambda: self.project_store.delete(project_id)))
        except ProjectError as exc:
            raise refused(exc) from None
        if deleted:
            self._changed(own.PROJECTS_CHANGED, {'projectIds': [project_id]})
        return self._out({'deleted': deleted})
