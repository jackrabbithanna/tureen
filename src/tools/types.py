"""What a tool is, what it is handed and what it returns. Every source of tools builds on these."""
import json
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Optional, Union

from .paths import Folders, Where

# The risk classes: what a call may do. A tool gives one for each call, and the policy asks by class.
READ = 'read'
WRITE = 'write'
EXECUTE = 'execute'
NETWORK = 'network'
PAID = 'paid'
RISKS = (READ, WRITE, EXECUTE, NETWORK, PAID)
# The `role` argument of Tureen's own tools that ask a model (conductor.md, its version 1): a tool whose schema's
# `role` is this one names a role by it (`agent.saving` keeps it as one of a recipe's roles).
ROLE = {'type': 'string', 'description': 'Role whose bound model does this, such as writer or judge.'}


@dataclass(frozen=True)
class Script:
    """What a command names of the run's loaded skills whose scripts may run (`Risk.script`, step 13, WP-301): the skill
    and the path as named that mark the call (`skill`, `path`: the first named that is a script, else the first file,
    else the first path); that file's real path, None where it is no regular file; whether it is a script; and how many
    more files of such skills the command names."""
    skill: str
    path: str
    file: Optional[str] = None
    is_script: bool = False
    more: int = 0

    def facts(self) -> dict:
        """What the call's question and its result keep of it."""
        return {'skill': self.skill, 'script': self.path, 'isScript': self.is_script, 'moreFiles': self.more}


@dataclass(frozen=True)
class Risk:
    """A call's risk with what the policy needs beside its class. `always_ask` marks a call no setting, rule or
    answer in the run may let through unasked (a private address); `site` is the host name a call reaches, kept in
    lower case, for a `site` rule and the option that writes one. `host_id` and `model` are the host and model the
    call will use, both or neither: what allowed models and `tool` rules are checked against.

    An OS tool's call says where it works (step 7, WP-172). `where` is the path a file tool's call names, as
    `ToolContext.folders.where` found it (`paths.Where`: inside a granted folder with its trust level, or outside, and
    whether protected); for a command, the folder it runs in, which the policy does not weigh. `command` is the command
    line a call runs (class `execute`), `contained` whether it runs in the sandbox, and `network` whether the
    sandbox's network is on for it (its folder's switch); both are false for a call that runs no command. The policy
    reads the rest from them: the blocked list, the unasked list and the prefix rules from the line
    (`tools.commands`), the trust level and the protected paths from `where`. `ask_every` marks a call asked about
    every time, offered once or no, unless it was typed: what a path outside the folders is, set by a tool for what
    the policy cannot see (a secret file inside a folder, a listed command whose operand lies outside); `risk` or
    `confirm` may set it. `ask_words` says why, in words a person reads, where that is not a file that holds secrets
    (the git tool's `restore`, WP-178): its question asks to change the path and says them.

    `reaches` marks a write that also reaches the network (the git tool's `pull`, WP-179): its folder's trust level
    alone does not let it through, `--yes` must name the network too, and an answer covers it only from a call that
    also reaches.

    `names` is every path an OS tool's call names, as checked, where `where` is not all of them: `grep`'s several
    `paths`, or a read-only git call's working folder, where `where` may be a file it names. The executor orders a
    reply's calls by them with `where` (`executor._waits_for`); the policy never reads them, they are in no log,
    interrupt or rule, and they take no part in comparing two risks.

    `unasked` marks a call of the class `read` that the policy lets run unasked once the limits have been met, whatever
    the profile and the asking (`policy.BY_RUNNING`): a look at, or a stop of, a command its run keeps running (the
    `command` tool's wait, read and stop, WP-266), and a call of the tools of skills (`agent.skill_tools`, WP-299). It is counted toward Maximum tool calls and meets the limits as any
    call; a switched-off tool and a deny rule refuse it as any. It takes no part in comparing two risks.

    `carried` is what a tool's `confirm` worked out and `run` must use (`ToolContext.risk`), as `fetch_url` carries
    the addresses it checked: the executor and the policy never read it, it is in no log, interrupt or rule, and it
    takes no part in comparing two risks.

    `changes` marks a call that changes something though its class is neither `write` nor `paid`: the git tool's
    `fetch` and `push`, which change the repository's references or a remote's (step 12, WP-285). The policy refuses it
    while the run plans first (`policy.PLANNING`) and reads it nowhere else; it is in no log, interrupt or rule, and it
    takes no part in comparing two risks.

    `script` is what a command names of a loaded skill whose scripts may run (`Script`): the call's question, its
    result and its card say so. It changes no verdict of the policy, which reads it only to offer no answer that lasts
    where it asks, and it takes no part in comparing two risks.

    `named` is the name a call gave its model where the model it will ask is another, the one near name its host lists
    (`tools.tureen`, WP-276): `model` is the model asked, which the policy, the rules and the question go by. The
    question says the name given, and the result keeps it (`namedModel`); it is in no rule, and it takes no part in
    comparing two risks.

    `reads` is the outside MCP server a call of a tool of Tureen's own asks (`Reads`; `read_resource`, step 17, WP-366), a
    call of the class `network` alone: the policy goes by that server's trust level as it does for a tool of the
    server's, and the rules, the answers and the question are for that server.

    `keeps` marks a call that keeps something for later sessions (`Keeps`; `add_to_collection`, step 17, WP-370), a call of
    the class `write` alone: the policy asks about it whatever `approval.write`, `--yes`, a rule or a typed call would
    allow, and an answer "for this run" covers the same tool keeping in the same place alone. One marked `always_ask` too is
    offered once or no.

    `plan` marks a call that changes a plan of the run's project (`PlanChange`, step 25, WP-466), a call of the class `write`
    alone: the policy goes by `approval.project_plans` and by what the call would change, and a yes for one plan covers the
    run's later changes of that plan by either tool, and nothing else. It marks a call that draws a named diagram of the
    project too (WP-468), whose yes covers diagrams alone (`PlanChange.covered`)."""
    risk_class: str
    always_ask: bool = False
    site: Optional[str] = None
    host_id: Optional[str] = None
    model: Optional[str] = None
    where: Optional[Where] = None
    command: Optional[str] = None
    contained: bool = False
    network: bool = False
    ask_every: bool = False
    reaches: bool = False
    ask_words: Optional[str] = field(default=None, compare=False)
    names: tuple = field(default=(), compare=False)
    unasked: bool = field(default=False, compare=False)
    carried: Any = field(default=None, compare=False, repr=False)
    named: Optional[str] = field(default=None, compare=False)
    changes: bool = field(default=False, compare=False)
    script: Optional[Script] = field(default=None, compare=False, repr=False)
    reads: Optional['Reads'] = None
    keeps: Optional['Keeps'] = None
    plan: Optional['PlanChange'] = None

    def __post_init__(self):
        if self.risk_class not in RISKS:
            raise ValueError(f'Unknown risk class {self.risk_class!r}')
        if not isinstance(self.always_ask, bool):
            raise ValueError('always_ask is true or false')
        if self.site is not None:
            if not isinstance(self.site, str) or not self.site.strip():
                raise ValueError('A site is a host name')
            object.__setattr__(self, 'site', self.site.strip().lower())
        if self.named is not None and (not isinstance(self.named, str) or not self.named or self.model is None):
            raise ValueError('A name given is a non-empty string, beside the model asked')
        if (self.host_id is None) != (self.model is None):
            raise ValueError('A call names a host and a model, or neither')
        if self.host_id is not None and not all(isinstance(v, str) and v for v in (self.host_id, self.model)):
            raise ValueError('A host and a model are named by non-empty strings')
        if self.where is not None and not isinstance(self.where, Where):
            raise ValueError('Where a call works is a paths.Where')
        if not (isinstance(self.contained, bool) and isinstance(self.network, bool)):
            raise ValueError('contained and network are true or false')
        if not isinstance(self.ask_every, bool):
            raise ValueError('ask_every is true or false')
        if not isinstance(self.changes, bool) or self.changes and (self.risk_class in (WRITE, PAID) or self.unasked):
            raise ValueError('changes is for a call of a class that is neither write nor paid, and never unasked')
        if not isinstance(self.unasked, bool) or self.unasked and (self.risk_class != READ or self.always_ask
                                                                     or self.ask_every):
            raise ValueError('unasked is for a read alone, and never with always_ask or ask_every')
        if not isinstance(self.names, tuple) or not all(isinstance(name, str) and name for name in self.names):
            raise ValueError('The paths a call names are a tuple of paths')
        if not isinstance(self.reaches, bool) or self.reaches and (self.risk_class != WRITE or self.command is not None):
            raise ValueError('Only a write that runs no command reaches the network besides')
        if self.command is None:
            if self.contained or self.network:
                raise ValueError('Only a command runs contained or with the network')
        elif not isinstance(self.command, str) or not self.command.strip() or self.risk_class != EXECUTE:
            raise ValueError('A command is a line of text, run by a call of the class execute')
        if self.script is not None and (self.command is None or not isinstance(self.script, Script)):
            raise ValueError('Only a command names the script of a skill')
        if self.reads is not None and (self.risk_class != NETWORK or not isinstance(self.reads, Reads)):
            raise ValueError('Only a call that reaches the network reads from an outside server')
        if self.keeps is not None and (self.risk_class != WRITE or not isinstance(self.keeps, Keeps)
                                       or self.where is not None):
            raise ValueError('Only a write that names no path of its own keeps something for later')
        if self.plan is not None and (self.risk_class != WRITE or not isinstance(self.plan, PlanChange) or self.reaches
                                      or self.always_ask or self.ask_every or self.where is not None or self.keeps is not None):
            raise ValueError('Only a write that says nothing else of where it works changes a project\'s plan')


