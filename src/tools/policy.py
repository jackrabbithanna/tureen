"""The policy check: whether one tool call runs, is asked about, is refused or has reached a limit.

`check` is given every fact it needs in a `Call` and returns a verdict: `Allow`, `Ask`, `Refuse` or `Limit`. It
has no side effects: it reads no store, setting, rule or clock and writes nothing. The executor gathers the facts
(the run's resolved settings, `RuleDatabase.matching`, `SettingsDatabase.is_allowed`, the answers in the run's
log) and does the asking, the counting and the writing of rules.

The order is the layering rule's, and the first step that settles a call ends the check:
1. fixed refusals: the tool or its source switched off; a `write` or `execute` call in a chat; a command on the
blocked list (`commands.blocked`); a write to a protected path (`.git`, Tureen's own folders) or into a `read_only`
folder;
2. allowed models; 3. a `deny` rule (for a command, one for its tool or for the words of any of its pieces), and, while
the run plans first, its own refusals (below); 4. the limits; 5. whether to ask, from the class and `approval.<class>`, or for an outside MCP server's tool
(`Tool.server_id`) from its trust level instead (L5, `TRUST`), or for a file tool's write inside a granted folder from
the folder's trust level instead (S20);
6. an `allow` rule, or an answer "for this run" that covers the call; 7. ask, or refuse with nobody to ask.
A call marked always-ask passes 1 to 4 like any other and is then always asked, offered once or no. A call of a tool
that changes nothing but the run's own record (`Tool.unasked`: the agent's plan, `update_plan`) passes 1 to 3 and is
then allowed (`by` `own`), before the limits and whatever the asking: no profile or setting makes it ask. A call
marked so itself (`Risk.unasked`: a look at, or a stop of, a command its run keeps running, WP-266; a read of a skill of
the run's list, WP-299) passes 1 to 4 and is then allowed (`by` `running`): it is counted and meets the limits as any call, and is never asked about.

Step 5 has two answers of "no need" before the setting's, each with its own `by`: the call the user typed (`typed`:
the one call of a `tool` run a command started, which the daemon marks, of any class, decision 6 of steps 6 and 7),
and a class `--yes` named for the run (`yes`; never `execute`; a command's alone). So, in all: refusals (fixed, models,
`deny`, limits), then always-ask, then typed, then a path outside the folders, then a command's own steps, then
`--yes`, the setting or the trust level, rules and answers. None of these lifts a refusal or a limit; nothing lifts an
always-ask call, which asks even when typed: with nobody to ask, it is refused. A command's run (`cli`) is offered the
terminal's options (`TERMINAL_OPTIONS`), which write no rule.

**Paths** (`Risk.where`, step 7). A call that names a path outside the run's folders asks every time, offered once or
no: no setting, rule, `--yes` or earlier answer lets it through, but typing it does. Inside them a read is
`approval.read`'s (by default, it runs); a write is the folder's trust level's: `read_only` refused, `ask` asked once
per run for that folder, `trusted` run unasked (`by` `trust`); a `tool` rule's allow is not read for a call that
names a path, its deny is. In a run that reviews a task of a project's plan every folder is `read_only` unless the person lets it
change files (`paths.Grant.held`, WP-467), and the refusal says that. `--yes write` lets a write in an `ask` folder run as it lets an outside tool's call past its
trust level (`by` `yes`): it is read before either. A write to a protected path is refused, typed or not.
"Always" and "never" are not offered for a path: no rule kind names one, and a folder's trust level is how the user
says "always" for it. A tool marks any other call so (`Risk.ask_every`) where it knows what the policy cannot see:
a secret file inside a folder, a listed command whose operand lies outside; from `risk`, or from `confirm`. A write
that also reaches the network (`Risk.reaches`, the git tool's pull, WP-179) is a write in its folder and a network call
besides: a `trusted` folder lets it through only as `approval.network` would, `--yes` needs `network` named as well as
`write`, and an earlier answer covers it only from a call that also reaches.

**Commands** (`Risk.command`, step 7), after the refusals and typing: contained with the network off, it runs
(`by` `contained`); then a single plain command on the unasked list runs (`unasked`); then the prefix rules: a line
runs when each of its pieces is covered by an `allow` rule of its words or by the unasked list, one rule at least
covers one, and no piece a rule covers is fed by a pipe (`echo x | make check -f -` asks; `make check | tail` does
not) (`by` `rule`; a project's `allow` rule holds only in the folders it was given for, which `RuleDatabase.matching`
decides, WP-439); then `approval.execute` and the run's answers (below); else it asks, offering "always" and "never"
only where the line has a prefix to remember (`commands.prefix`, in `Ask.prefix`), and never where it names a file of a
skill (`Risk.script`, WP-301), offered once or no: the rule would outlive the check of whose scripts may run. A `tool` rule's allow is not read
for a command: no rule allows every command. Not contained, it is the same from the unasked list on, but in a folder
made `read_only`: a command run there that is not on the unasked list is asked about every time, offered once or no,
whatever the rules, `approval.execute` or earlier answers say (typed, it runs). Contained, the sandbox holds that
folder read-only (WP-176), and nothing changes. A deny `command` rule is matched against each command the line runs
through its wrappers, its program by name (`Call.command_denies`); an allow rule only against a piece as typed.

**In a project** (`Call.project`, step 23, WP-439): the rules found are those for everywhere and those of the project the run
began in, together, so a deny of either refuses (step 3) before an allow of either is read (step 6). Where "always" or "never"
is offered, its second form, in this project alone, is offered after it (`IN_PROJECT`); for a command "always in this project"
only where the command works inside a folder the project has, as the rule could not hold there otherwise.

**Answers** cover by source (`Call.source`, `Answer.source`): under `once_per_run` an earlier yes covers a call only
of the same source and class, and the same folder for a path (none for a call that names none). For a command, a yes to
a question asked under `once_per_run` covers the run's later commands of that source, contained or not and with the
network or not (`Ask.covers`, kept with the answer, `Answer.covers`; step 21, WP-410), and the card says so. A question
asked every time (a `read_only` folder, a run that plans first) or about a file of a skill does not say so: a yes to it
covers later commands only of the same containment and network. A command that names a file of a skill is itself covered
only by a yes of the same containment and network. "For this run" covers the same tool with the same host, model and site, and the same folder and command line.

**The search a model's host runs** (`Tool.by_host`, `tools.host_search`) is a network call that goes by a setting of its
own, `approval.host_search`, in the window's profiles (`WINDOW_PROFILES`), and by `approval.network` in the others, where
`--yes network` lets it through too.

An outside tool's trust level stands where `approval.<class>` stands, and `approval.*` is not read for it: `ask`
asks every call; `ask_writes` asks a call of a tool its server does not mark read-only (class `write`, decision 2);
`never_ask` asks none (`by` `trust`). A call of `read_resource` goes by the level of the server it reads from (`Risk.reads`),
as a tool of that server's marked read-only would. A level the check does not know asks. Its `deny` and `allow` rules are its own
(`mcp_tool`, matched by its server and its own name), and "for this run" covers it as any tool. In a chat, a question about
a tool its server does not mark read-only, which a chat asks about only where the person trusts it for chats (step 24, WP-463),
offers no lasting allow (`lasting_allow`): such a rule holds in every kind of run, where the same call is a write.

A call that keeps something for later sessions (`Risk.keeps`, step 17, WP-370) is asked about whatever would allow a write:
after the fixed refusals, the allowed models, the deny rules, planning and the limits, and before the typed call, `--yes`, the
setting and the allow rules, none of which it reads. It is offered once, for this run or no; "for this run" covers the same
tool and the same place (`Keeps.into`) alone. One marked always-ask is offered once or no, as any always-ask call.

**The plans of a project** (`Risk.plan`, step 25, WP-466). A call that changes one is decided by a rule of its own (`_plan`), after
the fixed refusals, the deny rules and the limits, and before everything else: no typed call, `--yes`, allow rule or other answer
is read for it. A status is never asked about. Everything else goes by `approval.project_plans`: with `never` nothing asks; with
`once_per_run` the first change of a plan asks, and any yes to it covers the run's later changes of that plan by either tool, by
the ids of the project and of the plan (`Answer.plan`) and never by a name; with `always` each asks, offered once or no. A
result asks only with `always`. A call that marks and gives a result, and does nothing else, goes on without the result where
that is not allowed or nobody is there (`Allow.without_results`). Such an answer covers no call of any other tool, nor any other
answer a change of a plan (`_scope`).

**The named diagrams of a project** (`PlanChange.diagram`, WP-468) go by the same rule and setting: to draw one is a change of words,
never a mark nor a result. With `once_per_run` a yes to one that this run makes covers every diagram this run makes, with their later versions; a yes
to one that was there before the run covers that diagram alone, by its id. Neither covers the other, nor a plan; and no yes for a plan
covers a diagram (`PlanChange.covered`, a key of its own kind). To draw one again that the person removed (`PlanChange.again`) is asked about whatever
was answered before: the removal is the later word. The yes to that covers the diagram's later versions, by its id, until the person removes it once more.

**While the run plans first** (`Call.planning`, step 12, WP-285), a step of its own after the deny rules and before
everything that allows: a call of the class `write` or `paid`, or one that changes something though its class is
neither (`Risk.changes`: the git tool's `fetch` and `push`), is refused (`PLANNING`), and no rule, `--yes`, trust of a
folder, typed call or earlier answer lets it through; a command that is not contained and not on the unasked list is
asked about every time, offered once or no (refused with nobody to ask). The refusal tells the agent that may write the
plan document (`Call.documents`, step 14, WP-322a) to write it with `write_plan`, and any other to write the steps; one that has
the tools of its project's plans (`Call.plans`) is told that those work. A change of a project's plan or diagram is no such write, and is decided as
above. Everything else
goes on as above: reading and the web as the settings say, a contained command as a contained command is decided (its
tool holds the run's folders read-only while it plans).

Reasons are for the model and are not translated; the executor words the card.
"""
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Sequence, Union

