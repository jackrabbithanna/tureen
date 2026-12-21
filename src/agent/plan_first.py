"""A plan approved first (step 12, WP-285, points 20 to 22, 28 to 34, 41, 46, 49 and 50): with `approval.plan_first`
on, an agent's run plans until the person approves its plan, the policy refusing every call that would change anything
meanwhile. No widgets.

**Whether a run begins by planning** (`starts`) is decided once, before its first request, by the agent's loop: its
kind is an agent's (a recipe's run keeps no plan); its resolved settings have Plan first on; its first agent's
requests offer `update_plan` and no deny rule refuses it (`agent.loop.AgentKind.plan_offered`, the one condition the
plan's own note goes by too); and the session has no approval (`RunStore.approve_plan`'s mark, as it is then), or the
run's request itself switched Plan first on (`tureen run --plan-first`, which plans again in a session already
approved: `again`). A run that begins so keeps a `CUSTOM` event `events.PLANNING_BEGUN` in its log (`began`); nothing
is written for one that does not. **Whether a run is planning** (`planning`) is then read from its log alone, the same
in every stretch and for every agent of it, an engine started again included: the event is there and no approval was
given in the run (`approved_in`). The session's mark is not read again: Plan Again pressed while a run is under way
changes nothing of that run, and a mark another run wrote does not end this one's planning. The policy is handed it
as a fact of each call (`tools.policy.Call.planning`).

**The instructions** of a planning run (`INSTRUCTIONS`, for the run's first agent; `CHILD`, for a sub-agent) are in its
system prompt while it plans, and gone once the plan is approved: the one change of the system prompt within a run.

**The question** (`question`) is a `tureen:question` with Tureen's member `planApproval` (`KEY`): the plan as it stands,
the answer that ended planning (`answer`) and that answer's message id, and where a model bound to the role planner
planned and another does the work, both (`models`, WP-289); options `APPROVE`, `REVISE` (its answer may
carry `message`, the person's words) and `STOP`. The loop asks it when its first agent answers while planning and its
plan has a step not completed (`asks_on`). Its answer (`answered`) is taken up by the next stretch. Approved, the
session is marked, and the model is told in a note (`APPROVED_NOTE`) kept as a `CUSTOM` event `events.PLAN_ANSWERED`
(`{messageId, choice, content}`), which every later request sends after the answer it follows (`chat_run.context_of`);
sent back with words, those are the person's message to the run; sent back without, the note says so
(`SENT_BACK_NOTE`). Nobody to ask, no answer in time, or the asker giving up without one,
the run ends with the answer and says which (`unapproved_words`, the figure `NOT_APPROVED`)."""
import time
from datetime import datetime
from gettext import gettext as _
from typing import Any, Iterable, Optional

from ..engine import events as ev
from ..settings_policy import PLAN_FIRST
from . import owner as owners
from . import plan as plans
from .request import KIND

# The tool a planning run writes its steps with.
PLAN_TOOL = plans.NAME
# Tureen's member on the question, and its three options.
KEY = 'planApproval'
APPROVE, REVISE, STOP = 'plan_approve', 'plan_revise', 'plan_stop'
OPTIONS = (APPROVE, REVISE, STOP)
RESPONSE_SCHEMA = {'type': 'object', 'required': ['optionId'], 'additionalProperties': False,
                   'properties': {'optionId': {'enum': list(OPTIONS)}, 'message': {'type': 'string'}}}
# The figure on the closing of a run that ended with its plan not approved: nobody could be asked (no terminal and
# no window, or the question closed at once with nobody there to be told of it), nobody answered within
# `approval.wait_seconds` (the engine's expiry), or the asker gave up without an answer (a terminal's end of input, or
# three answers it did not understand).
NOT_APPROVED = 'planNotApproved'
NOBODY, LATE, UNANSWERED = 'nobody', 'late', 'unanswered'
# What the `events.PLAN_ANSWERED` event says was answered: approved, or sent back.
APPROVED, SENT_BACK = 'approved', 'sentBack'
# Words a model reads, in English (point 50 for the instructions; the rest proposed by the builder, WP-285).
INSTRUCTIONS = ('Plan first is on, and no plan is approved yet. Read what you need: files, searches, the web, and '
                'commands, which run where they can change nothing. Change nothing. Write the steps with update_plan, '
                'then answer with the plan: what is to be done and how, the decisions you took, what will change, how '
                'it will be tested, and what you assumed. The person approves it or sends it back.')