@dataclass(frozen=True)
class Reads:
    """The outside MCP server a call of `read_resource` asks: its id and its name, its trust level as the call is checked
    (`policy.TRUST`; None where it could not be read, which asks), and the address to open as a person is shown it, None
    for a list."""
    server_id: str
    server: str
    trust: Optional[str] = field(default=None, compare=False)
    address: Optional[str] = None


@dataclass(frozen=True)
class Keeps:
    """Where a call keeps something that outlives its run: `into`, the key an answer "for this run" covers beside the tool (a
    collection's id, the folder a note is for); `name`, what a person calls that place; and `path`, the file it takes in, resolved, or None: a file
    that is another by the time a question is answered is asked about again."""
    into: str
    name: str = field(default='', compare=False)
    path: Optional[str] = None

    def __post_init__(self):
        if not isinstance(self.into, str) or not self.into:
            raise ValueError('What is kept is kept somewhere')


# What `PlanChange.diagram` is for every diagram the run itself makes, in place of an id, and what the key of a yes for diagrams begins with.
MADE, DIAGRAM = 'made', 'diagram'


@dataclass(frozen=True)
class PlanChange:
    """What a call would change of a plan of the run's project (`Risk.plan`): `project`, the project's id; `plan`, the plan's, None
    for one the call itself makes, which has none before it ran; `name`, what a person calls the plan. `marks` says that the call
    marks a task's status, `results` that it gives one a result, `words` that it changes anything else: the document, a task's
    words, its place, its section, a new task, one taken out or brought back, a plan made. `asks` is a hash of what the call would
    do, by which a call taken up after its question is known for the one that was shown.

    `diagram` says that the call changes no plan but a named diagram of the project (WP-468), always its words: the id of one that
    was there before the run, or `MADE` for one this run makes or made; `plan` is None then, and `name` the diagram's. `again` says that
    the call would draw one the person removed: no earlier yes covers it, one for the same id neither, and the yes to it covers the later versions."""
    project: str
    plan: Optional[str]
    name: str = field(default='', compare=False)
    marks: bool = False
    results: bool = False
    words: bool = False
    asks: str = ''
    diagram: Optional[str] = None
    again: bool = False

    def __post_init__(self):
        if not isinstance(self.project, str) or not self.project or self.plan is not None and not (
                isinstance(self.plan, str) and self.plan):
            raise ValueError('A plan is one of a project, named by its id')
        if not (self.marks or self.results or self.words) or self.plan is None and not self.words:
            raise ValueError('A call that changes a plan changes something of it')
        if self.diagram is not None and (not isinstance(self.diagram, str) or not self.diagram or self.plan is not None or self.marks or self.results):
            raise ValueError('A call that draws a diagram changes no plan')
        if self.again and self.diagram in (None, MADE):
            raise ValueError('What the person removed is a diagram, known by its id')

    @property
    def covered(self) -> tuple:
        """What a yes to the call is for, compared whole: a later call it covers has the same. A plan's is the ids of the project and of the plan, None for one that is
        not made yet, which covers nothing until it is; a diagram's is of another length, so that it is never a plan's, whatever the ids are."""
        return (self.project, self.plan) if self.diagram is None else (DIAGRAM, self.project, self.diagram)

    @property
    def parts(self) -> bool:
        """Whether the call goes on without its results where those are not allowed: it marks a status, gives a result and does
        nothing else."""
        return self.marks and self.results and not self.words