from ..settings_descriptors import PROFILES, finite_number
from ..settings_policy import (ASKING, COST_BUDGET, DESCRIPTORS, HOST_SEARCH_ASKING, MAX_MINUTES, MAX_TOOL_CALLS,
                               MAX_TURNS, PROJECT_PLANS_ASKING, SKIPPABLE, WINDOW_PROFILES)
from . import commands
from .paths import within
from .types import DRAW_PROJECT_DIAGRAM, EXECUTE, NETWORK, PAID, UPDATE_PROJECT_TASKS, WRITE, WRITE_PROJECT_PLAN, Risk, Tool, as_risk

# The answers an approval may offer, in the order they are offered.
ALLOW_ONCE = 'allow_once'
ALLOW_RUN = 'allow_run'  # for this run: kept in the run's log, never in a table
ALLOW_ALWAYS = 'allow_always'  # writes a `tool` rule
ALLOW_SITE = 'allow_site'  # writes a `site` rule
REJECT_ONCE = 'reject_once'
REJECT_ALWAYS = 'reject_always'  # writes a `deny` rule
# The same three for the project the run began in alone (WP-439), each by its plain form.
ALLOW_PROJECT = 'allow_project'
ALLOW_SITE_PROJECT = 'allow_site_project'
REJECT_PROJECT = 'reject_project'
IN_PROJECT = {ALLOW_ALWAYS: ALLOW_PROJECT, ALLOW_SITE: ALLOW_SITE_PROJECT, REJECT_ALWAYS: REJECT_PROJECT}
OPTION_IDS = (ALLOW_ONCE, ALLOW_RUN, ALLOW_ALWAYS, ALLOW_PROJECT, ALLOW_SITE, ALLOW_SITE_PROJECT, REJECT_ONCE, REJECT_ALWAYS,
              REJECT_PROJECT)
