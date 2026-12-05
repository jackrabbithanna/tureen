"""The policy check: whether one tool call runs, is asked about, is refused or has reached a limit.

`check` is given every fact it needs in a `Call` and returns a verdict: `Allow`, `Ask`, `Refuse` or `Limit`. It
has no side effects: it reads no store, setting, rule or clock and writes nothing. The executor gathers the facts
(the run's resolved settings, `RuleDatabase.matching`, `SettingsDatabase.is_allowed`, the answers in the run's
log) and does the asking, the counting and the writing of rules.

The order is the layering rule's, and the first step that settles a call ends the check:
1. fixed refusals: the tool or its source switched off; a `write` or `execute` call in a chat;
2. allowed models; 3. a `deny` rule; 4. the limits; 5. whether to ask, from the class and `approval.<class>`, or for
an outside MCP server's tool (`Tool.server_id`) from its trust level instead (L5, `TRUST`);
6. an `allow` rule, or an answer "for this run" that covers the call; 7. ask, or refuse with nobody to ask.
A call marked always-ask passes 1 to 4 like any other and is then always asked, offered once or no.

Step 5 has two answers of "no need" before the setting's, each with its own `by`: the call the user typed (`typed`:
the one call of a `tool` run a command started, which the daemon marks, in `TYPED_CLASSES` alone, or an outside tool's
of any class, decision 6 of step 6), and a class `--yes` named for the run (`yes`; never `execute`; a command's
alone). So, in all: refusals (fixed, models, `deny`, limits), then always-ask, then typed, `--yes`, the setting or
the trust level, rules and answers. Neither lifts a refusal, a limit or an always-ask call, which asks even when
typed: with nobody to ask, it is refused. A command's run (`cli`) is offered the terminal's options
(`TERMINAL_OPTIONS`), which write no rule.

An outside tool's trust level stands where `approval.<class>` stands, and `approval.*` is not read for it: `ask`
asks every call; `ask_writes` asks a call of a tool its server does not mark read-only (class `write`, decision 2);
`never_ask` asks none (`by` `trust`). A level the check does not know asks. Its `deny` and `allow` rules are its own
(`mcp_tool`, matched by its server and its own name), and "for this run" covers it as any tool.

Reasons are for the model and are not translated; the executor words the card.
"""
from dataclasses import dataclass
from typing import Any, Mapping, Optional, Sequence, Union

from ..settings_descriptors import PROFILES
from ..settings_policy import ASKING, DESCRIPTORS, SKIPPABLE
from .types import EXECUTE, NETWORK, PAID, READ, WRITE, Risk, Tool, as_risk

# The answers an approval may offer, in the order they are offered.
ALLOW_ONCE = 'allow_once'
ALLOW_RUN = 'allow_run'  # for this run: kept in the run's log, never in a table
ALLOW_ALWAYS = 'allow_always'  # writes a `tool` rule
ALLOW_SITE = 'allow_site'  # writes a `site` rule
REJECT_ONCE = 'reject_once'
REJECT_ALWAYS = 'reject_always'  # writes a `deny` rule
OPTION_IDS = (ALLOW_ONCE, ALLOW_RUN, ALLOW_ALWAYS, ALLOW_SITE, REJECT_ONCE, REJECT_ALWAYS)
ALLOWING = (ALLOW_ONCE, ALLOW_RUN, ALLOW_ALWAYS, ALLOW_SITE)
# Each option's kind, ACP's four, for `events.permission_option`.
OPTION_KINDS = {ALLOW_ONCE: 'allow_once', ALLOW_RUN: 'allow_always', ALLOW_ALWAYS: 'allow_always',
                ALLOW_SITE: 'allow_always', REJECT_ONCE: 'reject_once', REJECT_ALWAYS: 'reject_always'}

# The classes a typed call of Tureen's own tools is not asked about. Decision 3 of step 3 names paid and network; read
# is never asked by default. `write` and `execute` wait for step 4 to widen this deliberately: a typed call of those
# classes is checked as any call is (fail closed). A typed call of an outside MCP server's tool is not asked about
# whatever its class (decision 6 of step 6: typing it is the approval).
TYPED_CLASSES = (PAID, NETWORK, READ)
# The options a terminal offers (the `cli` profile): its answers write no rule. An always-ask call is offered
# `allow_once` and `reject_once` alone, as from any profile.
TERMINAL_OPTIONS = (ALLOW_ONCE, ALLOW_RUN, REJECT_ONCE)