def as_risk(value: Union[str, Risk]) -> Risk:
    """What `Tool.risk` gave, as a `Risk`: a class alone, or a `Risk`. ValueError for anything else."""
    if isinstance(value, Risk):
        return value
    if isinstance(value, str):
        return Risk(value)
    raise ValueError(f'Not a risk: {value!r}')


# The kinds of artifact a tool makes; a tool that makes none has the kind None.
ARTIFACT_KINDS = ('text', 'decision', 'image', 'passages')
# The most a model reads of one result, in bytes as UTF-8, where the call has no figure of its own (`result_bytes`):
# a run with no calling model (a `tool` run, an outside client of Tureen's MCP server), some four thousand tokens.
# model-updates: tool-result-bytes
RESULT_BYTES = 16 * 1024
# The same for a read of the library as a resource (WP-363), whose run Tureen's own MCP server marks (its request's
# `resource`): no model reads its result, and it holds the 100,000 characters of a part whatever they are, with its head.
RESOURCE_BYTES = 512 * 1024
# The tool of Tureen's own that reads a stored result by its handle (`tools.tureen.ReadResult`, WP-277).
READ_RESULT = 'read_result'
# The one that reads a document of the library (`tools.documents`, WP-362).
READ_DOCUMENT = 'read_document'
# The one that lists and opens what an outside MCP server offers to read (`tools.resources`, WP-366); and what the rules
# of an answer about it name beside the server, a name no tool of a server's is taken by (`executor._facts`).
READ_RESOURCE = 'read_resource'
RESOURCE_RULE = 'tureen:read_resource'
# The two that give a skill's text, an agent's run's alone (`agent.skill_tools`, WP-299), and the media type of a skill's file
# they store (WP-455): a text like any other to whoever puts it in, and another author's to who shows it to a model.
LOAD_SKILL, READ_SKILL_FILE = 'load_skill', 'read_skill_resource'
SKILL_MEDIA = 'text/plain; tureen=skill'
# The two that keep something in the library (`tools.collections`, WP-370).
CREATE_COLLECTION, ADD_TO_COLLECTION = 'create_collection', 'add_to_collection'
# The one that sends the person a desktop notification (`tools.notify`, WP-372).
NOTIFY = 'notify'
# The three of the notes an agent keeps between sessions (`tools.memory`, WP-374).
REMEMBER, RECALL, FORGET = 'remember', 'recall', 'forget'
# The one that writes a skill into the library (`agent.create_skill`, WP-312; `agent.presets.CREATE_SKILL`).
CREATE_SKILL = 'create_skill'
# The one that reads the plans of the project a run began in (`tools.project_plans`, WP-466), and the member of its results' `facts` that
# says what each gave (the form is that module's); those of the tools of an agent's own plan say the same of that (`agent.own_plan`, WP-477).
PROJECT_PLANS = 'project_plans'
PLAN_GIVEN = 'projectPlan'
# Beside it, how what a result of `project_plans` gave is read again: `{number, what, call}`, for the line that stands for an old one (`agent.trimming`); of one of
# `draw_project_diagram` `{diagram}`, the name that call reads it by.
PLAN_READ = 'planRead'
# The mark `chat_run.context_of` puts on what a result of an earlier run of the session gave of a plan, whose text the request holds too.
EARLIER = 'earlier'
# The two that write them (`tools.project_plan_changes`, WP-466), and the one that draws the project's named diagrams (`tools.project_diagram`, WP-468), an agent's own run's alone.
PLAN_CHANGES = WRITE_PROJECT_PLAN, UPDATE_PROJECT_TASKS, DRAW_PROJECT_DIAGRAM = 'write_project_plan', 'update_project_tasks', 'draw_project_diagram'
# Tureen's own tools that no outside MCP client's run has, an agent's that one started among them, whatever its record names.
NEVER_OUTSIDE = (READ_RESOURCE, CREATE_COLLECTION, ADD_TO_COLLECTION, NOTIFY, REMEMBER, RECALL, FORGET, CREATE_SKILL, PROJECT_PLANS,
                 *PLAN_CHANGES)
# The tools whose arguments are their own text (`Tool.as_written`) that a step of a recipe may name, by name, for a window
# that saves a run's calls as steps (`agent.saving`).
AS_WRITTEN = (CREATE_COLLECTION, ADD_TO_COLLECTION, NOTIFY)
# Where each resource `read_resource` stored came from, by its handle, in the result's `facts`: `{handle: {server, address}}`,
# both as a person is shown them.
STORED_FROM = 'storedFrom'
# The mark, False, a result keeps in its `facts` when it stored an image that the model that called cannot see: no request
# gives the image after that result (`chat_run.context_of`).
IMAGE_SHOWN = 'shown'


def object_schema(properties: dict, optional: tuple = ()) -> dict:
    """The JSON Schema of an object of these members alone, each required but those `optional` names."""
    return {'type': 'object', 'properties': properties, 'required': [name for name in properties if name not in optional],
            'additionalProperties': False}


# The member that carries, in the object an outside client is given, what the result's words add to a tool's object
# (`mcp.server._structured`), and its schema: an output schema with room for it holds it among its `properties`. No
# tool's own object holds it.
CARRIED = '_tureen'
CARRIED_SCHEMA = dict(object_schema({
    'note': {'type': 'string', 'description': 'The result\'s words beyond this object, the text it gives among them.'},
    'handle': {'type': 'string', 'description': 'What was stored, for a later call of this session: "text#1".'},
}, optional=('note', 'handle')), description='Added by Tureen\'s MCP server.')


