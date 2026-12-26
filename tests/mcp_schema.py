"""The Model Context Protocol's own JSON Schema, for the tests to judge Tureen's MCP server by: each revision's
`schema.json`, copied unchanged from the specification's repository into `fixtures/mcp/<revision>/` (its licence and
source beside it, and in THIRD-PARTY-NOTICES). A revision is added by copying its file and naming it in REVISIONS.

`check(message, definition)` validates a message against one of the schema's definitions (`$defs`), with the
dialect the file declares, its references resolved within it. `check_answer(message, method)` validates what a
server wrote: a response by the JSON-RPC envelope and by the result the request's method gives, an error by MCP's
error response, a notification by its own definition, a request of the server's (the first form's
`elicitation/create`) by its own. In revision 2026-07-28 (`MODERN`) an error is also held to the codes that revision
lets a server send, and one it defines to its own definition; the server sends no request there, and a result that
needs input is an `InputRequiredResult`, each of its requests checked as the request it is.
"""
import functools
import json
from pathlib import Path

import jsonschema

FOLDER = Path(__file__).resolve().parent / 'fixtures' / 'mcp'
REVISIONS = ('2025-11-25', '2026-07-28')
# The first form's latest revision, and the second form's.
LATEST, MODERN = REVISIONS
# 2026-07-28's errors it defines (basic/index, "Error Codes"), by the schema's names, in JSON-RPC's server range, of
# which it keeps -32020 to -32099 for itself and asks a new server not to use the rest.
DEFINED = {-32020: 'HeaderMismatchError', -32021: 'MissingRequiredClientCapabilityError',
           -32022: 'UnsupportedProtocolVersionError'}
SERVER_RANGE = range(-32099, -31999)

# The result each request's method is answered with, by the schema's names.
RESULTS = {'server/discover': 'DiscoverResult', 'initialize': 'InitializeResult', 'ping': 'EmptyResult',
           'tools/list': 'ListToolsResult', 'tools/call': 'CallToolResult', 'resources/read': 'ReadResourceResult',
           'resources/list': 'ListResourcesResult', 'resources/templates/list': 'ListResourceTemplatesResult'}
# The tasks extension's methods and shapes (`io.modelcontextprotocol/tasks`), which the revision's schema does not hold:
# written from the extension's own page.
TASK = 'task'
TASK_METHODS = ('tasks/get', 'tasks/cancel', 'tasks/update')
TASK_FIELDS = {
    'type': 'object', 'required': ['resultType', 'taskId', 'status', 'createdAt', 'lastUpdatedAt', 'ttlMs'],
    'properties': {
        'taskId': {'type': 'string', 'minLength': 1},
        'status': {'enum': ['working', 'input_required', 'completed', 'failed', 'cancelled']},
        'statusMessage': {'type': 'string'}, 'ttlMs': {'type': ['integer', 'null']}, 'pollIntervalMs': {'type': 'integer'},
        'createdAt': {'type': 'string', 'pattern': '^[0-9]{4}-[0-9]{2}-[0-9]{2}T.*Z$'},
        'lastUpdatedAt': {'type': 'string', 'pattern': '^[0-9]{4}-[0-9]{2}-[0-9]{2}T.*Z$'}}}
REQUESTS = {'elicitation/create': 'ElicitRequest'}
INPUT_REQUIRED = 'input_required'
# The requests of the second form that may be answered with a result that needs input, by their responses' names.
NEEDS_INPUT = {'tools/call': 'CallToolResultResponse', 'resources/read': 'ReadResourceResultResponse'}
NOTIFICATIONS = {'notifications/progress': 'ProgressNotification',
                 'notifications/tools/list_changed': 'ToolListChangedNotification',
                 'notifications/cancelled': 'CancelledNotification'}


@functools.lru_cache(maxsize=None)
def schema(revision: str = LATEST) -> dict:
    return json.loads((FOLDER / revision / 'schema.json').read_text(encoding='utf-8'))


@functools.lru_cache(maxsize=None)
def validator(definition: str, revision: str = LATEST):
    whole = schema(revision)
    if definition not in whole['$defs']:
        raise KeyError(f'{revision} has no definition {definition}')
    made = {'$schema': whole['$schema'], '$defs': whole['$defs'], '$ref': f'#/$defs/{definition}'}
    kind = jsonschema.validators.validator_for(made)
    kind.check_schema(made)
    return kind(made)


def check(message, definition: str, revision: str = LATEST):
    """Raise `jsonschema.ValidationError` unless `message` is a valid `definition` of `revision`."""
    validator(definition, revision).validate(message)


def check_task(result: dict, method: str):
    """Validate a result of the tasks extension: a `tools/call` answered with a task, or one of its own methods'."""
    check(result, 'Result', MODERN)
    kind = TASK if method == 'tools/call' else 'complete'
    if result['resultType'] != kind:
        raise jsonschema.ValidationError(f'{method} is answered with the resultType {result["resultType"]}')
    if method in ('tasks/cancel', 'tasks/update'):
        if set(result) != {'resultType', '_meta'}:
            raise jsonschema.ValidationError(f'{method} is answered with nothing of its own: {result}')
        return
    jsonschema.validate(result, TASK_FIELDS)
    if ('result' in result) != (result['status'] == 'completed') or (method == 'tools/call' and 'result' in result):
        raise jsonschema.ValidationError(f'a result goes with a task completed, asked for by tasks/get: {result}')
    if 'result' in result:
        check(result['result'], 'CallToolResult', MODERN)


def check_answer(message: dict, method=None, revision: str = LATEST):
    """Validate a message a server wrote: a response to a request of `method`, an error, or a notification."""
    if 'method' in message and 'id' in message:
        if revision == MODERN:
            raise jsonschema.ValidationError(f'{revision} has the server send no request: {message["method"]}')
        check(message, 'JSONRPCRequest', revision)
        check(message, 'ServerRequest', revision)
        check(message, REQUESTS[message['method']], revision)
    elif 'method' in message:
        check(message, 'JSONRPCNotification', revision)
        check(message, 'ServerNotification', revision)
        if message['method'] in NOTIFICATIONS:
            check(message, NOTIFICATIONS[message['method']], revision)
    elif 'error' in message:
        check(message, 'JSONRPCErrorResponse', revision)
        code = message['error']['code']
        if revision == MODERN:
            if code in DEFINED:
                check(message, DEFINED[code], revision)
            elif code in SERVER_RANGE:
                raise jsonschema.ValidationError(f'{revision} does not let a server send the code {code}')
    elif revision == MODERN and message.get('result', {}).get('resultType') == INPUT_REQUIRED:
        check(message, 'JSONRPCResultResponse', revision)
        if method not in NEEDS_INPUT:
            raise jsonschema.ValidationError(f'{method} is not answered with a result that needs input')
        check(message, NEEDS_INPUT[method], revision)
        check(message['result'], 'InputRequiredResult', revision)
        for asked in message['result'].get('inputRequests', {}).values():
            check(asked, 'InputRequest', revision)
            check(asked, REQUESTS[asked['method']], revision)
    elif revision == MODERN and (method in TASK_METHODS or message['result'].get('resultType') == TASK):
        check(message, 'JSONRPCResultResponse', revision)
        check_task(message['result'], method)
    else:
        check(message, 'JSONRPCResultResponse', revision)
        check(message['result'], RESULTS[method], revision)
