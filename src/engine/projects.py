"""Tureen's own calls on projects (step 23, WP-432), as the engine makes them in process: listing and reading them, putting
one (new, or changing one by its id: renamed, archived, its folders or its collections) and deleting one. This is the record a
person makes (`project_store`), and no folder's own project, whose skills are read (`agent.project_skills`).

**Who may:** the window makes and changes them; a command lists and reads them, and may start a session in one; an outside MCP
client is told of none, and no session of its is in one. A session is moved by `sessions/update`, the window's alone for that.

**A folder** is checked as a path as `folders/add` checks one (`agent_folders.check_path`: refused with the same reasons, the
home folder without `homeConfirmed` among them) and kept by its real path. It is not granted, and no grant is looked for. One
the project has already is not looked at again, so that one gone since stands in the way of nothing.

**Deleting** one deletes no session, no draft and no collection, and with it go the notes kept for it (WP-438, `notes_store`) its plans (WP-465, `project_plan_store`) and its diagrams (WP-468, `project_diagram_store`). It is refused while a run that began in it is not finished,
wherever its session is now (`ProjectBusyError`, which names the runs): a run keeps to its project's rules to its end.

**Projects from folders used already** (WP-433): `projects/usedFolders` lists the working folders of the agents' sessions that are
in no project, and `projects/fromFolders` makes a project of each one chosen and moves those sessions into it, each folder in a
transaction of its own. The window's alone, both. Folders are told apart by their real paths, exactly: one inside another is
another. One that is not there any more may be a project's all the same, as it may stay one's.

**Defaults** (WP-436, `engine.project_defaults`): what a new session takes from the project, copied by the window as its tab opens.
They are the window's to put as the rest is, and grant nothing. A put changes the members it names.

**The second half of its page** (WP-441): `projects/overview`, the plans with a step left and what its runs cost, read from the store
alone; and `projects/repository`, its main folder's repository as the git tool finds it, a call of its own, for it starts a program.
Any caller may have the first; a command that an agent runs may not have the second (`calls.OWN_ACCESS`).

**Further folders and collections** (WP-449) are put whole, or by what is added and what is taken out, which is applied to those the
project has in the transaction that writes them: so two windows that each add one at the same moment both have it kept.

Each change is told to every listener of `listen_changes` as `notifications/projects/list_changed` with the project's id."""
import os
import time
import unicodedata
from gettext import gettext as _
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..agent import plan as plans
from ..agent.recipe import MOST_NAME
from .. import flatpak
from ..agent_folders import FolderRefused, check_path, located
from ..project_models import agreed_reads
from ..project_store import CollectionGone, NameTaken, PlanElsewhere, PlanGone, ProjectArchived, ProjectBusy, ProjectError, ProjectGone, further
from ..settings_registry import COMMAND_SECONDS, COMMAND_SECONDS_MAX
from ..tools.paths import run_folders, there
from ..tools.types import ToolError
from . import own
from . import records as rec
from . import project_defaults as defaults
from .errors import (ClientNotPermittedError, EngineError, KnowledgeNotFoundError, ProjectBusyError, ProjectNotFoundError,
                     ProjectPlanNotFoundError, ProjectPlanRefusedError, ProjectRefusedError, invalid)
from .folders import _refused as folder_refused
from .names import WINDOW
from .project_repository import Looks

# The longest a description may be, in characters, and how many folders a project may have beside its main one. Its name is
# as long as a saved agent's or a recipe's may be. The window's dialog holds what is typed to the same.
MOST_DESCRIPTION, MOST_FOLDERS = own.PROJECT_DESCRIPTION, own.PROJECT_FOLDERS


# The most folders `projects/usedFolders` gives, those used last, and `projects/fromFolders` takes.
MOST_USED = own.PROJECT_USED_FOLDERS
DAYS30 = 30 * 86400.0