@dataclass
class ToolResult:
    """The one result every tool returns. The model sees `summary` and `structured` (unless `once`), the timeline `content`
    (MCP content parts), an MCP client `content`, `structured` and whether there is an `error`. `facts` are what the
    record keeps of the call beside its words, in the result's metadata as they are, whatever its ending, and no model
    reads them (`shell`'s exit code and where it ran)."""
    artifact: Optional[str] = None  # the handle of what was stored, 'image#3'
    content: list = field(default_factory=list)
    structured: Optional[dict] = None
    summary: str = ''  # short, for a model; never base64
    host: str = ''
    model: str = ''
    cost: Optional[float] = None  # where the host reports it
    elapsed_seconds: float = 0.0
    error: Optional[str] = None  # words a model can read; is_error in MCP
    code: Optional[str] = None  # with `error`, a short code for what failed, kept in the result's metadata as `code`
    usage: Optional[dict] = None  # the tokens a model the tool asked used: one `events.token_usage` entry
    facts: Optional[dict] = None  # kept in the result's metadata as `facts`, never read by a model
    # the summary already gives what fits of a structured part too large to give whole, with its handle and how to
    # read the rest (`search_collection`): the executor adds no note of its own
    told: bool = False
    # the summary already is the structured value, whole, or cut with its handle and how to read on (`tools.mcp`, a server
    # that gave the same as text and as data): the executor adds no copy of the value, and the record keeps it
    once: bool = False
    # an outside server answered the call, with a result or an error of its own, so what was put into its text reached it
    # (`tools.mcp`): the executor then says to the model what that was
    arrived: bool = False


# The mark a result keeps in its `facts` when its call only waited and nothing it waited for came (`wait_agent` whose
# seconds passed, or that a pause cut short, WP-257): no move of the model's for the stuck check (`agent.stuck`), and
# not counted toward Maximum tool calls (`Executor._fold`).
WAITING = 'waiting'


def only_waited(ours: Any) -> bool:
    """Whether a result's metadata under Tureen's key (`ours`) carries the `WAITING` mark in its facts."""
    facts = ours.get('facts') if isinstance(ours, dict) else None
    return isinstance(facts, dict) and facts.get(WAITING) is True


# Where the documents of a search's passages came from, by their ids, in the result's `facts` (`search_collection`, WP-369):
# those an outside MCP server gave or an agent saved. For the person's views: the hits' own object is closed, and no model reads this.
ORIGINS = 'origins'
# The most such a record takes, in bytes: well within what a result's facts may hold (`executor.LOG_BYTES`).
ORIGINS_MOST = 8 * 1024


# The mark a result keeps in its `facts` when its call kept the agent's plan (`update_plan`, WP-265, `agent.plan`), its
# document (`write_plan`, WP-330) or a diagram of the session's (`draw_diagram`, WP-401): not counted toward Maximum tool calls (`Executor._fold`); for the stuck check a call as any.
PLAN = 'plan'


def planned(ours: Any) -> bool:
    """Whether a result's metadata under Tureen's key (`ours`) carries the `PLAN` mark in its facts."""
    facts = ours.get('facts') if isinstance(ours, dict) else None
    return isinstance(facts, dict) and facts.get(PLAN) is True


# The mark a result keeps in its `facts` when its call asked the person a question of the agent's (`ask_user`, step 12,
# WP-290, `agent.ask_user`): not counted toward Maximum tool calls (`Executor._fold`), as the plan is not.
ASKED = 'asked'


def uncounted(ours: Any) -> bool:
    """Whether a result's metadata under Tureen's key (`ours`) is of a call of the loop's own that is never counted
    toward Maximum tool calls: the plan (`PLAN`) or a question of the agent's (`ASKED`)."""
    facts = ours.get('facts') if isinstance(ours, dict) else None
    return planned(ours) or isinstance(facts, dict) and facts.get(ASKED) is True


# What an agent saw of a file, which a result of `read`, `edit`, `write` and `export_diagram` keeps in its `facts` (step 23,
# WP-440): `{path, holds}`, the file's resolved path and what it held whole, the sha256 of its content, `files.NONE` where
# there was no file, or `files.LARGE`. A `read` that found no file keeps it too, with its error; an `edit` that began from
# something else than the agent last saw keeps none.
SAW = 'saw'
# The tool that reads a file, by which `write` tells a model to look again; a look of its own counts only for a later reply
# (`Executor._seen`).
READ_FILE = 'read'
# Why `write` or `export_diagram` replaced nothing, in the `facts` of its error (WP-440, `tools.os_write.STALE_WORDS`):
# `{path, why}`, and `{contextId, runId}` where a run of another session is known to have changed the file.
STALE = 'stale'


@dataclass(frozen=True)
class Look:
    """What an agent last saw of a file (`ToolContext.seen`): `holds`, as `SAW` keeps it; `at`, when the call that looked
    was written; and `mine`, the ids of the agent's own calls in the run."""
    holds: str
    at: float
    mine: frozenset


def saw(path: str, holds: Optional[str]) -> dict:
    """The facts of a result that saw the resolved `path` hold `holds`; none for None (it could not be told), or for a
    path that is not UTF-8, which the log cannot hold and no tool writes."""
    try:
        path.encode('utf-8')
    except UnicodeEncodeError:
        return {}
    return {SAW: {'path': path, 'holds': holds}} if holds is not None else {}


def saw_in(ours: Any) -> Optional[tuple]:
    """(the path, what it held) that a result's metadata under Tureen's key (`ours`) keeps as `SAW`; None for none."""
    facts = ours.get('facts') if isinstance(ours, dict) else None
    kept = facts.get(SAW) if isinstance(facts, dict) else None
    if not isinstance(kept, dict) or not isinstance(kept.get('path'), str) or not isinstance(kept.get('holds'), str):
        return None
    return kept['path'], kept['holds']


@dataclass(frozen=True)
class Asking:
    """What a tool gives back from `run` in place of a result where its call asks the person and waits for the answer
    (`ask_user`, step 12, WP-290): the call waits on one `tureen:question` of the executor's that names it, its
    `message` (translated), the answer's schema (`schema`) and `facts` kept beside them, and the stretch ends. The
    question is read back from the log alone: in the stretch that takes it up, the call is checked again and run again
    with the answer (`ToolContext.reply`), and gives its result then. With nobody to ask it is never put: the call is
    run again at once with a reply that says so."""
    message: str
    schema: dict
    facts: dict


class ToolError(ValueError):
    """Raised by `Tool.risk` for a call that cannot be made as it stands (a role with no binding, a host that does
    not exist): the call ends as an error whose words, these alone, a model reads. `facts` are kept with it, as a result's
    are (`ToolResult.facts`)."""

    def __init__(self, words: str = '', facts: Optional[dict] = None):
        super().__init__(words)
        self.facts = facts


class RoleUnbound(ToolError):
    """The `ToolError` of a call whose role (`role`, named or the tool's own, of the kind `kind`) is bound to no model
    the run may use: a run with somebody to ask asks which model the role is to use (`executor`), and one with nobody
    ends the call with these words."""

    def __init__(self, words: str, role: str, kind: str):
        super().__init__(words)
        self.role, self.kind = role, kind