# What allowed a call.
BY_SETTING = 'setting'  # `approval.<class>` is `never`
BY_RULE = 'rule'  # an `allow` rule
BY_ANSWER = 'answer'  # an answer in this run: under `once_per_run`, or "for this run" covering the call
BY_TYPED = 'typed'  # the call the user typed on a command line
BY_YES = 'yes'  # a class `--yes` named for the run
BY_TRUST = 'trust'  # an outside tool's trust level asks nothing of this call

# Which step refused a call.
SWITCHED_OFF = 'switched_off'
CHAT = 'chat'
MODEL = 'model'
DENY = 'deny'
NOBODY = 'nobody'

# An outside MCP server's trust levels (`mcp_servers.TRUST`), a server's or one tool's: ask every call, ask a call of
# a tool not marked read-only, ask none.
ASK, ASK_WRITES, NEVER_ASK = 'ask', 'ask_writes', 'never_ask'
TRUST = (ASK, ASK_WRITES, NEVER_ASK)

# Where an outside client's models are allowed, said to its model after a model refused it (the `mcp` profile alone).
OUTSIDE_MODELS = 'The user allows the models outside clients may use in Tureen’s Preferences, on the MCP Clients page.'

MAX_TOOL_CALLS = 'limits.max_tool_calls'
COST_BUDGET = 'limits.cost_budget'
MAX_TURNS = 'limits.max_turns'
DEFAULTS = {descriptor.key: descriptor for descriptor in DESCRIPTORS}


@dataclass(frozen=True)
class Answer:
    """An answer given to an approval earlier in this run, read back from the run's log: the option chosen and
    the call it answered."""
    option_id: str
    tool: str
    risk_class: str
    host_id: Optional[str] = None
    model: Optional[str] = None
    site: Optional[str] = None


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
    whether the call is the one the user typed (honoured for a `tool` run of the `cli` profile alone, in
    `TYPED_CLASSES`, or of any class for an outside tool); `yes` the classes `--yes` named for the run (`SKIPPABLE` alone, for the `cli` profile alone).
    `trust` is an outside tool's trust level (`TRUST`), its own where it has one, else its server's, read as the
    call is checked; it stands in for `approval.*` for a tool with a `server_id`, and is not read for any other."""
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


@dataclass(frozen=True)
class Allow:
    """The call runs. `by` says what allowed it: the setting `key`; the `allow` rules `rule_ids`, to be marked
    used; or the run's `answer` (with `key` when it was `once_per_run` that the answer satisfied)."""
    by: str
    key: Optional[str] = None
    rule_ids: tuple = ()
    answer: Optional[Answer] = None


@dataclass(frozen=True)
class Ask:
    """A person is asked. `options` are the option ids to offer, in order; the rest is what the card is worded
    from."""
    risk_class: str
    options: tuple
    tool: Tool
    arguments: Mapping[str, Any]
    host_id: Optional[str] = None
    model: Optional[str] = None
    site: Optional[str] = None
    always_ask: bool = False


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
    far this call would be over the two together (`over`). The run stops and asks to allow more."""
    key: str
    value: float
    raised: float
    over: float


Verdict = Union[Allow, Ask, Refuse, Limit]


def _setting(call: Call, key: str) -> Any:
    """The run's value for `key`; the built-in default for the profile where the run has none."""
    if key in call.settings:
        return call.settings[key]
    descriptor = DEFAULTS[key]
    return descriptor.profile_defaults.get(call.profile, descriptor.default)


def _site(site: Optional[str]) -> Optional[str]:
    return site.strip().lower() if isinstance(site, str) and site.strip() else None


