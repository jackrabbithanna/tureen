"""What a tool is, what it is handed and what it returns. Every source of tools builds on these."""
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

# The risk classes: what a call may do. A tool gives one for each call, and the policy asks by class.
READ = 'read'
WRITE = 'write'
EXECUTE = 'execute'
NETWORK = 'network'
PAID = 'paid'
RISKS = (READ, WRITE, EXECUTE, NETWORK, PAID)

# The kinds of artifact a tool makes; a tool that makes none has the kind None.
ARTIFACT_KINDS = ('text', 'decision', 'image', 'passages')


@dataclass
class ToolResult:
    """The one result every tool returns. The model sees `summary` and `structured`, the timeline `content`
    (MCP content parts), an MCP client `content`, `structured` and whether there is an `error`."""
    artifact: Optional[str] = None  # the handle of what was stored, 'image#3'
    content: list = field(default_factory=list)
    structured: Optional[dict] = None
    summary: str = ''  # short, for a model; never base64
    host: str = ''
    model: str = ''
    cost: Optional[float] = None  # where the host reports it
    elapsed_seconds: float = 0.0
    error: Optional[str] = None  # words a model can read; is_error in MCP


@dataclass
class ToolContext:
    """What a tool is handed for a call. Each part may be absent, as in a test."""
    profile: Optional[str] = None
    session_id: Optional[str] = None
    run_id: Optional[str] = None
    settings: Optional[dict] = None  # the run's resolved settings
    services: Any = None  # the app's services
    store_artifact: Optional[Callable[..., Any]] = None  # stores what a tool made and gives its handle


class Tool:
    """One tool. A subclass sets the attributes and gives `risk` and `run`.

    `title` is translated, for the timeline and the approval card; `description` is for the model and is not.
    `input_schema` is a JSON Schema of object type; `output_schema`, when set, is one too. `kind` is the kind
    of artifact the tool makes (`ARTIFACT_KINDS`), or None."""
    name: str = ''
    title: str = ''
    description: str = ''
    input_schema: dict = {}
    output_schema: Optional[dict] = None
    kind: Optional[str] = None

    def risk(self, args: dict, ctx: ToolContext) -> str:
        """The risk class of this call, one of `RISKS`."""
        raise NotImplementedError

    def run(self, args: dict, ctx: ToolContext, cancel: Any) -> ToolResult:
        """Do the call. `cancel` is the run's stop: a `Gio.Cancellable`, or anything with `is_cancelled()`."""
        raise NotImplementedError