@dataclass(frozen=True)
class Preview:
    """What a question about a call shows beyond the call's facts (`Tool.preview`): `facts` added to the question's
    metadata as they are (a file tool's change under `change`), and `words`, sentences put after its message, shown to
    a person and so translated. A sentence is a warning (`WARNING`) unless it is given with its kind (`note`). `message`,
    where given, stands in the place of the executor's own ("Allow … to run?"). `boxes` are what the person may tick
    beside a yes, none ticked for them, each `{id, label, detail}`, the words translated: the question carries them, and
    `run` is told which were ticked (`ToolContext.ticked`; step 13, WP-312)."""
    facts: dict
    words: tuple = ()
    message: Optional[str] = None
    boxes: tuple = ()


# The kinds of a sentence after a question (`Preview.words`, the executor's `notes`, step 7, WP-182): where a call
# would run when nothing about that needs care (`WHERE`), a warning, the sentence that says what is sent to which model
# on which host (`SENT`, a warning on every card), a plain fact (`INFO`), and the name a call gave its model where the
# model asked is another (`NAMED`, `Risk.named`, WP-276).
WHERE, WARNING, SENT, INFO, NAMED = 'where', 'warning', 'sent', 'info', 'named'
NOTE_KINDS = (WHERE, WARNING, SENT, INFO, NAMED)


def note(kind: str, text: str) -> tuple:
    """A sentence of `Preview.words` with its kind."""
    assert kind in NOTE_KINDS, kind
    return (kind, text)


def notes(words) -> list:
    """`Preview.words` as the executor keeps them in `notes`: [{kind, text}], a bare sentence a warning."""
    return [{'kind': word[0], 'text': word[1]} if isinstance(word, tuple) else {'kind': WARNING, 'text': word}
            for word in words]


@dataclass(frozen=True)
class Caller:
    """The model whose call a tool is running, as the kind that asked it knows it: its host and model, whether it
    sees images (`providers.supports(details, 'vision')`: True, False, or None where its details are silent), and the
    context it is loaded with, in tokens (`agent.context.window`'s `limit`), None where not known: what it may read of
    a result follows it (`ToolContext.result_bytes`). A run with no calling model (a `tool` run) has none."""
    host_id: str
    model: str
    sees_images: Optional[bool] = None
    context: Optional[int] = None
    plan_search: bool = False  # the host's search permit needs the plan's terms
    # the most tokens of a project's plan it can rewrite whole (`tools.plan_rewrite`); None where not known, and where the run changes none
    rewrites: Optional[int] = None
    rewrites_own: Optional[int] = None  # the same of its session's plan document, None where it is not offered the tool that writes it


# Whether a chat may use an outside server's tool, and why (`chat_use`): its server marks it read-only; its server says
# nothing of it and the person trusts it as read-only for chats. Or why not: its server says nothing and the person has not
# trusted it, which they may; its server says it is not read-only or that it destroys, or says it in no form Tureen reads,
# which nobody may override; it is not accepted as it now is.
MARKED, TRUSTED, UNMARKED, REFUSED, UNACCEPTED = 'marked', 'trusted', 'unmarked', 'refused', 'unaccepted'
CHAT_USES = (MARKED, TRUSTED, UNMARKED, REFUSED, UNACCEPTED)


def chat_use(definition: Any, fingerprint: Optional[str], accepted: Optional[str], trusted: Optional[str]) -> str:
    """Whether a chat may use an outside tool, and why (one of `CHAT_USES`), from its `definition` as last read, that
    definition's `fingerprint`, the one the person `accepted` and the one they `trusted` for chats (step 24, WP-463). The
    one place that decides it. A null says nothing, as `client.fingerprint` has it."""
    if fingerprint is None or accepted != fingerprint:
        return UNACCEPTED
    annotations = definition.get('annotations') if isinstance(definition, Mapping) else False
    if annotations is None:
        annotations = {}
    if not isinstance(annotations, Mapping):
        return REFUSED
    reads, destroys = annotations.get('readOnlyHint'), annotations.get('destructiveHint')
    if reads is not None:
        return MARKED if reads is True else REFUSED
    if destroys is not None and destroys is not False:
        return REFUSED
    return TRUSTED if trusted == accepted else UNMARKED


def kept_chat_use(kept: Mapping, accepted: bool = False) -> str:
    """`chat_use` of a tool as the server list keeps it (`McpServerDatabase.tool_list`); with `accepted`, as it would be were
    it accepted as it now is."""
    return chat_use(kept['definition'], kept['fingerprint'], kept['fingerprint'] if accepted else kept['accepted'],
                    kept['trusted'])


def chat_may_choose(tool: Any) -> bool:
    """Whether a chat may choose `tool`, a registered tool or its entry in `tools/list`: any of Tureen's own, and an outside
    server's only as `chat_use` says, asked of the store now for a tool (`tools.mcp.OutsideTool.chat_use`) and given in the
    entry (`outside.chat`). What a chat's request is refused for, its switches, what it is offered and `find_tools` finds in
    it, what it is told is switched off and the class of its calls go by it."""
    if isinstance(tool, Mapping):
        outside = tool.get('outside')
        return not isinstance(outside, Mapping) or outside.get('chat') in (MARKED, TRUSTED)
    return getattr(tool, 'server_id', None) is None or tool.chat_use() in (MARKED, TRUSTED)


