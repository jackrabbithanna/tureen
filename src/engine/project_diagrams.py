"""Tureen's own calls on the named diagrams of a project (step 25, WP-468), as the engine makes them in process: listing and reading them, and the
person's removing of one (`project_diagram_store`, where the rules are). A session's are `sessions/diagrams` and `sessions/diagram`, which never give a
project's: whoever shows a session's document looks for a name among the session's and then asks here (`named_diagrams`).

**Who may:** the window alone, each of them, and it alone is told of a change (`calls`), as it is of a plan's.

**A change is told** as `notifications/projectDiagrams/changed`, with the project's id and the names: one drawn, drawn again or removed, those a
session's plan brought, and all of a project that is deleted. It is a notice of its own, not the plans': nothing a list of plans or a run's preview shows has changed with a
diagram, and a window reads again only the diagrams it shows."""
from typing import Any, List

from ..project_store import ProjectGone
from . import own
from . import records as rec
from .projects import refused


def version_row(found: dict) -> dict:
    """A version of a project's diagram from its row, its source where the row has it. Who wrote it is there as long as the session and the run are."""
    made = {'name': found['name'], 'version': found['version'], 'at': rec.timestamp(found['at']), 'title': found['title'], 'size': found['size'],
            'author': found['author'], 'seen': found['seen'],
            **{name: found[key] for name, key in (('contextId', 'session_id'), ('taskId', 'run_id')) if found[key] is not None}}
    if found['agent_id']:
        made['by'] = {'id': found['agent_id'], **({'name': found['agent_name']} if found['agent_name'] else {})}
    return dict(made, source=found['source']) if 'source' in found else made


class ProjectDiagramCalls(own.Part):
    """The engine's calls on the named diagrams of a project (`Engine` is made of this)."""

    def _diagrams_changed(self, project_id: str, names: List[str]) -> None:
        """Tell the windows that the project's diagrams of these names changed; nothing for none."""
        if names:
            self._changed(own.PROJECT_DIAGRAMS_CHANGED, {'projectId': project_id, 'names': names})

    def list_project_diagrams(self, params: Any) -> dict:
        """`projectDiagrams/list`: the diagrams of the project `projectId` that are not removed, by name: each its `id`, `name`, the `title` and the number of its
        newest `version`, the `versions` kept, newest first and without their sources, and the `plans` that show it in the newest version of their document or in the approved one:
        `{id, number, name, approved}`, `approved` the version of the diagram the plan's approval names, null for none."""
        project_id, store = own.params('projectDiagrams/list', self._in(params))['projectId'], self.project_diagram_store
        with self.connections.connection() as conn:
            conn.execute('BEGIN')  # one state of the diagrams and of the plans
            if self.project_store.get(project_id) is None:
                raise refused(ProjectGone(project_id))
            listed, plans = store.listed(project_id), store.shown_by(project_id)
        return self._out({'diagrams': [
            {'id': found['id'], 'name': found['name'], 'title': found['title'], 'version': found['version'],
             'versions': [version_row(each) for each in found['versions']], 'plans': plans.get(found['name'], [])} for found in listed]})

    def get_project_diagram(self, params: Any) -> dict:
        """`projectDiagrams/get`: a diagram by its `id`, or by `projectId` and `name`: its newest version, or the one numbered `version`, with its source (`diagram`; null for none, and with no
        number where it was removed), every version kept without its source (`versions`), newest first, one that removed it with the size 0, and its `id`, null where the
        project never had one. A version that an approval names is there also where the diagram was removed since."""
        params = own.params('projectDiagrams/get', self._in(params))
        with self.connections.connection() as conn:
            conn.execute('BEGIN')  # one state of the version and of the list
            found, versions = self.project_diagram_store.get(params, params.get('version'))
        return self._out({'id': versions[0]['id'] if versions else None, 'diagram': None if found is None else version_row(found),
                          'versions': [version_row(each) for each in versions]})

    def remove_project_diagram(self, params: Any) -> dict:
        """`projectDiagrams/remove`: remove the diagram of `id`, the person's doing: a version with no source, after which an approval still shows the one it names and no run counts as the one that made it. `{removed, plans}`: whether there was one
        to remove, and the plans that show it, as the list has them. A version an unfinished run has read or written is kept, whatever its age."""
        diagram_id, store = own.params('projectDiagrams/remove', self._in(params))['id'], self.project_diagram_store
        found = self.write(lambda: store.remove(diagram_id, self.plan_work_store.diagram_in_use(diagram_id)))
        if found is None:
            return self._out({'removed': False, 'plans': []})
        self._diagrams_changed(found['project_id'], [found['name']])
        return self._out({'removed': True, 'plans': store.shown_by(found['project_id']).get(found['name'], [])})


__all__ = ['ProjectDiagramCalls', 'version_row']