def real_path(path: str) -> Optional[str]:
    """The real path of a session's folder; None for one that is no full path, which no run uses."""
    if not os.path.isabs(path):
        return None
    try:
        return located(path)[0]
    except (OSError, ValueError):
        return None


def name_of(folder: str, taken: set) -> str:
    """A name for a project of `folder`, from its last part, that fits (`check_words`) and is not in `taken`, names with case
    set aside, where it is put: `Notes`, else `Notes 2` and so on."""
    words = ' '.join(unicodedata.normalize('NFC', os.path.basename(folder)).split()) or folder
    name, number = words[:MOST_NAME].strip(), 1
    while name.casefold() in taken:
        number += 1
        name = f'{words[:MOST_NAME - len(str(number)) - 1].strip()} {number}'
    taken.add(name.casefold())
    return name


def row(found: dict, described: bool = True) -> dict:
    """A project as a list shows it, without its description where not `described`."""
    def when(value):
        return None if value is None else rec.timestamp(value)
    return {'id': found['id'], 'name': found['name'], **({'description': found['description']} if described else {}), 'folder': found['folder'],
            'folders': found['folders'], 'archivedAt': when(found['archived_at']), 'createdAt': when(found['created_at']),
            'updatedAt': when(found['updated_at']), 'lastActiveAt': when(found['last_active_at']),
            'collectionIds': found['collections'], 'waiting': found['waiting'], 'working': found['working']}


def whole(found: dict) -> dict:
    """A project with its defaults, and how much is in it: what a deletion leaves in none, and the `notes` the approval `rules`, the `plans` and the `diagrams` it takes."""
    return {**row(found), 'defaults': found['defaults'],
            'counts': {'sessions': found['sessions'], 'drafts': found['drafts'], 'collections': len(found['collections']),
                       'notes': found['notes'], 'rules': found['rules'], 'plans': found['plans'], 'diagrams': found['diagrams']}}


def unfinished_runs(runs: List[dict]) -> List[dict]:
    """The runs that a deletion is refused for (`project_store.unfinished`), as its error names them."""
    return [{'taskId': run['id'], 'contextId': run['session_id'], 'title': run['title'], 'kind': run['kind'], 'origin': run['origin'],
             'state': run['state'], 'paused': bool(run['paused'])} for run in runs]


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
            {'id': exc.id, 'runs': unfinished_runs(exc.runs)})
    if isinstance(exc, CollectionGone):
        return KnowledgeNotFoundError(_('The collection was deleted.'), {'collectionId': exc.id})
    if isinstance(exc, PlanGone):
        return ProjectPlanNotFoundError(_('There is no such plan.'), {'id': exc.id})
    if isinstance(exc, PlanElsewhere):
        return ProjectPlanRefusedError(_('A session works only on a plan of the project it is in.'), {'reason': 'elsewhere', 'id': exc.id})
    raise exc


def move_refusal(caller) -> Optional[ClientNotPermittedError]:
    """Why `caller` may not move a session to a project or out of one, or None when it may: a window alone may (in process,
    with no caller, the window's own engine), since a project decides what the session's runs may do."""
    if caller is None or caller.kind == WINDOW:
        return None
    return ClientNotPermittedError('Only the window may move a session to a project or out of one')


def plan_refusal(caller) -> Optional[ClientNotPermittedError]:
    """Why `caller` may not say which plan a session or a draft works on, or None when it may: a window alone, as `move_refusal` has it."""
    if caller is None or caller.kind == WINDOW:
        return None
    return ClientNotPermittedError('Only the window may say which plan of its project a session works on')


def _fault(field: str, words: str, reason: Optional[str] = None, **facts: Any) -> ProjectRefusedError:
    """A put refused at `field`; with `reason`, for a caller with words of its own, the `facts` go with it in `data`."""
    return ProjectRefusedError(words.format(field=field, **facts),
                               {'field': field, **({'reason': reason, **facts} if reason else {})})


