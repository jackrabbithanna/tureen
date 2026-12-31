"""The skills of a run's project (step 13, WP-302): whether an agent's run reads those of its working folder's repository
(`skills.project` finds them), asked about once and kept on the folder's grant, as its instructions file is
(`agent.instructions`, this question's sibling). No widgets.

**The decision** (`decide`), by the run's first agent alone, in a stretch before the run's first request, once the model is
known to call tools: the log has it already (this question asked, or the run's list), nothing more; the working folder's
grant (`agent_folders`' `skills`) `yes` or `no`, nothing asked; `ask`, or a folder granted for the run alone (a command's
`runGrants`, which has no row), the project looked through and, where it has a skill that would be offered, asked about
where somebody can answer (`instructions.asks`), else not read and nothing kept.

**The question** (`question`) is a `tureen:question` with two options, `READ` and `SKIP`, of the kinds the question about the
instructions file has; Tureen's member `skills` names the working folder, the first `NAMED` skills by name and how many
more there are. A run that asks about both asks in one stop: the stretch ends with both questions (`agent.loop`), and the
next takes up each answer by its own. An answer is kept on the grant where there is a row; one that is neither option, or
none, is `SKIP` for this run and keeps nothing.

**Read** (`Project.read`), they are in the run's list, taken in the stretch that makes its first request and never before
the question is answered: the project is looked through then, and what is found is offered first among the skills of one
name (`skills.offered`). A run's own answer, not to read them, holds for the run whatever the grant says by then; the
grant's `no` holds whatever the run was answered.

**Since** (`Project.off`, `Project.holds`): each tool of skills asks, at each call, whether the grant's switch is still `yes`,
and reads a project's skill only where its folder still ends inside the granted folder; and each contained command, before
it is shown one (`Project.reach`, `agent.skill_scripts`). A run's own grant has no switch to change. No row of the skills'
table is a project's skill's, and none is asked for.

**A place skills are kept in outside a project is never its folder of skills,** though the granted folder holds it (the home
folder granted whole, with its `.agents/skills`; a further folder of the setting as it is now): those skills go by the
person's word on each."""
import logging
import os
from dataclasses import dataclass
from gettext import gettext as _
from typing import Any, Callable, Iterable, Optional

from ..cli.output import clean
from ..engine import events as ev
from ..skills import project
from ..skills.words import NAMED, named
from ..tools import paths
from . import instructions, skill_list

log = logging.getLogger(__name__)

# The granted folder's switch (`agent_folders.SKILLS`): asked, read, not read.
ASK, YES, NO = 'ask', 'yes', 'no'
# Tureen's member on the question, and its two options.
KEY = 'skills'
READ, SKIP = 'read_skills', 'skip_skills'


@dataclass(frozen=True)
class Held:
    """The working folder of a run and the grant that holds it as they are now: where the project's skills may lie, the
    grant's row (None for a run's own grant), and whether the run was granted the folder for itself alone."""
    working: str
    reach: project.Reach
    row: Optional[dict]
    own: bool


class Project:
    """The project of the run whose record is `request`; `store` is the granted folders' (`AgentFolderDatabase`, None
    where there is none) and `places` gives the places skills are kept in outside a project, as given and as each ends
    (`tools.executor.Executor.skill_places`), both read at each question asked of it."""

    def __init__(self, request: dict, store: Any, places: Callable[[], tuple]):
        self.request, self.store, self.places = request, store, places

    def held(self) -> Optional[Held]:
        """None for a run with no working folder, or one that no grant holds."""
        folder, store = self.request.get('folder'), self.store
        if not isinstance(folder, str) or not os.path.isabs(folder):
            return None
        try:
            working = paths.resolve(folder)
        except paths.PathError:
            return None
        given = self.request.get('runGrants')
        grants = paths.with_run_grants(store.grants() if store is not None else (), given)
        holders = [grant for grant in grants if paths.within(working, grant.path)]
        if not holders:
            return None
        grant = max(holders, key=lambda grant: len(grant.path))
        row = store.get(grant.folder_id) if grant.folder_id is not None else None
        if row is None and grant.folder_id is not None:
            return None  # forgotten just now
        reach = project.Reach(grant.path, store.own() if store is not None else (),
                              store.workspace() if store is not None else None,
                              tuple(bare for each in grants for bare in each.bare), self.places())
        return Held(working, reach, row, any(paths.within(working, each.path)
                                             for each in paths.with_run_grants((), given)))

    @staticmethod
    def _on(held: Optional[Held]) -> bool:
        if held is None:
            return False
        return held.row is None or held.row['skills'] == YES or held.own and held.row['skills'] == ASK

    def reach(self) -> Optional[project.Reach]:
        """Where the project's skills may lie now; None where they are no longer read (see the module)."""
        held = self.held()
        return held.reach if held is not None and self._on(held) else None

    def off(self) -> bool:
        """Whether the project's skills are no longer read (see the module)."""
        return self.reach() is None

    def holds(self, path: str) -> bool:
        """Whether a path with no link in it is one a skill of the project may be at now."""
        held = self.held()
        return held is not None and held.reach.holds(path)

    def read(self, history: Iterable[dict]) -> Optional[project.Project]:
        """What the project has, looked through now, where the run reads it: by its answer in the log's events `history`
        and by the grant; else None."""
        held, answer = self.held(), answer_of(history)
        if held is None or not self._on(held) or answer not in (None, READ):
            return None
        if answer is None and (held.row is None or held.row['skills'] != YES):
            return None
        return project.find(held.working, held.reach)


