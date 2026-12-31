"""Tureen's own calls on the plans of a project (step 25, WP-465), as the engine makes them in process: listing and reading them,
making, renaming, finishing and deleting one, its versions read, written and restored, and the person's approval of one
(`project_plan_store`, where the rules are, and `plan_sections`). Nothing here is a session's own plan (`sessions/planDocument`).

**Who may:** the window alone, each of them, and it alone is told of a change (`calls`). What the calls write is the person's.

**A text** is cleaned as a session's plan document is (`agent.plan.cleaned`) and written with the number of the version it was made from: where
another has been written since, nothing is, and the refusal says which and whose, so that no text is lost. A text that is there already is no conflict.

**A section for every agent** is added by the name it has in a kept version, which the window lists (`projectPlans/version`), and taken
out as it is kept. Whether the newest version has it still is worked out as the plan is read.

Each change is told to the windows as `notifications/projectPlans/list_changed`, with the project's id and the plans': also where a session begins to
work on one or no longer does (`sessions/update`), and where they went with their project. That a session was made or deleted is the sessions' notice."""
from gettext import gettext as _
from typing import Any, Callable, List, Optional

from ..agent.plan import cleaned
from ..plan_sections import FOUND, Sections
from ..project_plan_store import MOST_PLANS, PERSON, PlanBusy, TooManyPlans, VersionEmpty, VersionGone
from ..project_store import PlanGone, ProjectError, ProjectGone
from ..run_store import MOST_DOCUMENT_BYTES, DocumentTooLarge
from ..store_common import NameTaken
from . import own
from . import records as rec
from .errors import EngineError, ProjectPlanBusyError, ProjectPlanRefusedError, ProjectRefusedError, invalid
from .projects import check_words, refused as project_refused, unfinished_runs


class NewerVersion(Exception):
    """The newest version is another than the one a text was made from: `newest`, its row."""

    def __init__(self, newest: dict):
        super().__init__(newest['version'])
        self.newest = newest


def _when(value: Optional[float]) -> Optional[str]:
    return None if value is None else rec.timestamp(value)


def version_row(found: dict) -> dict:
    """A version, without its text."""
    return {'version': found['version'], 'at': rec.timestamp(found['at']), 'size': found['size'], 'author': found['author'],
            'seen': found['seen'], 'links': found['links'],
            **{name: found[key] for name, key in (('fileName', 'file_name'), ('contextId', 'session_id'), ('taskId', 'run_id'))
               if found[key] is not None}}


def row(found: dict) -> dict:
    """A plan as a list shows it."""
    newest, approved = found['newest'], found['approved']
    return {'id': found['id'], 'projectId': found['project_id'], 'number': found['number'], 'name': found['name'],
            'createdAt': rec.timestamp(found['created_at']), 'updatedAt': rec.timestamp(found['updated_at']),
            'finishedAt': _when(found['finished_at']),
            'newest': None if newest is None else {**newest, 'at': rec.timestamp(newest['at'])},
            'approved': None if approved is None else {**approved, 'at': rec.timestamp(approved['at'])}, 'sessions': found['sessions']}


def refused(exc: Exception) -> EngineError:
    """What the store refused, as a call says it."""
    if isinstance(exc, NameTaken):
        return ProjectPlanRefusedError(_('Another plan of this project is named {name}.').format(name=exc.name),
                                       {'field': 'name', 'reason': 'taken', 'name': exc.name})
    if isinstance(exc, TooManyPlans):
        return ProjectPlanRefusedError(_('This project has {most} plans that are not finished, which is the most it may have. Mark one as '
                                         'finished or delete one first.').format(most=MOST_PLANS), {'reason': 'many', 'most': MOST_PLANS})
    if isinstance(exc, DocumentTooLarge):
        return ProjectPlanRefusedError(
            _('This plan would be {size} bytes long, and a plan may have at most {most}, so nothing was saved. Move some of its sections to a '
              'plan of their own, and link to that from this one, as plan:N with its number.').format(size=exc.size, most=MOST_DOCUMENT_BYTES),
            {'field': 'text', 'reason': 'long', 'size': exc.size, 'most': MOST_DOCUMENT_BYTES})
    if isinstance(exc, NewerVersion):
        newest = version_row(exc.newest)
        return ProjectPlanRefusedError(_('Version {version} of this plan was written since, so nothing was saved.').format(version=newest['version']),
                                       {'reason': 'newer', 'newest': newest})
    if isinstance(exc, VersionGone):
        return ProjectPlanRefusedError(_('This version is no longer kept.'), {'reason': 'versionGone', 'version': exc.version})
    if isinstance(exc, VersionEmpty):
        return ProjectPlanRefusedError(_('The plan was cleared in this version, so it has no text.'),
                                       {'reason': 'versionEmpty', 'version': exc.version})
    if isinstance(exc, PlanBusy):
        return ProjectPlanBusyError(_('Runs that work on this plan are not finished, so it cannot be deleted yet. You can mark it as finished '
                                      'instead.'), {'id': exc.id, 'runs': unfinished_runs(exc.runs)})
    if isinstance(exc, ProjectError):
        return project_refused(exc)
    raise exc