def _taken(exc: NameTaken) -> ProjectRefusedError:
    return _fault('name', _('{field}: another project is named {name}.'), reason='taken', name=exc.name)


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
    _sessions_changed: Callable[[list], None]
    _agent_checked: Callable[..., list]
    _begin_search: Callable[..., Any]
    _end_search: Callable[..., None]

    def _init_projects(self) -> None:
        self._looks = Looks()

    def list_projects(self, params: Any = None, described: bool = True) -> dict:
        """`projects/list`: every project, the active ones by name and then the archived by name, case set aside: `{id, name,
        description, folder, folders, archivedAt, createdAt, updatedAt, lastActiveAt, collectionIds,
        waiting, working}`: when a session of it was last active, null for one with none; the collections in it, by their names; and how many of its sessions the history lists wait for
        the person, and how many work or are queued to. Without `described`, for a command Tureen's agent started
        (`calls.own_methods`), no `description`."""
        own.params('projects/list', self._in(params or {}))
        return self._out({'projects': [row(found, described) for found in self.project_store.projects()]})

    def get_project(self, params: Any, with_notes: bool = True) -> Optional[dict]:
        """`projects/get`: the project of `id`, or of `name` (case set aside), with its `defaults`, its `collectionIds` and
        its `counts` (`{sessions, drafts, collections, rules, notes, plans, diagrams}`: every session, a command's too, the drafts with no session, the
        project's approval rules, and its notes, its plans and its diagrams that are not removed, these three left out without `with_notes`: for a caller that may not list them, `calls.own_methods`,
        which is given no `description` either); null where there is none."""
        params = own.params('projects/get', self._in(params))
        found = self.project_store.get(params['id']) if 'id' in params else self.project_store.named(params['name'])
        project = None if found is None else whole(found)
        if project is not None and not with_notes:
            del project['counts']['notes'], project['counts']['plans'], project['counts']['diagrams'], project['description']
        return self._out(project)

    def project_overview(self, params: Any) -> dict:
        """`projects/overview`: `plans`, of the `own.PROJECT_PLANS` agents' sessions of the project last active those whose plan has a
        step left, that one first: `{contextId, title, done, steps}`; and `spending`, what the runs that began in the project cost
        (`run_costs`), those of the last thirty days (`days30`) and `all` still kept: the `cost` of the `known` among its `runs`, all that have
        ended, and how many are `unknown`, in whole or in part, or `onPlan`, on a ChatGPT plan, which has no price. Each is absent where there is
        none. It reads no run's log."""
        project_id, store = own.params('projects/overview', self._in(params))['id'], self.project_store
        if store.get(project_id) is None:
            raise refused(ProjectGone(project_id))
        answer: dict = {}
        found = []
        for session in store.newest_plans(project_id, own.PROJECT_PLANS):
            done, steps = plans.counted(plans.written(session['content']))
            if done < steps:
                found.append({'contextId': session['id'], 'title': session['title'], 'done': done, 'steps': steps})
        if found:
            answer['plans'] = found
        spent = [{'cost': each['known'], 'currency': 'USD', 'runs': each['runs'], 'known': each['priced'], 'unknown': each['unknown'],
                  'onPlan': each['on_plan']} for each in store.spending(project_id, (time.time() - DAYS30, None))]
        if spent[1]['runs']:
            answer['spending'] = {'days30': spent[0], 'all': spent[1]}
        return self._out(answer)

    def project_repository(self, params: Any) -> dict:
        """`projects/repository`: how the repository at the top of the project's main folder stands (`project_repository`): the
        `branch` it is on, null for none, git's own words of that (`head`), how many `files` are not committed, and the `names` of the first
        `own.PROJECT_FILES`; or `refused`, why the git tool does not work there, in its words. Nothing where the project has no main
        folder, the folder is gone or there is no repository at its top: no program is then started. It may take as long as a
        run's command, and is given up by `collections/cancelSearch` with the `searchId` it names."""
        return self._project_repository(params, None)

    def _project_repository(self, params: Any, owner: Any) -> dict:
        params = own.params('projects/repository', self._in(params))
        found = self.project_store.get(params['id'])
        if found is None:
            raise refused(ProjectGone(params['id']))
        tool: Any = self.context.tools.get('git') if self.context is not None else None
        folder, store = found['folder'], self.folder_store
        if folder is None or not hasattr(tool, 'standing'):
            return self._out({})
        folders = run_folders(folder, (), store.grants(), store.own(), store.workspace())
        if not tool.repository_at(folders):
            return self._out({})
        settings = {key: self.settings_store.resolve_global(key, 'tab').value for key in (COMMAND_SECONDS, COMMAND_SECONDS_MAX)}
        from ..tools import runner
        seconds = runner.limit(settings)
        cancel = self._begin_search(owner, params.get('searchId'))
        try:
            stands = self._looks.ask(folder, lambda stop: tool.standing(folders, seconds, stop), seconds, cancel)
        except ToolError as exc:
            return self._out({'refused': str(exc)})
        finally:
            self._end_search(owner, params.get('searchId'), cancel)
        return self._out({'branch': stands['branch'], 'head': stands['head'], 'files': len(stands['names']),
                          'names': stands['names'][:own.PROJECT_FILES]})

    def put_project(self, params: Any) -> dict:
        """`projects/put`: keep a project, new, or with `id` that one changed, where what is left out stays as it is;
        `{project, created}`. ProjectRefusedError, in words, for a name another has or one that does not fit, and for too many
        folders, `data.reason` `taken` and `data.name` the other's for a name; FolderRefusedError for a folder, `data.path` which; KnowledgeNotFoundError for a collection there is none of;
        ProjectNotFoundError for an id no project has. Of `defaults` only the members named are changed, null clearing one, and
        ProjectRefusedError names the one that does not fit; `defaultsWere` says what the caller read there, and where the project
        has another by now the put is refused, `data.reason` `changed`; `defaultsAgreed` names the models the person said yes to with what
        their hosts were then, and where one is not so now the put is refused, `data.reason` `moved` (`project_defaults`). Nothing is then kept.

        `folders` and `collectionIds` are all the project is to have. `removeFolders` and then `addFolders`, `removeCollectionIds` and then
        `addCollectionIds`, change those it has as this is written instead, and are refused (InvalidParamsError) beside the whole of the same. A
        folder to take out is named as the project has it. To add one that is there and to take out one that is not change nothing; the
        main folder is never among the further ones, so to add it, or one another window has just made it, changes nothing either."""
        params = own.params('projects/put', self._in(params))
        for every, parts in (('folders', ('addFolders', 'removeFolders')), ('collectionIds', ('addCollectionIds', 'removeCollectionIds'))):
            for part in parts:
                if every in params and part in params:
                    raise invalid(f'{part}: not beside {every}, which is the whole list', (part,))
        project_id, store = params.get('id'), self.project_store
        old = store.get(project_id) if project_id is not None else None
        if project_id is not None and old is None:
            raise refused(ProjectGone(project_id))
        if old is None and 'name' not in params:
            raise _fault('name', _('{field}: this field is needed.'))
        check_words(params)
        fields = {field: params[field] for field in ('name', 'description') if field in params}
        folder, folders = self._project_folders(params, old)
        fields.update(folder)

        def put(kept: dict) -> dict:
            defaults.unchanged(kept, params.get('defaultsWere') or {})
            return defaults.merged(kept, given or {})
        try:
            given = self._defaults_checked(params) if 'defaults' in params else None
            found, created = self.write(lambda: store.put(
                fields, project_id, params.get('archived'), params.get('collectionIds'),
                defaults=None if given is None else put, folders=folders,
                added=params.get('addCollectionIds', ()), removed=params.get('removeCollectionIds', ())))
        except defaults.DefaultsChanged as exc:
            raise ProjectRefusedError(str(exc), {'reason': 'changed', 'field': exc.field}) from None
        except defaults.DefaultsMoved as exc:
            raise ProjectRefusedError(str(exc), {'reason': 'moved', 'field': exc.field}) from None
        except defaults.DefaultsRefused as exc:
            raise ProjectRefusedError(str(exc), {'field': exc.field}) from None
        except NameTaken as exc:
            raise _taken(exc) from None
        except ProjectError as exc:
            raise refused(exc) from None
        self._changed(own.PROJECTS_CHANGED, {'projectIds': [found['id']]})
        return self._out({'project': whole(found), 'created': created})

    def _defaults_checked(self, params: dict) -> dict:
        """What a put gives of a project's defaults, checked, each model with its host's facts (`project_defaults.Checks`)."""
        agreed = params.get('defaultsAgreed')
        if agreed is not None and not agreed_reads(agreed):
            raise invalid('defaultsAgreed: a list of what was asked', ('defaultsAgreed',))
        return defaults.Checks(self.storage.get_host, self.settings_store.is_paid, self.agent_store.get,
                               lambda document, held: self._agent_checked(document, held=held),
                               self.settings_store.registry, agreed, params.get('defaultsWere')).read(params['defaults'])

    def _project_folder(self, path: str, home_confirmed: bool, used: bool = False) -> str:
        """The real path of a folder given for a project, checked. With `used`, one that `projects/usedFolders` gave: it is
        taken where it is not there any more, and refused (`moved`) where it leads elsewhere now than to itself, the folder
        the person was shown."""
        store = self.folder_store
        try:
            return check_path(path, home_confirmed, store.environ, store.data, workspace=store.workspace(), gone=used,
                              shown=path if used else None)
        except FolderRefused as exc:
            error = folder_refused(exc)
            error.data = {**(error.data or {}), 'path': exc.path or path}  # which of the folders given it was
            raise error from None

    def _project_folders(self, params: dict, old: Optional[dict]) -> Tuple[dict, Optional[Callable]]:
        """The `folder` a put gives, and what makes the further folders of the main one and those the project has as it is written
        (`ProjectDatabase.put`), None where the put names none: each by its real path, checked but where the project has it already."""
        kept = {old['folder'], *old['folders']} if old is not None else set()

        def real(path: str) -> str:
            return path if path in kept else self._project_folder(path, params.get('homeConfirmed') is True)
        fields: dict = {}
        if 'folder' in params:
            fields['folder'] = None if params['folder'] is None else real(params['folder'])
        if not {'folders', 'addFolders', 'removeFolders'} & set(params):
            return fields, None
        whole_list = 'folders' in params
        added, removed = [real(path) for path in params.get('folders', params.get('addFolders', ()))], params.get('removeFolders', ())

        def made(main: Optional[str], held: List[str]) -> List[str]:
            left = [] if whole_list else [path for path in held if path not in removed]
            found = further(main, [*left, *added])
            if len(found) > MOST_FOLDERS:
                raise _fault('folders', _('{field}: may hold at most {most} items.'), most=MOST_FOLDERS)
            return found
        return fields, made

    def used_folders(self, params: Any = None) -> dict:
        """`projects/usedFolders`: the working folders (`project_store`) of the agents' sessions that are in no project and may be
        put in one, the one used last first: `{folder, sessions, name, gone}`, its real path, how many sessions it has, a
        name no project and no other of the list has, and whether it is not there any more. The `MOST_USED` used last are
        given; `more` where there are others."""
        own.params('projects/usedFolders', self._in(params or {}))
        counts: Dict[str, int] = {}
        for found in self.project_store.folders_used():
            folder = real_path(found['folder'])
            if folder is not None:
                counts[folder] = counts.get(folder, 0) + found['sessions']
        taken = {project['name'].casefold() for project in self.project_store.projects()}
        return self._out({'folders': [{'folder': folder, 'sessions': sessions, 'name': name_of(folder, taken),
                                       'gone': self._folder_gone(folder)} for folder, sessions in list(counts.items())[:MOST_USED]],
                          'more': len(counts) > MOST_USED})

    def _folder_gone(self, folder: str) -> bool:
        """Whether there is no such folder. In the Flatpak one that is not granted may only be out of sight, and is not said
        to be gone."""
        found, opened = located(folder)
        return not there(opened or found) and not (flatpak.in_flatpak() and self.folder_store.holding(folder) is None)

    def projects_from_folders(self, params: Any) -> dict:
        """`projects/fromFolders`: for each of `folders` (`folder`, `name`, and `homeConfirmed` as `projects/put` has it), in a
        transaction of its own, a project made of that name with that main folder, and each agent's session moved into it
        that is in no project at that moment and works in that folder. Answers for each, in the order given: the `project` and
        how many `sessions` were moved, or why not (`refused`, an error's code, message and data, as `projects/put` refuses
        it, and `moved` for a folder that leads to another now), which leaves the others made. No folder is granted, and no run is changed."""
        given = own.params('projects/fromFolders', self._in(params))['folders']
        # Each folder's real path is looked up before the writer has anything to do, but for one first written meanwhile.
        real: Dict[str, Optional[str]] = {found['folder']: real_path(found['folder'])
                                          for found in self.project_store.folders_used()}
        answers = []
        for line in given:
            try:
                found, moved = self._project_of(line, real)
            except EngineError as exc:
                answers.append({'folder': line['folder'],
                                'refused': {'code': exc.code, 'message': exc.message, 'data': exc.data}})
                continue
            self._changed(own.PROJECTS_CHANGED, {'projectIds': [found['id']]})
            if moved:
                self._sessions_changed(moved)
            answers.append({'folder': line['folder'], 'project': whole(found), 'sessions': len(moved)})
        return self._out({'folders': answers})

    def _project_of(self, line: dict, real: Dict[str, Optional[str]]) -> tuple:
        """The project made of one line of `projects/fromFolders`, and the ids of the sessions moved into it."""
        check_words(line)
        folder = self._project_folder(line['folder'], line.get('homeConfirmed') is True, used=True)

        def holds(path: str) -> bool:
            if path not in real:
                real[path] = real_path(path)
            return real[path] == folder
        try:
            return self.write(lambda: self.project_store.make_of_folder({'name': line['name'], 'folder': folder}, holds))
        except NameTaken as exc:
            raise _taken(exc) from None

    def delete_project(self, params: Any) -> dict:
        """`projects/delete`: forget a project; whether there was one. Its sessions, drafts and runs are then in none, and its
        collections stay in the library; the notes kept for it, its approval rules, its plans and its diagrams are deleted with it. ProjectBusyError, `data.runs` naming them, while runs that began in it are not
        finished. The sessions that were in it are told as changed."""
        project_id = own.params('projects/delete', self._in(params))['id']
        store, rules = self.project_store, self.rule_store
        try:  # one job of the one writer, so that no session comes in or goes in between
            sessions, found, gone, planned, drawn, deleted = self.write(lambda: (
                store.sessions_in(project_id), store.get(project_id), [str(row['id']) for row in rules.rules(project_id=project_id)],
                self.project_plan_store.ids(project_id), self.project_diagram_store.names(project_id),
                store.delete(project_id)))
        except ProjectError as exc:
            raise refused(exc) from None
        if deleted:
            self._changed(own.PROJECTS_CHANGED, {'projectIds': [project_id]})
            if sessions:
                self._sessions_changed(sessions)
            if planned:
                self._changed(own.PROJECT_PLANS_CHANGED, {'projectId': project_id, 'planIds': planned})
            if drawn:
                self._changed(own.PROJECT_DIAGRAMS_CHANGED, {'projectId': project_id, 'names': drawn})
            if found is not None and found['notes']:
                self._changed(own.NOTES_CHANGED, {})
            if gone:
                self._changed(own.SETTINGS_CHANGED, {'rules': gone})
        return self._out({'deleted': deleted})
