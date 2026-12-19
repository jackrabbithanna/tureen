"""Tureen's MCP client (`src/mcp/client_http.py`) as the client under test of the protocol's conformance suite's
client scenarios (`@modelcontextprotocol/conformance`, pinned in `tools/conformance/package.json`), as CI's
`conformance` job runs them through `tools/mcp_conformance.py --client` (WP-161).

    MCP_CONFORMANCE_SCENARIO=NAME [MCP_CONFORMANCE_PROTOCOL_VERSION=REVISION] [MCP_CONFORMANCE_CONTEXT=JSON] \
        python3 tools/mcp_client_conformance.py [--scenario NAME] [--revision REVISION] [--context JSON] URL

The suite starts a server of its own for each scenario and runs this program with that server's address as its last
argument, the scenario's name, the revision it runs at and, for some, a context in the environment (each also an
option here, which wins). The program connects to the address with Tureen's client as the daemon does, and does what
the scenario asks of a client, as Tureen would: lists the server's tools, calls those the scenario names with the
arguments it gives, and answers a server's question (form elicitation) as the terminal does when Enter is pressed on
every field: each field at its default, one with none left out (`cli.form.value_of`), a form Tureen does not take
declined (`tools.questions`).

**The revision.** The first form's (2025-11-25 and older) is given to the connection as the form remembered with the
server's entry (C57), so it opens with `initialize` at once, as Tureen does on every connection after its first: the
suite's servers of that form answer any request they do not know with an empty result, which the probe of the second
form cannot tell from a server that speaks it. At 2026-07-28 the connection probes with `server/discover`, as
Tureen's first connection to a server does; every server of the suite's that speaks the second form answers it.

Scenarios of OAuth (`auth/…`) are connected to like `initialize`: Tureen does no sign-in, and the connection fails in
the words that say so. A scenario this program does not know is refused (exit 2).

Exit 0 when the scenario's exchange was done; 1 when the client failed (its words on standard error); 2 for a usage
error; 3 when it ended itself at `--deadline` seconds, whatever was happening. What was done is on standard output,
and the connection's log on standard error, which the suite keeps in its results. It needs Python 3.11 and the
requirements (no display, no keyring, no model); it reaches only the address it is given.
"""
import argparse
import json
import os
import re
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT)]

from src.cli import form  # noqa: E402
from src.mcp import client, client_http, jsonrpc  # noqa: E402
from src.tools import questions  # noqa: E402

# The suite's own default when it is given no revision; the most a start and each request may take, and the whole run,
# within the 30 seconds the suite gives a scenario by default.
DEFAULT_REVISION = '2025-11-25'
START_SECONDS, CALL_SECONDS, DEADLINE_SECONDS = 15.0, 15.0, 27.0
SERVER_ID = 'conformance'
CALL = 'tools/call'
# A placeholder for each kind of a required argument of a tool the scenario does not give arguments for.
PLACEHOLDERS = {'string': 'x', 'integer': 1, 'number': 1, 'boolean': True, 'array': [], 'object': {}}
# The tools of the scenarios that name them (each scenario's own server, read from the suite).
ADD_NUMBERS = 'add_numbers'
DEFAULTS_TOOL = 'test_client_elicitation_defaults'
RECONNECTION_TOOL = 'test_reconnection'
FOCAL_TOOL, ECHO_TOOL = 'json_schema_2020_12_tool', 'json_schema_echo'
ECHO_STATE, NO_STATE, UNRELATED, NO_RESULT_TYPE = ('test_mrtr_echo_state', 'test_mrtr_no_state', 'test_mrtr_unrelated',
                                                   'test_mrtr_no_result_type')


class Usage(Exception):
    """The program was not given what it needs to run a scenario."""


class Missing(client.ClientError):
    """The scenario's server does not list a tool the scenario calls."""


def version() -> str:
    """Tureen's version, as `meson.build` says it; `0` when it cannot be read."""
    try:
        found = re.search(r"version:\s*'([^']+)'", (ROOT / 'meson.build').read_text(encoding='utf-8'))
    except OSError:
        return '0'
    return found.group(1) if found else '0'


def server_row(url: str, revision: str) -> dict:
    """The entry a connection is made from: the address, no headers, and in the first form the revision remembered."""
    row: dict = {'id': SERVER_ID, 'name': SERVER_ID, 'url': url, 'headers': {}}
    if revision in jsonrpc.FIRST_FORM:
        row.update(protocol_form=revision, protocol_probed_at=time.time())
    elif revision not in jsonrpc.MODERN:
        raise Usage(f'Tureen does not speak the protocol revision {revision!r}')
    return row


