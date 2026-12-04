"""The Model Context Protocol's own JSON Schema, for the tests to judge Tureen's MCP server by: each revision's
`schema.json`, copied unchanged from the specification's repository into `fixtures/mcp/<revision>/` (its licence and
source beside it, and in THIRD-PARTY-NOTICES). A revision is added by copying its file and naming it in REVISIONS.

`check(message, definition)` validates a message against one of the schema's definitions (`$defs`), with the
dialect the file declares, its references resolved within it. `check_answer(message, method)` validates what a
server wrote: a response by the JSON-RPC envelope and by the result the request's method gives, an error by MCP's
error response, a notification by its own definition.
"""
import functools
import json
from pathlib import Path

import jsonschema

FOLDER = Path(__file__).resolve().parent / 'fixtures' / 'mcp'
REVISIONS = ('2025-11-25',)
LATEST = REVISIONS[0]

# The result each request's method is answered with, by the schema's names.
RESULTS = {'initialize': 'InitializeResult', 'ping': 'EmptyResult', 'tools/list': 'ListToolsResult',
           'tools/call': 'CallToolResult', 'resources/read': 'ReadResourceResult',
           'resources/list': 'ListResourcesResult', 'resources/templates/list': 'ListResourceTemplatesResult'}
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


def check_answer(message: dict, method=None, revision: str = LATEST):
    """Validate a message a server wrote: a response to a request of `method`, an error, or a notification."""
    if 'method' in message:
        check(message, 'JSONRPCNotification', revision)
        check(message, 'ServerNotification', revision)
        if message['method'] in NOTIFICATIONS:
            check(message, NOTIFICATIONS[message['method']], revision)
    elif 'error' in message:
        check(message, 'JSONRPCErrorResponse', revision)
    else:
        check(message, 'JSONRPCResultResponse', revision)
        check(message['result'], RESULTS[method], revision)
