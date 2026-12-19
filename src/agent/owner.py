"""Whose a run's events are (step 10, WP-256): one run's log may hold a tree of agents, each event marked with whose
it is, and this is the one place that says which counts are an agent's and which the run's. No widgets.

**The owner.** None is the run's first agent, the parent: the events with no `subagentRunId`. A string is a
sub-agent's id: the events whose `subagentRunId` is that id. An event of any other owner (an outside server being
started, `tools.starting`; a server's question, `Executor._question_record`; another agent) is neither's, and is
passed over. `mine` is the one test of it: every reader of the log for the loop asks it, of a log event, of a row of
`RunStore.context_details`' events, of a reader's item's fields, or of a call the executor read (`Written`).

**An agent's own,** read with its owner: its turns, its replies and what its next request is to do
(`agent.loop.turns`, `replies`, `state`), its last words (`_said_last`), what the host counted of its requests
(`_counted`, `fullness`, `_near_before`), its summaries (`agent.summary.latest`, `sequences`, `without`, `sent`, `cut`;
`agent.loop.summarised`, `_summarised_in`), the stuck check (`agent.stuck.stuck`, `warning_due`), the edit format's
failures and suggestion (`agent.blocks.failures`, `suggested`), its context (`chat_run.context_of`), and the calls a
later stretch takes up for it (`Executor.resume`).

**The run's,** counted over every owner (`Executor._fold`, which reads every event whatever its owner): the tool calls
made (Maximum tool calls), the cost (the budget), the answers given, the limits raised, and the failed edits of a path.

Each reader takes the owner as its last keyword argument, `owner`, None by default; the loop takes it from what it is
handed (`of`). A recipe's player reads the run's own (None), and so does a recipe saved from a run's calls.

**The writer** (`Owned`): what an agent writes through. It holds the owner, and a sub-agent's name, and writes as a
`RunContext` does, each step, text message, reasoning, tool call, result, other event and interrupt marked with it,
the caller naming none; with the owner None every event is what the context itself writes. Everything else is the
context's own.

**What the agents of one run share while they work** (step 10, WP-259), given by the contexts of a run with
sub-agents (`agent.subagents`) and asked by the executor through this module alone, a plain `RunContext` giving none:
`held`, the run's calls allowed and not yet in the log under one lock (`Held`), so that agents settling calls side by
side count each other's toward Maximum tool calls, and under the same lock the OS calls in flight and those waiting
their turn (WP-260), so that the executor's order holds between agents as within one reply; and `will_ask`, said as an agent's round is sure to end the stretch
with a question, so that every other agent comes to its next safe point at once.
"""
from typing import Any, Callable, Optional

# A log event's member that names its owner (AG-UI's), and what a row of the context's details, a reader's item and a
# call the executor read call it.
KEY = 'subagentRunId'
FIELD = 'owner'


def whose(item: Any) -> Optional[str]:
    """The owner of `item`: a log event's `subagentRunId`; the `owner` of a row of `context_details`' events, of a
    reader's item's fields or of a `Written` call; None for none."""
    if isinstance(item, dict):
        found = item[KEY] if KEY in item else item.get(FIELD)
    else:
        found = getattr(item, FIELD, None)
    return found or None


def mine(item: Any, owner: Optional[str] = None) -> bool:
    """Whether `item` is `owner`'s (None, the run's first agent): the one test every reader asks."""
    return whose(item) == owner


class Owned:
    """A run's context as one agent of it writes through it: `context`, the stretch's `RunContext`, and `owner`, the
    agent's (None for the run's first). See the module."""

    def __init__(self, context: Any, owner: Optional[str] = None, name: Optional[str] = None):
        self.context = context
        self.owner = owner
        self.name = name

    def __getattr__(self, name: str) -> Any:
        return getattr(self.context, name)

    def _of(self, subagent: Optional[str]) -> Optional[str]:
        return self.owner if subagent is None else subagent

    def emit(self, event: dict, artifacts: Any = ()) -> Optional[int]:
        """Write `event` as `RunContext.emit` does, marked with the owner where it names none."""
        if self.owner is not None and event.get(KEY) is None:
            event = {**event, KEY: self.owner}
        return self.context.emit(event, artifacts)

    def text(self, role='assistant', name=None, subagent=None, message_id=None, metadata=None, batch=0.0):
        return self.context.text(role, name, self._of(subagent), message_id, metadata, batch)

    def reasoning(self, subagent=None, message_id=None, batch=0.0):
        return self.context.reasoning(self._of(subagent), message_id, batch)

    def tool_call(self, name: str, arguments: Any, parent=None, subagent=None, call_id=None, origin=None,
                  metadata=None) -> str:
        return self.context.tool_call(name, arguments, parent, self._of(subagent), call_id, origin, metadata)

    def tool_result(self, call_id: str, content: Any, message_id=None, subagent=None, metadata=None) -> str:
        return self.context.tool_result(call_id, content, message_id, self._of(subagent), metadata)

    def step(self, name: str, subagent=None):
        return self.context.step(name, self._of(subagent))

    def interrupt(self, reason: str, message=None, tool_call_id=None, response_schema=None, options=None, risk=None,
                  interrupt_id=None, expires=True, subagent=None, metadata=None) -> dict:
        return self.context.interrupt(reason, message, tool_call_id, response_schema, options, risk, interrupt_id,
                                      expires, self._of(subagent), metadata)


def of(context: Any) -> Optional[str]:
    """The owner of what the loop is handed: an `Owned`'s, else None (a `RunContext`: the run's first agent)."""
    return context.owner if isinstance(context, Owned) else None


def name_of(context: Any) -> Optional[str]:
    """The name of the sub-agent whose context `context` is, for a person to read; None for the run's first agent."""
    return context.name if isinstance(context, Owned) and context.owner is not None else None


def run_of(context: Any) -> Any:
    """The run's own context under what the loop is handed: what writes as the run, owned by no agent (a limit of
    the run's, which is every agent's)."""
    return context.context if isinstance(context, Owned) else context


class Held:
    """The calls of a run's agents that were allowed and whose results are not yet in the log (`calls`, their ids),
    under the one lock of the run's agents (`lock`, a `threading.Condition`, told of each result written): counted
    toward Maximum tool calls by every agent from the moment one is allowed until its result is written. `ending`
    says whether the stretch is ending (an agent asked, the run is stopped), so that none waits on another past it."""

    def __init__(self, lock: Any, ending: Optional[Callable[[], bool]] = None):
        self.lock = lock
        self.calls: set = set()
        self.ending = ending or (lambda: False)
        self.results = 0  # how many results the agents' calls were given: a waiter reads the log again on a change
        # The OS calls of the agents' rounds (WP-260, `tools.executor`): those started whose tools have not ended, as
        # (round, call), and those waiting their turn behind another round's, in the order they came, as (round,
        # call, the round's condition to wake).
        self.flight: list = []
        self.queue: list = []


def held(context: Any) -> Optional[Held]:
    """What the agents of `context`'s run hold (`Held`); None for a run of one agent."""
    found = getattr(context, 'held', None)
    return found if isinstance(found, Held) else None


def will_ask(context: Any) -> None:
    """Say that the round of the agent of `context` will end the stretch with a question (see the module)."""
    told = getattr(context, 'will_ask', None)
    if callable(told):
        told()


__all__ = ['FIELD', 'Held', 'KEY', 'Owned', 'held', 'mine', 'name_of', 'of', 'run_of', 'whose', 'will_ask']
