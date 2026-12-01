"""What a tool is, what it is handed and what it returns. Every source of tools builds on these."""
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Union

# The risk classes: what a call may do. A tool gives one for each call, and the policy asks by class.
READ = 'read'
WRITE = 'write'
EXECUTE = 'execute'
NETWORK = 'network'
PAID = 'paid'
RISKS = (READ, WRITE, EXECUTE, NETWORK, PAID)


@dataclass(frozen=True)
class Risk:
    """A call's risk with what the policy needs beside its class. `always_ask` marks a call no setting, rule or
    answer in the run may let through unasked (a private address); `site` is the host name a call reaches, kept in
    lower case, for a `site` rule and the option that writes one. `host_id` and `model` are the host and model the
    call will use, both or neither: what allowed models and `tool` rules are checked against."""
    risk_class: str
    always_ask: bool = False
    site: Optional[str] = None
    host_id: Optional[str] = None
    model: Optional[str] = None

    def __post_init__(self):
        if self.risk_class not in RISKS:
            raise ValueError(f'Unknown risk class {self.risk_class!r}')
        if not isinstance(self.always_ask, bool):
            raise ValueError('always_ask is true or false')
        if self.site is not None:
            if not isinstance(self.site, str) or not self.site.strip():
                raise ValueError('A site is a host name')
            object.__setattr__(self, 'site', self.site.strip().lower())
        if (self.host_id is None) != (self.model is None):
            raise ValueError('A call names a host and a model, or neither')
        if self.host_id is not None and not all(isinstance(v, str) and v for v in (self.host_id, self.model)):
            raise ValueError('A host and a model are named by non-empty strings')


def as_risk(value: Union[str, Risk]) -> Risk:
    """What `Tool.risk` gave, as a `Risk`: a class alone, or a `Risk`. ValueError for anything else."""
    if isinstance(value, Risk):
        return value
    if isinstance(value, str):
        return Risk(value)
    raise ValueError(f'Not a risk: {value!r}')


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

    def risk(self, args: dict, ctx: ToolContext) -> Union[str, Risk]:
        """The risk of this call: its class, one of `RISKS`, or a `Risk` where the call is always asked about or
        reaches a site. `as_risk` reads either."""
        raise NotImplementedError

    def run(self, args: dict, ctx: ToolContext, cancel: Any) -> ToolResult:
        """Do the call. `cancel` is the run's stop: a `Gio.Cancellable`, or anything with `is_cancelled()`."""
        raise NotImplementedError
