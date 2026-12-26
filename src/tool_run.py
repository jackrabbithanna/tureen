"""One tool call as a run of the engine: the request a caller fills in (step 3's `tureen tools call`, step 5's MCP
server), and the kind that hands the call to the executor under the caller's profile; no widgets.

The request record is `records.KINDS['tool']`: the tool's `name` and its `arguments`. The message's text is the
caller's own (why it calls); the call is the record's. A tool that is not registered, or arguments that do not fit
its schema, reject the run before it starts, in words a person reads; arguments the small-model rule repairs
(`tools.registry.check_arguments`) are accepted, and the executor runs the call with them repaired.

A run that completes has the tool's result (`result_of`) as its result: on `RUN_FINISHED.result`, and as the task's
one artifact, a data part holding the same. When the tool stored an artifact, the task's artifact is named by its
handle (`image#2`) and has a second part, the stored artifact by its URL: one artifact, kept once, which the result
names and the task points at. A call that did not end `ok` fails the run (`RUN_ERROR`) with the words
the result gave, what a model would have read, and one of `engine.names.CODES`. The log holds the call and its
result either way. Nothing is kept between stretches: a later stretch takes the call up from the log (`Executor.resume`).
"""
from gettext import gettext as _
import copy
import uuid
from typing import Optional

from .artifact_ids import artifact_url
from .engine import events as ev
from .engine import records as rec
# The seven codes a call that did not end `ok` fails its run with (`RUN_ERROR.code`).
from .engine.names import ERROR, INVALID, LIMIT, NOBODY, REFUSED, REJECTED, UNANSWERED
from .engine.run import RunKind
from .tools.executor import released, spent_by
from .tools.types import ORIGINS

# The executor's own codes of a refusal that are not the policy's plain refusal (`executor`, `policy`).
_REFUSALS = {'nobody': NOBODY, 'rejected': REJECTED, 'unanswered': UNANSWERED, 'limit': LIMIT}


# The request.

def request_record(name: str, arguments: Optional[dict] = None, ask_client: bool = False,
                   resource: bool = False) -> dict:
    """The request record of a tool call: the tool's name and its arguments (none: the empty object); `ask_client`,
    from the daemon's MCP server alone, when the outside client asks its own user the call's approval (WP-137);
    `resource`, from it alone too, when the call is the client's read of a resource of the library (WP-363)."""
    return rec.request_record('tool', name=name, arguments=copy.deepcopy(arguments) if arguments is not None else {},
                              ask_client=True if ask_client else None, resource=True if resource else None)


def request_message(text: str, context_id=None, message_id=None) -> dict:
    """The message that starts a tool call: the caller's words, which the run does not read."""
    return rec.message(message_id or str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part(text)], context_id=context_id)


def send_params(name: str, arguments: Optional[dict] = None, text: Optional[str] = None, context_id=None,
                ask_client: bool = False, resource: bool = False) -> dict:
    """`SendMessage` params that call the tool `name` with `arguments` in the session `context_id`, or in a new one;
    `text` is what the caller says of it, the tool's name when it says nothing; `ask_client` and `resource` as
    `request_record`."""
    return rec.send_params(request_message(text or name, context_id), request_record(name, arguments, ask_client, resource))


def result_of(settled) -> dict:
    """What a run whose call ended `ok` gives as its result, from the executor's `Settled`: `tool`, its name; `text`,
    what a model would read; `content`, the tool's MCP content parts that carry no bytes, when small (`executor`'s
    rule), else absent; `structured`, the tool's structured result, when it gave one; and, where the tool said them,
    `artifact` (the handle of what it stored) with `artifactUrl`, `artifactUrls` (the URL of every artifact it stored,
    in order: several images; `artifactUrl` is the first's), `host`, `model`, `cost` (`{amount, currency}`),
    `usage` (the tokens a model the tool asked used), `elapsedSeconds`, and `origins` (where the documents of a search's
    passages came from, by their ids, `types.ORIGINS`)."""
    ours = settled.metadata
    made: dict = {'tool': settled.name, 'text': settled.content}
    structured = settled.result.structured if settled.result is not None else ours.get('structured')
    for key, value in (('content', ours.get('content')), ('structured', structured)):
        if value is not None:
            made[key] = copy.deepcopy(value)
    for key in ('artifact', 'artifactUrl', 'artifactUrls', 'host', 'model', 'cost', 'usage', 'elapsedSeconds'):
        if ours.get(key) is not None:
            made[key] = copy.deepcopy(ours[key])
    if (ours.get('facts') or {}).get(ORIGINS):
        made[ORIGINS] = copy.deepcopy(ours['facts'][ORIGINS])
    return made