ALLOWING = (ALLOW_ONCE, ALLOW_RUN, ALLOW_ALWAYS, ALLOW_PROJECT, ALLOW_SITE, ALLOW_SITE_PROJECT)
# Each option's kind, ACP's four, for `events.permission_option`.
OPTION_KINDS = {ALLOW_ONCE: 'allow_once', ALLOW_RUN: 'allow_always', ALLOW_ALWAYS: 'allow_always',
                ALLOW_PROJECT: 'allow_always', ALLOW_SITE: 'allow_always', ALLOW_SITE_PROJECT: 'allow_always',
                REJECT_ONCE: 'reject_once', REJECT_ALWAYS: 'reject_always', REJECT_PROJECT: 'reject_always'}

# The options a terminal offers (the `cli` profile): its answers write no rule. An always-ask call is offered
# `allow_once` and `reject_once` alone, as from any profile.
TERMINAL_OPTIONS = (ALLOW_ONCE, ALLOW_RUN, REJECT_ONCE)

# What allowed a call.
BY_SETTING = 'setting'  # `approval.<class>` is `never`
BY_RULE = 'rule'  # an `allow` rule
BY_ANSWER = 'answer'  # an answer in this run: under `once_per_run`, or "for this run" covering the call
BY_TYPED = 'typed'  # the call the user typed on a command line
BY_YES = 'yes'  # a class `--yes` named for the run
BY_TRUST = 'trust'  # an outside tool's trust level, or a granted folder's, asks nothing of this call
BY_CONTAINED = 'contained'  # a command contained with the network off
BY_UNASKED = 'unasked'  # a command on the unasked list
BY_OWN = 'own'  # a tool of an agent's loop's own that changes nothing but the run's record (`Tool.unasked`)
# A look at, or a stop of, a command the run keeps running (`Risk.unasked`, WP-266), or a read of a skill of its list
# (WP-299).
BY_RUNNING = 'running'
BY_MARK = 'mark'  # a status of a task of the project's plan, which is never asked about (`Risk.plan`, WP-466)

# Which step refused a call.
SWITCHED_OFF = 'switched_off'
CHAT = 'chat'
MODEL = 'model'
DENY = 'deny'
NOBODY = 'nobody'
BLOCKED = 'blocked'  # a command on the blocked list
PROTECTED = 'protected'  # a write to `.git` or Tureen's own folders
READ_ONLY = 'read_only'  # a write into a `read_only` folder
PLANNING = 'planning'  # a write, a paid call or one that changes (`Risk.changes`) while the run plans first (WP-285)

# What the model reads of a call refused while the run plans first (WP-285): words a model reads, in English.
PLANNING_WORDS = ('The plan is not approved yet, so nothing is changed and no paid call is made. Write the steps with '
                  'update_plan and answer with the plan; the person approves it or sends it back.')
# The same for the agent that may write the plan document, as its instructions tell it to (`Call.documents`, WP-322a).
PLANNING_DOCUMENT_WORDS = (
    'The plan is not approved yet, so nothing was changed and no paid call was made. Write the plan with write_plan, then '
    'answer in one short paragraph that the plan is ready; the person approves it or sends it back. Do not say that '
    'anything was changed.')
# And after either, for an agent that has the tools of its project's plans (`Call.plans`, WP-466).
PLANNING_PROJECT_WORDS = (f'Only a plan of the project may be changed before that, with {WRITE_PROJECT_PLAN} and '
                          f'{UPDATE_PROJECT_TASKS}, and its diagrams with {DRAW_PROJECT_DIAGRAM}, and it is no approval of your plan.')

# An outside MCP server's trust levels (`mcp_servers.TRUST`), a server's or one tool's: ask every call, ask a call of
# a tool not marked read-only, ask none.
ASK, ASK_WRITES, NEVER_ASK = 'ask', 'ask_writes', 'never_ask'
TRUST = (ASK, ASK_WRITES, NEVER_ASK)
# A granted folder's trust levels (`paths.TRUST`, S20), for a file tool's write there.
FOLDER_READ_ONLY, FOLDER_ASK, FOLDER_TRUSTED = 'read_only', 'ask', 'trusted'

# Where an outside client's models are allowed, said to its model after a model refused it (the `mcp` profile alone).
OUTSIDE_MODELS = 'The user allows the models outside clients may use in Tureen’s Preferences, on the MCP Clients page.'
# Where the person shares collections with outside clients, said where one could see none (`tools.shared`).
OUTSIDE_COLLECTIONS = 'The user shares collections in Tureen’s Preferences, on the MCP Clients page.'

