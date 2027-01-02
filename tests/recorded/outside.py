"""An outside MCP server over standard input and output, whose tools do a little and which writes down all it is sent: each
message is a line of the file named by its first argument, written before the message is answered. Calls are answered side by
side, but for a note on another bird than the heron: it waits until the heron's was answered for a while, so that what a run
keeps of the two comes in one order. It imports nothing of Tureen's, and ends with its input, or by itself after `LIFE`
seconds."""
import json
import os
import signal
import sys
import threading
import time

LIFE = 400


def _tool(name, description, properties, read_only):
    return {'name': name, 'description': description, 'annotations': {'readOnlyHint': read_only},
            'inputSchema': {'type': 'object', 'properties': properties, 'required': list(properties), 'additionalProperties': False}}


TEXT = {'type': 'string'}
TOOLS = [_tool('look', 'Reads the entry of a bird from the register.', {'bird': TEXT}, True),
         _tool('note', 'Writes a line to the entry of a bird in the register.', {'bird': TEXT, 'line': TEXT}, False),
         _tool('wait', 'Waits at the hide until somebody comes.', {'hide': TEXT}, True)]


heron_noted = threading.Event()


def called(ran, name, given):
    if name == 'wait':
        until = time.monotonic() + 60
        while not os.path.exists(os.path.join(os.path.dirname(ran), 'somebody-came')) and time.monotonic() < until:
            time.sleep(0.02)
        return 'Somebody came.'
    if name == 'note' and given['bird'] != 'heron':
        heron_noted.wait(20)
        time.sleep(1)
    return f'{given["bird"]}: seen twice at the weir.' if name == 'look' else f'Noted of {given["bird"]}: {given["line"]}'


said = threading.Lock()


def answer(number, **fields):
    with said:
        print(json.dumps({'jsonrpc': '2.0', 'id': number, **fields}), flush=True)


def written(ran, line):
    with said, open(ran, 'a', encoding='utf-8') as file:
        file.write(json.dumps({'process': os.getpid(), **line}) + '\n')


def answer_call(ran, number, params):
    given = params.get('arguments') or {}
    text = called(ran, params['name'], given)
    written(ran, {'answered': number})  # so that it is known which calls were here side by side
    answer(number, result={'content': [{'type': 'text', 'text': text}]})
    if given.get('bird') == 'heron' and params['name'] == 'note':
        heron_noted.set()


def main(ran):
    signal.alarm(LIFE)
    for line in sys.stdin:
        message = json.loads(line)
        written(ran, message)  # one thread reads, so the lines stand as the messages came
        if 'id' not in message or 'method' not in message:
            continue
        number, method, params = message['id'], message['method'], message.get('params') or {}
        if method == 'initialize':
            answer(number, result={'protocolVersion': '2025-11-25', 'capabilities': {'tools': {}},
                                   'serverInfo': {'name': 'register', 'version': '1'},
                                   'instructions': 'The register of the birds of a made-up river.'})
        elif method == 'tools/list':
            answer(number, result={'tools': TOOLS})
        elif method == 'tools/call':
            threading.Thread(target=answer_call, args=(ran, number, params), daemon=True).start()
        elif method == 'ping':
            answer(number, result={})
        else:
            answer(number, error={'code': -32601, 'message': 'Method not found'})


if __name__ == '__main__':
    main(sys.argv[1])
