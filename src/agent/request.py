"""What a client sends to start an agent's run: its request record and message. Pure, and light enough for the
window to import: nothing of the executor, the providers or the stores."""
import uuid
from typing import Iterable, Optional

from ..engine import events as ev
from ..engine import records as rec

KIND = 'agent'


def request_record(target: Optional[dict] = None, system: Optional[str] = None, thinking=None,
                   tools: Optional[Iterable[str]] = None, preset: Optional[str] = None) -> dict:
    """The request record of an agent's run: the orchestrator's `target` (`records.target`), or none for the role
    `orchestrator`'s; `system`, the editable part of the system prompt in place of the preset's setting; `tools`, the
    names of the tools switched on, and `preset` (`presets.PRESETS`). What it leaves out of the last three is the
    session's, else the preset's."""
    return rec.request_record(KIND, target=target, system=system, thinking=thinking,
                              tools=None if tools is None else list(tools), preset=preset)


def request_message(prompt: str, context_id=None, message_id=None, draft: Optional[tuple] = None,
                    session_settings: Optional[dict] = None) -> dict:
    """The message that starts an agent's run: the task, in the user's words; `draft`, the (id, revision) of the
    draft it was written in, which the run consumes; `session_settings`, the settings of the session it makes."""
    return rec.message(message_id or str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part(prompt)], context_id=context_id,
                       metadata=rec.start_metadata(draft, session_settings))


def send_params(prompt: str, target: Optional[dict] = None, system: Optional[str] = None, thinking=None,
                context_id=None, tools: Optional[Iterable[str]] = None, preset: Optional[str] = None,
                draft: Optional[tuple] = None, session_settings: Optional[dict] = None) -> dict:
    """`SendMessage` params that start an agent on `prompt` in the session `context_id`, or in a new one; one that
    makes its session may give it its settings (`session_settings`, as `sessions/update` takes them), the session
    layer of its first run."""
    return rec.send_params(request_message(prompt, context_id, draft=draft, session_settings=session_settings),
                           request_record(target, system, thinking, tools, preset))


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