# The file tool whose failures are counted, path by path (step 7, WP-174, D1): after `EDIT_TRIES` edits of one path in
# a row in a run whose old_text did not match (`EDIT_NO_MATCH`), the run stops and asks to allow as many again
# (`edit_limit`); an edit of the path that is made starts the count again. Not a setting.
EDIT_TOOL = 'edit'
EDIT_FAILURES = 'edit_failures'
EDIT_TRIES = 3
# The code of an `edit` result whose old_text was not found, or found more than once: the failures counted.
EDIT_NO_MATCH = 'no_match'
DEFAULTS = {descriptor.key: descriptor for descriptor in DESCRIPTORS}


@dataclass(frozen=True)
class Answer:
    """An answer given to an approval earlier in this run, read back from the run's log: the option chosen and
    the call it answered, with its tool's source, the path it named and the granted folder that held it (None
    outside), and the command line it ran with whether contained and with the network (None for a call that ran
    none)."""
    option_id: str
    tool: str
    risk_class: str
    host_id: Optional[str] = None
    model: Optional[str] = None
    site: Optional[str] = None
    source: Optional[str] = None
    path: Optional[str] = None
    folder: Optional[str] = None
    command: Optional[str] = None
    contained: Optional[bool] = None
    network: Optional[bool] = None
    reaches: bool = False  # the call was a write that also reaches the network (`Risk.reaches`)
    server_id: Optional[str] = None  # the outside server a call of `read_resource` asked (`Risk.reads`)
    into: Optional[str] = None  # where a call that keeps something for later kept it (`Risk.keeps`)
    covers: bool = False  # the question said that a yes covers the run's later commands, or changes of the plan or the diagrams (`Ask.covers`)
    # what a call that changes a plan or draws a diagram of the project was about (`PlanChange.covered`); a plan's id None where the call was to
    # make it and nothing says that it did
    plan: Optional[tuple] = None


@dataclass(frozen=True)
class Call:
    """One tool call and the facts the check is given about it.

    `risk` is what `tool.risk` gave for the call, a class or a `Risk`. `kind` is the run's kind (`chat`, `tool`,
    …) and `profile` one of `PROFILES`. `settings` are the run's resolved values by key. `host_id` and `model` are
    the ones the call uses, or None; `model_allowed` whether that model is allowed, None for a call that needs
    none. `rules` are those `RuleDatabase.matching` found. `answers` are the run's earlier answers, in order.
    `tool_calls` counts the calls the run already made; `spent` is its cost so far, None when unknown;
    `raised_calls` and `raised_budget` are what the user granted beyond the limits in this run. `can_ask` is
    whether the run has somebody to approve. `switched_off` is whether the tool or its source is off. `typed` is
    whether the call is the one the user typed (honoured for a `tool` run of the `cli` profile alone, of any class);
    `yes` the classes `--yes` named for the run (`SKIPPABLE` alone, for the `cli` profile alone).
    `trust` is an outside tool's trust level (`TRUST`), its own where it has one, else its server's, read as the
    call is checked; it stands in for `approval.*` for a tool with a `server_id`, and is not read for any other. For a
    call that reads from a server (`Risk.reads`, WP-366) it is that server's, and stands in the same way.
    `source` is the registry's source of the tool (`ToolSet.source`), by which answers cover. `command_rules` are, for
    a call that runs a command, the rules `matching` found for the words of each of its pieces, in order
    (`commands.Line.guessed`; for an unknown line only a deny among them is read); `rules` are then its tool's.
    `command_denies` are the deny `command` rules `matching` found for each command the line runs as seen through its
    wrappers, its program by name (`commands.unwrapped`): `nice npm publish` and `/usr/bin/npm publish` meet a deny
    for `npm publish`; an allow is matched only as typed. `planning` is whether the run plans first and its plan is
    not approved yet (`agent.plan_first.planning`, WP-285), for every agent of it. `documents` is whether the agent
    that made the call may write the plan document (`agent.loop.AgentKind.writes_document`, WP-322a), read only while
    the run plans, for the refusal's words. `project` is the project the run began in, its `id`, `name` and `folders` as they
    are now, None for none and for whatever an outside client started: it says which answers are offered, and nothing else. `plans` is whether the agent has the
    tools that change a plan of its project, for the words of a refusal while the run plans. `declined` is whether the person
    already said no to the question about this very call, or nobody answered it: what may go on without an answer is let
    through then (`PlanChange.parts`), and nothing is asked again."""
    tool: Tool
    risk: Union[str, Risk]
    arguments: Mapping[str, Any]
    kind: str
    profile: str
    settings: Mapping[str, Any]
    host_id: Optional[str] = None
    model: Optional[str] = None
    model_allowed: Optional[bool] = None
    rules: Sequence[Mapping[str, Any]] = ()
    answers: Sequence[Answer] = ()
    tool_calls: int = 0
    spent: Optional[float] = None
    raised_calls: int = 0
    raised_budget: float = 0
    can_ask: bool = False
    switched_off: bool = False
    trust: Optional[str] = None
    typed: bool = False
    yes: frozenset = frozenset()
    source: Optional[str] = None
    command_rules: Sequence[Sequence[Mapping[str, Any]]] = ()
    command_denies: Sequence[Mapping[str, Any]] = ()
    planning: bool = False
    documents: bool = False
    project: Optional[Mapping[str, Any]] = None
    plans: bool = False
    declined: bool = False


