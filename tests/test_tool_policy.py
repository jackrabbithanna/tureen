"""The policy check: one table of calls and their verdicts, the risk a tool gives, and that the check is pure."""
import ast
import copy
import subprocess
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from types import MappingProxyType

from src.settings_policy import ASKING, PROJECT_PLANS_ASKING
from src.tools import policy
from src.tools import EXECUTE, NETWORK, PAID, READ, RISKS, WRITE, Risk, ToolContext, as_risk
from src.tools.policy import (ALLOW_ALWAYS, ALLOW_ONCE, ALLOW_RUN, ALLOW_SITE, BY_ANSWER, BY_RULE, BY_SETTING, BY_TYPED,
                              BY_YES, CHAT,
                              COST_BUDGET, DENY, MAX_TOOL_CALLS, MODEL, NOBODY, OPTION_IDS, OPTION_KINDS, REJECT_ALWAYS,
                              OUTSIDE_MODELS, PLANNING, PLANNING_DOCUMENT_WORDS, PLANNING_WORDS, REJECT_ONCE,
                              SWITCHED_OFF, Allow, Answer, Ask, Call, Limit, Refuse, check)
from src.tools.types import Keeps, PlanChange
from tool_kit import Execute, Fetch, Look, Note, Spend, Visit

ROOT = Path(__file__).resolve().parents[1]
NEVER, ONCE_PER_RUN, ALWAYS = ASKING
PROFILES = ('tab', 'cli', 'mcp', 'agent')
TOOLS = {READ: Look(), WRITE: Note(), EXECUTE: Execute(), NETWORK: Fetch(), PAID: Spend()}
VISIT = Visit()
CHANGES = Risk(NETWORK, changes=True)  # git's fetch, as its tool says it (WP-285)
PUBLIC, PRIVATE = {'url': 'https://Example.org/a'}, {'url': 'http://10.0.0.5/'}
PLANNED = Risk(WRITE, plan=PlanChange('p', '1', words=True))
KEPT = Risk(WRITE, keeps=Keeps('x'))
OF_PLAN = (ALLOW_ONCE, ALLOW_RUN, REJECT_ONCE)
TO_PLAN = Answer(ALLOW_RUN, TOOLS[WRITE].name, WRITE, covers=True, plan=('p', '1'))
PLAIN = (ALLOW_ONCE, ALLOW_RUN, ALLOW_ALWAYS, REJECT_ONCE, REJECT_ALWAYS)
SITED = (ALLOW_ONCE, ALLOW_RUN, ALLOW_SITE, REJECT_ONCE, REJECT_ALWAYS)
BARE = (ALLOW_ONCE, REJECT_ONCE)
TERMINAL = (ALLOW_ONCE, ALLOW_RUN, REJECT_ONCE)  # a command's: no rule written


def settings(**asking):
    """Resolved settings with every class at `always` unless given, 20 calls and no budget."""
    values = {f'approval.{risk}': ALWAYS for risk in RISKS}
    values.update({f'approval.{risk}': value for risk, value in asking.items()})
    values.update({MAX_TOOL_CALLS: 20, 'limits.max_turns': 12, 'limits.parallel_tool_calls': 2, COST_BUDGET: None,
                   'approval.wait_seconds': 300})
    return values


def call(risk=READ, tool=None, arguments=None, kind='tool', profile='tab', can_ask=True, values=None, **facts):
    tool = tool or TOOLS[risk.risk_class if isinstance(risk, Risk) else risk]
    arguments = {} if arguments is None else arguments
    given = tool.risk(arguments, ToolContext()) if tool is VISIT else risk
    return Call(tool, given, arguments, kind, profile, settings() if values is None else values, can_ask=can_ask,
                **facts)


def rule(rule_id, effect='allow', kind='tool'):
    return {'id': rule_id, 'kind': kind, 'effect': effect, 'profile': ''}


def answer(option, risk=READ, tool=None, **called):
    return Answer(option, tool or TOOLS[risk].name, risk, **called)


def seen(verdict):
    """The verdict in a form a row can state."""
    if isinstance(verdict, Allow):
        return ('allow', verdict.by, verdict.key, verdict.rule_ids,
                verdict.answer.option_id if verdict.answer else None)
    if isinstance(verdict, Ask):
        return ('ask', verdict.risk_class, verdict.options, verdict.always_ask, verdict.site)
    if isinstance(verdict, Refuse):
        return ('refuse', verdict.code, verdict.rule_ids)
    assert isinstance(verdict, Limit)
    return ('limit', verdict.key, verdict.value, verdict.raised, verdict.over)


def asks(risk=READ, options=PLAIN, always_ask=False, site=None):
    return ('ask', risk, options, always_ask, site)


def by_setting(risk=READ):
    return ('allow', BY_SETTING, f'approval.{risk}', (), None)


def by_yes(risk=READ):
    return ('allow', BY_YES, f'approval.{risk}', (), None)