@dataclass
class ToolContext:
    """What a tool is handed for a call. Each part may be absent, as in a test.

    `store_artifact(kind, *, text=None, data=None, media_type=None, structured=None) -> str` keeps what the tool made
    as an artifact of the run and gives its handle (`text#1`), the next of `kind` (one of `ARTIFACT_KINDS`) in the
    session, which the tool puts in `ToolResult.artifact`. It takes one of: `text`, kept as `text/plain`; `structured`,
    any JSON value, kept as `application/json` (a decision's answers, passages); or `data`, bytes of `media_type`
    (an image's, `image/...` for the kind `image`). What is stored is kept whole, whatever its size: the log's copy
    of a result drops parts with bytes and structured values over its bound. ValueError for what does not fit.

    `read_artifact(artifact_id) -> (bytes, media type)` reads an artifact of the session: what a `{"ref": handle}`
    argument was replaced by names it by `artifactId` (`tools.handles`). KeyError for one it may not read.

    `is_allowed(host_id, model) -> bool` says whether the run may use a model, by the lists the policy checks a call's
    model against (the profile's, the session's, the request's). `resolve_role(name) -> (host id, model) or None` is
    the binding of a role for the run, by the same layers (`SettingsDatabase.resolve_role`): None for a role with no
    binding, or one bound to a model the run may not use. `caller` is the model whose call this is, when the kind
    knows one (`Caller`).

    `risk` is the `Risk` the policy checked for this call, given to `run` alone: a tool that asks a model asks the
    host and model it names, and works out no other, so what runs is what was checked and approved.

    `shared` is one dict the `confirm`s of a reply's calls share, so that two calls need not find the same thing
    twice (`fetch_url` resolves a name once a round). A tool keys what it keeps there by its own name.

    `progress(params)`, given to `run` alone, tells the run how far the call has come: `progress`, a number, with
    `total` and `message` where they are known (MCP's progress notice, as an outside server sends it), and `output`,
    the latest of a command's output (`tools.runner`) or of a model's reply (`tools.tureen.GenerateText`), which takes the
    place of the one before and is kept for a tool of `Tool.live_output` alone. With a reply go `thinking`, whether the
    model has only reasoned so far, and `last` on its end. It may be called from any thread, and as often as the tool
    likes: what reaches the run's log is thinned.

    `kind` is the run's kind (`chat`, `agent`, `recipe`, `tool`): an outside tool's class in a chat goes by whether a chat
    may use it, and in any other run by its server's mark alone (`tools.mcp.OutsideTool.risk`).

    `folders` are the run's folders (`paths.Folders`): its working folder, the granted folders it may reach with their
    trust levels, and Tureen's own folders; `folders.where(path)` says where a path lies. The executor fills it from
    the run's request (`folder`, `allowedFolders`) and the granted folders (`agent_folders`). `works_in_folders` says
    whether the run is one whose tools work in them, an agent's or a recipe's with a working folder
    (`presets.works_in_folders`): only such a run's folders are told to an outside server that asks (WP-232,
    `tools.mcp`).

    `call_id`, given to `before_check`, `risk` and `run`, is the call's id in the run's log: what a file tool keeps a
    change under (`file_changes`), and what a tool that asks a model remembers a call's check of its model's name by
    (WP-276).
    `whole_lines` marks a call of `edit` Tureen made for a search/replace block of the model's text (step 7, WP-181),
    given to `run` and `preview`: its exact rung matches whole lines only, as D1 matched blocks.

    `seen(path)`, given to `run` alone, says what the agent whose call this is last saw of a file (`Look`; step 10,
    WP-260; for every run since step 23, WP-440): for a resolved path, what its latest call that keeps `SAW` of it
    found, this call and every `read` of its own reply left out, from the run's log and, for the run's first agent where the run has none, from the
    session's earlier runs; None where it never looked. `write` refuses to replace a file that changed since
    (`tools.os_write`).

    `plan_looks()` says what the agent whose call this is has seen of its project's plans, and of its own (`tools.plan_looks.PlanLooks`; step 25,
    WP-466, WP-477): what was in the request its reply answered, so nothing of another call of that reply. Given to every part of a call,
    `risk` too, and worked out once for a reply; None where the call is no such agent's.

    `rewrites` is the most tokens of a plan's document, or of a section, that the calling model can rewrite whole, as its request was sent
    (`tools.plan_rewrite`, WP-466): its caller's, or in a round that waited the figure it asked with; None where neither its context nor its
    reply's cap is known, and where the run changes no plan of a project. `rewrites_own` is the same of the session's own plan document
    (WP-477), which `agent.own_plan` alone reads: the caller's, and None in a round that waited, since the tool that writes it asks nobody.

    `commands` are the run's commands kept running past their call, as the agent whose call this is reaches them
    (`tools.running.Commands`, step 10, WP-266), where the run's tools have `command` on; None in any other call, and in a
    recipe's check, whose command is ended at its time limit (`tools.os_shell`).

    `reads_results` says whether the run has `read_result` (`READ_RESULT`) on, set by the executor for every call: a
    note that names a stored result says how to read it by what the run has (`how_to_read`). `reads_resources` says the
    same of `read_resource` (`READ_RESOURCE`), for the line about a resource a server's tool linked (`tools.mcp`).
    `given_plans` says whether the agent whose call this is, a sub-agent by its own tools, is given the plans of the run's project
    (`presets.given_plans`, step 25, WP-473): what a command it has run may read of them when it asks Tureen (`tools.os_shell`).

    `result_bytes` is the most the calling model reads of one result, in bytes as UTF-8, set by the executor for every
    call of a round from the caller's context and the run's `agent.result_share` and `agent.max_result_tokens`
    (`agent.context.result_tokens`, WP-278); None where the run has no calling model: `RESULT_BYTES` then
    (`result_bytes`), but for a read of the library as a resource, which has `RESOURCE_BYTES`. `context_known` says that the figure was worked out from a context the calling model is known to
    be loaded with, not the fixed figure for a context not known: the file tools follow the one, and keep their own caps
    for the other (`reading_bytes`, WP-279).

    `skill_scripts(paths, inside)`, in a run whose log has a list of skills alone (step 13, WP-301) and None in any other,
    says of each absolute path whether it lies in a skill of that list (none that ends where `inside(real)` says), and of
    one that does whether the skill's scripts may run now, from the run's log, the store and the skill's files
    (`agent.skill_scripts.Scripts`): an `In` for each, or None.
    `skill_places()` gives the folders, beside those told by their name (`paths.SKILLS`), where skills are kept outside
    a project, and those at the top of each folder of the run, as given and as each ends: what asks about a write into one
    (`tools.os_write`); `skill_places(True)` those outside a project alone, which a sandbox hides (`tools.contain`).
    `check_diagram(source)` says whether a Mermaid source can be drawn, and `draw_diagram(source, scheme)` gives it drawn, as
    `diagrams/draw` answers (step 20, WP-399): what a tool that writes a Markdown file tells its model of the diagrams in it,
    and what the file of one is made of (`tools.os_write`). A call a person typed has the second alone.
    `skill_scripts.shown()` gives the skills a sandbox shows, and `skill_scripts.unshown(why, name, most)` the words that
    refuse a command which names one it does not (`tools.os_shell`)."""
    profile: Optional[str] = None
    session_id: Optional[str] = None
    run_id: Optional[str] = None
    settings: Optional[dict] = None  # the run's resolved settings
    services: Any = None  # the app's services
    store_artifact: Optional[Callable[..., str]] = None  # stores what a tool made and gives its handle
    read_artifact: Optional[Callable[[str], tuple]] = None  # reads an artifact of the session by its id
    is_allowed: Optional[Callable[[str, str], bool]] = None  # whether the run may use a model on a host
    caller: Optional[Caller] = None  # the model whose call this is
    resolve_role: Optional[Callable[[str], Optional[tuple]]] = None  # a role's (host id, model) for the run
    risk: Optional[Risk] = None  # the risk the policy checked for this call, handed to `run`
    shared: Optional[dict] = None  # what one reply's calls share: their `before_check`s, their confirms
    progress: Optional[Callable[[dict], None]] = None  # how far the call has come, handed to `run`
    folders: Optional[Folders] = None  # the run's working folder and the folders it may reach
    works_in_folders: bool = False  # an agent's or a recipe's run with a working folder: its folders may be told
    call_id: Optional[str] = None  # the call's id in the log, handed to `before_check`, `risk` and `run`
    whole_lines: bool = False  # a block's edit: matched by whole lines (`tools.os_write.matched`)
    # the facts of the question a person answered yes to for this call, handed to `run` (the git tool's push compares
    # what it is about to push with them, WP-179); None where nobody was asked
    answered: Optional[dict] = None
    seen: Optional[Callable[[str], Optional['Look']]] = None  # what this agent last saw of a file, handed to `run`
    plan_looks: Optional[Callable[[], Any]] = None  # what this agent has seen of its project's plans
    rewrites: Optional[int] = None  # the most tokens of a project's plan the calling model can rewrite whole
    rewrites_own: Optional[int] = None  # and of its session's plan document
    commands: Any = None  # the run's kept commands as this agent reaches them (`tools.running.Commands`)
    reads_results: bool = False  # the run has `read_result` on
    reads_resources: bool = False  # the run has `read_resource` on
    given_plans: bool = False  # this agent is given the plans of the run's project
    kind: Optional[str] = None  # the run's kind
    result_bytes: Optional[int] = None  # the most the calling model reads of one result, in bytes
    context_known: bool = False  # `result_bytes` follows a context the calling model is known to be loaded with
    planning: bool = False  # the run plans first and its plan is not approved (WP-285): commands hold its folders read-only
    # the answer to the question the call asked (`Asking`, WP-290), handed to `run` when the call is run again:
    # `{'asked': the interrupt, or None where nobody could be asked; 'entry': its resume entry, or None}`; None the
    # first time the call runs
    reply: Optional[dict] = None
    ticked: tuple = ()  # the ids of the boxes ticked with that yes (`Preview.boxes`), handed to `run`
    skill_scripts: Any = None  # what a path is of the run's skills (`agent.skill_scripts`)
    skill_places: Optional[Callable[..., tuple]] = None  # the places skills are kept in besides, real paths
    # the name of the agent whose call it is: a sub-agent's own, else the saved agent's its session was laid out from
    agent: Optional[str] = None
    check_diagram: Optional[Callable[[str], dict]] = None  # whether a diagram can be drawn, and if not why
    draw_diagram: Optional[Callable[[str, str], dict]] = None  # a diagram drawn, in the colours of a scheme
    plan_access: Any = None  # daemon-only permission for this run, never part of a result
    # why the run may not ask a model on the host of a row, None where it may (`RunContext.led`)
    led: Optional[Callable[[dict, Any], Optional[str]]] = None
    # why the results a call gives a project's tasks are not to be kept, though what else it does is (`PlanChange.parts`), as a
    # sentence for the model, handed to `run`; None where they are
    without_results: Optional[str] = None
    project_collections: tuple = ()  # the ids of the collections of the project the run began in, from its record


