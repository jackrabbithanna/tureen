"""The scripted host: a real HTTP server on this computer that the recorded runs reach through Tureen's own transport.

Each type of host has an address of its own (`PORTS`) and is answered in its own wire form. What a model says comes from
the scene's script, in order (`Host.say`): a reply may be told for which request it is (`to`, words its body holds), so
that two agents asking at once each get their own. Every request is kept as it arrived (`Host.requests`): the address,
the method, the path, the headers Tureen set and the body, its keys in their order.

It imports nothing of Tureen's."""
import base64
import hashlib
import json
import socketserver
import struct
import threading
from http.server import BaseHTTPRequestHandler

# Where a host of each type listens. Only Ollama's address is its own: the companies' are fixed in Tureen, and
# `reach.redirect` leads them here.
OLLAMA = 'http://127.0.0.1:11434'
ANTHROPIC, OPENAI, OPENROUTER = 'https://api.anthropic.com', 'https://api.openai.com', 'https://openrouter.ai'
PORTS = {OLLAMA: 11434, ANTHROPIC: 18101, OPENAI: 18102, OPENROUTER: 18103}
# What libsoup sets by itself: not Tureen's word, and the port is in the first.
NOT_TUREENS = frozenset(('host', 'accept-encoding', 'connection', 'content-length', 'upgrade', 'sec-websocket-key',
                         'sec-websocket-version', 'sec-websocket-extensions'))
SECONDS = 90.0

HERON, WREN, SHORT, PLOVER, TEAL, KITE = ('heron:7b', 'wren:3b', 'wren-short:3b', 'plover:1b', 'teal-embed:1b',
                                        'kite-image:2b')
CLAUDE, GPT, ROUTED = 'claude-haiku-5-5', 'gpt-5.4', 'made-up/otter-1'
CAPABILITIES = {HERON: ['completion', 'tools', 'thinking', 'vision'], WREN: ['completion', 'tools'],
                SHORT: ['completion', 'tools'], PLOVER: ['decision'], TEAL: ['embedding']}
CONTEXT = {SHORT: 24000}
LOADED = 65536  # the context a model is loaded with where nobody says, of the 131072 each takes
CLAUDE_MODEL = {
    'type': 'model', 'id': CLAUDE, 'display_name': 'Claude Haiku 5.5', 'created_at': '2026-10-07T18:00:00Z',
    'max_input_tokens': 1000000, 'max_tokens': 128000,
    'capabilities': {
        'citations': {'supported': True},
        'effort': {'supported': True, **{level: {'supported': True} for level in ('low', 'medium', 'high', 'max')}},
        'image_input': {'supported': True}, 'pdf_input': {'supported': True}, 'structured_outputs': {'supported': True},
        'server_tools': {'supported': True, 'web_search': {'supported': True}},
        'thinking': {'supported': True, 'types': {'enabled': {'supported': False}, 'adaptive': {'supported': True},
                                                  'disabled': {'supported': True}, 'between_tools': {'supported': False}}}}}


class Gate:
    """Holds a reply where the script says so: `reached` once the host waits there, and it goes on after `open`."""

    def __init__(self):
        self.reached, self.let = threading.Event(), threading.Event()

    def wait(self):
        """For the scene: until the host stands at the gate."""
        if not self.reached.wait(SECONDS):
            raise AssertionError('The host never came to the gate')

    def open(self):
        self.let.set()

    def hold(self):
        self.reached.set()
        self.let.wait(SECONDS)


class Reply:
    """What a model says to one request: pieces of text (a `Gate` among them holds it there), calls of tools, thinking,
    the tokens counted (`tokens`, in and out; of those in, what was `cached` and what was `written` to the cache, the latter
    for an hour where the request asks for it; of those out, what was `thought`); or a refusal (`status` and `error`). `to`
    are words the request holds, `lacks` words it does not, `at` the address it goes to; `who` the agent that asks, in a
    scene with several."""

    def __init__(self, *text, calls=(), thinking='', tokens=(100, 10), cached=0, written=0, thought=0, status=200, error=None, to=None,
                 lacks=None, at=None, who=None, cost=None):
        self.text, self.calls, self.thinking, self.tokens = text, list(calls), thinking, tokens
        self.cached, self.written, self.thought = cached, written, thought
        self.status, self.error, self.cost = status, error, cost  # `cost`: in dollars, where the host says it
        self.to, self.lacks, self.at, self.who = to, lacks, at, who

    def fits(self, origin, text):
        return self.at in (None, origin) and (self.to is None or self.to in text) and (self.lacks is None or self.lacks not in text)