# The call the user typed: the one call of a `tool` run a command started, which the daemon marks.
TYPED = {'kind': 'tool', 'profile': 'cli', 'typed': True}
BY_TYPING = ('allow', BY_TYPED, None, (), None)


def refused(code, rule_ids=()):
    return ('refuse', code, rule_ids)


def rows():
    """(name, call, what the check says)."""
    run = answer(ALLOW_RUN, host_id='h1', model='m1')
    yield from [
        # Each class under each value of `approval.<class>`.
        *((f'{risk} under {asking}', call(risk, values=settings(**{risk: asking})),
           by_setting(risk) if asking == NEVER else asks(risk))
          for risk in RISKS for asking in ASKING),
        # Each step of the order, and an earlier step winning over a later one.
        ('1 switched off beats never and an allow rule', call(values=settings(read=NEVER), switched_off=True,
                                                               rules=(rule(1),)), refused(SWITCHED_OFF)),
        ('1 the chat rule beats an allow rule', call(WRITE, kind='chat', rules=(rule(1),)), refused(CHAT)),
        ('1 the chat rule beats never', call(EXECUTE, kind='chat', values=settings(execute=NEVER)), refused(CHAT)),
        ('2 a model not allowed is refused', call(PAID, host_id='h1', model='m1', model_allowed=False), refused(MODEL)),
        ('2 a model not allowed beats an allow rule and never',
         call(PAID, model='m1', model_allowed=False, rules=(rule(1),), values=settings(paid=NEVER)), refused(MODEL)),
        ('2 an allowed model goes on', call(PAID, model='m1', model_allowed=True), asks(PAID)),
        ('2 a call with no model goes on', call(PAID, model_allowed=None), asks(PAID)),
        ('3 a deny rule beats never', call(values=settings(read=NEVER), rules=(rule(4, 'deny'),)), refused(DENY, (4,))),
        ('3 a deny wins over an allow', call(rules=(rule(1), rule(2, 'deny'))), refused(DENY, (2,))),
        ('3 a deny rule beats a limit', call(rules=(rule(3, 'deny'),), tool_calls=20), refused(DENY, (3,))),
        ('4 a limit beats an allow rule', call(rules=(rule(1),), tool_calls=20), ('limit', MAX_TOOL_CALLS, 20, 0, 1)),
        ('4 a limit beats never', call(values=settings(read=NEVER), tool_calls=20), ('limit', MAX_TOOL_CALLS, 20, 0, 1)),
        ('6 an allow rule beats always', call(rules=(rule(1), rule(5))), ('allow', BY_RULE, None, (1, 5), None)),
        ('6 an allow rule under once_per_run', call(values=settings(read=ONCE_PER_RUN), rules=(rule(1),)),
         ('allow', BY_RULE, None, (1,), None)),
        ('7 nothing allows: ask', call(), asks()),
        ('7 nobody to ask: refuse', call(can_ask=False), refused(NOBODY)),
        # Asked every time, by its tool's mark: no setting, rule, answer or `--yes` lets it through, and a typed call runs.
        *((f'every time under {asking}', call(Risk(WRITE, ask_every=True), tool=TOOLS[WRITE], values=settings(write=asking)),
           asks(WRITE, BARE)) for asking in ASKING),
        ('every time beats a rule and an answer', call(Risk(WRITE, ask_every=True), tool=TOOLS[WRITE], rules=(rule(1),),
                                                       answers=(answer(ALLOW_RUN, WRITE),)), asks(WRITE, BARE)),
        ('every time beats yes', call(Risk(WRITE, ask_every=True), tool=TOOLS[WRITE], profile='cli',
                                      yes=frozenset({WRITE})), asks(WRITE, BARE)),
        ('every time, typed', call(Risk(WRITE, ask_every=True), tool=TOOLS[WRITE], **TYPED), BY_TYPING),
        # Each profile, with and without somebody to ask.
        *((f'{profile} can ask {can}', call(NETWORK, profile=profile, can_ask=can),
           asks(NETWORK, TERMINAL if profile == 'cli' else PLAIN) if can else refused(NOBODY))
          for profile in PROFILES for can in (True, False)),
        *((f'{profile} under never, nobody to ask', call(profile=profile, can_ask=False, values=settings(read=NEVER)),
           by_setting()) for profile in PROFILES),
        # Each kind of rule, as allow and as deny.
        *((f'a {kind} rule allows', call(EXECUTE, rules=(rule(7, kind=kind),)), ('allow', BY_RULE, None, (7,), None))
          for kind in ('tool', 'mcp_tool', 'command', 'site')),
        *((f'a {kind} rule denies', call(EXECUTE, rules=(rule(8, 'deny', kind),), values=settings(execute=NEVER)),
           refused(DENY, (8,))) for kind in ('tool', 'mcp_tool', 'command', 'site')),
        # once_per_run before and after an answer.
        ('once_per_run before an answer', call(WRITE, values=settings(write=ONCE_PER_RUN)), asks(WRITE)),
        *((f'once_per_run after {option}', call(WRITE, values=settings(write=ONCE_PER_RUN),
                                                answers=(answer(option, WRITE),)),
           ('allow', BY_ANSWER, 'approval.write', (), option))
          for option in (ALLOW_ONCE, ALLOW_RUN, ALLOW_ALWAYS, ALLOW_SITE)),
        ('once_per_run after an answer to another tool of the class',
         call(NETWORK, values=settings(network=ONCE_PER_RUN), answers=(answer(ALLOW_ONCE, NETWORK, tool='other'),)),
         ('allow', BY_ANSWER, 'approval.network', (), ALLOW_ONCE)),
        # An earlier yes covers a call only of the same source (step 7): one tool's answer never crosses to another
        # source's tool, nor an answer whose tool's source is not known to a call whose is.
        ('once_per_run after an answer to the same source', call(
            WRITE, values=settings(write=ONCE_PER_RUN), source='kit',
            answers=(answer(ALLOW_ONCE, WRITE, tool='other', source='kit'),)),
         ('allow', BY_ANSWER, 'approval.write', (), ALLOW_ONCE)),
        ('once_per_run not after an answer to another source', call(
            WRITE, values=settings(write=ONCE_PER_RUN), source='kit',
            answers=(answer(ALLOW_ONCE, WRITE, tool='other', source='tureen'),)), asks(WRITE)),
        ('once_per_run not after an answer of no source', call(
            WRITE, values=settings(write=ONCE_PER_RUN), source='kit', answers=(answer(ALLOW_ONCE, WRITE),)),
         asks(WRITE)),
        ('allow_run not for the same tool of another source', call(
            source='kit', answers=(answer(ALLOW_RUN, source='os'),)), asks()),
        ('once_per_run after an answer for another class',
         call(WRITE, values=settings(write=ONCE_PER_RUN), answers=(answer(ALLOW_ONCE, NETWORK),)), asks(WRITE)),
        ('once_per_run after a no', call(WRITE, values=settings(write=ONCE_PER_RUN),
                                         answers=(answer(REJECT_ONCE, WRITE), answer(REJECT_ALWAYS, WRITE))),
         asks(WRITE)),
        ('always is not satisfied by an earlier allow once', call(answers=(answer(ALLOW_ONCE),)), asks()),
        # An answer for this run, covering and not.
        ('allow_run covers the same tool, host and model', call(host_id='h1', model='m1', answers=(run,)),
         ('allow', BY_ANSWER, None, (), ALLOW_RUN)),
        ('allow_run covers a call with no model', call(answers=(answer(ALLOW_RUN),)),
         ('allow', BY_ANSWER, None, (), ALLOW_RUN)),
        ('allow_run not for another tool', call(host_id='h1', model='m1',
                                                answers=(answer(ALLOW_RUN, tool='kit_other', host_id='h1', model='m1'),)),
         asks()),
        ('allow_run not for another model', call(host_id='h1', model='m2', answers=(run,)), asks()),
        ('allow_run not for another host', call(host_id='h2', model='m1', answers=(run,)), asks()),
        ('allow_run not for a call with no model', call(answers=(run,)), asks()),
        ('allow_run not for another class of the same tool', call(PAID, tool=TOOLS[READ], answers=(answer(ALLOW_RUN),)),
         asks(PAID)),
        ('allow_run covers the same site', call(tool=VISIT, arguments=PUBLIC,
                                                answers=(answer(ALLOW_RUN, NETWORK, VISIT.name, site='EXAMPLE.org'),)),
         ('allow', BY_ANSWER, None, (), ALLOW_RUN)),
        ('allow_run not for another site', call(tool=VISIT, arguments=PUBLIC,
                                                answers=(answer(ALLOW_RUN, NETWORK, VISIT.name, site='example.net'),)),
         asks(NETWORK, SITED, site='example.org')),
        ('allow_once does not cover a later call', call(answers=(answer(ALLOW_ONCE),)), asks()),
        ('allow_always in the run does not cover: its rule does', call(answers=(answer(ALLOW_ALWAYS),)), asks()),
        ('reject_once covers nothing later', call(values=settings(read=ONCE_PER_RUN),
                                                  answers=(answer(REJECT_ONCE),)), asks()),
        # The chat rule.
        ('chat refuses write', call(WRITE, kind='chat'), refused(CHAT)),
        ('chat refuses execute', call(EXECUTE, kind='chat'), refused(CHAT)),
        ('a tool run is not refused write', call(WRITE, kind='tool', values=settings(write=NEVER)), by_setting(WRITE)),
        ('an agent run is not refused execute', call(EXECUTE, kind='agent'), asks(EXECUTE)),
        ('chat allows read under never', call(READ, kind='chat', values=settings(read=NEVER)), by_setting()),
        ('chat asks for paid', call(PAID, kind='chat'), asks(PAID)),
        ('chat asks for network', call(NETWORK, kind='chat'), asks(NETWORK)),
        # The always-ask mark.
        ('always-ask against never', call(tool=VISIT, arguments=PRIVATE, values=settings(network=NEVER)),
         asks(NETWORK, BARE, True, '10.0.0.5')),
        ('always-ask against an allow rule', call(tool=VISIT, arguments=PRIVATE, rules=(rule(1, kind='site'),)),
         asks(NETWORK, BARE, True, '10.0.0.5')),
        ('always-ask against a run answer', call(tool=VISIT, arguments=PRIVATE,
                                                 answers=(answer(ALLOW_RUN, NETWORK, VISIT.name, site='10.0.0.5'),)),
         asks(NETWORK, BARE, True, '10.0.0.5')),
        ('always-ask against once_per_run answered', call(tool=VISIT, arguments=PRIVATE,
                                                          values=settings(network=ONCE_PER_RUN),
                                                          answers=(answer(ALLOW_ONCE, NETWORK, VISIT.name),)),
         asks(NETWORK, BARE, True, '10.0.0.5')),
        ('always-ask against a deny rule', call(tool=VISIT, arguments=PRIVATE, rules=(rule(2, 'deny', 'site'),)),
         refused(DENY, (2,))),
        ('always-ask against a limit', call(tool=VISIT, arguments=PRIVATE, tool_calls=20),
         ('limit', MAX_TOOL_CALLS, 20, 0, 1)),
        ('always-ask switched off', call(tool=VISIT, arguments=PRIVATE, switched_off=True), refused(SWITCHED_OFF)),
        ('always-ask with nobody to ask', call(tool=VISIT, arguments=PRIVATE, can_ask=False,
                                               values=settings(network=NEVER)), refused(NOBODY)),
        ('always-ask on localhost', call(tool=VISIT, arguments={'url': 'http://localhost:8080/'}),
         asks(NETWORK, BARE, True, 'localhost')),
        # The call the user typed: not asked about whatever its class (decision 6 of step 7: typing is the approval, a
        # write and an execute included), whoever could be asked; refusals, limits and the always-ask mark come first.
        *((f'typed {risk} under always', call(risk, **TYPED), BY_TYPING) for risk in RISKS),
        *((f'typed {risk} with nobody to ask', call(risk, can_ask=False, **TYPED), BY_TYPING) for risk in RISKS),
        ('typed write under never', call(WRITE, values=settings(write=NEVER), **TYPED), BY_TYPING),
        ('typed write with yes write', call(WRITE, can_ask=False, yes=frozenset({WRITE}), **TYPED), BY_TYPING),
        ('typed execute with yes execute', call(EXECUTE, can_ask=False, yes=frozenset({EXECUTE}), **TYPED),
         BY_TYPING),
        ('typed with nobody to ask', call(PAID, can_ask=False, **TYPED), BY_TYPING),
        ('typed beats an allow rule', call(NETWORK, rules=(rule(1),), **TYPED), BY_TYPING),
        ('typed switched off', call(switched_off=True, **TYPED), refused(SWITCHED_OFF)),
        ('typed to a model not allowed', call(PAID, host_id='h1', model='m1', model_allowed=False, **TYPED),
         refused(MODEL)),
        ('typed against a deny rule', call(NETWORK, rules=(rule(2, 'deny'),), **TYPED), refused(DENY, (2,))),
        ('typed over the limit', call(tool_calls=20, **TYPED), ('limit', MAX_TOOL_CALLS, 20, 0, 1)),
        ('typed over the budget', call(PAID, spent=1.5, values={**settings(), COST_BUDGET: 1.0}, **TYPED),
         ('limit', COST_BUDGET, 1.0, 0, 0.5)),
        ('typed always-ask asks', call(tool=VISIT, arguments=PRIVATE, **TYPED), asks(NETWORK, BARE, True, '10.0.0.5')),
        ('typed always-ask with nobody to ask', call(tool=VISIT, arguments=PRIVATE, can_ask=False, **TYPED),
         refused(NOBODY)),
        ('typed public site', call(tool=VISIT, arguments=PUBLIC, can_ask=False, **TYPED), BY_TYPING),
        ('typed beats yes', call(NETWORK, yes=frozenset({NETWORK}), **TYPED), BY_TYPING),
        # The mark counts only on a tool run of the cli profile.
        ('typed in a chat asks', call(NETWORK, kind='chat', profile='cli', typed=True), asks(NETWORK, TERMINAL)),
        *((f'typed from {profile} asks', call(NETWORK, profile=profile, typed=True), asks(NETWORK))
          for profile in PROFILES if profile != 'cli'),
        # `--yes`: the four classes, for a command's run; never execute; not over a refusal, a limit or always-ask.
        *((f'yes {risk}', call(risk, profile='cli', yes=frozenset({risk})), by_yes(risk))
          for risk in (PAID, READ, WRITE, NETWORK)),
        *((f'yes {risk} with nobody to ask', call(risk, can_ask=False, profile='cli', yes=frozenset({risk})),
           by_yes(risk)) for risk in (PAID, READ, WRITE, NETWORK)),
        ('yes for another class asks', call(NETWORK, profile='cli', yes=frozenset({PAID})), asks(NETWORK, TERMINAL)),
        ('yes never covers execute', call(EXECUTE, profile='cli', yes=frozenset({EXECUTE})), asks(EXECUTE, TERMINAL)),
        *((f'yes never for {profile}', call(NETWORK, profile=profile, yes=frozenset({NETWORK})), asks(NETWORK))
          for profile in PROFILES if profile != 'cli'),
        ('yes not over a deny rule', call(NETWORK, profile='cli', rules=(rule(3, 'deny'),), yes=frozenset({NETWORK})),
         refused(DENY, (3,))),
        ('yes not over a model not allowed', call(PAID, profile='cli', model='m1', model_allowed=False,
                                                  yes=frozenset({PAID})), refused(MODEL)),
        ('yes not over the limit', call(tool_calls=20, profile='cli', yes=frozenset({READ})),
         ('limit', MAX_TOOL_CALLS, 20, 0, 1)),
        ('yes not over the chat rule', call(WRITE, kind='chat', profile='cli', yes=frozenset({WRITE})), refused(CHAT)),
        ('yes network not over always-ask', call(tool=VISIT, arguments=PRIVATE, profile='cli',
                                                 yes=frozenset({NETWORK})), asks(NETWORK, BARE, True, '10.0.0.5')),
        ('yes network, always-ask, nobody to ask', call(tool=VISIT, arguments=PRIVATE, can_ask=False, profile='cli',
                                                        yes=frozenset({NETWORK})), refused(NOBODY)),
        # A terminal's answers write no rule: a command's run is offered once, for this run, or no.
        ('cli is offered the terminal options', call(NETWORK, profile='cli'), asks(NETWORK, TERMINAL)),
        ('cli is offered them for a site too', call(tool=VISIT, arguments=PUBLIC, profile='cli'),
         asks(NETWORK, TERMINAL, site='example.org')),
        # The options offered.
        ('a site-bound call is offered allow_site', call(tool=VISIT, arguments=PUBLIC),
         asks(NETWORK, SITED, site='example.org')),
        ('a plain call is offered allow_always', call(NETWORK), asks(NETWORK)),
        ('a site-bound call allowed by a site rule', call(tool=VISIT, arguments=PUBLIC, rules=(rule(9, kind='site'),)),
         ('allow', BY_RULE, None, (9,), None)),
        # The limit on tool calls, with a raise.
        ('tool calls under the limit', call(tool_calls=18), asks()),
        ('the call at the limit', call(tool_calls=19), asks()),
        ('the call over the limit', call(tool_calls=20), ('limit', MAX_TOOL_CALLS, 20, 0, 1)),
        ('far over the limit', call(tool_calls=24), ('limit', MAX_TOOL_CALLS, 20, 0, 5)),
        ('over the limit, raised', call(tool_calls=20, raised_calls=5), asks()),
        ('at the raised limit', call(tool_calls=24, raised_calls=5), asks()),
        ('over the raised limit', call(tool_calls=25, raised_calls=5), ('limit', MAX_TOOL_CALLS, 20, 5, 1)),
        ('a limit of none', call(values={**settings(), MAX_TOOL_CALLS: 0}), ('limit', MAX_TOOL_CALLS, 0, 0, 1)),
        # The cost budget.
        ('no budget, any spend', call(PAID, spent=1000.0), asks(PAID)),
        ('under the budget', call(PAID, spent=0.5, values={**settings(), COST_BUDGET: 1.0}), asks(PAID)),
        ('at the budget', call(PAID, spent=1.0, values={**settings(), COST_BUDGET: 1.0}), asks(PAID)),
        ('over the budget', call(PAID, spent=1.5, values={**settings(), COST_BUDGET: 1.0}),
         ('limit', COST_BUDGET, 1.0, 0, 0.5)),
        ('over the budget, raised', call(PAID, spent=1.5, raised_budget=1.0, values={**settings(), COST_BUDGET: 1.0}),
         asks(PAID)),
        ('a spend not known', call(PAID, spent=None, values={**settings(), COST_BUDGET: 1.0}), asks(PAID)),
        ('the budget holds for any class', call(values={**settings(read=NEVER), COST_BUDGET: 0}, spent=0.25),
         ('limit', COST_BUDGET, 0, 0, 0.25)),
        ('the call limit before the budget', call(tool_calls=20, spent=5.0, values={**settings(), COST_BUDGET: 1.0}),
         ('limit', MAX_TOOL_CALLS, 20, 0, 1)),
        # Settings a run lacks take the built-in default for the profile; an unknown value asks.
        ('a missing value: read never for a tab', call(values={}), by_setting()),
        ('a missing value: network always', call(NETWORK, values={}), asks(NETWORK)),
        ('a missing limit: none for a tab', call(values={}, tool_calls=110), by_setting()),
        ('a missing limit: 100 for a terminal', call(values={}, tool_calls=110, profile='cli'),
         ('limit', MAX_TOOL_CALLS, 100, 0, 11)),
        ('a missing limit: 50 for mcp', call(values={}, tool_calls=30, profile='mcp'), by_setting()),
        ('an unknown value asks', call(values=settings(read='sometimes')), asks()),
        # A trust level is an outside tool's alone (`test_mcp_policy`): Tureen's own tools never read one.
        ('a trust level is not read for an own tool', call(values=settings(read=NEVER), trust='ask'), by_setting()),
        # While the run plans first (WP-285): a write or a paid call refused, whatever would allow it; the rest as ever.
        *((f'planning: {risk} refused under never', call(risk, values=settings(**{risk: NEVER}), planning=True),
           refused(PLANNING)) for risk in (WRITE, PAID)),
        ('planning: a write refused under an allow rule', call(WRITE, rules=(rule(1),), planning=True),
         refused(PLANNING)),
        ('planning: a write refused under yes', call(WRITE, profile='cli', yes=frozenset({WRITE}), planning=True),
         refused(PLANNING)),
        ('planning: a write refused when typed', call(WRITE, planning=True, **TYPED), refused(PLANNING)),
        ('planning: a write refused after an answer for the run', call(WRITE, answers=(answer(ALLOW_RUN, WRITE),),
                                                                       planning=True), refused(PLANNING)),
        ('planning: a deny rule still names its rule', call(WRITE, rules=(rule(2, 'deny'),), planning=True),
         refused(DENY, (2,))),
        ('planning: the switch off before it', call(WRITE, switched_off=True, planning=True), refused(SWITCHED_OFF)),
        ('planning: a read as its setting says', call(values=settings(read=NEVER), planning=True), by_setting()),
        ('planning: the network as its setting says', call(NETWORK, planning=True), asks(NETWORK)),
        ('planning: a write refused with nobody to ask', call(WRITE, can_ask=False, planning=True),
         refused(PLANNING)),
        # A call that changes something though its class is network (git's fetch and push, `Risk.changes`).
        ('planning: a change refused under never', call(tool=TOOLS[NETWORK], risk=CHANGES, planning=True,
                                                        values=settings(network=NEVER)), refused(PLANNING)),
        ('planning: a change refused under yes', call(tool=TOOLS[NETWORK], risk=CHANGES, profile='cli',
                                                      yes=frozenset({NETWORK}), planning=True), refused(PLANNING)),
        ('planning: a change refused under an allow rule', call(tool=TOOLS[NETWORK], risk=CHANGES, rules=(rule(1),),
                                                                planning=True), refused(PLANNING)),
        ('approved: a change under never as its setting says', call(tool=TOOLS[NETWORK], risk=CHANGES,
                                                                    values=settings(network=NEVER)), by_setting(NETWORK)),
        ('approved: a change asked as its setting says', call(tool=TOOLS[NETWORK], risk=CHANGES), asks(NETWORK)),
        # A change of a plan of the run's project (WP-466): its own setting's, whatever else would allow it, and a yes to one is that plan's alone.
        ('a plan: once per run where nothing is set', call(PLANNED, values={}), asks(WRITE, OF_PLAN)),
        *((f'a plan: {asking}, its class under {other}', call(PLANNED, values={**settings(write=other), PROJECT_PLANS_ASKING: asking}), said)
          for other in ASKING for asking, said in ((NEVER, ('allow', BY_SETTING, PROJECT_PLANS_ASKING, (), None)), (ONCE_PER_RUN, asks(WRITE, OF_PLAN)),
                                                   (ALWAYS, asks(WRITE, BARE)))),
        ('a plan: no allow rule, no yes and no typed call', call(PLANNED, rules=(rule(1),), yes=frozenset({WRITE}), **TYPED), asks(WRITE, OF_PLAN)),
        ('a plan: a deny rule', call(PLANNED, rules=(rule(2, 'deny'),)), refused(DENY, (2,))),
        ('a plan: while the run plans', call(PLANNED, planning=True), asks(WRITE, OF_PLAN)),
        ('a plan: nobody to ask', call(PLANNED, can_ask=False), refused(NOBODY)),
        ('a plan: after a yes to it', call(PLANNED, answers=(TO_PLAN,)), ('allow', BY_ANSWER, PROJECT_PLANS_ASKING, (), ALLOW_RUN)),
        *((f'a plan: after a yes to {what}', call(PLANNED, answers=(given,)), asks(WRITE, OF_PLAN)) for what, given in (
            ('another plan', replace(TO_PLAN, plan=('p', '2'))), ('one of another project', replace(TO_PLAN, plan=('q', '1'))), ('its own class', answer(ALLOW_RUN, WRITE)),
            ('a note', answer(ALLOW_RUN, WRITE, into='x')))),
        *((f'{risk}: after a yes to a plan, under {asking}', call(risk, values=settings(**{risk: asking}), answers=(replace(TO_PLAN, tool=TOOLS[risk].name, risk_class=risk),)),
           by_setting(risk) if asking == NEVER else asks(risk)) for risk in RISKS for asking in ASKING),
        ('a note: after a yes to a plan', call(KEPT, answers=(replace(TO_PLAN, tool=TOOLS[WRITE].name),)), seen(check(call(KEPT)))),
        ('a command: after a yes to a plan', call(EXECUTE, values=settings(execute=ONCE_PER_RUN), answers=(replace(TO_PLAN, risk_class=EXECUTE),)),
         seen(check(call(EXECUTE, values=settings(execute=ONCE_PER_RUN))))),
        ('an outside tool: after a yes to a plan', call(WRITE, source='kit', trust='ask', answers=(replace(TO_PLAN, source='kit'),)),
         seen(check(call(WRITE, source='kit', trust='ask')))),
    ]


