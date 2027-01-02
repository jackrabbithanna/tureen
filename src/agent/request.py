"""What a client sends to start an agent's run, or a recipe's: its request record and message. Pure, and light enough
for the window to import: nothing of the executor, the providers or the stores."""
import uuid
from typing import Iterable, Optional, Sequence

from ..engine import events as ev
from ..engine import records as rec

KIND = 'agent'
RECIPE = 'recipe'


def request_record(target: Optional[dict] = None, system: Optional[str] = None, thinking=None,
                   tools: Optional[Iterable[str]] = None, folder: Optional[str] = None,
                   allowed_folders: Optional[Iterable[str]] = None,
                   agent_recipes: Optional[Iterable[str]] = None, skills: Optional[dict] = None,
                   load_skills: Optional[Iterable[str]] = None, speed: Optional[str] = None,
                   verbosity: Optional[str] = None, memory: Optional[dict] = None) -> dict:
    """The request record of an agent's run: the orchestrator's `target` (`records.target`), or none for the role
    `orchestrator`'s; `system`, the editable part of the system prompt in place of the setting's; `tools`, the names
    of the tools switched on; `folder`, the working folder, which a run with the tools for files and commands needs,
    and `allowed_folders`, its further folders; `agent_recipes`, the ids of the saved prompt recipes its sub-agents may
    run (WP-261); `thinking`, one of `records.is_thinking`, `default` for the model's own whatever the session keeps;
    `skills`, whether it has skills and what is chosen for each (`skill_choice`, WP-303);
    `load_skills`, the names of skills loaded for this run alone (WP-304), which no session keeps; `speed`, `fast`, or
    None, which is the session's and then Standard; `verbosity`, how full its replies are to be, or None, the session's
    and then Automatic; `memory`, `{"on": False}` for a run with no notes (`agent.notes`, WP-374). What it leaves out of these is the session's, else the default (no recipe, skills on, the setting's memory); the two
    folders' fields go together, so `allowed_folders` empty and no `folder` is a run in no folder, whatever the session
    keeps."""
    return rec.request_record(KIND, target=target, system=system, thinking=thinking,
                              tools=None if tools is None else list(tools), folder=folder,
                              allowed_folders=None if allowed_folders is None else list(allowed_folders),
                              agent_recipes=None if agent_recipes is None else list(agent_recipes), skills=skills,
                              load_skills=list(load_skills) if load_skills else None, speed=speed, verbosity=verbosity,
                              memory=memory)


def request_message(prompt: str, context_id=None, message_id=None, draft: Optional[tuple] = None,
                    session_settings: Optional[dict] = None, project_id: Optional[str] = None, task_revision: Optional[int] = None,
                    carried: Sequence[int] = ()) -> dict:
    """The message that starts an agent's run: the task, in the user's words; `draft`, the (id, revision) of the
    draft it was written in, which the run consumes; `session_settings`, the settings of the session it makes,
    and `project_id` the project it is put in; `task_revision`, of its session's task of a project's plan, as its tab shows it; `carried`, the ids of the
    comments on a plan that it was made of."""
    return rec.message(message_id or str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part(prompt)], context_id=context_id,
                       metadata=rec.start_metadata(draft, session_settings, project_id, task_revision, carried))


def send_params(prompt: str, target: Optional[dict] = None, system: Optional[str] = None, thinking=None,
                context_id=None, tools: Optional[Iterable[str]] = None,
                draft: Optional[tuple] = None, session_settings: Optional[dict] = None,
                folder: Optional[str] = None, allowed_folders: Optional[Iterable[str]] = None,
                agent_recipes: Optional[Iterable[str]] = None, skills: Optional[dict] = None,
                load_skills: Optional[Iterable[str]] = None, speed: Optional[str] = None,
                verbosity: Optional[str] = None, memory: Optional[dict] = None,
                project_id: Optional[str] = None, task_revision: Optional[int] = None, carried: Sequence[int] = ()) -> dict:
    """`SendMessage` params that start an agent on `prompt` in the session `context_id`, or in a new one; one that
    makes its session may give it its settings (`session_settings`, as `sessions/update` takes them), the session
    layer of its first run, and its project (`project_id`). `task_revision` and `carried`: see `request_message`."""
    return rec.send_params(request_message(prompt, context_id, draft=draft, session_settings=session_settings,
                                           project_id=project_id, task_revision=task_revision, carried=carried),
                           request_record(target, system, thinking, tools, folder, allowed_folders, agent_recipes,
                                          skills, load_skills, speed, verbosity, memory))


def recipe_record(recipe_id: Optional[str] = None, name: Optional[str] = None, document: Optional[dict] = None,
                  values: Optional[dict] = None, folder: Optional[str] = None,
                  allowed_folders: Optional[Iterable[str]] = None) -> dict:
    """The request record of a recipe's run (`agent.player`): a stored recipe by its id or its name, or a `document`
    carried whole (exactly one), and its variables' `values`; a file variable's is `attachment#k`, the k-th file of
    the message (`recipe_message`). The run of a recipe that works in a folder is given its working `folder` and its
    further `allowed_folders` here, never by the recipe."""
    return rec.request_record(RECIPE, recipe_id=recipe_id, recipe_name=name, document=document, values=values,
                              folder=folder, allowed_folders=None if allowed_folders is None else list(allowed_folders))


def recipe_message(files: Iterable[dict] = (), context_id=None, message_id=None,
                   session_settings: Optional[dict] = None, project_id: Optional[str] = None) -> dict:
    """The message that starts a recipe's run: `files`, the parts its file variables name (`records.raw_part` or
    `url_part`, in order: the first is `attachment#1`). Its text is the daemon's to write (the recipe's name, or its
    prompt filled)."""
    return rec.message(message_id or str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part(RECIPE), *files],
                       context_id=context_id, metadata=rec.start_metadata(None, session_settings, project_id))


def recipe_params(recipe_id: Optional[str] = None, name: Optional[str] = None, document: Optional[dict] = None,
                  values: Optional[dict] = None, files: Iterable[dict] = (), context_id=None,
                  session_settings: Optional[dict] = None, folder: Optional[str] = None,
                  allowed_folders: Optional[Iterable[str]] = None, project_id: Optional[str] = None) -> dict:
    """`SendMessage` params that run a recipe in the session `context_id`, or in a new agent's session; a recipe that
    works in a folder in `folder`, with `allowed_folders` beside it; a new session in the project
    `project_id`."""
    return rec.send_params(recipe_message(files, context_id, session_settings=session_settings, project_id=project_id),
                           recipe_record(recipe_id, name, document, values, folder, allowed_folders))


def steer_params(task_id: str, context_id: str, text: str) -> dict:
    """`SendMessage` params that tell a working agent's run something: the orchestrator is given it, as the user's,
    at the safe point between turns."""
    return rec.send_params(rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part(text)],
                                       context_id=context_id, task_id=task_id))


def pause_answer_params(task_id: str, interrupt_id: str, generation: int) -> dict:
    """`SendMessage` params that answer a paused run's interrupt (`tureen:paused`) `resolved`, which carries it on
    from its log; a paused run is stopped with `CancelTask`, as a waiting one is. Sent with the run's `generation`,
    so an answer to a run that has moved on since is refused."""
    entry = ev.resume_entry(interrupt_id, ev.RESOLVED)
    return rec.send_params(rec.resume_message(str(uuid.uuid4()), task_id, [entry]),
                           if_generation_match=int(generation))