# The line more where the run has the agent's question to the person (`agent.ask_user`, WP-290), as the design gives it.
ASKING = 'Ask with ask_user only what reading cannot answer.'
CHILD = 'Plan first is on, and no plan is approved yet: read, and change nothing.'
APPROVED_NOTE = 'The person approved the plan. Go on with it.'
SENT_BACK_NOTE = 'The person sent the plan back without words: ask what to change, or revise it.'


def instructions(asks: bool) -> str:
    """The instructions of a planning run's first agent: `INSTRUCTIONS`, and `ASKING` on a line of its own where the
    run has `ask_user` (`asks`, WP-290)."""
    return f'{INSTRUCTIONS}\n{ASKING}' if asks else INSTRUCTIONS


def again(request: Optional[dict]) -> bool:
    """Whether the run's request itself switched Plan first on (`tureen run --plan-first`): it plans again in a
    session already approved (point 33)."""
    overrides = (request or {}).get('overrides')
    return isinstance(overrides, dict) and overrides.get(PLAN_FIRST) is True


def is_answered(event: dict) -> bool:
    """Whether a log event is an answer to the plan's question (`events.PLAN_ANSWERED`) of the run's first agent."""
    return (event.get('type') == ev.CUSTOM and event.get('name') == ev.PLAN_ANSWERED and owners.mine(event)
            and isinstance(event.get('value'), dict))


def approved_in(events: Iterable[dict]) -> bool:
    """Whether a run's log events hold the approval of its plan."""
    return any(is_answered(event) and event['value'].get('choice') == APPROVED for event in events)


def starts(settings: Optional[dict], request: Optional[dict], kind: Optional[str], approval: Optional[dict],
           offered: bool) -> bool:
    """Whether a run begins by planning (see the module), decided once before its first request: `settings` its
    resolved values, `request` its record, `kind` its kind's name, `approval` its session's mark as it then is (None
    for none), `offered` whether its first agent's requests offer `update_plan` and no deny rule refuses it
    (`agent.loop.AgentKind.plan_offered`)."""
    if kind != KIND or not (settings or {}).get(PLAN_FIRST) or not offered:
        return False
    return approval is None or again(request)


def begun(event: dict) -> bool:
    """Whether a log event says the run began by planning (`events.PLANNING_BEGUN`, of the run's first agent)."""
    return event.get('type') == ev.CUSTOM and event.get('name') == ev.PLANNING_BEGUN and owners.mine(event)


def began(request: Optional[dict]) -> dict:
    """The event that says a run begins by planning, its request `request`."""
    return ev.custom(ev.PLANNING_BEGUN, {'again': again(request)})


def planning(events: Iterable[dict]) -> bool:
    """Whether a run is planning, from its log's events alone, the same for every agent of it and in every stretch:
    it began by planning (`begun`) and no approval was given in it (`approved_in`)."""
    started = approved = False
    for event in events:
        started = started or begun(event)
        approved = approved or (is_answered(event) and event['value'].get('choice') == APPROVED)
    return started and not approved


def plan_of(history) -> Optional[dict]:
    """The plan of the run's first agent as it stands, as written (`agent.plan.written`): the newest it wrote in the run
    (`history`, (sequence, event)), else the session's plan the run was given (`events.PLAN_GIVEN`); None where there
    is none, or the newest was cleared."""
    plan = plans.newest(history)
    if plan is None:
        given = plans.given_in(history)
        plan = given[1].get('plan') if given is not None and isinstance(given[1].get('plan'), dict) else None
    return None if plan is None or plans.cleared(plan) else plan


def asks_on(plan: Optional[dict]) -> bool:
    """Whether an answer ends planning on the question: the plan has a step not completed."""
    done, count = plans.counted(plan)
    return plan is not None and done < count