@dataclass(frozen=True)
class Allow:
    """The call runs. `by` says what allowed it: the setting `key`; the `allow` rules `rule_ids`, to be marked
    used; or the run's `answer` (with `key` when it was `once_per_run` that the answer satisfied). `without_results`: the
    results it gives a project's tasks are left out (`PlanChange.parts`), since nobody allowed them."""
    by: str
    key: Optional[str] = None
    rule_ids: tuple = ()
    answer: Optional[Answer] = None
    without_results: bool = False


@dataclass(frozen=True)
class Ask:
    """A person is asked. `options` are the option ids to offer, in order; the rest is what the card is worded
    from: for an OS tool's call, the `risk` with where it works and what it runs, and for a command the `prefix` an
    "always" would remember (None where none is offered) and whether a yes `covers` the run's later commands,
    or its later changes of the plan or of the diagrams the call changes; and the
    `project` (`Call.project`) an answer in this project is for, None where none is offered."""
    risk_class: str
    options: tuple
    tool: Tool
    arguments: Mapping[str, Any]
    host_id: Optional[str] = None
    model: Optional[str] = None
    site: Optional[str] = None
    always_ask: bool = False
    risk: Optional[Risk] = field(default=None, compare=False)
    prefix: Optional[tuple] = None
    covers: bool = False
    project: Optional[Mapping[str, Any]] = None


@dataclass(frozen=True)
class Refuse:
    """The call does not run. `reason` is for the model; `code` names the step that refused; `rule_ids` are the
    `deny` rules that matched, to be marked used."""
    code: str
    reason: str
    rule_ids: tuple = ()


@dataclass(frozen=True)
class Limit:
    """The run has reached a limit: `key`, its `value`, what was granted beyond it in the run (`raised`) and how
    far this call would be over the two together (`over`). The run stops and asks to allow more. `path` is the file
    whose edits failed, for `EDIT_FAILURES` alone."""
    key: str
    value: float
    raised: float
    over: float
    path: Optional[str] = None


Verdict = Union[Allow, Ask, Refuse, Limit]


def _setting(call: Call, key: str) -> Any:
    """The run's value for `key`; the built-in default for the profile where the run has none."""
    return setting_of(call.settings, call.profile, key)


def setting_of(settings, profile: str, key: str) -> Any:
    """A run's value for `key` among its `settings`; the built-in default for its `profile` where it has none."""
    if key in settings:
        return settings[key]
    descriptor = DEFAULTS[key]
    return descriptor.profile_defaults.get(profile, descriptor.default)


def limit_of(settings, profile: str, key: str) -> Any:
    """A run's limit `key` (`setting_of`): its number, 0 among them, or None, set as no limit (step 14, WP-325). A value
    that is neither is not read as no limit: the built-in default stands."""
    value = setting_of(settings, profile, key)
    return value if value is None or finite_number(value) else setting_of({}, profile, key)


def _site(site: Optional[str]) -> Optional[str]:
    return site.strip().lower() if isinstance(site, str) and site.strip() else None


def _folder(risk: Risk) -> Optional[str]:
    """The granted folder that holds the path a file tool's call names; None for a call that names none, or one
    outside."""
    if risk.command is not None or risk.where is None or risk.where.grant is None:
        return None
    return risk.where.grant.path


def _scope(risk: Risk) -> tuple:
    """What an earlier yes and a later call must share for the one to cover the other, beside the source and the
    class: whether a path is named and the folder that holds it; whether a command is run, contained and with the
    network; whether it reaches the network besides; where it keeps something for later; and which plan, or which diagrams, it changes."""
    file_call = risk.command is None and risk.where is not None
    ran = risk.command is not None
    return (file_call, _folder(risk), ran, risk.contained if ran else None, risk.network if ran else None,
            risk.reaches, risk.keeps.into if risk.keeps is not None else None,
            risk.plan.covered if risk.plan is not None else None)


def _answer_scope(answer: Answer) -> tuple:
    ran = answer.command is not None
    return (answer.path is not None and not ran, answer.folder if not ran else None, ran,
            bool(answer.contained) if ran else None, bool(answer.network) if ran else None, bool(answer.reaches),
            answer.into, answer.plan)


def _once(answer: Answer, call: Call, risk: Risk) -> bool:
    """Whether an earlier allowing answer meets `once_per_run` (or a folder's `ask`) for the call: the same source,
    class and scope (`_scope`), whatever the tool; or, for a command that names no file of a skill, a question that said
    its yes covers the later ones."""
    if (answer.option_id not in ALLOWING or answer.risk_class != risk.risk_class or answer.source != call.source):
        return False
    if answer.covers and risk.command is not None and risk.script is None:
        return True
    return _answer_scope(answer) == _scope(risk)


def _covers(answer: Answer, call: Call, risk: Risk) -> bool:
    """Whether an answer "for this run" covers the call: the same tool and source, class of risk, host and model,
    the same site, the same scope and command line, and the same outside server read from."""
    return (answer.option_id == ALLOW_RUN and answer.tool == call.tool.name and answer.source == call.source
            and answer.risk_class == risk.risk_class and answer.host_id == call.host_id and answer.model == call.model
            and _site(answer.site) == risk.site and _answer_scope(answer) == _scope(risk)
            and answer.command == risk.command
            and answer.server_id == (risk.reads.server_id if risk.reads is not None else None))