def code_of(settled) -> str:
    """The `engine.names.CODES` member a call that did not end `ok` fails its run with."""
    if settled.ending == ev.ENDED_REFUSED:
        return _REFUSALS.get(settled.code or '', REFUSED)
    if settled.ending == ev.ENDED_INVALID:
        return INVALID
    return ERROR


# The run.

class ToolKind(RunKind):
    """One tool call, run through the executor under the run's profile: asked about where the policy asks, and
    refused where it asks with nobody to ask. A command's run is marked `typed` by the engine, and its call is then
    not asked about unless it must always be (`tools.policy`). Made with the application's context, for its tools and
    executor."""
    name = 'tool'
    steerable = False  # one call: there is nothing a message could change
    pausable = False  # a call is not cut in two: a pause is refused

    def released(self, task_id: str) -> None:
        released(task_id)  # a server's question it held (WP-159)

    def __init__(self, context):
        self.app = context

    def check(self, record):
        if not isinstance(record.get('name'), str) or not record['name']:
            raise rec.InvalidRequest('name: a tool call names its tool', ('name',))
        if not isinstance(record.get('arguments', {}), dict):
            raise rec.InvalidRequest('arguments: a tool call\'s arguments are an object', ('arguments',))

    def refuse(self, record, settings):
        name = record['name']
        if name not in self.app.tools.names():
            return _('There is no tool named {0}.').format(name)
        _arguments, error = self.app.tools.tool_set([name]).check_arguments(name, record.get('arguments', {}))
        if error is not None:
            return _('The arguments do not fit {0}: {1}').format(name, error)
        return None

    def title(self, record, message):
        tool = self._tools(record['name']).get(record['name'])
        return (tool.title if tool is not None else '') or record['name']

    def run(self, context):
        name = context.request['name']
        tools = self._tools(name)
        executor = self.app.executor
        if context.first:
            call = {'function': {'name': name, 'arguments': context.request.get('arguments', {})}}
            made = executor.run_calls(context, tools, [call])
        else:
            made = executor.resume(context, tools)
            if made is None:
                return context.fail(_('Error occurred.'), ERROR)  # nothing of the executor's waited
        if made.ask:
            return made.ask
        settled = made.settled[-1]
        cost = settled.metadata.get('cost')
        figures = ev.figures(cost=cost) if cost is not None else None
        # The tokens the tool's model used are this stretch's when the call ran in it.
        usage, _cost = spent_by(made)
        if settled.ending != ev.ENDED_OK:
            if made.limit is not None:
                figures = {ev.TUREEN: {**(figures or {}).get(ev.TUREEN, {}), 'limit': made.limit}}
            return context.fail(settled.content, code_of(settled), usage=usage, metadata=figures)
        result = result_of(settled)
        parts, handle = [rec.data_part(result)], result.get('artifact')
        stored = context.artifact_named(handle) if handle else None
        if stored is not None:
            parts.append(rec.url_part(artifact_url(stored['id']), stored['media_type']))
        return context.finish([context.artifact(parts, name=handle if stored is not None else None)], usage=usage,
                              metadata=figures, result=result)

    def _tools(self, name):
        """The tool set of the one tool `name`; an empty one when no tool has that name now, whose call the executor
        then settles as unknown."""
        registry = self.app.tools
        return registry.tool_set([name] if name in registry.names() else [])