def call(name, /, **arguments):
    return name, arguments


class _Server(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = daemon_threads = True
    block_on_close = False


class Host:
    """Every address at once, for one scene."""

    def __init__(self):
        self.requests, self.script, self.faults = [], [], []
        self.lock = threading.Lock()
        self.calls = 0
        self.loaded = {}  # the models that answered, as `/api/ps` lists them: each with the size of the context it has
        self.sizes = True  # False: `/api/ps` lists none, as a host that is asked through something that hides it
        self.going = threading.Event()
        self.going.set()
        self.servers = []
        for origin, port in PORTS.items():
            server = _Server(('127.0.0.1', port), _Handler)
            server.host, server.origin = self, origin
            threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
            self.servers.append(server)

    def say(self, *text, **how):
        """The next reply of a model's: a `Reply`, or what one is made of."""
        reply = text[0] if text and isinstance(text[0], Reply) else Reply(*text, **how)
        with self.lock:
            self.script.append(reply)
        return reply

    def hold(self):
        """Answer nothing a model is asked until `go_on`: the scene is not ready to see what comes."""
        self.going.clear()

    def go_on(self):
        self.going.set()

    def close(self):
        for server in self.servers:
            server.shutdown()
            server.server_close()
        if self.script:
            self.faults.append(f'{len(self.script)} replies were never asked for; the next: {self.script[0].text}')

    def kept(self, handler, body, raw, sent=None):
        """Keep a request as it came, and give what is kept, to which the answer's status is added."""
        headers = {name: value for name, value in handler.headers.items() if name.lower() not in NOT_TUREENS}
        made = {'to': handler.server.origin, 'method': sent or handler.command, 'path': handler.path, 'headers': headers,
                'body': body}
        if raw and raw != json.dumps(body).encode():
            made['bytes'] = raw.decode('utf-8', 'backslashreplace')  # written in another way than Python writes JSON
        with self.lock:
            self.requests.append(made)
        return made

    def reply(self, origin, raw):
        """The script's next reply to this request, taken; None, and a fault, where it has none."""
        text = raw.decode('utf-8', 'replace')
        self.going.wait(SECONDS)
        with self.lock:
            for reply in self.script:
                if reply.fits(origin, text):
                    self.script.remove(reply)
                    return reply
            self.faults.append(f'The script has no reply to a request of {origin}: {text[-300:]}')
        return None

    def load(self, body):
        """A model is loaded once it is asked, with the context the request names, or the host's own."""
        size = (body.get('options') or {}).get('num_ctx') or CONTEXT.get(body['model'], LOADED)
        with self.lock:
            self.loaded[body['model']] = size

    def running(self):
        with self.lock:
            return 200, {'models': [{'name': name, 'model': name, 'size': 2000000, 'size_vram': 2000000, 'context_length': size,
                                     'digest': f'made-up-digest-of-{name}', 'details': {'family': name.split(':')[0]}}
                                    for name, size in self.loaded.items()] if self.sizes else []}

    def number(self):
        """The number of a call, which the hosts that name calls put in their ids."""
        with self.lock:
            self.calls += 1
            return self.calls


class _Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    timeout = SECONDS

    def log_message(self, *args):
        pass

    def handle(self):
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass  # the client let go: a stop

    def do_GET(self):
        if self.headers.get('Upgrade', '').lower() == 'websocket':
            return self.socket()
        self.answer(b'')

    def do_POST(self):
        self.answer(self.rfile.read(int(self.headers.get('Content-Length', 0))))

    do_DELETE = do_POST

    def json(self, kept, status, body):
        kept['answered'] = status
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def answer(self, raw):
        try:
            body = json.loads(raw) if raw else None
        except ValueError:
            body = raw.decode('utf-8', 'backslashreplace')
        kept = self.server.host.kept(self, body, raw)
        path = self.path.split('?', 1)[0]
        if (self.server.origin, path) == (OLLAMA, '/api/ps'):
            return self.json(kept, *self.server.host.running())
        listed = LISTS.get((self.server.origin, path))
        if listed is not None:
            return self.json(kept, *listed(body))
        for start, one in ONES.items():
            if (self.server.origin, path.startswith(start[1])) == (start[0], True):
                return self.json(kept, *one(path[len(start[1]):]))
        chat = CHATS.get((self.server.origin, path))
        if chat is None:
            self.server.host.faults.append(f'Nothing answers {self.command} {self.server.origin}{self.path}')
            return self.json(kept, 404, {'error': 'The scripted host has nothing here'})
        reply = self.server.host.reply(self.server.origin, raw)
        if reply is not None and reply.who is not None:
            kept['of'] = reply.who
        if reply is None:
            return self.json(kept, 500, {'error': 'The script has no reply'})
        if reply.status != 200:
            return self.json(kept, reply.status, reply.error)
        if self.server.origin == OLLAMA:
            self.server.host.load(body)
        kept['answered'] = 200
        self.send_response(200)
        self.send_header('Content-Type', 'application/x-ndjson' if chat is ollama else 'text/event-stream')
        self.send_header('Transfer-Encoding', 'chunked')
        self.end_headers()
        for piece in chat(self.server.host, body, reply):
            if isinstance(piece, Gate):
                self.wfile.flush()
                piece.hold()
                continue
            data = piece.encode()
            self.wfile.write(b'%x\r\n%s\r\n' % (len(data), data))
            self.wfile.flush()
        self.wfile.write(b'0\r\n\r\n')

    # A WebSocket, as a ChatGPT plan's runs keep one (RFC 6455): text messages of one frame.

    def socket(self):
        host = self.server.host
        host.kept(self, None, b'', 'WebSocket')['answered'] = 101
        accept = base64.b64encode(hashlib.sha1(  # noqa: S324 -- the handshake's own
            (self.headers['Sec-WebSocket-Key'] + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest()).decode()
        self.send_response(101)
        for name, value in (('Upgrade', 'websocket'), ('Connection', 'Upgrade'), ('Sec-WebSocket-Accept', accept)):
            self.send_header(name, value)
        self.end_headers()
        self.close_connection = True
        while (raw := self.message()) is not None:
            body = json.loads(raw)
            kept = host.kept(self, body, raw, 'message')
            del kept['headers']
            reply = host.reply(self.server.origin, raw)
            if reply is None or reply.status != 200:
                kept['answered'] = status = reply.status if reply else 500
                self.frame(1, json.dumps({'type': 'error', 'status': status,
                                          **(reply.error if reply else {'error': {'message': 'no reply'}})}).encode())
                continue
            kept['answered'] = 200
            for event in responses_events(host, body, reply):
                if isinstance(event, Gate):
                    event.hold()
                else:
                    self.frame(1, json.dumps(event).encode())

    def message(self):
        """The next text message; None once the other side closes."""
        whole = b''
        while True:
            head = self.rfile.read(2)
            if len(head) < 2:
                return None
            kind, length = head[0] & 15, head[1] & 127
            if length > 125:
                length, = struct.unpack('>H', self.rfile.read(2)) if length == 126 else struct.unpack('>Q', self.rfile.read(8))
            mask = self.rfile.read(4)
            data = self.rfile.read(length)
            data = bytes(byte ^ mask[index % 4] for index, byte in enumerate(data))
            if kind == 8:
                self.frame(8, data[:2])
                return None
            if kind == 9:
                self.frame(10, data)
            elif kind in (0, 1):
                whole += data
                if head[0] & 128:
                    return whole

    def frame(self, kind, data):
        size = len(data)
        length = bytes((size,)) if size < 126 else (struct.pack('>BH', 126, size) if size < 65536 else struct.pack('>BQ', 127, size))
        self.wfile.write(bytes((128 | kind,)) + length + data)
        self.wfile.flush()


# What a host says of its models and of itself.

def _tags(_body):
    return 200, {'models': [{'name': name, 'model': name, 'digest': f'made-up-digest-of-{name}', 'size': 1000000,
                             'capabilities': CAPABILITIES[name], 'details': {'family': name.split(':')[0]}}
                            for name in CAPABILITIES]}


def _show(body):
    name = body.get('model')
    if name not in CAPABILITIES:
        return 404, {'error': f'model "{name}" not found'}
    family = name.split(':')[0]
    return 200, {'capabilities': CAPABILITIES[name], 'details': {'family': family, 'parameter_size': '7B'},
                 'model_info': {'general.architecture': family, f'{family}.context_length': CONTEXT.get(name, 131072)}}


def _embed(body):
    """Vectors that are a text's own, so that the search of a collection finds the same again."""
    texts = body['input'] if isinstance(body['input'], list) else [body['input']]
    found = []
    for text in texts:
        digest = hashlib.sha256(text.lower().encode()).digest()
        found.append([round((byte - 128) / 128, 4) for byte in digest[:16]])
    return 200, {'model': body['model'], 'embeddings': found, 'prompt_eval_count': sum(len(text.split()) for text in texts)}


def _decided(body):
    """Each question answered: yes, the first choice, the middle of a scale."""
    answers = {}
    for name, question in (body.get('questions') or {}).items():
        kind, criteria = question.get('type'), question.get('criteria')
        answer = answers[name] = {'type': kind}
        if kind == 'noul':
            answer['noul'] = 0.9
            continue
        names = [str(place) for place in range(len(criteria))] if isinstance(criteria, list) else list(criteria or ())
        answer['probabilities'] = {each: round(1 / len(names), 4) for each in names}
        answer['confidence'] = 0.5
        if kind == 'choice':
            answer['choice'] = names[0]
        else:
            answer.update(score=(len(names) - 1) / 2, legend=dict(zip(names, criteria)))
    return 200, {'model': body.get('model'), 'answers': answers, 'usage': {'input_tokens': 21, 'output_tokens': 3}}


PICTURE = ('iVBORw0KGgoAAAANSUhEUgAAAAQAAAAECAIAAAAmkwkpAAAALUlEQVR42g3HsQGAIAwAsCLPiDwDsuUSxedttkRwMniIQmPyZg4u'
           'bnam0ll8/HyHDxnW0IobAAAAAElFTkSuQmCC')


def _painted(_body):
    return 200, {'created': 1, 'data': [{'b64_json': PICTURE}], 'output_format': 'png', 'quality': 'low', 'size': '1024x1024',
                 'usage': {'input_tokens': 11, 'output_tokens': 196, 'total_tokens': 207,
                           'input_tokens_details': {'text_tokens': 11, 'image_tokens': 0}}}


# Dollars for a token, as its catalog gives them: the one host here whose models' prices are known.
ROUTED_MODEL = {
    'id': ROUTED, 'canonical_slug': f'{ROUTED}-2031-01-01', 'name': 'Made up: Otter 1', 'created': 1, 'context_length': 200000,
    'architecture': {'input_modalities': ['text'], 'output_modalities': ['text']}, 'top_provider': {'max_completion_tokens': 32000},
    'pricing': {'prompt': '0.000002', 'completion': '0.00001', 'input_cache_read': '0.0000002', 'input_cache_write': '0.0000025'},
    'supported_parameters': ['max_tokens', 'temperature', 'seed', 'tools', 'tool_choice', 'reasoning'],
    'reasoning': {'supported_efforts': ['low', 'medium', 'high'], 'mandatory': False}}


LISTS = {
    (OPENROUTER, '/api/v1/models'): lambda _body: (200, {'data': [ROUTED_MODEL]}),
    **{(OPENROUTER, f'/api/v1/{kind}/models'): lambda _body: (200, {'data': []}) for kind in ('embeddings', 'images')},
    (OPENAI, '/v1/images/generations'): _painted,
    (OLLAMA, '/page'): lambda _body: (200, {'page': 'The river in spring', 'birds': ['heron', 'wren']}),
    (OLLAMA, '/api/tags'): _tags, (OLLAMA, '/api/show'): _show, (OLLAMA, '/api/embed'): _embed,
    (OLLAMA, '/api/version'): lambda _body: (200, {'version': '0.99.0'}),
    (OLLAMA, '/v1/systemone'): _decided,
    (ANTHROPIC, '/v1/models'): lambda _body: (200, {'data': [CLAUDE_MODEL], 'has_more': False, 'first_id': CLAUDE,
                                                    'last_id': CLAUDE}),
    (ANTHROPIC, '/v1/messages/count_tokens'): lambda _body: (200, {'input_tokens': 4321}),
    (OPENAI, '/v1/responses/input_tokens'): lambda _body: (200, {'input_tokens': 1234, 'object': 'response.input_tokens'}),
    (OPENAI, '/v1/models'): lambda _body: (200, {
        'object': 'list', 'data': [{'id': GPT, 'object': 'model', 'created': 1, 'owned_by': 'made up'},
                                   {'id': 'gpt-image-2', 'object': 'model', 'created': 1, 'owned_by': 'made up'}],
        'models': [{'visibility': 'list', 'slug': GPT, 'display_name': 'GPT made up'}]}),
}
ONES = {(ANTHROPIC, '/v1/models/'): lambda name: (200, CLAUDE_MODEL) if name == CLAUDE else (404, {
    'type': 'error', 'error': {'type': 'not_found_error', 'message': f'model: {name}'}})}


# A reply in each wire form: pieces of the body, each written by itself.

def ollama(host, body, reply):
    def line(message, **fields):
        return json.dumps({'model': body['model'], 'created_at': '2031-03-04T05:00:00Z',
                           'message': {'role': 'assistant', **message}, 'done': False, **fields}) + '\n'
    if reply.thinking:
        yield line({'content': '', 'thinking': reply.thinking})
    for piece in reply.text:
        yield piece if isinstance(piece, Gate) else line({'content': piece})
    if reply.calls:
        yield line({'content': '', 'tool_calls': [{'function': {'name': name, 'arguments': arguments}}
                                                  for name, arguments in reply.calls]})
    yield line({'content': ''}, done=True, done_reason='stop', prompt_eval_count=reply.tokens[0], eval_count=reply.tokens[1],
               total_duration=3000000, load_duration=1000000, prompt_eval_duration=1000000, eval_duration=1000000)


def generated(_host, body, reply):
    """Ollama's raw generate, with the probabilities of each piece where they are asked for."""
    def likely(piece):
        return {'token': piece, 'logprob': -0.25, 'bytes': list(piece.encode())}
    for piece in reply.text:
        asked = {'logprobs': [{**likely(piece), 'top_logprobs': [likely(piece), likely('no')][:body.get('top_logprobs', 0)]}]} if body.get('logprobs') else {}
        yield piece if isinstance(piece, Gate) else json.dumps({'model': body['model'], 'response': piece, 'done': False, **asked}) + '\n'
    yield json.dumps({'model': body['model'], 'response': '', 'done': True, 'done_reason': 'stop',
                      'prompt_eval_count': reply.tokens[0], 'eval_count': reply.tokens[1], 'total_duration': 3000000,
                      'load_duration': 1000000, 'prompt_eval_duration': 1000000, 'eval_duration': 1000000}) + '\n'


def messages(host, body, reply):
    """Anthropic's Messages."""
    def event(kind, **fields):
        return f'event: {kind}\ndata: {json.dumps({"type": kind, **fields})}\n\n'
    hour = '"ttl": "1h"' in json.dumps(body)
    usage = {'input_tokens': reply.tokens[0] - reply.cached - reply.written, 'output_tokens': 1, 'cache_read_input_tokens': reply.cached,
             'cache_creation_input_tokens': reply.written,
             'cache_creation': {'ephemeral_5m_input_tokens': 0 if hour else reply.written, 'ephemeral_1h_input_tokens': reply.written if hour else 0}}
    yield event('message_start', message={'id': f'msg_made_up_{host.number()}', 'type': 'message', 'role': 'assistant',
                                          'model': body['model'], 'content': [], 'stop_reason': None, 'usage': usage})
    index = 0
    if reply.thinking:
        yield event('content_block_start', index=index, content_block={'type': 'thinking', 'thinking': '', 'signature': ''})
        yield event('content_block_delta', index=index, delta={'type': 'thinking_delta', 'thinking': reply.thinking})
        yield event('content_block_delta', index=index, delta={'type': 'signature_delta', 'signature': 'a-made-up-signature'})
        yield event('content_block_stop', index=index)
        index += 1
    if reply.text:
        yield event('content_block_start', index=index, content_block={'type': 'text', 'text': ''})
        for piece in reply.text:
            yield piece if isinstance(piece, Gate) else event('content_block_delta', index=index,
                                                              delta={'type': 'text_delta', 'text': piece})
        yield event('content_block_stop', index=index)
        index += 1
    for name, arguments in reply.calls:
        yield event('content_block_start', index=index, content_block={'type': 'tool_use', 'id': f'toolu_made_up_{host.number()}',
                                                                       'name': name, 'input': {}})
        yield event('content_block_delta', index=index, delta={'type': 'input_json_delta', 'partial_json': json.dumps(arguments)})
        yield event('content_block_stop', index=index)
        index += 1
    yield event('message_delta', delta={'stop_reason': 'tool_use' if reply.calls else 'end_turn', 'stop_sequence': None},
                usage={'output_tokens': reply.tokens[1], 'output_tokens_details': {'thinking_tokens': reply.thought}})
    yield event('message_stop')


def responses_events(host, body, reply):
    """OpenAI's Responses, as events."""
    output = []
    if reply.thinking:
        output.append({'type': 'reasoning', 'id': f'rs_made_up_{host.number()}', 'encrypted_content': 'made-up-opaque-reasoning',
                       'summary': [{'type': 'summary_text', 'text': reply.thinking}]})
    if reply.text:
        output.append({'type': 'message', 'id': f'msg_made_up_{host.number()}', 'role': 'assistant', 'status': 'completed',
                       'phase': 'commentary' if reply.calls else 'final_answer',
                       'content': [{'type': 'output_text', 'annotations': [],
                                    'text': ''.join(piece for piece in reply.text if isinstance(piece, str))}]})
    namespaces = {tool['name']: space['name'] for space in body.get('tools') or () if space.get('type') == 'namespace'
                  for tool in space.get('tools') or ()}
    for name, arguments in reply.calls:
        number = host.number()
        output.append({'type': 'function_call', 'id': f'fc_made_up_{number}', 'call_id': f'call_made_up_{number}', 'name': name,
                       **({'namespace': namespaces[name]} if name in namespaces else {}),
                       'arguments': json.dumps(arguments), 'status': 'completed'})
    shell = {'id': 'resp_made_up', 'object': 'response', 'model': body['model'], 'output': []}
    yield {'type': 'response.created', 'response': {**shell, 'status': 'in_progress'}}
    for index, item in enumerate(output):
        where = {'item_id': item['id'], 'output_index': index}
        begun = {**item, 'status': 'in_progress', 'arguments': ''} if item['type'] == 'function_call' else (
            {**item, 'status': 'in_progress', 'content': []} if item['type'] == 'message' else item)
        yield {'type': 'response.output_item.added', 'item': begun, 'output_index': index}
        if item['type'] == 'message':
            for piece in reply.text:
                yield piece if isinstance(piece, Gate) else {'type': 'response.output_text.delta', 'delta': piece,
                                                             'content_index': 0, **where}
        elif item['type'] == 'function_call':
            yield {'type': 'response.function_call_arguments.delta', 'delta': item['arguments'], **where}
            yield {'type': 'response.function_call_arguments.done', 'arguments': item['arguments'], 'name': item['name'], **where}
        else:
            yield {'type': 'response.reasoning_summary_text.delta', 'delta': reply.thinking, 'summary_index': 0, **where}
        yield {'type': 'response.output_item.done', 'item': item, 'output_index': index}
    yield {'type': 'response.completed', 'response': {
        **shell, 'status': 'completed', 'output': output,
        'usage': {'input_tokens': reply.tokens[0], 'output_tokens': reply.tokens[1],
                  'input_tokens_details': {'cached_tokens': reply.cached, 'cache_write_tokens': reply.written},
                  'output_tokens_details': {'reasoning_tokens': reply.thought}, 'total_tokens': sum(reply.tokens)}}}


def responses(host, body, reply):
    for event in responses_events(host, body, reply):
        yield event if isinstance(event, Gate) else f'event: {event["type"]}\ndata: {json.dumps(event)}\n\n'


def completions(host, body, reply):
    """OpenRouter's Chat Completions."""
    def chunk(delta=None, finish=None, **fields):
        choices = [] if delta is None else [{'index': 0, 'delta': delta, 'finish_reason': finish}]
        return f'data: {json.dumps({"id": "gen-made-up", "model": body["model"], "choices": choices, **fields})}\n\n'
    yield ': OPENROUTER PROCESSING\n\n'
    if reply.thinking:
        yield chunk({'role': 'assistant', 'content': '', 'reasoning': reply.thinking})
    for piece in reply.text:
        yield piece if isinstance(piece, Gate) else chunk({'content': piece})
    for index, (name, arguments) in enumerate(reply.calls):
        yield chunk({'tool_calls': [{'index': index, 'id': f'call_made_up_{host.number()}', 'type': 'function',
                                     'function': {'name': name, 'arguments': json.dumps(arguments)}}]})
    yield chunk({'content': ''}, 'tool_calls' if reply.calls else 'stop')
    yield chunk(usage={'prompt_tokens': reply.tokens[0], 'completion_tokens': reply.tokens[1], 'total_tokens': sum(reply.tokens),
                       'prompt_tokens_details': {'cached_tokens': reply.cached, 'cache_write_tokens': reply.written},
                       'completion_tokens_details': {'reasoning_tokens': reply.thought},
                       **({} if reply.cost is None else {'cost': reply.cost})})
    yield 'data: [DONE]\n\n'


CHATS = {(OPENROUTER, '/api/v1/chat/completions'): completions, (OLLAMA, '/api/chat'): ollama, (OLLAMA, '/api/generate'): generated, (ANTHROPIC, '/v1/messages'): messages,
         (OPENAI, '/v1/responses'): responses}