def result_bytes(ctx: Optional[ToolContext]) -> int:
    """The most a model reads of one result of the call `ctx`, in bytes as UTF-8: the call's own figure
    (`ToolContext.result_bytes`), else `RESULT_BYTES`."""
    return RESULT_BYTES if ctx is None or ctx.result_bytes is None else ctx.result_bytes


def reading_factor(values: Optional[Mapping[str, Any]]) -> int:
    """How many times a tool's result a tool whose whole purpose is reading gives, from a run's settings (`values`)."""
    from ..settings_registry import READING_FACTOR, figure  # asked for here: what checks a skill loads this module alone
    return figure(values, READING_FACTOR)


def reading_bytes(ctx: Optional[ToolContext], today: int, reads: bool = False) -> int:
    """The most bytes a file tool gives of one answer of the call `ctx` (WP-279), its cap of before being `today`: the
    call's own figure (`result_bytes`), times the run's `agent.reading_factor` for a tool whose whole purpose is reading
    (`reads`, `reading_factor`), where the calling model's context is known (`ToolContext.context_known`); else
    `today`, or the figure where the person set a ceiling that brings it under the fixed one (`RESULT_BYTES`),
    whichever is less. A call with no calling model (a `tool` run, an outside client) gives `today`."""
    if ctx is None or ctx.result_bytes is None:
        return today
    figure = ctx.result_bytes * (reading_factor(ctx.settings) if reads else 1)
    if ctx.context_known:
        return figure
    return today if ctx.result_bytes >= RESULT_BYTES else min(today, figure)


