"""Local functions on a ChatGPT plan. No call leaves the stream until its entire round agrees."""
import json
import re

from ..structured import parse_json
from . import openai_platform as platform

NAMESPACE = 'tureen'
CALL = 'function_call'
ADDED = 'response.output_item.added'
DONE = 'response.output_item.done'
DELTA = 'response.function_call_arguments.delta'
ARGUMENTS = 'response.function_call_arguments.done'


def _require(condition):
    if not condition:
        raise ValueError


def _name(value):
    return isinstance(value, str) and re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', value)


def _id(value):
    return isinstance(value, str) and re.fullmatch(r'[!-~]{1,256}', value)


def namespace(tools):
    """Only function schemas. Never forward other fields of a local or manual tool."""
    _require(isinstance(tools, (list, tuple)))
    names: set = set()
    functions = []
    for tool in tools:
        _require(isinstance(tool, dict) and tool.get('type') == 'function')
        function = tool.get('function')
        _require(isinstance(function, dict))
        name, parameters = function.get('name'), function.get('parameters')
        _require(_name(name) and name not in names and isinstance(parameters, dict)
                 and parameters.get('type') == 'object')
        names.add(name)
        item = dict(type='function', name=name, parameters=parameters, strict=False)
        if 'description' in function:
            _require(isinstance(function['description'], str))
            item['description'] = function['description']
        functions.append(item)
    return dict(type='namespace', name=NAMESPACE, description='Local tools in Tureen.', tools=functions)


def check_history(history):
    """Require explicit ids on both halves before the shared Responses converter can supply any."""
    pending: dict = {}
    seen: set = set()
    for message in history:
        role = message['role']
        if role == 'tool':
            key = message.get('tool_call_id')
            _require(_id(key) and key in pending and message.get('tool_name', pending[key]) == pending[key])
            del pending[key]
            continue
        for call in message.get('tool_calls') or ():
            _require(role == 'assistant' and isinstance(call, dict))
            key, function = call.get('id'), call.get('function')
            _require(_id(key) and key not in seen and isinstance(function, dict) and _name(function.get('name')))
            _require(call.get('namespace', NAMESPACE) == NAMESPACE)
            args = function.get('arguments')
            _require(isinstance(parse_json(args) if isinstance(args, str) else args, dict))
            pending[key] = function['name']
            seen.add(key)
    _require(not pending)


class Round:
    """Match streamed parts by output index and item id, then compare with the final response."""

    def __init__(self, body):
        self.offered = {function['name'] for group in body.get('tools', ()) for function in group['tools']}
        self.used = {item['call_id'] for item in body['input'] if item.get('type') == CALL}
        self.parts: dict = {}
        self.ids: set = set()
        self.finished: dict = {}
        self.arguments: dict = {}
        self.sealed: set = set()
        self.lengths: dict = {}
        self.size = 0

    def take(self, event):
        kind = event.get('type')
        index = event.get('output_index')
        if kind == 'response.output_text.delta':
            if index is not None:
                _require(type(index) is int and index >= 0 and index not in self.finished)
                if index in self.parts:
                    _require(self.parts[index]['type'] == 'message' and event.get('item_id') == self.parts[index]['id'])
                self.lengths[index] = self.lengths.get(index, 0) + event['length']
            return
        if kind not in (ADDED, DONE, DELTA, ARGUMENTS):
            return
        _require(type(index) is int and index >= 0 and index not in self.finished)
        if kind in (ADDED, DONE):
            item = event.get('item')
            _require(isinstance(item, dict) and item.get('type') in ('message', 'reasoning', CALL))
            key = item.get('id')
            _require(_id(key) and ('item_id' not in event or event['item_id'] == key))
            if item['type'] == CALL:
                _require(index not in self.lengths)
                _require(all(event[field] == item.get(field) for field in ('name', 'namespace', 'call_id')
                             if field in event))
            if kind == ADDED:
                _require(index not in self.parts and key not in self.ids)
                self.ids.add(key)
                self.parts[index] = item
                if item['type'] == CALL:
                    call = item.get('call_id')
                    _require(item.get('namespace') == NAMESPACE and item.get('name') in self.offered
                             and _id(call) and call not in self.used and isinstance(item.get('arguments'), str)
                             and item.get('status') in ('in_progress', 'completed'))
                    self.size += len(item['arguments'])
                    _require(self.size <= 4_000_000)
                    self.used.add(call)
                    self.arguments[index] = [item['arguments']]
                return
            _require(index in self.parts)
            first = self.parts[index]
            _require(first['id'] == key and first['type'] == item['type'])
            if item['type'] == CALL:
                _require(all(first[field] == item.get(field) for field in ('name', 'namespace', 'call_id')))
                _require(index in self.sealed and item.get('arguments') == ''.join(self.arguments[index]))
            self.finished[index] = item
            return
        _require(index in self.arguments and index not in self.sealed)
        first = self.parts[index]
        _require(event.get('item_id') == first['id'])
        _require(all(event[field] == first[field] for field in ('name', 'namespace', 'call_id') if field in event))
        if kind == DELTA:
            delta = event.get('delta')
            _require(isinstance(delta, str))
            self.size += len(delta)
            _require(self.size <= 4_000_000)
            if delta:
                self.arguments[index].append(delta)
        else:
            _require(event.get('arguments') == ''.join(self.arguments[index]))
            self.sealed.add(index)

    def finish(self, response, secret, registration):
        output = response.get('output', [])
        _require(isinstance(output, list) and self.parts.keys() == self.finished.keys())
        if self.arguments:
            _require(len(output) == len(self.finished))
        _require(all(index < len(output) and output[index] == item for index, item in self.finished.items()))
        calls: list = []
        kept: list = []
        waiting: list = []
        spans = []
        for index, item in enumerate(output):
            _require(isinstance(item, dict))
            kind = item.get('type')
            if kind == CALL:
                _require(index in self.arguments and item.get('status') == 'completed')
                args = parse_json(item['arguments'])
                _require(isinstance(args, dict))
                call = dict(id=item['call_id'], function=dict(name=item['name'], arguments=args))
                encoded = json.dumps(call, ensure_ascii=False, allow_nan=False).encode()
                _require(json.dumps(secret)[1:-1].encode() not in encoded)
                for part in waiting:
                    part['call'] = len(calls)
                waiting.clear()
                calls.append(call)
            elif kind == 'message':
                waiting.clear()
                phase = item.get('phase')
                _require(phase in (None, 'commentary', 'final_answer'))
                if index in self.lengths:
                    spans.append((phase, self.lengths[index]))
            elif kind == platform.REASONING:
                value = item.get('encrypted_content')
                if value:
                    _require(isinstance(value, str) and secret not in value)
                    kept.append(dict(value=value, type=kind, registration=registration))
                    waiting.append(kept[-1])
            else:
                raise ValueError
        if any(phase for phase, length in spans):
            kept.append(dict(value=json.dumps(spans), type=platform.PHASE, registration=registration))
        result = {}
        if calls:
            result['tool_calls'] = calls
        if kept:
            result['carried'] = kept
        return result