class PolicyTests(unittest.TestCase):
    def test_each_call_gets_its_verdict(self):
        names = set()
        for name, given, expected in rows():
            with self.subTest(name):
                self.assertNotIn(name, names)
                names.add(name)
                self.assertEqual(seen(check(given)), expected)

    def test_a_verdict_carries_what_the_executor_needs(self):
        fetch = TOOLS[NETWORK]
        asked = check(call(NETWORK, arguments={'url': 'https://example.org'}, host_id='h1', model='m1'))
        self.assertIsInstance(asked, Ask)
        self.assertIs(asked.tool, fetch)
        self.assertEqual((asked.arguments, asked.host_id, asked.model), ({'url': 'https://example.org'}, 'h1', 'm1'))
        self.assertEqual([OPTION_KINDS[option] for option in asked.options],
                         ['allow_once', 'allow_always', 'allow_always', 'reject_once', 'reject_always'])
        self.assertEqual(set(OPTION_KINDS), set(OPTION_IDS))
        given = answer(ALLOW_RUN)
        self.assertIs(check(call(answers=(given,))).answer, given)
        for verdict in (check(call(WRITE, kind='chat')), check(call(model='m9', model_allowed=False)),
                        check(call(can_ask=False)), check(call(switched_off=True)),
                        check(call(rules=(rule(1, 'deny'),)))):
            with self.subTest(verdict.code):
                self.assertIsInstance(verdict.reason, str)
                self.assertTrue(verdict.reason.endswith('.'))
                self.assertIn(TOOLS[READ].name if verdict.code != CHAT else TOOLS[WRITE].name, verdict.reason)
        self.assertIn('Agents', check(call(EXECUTE, kind='chat')).reason)
        self.assertIn('nobody', check(call(can_ask=False)).reason)
        self.assertIn('m9', check(call(model='m9', model_allowed=False)).reason)
        # An outside client's model is told where the user allows its models; no other profile's is.
        for profile in PROFILES:
            with self.subTest(profile=profile):
                reason = check(call(model='m9', model_allowed=False, profile=profile)).reason
                self.assertEqual(reason.endswith(OUTSIDE_MODELS), profile == 'mcp')
        self.assertIn('MCP Clients page', OUTSIDE_MODELS)

    def test_a_refusal_while_planning_names_write_plan_to_the_agent_that_may_write_the_document(self):
        self.assertEqual(PLANNING_WORDS, (
            'The plan is not approved yet, so nothing is changed and no paid call is made. Write the steps with '
            'update_plan and answer with the plan; the person approves it or sends it back.'))
        self.assertEqual(PLANNING_DOCUMENT_WORDS, (
            'The plan is not approved yet, so nothing was changed and no paid call was made. Write the plan with '
            'write_plan, then answer in one short paragraph that the plan is ready; the person approves it or sends it '
            'back. Do not say that anything was changed.'))
        self.assertFalse(call().documents)
        for given in (call(WRITE, planning=True), call(PAID, planning=True),
                      call(tool=TOOLS[NETWORK], risk=CHANGES, planning=True)):
            with self.subTest(given.tool.name):
                self.assertEqual(check(given), Refuse(PLANNING, PLANNING_WORDS))
                self.assertEqual(check(replace(given, documents=True)), Refuse(PLANNING, PLANNING_DOCUMENT_WORDS))
        # The field changes those words alone: every verdict of the table is the same with it.
        for name, given, expected in rows():
            with self.subTest(name):
                self.assertEqual(seen(check(replace(given, documents=True))), expected)

    def test_an_outside_server_s_tool_has_its_trust_level_in_the_place_of_approval(self):
        # WP-155 (`test_mcp_policy` has the whole table): `approval.network` is not read for it, its level is.
        fetch = Fetch()
        fetch.server_id = 'server'
        values = settings(network=NEVER)
        self.assertEqual(check(call(NETWORK, fetch, values=values, trust='ask')), Ask(
            NETWORK, PLAIN, fetch, {}))
        self.assertEqual(check(call(NETWORK, fetch, values=settings(), trust='never_ask')), Allow(policy.BY_TRUST))
        self.assertEqual(check(call(NETWORK, values=values, trust='ask')), Allow(BY_SETTING, key='approval.network'))

    def test_bad_facts_are_refused(self):
        with self.assertRaises(ValueError):
            check(call(profile='nobody'))
        with self.assertRaises(ValueError):
            check(Call(Look(), 'dangerous', {}, 'tool', 'tab', settings()))

    def test_a_risk_is_a_class_or_a_record(self):
        self.assertEqual(as_risk(NETWORK), Risk(NETWORK))
        marked = Risk(NETWORK, always_ask=True, site=' Example.ORG ')
        self.assertIs(as_risk(marked), marked)
        self.assertEqual(marked.site, 'example.org')
        self.assertEqual(Risk(READ), Risk(READ, False, None))
        for bad in ('dangerous', '', None, 3, {'risk_class': READ}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                as_risk(bad)
        for kwargs in ({'risk_class': 'unknown'}, {'risk_class': READ, 'always_ask': 'yes'},
                       {'risk_class': NETWORK, 'site': ' '}, {'risk_class': NETWORK, 'site': 4}):
            with self.subTest(**{k: repr(v) for k, v in kwargs.items()}), self.assertRaises(ValueError):
                Risk(**kwargs)
        self.assertEqual(VISIT.risk(PUBLIC, ToolContext()), Risk(NETWORK, site='example.org'))
        self.assertEqual(VISIT.risk(PRIVATE, ToolContext()), Risk(NETWORK, always_ask=True, site='10.0.0.5'))
        self.assertEqual(VISIT.risk({}, ToolContext()), Risk(NETWORK))

    def test_frozen_inputs_are_read_and_left_as_they_were(self):
        for name, given, expected in rows():
            frozen = replace(given, arguments=MappingProxyType(dict(given.arguments)),
                             settings=MappingProxyType(dict(given.settings)),
                             rules=tuple(MappingProxyType(dict(r)) for r in given.rules), answers=tuple(given.answers))
            before = copy.deepcopy((dict(frozen.arguments), dict(frozen.settings), [dict(r) for r in frozen.rules],
                                    frozen.answers))
            calls = list(given.tool.calls)
            with self.subTest(name):
                self.assertEqual(seen(check(frozen)), expected)
                self.assertEqual((dict(frozen.arguments), dict(frozen.settings), [dict(r) for r in frozen.rules],
                                  frozen.answers), before)
                self.assertEqual(given.tool.calls, calls)  # the tool was not run

    def test_the_check_touches_no_store(self):
        path = ROOT / 'src' / 'tools' / 'policy.py'
        tree = ast.parse(path.read_text())
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.add('.' * node.level + (node.module or ''))
        # `from . import commands`, which reads text alone, and `.paths`, for whether one path lies within another
        self.assertEqual(imported, {'dataclasses', 'typing', '..settings_descriptors', '..settings_policy', '.types',
                                    '.', '.paths'})
        called = {node.func.id for node in ast.walk(tree)
                  if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
        self.assertFalse(called & {'open', 'exec', 'eval', '__import__'})
        code = ('import sys\n'
                'import src.tools.policy\n'
                "bad = sorted(m for m in sys.modules if m in ('sqlite3', '_sqlite3', 'src.database', 'src.storage',"
                " 'src.connections', 'src.store_common', 'gi') or m.endswith('_store')"
                " or m.startswith(('src.engine', 'src.providers')))\n"
                'print(bad)\n'
                'sys.exit(1 if bad else 0)\n')
        result = subprocess.run([sys.executable, '-c', code], cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.strip(), '[]')


class TimeLimitTests(unittest.TestCase):
    """`limits.max_minutes` (WP-263): the seconds worked against the minutes of the setting and of its raises."""

    def test_the_limit_is_reached_at_its_minutes_with_what_was_raised(self):
        values = {policy.MAX_MINUTES: 2}
        self.assertIsNone(policy.time_limit(values, 'tab', 119.5, 0))
        self.assertEqual(policy.time_limit(values, 'tab', 120, 0), policy.Limit(policy.MAX_MINUTES, 2, 0, 0))
        self.assertEqual(policy.time_limit(values, 'tab', 150, 0), policy.Limit(policy.MAX_MINUTES, 2, 0, 0.5))
        self.assertIsNone(policy.time_limit(values, 'tab', 150, 2))
        self.assertEqual(policy.time_limit(values, 'tab', 240, 2), policy.Limit(policy.MAX_MINUTES, 2, 2, 0))
        # None by default, and set none: no limit, however long.
        self.assertIsNone(policy.time_limit({}, 'tab', 10 ** 9, 0))
        self.assertIsNone(policy.time_limit({policy.MAX_MINUTES: None}, 'cli', 10 ** 9, 0))

    def test_what_is_left_is_counted_down_to_none_left(self):
        self.assertEqual(policy.time_left({policy.MAX_MINUTES: 2}, 'tab', 30, 1), 150)
        self.assertEqual(policy.time_left({policy.MAX_MINUTES: 2}, 'tab', 500, 0), 0)
        self.assertIsNone(policy.time_left({}, 'tab', 30, 0))


if __name__ == '__main__':
    unittest.main()