def _limit(call: Call) -> Optional[Limit]:
    calls = limit_of(call.settings, call.profile, MAX_TOOL_CALLS)
    if calls is not None:
        allowed = calls + call.raised_calls
        if call.tool_calls + 1 > allowed:  # this call would be one more
            return Limit(MAX_TOOL_CALLS, calls, call.raised_calls, call.tool_calls + 1 - allowed)
    return budget_limit(call.settings, call.profile, call.spent, call.raised_budget)


def budget_limit(settings: Mapping[str, Any], profile: str, spent: Optional[float], raised: float) -> Optional[Limit]:
    """Whether a run that has spent `spent` (None when not known, which never stops a run) has passed
    `limits.cost_budget` (the run's value, or the profile's built-in default) with what was granted beyond it
    (`raised`)."""
    descriptor = DEFAULTS[COST_BUDGET]
    budget = settings[COST_BUDGET] if COST_BUDGET in settings else descriptor.profile_defaults.get(
        profile, descriptor.default)
    if budget is None or spent is None or spent <= budget + raised:
        return None
    return Limit(COST_BUDGET, budget, raised, spent - (budget + raised))


def turn_limit(settings: dict, profile: str, turns: int, raised: float) -> Optional[Limit]:
    """Whether a run that has made `turns` requests of its model may not make one more: `limits.max_turns` (the
    run's value, or the profile's built-in default) with what was granted beyond it (`raised`) reached; never with no
    limit."""
    value = limit_of(settings, profile, MAX_TURNS)
    if value is None or turns + 1 <= value + raised:
        return None
    return Limit(MAX_TURNS, value, raised, turns + 1 - (value + raised))


def time_limit(settings: Mapping[str, Any], profile: str, worked: float, raised: float) -> Optional[Limit]:
    """Whether a run that has worked `worked` seconds (its stretches' times, every agent's, never the time between
    them) has reached `limits.max_minutes` (the run's value, or the profile's built-in default) with the minutes
    granted beyond it (`raised`). The limit, what was raised and how far over are in minutes."""
    value = setting_of(settings, profile, MAX_MINUTES)
    if value is None or worked < (value + raised) * 60:
        return None
    return Limit(MAX_MINUTES, value, raised, worked / 60 - (value + raised))


def time_left(settings: Mapping[str, Any], profile: str, worked: float, raised: float) -> Optional[float]:
    """How many seconds of work a run that has worked `worked` seconds has left under `limits.max_minutes` with the
    minutes `raised` (0 once reached); None with no limit."""
    value = setting_of(settings, profile, MAX_MINUTES)
    return None if value is None else max(0.0, (value + raised) * 60 - worked)


def edit_limit(failures: Mapping[str, int], raised: Mapping[str, float]) -> Optional[Limit]:
    """Whether a run whose `edit` calls failed `failures` times, by the path each named, has reached `EDIT_TRIES`
    failures of one path with what was granted beyond it for that path (`raised`): the first such path's limit."""
    for path, count in failures.items():
        more = raised.get(path, 0)
        if count >= EDIT_TRIES + more:
            return Limit(EDIT_FAILURES, EDIT_TRIES, more, count - (EDIT_TRIES + more), path)
    return None


def _offered(call: Call, risk: Risk, line: Optional[commands.Line], options: tuple) -> tuple:
    """`options`, with after each that lasts its form for the run's project alone where there is one (see the module)."""
    if call.project is None:
        return options
    folder = risk.where.path if risk.where is not None else None
    here = line is None or folder is not None and any(within(folder, one) for one in call.project['folders'])
    return tuple(each for option in options for each in (option, IN_PROJECT.get(option))
                 if each is not None and (each != ALLOW_PROJECT or here))


def lasting_allow(kind: str, tool: Tool) -> bool:
    """Whether "always" may be answered of a call of `tool` in a run of `kind`: not in a chat for an outside tool its server
    does not mark read-only, whose rule would let an agent's call of it, a write, run unasked. The executor asks this too
    before it writes a rule."""
    return kind != 'chat' or tool.server_id is None or bool(getattr(tool, 'read_only_hint', False))


def _ask(call: Call, risk: Risk, every: bool = False, line: Optional[commands.Line] = None,
         covers: bool = False) -> Verdict:
    """Ask, or refuse with nobody to ask. `every`: the call is asked every time, as an always-ask call is, offered
    once or no (a path outside the folders, or `Risk.ask_every`). `line`: the command the call runs, offered "always"
    and "never" for its prefix alone, and not at all without one; one that names a file of a skill (`Risk.script`) is
    offered once or no, as whether that skill's scripts may run is asked again at each command. `covers`: a yes covers
    the run's later commands."""
    name = call.tool.name
    if not call.can_ask:
        return Refuse(NOBODY, f'The call to {name} needs approval, and nobody is there to approve it.')
    found = commands.prefix(line) if line is not None else None
    if risk.always_ask or every or risk.script is not None:
        options: tuple = (ALLOW_ONCE, REJECT_ONCE)
    elif call.profile == 'cli':
        options = TERMINAL_OPTIONS
    elif line is not None:
        options = (ALLOW_ONCE, ALLOW_RUN, ALLOW_ALWAYS, REJECT_ONCE, REJECT_ALWAYS) if found else (
            ALLOW_ONCE, ALLOW_RUN, REJECT_ONCE)
    elif risk.where is not None or risk.keeps is not None or risk.plan is not None:
        options = (ALLOW_ONCE, ALLOW_RUN, REJECT_ONCE)
    else:
        options = (ALLOW_ONCE, ALLOW_RUN, ALLOW_SITE if risk.site else ALLOW_ALWAYS, REJECT_ONCE, REJECT_ALWAYS)
        if not lasting_allow(call.kind, call.tool):
            options = tuple(option for option in options if option != ALLOW_ALWAYS)
    options = _offered(call, risk, line, options)
    return Ask(risk.risk_class, options, call.tool, call.arguments, call.host_id, call.model, risk.site,
               risk.always_ask, risk, found if ALLOW_ALWAYS in options else None, covers,
               call.project if any(option in options for option in IN_PROJECT.values()) else None)


