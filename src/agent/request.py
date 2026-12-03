"""What a client sends to start an agent's run: its request record and message. Pure, and light enough for the
window to import: nothing of the executor, the providers or the stores."""
import uuid
from typing import Optional

from ..engine import records as rec

KIND = 'agent'


def request_record(target: Optional[dict] = None, system: Optional[str] = None, thinking=None) -> dict:
    """The request record of an agent's run: the orchestrator's `target` (`records.target`), or none for the role
    `orchestrator`'s; `system`, the editable part of the system prompt in place of `agent.system_prompt`."""
    return rec.request_record(KIND, target=target, system=system, thinking=thinking)


def request_message(prompt: str, context_id=None, message_id=None) -> dict:
    """The message that starts an agent's run: the task, in the user's words."""
    return rec.message(message_id or str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part(prompt)], context_id=context_id)


def send_params(prompt: str, target: Optional[dict] = None, system: Optional[str] = None, thinking=None,
                context_id=None) -> dict:
    """`SendMessage` params that start an agent on `prompt` in the session `context_id`, or in a new one."""
    return rec.send_params(request_message(prompt, context_id), request_record(target, system, thinking))