def _ours(item: dict) -> dict:
    return (item.get('metadata') or {}).get(ev.TUREEN) or {}


def answer_of(history: Iterable[dict]) -> Optional[str]:
    """What this question was answered in the run's log: `READ` or `SKIP`, empty for neither; None where it was never
    asked."""
    asked, answer = None, None
    for event in history:
        if event.get('type') == ev.RUN_FINISHED:
            outcome = event.get('outcome')
            items = outcome.get('interrupts') or () if isinstance(outcome, dict) \
                and outcome.get('type') == 'interrupt' else ()
            asked = next((item.get('id') for item in items if isinstance(_ours(item).get(KEY), dict)), None)
            answer = '' if asked is not None else answer
        elif event.get('type') == ev.RUN_STARTED and asked is not None:
            entry: dict = next((entry for entry in event['input'].get('resume') or ()
                                if entry.get('interruptId') == asked), {})
            payload = entry.get('payload')
            choice = payload.get('optionId') if entry.get('status') == ev.RESOLVED and isinstance(payload, dict) else None
            answer, asked = choice if choice in (READ, SKIP) else '', None
    return answer


def answered(context) -> bool:
    """Whether this stretch answers the question, or was left without an answer to it."""
    return any(isinstance(_ours(item).get(KEY), dict) for item in context.asked())


def question_words(folder: str, names: list, granted: Optional[str]) -> str:
    """The question's words for the skills `names` of the project in `folder`; `granted` as
    `instructions.question_words`'."""
    # Translators: {0} is a folder, {1} the names of skills with commas between them.
    said = _('{0} has skills its project wrote for agents: {1}. An agent may follow what they say, and their scripts are '
             'files of the project, which run as its other commands do. Offer them to this run?').format(
                 folder, named(names))
    kept = instructions.kept_words(folder, granted)
    return f'{said} {kept}' if kept else said


def question(context, folder: str, names: list, granted: Optional[str]) -> dict:
    """The interrupt that asks whether to read the project's skills, `names` in order; `granted` the path of the grant's
    row that keeps the answer, None for a run's own grant."""
    kept_here = granted is not None
    options = [ev.permission_option(READ, _('Read Them'), ev.ALLOW_ALWAYS if kept_here else ev.ALLOW_ONCE),
               ev.permission_option(SKIP, _('Do Not Read Them'), ev.REJECT_ALWAYS if kept_here else ev.REJECT_ONCE)]
    schema = {'type': 'object', 'required': ['optionId'], 'additionalProperties': False,
              'properties': {'optionId': {'enum': [READ, SKIP]}}}
    member = {'folder': folder, 'names': [clean(name) for name in names[:NAMED]], 'more': max(len(names) - NAMED, 0)}
    return context.interrupt(ev.QUESTION, question_words(folder, names, granted), response_schema=schema,
                             options=options, metadata={KEY: member})


def decide(context, of: Project) -> Optional[dict]:
    """The decision as the run's first agent makes it before the run's first request (see the module): the question that
    ends the stretch, or None where nothing is asked. An answer this stretch brings is kept on the grant."""
    history = [event for _sequence, event in context.history()]
    held = of.held()
    if held is None or skill_list.kept(history) is not None:
        return None
    answer = answer_of(history)
    if answer is not None:
        if answer and held.row is not None and answered(context):
            folder_id = held.row['id']
            try:
                context.store(lambda: of.store.keep_skills(folder_id, YES if answer == READ else NO))
            except Exception:
                log.exception('The answer about the project’s skills of run %s could not be kept', context.task_id)
        return None
    names = _asked_about(context, held)
    return question(context, held.working, names, held.row['path'] if held.row is not None else None) if names else None


def _asked_about(context, held: Held) -> list:
    """The names of the project's skills a run with no answer yet asks about, in order; [] where it asks nothing."""
    if held.row is not None and held.row['skills'] != ASK or not instructions.asks(context):
        return []
    try:
        found = project.find(held.working, held.reach)
    except Exception:
        log.exception('The project’s skills of run %s could not be looked for', context.task_id)
        return []
    return sorted(each.skill.name for each in found.skills)


def asks_first(context, of: Project) -> bool:
    """Whether a run that would begin now would ask about the project's skills, for the preview of what it sends
    (`agent.preview`), by the same switch and the same look."""
    held = of.held()
    return held is not None and bool(_asked_about(context, held))


__all__ = ['ASK', 'KEY', 'NAMED', 'NO', 'Project', 'READ', 'SKIP', 'YES', 'answer_of', 'answered', 'asks_first', 'decide', 'named',
           'question', 'question_words']
