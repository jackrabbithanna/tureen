"""A scripted MCP server for the client's tests (step 6): reads JSON-RPC lines on standard input and answers from the
script a test gives it. It starts no real server and reaches no network but a loopback port a test's `tries` gives.

    python3 tests/mcp_server_script.py SCRIPT

SCRIPT is a path to a JSON file, or the JSON itself (text beginning with `{`). It ends by itself at the script's
`life` (seconds, `LIFE` by default) whatever happens, by an alarm and a timer that each call `os._exit`, and any child
it starts ends by itself at its own deadline too. What the script may hold, each optional:

- `answers`: method → how a request of it is answered: `{"result": …}`, `{"error": {…}}`, `{"exit": code}` (exit
  at once, unanswered), `{"hang": true}` (never answered), `{"deaf": true}` (answered, and then nothing more is read: its input fills), with `"delay"` seconds before, `"progress"` (a list of
  progress notifications' params sent before, for the request's progress token) and `"stdout"` (lines written as they
  are before). Without one, `initialize` is answered with the revision asked and `ping` with `{}`; any other request
  with method not found. Notifications and responses are not answered.
- `form`: which protocol it speaks when `answers` does not say. `first` (by default) is an older server, of
  revisions up to 2025-11-25: `initialize` is answered with the revision asked, or `revision` when the script gives
  one, and any request but `ping` before it is refused (-32600); `server/discover` is as `probe` says: `refuse`d as a
  method not found (by default), `invalid` (-32602), or `silent` (never answered). `second` speaks only 2026-07-28:
  every request must carry its revision and capabilities in `_meta` (else -32602), a revision not in `supported`
  is -32022 naming them, `initialize` is a method not found, and each result has `resultType`, the server in `_meta`,
  and on `server/discover` and `tools/list` the caching hints (`ttl` milliseconds, 60000 by default, `public`).
  `both` is a dual-era server: each request in the form its shape says.
- `tools`: what `tools/list` gives, in `page`s of that many (a `nextCursor` between them): a list of tools, or a
  list of such lists, the next one taken at each read from the first page (the last kept); with `notify`, the
  server says its list changed (`notifications/tools/list_changed`) once a read of one that is not the last ends.
- `tools_from`: a path to a JSON file holding such a list of tools, read again at each read of the list from its
  first page in place of `tools`: a tool changed by editing the file is what the server gives from then on (between
  two runs, say, with `ttl` 0 in the second form or with the server ended between them in the first).
- `calls`: a tool's name → how a `tools/call` of it is answered, as `answers` says (`{"result": …}`, `{"hang":
  true}`, with `progress`…), in the second form with `resultType` and the server in `_meta`; `answers["tools/call"]`,
  where given, answers every call. With `"shift": true`, once the call is answered the list moves on to its next
  version, and in the first form the server says so (`notifications/tools/list_changed`). With `"elicit"`, a list of
  `elicitation/create` params, the call asks each in turn before it is answered (WP-159): in the first form as a
  request of its own (id `elicit-<call id>-<n>`) sent while the call is open, the next once the client responds; in
  the second form as an `input_required` result (`inputRequests` `q<n>`, the answers so far in `requestState`), the
  next once the call comes again with `inputResponses`. An entry `{"request": {...}}` is sent as that request in
  either form instead (`roots/list`, say, WP-232). With `"together": true` (the first form) every question is
  sent at once, and the call answered once all are. The call's result then says every answer it got, in the order
  they came (an error response as `{"error": …}`): its text `answers: <JSON>` and `structuredContent`
  `{"answers": [...]}`.
- `resources`: what `resources/list` gives (WP-366), a list or a list of such lists, the next taken at each read from
  the first page as `tools` says, with `notify_resources` the first form saying so after each
  (`notifications/resources/list_changed`), or ahead of the answer with `before`; in `offered` a page. The capability `resources` is declared only where the
  script has this. `templates`: what `resources/templates/list` gives, a method not found without it. `reads`: an
  address → the parts of its contents, or how a `resources/read` of it is answered as `answers` says; any other address
  is an error (-32002).
- `prompts`: what `prompts/list` gives (WP-368), as `resources` says, with `notify_prompts` as `notify_resources`; the
  capability `prompts` is declared only where the script has this. `gets`: a prompt's name → its messages, in whose texts
  `{an argument's name}` is written as its value, or how a `prompts/get` of it is answered as `answers` says; any other name
  is an error (-32602). `suggests`: an argument's name → the values that a `completion/complete` picks those that begin with
  what was typed from, or how it is answered; the capability `completions` is declared only where the script has this.
- `ask`: requests (`{"method", "params"}`) this server sends once `notifications/initialized` has come.
- `exit`: exit at once with this code, reading nothing.
- `stderr`, `stdout`: lines written at the start on standard error, and on standard output as they are (lines that
  are not messages); `long`: a line of that many bytes written on standard output at the start.
- `hang`: read everything and answer nothing.
- `ignore_close`: stay when standard input closes (until the deadline); `ignore_term`: ignore SIGTERM.
- `child`: start a child of its own, `{"life": seconds, "pid": path, "ended": path, "inherit": bool}`: it writes its
  number to `pid`, and `ended` only when it ends by itself at its `life` (never when signalled); with `inherit` it
  holds this server's standard output and error open, as `npx`'s `node` does.
- `environ`, `record`: files to which this server writes its environment (JSON) as it starts, and every line it
  reads, one to a line.
- `tries`: `{"read": [paths], "write": [paths], "connect": [ports]}`, files it tries to read, and to make, and ports
  on 127.0.0.1 it tries to connect to (a listener the test opened, WP-224), as it starts (WP-188, from inside a
  sandbox), each said on standard error as `TRY read|write|connect PATH ok`, or the error's name in place of `ok`.

`Script` is the answering alone, so that WP-153 can put it behind an HTTP listener.
"""
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time