def answer(params: Any) -> dict:
    """A server's question answered as the terminal answers it when Enter is pressed on every field: each at its
    default, one with none left out; a form Tureen does not take, or one with a required field and no default,
    declined."""
    asked = params.get('requestedSchema') if isinstance(params, dict) else None
    schema, why = questions.accepted(asked)
    if schema is None:
        print(f'  question declined: {why}', flush=True)
        return {'action': questions.DECLINE}
    required = schema.get('required', [])
    content = {}
    for name, field in schema['properties'].items():
        value, error = form.value_of('', field, name in required)
        if error is not None:
            print(f'  question declined: the field {name} is required and has no default', flush=True)
            return {'action': questions.DECLINE}
        if value is not form.SKIP:
            content[name] = value
    misfit = questions.misfit(content, schema)
    if misfit is not None:
        print(f'  question declined: {misfit}', flush=True)
        return {'action': questions.DECLINE}
    print(f'  question answered: accept {json.dumps(content, sort_keys=True)}', flush=True)
    return {'action': questions.ACCEPT, 'content': questions.sent(content, schema)}


def placeholders(schema: Any) -> dict:
    """Arguments for a tool the scenario gives none for: each required property a placeholder of its type."""
    if not isinstance(schema, dict):
        return {}
    properties = schema.get('properties') if isinstance(schema.get('properties'), dict) else {}
    made = {}
    for name in schema.get('required') or []:
        field = properties.get(name) if isinstance(properties.get(name), dict) else {}
        if isinstance(field.get('enum'), list) and field['enum']:
            made[name] = field['enum'][0]
        else:
            made[name] = PLACEHOLDERS.get(field.get('type'), 'x')
    return made


class Run:
    """One scenario's exchange with its server, through one connection of Tureen's client."""

    def __init__(self, connection: client_http.HttpConnection, context: dict):
        self.connection, self.context = connection, context
        self.listed: dict = {}

    def tools(self) -> dict:
        self.listed = self.connection.tools(CALL_SECONDS)
        print(f'tools: {", ".join(sorted(self.listed)) or "none"}', flush=True)
        return self.listed

    def call(self, name: str, arguments: dict, asked: Optional[Callable[[Any], dict]] = None) -> dict:
        """A call as a run makes it (`tools.mcp`): its progress taken, its questions answered."""
        result = self.connection.call(CALL, {'name': name, 'arguments': arguments}, CALL_SECONDS,
                                      progress=lambda _params: None, asked=asked or answer)
        print(f'called {name}: {"an error" if result.get("isError") else "done"}', flush=True)
        return result

    def listed_tool(self, name: str) -> dict:
        if name not in self.listed:
            raise Missing(f'The server does not list the tool {name}.')
        return self.listed[name]

    # The scenarios.

    def connect(self):
        """`initialize`, `request-metadata`, `json-schema-ref-no-deref`, and OAuth's: connect and list the tools."""
        self.tools()

    def tools_call(self):
        self.tools()
        self.listed_tool(ADD_NUMBERS)
        self.call(ADD_NUMBERS, {'a': 2, 'b': 3})

    def elicitation_defaults(self):
        self.tools()
        self.listed_tool(DEFAULTS_TOOL)
        self.call(DEFAULTS_TOOL, {})

    def sse_retry(self):
        self.tools()
        self.listed_tool(RECONNECTION_TOOL)
        self.call(RECONNECTION_TOOL, {})

    def schema_preserved(self):
        """The focal tool's input schema, as the client kept it, sent back to the echo tool."""
        self.tools()
        focal = self.listed_tool(FOCAL_TOOL)
        self.listed_tool(ECHO_TOOL)
        self.call(ECHO_TOOL, {'schema': focal.get('inputSchema')})

    def request_state(self):
        """The second form's `input_required`: a call that asks and gives a state, another call made while its
        question waits, a call that asks with no state, and one whose result has no `resultType`."""
        self.tools()
        for name in (ECHO_STATE, NO_STATE, UNRELATED, NO_RESULT_TYPE):
            self.listed_tool(name)

        def meanwhile(params: Any) -> dict:
            self.call(UNRELATED, {})
            return answer(params)
        self.call(ECHO_STATE, {}, meanwhile)
        self.call(NO_STATE, {})
        self.call(NO_RESULT_TYPE, {})

    def every_tool(self):
        """`http-standard-headers`, `http-invalid-tool-headers`: every tool the client kept, called."""
        for name, tool in sorted(self.tools().items()):
            self.call(name, placeholders(tool.get('inputSchema')))

    def given_calls(self):
        """`http-custom-headers`: the calls the scenario's context gives, each with its arguments."""
        self.tools()
        calls = self.context.get('toolCalls')
        if not isinstance(calls, list) or not calls:
            raise Usage('the scenario gives no calls in its context (toolCalls)')
        for each in calls:
            self.call(each['name'], dict(each.get('arguments') or {}))