# What the store and the calls refuse with.
REFUSALS = (ProjectError, NameTaken, DocumentTooLarge, NewerVersion)


class ProjectPlanCalls(own.Part):
    """The engine's calls on the plans of a project (`Engine` is made of this)."""
    _sessions_changed: Callable[[list], None]

    def _plans_changed(self, project_id: str, plan_ids: List[str]) -> None:
        """Tell the windows that these plans of the project changed; nothing for none."""
        if plan_ids:
            self._changed(own.PROJECT_PLANS_CHANGED, {'projectId': project_id, 'planIds': plan_ids})

    def _write_plan(self, job: Callable[[], Any]) -> Any:
        try:
            return self.write(job)
        except REFUSALS as exc:
            raise refused(exc) from None

    def _whole_plan(self, plan_id: str) -> dict:
        """A plan as `projectPlans/get` gives it; the plan's own refusal where it is gone."""
        with self.connections.connection() as conn:
            conn.execute('BEGIN')  # one state of the plan and of its newest text
            store = self.project_plan_store
            found = store.get(plan_id)
            if found is None:
                raise refused(PlanGone(plan_id))
            newest = store.version(plan_id) if found['marked'] else None
        marks = []
        if found['marked']:
            sections = Sections(newest['text'] if newest is not None else '')
            for kept in found['marked']:
                state, section = sections.find(kept)
                marks.append({'section': kept, 'state': state,
                              **({'name': section.name, 'tokens': section.tokens} if section is not None and state == FOUND else {})})
        return {**row(found), 'everyAgent': marks, 'linksTo': found['links_to'], 'linkedFrom': found['linked_from'],
                'versions': [version_row(each) for each in found['versions']]}

    def list_project_plans(self, params: Any) -> dict:
        """`projectPlans/list`: the plans of the project `projectId`, those that are not finished first, by their numbers, without a text: each its
        `id`, `number`, `name`, when it was made, changed and finished (`finishedAt`, null for not), the `newest` version's `{version, at, size}`, null for
        none, the approval (`approved`: `{version, at, diagrams, tasks}`, null for none), and how many `sessions` work on it."""
        project_id = own.params('projectPlans/list', self._in(params))['projectId']
        if self.project_store.get(project_id) is None:
            raise project_refused(ProjectGone(project_id))
        return self._out({'plans': [row(found) for found in self.project_plan_store.plans(project_id)]})

    def get_project_plan(self, params: Any) -> dict:
        """`projectPlans/get`: a plan as the list has it, with its `versions` kept, newest first and without their texts; its sections for every agent
        (`everyAgent`), each as it is kept (`section`) and its `state` in the newest version, `found` with its `name` and `tokens` there, `gone`, or `lost`
        where it can no longer be told apart; and the plans its newest version links to and those that lead to it (`linksTo`, `linkedFrom`).
        ProjectPlanNotFoundError where there is none."""
        return self._out(self._whole_plan(own.params('projectPlans/get', self._in(params))['id']))

    def put_project_plan(self, params: Any) -> dict:
        """`projectPlans/put`: make a plan of the project `projectId`, by `name`; or change the one of `id`: its `name`, whether it is `finished`, and its
        sections for every agent: those to take out, as `projectPlans/get` gave them (`removeEveryAgent`), and then those to add, by their `names` in a
        `version` (`addEveryAgent`). `{plan, created}`. ProjectPlanRefusedError, in words, for a name that does not fit or that another plan of
        the project has, a finished one too, and for more plans that are not finished than a project may have; nothing is then kept."""
        params = own.params('projectPlans/put', self._in(params))
        try:
            check_words(params)
        except ProjectRefusedError as exc:
            raise ProjectPlanRefusedError(exc.message, exc.data) from None
        store, plan_id = self.project_plan_store, params.get('id')
        if plan_id is None:
            made = self._write_plan(lambda: store.make(params['projectId'], params['name']))
        else:
            made = plan_id
            added = self._sections_named(plan_id, params['addEveryAgent']) if 'addEveryAgent' in params else lambda _marks: []
            self._write_plan(lambda: store.change(plan_id, params.get('name'), params.get('finished'), added, params.get('removeEveryAgent', ())))
        plan = self._whole_plan(made)
        self._plans_changed(plan['projectId'], [made])
        return self._out({'plan': plan, 'created': plan_id is None})

    def _sections_named(self, plan_id: str, given: dict) -> Callable[[List[dict]], List[dict]]:
        """What gives, for the marks there are, those to add to them (`ProjectPlanDatabase.change`): the sections of a version by their names in it, each as
        it is kept, without those that a mark stands for already."""
        found = self.project_plan_store.version(plan_id, given['version'])
        if found is None:
            raise refused(PlanGone(plan_id) if self.project_plan_store.get(plan_id) is None else VersionGone(given['version']))
        sections, chosen = Sections(found['text']), []
        for name in given['names']:
            section = sections.named(name)
            if section is None:
                raise invalid(f'addEveryAgent: version {given["version"]} has no section {name!r}', ('addEveryAgent', 'names'))
            chosen.append(section)

        def added(marks: List[dict]) -> List[dict]:
            marked = [sections.find(each)[1] for each in marks]  # one may be kept in another form, from before another section was alike
            return [sections.keep(section) for section in chosen if section not in marked]
        return added

    def delete_project_plan(self, params: Any) -> dict:
        """`projectPlans/delete`: delete a plan with its versions; whether there was one. The sessions that worked on it work on none and are told as changed,
        and the links to it stay as words. ProjectPlanBusyError, `data.runs` naming them, while runs that work on it are not finished."""
        plan_id, store = own.params('projectPlans/delete', self._in(params))['id'], self.project_plan_store
        found, sessions, deleted = self._write_plan(lambda: (store.get(plan_id), store.sessions_on(plan_id), store.delete(plan_id)))
        if deleted:
            self._plans_changed(found['project_id'], [plan_id])
            if sessions:
                self._sessions_changed(sessions)
        return self._out({'deleted': deleted})

    def project_plan_version(self, params: Any) -> Optional[dict]:
        """`projectPlans/version`: a version of a plan, the newest without `version`: its `text`, and the list of its `sections` in their order (`plan_sections`),
        each its heading's `level`, `words` and `name`, and about how many `tokens` it has with the smaller ones in it; what stands before the first heading is
        one of level 0 with no name. Null where that version is not kept, or the plan has none."""
        params = own.params('projectPlans/version', self._in(params))
        store = self.project_plan_store
        found = store.version(params['id'], params.get('version'))
        if found is None:
            if store.get(params['id']) is None:
                raise refused(PlanGone(params['id']))
            return self._out(None)
        return self._out({**version_row(found), 'text': found['text'], 'sections': [
            {'level': each.level, 'words': each.words, 'name': each.name, 'tokens': each.tokens} for each in Sections(found['text']).all]})

    def write_plan_version(self, params: Any) -> dict:
        """`projectPlans/write`: write the person's `text` as the plan's next version, made `from` the version of that number, null for none. `{version, written}`: that
        version, or the newest with nothing written where it has the same text. ProjectPlanRefusedError, in words: `data.reason` `newer`, with the `newest`
        version, where another was written since; and `long`, with both figures."""
        params = own.params('projectPlans/write', self._in(params))
        plan_id, text, made_from = params['id'], cleaned(params['text']), params['from']

        def make(newest: Optional[dict]) -> str:
            number = newest['version'] if newest is not None else None
            if made_from is not None and made_from > (number or 0):
                raise invalid(f'from: the plan has no version {made_from}', ('from',))
            if newest is not None and number != made_from and newest['text'] != text:
                raise NewerVersion(newest)
            return text
        return self._version_written(plan_id, lambda: self.project_plan_store.write(plan_id, make, PERSON))

    def restore_plan_version(self, params: Any) -> dict:
        """`projectPlans/restore`: write the text of a kept `version` again as the newest, the person's own; as `projectPlans/write` answers. ProjectPlanRefusedError
        where it is not kept or has no text."""
        params = own.params('projectPlans/restore', self._in(params))
        return self._version_written(params['id'], lambda: self.project_plan_store.restore(params['id'], params['version']))

    def _version_written(self, plan_id: str, job: Callable[[], tuple]) -> dict:
        store = self.project_plan_store
        (version, written), project_id = self._write_plan(lambda: (job(), store.project_of(plan_id)))
        if written:
            self._plans_changed(project_id, [plan_id])
        return self._out({'version': None if version is None else version_row(version), 'written': written})

    def approve_plan_version(self, params: Any) -> dict:
        """`projectPlans/approve`: keep the person's approval of a `version`, in place of the one there was; the plan, as the list has it. ProjectPlanRefusedError where
        the version is not kept or has no text."""
        params = own.params('projectPlans/approve', self._in(params))
        return self._approval(params['id'], lambda: self.project_plan_store.approve(params['id'], params['version']))

    def take_back_plan_version(self, params: Any) -> dict:
        """`projectPlans/takeBack`: take the approval back, also where there is none; the plan, as the list has it."""
        plan_id = own.params('projectPlans/takeBack', self._in(params))['id']
        return self._approval(plan_id, lambda: self.project_plan_store.take_back(plan_id))

    def _approval(self, plan_id: str, job: Callable[[], Any]) -> dict:
        _done, found = self._write_plan(lambda: (job(), self.project_plan_store.get(plan_id)))
        self._plans_changed(found['project_id'], [plan_id])
        return self._out({'plan': row(found)})


__all__ = ['ProjectPlanCalls', 'refused', 'row', 'version_row']