LIFE = 30.0
MODERN, LATEST = '2026-07-28', '2025-11-25'
META_VERSION = 'io.modelcontextprotocol/protocolVersion'
META_CAPABILITIES = 'io.modelcontextprotocol/clientCapabilities'
SERVER_INFO = {'name': 'scripted', 'version': '1.0'}
CACHED = ('server/discover', 'tools/list', 'resources/list', 'resources/templates/list', 'resources/read',
          'prompts/list')
DEADLINE = 70  # the exit status at the deadline
CHILD = ('import os, signal, sys, time\n'
         'signal.alarm(int(float(sys.argv[1])) + 2)\n'
         'open(sys.argv[2], "w").write(str(os.getpid()))\n'
         'time.sleep(float(sys.argv[1]))\n'
         'open(sys.argv[3], "w").write("ended")\n'
         'os._exit(0)\n')


def load(text: str) -> dict:
    if text.lstrip().startswith('{'):
        return json.loads(text)
    with open(text, encoding='utf-8') as file:
        return json.load(file)


class Script:
    """What a script answers: `take(message)` gives the messages to send, in order, and what to do after them
    (None, `('exit', code)` or `('hang', None)`); `delay` and `raw` lines are the transport's to honour."""

    def __init__(self, script: dict):
        self.script = script
        self.answers = script.get('answers', {})
        self.form = script.get('form', 'first')
        self.supported = script.get('supported', [MODERN] if self.form == 'second' else [MODERN, LATEST])
        self.initialized = False
        tools = script.get('tools', [])
        self.versions = tools if tools and all(isinstance(each, list) for each in tools) else [tools]
        self.reads = 0  # reads of the tool list from its first page
        self.offers = {'resources': 0, 'prompts': 0}  # reads of each list from its first page
        self.shifts = 0  # versions the list moved on by a call (`shift`)
        self.read_from = None  # the list `tools_from` gave at the latest read from the first page
        self.eliciting: dict = {}  # the first form's question id -> (the call's id, its spec, the answers so far)

    def take(self, message: dict) -> dict:
        """`{"send": [messages], "raw": [lines], "delay": seconds, "then": None | ("exit", code) | ("hang", None) |
        ("deaf", None)}`"""
        made: dict = {'send': [], 'raw': [], 'delay': 0.0, 'then': None}
        method = message.get('method')
        if method is None:
            return self._responded(message, made)  # a response to this server's own request
        if 'id' not in message:
            if method == 'notifications/initialized':
                made['send'] = [{'jsonrpc': '2.0', 'id': f'asked-{number}', 'method': asked['method'],
                                 **({'params': asked['params']} if 'params' in asked else {})}
                                for number, asked in enumerate(self.script.get('ask', []))]
            return made
        spec = self.answers.get(method)
        params = message.get('params') if isinstance(message.get('params'), dict) else {}
        shift = False
        if spec is None and method == 'tools/call' and params.get('name') in self.script.get('calls', {}):
            spec = json.loads(json.dumps(self.script['calls'][params['name']]))
            if spec.get('elicit'):
                return self._elicit(message, params, spec, made)
            shift = bool(spec.get('shift'))
            if META_VERSION in (params.get('_meta') or {}):
                spec = self._complete(method, spec)
            elif shift:
                self.shifts += 1
                made['send'].append({'jsonrpc': '2.0', 'id': message['id'], 'result': spec.get('result', {})})
                made['send'].append({'jsonrpc': '2.0', 'method': 'notifications/tools/list_changed'})
                return made
            if shift:
                self.shifts += 1
        if spec is None:
            spec = self._default(method, message.get('params') or {})
            if 'notify' in spec:
                made['send'].append({'jsonrpc': '2.0', 'id': message['id'], 'result': spec['result']})
                made['send'].append({'jsonrpc': '2.0', 'method': spec['notify']})
                if 'before' in (self.script.get('notify_resources'), self.script.get('notify_prompts')):
                    made['send'].reverse()
                return made
        made['delay'] = float(spec.get('delay', 0.0))
        made['raw'] = list(spec.get('stdout', []))
        token = ((message.get('params') or {}).get('_meta') or {}).get('progressToken')
        for params in spec.get('progress', []):
            if token is not None:
                made['send'].append({'jsonrpc': '2.0', 'method': 'notifications/progress',
                                     'params': dict(params, progressToken=token)})
        if spec.get('deaf'):
            made['then'] = ('deaf', None)
        if 'exit' in spec:
            made['then'] = ('exit', int(spec['exit']))
        elif spec.get('hang'):
            made['then'] = ('hang', None)
        elif 'error' in spec:
            made['send'].append({'jsonrpc': '2.0', 'id': message['id'], 'error': spec['error']})
        else:
            made['send'].append({'jsonrpc': '2.0', 'id': message['id'], 'result': spec.get('result', {})})
        return made

    def _elicit(self, message: dict, params: dict, spec: dict, made: dict) -> dict:
        """A call that asks its questions first (`calls[…].elicit`)."""
        asking = spec['elicit']
        if META_VERSION not in (params.get('_meta') or {}):
            self._ask_first(message['id'], spec, [], made)
            return made
        state = json.loads(params['requestState']) if isinstance(params.get('requestState'), str) else {'answers': []}
        answers = state['answers']
        given = params.get('inputResponses')
        if isinstance(given, dict):
            answers.append(given.get(f'q{len(answers)}'))
        if len(answers) < len(asking):
            result = {'resultType': 'input_required', 'requestState': json.dumps({'answers': answers}),
                      'inputRequests': {f'q{len(answers)}': self._input_request(asking[len(answers)])},
                      '_meta': {'io.modelcontextprotocol/serverInfo': SERVER_INFO}}
        else:
            result = self._complete('tools/call', {'result': self._told(spec, answers)})['result']
        made['send'].append({'jsonrpc': '2.0', 'id': message['id'], 'result': result})
        return made

    @staticmethod
    def _input_request(asked: dict) -> dict:
        """The second form's input request for one of `elicit`: an entry `{"request": {...}}` is sent as it is (a
        request other than a question), any other as the params of `elicitation/create`."""
        return asked['request'] if 'request' in asked else {'method': 'elicitation/create', 'params': asked}

    def _asked_first(self, asked_id: str, asked: dict) -> dict:
        """The first form's request for one of `elicit`, by `_input_request` (`roots/list` among them, WP-232)."""
        request = self._input_request(asked)
        return {'jsonrpc': '2.0', 'id': asked_id, 'method': request['method'],
                **({'params': request['params']} if 'params' in request else {})}

    def _ask_first(self, call_id, spec: dict, answers: list, made: dict):
        """The first form: the next question as a request, or the call's answer once all are answered. `made['to']`
        names the call whose stream the messages belong to."""
        made['to'] = call_id
        if spec.get('together'):
            if not answers:
                for number, asked in enumerate(spec['elicit']):
                    self.eliciting[f'elicit-{call_id}-{number}'] = (call_id, spec, answers)
                    made['send'].append(self._asked_first(f'elicit-{call_id}-{number}', asked))
            elif len(answers) == len(spec['elicit']):
                made['send'].append({'jsonrpc': '2.0', 'id': call_id, 'result': self._told(spec, answers)})
            return
        if len(answers) < len(spec['elicit']):
            asked = f'elicit-{call_id}-{len(answers)}'
            self.eliciting[asked] = (call_id, spec, answers)
            made['send'].append(self._asked_first(asked, spec['elicit'][len(answers)]))
        else:
            made['send'].append({'jsonrpc': '2.0', 'id': call_id, 'result': self._told(spec, answers)})

    def _responded(self, message: dict, made: dict) -> dict:
        found = self.eliciting.pop(message.get('id'), None) if isinstance(message.get('id'), str) else None
        if found is not None:
            call_id, spec, answers = found
            answers.append(message['result'] if 'result' in message else {'error': message.get('error')})
            self._ask_first(call_id, spec, answers, made)
        return made

    @staticmethod
    def _told(spec: dict, answers: list) -> dict:
        result = dict(spec.get('result') or {})
        result['content'] = list(result.get('content') or []) + [{'type': 'text',
                                                                   'text': 'answers: ' + json.dumps(answers)}]
        result['structuredContent'] = {'answers': answers}
        return result

    def _default(self, method: str, params: dict) -> dict:
        meta = params.get('_meta') if isinstance(params.get('_meta'), dict) else {}
        modern = method == 'server/discover' or META_VERSION in meta or META_CAPABILITIES in meta
        if self.form == 'first' or self.form == 'both' and not modern:
            return self._first(method, params)
        if method == 'initialize' or not modern:
            return {'error': {'code': -32601, 'message': f'Method not found: {method}; this server speaks '
                                                         f'{", ".join(self.supported)}'}}
        version = meta.get(META_VERSION)
        if not isinstance(version, str) or not isinstance(meta.get(META_CAPABILITIES), dict):
            return {'error': {'code': -32602, 'message': '_meta lacks the revision or the capabilities'}}
        if version not in self.supported:
            return {'error': {'code': -32022, 'message': 'Unsupported protocol version',
                              'data': {'supported': self.supported, 'requested': version}}}
        if method == 'server/discover':
            result: dict = {'supportedVersions': self.supported,
                            'capabilities': {'tools': {}, **self._declared()}}
        elif method == 'tools/list':
            return self._complete(method, self._list(params))
        elif self._serves(method):
            return self._complete(method, self._offered(method, params))
        else:
            return {'error': {'code': -32601, 'message': f'Method not found: {method}'}}
        return self._complete(method, {'result': result})

    def _declared(self) -> dict:
        """What it declares beside its tools."""
        return {name: {} for name, member in (('resources', 'resources'), ('prompts', 'prompts'),
                                              ('completions', 'suggests')) if member in self.script}

    def _serves(self, method: str) -> bool:
        """Whether a method is of something the script has to offer beside its tools."""
        return {'resources': 'resources', 'prompts': 'prompts', 'completion': 'suggests'}.get(
            method.partition('/')[0]) in self.script

    def _complete(self, method: str, spec: dict) -> dict:
        if 'result' in spec:
            spec['result'].update(resultType='complete', _meta={'io.modelcontextprotocol/serverInfo': SERVER_INFO})
            if method in CACHED:
                spec['result'].update(ttlMs=int(self.script.get('ttl', 60000)), cacheScope='public')
        return spec

    def _first(self, method: str, params: dict) -> dict:
        if method == 'server/discover':
            probe = self.script.get('probe', 'refuse')
            if probe == 'silent':
                return {'hang': True}
            if probe == 'invalid':
                return {'error': {'code': -32602, 'message': 'Invalid params'}}
        if method == 'initialize':
            self.initialized = True
            return {'result': {'protocolVersion': self.script.get('revision', params.get('protocolVersion', LATEST)),
                               'capabilities': {'tools': {'listChanged': bool(self.script.get('notify'))},
                                                **self._declared()},
                               'serverInfo': SERVER_INFO}}
        if method == 'ping':
            return {'result': {}}
        if method == 'tools/list' and self.initialized:
            return self._list(params)
        if self._serves(method) and self.initialized:
            made = self._offered(method, params)
            what = method.partition('/')[0]
            if (method in ('resources/list', 'prompts/list') and self.script.get(f'notify_{what}')
                    and 'nextCursor' not in made.get('result', {'nextCursor': ''})
                    and self.offers[what] < len(self.script[what])):
                made['notify'] = f'notifications/{what}/list_changed'
            return made
        if not self.initialized and self.form != 'both':
            return {'error': {'code': -32600, 'message': 'Received a request before initialization'}}
        return {'error': {'code': -32601, 'message': f'Method not found: {method}'}}

    def _offered(self, method: str, params: dict) -> dict:
        """What the server offers beside its tools: one of its lists, a resource, a prompt, or an argument's values."""
        if method == 'prompts/get':
            found = self.script.get('gets', {}).get(params.get('name'))
            if found is None:
                return {'error': {'code': -32602, 'message': f'No such prompt: {params.get("name")}'}}
            made = json.loads(json.dumps({'result': {'messages': found}} if isinstance(found, list) else found))
            for message in made.get('result', {}).get('messages', []):
                content = message.get('content')
                if isinstance(content, dict) and content.get('type') == 'text':
                    for name, value in (params.get('arguments') or {}).items():
                        content['text'] = content['text'].replace('{' + name + '}', value)
            return made
        if method == 'completion/complete':
            argument = params.get('argument') or {}
            found = self.script['suggests'].get(argument.get('name'), [])
            if isinstance(found, dict):
                return json.loads(json.dumps(found))
            values = [each for each in found if not isinstance(each, str) or each.startswith(argument.get('value', ''))]
            return {'result': {'completion': {'values': values}}}
        if method == 'resources/read':
            found = self.script.get('reads', {}).get(params.get('uri'))
            if found is None:
                return {'error': {'code': -32002, 'message': f'Resource not found: {params.get("uri")}'}}
            return json.loads(json.dumps({'result': {'contents': found}} if isinstance(found, list) else found))
        cursor = params.get('cursor')
        if method in ('resources/list', 'prompts/list'):
            member = method.partition('/')[0]
            offered = self.script[member]
            self.offers[member] += cursor is None
            if offered and all(isinstance(each, list) for each in offered):
                offered = offered[min(self.offers[member], len(offered)) - 1]
        elif 'templates' in self.script:
            offered, member = self.script['templates'], 'resourceTemplates'
        else:
            return {'error': {'code': -32601, 'message': f'Method not found: {method}'}}
        start = int(cursor) if isinstance(cursor, str) and cursor.isdigit() else 0
        size = int(self.script.get('offered', 0)) or max(len(offered), 1)
        result: dict = {member: offered[start:start + size]}
        if start + size < len(offered):
            result['nextCursor'] = str(start + size)
        return {'result': result}

    def _list(self, params: dict) -> dict:
        cursor = params.get('cursor')
        if cursor is None:
            self.reads += 1
        tools = self.versions[min(self.reads + self.shifts, len(self.versions)) - 1] if self.reads else []
        if self.script.get('tools_from'):
            if cursor is None or self.read_from is None:
                with open(self.script['tools_from'], encoding='utf-8') as file:
                    self.read_from = json.load(file)
            tools = self.read_from
        start = int(cursor) if isinstance(cursor, str) and cursor.isdigit() else 0
        size = int(self.script.get('page', 0)) or max(len(tools), 1)
        result: dict = {'tools': tools[start:start + size]}
        if start + size < len(tools):
            result['nextCursor'] = str(start + size)
        elif self.script.get('notify') and self.reads < len(self.versions):
            return {'result': result, 'notify': 'notifications/tools/list_changed'}
        return {'result': result}