def _fixed(call: Call, risk: Risk, line: Optional[commands.Line]) -> Optional[Refuse]:
    """The refusals of step 1 that an OS tool's call adds: a blocked command; a write to a protected path or into a
    `read_only` folder."""
    name = call.tool.name
    if line is not None:
        found = commands.blocked(line)
        if found is not None:
            return Refuse(BLOCKED, f'The command is on Tureen’s blocked list ({found}), so {name} may not run it, '
                                   'whatever is allowed.')
    where = risk.where
    if line is None and where is not None and risk.risk_class == WRITE:
        if where.protected is not None:
            return Refuse(PROTECTED, f'{where.path} is protected: {name} may not change it. '
                                     + ('.git is changed through git alone.' if where.protected == 'git'
                                        else 'It is one of Tureen’s own folders.'))
        if where.grant is not None and where.grant.held:
            return Refuse(READ_ONLY, f'This run reviews a task of the project’s plan and changes no file, so {name} may not change {where.path}.')
        if where.grant is not None and where.grant.trust == FOLDER_READ_ONLY:
            return Refuse(READ_ONLY, f'{where.path} is in a folder the user made read-only, so {name} may not '
                                     'change it.')
    return None


def _command(call: Call, line: commands.Line, risk: Risk) -> Optional[Allow]:
    """A command's own steps before the setting: contained with the network off; the unasked list; the prefix rules,
    each piece covered by a rule or the list."""
    if risk.contained and not risk.network:
        return Allow(BY_CONTAINED)
    if commands.unasked(line):
        return Allow(BY_UNASKED)
    if line.unknown or not line.pieces or len(call.command_rules) != len(line.pieces):
        return None
    allowing: list = []
    for index, (words, rules) in enumerate(zip(line.pieces, call.command_rules)):
        if commands.reads(words):
            continue
        ids = [rule['id'] for rule in rules if rule['effect'] == 'allow']
        if not ids or index and line.joins[index - 1] == '|':  # a piece a rule covers may not read a pipe
            return None
        allowing += ids
    return Allow(BY_RULE, rule_ids=tuple(dict.fromkeys(allowing))) if allowing else None


def _plan(call: Call, risk: Risk) -> Verdict:
    """A call that changes a plan of the run's project, or draws a diagram of it (`Risk.plan`, WP-466, WP-468; "The plans of a project" in the
    module): the one place that decides it."""
    change = risk.plan
    assert change is not None
    if not change.results and not change.words:
        return Allow(BY_MARK)
    asking = _setting(call, PROJECT_PLANS_ASKING)
    if asking == ASKING[0] or asking == ASKING[1] and not change.words:
        return Allow(BY_SETTING, key=PROJECT_PLANS_ASKING)
    if asking == ASKING[1] and not change.again and (change.plan is not None or change.diagram is not None):
        for answer in call.answers:
            if (answer.option_id in ALLOWING and answer.covers and answer.source == call.source
                    and answer.plan == change.covered):
                return Allow(BY_ANSWER, key=PROJECT_PLANS_ASKING, answer=answer)
    if change.parts and (call.declined or not call.can_ask):
        return Allow(BY_MARK, without_results=True)
    return _ask(call, risk, every=asking != ASKING[1], covers=asking == ASKING[1])