def scaled(count: int, given: int, today: int) -> int:
    """A count of lines or entries that goes with `given` bytes as `count` went with `today`'s, at least 1."""
    return max(1, count * given // today)


def dotted(handle: str, path: str) -> str:
    """`handle` with `path` (`hits[3]`, `.title`) after it, as `{{handle.path}}` writes it."""
    path = path.strip()
    return handle + ('' if not path or path[0] in '.[' else '.') + path


def beginning(context: Any) -> dict:
    """What a preview of a run that is not there says of how it would begin (`agent.preview.Preview.begins`): `settings`, its
    session's, `projectId`, its project's id, and `review`, the review it would be for (`project_store.Work`), None for none; empty for a run's own context, whose row and session say it."""
    found = getattr(context, 'begins', None)
    return found if isinstance(found, dict) else {}


def begins_in(context: Any) -> Optional[str]:
    """The project a preview's run would begin in (`beginning`); None for none, and for a run that is there."""
    return beginning(context).get('projectId')


def how_to_read(handle: str, ctx: Optional[ToolContext], offset: Optional[int] = None,
                path: Optional[str] = None) -> str:
    """The sentence every note that names a stored result ends with: how the call's run reads it. With `read_result`
    (`ToolContext.reads_results`), a call of it (from `offset`, or of one part by `path`) and `{{handle}}`; without it,
    `{{handle}}` alone. Words a model reads: English."""
    put = '{{' + (dotted(handle, path) if path else handle) + '}}'
    if ctx is None or not ctx.reads_results:
        return f'Write {put} in a later call to put {"that part of it" if path else "it"} into text.'
    call: dict = {'result': {'ref': handle}}
    if path:
        call['path'] = path
    elif offset is not None:
        call['offset'] = offset
    asked = f'{READ_RESULT} {json.dumps(call, ensure_ascii=False)}'
    if path:
        return f'{asked} reads one part of it, and {put} puts that part into a later call\'s text.'
    if offset is not None:
        return f'{asked} reads on, and {put} puts it whole into a later call\'s text.'
    return f'{asked} reads it a page at a time, and {put} puts it into a later call\'s text.'


class Tool:
    """One tool. A subclass sets the attributes and gives `risk` and `run`.

    `title` is translated, for the timeline and the approval card; `description` is for the model and is not.
    `input_schema` is a JSON Schema of object type; `output_schema`, when set, is one too, of the object
    every result without an error gives (`ToolResult.structured`); with room for `CARRIED`, Tureen's MCP server adds its
    note and handle there, and without, sends the object as it is. Nothing checks a result against it. `kind` is the kind
    of artifact the tool makes (`ARTIFACT_KINDS`), or None. `read_only` says that every call of the tool only looks
    things up, its risk `READ` whatever the arguments: MCP's `readOnlyHint`. A tool whose risk depends on the call
    leaves it false. `server_id` is the outside MCP server a tool is from (`tools.mcp`); None for Tureen's own.
    `by_host` marks a tool a model's host runs as it answers (`tools.host_search`): its definition is never offered as
    a function, and a call of it is never run. `unasked` marks a tool of an agent's loop's own that changes nothing but
    the run's own record (`update_plan`, WP-265; `write_plan`, WP-330; `draw_diagram`, WP-401; `ask_user`, WP-290): the policy lets its call
    run unasked, before the limits (`policy.BY_OWN`), and the executor does not count it toward Maximum tool calls. `as_written` marks a tool
    whose arguments are its own text (`create_skill`, WP-312): no `{{handle}}` in them is replaced and no kept form
    (`{{=text#1}}`) loses its `=`, so that what the log
    has of a call, which a question's card shows, is what the tool gets. `declined`, where given, is what the model reads
    of a call a person answered no to, in place of the executor's words. `withheld` marks a tool that is never offered,
    though a call of it is known and ends in the tool's own words (a sub-agent's `write_plan`, WP-330). `in_turn` marks a
    tool whose calls of one reply run one after another, in their order (`write_plan`, `draw_diagram`). `live_output` marks a tool whose
    `output` a person is shown as it comes (`ToolContext.progress`): a command's, git's, and a model's reply; never an
    outside server's."""
    name: str = ''
    title: str = ''
    description: str = ''
    input_schema: dict = {}
    output_schema: Optional[dict] = None
    kind: Optional[str] = None
    read_only: bool = False
    server_id: Optional[str] = None
    by_host: bool = False
    unasked: bool = False
    as_written: bool = False
    declined: Optional[str] = None
    withheld: bool = False
    in_turn: bool = False
    live_output: bool = False

    def before_check(self, args: dict, ctx: ToolContext, cancel: Any) -> None:
        """What this call needs from the network before it is checked, made ready: called by the executor for each call
        of a round before it takes the lock the run's agents share, with the arguments as the tool will get them, the
        context with the call's id (`ToolContext.call_id`), the round's `ToolContext.shared` (which the calls of one
        reply share), and `cancel`, which the run's stop sets off. It may block, bounded, and must end soon after
        `cancel` is. A tool that asks a model asks the host a call names for its list of models here, where the
        catalogue holds none or the name is not in it (`tools.tureen`, WP-276), and keeps what it gave for `risk`. What
        it raises is logged and set aside: it never ends a call. By default nothing."""
        return None

    def risk(self, args: dict, ctx: ToolContext) -> Union[str, Risk]:
        """The risk of this call: its class, one of `RISKS`, or a `Risk` where the call is always asked about,
        reaches a site, names a path or runs a command. `as_risk` reads either. It reaches no network, and is quick: it
        runs for every call, before the policy, so for a call refused, asked about or over a limit as much as for one
        that runs. What may only be learnt by reaching the network is `before_check`'s (before the call is checked) or
        `confirm`'s (once it is allowed); a check the executor makes, with a call's id, never waits on it. A call
        checked with no call id (a test, a preview) is the one exception: a tool that asks a model may then ask the
        host for its list once itself (`tools.tureen`). ToolError, in words a model reads, for a call that cannot be
        made."""
        raise NotImplementedError

    def confirm(self, args: dict, ctx: ToolContext, risk: Risk) -> Union[str, Risk]:
        """The risk of a call the policy has just allowed on its `risk`, made exact: what may only be learnt by
        reaching the network (`fetch_url` resolves its host name here and marks the call always-ask when it is
        local), with what `run` must use in `Risk.carried`. Called by the executor only for an allowed call (by a
        setting, a rule or a person's allowing answer), before it runs, never for one refused, asked about, over a
        limit, rejected or unanswered; the policy then checks the call again on the risk it gives, and that verdict
        stands. It may block, bounded (a few seconds), and has no cancel: the executor waits for it no longer than
        the run's stop. ToolError, in words a model reads, ends the call. By default the risk as it was."""
        return risk

    def preview(self, args: dict, ctx: ToolContext, risk: Risk) -> Optional[Preview]:
        """What a question about this call shows beyond its facts, as the question is put (`Preview`): a file tool's
        change, its diff and warnings (`tools.os_write`). Called by the executor only for a call it asks about, on the
        kind's thread; it may read files, never the network, and is quick. What it raises is logged, and the question
        goes without it. None by default."""
        return None

    def trust(self) -> Optional[str]:
        """An outside MCP server's tool's trust level as it stands now (`policy.TRUST`), which the policy reads in the
        place of `approval.*` (L5); None for Tureen's own tools."""
        return None

    def run(self, args: dict, ctx: ToolContext, cancel: Any) -> ToolResult:
        """Do the call. `cancel` is the run's stop: a `Gio.Cancellable`, or anything with `is_cancelled()`."""
        raise NotImplementedError