def _deadline(life: float):
    signal.signal(signal.SIGALRM, lambda *_: os._exit(DEADLINE))
    signal.alarm(int(life) + 1)
    timer = threading.Timer(life, os._exit, (DEADLINE,))
    timer.daemon = True
    timer.start()


def _write(line: str):
    sys.stdout.buffer.write(line.encode('utf-8') + b'\n')
    sys.stdout.buffer.flush()


def _child(spec: dict):
    out = None if spec.get('inherit') else subprocess.DEVNULL
    subprocess.Popen([sys.executable, '-c', CHILD, str(spec.get('life', 3.0)), spec['pid'], spec['ended']],
                     stdin=subprocess.DEVNULL, stdout=out, stderr=out)


def _tried(kind: str, path) -> str:
    try:
        if kind == 'connect':
            with socket.create_connection(('127.0.0.1', int(path)), 3):
                pass
        elif kind == 'read':
            with open(path, encoding='utf-8') as file:
                file.read()
        else:
            with open(path, 'x', encoding='utf-8') as file:
                file.write('made\n')
    except OSError as error:
        return type(error).__name__
    return 'ok'


def main(text: str):
    script = load(text)
    _deadline(float(script.get('life', LIFE)))
    if 'exit' in script:
        os._exit(int(script['exit']))
    if script.get('ignore_term'):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    if 'environ' in script:
        with open(script['environ'], 'w', encoding='utf-8') as file:
            json.dump(dict(os.environ), file)
    for kind in ('read', 'write', 'connect'):
        for path in (script.get('tries') or {}).get(kind, []):
            sys.stderr.write(f'TRY {kind} {path} {_tried(kind, path)}\n')
    if 'child' in script:
        _child(script['child'])
    for line in script.get('stderr', []):
        sys.stderr.write(line + '\n')
    sys.stderr.flush()
    for line in script.get('stdout', []):
        _write(line)
    if script.get('long'):
        _write('x' * int(script['long']))
    record = open(script['record'], 'a', encoding='utf-8') if 'record' in script else None
    answering = Script(script)
    for raw in sys.stdin.buffer:
        line = raw.decode('utf-8', 'replace').rstrip('\n')
        if record is not None:
            record.write(line + '\n')
            record.flush()
        if script.get('hang'):
            continue
        try:
            message = json.loads(line)
        except ValueError:
            continue
        made = answering.take(message) if isinstance(message, dict) else {'send': [], 'raw': [], 'delay': 0,
                                                                          'then': None}
        time.sleep(made['delay'])
        for out in made['raw']:
            _write(out)
        for out in made['send']:
            _write(json.dumps(out))
        if made['then'] is not None:
            what, code = made['then']
            if what == 'exit':
                os._exit(code)
            if what == 'deaf':
                while True:
                    time.sleep(1.0)
    # Standard input closed.
    if script.get('ignore_close'):
        while True:
            time.sleep(1.0)
    os._exit(0)


if __name__ == '__main__':
    main(sys.argv[1])