def check(call: Call) -> Verdict:
    """The verdict on one call. ValueError for an unknown profile or risk."""
    if call.profile not in PROFILES:
        raise ValueError(f'Unknown profile {call.profile!r}')
    risk = as_risk(call.risk)
    name = call.tool.name
    outside = call.tool.server_id is not None
    line = commands.parse(risk.command) if risk.command is not None else None
    where = risk.where if line is None else None  # a command's folder is where it runs, not a path it names
    # 1. Fixed refusals. Nothing lifts these.
    if call.switched_off:
        return Refuse(SWITCHED_OFF, f'The tool {name} is switched off.')
    if call.kind == 'chat' and risk.risk_class in (WRITE, EXECUTE):
        if outside:
            server = getattr(call.tool, 'server_name', None) or call.tool.server_id
            return Refuse(CHAT, f'The tool {name} is from the outside MCP server {server}, which does not mark it '
                                'read-only, so it may change things, which a chat does not do. Such tools run in an '
                                'agent run, in the Agents section, not in a chat.')
        return Refuse(CHAT, f'The tool {name} may change files or run commands, which a chat does not do. Such '
                            'tools run in an agent run, in the Agents section, not in a chat.')
    fixed = _fixed(call, risk, line)
    if fixed is not None:
        return fixed
    # 2. Allowed models.
    if call.model_allowed is False:
        reason = (f'The model {call.model} is not among the allowed models, so {name} may not use it. '
                  'list_models lists the models this run may use.')
        return Refuse(MODEL, f'{reason} {OUTSIDE_MODELS}' if call.profile == 'mcp' else reason)
    # 3. A deny rule; a deny wins over an allow (as `rule_store.verdict` has it). For a command, one of its tool or
    # of the words of any of its pieces.
    denying = tuple(rule['id'] for rules in (call.rules, *call.command_rules, call.command_denies) for rule in rules
                    if rule['effect'] == 'deny')
    if denying:
        return Refuse(DENY, f'A rule the user set refuses this call to {name}.', tuple(dict.fromkeys(denying)))
    # While the run plans first (WP-285): a write, a paid call or one that changes something besides (`Risk.changes`:
    # git's fetch and push) is refused, whatever allows it below; a command not
    # on the unasked list runs only contained (in the sandbox, its folders held read-only by the tool), and where it
    # cannot be, it is asked about every time.
    if call.planning and risk.plan is None:
        if risk.risk_class in (WRITE, PAID) or risk.changes:
            words = PLANNING_DOCUMENT_WORDS if call.documents else PLANNING_WORDS
            return Refuse(PLANNING, f'{words} {PLANNING_PROJECT_WORDS}' if call.plans else words)
        if line is not None and not risk.contained and not commands.unasked(line):
            return _ask(call, risk, every=True)
    # 4. Limits, but for a tool that changes nothing but the run's own record (`Tool.unasked`, the agent's plan,
    # WP-265): it costs nothing, counts toward no limit, and is never asked about, whatever the profile or the setting.
    if getattr(call.tool, 'unasked', False):
        return Allow(BY_OWN)
    reached = _limit(call)
    if reached is not None:
        return reached
    if risk.unasked:  # a command the run keeps running (WP-266), a skill of its list (WP-299): never asked about
        return Allow(BY_RUNNING)
    if risk.plan is not None:
        return _plan(call, risk)
    if risk.always_ask:
        return _ask(call, risk, line=line)
    # What a call keeps for later sessions (`Risk.keeps`, WP-370) is asked about whatever would allow a write below: the
    # call typed, `--yes`, the setting, a rule. An answer "for this run" for the same tool and the same place alone covers it.
    if risk.keeps is not None:
        for answer in call.answers:
            if _covers(answer, call, risk):
                return Allow(BY_ANSWER, answer=answer)
        return _ask(call, risk)
    # 5. Whether to ask: not for the call the user typed; a path outside the folders always; a command by its own
    # steps; not for a class `--yes` named (which the settings carry as `never` too); else by class, or for an outside
    # tool by its trust level, or for a write in a granted folder by the folder's. An unknown value asks.
    if call.typed and call.kind == 'tool' and call.profile == 'cli':
        return Allow(BY_TYPED)
    if risk.ask_every or where is not None and not where.inside:
        return _ask(call, risk, every=True)
    if (line is not None and not risk.contained and risk.where is not None and risk.where.grant is not None
            and risk.where.grant.trust == FOLDER_READ_ONLY and not commands.unasked(line)):
        return _ask(call, risk, every=True)  # a command in a read-only folder, not held by the sandbox
    if line is not None:
        allowed = _command(call, line, risk)
        if allowed is not None:
            return allowed
    key = (HOST_SEARCH_ASKING if getattr(call.tool, 'by_host', False) and call.profile in WINDOW_PROFILES
           else f'approval.{risk.risk_class}')
    covers = False
    if (risk.risk_class in call.yes and risk.risk_class in SKIPPABLE and call.profile == 'cli'
            and (not risk.reaches or NETWORK in call.yes)):
        return Allow(BY_YES, key=key)
    if outside or risk.reads is not None:
        if call.trust == NEVER_ASK or call.trust == ASK_WRITES and risk.risk_class != WRITE:
            return Allow(BY_TRUST)
    elif where is not None and where.grant is not None and risk.risk_class == WRITE:
        if where.grant.trust == FOLDER_TRUSTED and not risk.reaches:
            return Allow(BY_TRUST)
        if where.grant.trust == FOLDER_TRUSTED:  # a write that reaches the network: the network's setting decides
            asking = _setting(call, f'approval.{NETWORK}')
            if asking == ASKING[0]:
                return Allow(BY_SETTING, key=f'approval.{NETWORK}')
            if asking == ASKING[1]:
                for answer in call.answers:
                    if _once(answer, call, risk):
                        return Allow(BY_ANSWER, key=f'approval.{NETWORK}', answer=answer)
        elif where.grant.trust == FOLDER_ASK:
            for answer in call.answers:
                if _once(answer, call, risk):
                    return Allow(BY_ANSWER, answer=answer)
    else:
        asking = _setting(call, key)
        if asking == ASKING[0]:
            return Allow(BY_SETTING, key=key)
        if asking == ASKING[1]:
            for answer in call.answers:
                if _once(answer, call, risk):
                    return Allow(BY_ANSWER, key=key, answer=answer)
            covers = line is not None and risk.script is None
    # 6. An allow rule, honoured even where the setting says `always`; then an answer for this run. A command's are
    # its pieces' (above): its tool's allow is not read, nor for a call that names a path, which its folder decides.
    allowing = tuple(rule['id'] for rule in call.rules
                     if rule['effect'] == 'allow') if line is None and where is None else ()
    if allowing:
        return Allow(BY_RULE, rule_ids=allowing)
    for answer in call.answers:
        if _covers(answer, call, risk):
            return Allow(BY_ANSWER, answer=answer)
    # 7. Ask, or refuse with nobody to ask.
    return _ask(call, risk, line=line, covers=covers)