SCENARIOS: dict = {
    'initialize': Run.connect,
    'tools_call': Run.tools_call,
    'elicitation-sep1034-client-defaults': Run.elicitation_defaults,
    'sse-retry': Run.sse_retry,
    'json-schema-2020-12-preservation': Run.schema_preserved,
    'request-metadata': Run.connect,
    'json-schema-ref-no-deref': Run.connect,
    'sep-2322-client-request-state': Run.request_state,
    'http-standard-headers': Run.every_tool,
    'http-custom-headers': Run.given_calls,
    'http-invalid-tool-headers': Run.every_tool,
}
OAUTH = 'auth/'


def scenario_of(name: str) -> Callable[[Run], None]:
    if name in SCENARIOS:
        return SCENARIOS[name]
    if name.startswith(OAUTH):
        return Run.connect
    raise Usage(f'no such scenario here: {name!r} (known: {", ".join(sorted(SCENARIOS))}, and {OAUTH}…)')


def parse(argv) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('url', help='the address of the scenario\'s server')
    parser.add_argument('--scenario', default=os.environ.get('MCP_CONFORMANCE_SCENARIO'),
                        help='the scenario (default: MCP_CONFORMANCE_SCENARIO)')
    parser.add_argument('--revision', default=os.environ.get('MCP_CONFORMANCE_PROTOCOL_VERSION') or DEFAULT_REVISION,
                        help='the protocol revision (default: MCP_CONFORMANCE_PROTOCOL_VERSION, else %(default)s)')
    parser.add_argument('--context', default=os.environ.get('MCP_CONFORMANCE_CONTEXT'),
                        help='the scenario\'s context, JSON (default: MCP_CONFORMANCE_CONTEXT)')
    parser.add_argument('--deadline', type=float, default=DEADLINE_SECONDS,
                        help='end after this many seconds whatever happens (default: %(default)s)')
    return parser.parse_args(argv)


def run(options: argparse.Namespace) -> int:
    if not options.scenario:
        raise Usage('no scenario: give --scenario or MCP_CONFORMANCE_SCENARIO')
    scenario = scenario_of(options.scenario)
    try:
        context = json.loads(options.context) if options.context else {}
    except ValueError as error:
        raise Usage(f'the context is not JSON: {error}') from None
    if not isinstance(context, dict):
        raise Usage('the context is not a JSON object')
    row = server_row(options.url, options.revision)
    print(f'{options.scenario} at {options.revision}: {client_http.address(options.url)}', flush=True)
    with tempfile.TemporaryDirectory(prefix='tureen-mcp-client-conformance-') as folder:
        connection = client_http.HttpConnection(row, folder, version=version(), start_seconds=START_SECONDS)
        try:
            connection.start()
            print(f'connected: {connection.revision} ({"probed" if connection.probed else "remembered"})',
                  flush=True)
            scenario(Run(connection, context))
        except client.ClientError as error:
            print(f'The client failed: {error}', file=sys.stderr, flush=True)
            return 1
        finally:
            connection.close()
            log = Path(client.log_path(folder, SERVER_ID))
            if log.exists():
                sys.stderr.write(f'--- the connection\'s log\n{log.read_text(encoding="utf-8", errors="replace")}')
                sys.stderr.flush()
    print('done', flush=True)
    return 0


def main(argv=None) -> int:
    options = parse(argv)
    timer = threading.Timer(options.deadline, lambda: os._exit(3))
    timer.daemon = True
    timer.start()
    try:
        return run(options)
    except Usage as error:
        print(f'mcp_client_conformance: {error}', file=sys.stderr, flush=True)
        return 2


if __name__ == '__main__':
    sys.exit(main())