def question(context: Any, plan: dict, answer: str, message_id: Optional[str], models: Optional[dict] = None):
    """The stretch's end that asks the person to approve `plan`, the answer `answer` (its message `message_id`) its
    text; `models`, where the model that planned is not the one that does the work once it is approved (WP-289),
    names both (`{planner, orchestrator}`, each `{hostId, model}`), which the card and the terminal say."""
    options = [ev.permission_option(APPROVE, _('Approve'), ev.ALLOW_ONCE),
               ev.permission_option(REVISE, _('Send Back With Words'), ev.REJECT_ONCE),
               ev.permission_option(STOP, _('Stop'), ev.REJECT_ONCE)]
    shown: dict = {'steps': list(plan['plan'])}
    if isinstance(plan.get('explanation'), str):
        shown['explanation'] = plan['explanation']
    facts = {'plan': shown, 'answer': answer, 'messageId': message_id}
    if models is not None:
        facts['models'] = models
    return context.ask([context.interrupt(ev.QUESTION, _('Approve the plan?'), response_schema=RESPONSE_SCHEMA,
                                          options=options, metadata={KEY: facts})])


def _ours(item: dict) -> dict:
    return (item.get('metadata') or {}).get(ev.TUREEN) or {}


def asked(item: dict) -> Optional[dict]:
    """The plan's question's facts on an interrupt (`{plan, answer, messageId, models?}`), or None for another."""
    found = _ours(item).get(KEY)
    return found if isinstance(found, dict) else None


def answered(context: Any) -> Optional[dict]:
    """The plan's question this stretch answers: its facts, with `choice` (an option, or None for none: no answer in
    time, or an answer that is none of the three), `words` (the person's, stripped; '' for none) and `missing`, why
    there was no answer where there was none (`NOBODY`: closed at once with nobody there to be told; `LATE`: closed
    as its time ran out; `UNANSWERED`: closed by the asker before its time); None where the stretch answers no such
    question."""
    for item in context.asked():
        facts = asked(item)
        if facts is None:
            continue
        entry = next((entry for entry in context.resume if entry.get('interruptId') == item.get('id')), None) or {}
        payload = entry.get('payload') if entry.get('status') == ev.RESOLVED else None
        choice = payload.get('optionId') if isinstance(payload, dict) else None
        words = payload.get('message') if isinstance(payload, dict) else None
        return {**facts, 'choice': choice if choice in OPTIONS else None,
                'words': words.strip() if isinstance(words, str) else '', 'missing': missing(item, entry)}
    return None


def missing(item: dict, entry: Optional[dict]) -> str:
    """Why a question of the loop's own (the plan's; the agent's, `agent.ask_user`, WP-290) has no answer, where it has
    none: `NOBODY`, closed at once with nobody there to be told (its resume entry `entry` marked `unattended`); `LATE`,
    closed as its time ran out (the interrupt `item`'s `expiresAt`); `UNANSWERED`, closed by the asker before its
    time."""
    if _ours(entry or {}).get('unattended'):
        return NOBODY
    return LATE if _past(item.get('expiresAt')) else UNANSWERED


def _past(expires: Any) -> bool:
    """Whether an interrupt's `expiresAt` has passed (`tools.executor`'s test): its time ran out, rather than the
    asker closing it."""
    if not isinstance(expires, str):
        return False
    try:
        return datetime.fromisoformat(expires.replace('Z', '+00:00')).timestamp() <= time.time() + 1.0
    except ValueError:
        return False


def unapproved_words(missing: str) -> str:
    """What a person reads at the end of a run whose plan was not approved, by why (`NOBODY`, `LATE` or
    `UNANSWERED`)."""
    if missing == NOBODY:
        return _('The plan was not approved: nobody could be asked.')
    if missing == LATE:
        return _('The plan was not approved in time.')
    return _('The plan was not answered, so it was not approved.')


__all__ = ['APPROVE', 'APPROVED', 'APPROVED_NOTE', 'ASKING', 'CHILD', 'INSTRUCTIONS', 'KEY', 'LATE', 'NOBODY', 'NOT_APPROVED',
           'OPTIONS', 'PLAN_FIRST', 'PLAN_TOOL',
           'RESPONSE_SCHEMA',
           'REVISE', 'SENT_BACK', 'SENT_BACK_NOTE', 'STOP', 'UNANSWERED', 'again', 'answered', 'approved_in', 'asked', 'asks_on',
           'began', 'begun', 'instructions', 'is_answered', 'missing', 'plan_of', 'planning', 'question', 'starts', 'unapproved_words']