def _covers(answer: Answer, call: Call, risk: Risk) -> bool:
    """Whether an answer "for this run" covers the call: the same tool and class of risk, host and model, and the
    same site."""
    return (answer.option_id == ALLOW_RUN and answer.tool == call.tool.name and answer.risk_class == risk.risk_class
            and answer.host_id == call.host_id and answer.model == call.model and _site(answer.site) == risk.site)


def _limit(call: Call) -> Optional[Limit]:
    calls = _setting(call, MAX_TOOL_CALLS)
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
    run's value, or the profile's built-in default) with what was granted beyond it (`raised`) reached."""
    descriptor = DEFAULTS[MAX_TURNS]
    value = settings[MAX_TURNS] if MAX_TURNS in settings else descriptor.profile_defaults.get(profile, descriptor.default)
    if value is None or turns + 1 <= value + raised:
        return None
    return Limit(MAX_TURNS, value, raised, turns + 1 - (value + raised))


def _ask(call: Call, risk: Risk) -> Verdict:
    name = call.tool.name
    if not call.can_ask:
        return Refuse(NOBODY, f'The call to {name} needs approval, and nobody is there to approve it.')
    if risk.always_ask:
        options: tuple = (ALLOW_ONCE, REJECT_ONCE)
    elif call.profile == 'cli':
        options = TERMINAL_OPTIONS
    else:
        options = (ALLOW_ONCE, ALLOW_RUN, ALLOW_SITE if risk.site else ALLOW_ALWAYS, REJECT_ONCE, REJECT_ALWAYS)
    return Ask(risk.risk_class, options, call.tool, call.arguments, call.host_id, call.model, risk.site,
               risk.always_ask)


def check(call: Call) -> Verdict:
    """The verdict on one call. ValueError for an unknown profile or risk."""
    if call.profile not in PROFILES:
        raise ValueError(f'Unknown profile {call.profile!r}')
    risk = as_risk(call.risk)
    name = call.tool.name
    outside = call.tool.server_id is not None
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
    # 2. Allowed models.
    if call.model_allowed is False:
        reason = (f'The model {call.model} is not among the allowed models, so {name} may not use it. '
                  'list_models lists the models this run may use.')
        return Refuse(MODEL, f'{reason} {OUTSIDE_MODELS}' if call.profile == 'mcp' else reason)
    # 3. A deny rule; a deny wins over an allow (as `rule_store.verdict` has it).
    denying = tuple(rule['id'] for rule in call.rules if rule['effect'] == 'deny')
    if denying:
        return Refuse(DENY, f'A rule the user set refuses this call to {name}.', denying)
    # 4. Limits.
    reached = _limit(call)
    if reached is not None:
        return reached
    if risk.always_ask:
        return _ask(call, risk)
    # 5. Whether to ask: not for the call the user typed, nor for a class `--yes` named (which the settings carry
    # as `never` too); else by class, or for an outside tool by its trust level. An unknown value asks.
    if (call.typed and (outside or risk.risk_class in TYPED_CLASSES) and call.kind == 'tool'
            and call.profile == 'cli'):
        return Allow(BY_TYPED)
    key = f'approval.{risk.risk_class}'
    if risk.risk_class in call.yes and risk.risk_class in SKIPPABLE and call.profile == 'cli':
        return Allow(BY_YES, key=key)
    if outside:
        if call.trust == NEVER_ASK or call.trust == ASK_WRITES and risk.risk_class != WRITE:
            return Allow(BY_TRUST)
    else:
        asking = _setting(call, key)
        if asking == ASKING[0]:
            return Allow(BY_SETTING, key=key)
        if asking == ASKING[1]:
            for answer in call.answers:
                if answer.option_id in ALLOWING and answer.risk_class == risk.risk_class:
                    return Allow(BY_ANSWER, key=key, answer=answer)
    # 6. An allow rule, honoured even where the setting says `always`; then an answer for this run.
    allowing = tuple(rule['id'] for rule in call.rules if rule['effect'] == 'allow')
    if allowing:
        return Allow(BY_RULE, rule_ids=allowing)
    for answer in call.answers:
        if _covers(answer, call, risk):
            return Allow(BY_ANSWER, answer=answer)
    # 7. Ask, or refuse with nobody to ask.
    return _ask(call, risk)

