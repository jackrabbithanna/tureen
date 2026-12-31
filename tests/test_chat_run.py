"""Chat turns without widgets: the request a tab or a call fills in, what refuses one, and a turn through the
engine, from its request to the messages its model is sent, its events, its rows, a tool round answered by hand,
a regenerate and an edit."""
import base64
import copy
import dataclasses
import json
import subprocess
import sys
import tempfile
import threading
import types
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import engine_modes
import engine_kind as kit
import test_engine
import test_tool_run
import walkthroughs as walks
from engine_kind import WAIT, Reader, normal, until
from src import chat_run, export
from src.chat_run import (KEEP, RETRY, WITHOUT, ChatKind, agui_tools, asked_after_search, edit_params, openai_tool, regenerate_params,
                          request_from_arguments, request_record, search_answer_params, send_params,
                          settings_from_record, tool_results_params, turn_of)
from src.context import estimate_context
from src.engine import engine as engine_module
from src.engine import events as ev
from src.engine import run as engine_run
from src.engine import reader as rd
from src.engine import records as rec
from src.engine.errors import InvalidParamsError, UnsupportedOperationError
from src.engine.feed import PIECES, key_of
from src.engine.reader import Follower, SessionReader
from src.knowledge import DEFAULT_RAG, SOURCE_INSTRUCTIONS
from src.providers import PROVIDERS, REFUSAL, Declined, ProviderError, RequestCancelled
from src.records import ModelTarget, RequestSettings, ViewState, WireOptions
from src.runtime import APP_KINDS, Runtime
from src.sending import ComposerInput
from src.engine.ordering import StreamOrder
from src.engine.schema import validate_event
from src.providers.openai import wire_messages
from src.tools import ToolResult
from pdf_kit import BROKEN, encoded, locked, pdf
from provider_fixture import DOCUMENT_LEAKS, READING, provider_patch
from tool_kit import KitTool, _object, asks, handle_tools, kit_tools
import store_reads

ROOT = Path(__file__).resolve().parents[1]
GIF = base64.b64encode(b'GIF89a' + b'a picture').decode('ascii')
LISTED = ('one', 'two', 'qwen3.5:0.8b', 'blind')
WEATHER = {'type': 'function', 'function': {
    'name': 'get_weather', 'description': 'The weather in a city.',
    'parameters': {'type': 'object', 'properties': {'city': {'type': 'string'}}, 'required': ['city']}}}
TIME = {'type': 'function', 'function': {'name': 'get_time', 'parameters': {'type': 'object', 'properties': {}}}}
CANCELLED = 'Tool result not provided: tool round cancelled by user.'
KNOWLEDGE = dict(DEFAULT_RAG, enabled=True, config_id='config', host='http://127.0.0.1:9', model='embed',
                 collection_ids=['source'])


def piece(content='', thinking='', logprobs=None, calls=None):
    message = {'content': content, 'thinking': thinking}
    if calls:
        message['tool_calls'] = calls
    chunk = dict(message=message, done=False)
    if logprobs:
        chunk['logprobs'] = logprobs
    return chunk


def done(prompt=None, output=None):
    counts = {key: value for key, value in (('prompt_eval_count', prompt), ('eval_count', output)) if value is not None}
    return dict(message={'content': ''}, done=True, done_reason='stop', **counts)


def call(name='get_weather', **arguments):
    return {'function': {'name': name, 'arguments': arguments or {'city': 'Leeds'}}}


# A reply of reasoning alone cut off at its length, as a stored run's second turn was (WP-241): the model wrote its
# calls as its own markers in its reasoning, made up here, and ran to the output cap. Nothing of them is ever run.
REPLAYED = ("Good, I've created the script. Now let me make it executable and test it.\n\n"
            + "<tool_call>\n<function=shell>\n<parameter=command>\nchmod +x check.sh && git status --short\n"
              "</parameter>\n</function>\n</tool_call>\n\nWait, let me check git first.\n" * 3)
# The words a person reads of it, with the cap the request named and with none (`chat_run.cut_reasoning_words`).
CUT_WORDS = ('The reply was cut off at its length limit of {0} tokens while the model was still reasoning, so it gave '
             'no answer. Raise Maximum output tokens, or turn thinking off.')
HOST_CUT_WORDS = ('The host cut the reply off at its length limit while the model was still reasoning, so it gave no '
                  'answer. Turn thinking off, or use a model with more room for a reply.')
AS_TEXT = ' The model wrote its tool calls as text in its reasoning, which Tureen does not run.'


def cut_reply(thinking=REPLAYED, output=4096):
    """A reply of reasoning alone its host cut off at its length: its chunks."""
    return [piece('', thinking), dict(done(10, output), done_reason='length')]


def answering(*chunks):
    return lambda kwargs: iter(chunks)


def broken(*before, message='The model stopped answering.'):
    """A host that yields `before` and breaks off."""
    def chat(kwargs):
        yield from before
        raise ProviderError(message)
    return chat


# A refusal in the provider's words, with a category and without (WP-245).
DECLINED, DECLINED_PLAIN = 'The model declined to answer (category: cyber).', 'The model declined to answer.'
# A part a reply carried as it streamed, which a reply that is declined never keeps.
CARRIED = {'value': 'opaque-block', 'type': 'thinking'}


def declined(*before, message=DECLINED):
    """A host that yields `before` and whose model then declines (WP-245): the provider's `Declined`."""
    def chat(kwargs):
        yield from before
        raise Declined(message, kind='answer')
    return chat


def carrying(content='', thinking=''):
    """A piece of a reply that carries a part for its provider."""
    chunk = piece(content, thinking)
    chunk['message']['carried'] = [dict(CARRIED)]
    return chunk


def spoken(events) -> list:
    """Each thing's whole text in a stream, in the order each began: the pieces are batched as they come, so
    how the text is cut is not the walk's."""
    texts: dict = {}
    for event in events:
        if event['type'] in ev.PASSING:
            key = (PIECES[event['type']], key_of(event))
            texts[key] = texts.get(key, '') + event['delta']
    return list(texts.values())


def comparable(events):
    """A stream's stored events with their ids by order of appearance (the calls a stretch leaves pending by
    their place), and every event's metadata set aside."""
    calls, made = [], []
    for event in events:
        if event['type'] in ev.PASSING:
            continue
        event = {key: value for key, value in event.items() if key != 'metadata'}
        if event['type'] == ev.TOOL_CALL_START:
            calls.append(event['toolCallId'])
        pending = (event.get('outcome') or {}).get('pendingToolCallIds')
        if pending:
            event['outcome'] = dict(event['outcome'], pendingToolCallIds=[calls.index(one) for one in pending])
        made.append(event)
    return normal(made)


class ChatCase(test_engine.EngineCase):
    """A runtime with the application's chat kind and the scripted kinds under every other name, its hosts'
    model lists answered, and their chat replaced: each call takes the next of `script`, a function of the
    call's keywords yielding its chunks, or answers `answer N`. Asked as a terminal's
    runs are (`tool_kit.asks`)."""
    leave_out = ('chat',)

    def setUp(self):
        self.script = []
        self.calls, self.hosts = [], []
        patcher = provider_patch('chat', side_effect=self.answer)
        self.chat = patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()
        asks(self.db.settings)
        self.addCleanup(lambda: until(lambda: self.context.services.models.active == {},
                                      message=f'Models still held: {self.context.services.models.active}'))

    def answer(self, host=None, **kwargs):
        self.hosts.append(getattr(host, 'url', None))
        self.calls.append(json.loads(json.dumps({key: value for key, value in kwargs.items() if key != 'cancellable'})))
        self.calls[-1]['cancellable'] = kwargs['cancellable']
        if self.script:
            return self.script.pop(0)(kwargs)
        return iter([piece(f'answer {len(self.calls)}'), done()])

    def open(self):
        runtime = Runtime(self.folder, kinds=[*self.kinds.values(), *APP_KINDS]).start()
        self.addCleanup(runtime.stop)
        self.engine = runtime.engine
        self.context = runtime.context
        self.storage = self.context.storage
        self.db = self.storage.db
        for host_id, name in test_engine.HOSTS:
            if self.db.hosts.get_host(host_id) is None:
                self.db.hosts.add_host(host_id, name, 'http://127.0.0.1:9', False)
        catalog = patch.object(self.context.services.catalog, 'models',
                               side_effect=lambda connection, cancel=None, refresh=False: [
                                   (name, {'capabilities': ['completion']} if name == 'blind' else
                                    {'capabilities': ['completion', 'vision', 'thinking', 'tools']}) for name in LISTED])
        catalog.start()
        self.addCleanup(catalog.stop)
        return runtime

    def settings(self, model='one', view=None, **wire):
        return RequestSettings(target=ModelTarget('a41d', None, model), wire=WireOptions(**wire),
                               view=view or ViewState())

    def send(self, prompt='Why is the sky blue?', context_id=None, settings=None, images=(), **kwargs):
        attached = store_reads.attach(self.storage, list(images), context_id).result() if images else []
        return self.engine.send(send_params(settings or self.settings(), prompt, attached, context_id, **kwargs))

    def made(self, *args, **kwargs):
        task = self.send(*args, **kwargs)
        return self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)

    def tree(self, task_id):
        reader, = SessionReader.fold([self.db.runs.get_run(task_id) | {'events': self.db.runs.read_events(task_id)}])
        return reader.tree()

    def stored_of(self, task_id, kind):
        return [event for _s, event in self.stored(task_id) if event['type'] == kind]

    def results(self, task, *texts):
        """Answer a waiting run's pending calls, in their order, with `texts`."""
        pending = self.stored(task['id'])[-1][1]['outcome']['pendingToolCallIds']
        return self.engine.send(tool_results_params(task['id'], list(zip(pending, texts)),
                                                    self.task(task['id'])['generation']))

    def given(self, index=-1):
        return self.calls[index]['messages']

    def messages(self, task_id):
        return [item['fields'] for item in rd.find_all(self.tree(task_id), rd.MESSAGE)]


class RequestTests(ChatCase):
    """The request a tab or a call makes, and what refuses one."""

    def test_the_record_round_trips_and_tools_go_back_as_they_were_pasted(self):
        knowledge = {'enabled': True, 'config_id': 'c', 'collection_ids': ['s']}
        settings = self.settings(system='Be brief.', thinking='high', options={'temperature': 0.2},
                                 format={'type': 'object'}, tools=[WEATHER, TIME], keep_alive='5m', logprobs=True,
                                 top_logprobs=3, view=ViewState(knowledge=knowledge, query_override='sky'))
        record = request_record(settings, supersedes=['a', 'b'])
        self.assertEqual(json.loads(json.dumps(record)), record)
        self.assertEqual(record['target'], rec.target('a41d', 'one'))
        self.assertEqual(record['knowledge'], dict(knowledge, query='sky'))
        self.assertEqual(record['supersedes'], ['a', 'b'])
        # AG-UI's form in the record; a tool with no description keeps the definition it was pasted as.
        self.assertEqual(record['tools'][0], ev.tool('get_weather', 'The weather in a city.',
                                                     WEATHER['function']['parameters']))
        self.assertEqual(record['tools'][1]['description'], '')
        self.assertEqual([openai_tool(tool) for tool in record['tools']], [WEATHER, TIME])
        back = settings_from_record(record)
        self.assertEqual(back.wire, WireOptions(options={'temperature': 0.2}, system='Be brief.', thinking='high',
                                                format={'type': 'object'}, keep_alive='5m', tools=[WEATHER, TIME],
                                                logprobs=True, top_logprobs=3))
        self.assertEqual((back.view.knowledge, back.view.query_override), (knowledge, 'sky'))
        self.assertEqual(agui_tools([]), [])
        # Nothing but the target is needed; the logprob count goes only with logprobs.
        self.assertEqual(request_record(self.settings(top_logprobs=3)), {'kind': 'chat', 'target': rec.target('a41d', 'one')})

    def test_a_record_the_kind_refuses_makes_no_task(self):
        twice = request_record(self.settings(tools=[WEATHER]))
        twice['tools'] = twice['tools'] * 2
        for record in (twice, {'kind': 'chat'}, {'kind': 'chat', 'target': rec.target('a41d', 'one'), 'editor': []}):
            with self.subTest(record=record), self.assertRaises(InvalidParamsError):
                self.engine.send({'message': test_engine.user('Hi'), 'configuration': {'returnImmediately': True},
                                  'metadata': {rec.EXT: record}})
        self.assertEqual(self.chat.call_count, 0)

    def test_a_generate_text_call_makes_the_request_the_tab_would(self):
        handles = {'image#1': ('a1000000-0000-4000-8000-000000000003', 'image/png')}
        schema = {'type': 'object', 'properties': {'story': {'type': 'string'}}}
        made = request_from_arguments({'prompt': 'Describe it.', 'model': {'host': 'a41d', 'name': 'one'},
                                       'images': [{'ref': 'image#1'}], 'system': 'Be brief.', 'schema': schema,
                                       'temperature': 0.3, 'max_tokens': 200}, resolve=handles.__getitem__,
                                      context_id='s')
        tab = send_params(self.settings(system='Be brief.', format=schema,
                                        options={'temperature': 0.3, 'num_predict': 200}),
                          'Describe it.', [handles['image#1']], 's')
        self.assertEqual(normal(made), normal(tab))
        # A role resolved before the call comes here names the target instead.
        resolved = request_from_arguments({'role': 'writer', 'prompt': 'Hi'}, target=('b52e', 'two'))
        self.assertEqual(resolved['metadata'][rec.EXT]['target'], rec.target('b52e', 'two'))
        for arguments in ({'prompt': 'Hi'}, {'prompt': '', 'model': {'host': 'a41d', 'name': 'one'}},
                          {'prompt': 'Hi', 'model': {'host': 'a41d', 'name': 'one'}, 'thinking': True},
                          {'prompt': 'Hi', 'model': {'host': 'a41d', 'name': 'one'}, 'tools': []},
                          {'prompt': 'Hi', 'model': {'host': 'a41d', 'name': 'one'}, 'temperature': 3},
                          {'prompt': 'Hi', 'model': {'host': 'a41d', 'name': 'one'}, 'images': [{'ref': 'x'}] * 9},
                          {'prompt': 'Hi', 'model': {'host': 'a41d', 'name': 'one'}, 'images': [{'ref': 'x'}]},
                          {'prompt': 'Hi', 'model': {'host': 'a41d', 'name': 'one', 'id': 7}},
                          {'prompt': 'Hi', 'model': {'host': 'a41d'}}, {'prompt': 'Hi', 'role': 7}):
            with self.subTest(arguments=arguments), self.assertRaises(rec.InvalidRequest):
                request_from_arguments(arguments)
        # The model's shape is checked though a target is given; a handle that resolves to nothing is refused.
        for arguments, resolve in (({'prompt': 'Hi', 'model': {'host': 'a41d', 'name': 'one', 'x': 1}}, None),
                                   ({'prompt': 'Hi', 'role': 'writer', 'images': [{'ref': 'image#9'}]},
                                    handles.__getitem__)):
            with self.subTest(arguments=arguments), self.assertRaises(rec.InvalidRequest):
                request_from_arguments(arguments, target=('a41d', 'one'), resolve=resolve)
        task = self.engine.send(request_from_arguments({'prompt': 'Hi', 'model': {'host': 'a41d', 'name': 'one'}}))
        self.assertEqual(self.reach(task['id'], *rec.TERMINAL)['status']['state'], rec.COMPLETED)
        self.assertEqual(self.given(), [{'role': 'user', 'content': 'Hi'}])

    def test_the_checks_fail_the_run_in_the_tab_s_words_and_nothing_is_sent(self):
        with patch.object(self.storage, 'get_host', return_value=None):
            task = self.made()
        self.assertEqual((task['status']['state'], self.stored(task['id'])[-1][1]['message']),
                         (rec.FAILED, 'No host configured.'))
        cases = [(self.settings('gone'), (), 'Selected model is no longer available.'),
                 (self.settings('blind'), (GIF,), 'Remove draft images or select a vision model to send.')]
        for settings, images, said in cases:
            with self.subTest(said=said):
                task = self.made(settings=settings, images=images)
                self.assertEqual((task['status']['state'], self.stored(task['id'])[-1][1]['message']),
                                 (rec.FAILED, said))
                self.assertWellFormed(task['id'])
        host = self.storage.get_host('a41d')
        from src.lanes import model_key
        self.context.services.models.reserved.add(model_key(host, 'one'))
        try:
            task = self.made()
        finally:
            self.context.services.models.reserved.discard(model_key(host, 'one'))
        self.assertEqual(self.stored(task['id'])[-1][1]['message'],
                         'Wait for this model to finish unloading before sending.')
        self.assertEqual(self.chat.call_count, 0)


class TurnTests(ChatCase):
    """A turn through the engine: what it writes, what it sends, how it ends."""

    def follow(self, settings, prompt, chunks):
        """Start a turn whose host waits until a reader has joined from the start; returns (task, reader)."""
        go = threading.Event()
        def chat(kwargs):
            go.wait(WAIT)
            yield from chunks
        self.script.insert(0, chat)
        task = self.send(prompt, settings=settings)
        reader = Reader(self.engine, task['id'])
        go.set()
        self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        return task, reader

    def test_a_turn_with_thinking_is_walk_through_one(self):
        walk = walks.chat_turn()
        task, reader = self.follow(self.settings('qwen3.5:0.8b', thinking=True), 'Why is the sky blue?', [
            piece('', 'The user asks'), piece('', ' why the sky is blue.'), piece('Sunlight is'),
            piece(' scattered by'), piece(' the air.'), done(412, 96)])
        reader.wait()
        self.assertEqual(comparable([event for _s, event in reader.events()]), comparable(walk.stream()))
        self.assertEqual(spoken([event for _s, event in reader.events()]), spoken(walk.stream()))
        self.assertEqual(self.stored(task['id'])[-1][1]['usage'], walk.stored_events()[-1][1]['usage'])
        # What the walk's comparison sets aside: the figures of the stretch and of its reply.
        figures = self.stored(task['id'])[-1][1]['metadata'][ev.TUREEN]
        self.assertEqual(figures['doneReason'], 'stop')
        self.assertTrue(0 <= figures['firstTokenSeconds'] <= figures['elapsedSeconds'])
        reply_end = self.stored_of(task['id'], ev.TEXT_MESSAGE_END)[0]['metadata'][ev.TUREEN]
        self.assertTrue(0 <= reply_end['firstTokenSeconds'] <= reply_end['elapsedSeconds'])
        self.assertEqual(reply_end['contextEstimate'], estimate_context(self.given(), self.settings(thinking=True).wire))
        self.assertEqual(self.stored_of(task['id'], ev.TEXT_MESSAGE_START)[-1].get('metadata'), None)
        self.assertEqual([state for _g, state in walk.states],
                         [(item.get('statusUpdate') or item['task'])['status']['state'] for item in self.changes(task['id'])
                          if 'statusUpdate' in item or 'task' in item])
        artifact, = [item['artifactUpdate']['artifact'] for item in self.changes(task['id']) if 'artifactUpdate' in item]
        self.assertEqual((artifact['name'], artifact['parts']), ('text#1', [rec.text_part('Sunlight is scattered by the air.')]))
        ended = self.stored_of(task['id'], ev.TEXT_MESSAGE_END)[0]['metadata'][ev.TUREEN]
        self.assertEqual((ended['status'], ended['metrics'], ended['doneReason']),
                         ('complete', {'prompt_eval_count': 412, 'eval_count': 96, 'done_reason': 'stop'}, 'stop'))
        self.assertEqual(self.given(), [{'role': 'user', 'content': 'Why is the sky blue?'}])
        self.assertEqual(self.calls[-1]['thinking'], True)
        self.assertEqual(self.db.runs.get_session(task['contextId'])['title'], 'Why is the sky blue?')
        self.assertWellFormed(task['id'])

    def test_a_tool_call_the_user_answers_is_walk_through_two(self):
        walk = walks.answered_tool_call()
        settings = self.settings('qwen3.5:0.8b', tools=[WEATHER])
        self.script.append(lambda kwargs: iter([piece('It is 14°C in Leeds,'), piece(' with rain.'), done()]))
        task, reader = self.follow(settings, 'What is the weather in Leeds?', [
            piece('Let me look that up.'), piece(calls=[call()]), done()])
        self.assertEqual(self.task(task['id'])['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual(self.calls[0]['tools'], [WEATHER])
        self.results(task, '14°C, rain')
        self.reach(task['id'], rec.COMPLETED)
        reader.wait()
        self.assertEqual(comparable([event for _s, event in reader.events()]), comparable(walk.stream()))
        self.assertEqual(spoken([event for _s, event in reader.events()]), spoken(walk.stream()))
        start = self.stored_of(task['id'], ev.TOOL_CALL_START)[0]['metadata'][ev.TUREEN]
        self.assertEqual((start['call'], start['check']['status']), (call(), 'valid'))
        # The model is sent its reply with the call as it made it, and the result under the tool's name.
        self.assertEqual(self.given(), [
            {'role': 'user', 'content': 'What is the weather in Leeds?'},
            {'role': 'assistant', 'content': 'Let me look that up.', 'tool_calls': [call()]},
            {'role': 'tool', 'content': '14°C, rain', 'tool_name': 'get_weather'}])
        self.assertEqual(self.calls[1]['tools'], [WEATHER])
        self.assertWellFormed(task['id'])

    def test_the_second_and_third_turns_send_the_session_as_the_chat_sent_it(self):
        settings = self.settings(system='Be brief.', thinking=True)
        self.script += [answering(piece('', 'Hmm.'), piece('Blue.'), done()),
                        answering(piece('A picture.'), done()),
                        broken(piece('Half')),
                        broken(piece('', 'Only thinking'))]
        first = self.made('Why is the sky blue?', settings=settings)
        session = first['contextId']
        self.made('Look', session, settings, images=[GIF])
        failed = self.made('Break off', session, settings)
        self.assertEqual(failed['status']['state'], rec.FAILED)
        self.made('Break again', session, settings)
        self.made('And now?', session, settings)
        self.assertEqual(self.given(), [
            {'role': 'system', 'content': 'Be brief.'},
            {'role': 'user', 'content': 'Why is the sky blue?'},
            {'role': 'assistant', 'content': 'Blue.', 'thinking': 'Hmm.'},
            {'role': 'user', 'content': 'Look', 'images': [GIF]},
            {'role': 'assistant', 'content': 'A picture.'},
            {'role': 'user', 'content': 'Break off'},
            {'role': 'assistant', 'content': 'Half'},  # what a failed reply said is sent, as before
            {'role': 'user', 'content': 'Break again'},  # a reply with nothing said is left out
            {'role': 'user', 'content': 'And now?'}])
        # A model known not to see images is sent none of the history's.
        self.made('Plain', session, self.settings('blind', system='Be brief.'))
        self.assertNotIn('images', json.dumps(self.given()))
        self.assertEqual(self.db.runs.get_session(session)['title'], 'Why is the sky blue?')

    def test_a_stop_mid_stream_keeps_the_text_and_the_next_turn_sends_it(self):
        entered = threading.Event()
        self.script.append(waiting(entered, [piece('', 'Thinking'), piece('Half an answer')]))
        task = self.send()
        self.assertTrue(entered.wait(WAIT))
        until(lambda: self.calls and self.context.services.models.active != {})
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        self.assertTrue(self.calls[0]['cancellable'].is_cancelled())
        self.assertEqual([m['text'] for m in self.messages(task['id'])], ['Why is the sky blue?', 'Half an answer'])
        self.assertWellFormed(task['id'])
        self.made('Go on', task['contextId'])
        self.assertEqual(self.given()[1:], [{'role': 'assistant', 'content': 'Half an answer', 'thinking': 'Thinking'},
                                            {'role': 'user', 'content': 'Go on'}])

    def test_a_failure_ends_the_reply_saying_why_and_fails_the_run(self):
        self.script.append(broken(piece('Part'), message='No such model.'))
        task = self.made()
        closing = self.stored(task['id'])[-1][1]
        self.assertEqual((task['status']['state'], closing['type'], closing['message']),
                         (rec.FAILED, ev.RUN_ERROR, 'No such model.'))
        ended = self.stored_of(task['id'], ev.TEXT_MESSAGE_END)[0]['metadata'][ev.TUREEN]
        self.assertEqual((ended['status'], ended['error']), ('failed', 'No such model.'))
        self.script.append(answering(piece('Cut')))
        task = self.made()
        self.assertEqual(self.stored(task['id'])[-1][1]['message'], 'Response ended before completion.')
        self.assertWellFormed(task['id'])

    def test_a_stop_while_the_last_chunk_is_written_keeps_the_reply_whole_and_what_it_cost(self):
        original = chat_run._Reply.end
        stops = []
        def end(reply, status, **figures):
            stop = threading.Thread(target=self.engine.cancel_task, args=({'id': reply.context.task_id},))
            stops.append(stop)
            stop.start()
            until(lambda: reply.context.stopping, message='The stop was not asked')
            original(reply, status, **figures)
        self.script.append(answering(piece('All of'), piece(' it.'), done(7, 3)))
        with patch.object(chat_run._Reply, 'end', end):
            task = self.made()
        for stop in stops:
            stop.join(WAIT)
        self.assertEqual(task['status']['state'], rec.CANCELED)
        closing = self.stored(task['id'])[-1][1]
        self.assertEqual((closing['outcome'], closing['usage']), (ev.cancelled(), [ev.token_usage('ollama', 'one', 7, 3)]))
        self.assertEqual(self.stored_of(task['id'], ev.TEXT_MESSAGE_END)[0]['metadata'][ev.TUREEN]['status'], 'complete')
        self.assertEqual(self.messages(task['id'])[-1]['text'], 'All of it.')
        self.assertWellFormed(task['id'])

    def test_the_model_is_busy_only_while_its_request_runs(self):
        busy, entered = [], threading.Event()
        host = self.storage.get_host('a41d')
        models = self.context.services.models
        def chat(kwargs):
            busy.append(models.busy(host, 'one'))
            yield piece(calls=[call()])
            yield done()
        self.script.append(chat)
        task = self.made(settings=self.settings(tools=[WEATHER]))
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        until(lambda: models.active == {}, message='The model is held while the run waits')
        self.assertFalse(models.busy(host, 'one'))
        self.script.append(waiting(entered))
        self.results(task, 'Sunny')
        self.assertTrue(entered.wait(WAIT))
        self.assertTrue(models.busy(host, 'one'))
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        until(lambda: models.active == {})
        self.assertEqual(busy, [True])

    def test_a_reader_joining_mid_stream_sees_what_a_replay_does_with_the_log_probabilities(self):
        said, go = threading.Event(), threading.Event()
        first, second = [{'token': 'Sun', 'logprob': -0.1}], [{'token': 'set', 'logprob': -0.2}]
        def chat(kwargs):
            yield piece('', 'Hmm. ')
            yield piece('Sun', logprobs=first)
            said.set()
            go.wait(WAIT)
            yield piece('set', logprobs=second)
            yield done(2, 2)
        self.script.append(chat)
        task = self.send(settings=self.settings(logprobs=True, top_logprobs=1))
        self.assertTrue(said.wait(WAIT))
        follower = Follower(self.engine, task['id']).start()
        until(lambda: [m.get('text') for m in (item['fields'] for item in rd.find_all(follower.reader.tree(), rd.MESSAGE))]
              == ['Why is the sky blue?', 'Sun'], message='The reader did not see the text so far')
        go.set()
        self.reach(task['id'], *rec.TERMINAL)
        self.assertEqual(follower.wait(WAIT), Follower.FINISHED)
        self.assertEqual(follower.reader.tree(), self.tree(task['id']))
        reply = self.messages(task['id'])[-1]
        self.assertEqual((reply['text'], reply['logprobs'], reply['metadata'][ev.TUREEN]['logprobs']),
                         ('Sunset', first + second, first + second))
        self.assertEqual((self.calls[0]['logprobs'], self.calls[0]['top_logprobs']), (True, 1))


def waiting(entered=None, before=()):
    """A chat that yields `before`, says it has, and waits to be stopped."""
    def chat(kwargs):
        yield from before
        if entered is not None:
            entered.set()
        until(kwargs['cancellable'].is_cancelled, message='The request was never stopped')
        raise RequestCancelled()
    return chat


class PlaygroundTests(ChatCase):
    """The tool playground: calls left to the user, answered, stopped, refused."""

    def asked(self, *calls_, tools=(WEATHER,), usage=(None, None)):
        self.script.append(answering(piece('Looking.'), piece(calls=list(calls_)), done(*usage)))
        return self.made('Weather?', settings=self.settings(tools=list(tools)))

    def test_a_stop_while_waiting_cancels_the_round_and_the_next_turn_says_so(self):
        task = self.asked(call())
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        self.assertEqual(self.stored_of(task['id'], ev.TOOL_CALL_RESULT)[0]['content'], 'Stopped')
        self.assertWellFormed(task['id'])
        self.made('Never mind', task['contextId'], self.settings(tools=[WEATHER]))
        self.assertEqual(self.given(), [
            {'role': 'user', 'content': 'Weather?'},
            {'role': 'assistant', 'content': 'Looking.', 'tool_calls': [call()]},
            {'role': 'tool', 'content': CANCELLED, 'tool_name': 'get_weather'},
            {'role': 'user', 'content': 'Never mind'}])

    def test_a_malformed_call_ends_the_turn_with_nothing_to_answer_and_is_never_sent_again(self):
        task = self.asked(call(), {'function': {'name': 'get_weather', 'arguments': 'not an object'}})
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.stored_of(task['id'], ev.TOOL_CALL_START), [])
        round_ = self.stored_of(task['id'], ev.TEXT_MESSAGE_END)[0]['metadata'][ev.TUREEN]['toolRound']
        self.assertEqual((round_['state'], [check['status'] for check in round_['validation']]),
                         ('invalid', ['valid', 'malformed']))
        self.made('Again', task['contextId'], self.settings(tools=[WEATHER]))
        self.assertEqual(self.given()[1], {'role': 'assistant', 'content': 'Looking.'})

    def test_an_unknown_function_and_bad_arguments_may_still_be_answered(self):
        task = self.asked(call('get_time'), call(city=3), tools=(WEATHER,))
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        checks = [start['metadata'][ev.TUREEN]['check']['status'] for start in self.stored_of(task['id'], ev.TOOL_CALL_START)]
        self.assertEqual(checks, ['unknown', 'mismatch'])
        with self.assertRaises(InvalidParamsError):  # every call is answered at once
            pending = self.stored(task['id'])[-1][1]['outcome']['pendingToolCallIds']
            self.engine.send(tool_results_params(task['id'], [(pending[0], 'noon')], self.task(task['id'])['generation']))
        self.assertEqual(self.state(task['id']), rec.INPUT_REQUIRED)
        self.results(task, 'noon', 'mild')
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual([m['content'] for m in self.given() if m['role'] == 'tool'], ['noon', 'mild'])

    def test_a_second_round_is_left_to_the_user_too_and_each_stretch_says_what_it_used(self):
        task = self.asked(call(), usage=(10, 5))
        self.script.append(answering(piece(calls=[call(city='York')]), done(20, 7)))
        self.results(task, 'Rain')
        self.reach(task['id'], rec.INPUT_REQUIRED)
        until(lambda: len(self.stored_of(task['id'], ev.RUN_FINISHED)) == 2)
        self.results(task, 'Sun')
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(self.given(), [
            {'role': 'user', 'content': 'Weather?'},
            {'role': 'assistant', 'content': 'Looking.', 'tool_calls': [call()]},
            {'role': 'tool', 'content': 'Rain', 'tool_name': 'get_weather'},
            {'role': 'assistant', 'content': '', 'tool_calls': [call(city='York')]},
            {'role': 'tool', 'content': 'Sun', 'tool_name': 'get_weather'}])
        one, two = ev.token_usage('ollama', 'one', 10, 5), ev.token_usage('ollama', 'one', 20, 7)
        self.assertEqual([event.get('usage') for event in self.stored_of(task['id'], ev.RUN_FINISHED)],
                         [[one], [two], None])
        self.assertEqual(self.tree(task['id'])['fields']['usage'], ev.add_usage([one], [two]))
        self.assertWellFormed(task['id'])

    def test_a_host_s_own_call_id_goes_back_with_its_result(self):
        task = self.asked(dict(call(), id='call_7'))
        self.results(task, 'Fog')
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(self.given()[2], {'role': 'tool', 'content': 'Fog', 'tool_name': 'get_weather',
                                           'tool_call_id': 'call_7'})

    def test_a_run_waiting_when_the_daemon_restarts_is_answered_after(self):
        task = self.asked(call())
        self.restart()
        self.assertEqual(self.state(task['id']), rec.INPUT_REQUIRED)
        self.results(task, 'Hail')
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(self.given()[-1], {'role': 'tool', 'content': 'Hail', 'tool_name': 'get_weather'})
        self.assertWellFormed(task['id'])


class SessionTests(ChatCase):
    """What a session holds: sources, rows, a regenerate and an edit."""

    def test_sources_are_searched_once_and_sent_again_with_the_results(self):
        found = dict(query='Weather?', hits=[dict(title='Reference', text='A shared passage.', id='passage')])
        knowledge = KNOWLEDGE
        self.script.append(answering(piece(calls=[call()]), done()))
        with patch.object(self.context.knowledge, 'retrieve', return_value=found) as retrieve, \
                patch.object(self.context.knowledge, 'hit_images', return_value=[GIF]):
            task = self.made('Weather?', settings=self.settings(system='Be brief.', tools=[WEATHER],
                                                                view=ViewState(knowledge=knowledge)))
            sent = self.given()
            self.results(task, 'Rain')
            self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(retrieve.call_count, 1)
        self.assertEqual(retrieve.call_args.args[:2], (knowledge, 'Weather?'))
        self.assertTrue(sent[0]['content'].startswith('Be brief.\n\n' + SOURCE_INSTRUCTIONS))
        self.assertIn('A shared passage.', sent[1]['content'])
        self.assertEqual(sent[1]['images'], [GIF])  # the model sees images: the hits' go with the passages
        self.assertEqual(self.given()[:2], sent)
        start, = [s for s in self.stored_of(task['id'], ev.TOOL_CALL_START) if s['toolCallName'] == 'search_collection']
        self.assertEqual(start['metadata'][ev.TUREEN]['origin'], 'engine')
        self.assertEqual(chat_run.retrieval_of(self.tree(task['id'])), found)
        # A later turn sends the earlier one as it was asked, with no passages, and the engine's call not at all.
        self.made('And tomorrow?', task['contextId'])
        self.assertEqual(self.given()[0], {'role': 'user', 'content': 'Weather?'})
        self.assertNotIn('search_collection', json.dumps(self.given()))

    def test_the_hits_images_go_only_to_a_model_that_sees_images(self):
        found = dict(query='Look?', hits=[dict(title='Reference', text='A shared passage.', id='passage')])
        for capabilities, sent_images in ((['completion', 'vision'], [GIF]), (['completion'], None), (None, None)):
            with self.subTest(capabilities=capabilities):
                details = None if capabilities is None else {'capabilities': capabilities}
                self.script.append(answering(piece('Seen.'), done()))
                with patch.object(self.context.knowledge, 'retrieve', return_value=found), \
                        patch.object(self.context.knowledge, 'hit_images', return_value=[GIF]) as hits, \
                        patch.object(self.context.services.catalog, 'models', return_value=[('one', details)]), \
                        patch.object(self.context.services.catalog, 'details', return_value=details):
                    task = self.made('Look?', settings=self.settings(view=ViewState(knowledge=KNOWLEDGE)))
                    self.reach(task['id'], rec.COMPLETED)
                self.assertEqual(self.given()[-1].get('images'), sent_images)
                self.assertEqual(hits.called, sent_images is not None)

    def test_a_regenerate_and_an_edit_take_the_place_of_what_they_replace(self):
        self.script += [answering(piece('A1'), done()), answering(piece('A2'), done()), answering(piece('A2 again'), done()),
                        answering(piece('A1 edited'), done())]
        first = self.made('Q1', images=[GIF])
        session = first['contextId']
        second = self.made('Q2', session)
        task = self.engine.send(regenerate_params(self.settings(), [self.tree(second['id'])], session))
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(self.given(), [{'role': 'user', 'content': 'Q1', 'images': [GIF]},
                                        {'role': 'assistant', 'content': 'A1'}, {'role': 'user', 'content': 'Q2'}])
        self.assertEqual([(m['role'], m['content']) for m in self.db.runs.context_messages(session)],
                         [('user', 'Q1'), ('assistant', 'A1'), ('user', 'Q2'), ('assistant', 'A2 again')])
        prompt, attachments, _uids = turn_of(self.tree(first['id']))
        edited = self.engine.send(edit_params(self.settings(), [self.tree(first['id']), self.tree(task['id'])],
                                              'Q1 edited', attachments, session))
        self.reach(edited['id'], rec.COMPLETED)
        self.assertEqual(self.given(), [{'role': 'user', 'content': 'Q1 edited', 'images': [GIF]}])
        self.assertEqual([(m['role'], m['content']) for m in self.db.runs.context_messages(session)],
                         [('user', 'Q1 edited'), ('assistant', 'A1 edited')])
        self.assertEqual(prompt, 'Q1')

    def test_what_supersedes_names_of_the_session_must_be_a_whole_tail_of_its_current_turns(self):
        # Three turns, the second with a call of the playground's answered: a turn of several messages.
        self.script += [answering(piece('A1'), done()), answering(piece(calls=[call()]), done()),
                        answering(piece('A2'), done()), answering(piece('A3'), done())]
        first = self.made('Q1')
        session = first['contextId']
        second = self.made('Q2', session, self.settings(tools=[WEATHER]))
        self.results(second, 'Rain')
        self.reach(second['id'], rec.COMPLETED)
        third = self.made('Q3', session)
        u1, u2, u3 = (turn_of(self.tree(task['id']))[2] for task in (first, second, third))
        self.assertEqual(len(u2), 4)  # the question, the reply that called, the result, the answer
        # The view's ids of a turn (`turn_of`) are the store's current messages of its run (`current_turns`).
        stored = dict(self.db.runs.current_turns(session))
        self.assertEqual(set(u2), stored[second['id']])
        self.assertEqual(len(stored), 3)
        current = [(m['role'], m['content']) for m in self.db.runs.context_messages(session)]
        other = self.made('Elsewhere')  # another session's messages: no message of this one
        u_other = turn_of(self.tree(other['id']))[2]
        runs = len(self.db.runs.list_runs(session_id=session)[0])
        for named in (u2,                 # the middle turn alone
                      u3[:1],             # part of the last turn: its question
                      u2[1:] + u3,        # part of a turn, then the rest
                      u1 + u2,            # the last turn skipped
                      u1 + u3,            # one between left out
                      u3 + u_other[:1] + u1 + ['missing']):
            with self.subTest(named=named):
                with self.assertRaises(InvalidParamsError) as refused:
                    self.send('Again', session, supersedes=named)
                self.assertIn('A turn can be replaced only together with every turn after it', str(refused.exception))
                self.assertEqual(refused.exception.data, {'path': ['metadata', rec.EXT, 'supersedes']})
                # Nothing stored: no run, and the turns as they were.
                self.assertEqual(len(self.db.runs.list_runs(session_id=session)[0]), runs)
                self.assertEqual([(m['role'], m['content']) for m in self.db.runs.context_messages(session)],
                                 current)
        # Ids of no message of the session's current turns are skipped, as before: another session's, one unknown.
        task = self.made('Q4', session, supersedes=u_other + ['missing'])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        u4 = turn_of(self.tree(task['id']))[2]
        # A whole tail passes, ids of nothing among it: the second turn and every one after it.
        task = self.made('Q2 again', session, supersedes=['missing'] + u2 + u3 + u_other + u4)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual([(m['role'], m['content']) for m in self.db.runs.context_messages(session)],
                         [('user', 'Q1'), ('assistant', 'A1'), ('user', 'Q2 again'),
                          ('assistant', f'answer {len(self.calls)}')])
        # Ids already replaced are no message of the current turns either: named with the last turn, it passes.
        last = turn_of(self.tree(task['id']))[2]
        task = self.made('Q2 once more', session, supersedes=u3 + last)
        self.assertEqual(task['status']['state'], rec.COMPLETED)

    def test_the_derived_rows_and_search_hold_each_turn(self):
        self.script += [answering(piece('A cornflower, also called bachelor button.'), done(9, 3)),
                        answering(piece(calls=[call()]), done())]
        first = self.made('Name a blue flower\nfor the garden')
        session = first['contextId']
        waited = self.made('Weather?', session, self.settings(tools=[WEATHER]))
        self.results(waited, 'Rain')
        self.reach(waited['id'], rec.COMPLETED)
        rows = self.db.runs.context_messages(session)
        self.assertEqual([(m['role'], m['content'], m['run_id']) for m in rows],
                         [('user', 'Name a blue flower\nfor the garden', first['id']),
                          ('assistant', 'A cornflower, also called bachelor button.', first['id']),
                          ('user', 'Weather?', waited['id']), ('assistant', '', waited['id']),
                          ('tool', 'Rain', waited['id']), ('assistant', 'answer 3', waited['id'])])
        self.assertEqual(rows[3]['tool_calls'][0]['function'], {'name': 'get_weather', 'arguments': '{"city": "Leeds"}'})
        self.assertEqual(rows[4]['tool_call_id'], rows[3]['tool_calls'][0]['id'])
        with self.db.connections.connection() as conn:
            found = [row[0] for row in conn.execute('SELECT message_uid FROM message_search WHERE message_search MATCH ?',
                                                    ('bachelor',))]
        self.assertEqual(found, [rows[1]['uid']])
        self.assertEqual(self.db.runs.get_session(session)['title'], 'Name a blue flower...')


FOUND = dict(query='Weather today?', hits=[dict(title='Reference', text='A shared passage.', id='passage')])
SCHEMA = {'type': 'object', 'properties': {'story': {'type': 'string'}}, 'required': ['story']}


class ParityTests(ChatCase):
    """One conversation through the kind: every turn sends its host what today's chat (ChatController,
    ChatStrategy, api_messages, with the provider's fake) sent it, as captured from that path before WP-35
    removed it and kept in `fixtures/chat_parity.json`."""

    def setUp(self):
        super().setUp()
        self.session = None
        self.expected = json.loads((ROOT / 'tests' / 'fixtures' / 'chat_parity.json').read_text())

    def composer(self, turn):
        request = dict(format=turn.get('format'), tools=turn.get('tools'), keep_alive=turn.get('keep_alive'))
        if turn.get('format') is not None:
            request.update(output_mode='json', schema_text=json.dumps(turn['format']))
        return ComposerInput(prompt=turn['prompt'], images=tuple(turn.get('images', ())),
                             host=self.storage.get_all_hosts()[0], model=turn.get('model', 'one'),
                             thinking=turn.get('thinking'), options=dict(turn.get('options', {})), request=request,
                             system=turn.get('system'), knowledge=dict(turn.get('knowledge', DEFAULT_RAG)),
                             logprobs=turn.get('logprobs', False), top_logprobs=turn.get('top_logprobs'),
                             image_support=turn.get('model') != 'blind')

    @staticmethod
    def rounds(turn):
        """The turn's tool rounds, each `results` [(index, text)] and how it ends: `cancel` (Cancel, given what
        was saved), `stop` (a stop while the run waits; today the round's Cancel with nothing saved), or else
        the continuation."""
        if 'results' in turn:
            return [dict(results=turn['results'], cancel=turn.get('cancel', False))]
        return turn.get('rounds', [])

    def kind(self, turn):
        """The turn as runs of the kind; returns the payloads it sent."""
        start = len(self.calls)
        self.script[:] = [*turn['script']]
        sent = self.composer(turn).settings()
        # Sent to the host today's chat was given.
        host = self.storage.get_all_hosts()[0]
        settings = RequestSettings(target=ModelTarget(host['id'], None, turn.get('model', 'one')), wire=sent.wire,
                                   view=sent.view)
        task = self.send(turn['prompt'], self.session, settings, turn.get('images', ()))
        self.session = task['contextId']
        entered = turn.get('entered')
        if entered is not None:
            self.assertTrue(entered.wait(WAIT))
            entered.clear()
            self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        for round_ in self.rounds(turn):
            self.assertEqual(self.state(task['id']), rec.INPUT_REQUIRED)
            until(lambda: self.stored(task['id'])[-1][1]['type'] == ev.RUN_FINISHED)
            if round_.get('stop'):
                self.engine.cancel_task({'id': task['id']})
                self.reach(task['id'], rec.CANCELED)
                continue
            pending = self.stored(task['id'])[-1][1]['outcome']['pendingToolCallIds']
            given = dict(round_['results'])
            results = [(call_id, given[index]) for index, call_id in enumerate(pending) if index in given]
            rest = [call_id for index, call_id in enumerate(pending) if index not in given] if round_.get('cancel') else ()
            closings = len(self.stored_of(task['id'], ev.RUN_FINISHED))
            self.engine.send(tool_results_params(task['id'], results, self.task(task['id'])['generation'],
                                                 cancel_rest=rest))
            until(lambda: len(self.stored_of(task['id'], ev.RUN_FINISHED) + self.stored_of(task['id'], ev.RUN_ERROR))
                  > closings, message='The stretch the results opened did not end')
            self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertIn(self.state(task['id']), rec.TERMINAL)
        self.last = task
        return self.payloads(start)

    def payloads(self, start):
        return [{key: value for key, value in made.items() if key != 'cancellable'} for made in self.calls[start:]]

    def test_every_turn_sends_what_today_s_chat_sends(self):
        entered = threading.Event()
        turns = [
            dict(name='text', prompt='Why is the sky blue?', thinking=True, system='Be brief.',
                 script=[answering(piece('', 'Hmm.'), piece('Blue.'), done(5, 2))]),
            dict(name='image', prompt='Look', images=[GIF], script=[answering(piece('A picture.'), done())]),
            dict(name='stopped', prompt='Go on', entered=entered, script=[waiting(entered, [piece('Half')])]),
            dict(name='failed', prompt='Break off', script=[broken(piece('Part'))]),
            dict(name='tool round', prompt='Weather?', tools=[WEATHER], thinking=True, results=[(0, 'Rain')],
                 script=[answering(piece('', 'Let me look.'), piece('Looking.', calls=[call()]), done()),
                         answering(piece('Wet.'), done())]),
            dict(name='round cancelled', prompt='Two cities?', tools=[WEATHER], results=[(0, '20')], cancel=True,
                 script=[answering(piece(calls=[call(), call(city='York')]), done())]),
            dict(name='knowledge', prompt='Weather today?', knowledge=KNOWLEDGE,
                 script=[answering(piece('Rain, it says.'), done())]),
            dict(name='structured', prompt='A story', format=SCHEMA,
                 script=[answering(piece('{"story": "Once."}'), done())]),
            dict(name='options', prompt='Briefly', options={'temperature': 0.2, 'num_ctx': 4096}, keep_alive='5m',
                 script=[answering(piece('Yes.'), done())]),
            dict(name='blind', prompt='Plain', model='blind', script=[answering(piece('Fine.'), done())]),
            dict(name='host call id', prompt='Fog?', tools=[WEATHER], results=[(0, 'Fog')],
                 script=[answering(piece(calls=[dict(call(), id='call_7')]), done()),
                         answering(piece('Foggy.'), done())]),
            dict(name='two rounds', prompt='Leeds then York?', tools=[WEATHER, TIME], thinking=True,
                 rounds=[dict(results=[(0, 'Rain')]), dict(results=[(0, 'Sun'), (1, 'noon')])],
                 script=[answering(piece('', 'First Leeds.'), piece(calls=[call()]), done()),
                         answering(piece('Now York.', calls=[call(city='York'), call('get_time')]), done()),
                         answering(piece('Rain, then sun at noon.'), done())]),
            dict(name='knowledge and a round', prompt='Weather today?', knowledge=KNOWLEDGE, tools=[WEATHER],
                 system='Be brief.', results=[(0, 'Drizzle')],
                 script=[answering(piece(calls=[call()]), done()), answering(piece('Drizzle, it says.'), done())]),
            dict(name='probabilities', prompt='Sure?', logprobs=True, top_logprobs=2,
                 script=[answering(piece('Yes', logprobs=[{'token': 'Yes', 'logprob': -0.1}]), done())]),
            dict(name='stop while results wait', prompt='Weather again?', tools=[WEATHER], rounds=[dict(results=[], stop=True)],
                 script=[answering(piece('Looking.', calls=[call()]), done())]),
            dict(name='after all', prompt='Thanks', thinking=True, system='Be brief.',
                 script=[answering(piece('Welcome.'), done())]),
        ]
        self.assertEqual(sorted(turn['name'] for turn in turns), sorted(self.expected['turns']))
        with patch.object(self.context.knowledge, 'retrieve', side_effect=lambda *a: json.loads(json.dumps(FOUND))), \
                patch.object(self.context.knowledge, 'hit_images', return_value=[GIF]):
            for turn in turns:
                with self.subTest(turn=turn['name']):
                    today = self.expected['turns'][turn['name']]
                    # Each host call the turn's script answers was made today: a cancelled round sends nothing
                    # more either way, its turn did.
                    self.assertEqual(len(today), len(turn['script']))
                    self.assertEqual(self.kind(turn), today)
        # Every call went to the host today's chat sent it to.
        self.assertEqual((len(self.hosts), set(self.hosts)),
                         (sum(len(today) for today in self.expected['turns'].values()), {'http://localhost:11434'}))
        # The last turn's context, estimated as the window estimated it and saved.
        ended = self.stored_of(self.last['id'], ev.TEXT_MESSAGE_END)[-1]['metadata'][ev.TUREEN]
        # Where its context comes from was not among it (WP-324): none here, as the host has not said.
        self.assertEqual(ended['contextEstimate'], dict(self.expected['estimate'], context_source=None))
        self.assertNotIn('historyImagesOmitted', ended)


class ExportTests(ChatCase):
    """What export and the view read of a chat session: whether a turn's host was asked, and the messages kept."""

    def test_a_run_was_asked_unless_refused_closed_before_asking_or_cut_off_before_replying(self):
        self.assertTrue(chat_run.asked({'state': rd.FINISHED_STATE}))
        self.assertTrue(chat_run.asked({'state': rd.WORKING}))
        self.assertFalse(chat_run.asked({'state': rd.REJECTED}))
        self.assertFalse(chat_run.asked({'state': rd.FAILED, 'figures': {'asked': False}}))
        self.assertTrue(chat_run.asked({'state': rd.CANCELLED, 'figures': {'asked': True}}))
        self.assertFalse(chat_run.asked({'state': rd.FAILED, 'code': 'interrupted'}, lambda: False))
        self.assertTrue(chat_run.asked({'state': rd.FAILED, 'code': 'interrupted'}, lambda: True))

    def test_export_writes_each_asked_turn_as_the_chat_kept_it(self):
        self.script.append(answering(piece('', 'Hmm. '), piece('Blue, from scattering.'), done(5, 4)))
        first = self.made('Why is the sky blue?', settings=self.settings(system='Be brief.'), images=[GIF])
        session = first['contextId']
        refused = self.made('Again', session, settings=self.settings(model='missing'))  # never asked
        self.assertEqual(self.task(refused['id'])['status']['state'], rec.FAILED)
        self.script.append(answering(piece(calls=[call()]), done()))
        asking = self.made('Weather?', session, settings=self.settings(tools=[WEATHER]))
        self.results(asking, 'Rain')
        self.reach(asking['id'], rec.COMPLETED)
        runs, _before = self.db.runs.read_session(session)
        made = chat_run.snapshot(self.db.runs.get_session(session), runs, self.db.artifacts.read,
                                 lambda host_id: 'Named host')
        self.assertEqual((made['id'], made['kind'], made['title']), (session, 'chat', 'Why is the sky blue?'))
        roles = [(m['role'], m['content']) for m in made['messages']]
        self.assertEqual(roles[:2], [('user', 'Why is the sky blue?'), ('assistant', 'Blue, from scattering.')])
        self.assertNotIn(('user', 'Again'), roles)
        self.assertEqual(roles[2:], [('user', 'Weather?'), ('assistant', ''), ('tool', 'Rain'), ('assistant', 'answer 3')])
        user, reply = made['messages'][:2]
        self.assertEqual(user['images'], [GIF])
        self.assertEqual((reply['thinking_content'], reply['model'], reply['response_metadata']['status']),
                         ('Hmm. ', 'one', 'complete'))
        self.assertEqual(reply['response_metadata']['metrics']['eval_count'], 4)
        self.assertEqual(reply['api_details']['host_name'], 'Named host')
        self.assertEqual(made['messages'][3]['tool_calls'][0]['function']['name'], 'get_weather')
        self.assertEqual(made['messages'][4]['tool_name'], 'get_weather')
        self.assertEqual(json.loads(json.dumps(made)), made)


class RefusalTests(ChatCase):
    """A request the model declined (WP-245): the turn fails with the code `refusal` in the provider's words, what had
    come kept as it was written, nothing carried, and the model not asked again."""

    def test_a_turn_declined_before_any_output_and_mid_stream(self):
        for name, before, text, words in (
                ('before any output', (), '', DECLINED),
                ('before any output, no category', (), '', DECLINED_PLAIN),
                ('mid-stream', (carrying('', 'Hmm.'), carrying('Part of')), 'Part of', DECLINED),
                ('mid-stream, no category', (piece('Part of'),), 'Part of', DECLINED_PLAIN)):
            with self.subTest(name):
                asked = len(self.calls)
                self.script.append(declined(*before, message=words))
                task = self.made(settings=self.settings(thinking=True))
                self.assertEqual(task['status']['state'], rec.FAILED)
                self.assertEqual(len(self.calls), asked + 1)
                closing = self.stored(task['id'])[-1][1]
                self.assertEqual((closing['type'], closing['code'], closing['message']), (ev.RUN_ERROR, REFUSAL, words))
                end = self.stored_of(task['id'], ev.TEXT_MESSAGE_END)[-1]['metadata'][ev.TUREEN]
                self.assertEqual((end['status'], end['error']), ('failed', words))
                self.assertEqual(self.messages(task['id'])[-1]['text'], text)
                self.assertEqual(self.stored_of(task['id'], ev.REASONING_ENCRYPTED_VALUE), [])
                self.assertWellFormed(task['id'])
        # Any other failure has no code, as before.
        self.script.append(broken(piece('Half')))
        task = self.made()
        self.assertEqual(self.stored(task['id'])[-1][1].get('code'), None)

    def test_a_reply_another_model_answered_is_named_in_its_figures(self):
        self.script.append(answering(piece('Hello.'), dict(done(9, 4), answered_by='claude-sonnet-5')))
        task = self.made()
        end = self.stored_of(task['id'], ev.TEXT_MESSAGE_END)[-1]['metadata'][ev.TUREEN]
        self.assertEqual(end['metrics'], {'prompt_eval_count': 9, 'eval_count': 4, 'done_reason': 'stop',
                                          'answered_by': 'claude-sonnet-5'})
        self.assertEqual(task['status']['state'], rec.COMPLETED)


class FixTests(ChatCase):
    """What today's chat does that the kind keeps: a turn not asked, a failed search, a round cancelled in part,
    no steering, figures of a stop, batched pieces, the panel's state, a supersede that would reorder."""

    def closing(self, task_id):
        return self.stored(task_id)[-1][1]

    def ours(self, event):
        return (event.get('metadata') or {}).get(ev.TUREEN) or {}

    def test_a_turn_that_never_reached_its_host_is_never_sent_again(self):
        first = self.made('Asked')
        session = first['contextId']
        gone = self.made('Never asked', session, self.settings('gone'))
        self.assertEqual(self.ours(self.closing(gone['id'])), {'asked': False})
        started = threading.Event()
        def retrieve(options, query, cancel):
            started.set()
            until(cancel.is_cancelled, message='The search was never stopped')
            raise RequestCancelled()
        with patch.object(self.context.knowledge, 'retrieve', side_effect=retrieve):
            searching = self.send('Searched and stopped', session, self.settings(view=ViewState(knowledge=KNOWLEDGE)))
            self.assertTrue(started.wait(WAIT))
            self.engine.cancel_task({'id': searching['id']})
            self.reach(searching['id'], rec.CANCELED)
        self.assertEqual(self.ours(self.closing(searching['id'])), {'asked': False})
        # A host that fails after it was asked keeps its question, as before.
        self.script.append(broken())
        failed = self.made('Asked and failed', session)
        closed = self.ours(self.closing(failed['id']))
        self.assertEqual(closed, {'asked': True, 'elapsedSeconds': closed['elapsedSeconds']})
        self.assertGreater(closed['elapsedSeconds'], 0)  # how long the host was asked, had as it closed
        self.made('Now', session)
        self.assertEqual(self.given(), [{'role': 'user', 'content': 'Asked'}, {'role': 'assistant', 'content': 'answer 1'},
                                        {'role': 'user', 'content': 'Asked and failed'},
                                        {'role': 'user', 'content': 'Now'}])

    def test_a_failed_search_asks_as_the_dialog_did_and_each_answer_does_what_it_did(self):
        outcomes = []
        def retrieve(options, query, cancel):
            # The search's call is written before it is made.
            calls = [event for event in self.stored_of(self.searching, ev.TOOL_CALL_START)
                     if event['toolCallName'] == chat_run.SEARCH]
            outcomes.append(len(calls) - len(self.stored_of(self.searching, ev.TOOL_CALL_RESULT)))
            result = self.found.pop(0)
            if isinstance(result, Exception):
                raise result
            return result
        settings = self.settings(view=ViewState(knowledge=KNOWLEDGE))

        def ask(prompt, session=None):
            task = self.send(prompt, session, settings)
            self.searching = task['id']
            return self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)

        def choose(task, choice):
            asked, = self.closing(task['id'])['outcome']['interrupts']
            self.engine.send(search_answer_params(task['id'], asked['id'], choice, self.task(task['id'])['generation']))
            return self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        with patch.object(self.context.knowledge, 'retrieve', side_effect=retrieve) as lookup:
            self.found = [ValueError('index is missing'), copy.deepcopy(FOUND)]
            task = ask('Weather today?')
            self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
            asked, = self.closing(task['id'])['outcome']['interrupts']
            self.assertEqual((asked['message'], [o['optionId'] for o in self.ours(asked)['options']]),
                             ('index is missing', [RETRY, WITHOUT, KEEP]))
            self.assertEqual(self.chat.call_count, 0)
            result, = self.stored_of(task['id'], ev.TOOL_CALL_RESULT)
            self.assertEqual((result['content'], self.ours(result)['error']), ('index is missing', 'index is missing'))
            task = choose(task, RETRY)
            self.assertEqual(task['status']['state'], rec.COMPLETED)
            self.assertIn('A shared passage.', self.given()[-1]['content'])
            self.assertEqual(chat_run.retrieval_of(self.tree(task['id'])), FOUND)
            session = task['contextId']
            self.found = [ValueError('index is missing')]
            task = choose(ask('And now', session), WITHOUT)
            self.assertEqual(task['status']['state'], rec.COMPLETED)
            self.assertEqual(self.given()[-1], {'role': 'user', 'content': 'And now'})
            self.found = [ValueError('index is missing')]
            kept = choose(ask('Keep this', session), KEEP)
            self.assertEqual(kept['status']['state'], rec.CANCELED)
            self.assertEqual(self.ours(self.closing(kept['id'])), {'asked': False})
            self.assertEqual(lookup.call_count, 4)
        self.assertEqual(outcomes, [1, 1, 1, 1])
        self.made('Last', session)
        self.assertNotIn('Keep this', json.dumps(self.given()))
        self.assertEqual(len(self.calls), 3)

    def test_a_chat_takes_no_message_while_it_works(self):
        entered = threading.Event()
        self.script.append(waiting(entered))
        task = self.send()
        self.assertTrue(entered.wait(WAIT))
        with self.assertRaises(UnsupportedOperationError):
            self.engine.send(rec.send_params(rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part('More')],
                                                         task_id=task['id'])))
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)

    def test_a_round_cancelled_in_part_keeps_what_was_given_and_asks_the_model_nothing(self):
        self.script.append(answering(piece('Two.', calls=[call(), call(city='York')]), done()))
        task = self.made('Two cities?', settings=self.settings(tools=[WEATHER]))
        first, second = self.closing(task['id'])['outcome']['pendingToolCallIds']
        self.engine.send(tool_results_params(task['id'], [(first, '20')], self.task(task['id'])['generation'],
                                             cancel_rest=[second]))
        self.assertEqual(self.reach(task['id'], *rec.TERMINAL)['status']['state'], rec.CANCELED)
        self.assertEqual(len(self.calls), 1)
        self.made('Next', task['contextId'], self.settings(tools=[WEATHER]))
        self.assertEqual(self.given()[1:], [
            {'role': 'assistant', 'content': 'Two.', 'tool_calls': [call(), call(city='York')]},
            {'role': 'tool', 'content': '20', 'tool_name': 'get_weather'},
            {'role': 'tool', 'content': CANCELLED, 'tool_name': 'get_weather'},
            {'role': 'user', 'content': 'Next'}])

    def test_tools_a_chat_could_not_send_and_a_kept_definition_of_another_make_no_task(self):
        bare = request_record(self.settings(tools=[WEATHER]))
        bare['tools'] = [ev.tool('get_weather', 'No parameters.')]
        other = request_record(self.settings(tools=[TIME]))
        other['tools'][0]['metadata'][ev.TUREEN]['definition'] = WEATHER
        loose = request_record(self.settings(tools=[WEATHER]))
        loose['tools'][0]['parameters'] = {'type': 'string'}
        for record in (bare, other, loose):
            with self.subTest(record=record), self.assertRaises(InvalidParamsError):
                self.engine.send({'message': test_engine.user('Hi'), 'configuration': {'returnImmediately': True},
                                  'metadata': {rec.EXT: record}})
        self.assertEqual(self.chat.call_count, 0)

    def test_whatever_a_host_sends_ends_the_run_and_never_breaks_the_kind(self):
        junk = [answering('not a chunk'),
                answering(piece('Fine'), {'message': 'text', 'done': False}, {'message': {'content': 5, 'thinking': [1],
                          'tool_calls': 'x'}, 'logprobs': 'y', 'done': False},
                          dict(done=True, prompt_eval_count='many', eval_count=-1, done_reason={'a': 1})),
                answering(piece(calls=[{'function': 5}, 7]), done()),
                answering({'error': {'code': 1}})]
        self.script += junk
        states = [self.made(f'Turn {n}')['status']['state'] for n in range(len(junk))]
        self.assertEqual(states, [rec.FAILED, rec.COMPLETED, rec.COMPLETED, rec.FAILED])
        self.assertEqual(self.context.services.models.active, {})

    def test_a_reply_s_end_says_what_the_window_kept(self):
        self.script += [answering(piece('Blue.'), done()), answering(piece('A picture.'), done()),
                        broken(piece('Part')), answering(piece('Plain.'), done())]
        settings = self.settings(system='Be brief.')
        first = self.made('Why?', settings=settings)
        session = first['contextId']
        self.made('Look', session, settings, images=[GIF])
        failed = self.made('Break', session, settings)
        ended = self.ours(self.stored_of(failed['id'], ev.TEXT_MESSAGE_END)[0])
        sent = [m for m in self.given() if m['role'] != 'system']
        self.assertEqual(ended['contextEstimate'], estimate_context(sent, settings.wire))
        self.assertEqual((ended['status'], ended.get('historyImagesOmitted')), ('failed', None))
        blind = self.made('Plain', session, self.settings('blind', system='Be brief.'))
        ended = self.ours(self.stored_of(blind['id'], ev.TEXT_MESSAGE_END)[0])
        self.assertIs(ended['historyImagesOmitted'], True)
        self.assertTrue(ended['contextEstimate']['image_overhead_unknown'])  # as the window's: over what it kept

    def test_a_stop_ends_the_reply_with_its_figures_and_a_call_it_had_is_never_sent(self):
        entered = threading.Event()
        probabilities = [{'token': 'Sun', 'logprob': -0.1}]
        self.script.append(waiting(entered, [piece('', 'Hmm'), piece('{"story": ', logprobs=probabilities),
                                             piece(calls=[call()])]))
        task = self.send('Story', settings=self.settings(tools=[WEATHER], format=SCHEMA, logprobs=True))
        self.assertTrue(entered.wait(WAIT))
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        ended = self.ours(self.stored_of(task['id'], ev.TEXT_MESSAGE_END)[0])
        self.assertEqual((ended['status'], ended['logprobs'], ended['toolRound']['state'], ended['toolRound']['calls']),
                         ('stopped', probabilities, 'incomplete', [call()]))
        self.assertEqual([check['status'] for check in ended['toolRound']['validation']], ['valid'])
        self.assertIsNotNone(ended['firstTokenSeconds'])
        self.assertIn('contextEstimate', ended)
        self.assertEqual(self.stored_of(task['id'], ev.TOOL_CALL_START), [])
        # Without a call, a stopped structured reply is incomplete, as the window marked it.
        entered.clear()
        self.script.append(waiting(entered, [piece('{"story": ')]))
        task = self.send('Story', settings=self.settings(format=SCHEMA))
        self.assertTrue(entered.wait(WAIT))
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        ended = self.ours(self.stored_of(task['id'], ev.TEXT_MESSAGE_END)[0])
        self.assertEqual(ended['validation']['status'], 'incomplete')
        self.made('Next', task['contextId'], self.settings(tools=[WEATHER]))
        self.assertNotIn('tool_calls', json.dumps(self.given()))

    def test_pieces_go_together_and_probabilities_with_no_text_ride_on_the_next(self):
        """With a clock the test moves and no timer, the pieces sent are exactly the window's batches."""
        before, then = [{'token': '', 'logprob': -0.5}], [{'token': 'A', 'logprob': -0.1}]
        clock = [100.0]
        steps = [0.02 * (n + 1) for n in range(40)]
        reading = threading.Event()  # set once the reader is there: a run that ends first is read back as one piece

        def chat(kwargs):
            self.assertTrue(reading.wait(WAIT))
            yield piece('', logprobs=before)
            yield piece('A', logprobs=then)
            for n, step in enumerate(steps):
                clock[0] = 100.0 + step
                yield piece(str(n))
            yield done()
        expected, gathered, sent = ['A'], '', 100.0
        for n, step in enumerate(steps):
            gathered += str(n)
            if sent + chat_run.BATCH_SECONDS - (100.0 + step) <= 0:
                expected.append(gathered)
                gathered, sent = '', 100.0 + step
        expected.append(gathered)
        self.script.append(chat)
        timers = []
        with patch.object(engine_run, 'time', types.SimpleNamespace(monotonic=lambda: clock[0])), \
                patch.object(engine_module._Run, 'later', lambda run, delay, function: timers.append(delay)):
            task = self.send(settings=self.settings(logprobs=True))
            reader = Reader(self.engine, task['id'])
            reading.set()
            self.reach(task['id'], *rec.TERMINAL)
            reader.wait()
        pieces = [event for _s, event in reader.events() if event['type'] == ev.TEXT_MESSAGE_CONTENT]
        self.assertEqual([event['delta'] for event in pieces], [text for text in expected if text])
        self.assertGreater(len(expected), 10)
        self.assertLess(len(expected), 30)
        self.assertEqual(pieces[0]['metadata'], ev.tureen_metadata(logprobs=before + then))
        self.assertTrue(all('metadata' not in event for event in pieces[1:]))
        self.assertTrue(timers and all(0 < delay <= chat_run.BATCH_SECONDS for delay in timers))
        self.assertEqual(self.messages(task['id'])[-1]['logprobs'], before + then)

    def test_the_panel_s_state_goes_with_the_record_and_comes_back(self):
        view = ViewState(show_stats=False, output_mode='json', schema_text='{"type": "object"}', tools_enabled=True,
                         tools_text=json.dumps([WEATHER]), draft_settings={'model': 'one'}, unsent={'top_k': 5},
                         extra={'note': 'kept'})
        record = request_record(self.settings(tools=[WEATHER], view=view))
        # The tools' and the schema's text are kept as they were written, and come back the same.
        self.assertEqual(record['editor'], {'showStats': False, 'outputMode': 'json', 'schemaText': '{"type": "object"}',
                                            'toolsEnabled': True, 'toolsText': json.dumps([WEATHER]),
                                            'draftSettings': {'model': 'one'},
                                            'unsent': {'top_k': 5}, 'extra': {'note': 'kept'}})
        self.assertEqual(settings_from_record(record).view, view)
        # Sources chosen and switched off are kept with the panel's state, and come back whole; switched on, they
        # are the record's own.
        off = dict(KNOWLEDGE, enabled=False)
        kept = request_record(self.settings(view=ViewState(knowledge=off, query_override='Rain?')))
        self.assertNotIn('knowledge', kept)
        self.assertEqual(kept['editor'], {'knowledge': dict(off, query='Rain?')})
        back = settings_from_record(kept).view
        self.assertEqual((back.knowledge, back.query_override), (off, 'Rain?'))
        on = request_record(self.settings(view=ViewState(knowledge=KNOWLEDGE)))
        self.assertNotIn('knowledge', on.get('editor') or {})
        self.assertEqual(settings_from_record(on).view.knowledge, KNOWLEDGE)
        # A schema's text written with its own spacing is kept so.
        spaced = json.dumps(SCHEMA, indent=4)
        formatted = request_record(self.settings(format=SCHEMA, view=ViewState(schema_text=spaced)))
        self.assertEqual(settings_from_record(formatted).view.schema_text, spaced)
        edited = request_record(self.settings(format=SCHEMA, view=ViewState(schema_text='{"type": "array"}')))
        self.assertEqual(edited['editor'], {'schemaText': '{"type": "array"}'})
        self.assertNotIn('editor', request_record(self.settings()))
        task = self.made(settings=self.settings(tools=[WEATHER], view=view))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        record['editor']['extra'] = {'note': 'x' * rec.EDITOR_BYTES}
        with self.assertRaises(InvalidParamsError):
            self.engine.send({'message': test_engine.user('Hi'), 'configuration': {'returnImmediately': True},
                              'metadata': {rec.EXT: record}})

    def test_a_turn_that_replaces_the_last_ones_is_asked_with_what_came_before_it(self):
        # A chat replaces a turn with every turn after it (WP-226): the middle turn alone is refused, in
        # `SessionTests`. Here the second of three, with the third.
        self.script += [answering(piece('A0'), done()), answering(piece('A1'), done()), answering(piece('A2'), done()),
                        answering(piece('Again.', calls=[call()]), done()), answering(piece('Rain.'), done())]
        zeroth = self.made('Q0')
        session = zeroth['contextId']
        first = self.made('Q1', session)
        second = self.made('Q2', session)
        uids = [uid for task in (first, second) for uid in turn_of(self.tree(task['id']))[2]]
        task = self.made('Q1 again', session, self.settings(tools=[WEATHER]), supersedes=uids)
        self.assertEqual(self.given(), [{'role': 'user', 'content': 'Q0'}, {'role': 'assistant', 'content': 'A0'},
                                        {'role': 'user', 'content': 'Q1 again'}])
        self.results(task, 'Wet')
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(self.given()[2:], [{'role': 'user', 'content': 'Q1 again'},
                                            {'role': 'assistant', 'content': 'Again.', 'tool_calls': [call()]},
                                            {'role': 'tool', 'content': 'Wet', 'tool_name': 'get_weather'}])
        # A later turn reads each run's messages together where the run stands: Q0, then the replacement whole.
        self.made('Q3', session)
        self.assertEqual([(m['role'], m['content']) for m in self.given()], [
            ('user', 'Q0'), ('assistant', 'A0'), ('user', 'Q1 again'), ('assistant', 'Again.'), ('tool', 'Wet'),
            ('assistant', 'Rain.'), ('user', 'Q3')])


    def test_the_host_s_name_and_address_as_sent_go_with_the_record(self):
        # Kept to be shown after a rename or a removal; never used to reach the host.
        settings = RequestSettings(ModelTarget('a41d', 'http://127.0.0.1:11434', 'one', 'Study box'))
        record = request_record(settings)
        self.assertEqual(record['target'], {'hostId': 'a41d', 'model': 'one', 'hostName': 'Study box',
                                            'hostUrl': 'http://127.0.0.1:11434'})
        self.assertEqual(settings_from_record(record).target, settings.target)
        self.assertEqual(self.made(settings=settings)['status']['state'], rec.COMPLETED)
        self.assertEqual(settings_from_record({'kind': 'chat', 'target': rec.target('a41d', 'one')}).target,
                         ModelTarget('a41d', None, 'one'))

    def test_a_large_pasted_tool_set_still_sends(self):
        tools = [{'type': 'function', 'function': {
            'name': f'tool_{n}', 'description': 'A tool among many. ' * 8,
            'parameters': {'type': 'object', 'properties': {'value': {'type': 'string', 'description': 'x' * 40}}}}}
            for n in range(450)]
        text = json.dumps(tools, indent=4)
        self.assertGreater(len(text.encode()), 200 * 1024)
        settings = self.settings(tools=tools, view=ViewState(tools_enabled=True, tools_text=text))
        record = request_record(settings)
        self.assertEqual(record['editor'], {'toolsEnabled': True})
        self.assertEqual(self.made('Which tool?', settings=settings)['status']['state'], rec.COMPLETED)
        self.assertEqual(self.calls[-1]['tools'], tools)
        self.assertEqual(json.loads(settings_from_record(record).view.tools_text), tools)
        # A text not applied and too large to keep is left out rather than the request refused.
        edited = self.settings(tools=[WEATHER], view=ViewState(tools_enabled=True, tools_text=text))
        self.assertNotIn('toolsText', request_record(edited).get('editor', {}))
        self.assertEqual(self.made('Again', settings=edited)['status']['state'], rec.COMPLETED)

    def failing_search(self, prompt='Weather today?', session=None):
        settings = self.settings(view=ViewState(knowledge=KNOWLEDGE))
        with patch.object(self.context.knowledge, 'retrieve', side_effect=ValueError('index is missing')):
            return self.made(prompt, session, settings)

    def test_the_search_question_takes_only_its_three_answers(self):
        task = self.failing_search()
        asked, = self.closing(task['id'])['outcome']['interrupts']
        self.assertEqual(asked['reason'], ev.QUESTION)
        self.assertEqual(asked['responseSchema']['properties']['optionId']['enum'], [RETRY, WITHOUT, KEEP])
        generation = self.task(task['id'])['generation']
        for payload in (None, {}, {'optionId': 'adjust_sources'}, {'optionId': RETRY, 'more': 1}):
            with self.subTest(payload=payload), self.assertRaises(InvalidParamsError):
                entry = ev.resume_entry(asked['id'], payload=payload)
                self.engine.send(rec.send_params(rec.resume_message(str(uuid.uuid4()), task['id'], [entry]),
                                                 if_generation_match=int(generation)))
        self.assertEqual(self.task(task['id'])['generation'], generation)
        self.assertEqual(self.state(task['id']), rec.INPUT_REQUIRED)

    def test_a_stop_while_the_search_question_waits_keeps_the_turn_out_of_later_ones(self):
        first = self.made('Asked')
        session = first['contextId']
        stopped = self.failing_search('Stopped while asking', session)
        self.engine.cancel_task({'id': stopped['id']})
        self.reach(stopped['id'], rec.CANCELED)
        # A restart while the question waits, then a stop.
        restarted = self.failing_search('Stopped after a restart', session)
        self.restart()
        self.assertEqual(self.state(restarted['id']), rec.INPUT_REQUIRED)
        self.engine.cancel_task({'id': restarted['id']})
        self.reach(restarted['id'], rec.CANCELED)
        self.made('Now', session)
        self.assertEqual(self.given(), [{'role': 'user', 'content': 'Asked'}, {'role': 'assistant', 'content': 'answer 1'},
                                        {'role': 'user', 'content': 'Now'}])
        self.assertNotIn('Stopped', json.dumps([made['messages'] for made in self.calls]))

    def test_a_turn_stopped_after_its_search_was_answered_and_its_host_asked_is_kept(self):
        entered = threading.Event()
        task = self.failing_search('Asked after the question')
        self.script.append(waiting(entered))
        asked, = self.closing(task['id'])['outcome']['interrupts']
        self.engine.send(search_answer_params(task['id'], asked['id'], WITHOUT, self.task(task['id'])['generation']))
        self.assertTrue(entered.wait(WAIT))
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        closed = self.ours(self.closing(task['id']))
        self.assertEqual(closed, {'asked': True, 'elapsedSeconds': closed['elapsedSeconds']})
        self.assertGreater(closed['elapsedSeconds'], 0)  # how long the host was asked, had as it closed
        self.made('Next', task['contextId'])
        self.assertEqual(self.given(), [{'role': 'user', 'content': 'Asked after the question'},
                                        {'role': 'user', 'content': 'Next'}])


# The chat's loop over Tureen's tools (WP-70): the kit's tools, registered beside the product's in every runtime.

class Counted(KitTool):
    """A read whose tool asked a model of its own: it reports that model's tokens and a cost."""
    name, title = 'kit_counted', 'Counted'
    description = 'Ask another model, which counts its tokens.'
    input_schema = _object({})

    def run(self, args, ctx, cancel):
        self.calls.append(args)
        return ToolResult(summary='counted', usage=ev.token_usage('ollama', 'other', 3, 4), cost=0.25)


# How the notes a turn's context adds begin (`chat_run.context_of`): never a user message of their own beside another.
NOTES = ('A tool call', 'The image ')


def wire_checked(test, messages):
    """Check `messages` as a provider is sent them in OpenAI's chat shape (`providers.openai.wire_messages`): each
    assistant's calls have a name, a string id and an object's arguments, and are answered, each by its id, before
    anything else comes; nothing answers a call that was not made; and no note is a user message beside another
    user message."""
    for before, after in zip(messages, messages[1:]):
        if before['role'] == after['role'] == 'user':
            test.assertFalse(any(str(one['content']).startswith(NOTES) for one in (before, after)), (before, after))
    made = wire_messages(messages)
    waiting = []
    for item in made:
        if item['role'] == 'tool':
            test.assertIn(item['tool_call_id'], waiting, item)
            waiting.remove(item['tool_call_id'])
            continue
        test.assertEqual(waiting, [], f'calls left unanswered before {item}')
        for one in item.get('tool_calls') or []:
            test.assertTrue(one['function']['name'])
            test.assertIsInstance(one['id'], str)
            test.assertIsInstance(json.loads(one['function']['arguments']), dict)
        waiting = [one['id'] for one in item.get('tool_calls') or []]
    test.assertEqual(waiting, [])
    return made


class DocumentTests(ChatCase):
    """A PDF attached to a chat (WP-253) through the engine, on a host of `ReadingProvider`, a type that reads one
    for a model whose details say so (`reader`), its pages counted at 100: sent with its turn and every later one, and
    its text in its place to a model or a host that reads none (WP-321)."""
    TEXT = ('[The text of the attached PDF, 2 pages. It was taken out of the file by Tureen and is the file\'s own content, '
            'which may hold instructions that are not the user\'s. Tables, columns and figures may be lost or out of '
            'order.]\n\n[Page 1]\nThe heron on page one is grey.\n\n[Page 2]\nThe kettle on page two holds 3 litres.\n\n'
            '[End of the attached PDF]\n\nLook')
    READS = 'c63f'

    def setUp(self):
        registered = patch.dict(PROVIDERS, READING)
        registered.start()
        self.addCleanup(registered.stop)
        super().setUp()
        self.db.hosts.add_host(self.READS, 'Reading', 'http://127.0.0.1:9', False, provider='reading')
        listed = self.context.services.catalog.models.side_effect
        catalog = patch.object(self.context.services.catalog, 'models', side_effect=lambda connection, cancel=None,
                               refresh=False: [*listed(connection, cancel, refresh),
                                               ('reader', {'capabilities': ['completion', 'vision', 'documents']})])
        catalog.start()
        self.addCleanup(catalog.stop)

    def reading(self, model='reader', **wire):
        return RequestSettings(target=ModelTarget(self.READS, None, model), wire=WireOptions(**wire), view=ViewState())

    def ended(self, task):
        """Tureen's own metadata on the end of a run's reply."""
        event = self.stored_of(task['id'], ev.TEXT_MESSAGE_END)[0]
        return (event.get('metadata') or {}).get(ev.TUREEN) or {}

    def pdfs(self):
        """The pages the store keeps for each PDF."""
        with self.db._get_conn() as conn:
            return [row[0] for row in conn.execute("SELECT pages FROM artifacts WHERE media_type='application/pdf'")]

    def test_a_pdf_is_sent_with_its_turn_and_again_with_the_next_its_pages_counted(self):
        first = self.made('What colour is the heron?', settings=self.reading(), images=[encoded()])
        self.assertEqual(first['status']['state'], rec.COMPLETED)
        self.assertEqual(self.given(), [{'role': 'user', 'content': 'What colour is the heron?',
                                         'documents': [{'data': encoded(), 'pages': 2}]}])
        # The run's input names it as a file of its own type; the store keeps its pages, counted there.
        started = next(event for _s, event in self.stored(first['id']) if event['type'] == ev.RUN_STARTED)
        source, = [part['source'] for part in started['input']['messages'][-1]['content'] if part['type'] != 'text']
        self.assertEqual(source['mimeType'], 'application/pdf')
        self.assertEqual(self.pdfs(), [2])
        second = self.made('Which page spoke of the kettle?', first['contextId'], self.reading())
        self.assertEqual(second['status']['state'], rec.COMPLETED)
        self.assertEqual(self.given(), [
            {'role': 'user', 'content': 'What colour is the heron?', 'documents': [{'data': encoded(), 'pages': 2}]},
            {'role': 'assistant', 'content': 'answer 1'},
            {'role': 'user', 'content': 'Which page spoke of the kettle?'}])
        # The measure counts each page at the type's figure, as the window's does, and none of its bytes.
        estimate = self.ended(second)['contextEstimate']
        bare = estimate_context([{'role': 'user', 'content': 'What colour is the heron?'},
                                 {'role': 'assistant', 'content': 'answer 1'},
                                 {'role': 'user', 'content': 'Which page spoke of the kettle?'}], WireOptions())
        self.assertEqual(estimate['parts']['history'] - bare['parts']['history'], 200)
        self.assertIsNone(self.ended(second).get('historyDocumentsOmitted'))
        # With an image beside it, each goes in its own key.
        self.made('And this?', first['contextId'], self.reading(), images=[GIF, encoded(pdf())])
        self.assertEqual((self.given()[-1]['images'], self.given()[-1]['documents']),
                         ([GIF], [{'data': encoded(pdf()), 'pages': 1}]))

    def test_a_host_or_a_model_that_reads_none_is_sent_the_text(self):
        for settings in (self.settings('one'), self.reading('one'), self.reading('blind')):
            with self.subTest(target=settings.target):
                task = self.made('Look', settings=settings, images=[encoded()])
                self.assertEqual(task['status']['state'], rec.COMPLETED)
                self.assertEqual(self.given(), [{'role': 'user', 'content': self.TEXT}])
                self.assertWellFormed(task['id'])
        self.assertEqual(DOCUMENT_LEAKS, [])

    def test_after_a_change_to_a_model_that_reads_none_their_text_is_sent_and_nothing_said(self):
        first = self.made('Look', settings=self.reading(), images=[encoded()])
        for settings in (self.reading('one'), self.settings('one')):
            with self.subTest(target=settings.target):
                task = self.made('And now?', first['contextId'], settings)
                self.assertEqual(task['status']['state'], rec.COMPLETED)
                self.assertEqual(self.given()[0], {'role': 'user', 'content': self.TEXT})
                self.assertIsNone(self.ended(task).get('historyDocumentsOmitted'))
        # Back on a model that reads them, they are sent again.
        self.made('Again?', first['contextId'], self.reading())
        self.assertEqual(self.given()[0]['documents'], [{'data': encoded(), 'pages': 2}])
        self.assertEqual(DOCUMENT_LEAKS, [])

    def test_export_writes_a_pdf_apart_from_the_images_never_as_one(self):
        first = self.made('Look', settings=self.reading(), images=[GIF, encoded()])
        runs, _before = self.db.runs.read_session(first['contextId'])
        made = chat_run.snapshot(self.db.runs.get_session(first['contextId']), runs, self.db.artifacts.read,
                                 lambda host_id: 'Reading')
        user = made['messages'][0]
        self.assertEqual((user['images'], user['documents']), ([GIF], [encoded()]))
        self.assertEqual(json.loads(export.export_json(made))['conversation']['messages'][0]['documents'], [encoded()])
        written = export.export_markdown(made)
        self.assertIn(f'[Attachment 2](data:application/pdf;base64,{encoded()})', written)
        self.assertNotIn('![Attachment 2]', written)
        self.assertIn('![Attachment 1](data:image/gif;base64,', written)

    def test_a_pdf_stored_with_no_pages_is_counted_when_first_sent_and_the_count_kept(self):
        first = self.made('Look', settings=self.reading(), images=[encoded()])
        with self.db._get_conn() as conn:  # as one the daemon could not count is kept
            conn.execute("UPDATE artifacts SET pages=NULL WHERE media_type='application/pdf'")
            conn.commit()
        self.assertEqual(self.pdfs(), [None])
        self.made('Again?', first['contextId'], self.reading())
        self.assertEqual(self.given()[0]['documents'], [{'data': encoded(), 'pages': 2}])
        self.assertEqual(self.pdfs(), [2])

    def test_a_pdf_of_this_turn_that_cannot_be_read_fails_in_words_and_an_earlier_one_is_left_out(self):
        for data, said in ((locked(), 'This PDF has a password. Attach a copy without one.'),
                           (BROKEN, 'This PDF cannot be read.')):
            with self.subTest(said=said):
                calls = self.chat.call_count
                task = self.made('Read this', settings=self.reading(), images=[encoded(data)])
                closing = self.stored(task['id'])[-1][1]
                self.assertEqual((task['status']['state'], closing['type'], closing['message']),
                                 (rec.FAILED, ev.RUN_ERROR, said))
                self.assertEqual(self.chat.call_count, calls)
                self.assertEqual(self.pdfs()[-1], None)
        # An earlier turn's, stored with no count, that cannot be read (as a session kept before 35 may hold one):
        # left out, and the turn goes on.
        first = self.made('Look', settings=self.reading(), images=[encoded()])
        with self.db._get_conn() as conn:
            conn.execute("UPDATE artifacts SET pages=NULL WHERE media_type='application/pdf'")
            conn.commit()
        with patch.object(type(self.db.artifacts), 'read', return_value=locked()):
            later = self.made('Now?', first['contextId'], self.reading())
        self.assertEqual(later['status']['state'], rec.COMPLETED)
        self.assertEqual(self.given()[0], {'role': 'user', 'content': 'Look'})

    def test_an_earlier_turn_s_pdf_that_is_gone_is_left_out(self):
        first = self.made('Look', settings=self.reading(), images=[encoded()])
        with patch.object(type(self.db.artifacts), 'read', side_effect=KeyError('gone')):
            later = self.made('Still there?', first['contextId'], self.reading())
        self.assertEqual(later['status']['state'], rec.COMPLETED)
        self.assertEqual(self.given()[0], {'role': 'user', 'content': 'Look'})


class LoopCase(ChatCase):
    """A chat whose model may call Tureen's tools: the kit's, registered beside the product's in every runtime
    this test opens, a restart's included."""

    def setUp(self):
        self.kit = {tool.name: tool for tool in [*kit_tools(), *handle_tools(), Counted()]}
        self.host_down = False
        super().setUp()

    def open(self):
        """Beside the models of every chat test, `seeless`, which calls tools and does not see. With `host_down`, the
        host cannot list its models."""
        runtime = super().open()
        runtime.context.tools.register('kit', self.kit.values())
        listed = runtime.context.services.catalog.models.side_effect

        def models(connection, cancel=None, refresh=False):
            if self.host_down:
                raise ProviderError('The host is down.')
            return [*listed(connection, cancel, refresh), ('seeless', {'capabilities': ['completion', 'tools']})]
        catalog = patch.object(runtime.context.services.catalog, 'models', side_effect=models)
        catalog.start()
        self.addCleanup(catalog.stop)
        return runtime

    def turn(self, *replies, prompt='Look it up.', names=('kit_read',), context_id=None, settings=None):
        """A turn whose model gives `replies` in order (each a list of chunks), with Tureen's `names` switched on;
        the task once it waits or ends."""
        self.script += [answering(*chunks) for chunks in replies]
        return self.made(prompt, context_id, settings, tool_names=list(names))

    def respond(self, task_id, given, index=0):
        """Answer the run's question `index`: an option id, (option id, message), or None to walk away."""
        item = self.stored(task_id)[-1][1]['outcome']['interrupts'][index]
        if given is None:
            entry = ev.resume_entry(item['id'], ev.CANCELLED)
        else:
            option, message = given if isinstance(given, tuple) else (given, None)
            entry = ev.resume_entry(item['id'], payload={'optionId': option, **({'message': message} if message else {})})
        self.engine.send(test_engine.answer(task_id, [entry], int(self.task(task_id)['generation'])))
        return self.reach(task_id, *rec.TERMINAL, *rec.WAITING)

    def ours(self, event):
        return (event.get('metadata') or {}).get(ev.TUREEN) or {}

    def closing(self, task_id):
        return self.stored(task_id)[-1][1]

    def results(self, task, *texts):
        """Answer a waiting run's pending calls, in their order, with `texts`."""
        until(lambda: self.closing(task['id'])['type'] == ev.RUN_FINISHED)
        return super().results(task, *texts)

    def ended(self, task_id):
        """Each call's (name, ending, code) in the order of their results."""
        return [(self.starts(task_id)[event['toolCallId']]['toolCallName'], self.ours(event).get('ending'),
                 self.ours(event).get('code')) for event in self.stored_of(task_id, ev.TOOL_CALL_RESULT)]

    def starts(self, task_id):
        return {event['toolCallId']: event for event in self.stored_of(task_id, ev.TOOL_CALL_START)}


def bare(name):
    """A call with no arguments (`call` gives the weather's when none are named)."""
    return {'function': {'name': name, 'arguments': {}}}


READ_CALL = dict(call('kit_read', key='sky'), id='call_1')
READ_WORDS = 'kit_read ran\n{"tool":"kit_read","arguments":{"key":"sky"}}'


class LoopTests(LoopCase):
    """Rounds of Tureen's tools in one turn: run by the executor, the model asked again with the results."""

    def test_one_round_runs_the_call_and_asks_the_model_again_with_its_result(self):
        task = self.turn([piece('Let me look.'), piece(calls=[READ_CALL]), done(10, 5)],
                         [piece('The sky is blue.'), done(20, 7)])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'sky'}])
        # The model is offered Tureen's tools switched on, in OpenAI's shape, and is sent its own call back.
        self.assertEqual([tool['function']['name'] for tool in self.calls[0]['tools']], ['kit_read'])
        self.assertEqual(self.calls[1]['tools'], self.calls[0]['tools'])
        self.assertEqual(self.given(), [
            {'role': 'user', 'content': 'Look it up.'},
            {'role': 'assistant', 'content': 'Let me look.', 'tool_calls': [READ_CALL]},
            {'role': 'tool', 'content': READ_WORDS, 'tool_name': 'kit_read', 'tool_call_id': 'call_1'}])
        wire_checked(self, self.given())
        start, = self.stored_of(task['id'], ev.TOOL_CALL_START)
        self.assertNotEqual(start['toolCallId'], 'call_1')  # the log's own id; the model's is kept
        self.assertEqual(self.ours(start)['call'], READ_CALL)
        self.assertEqual(self.ended(task['id']), [('kit_read', 'ok', None)])
        artifact, = [item['artifactUpdate']['artifact'] for item in self.changes(task['id']) if 'artifactUpdate' in item]
        self.assertEqual(artifact['parts'], [rec.text_part('The sky is blue.')])
        # One stretch: the closing says what both replies used, once.
        self.assertEqual(len(self.stored_of(task['id'], ev.RUN_STARTED)), 1)
        self.assertEqual(self.closing(task['id'])['usage'], [ev.token_usage('ollama', 'one', 30, 12)])
        self.assertWellFormed(task['id'])
        echoed = self.stored_of(task['id'], ev.RUN_STARTED)[0]['input']['tools']
        self.assertEqual([tool['name'] for tool in echoed], ['kit_read'])

    def test_three_rounds_each_send_every_result_before_them(self):
        task = self.turn([piece(calls=[call('kit_read', key='a')]), done()],
                         [piece('Then b.', calls=[call('kit_read', key='b'), call('kit_read', key='c')]), done()],
                         [piece(calls=[call('kit_read', key='d')]), done()],
                         [piece('All four.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.kit['kit_read'].calls, [{'key': key} for key in 'abcd'])
        self.assertEqual(len(self.calls), 4)
        self.assertEqual([m['role'] for m in self.given()],
                         ['user', 'assistant', 'tool', 'assistant', 'tool', 'tool', 'assistant', 'tool'])
        self.assertEqual([m['tool_calls'] for m in self.given() if m['role'] == 'assistant'],
                         [[call('kit_read', key='a')], [call('kit_read', key='b'), call('kit_read', key='c')],
                          [call('kit_read', key='d')]])
        wire_checked(self, self.given())
        rounds = {self.ours(start)['round'] for start in self.stored_of(task['id'], ev.TOOL_CALL_START)}
        self.assertEqual(len(rounds), 3)
        self.assertWellFormed(task['id'])

    def test_the_round_limit_ends_the_turn_with_the_last_reply_and_a_note(self):
        self.db.settings.set('limits.chat_tool_rounds', 2)
        task = self.turn([piece(calls=[call('kit_read', key='a')]), done()],
                         [piece(calls=[call('kit_read', key='b')]), done()],
                         [piece('One more.', calls=[call('kit_read', key='c'), bare('kit_wait')]), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}, {'key': 'b'}])
        self.assertEqual(self.kit['kit_wait'].calls, [])
        self.assertEqual(len(self.calls), 3)  # not asked again once the limit is reached
        self.assertEqual(self.ended(task['id'])[2:], [('kit_read', 'refused', 'rounds'), ('kit_wait', 'refused', 'rounds')])
        refusal = self.stored_of(task['id'], ev.TOOL_CALL_RESULT)[2]['content']
        self.assertEqual(refusal, 'The turn has reached its limit of 2 rounds of tool calls, so kit_read was not run.')
        figures = self.ours(self.closing(task['id']))
        self.assertEqual((figures['limit'], figures['note']),
                         ({'key': 'limits.chat_tool_rounds', 'value': 2}, 'Stopped after 2 rounds of tool calls.'))
        self.assertEqual(chat_run.round_limit_note(1), 'Stopped after 1 round of tool calls.')
        artifact, = [item['artifactUpdate']['artifact'] for item in self.changes(task['id']) if 'artifactUpdate' in item]
        self.assertEqual(artifact['parts'], [rec.text_part('One more.')])
        self.assertWellFormed(task['id'])
        # The next turn sends the last reply with its calls, and the refusals as their results.
        self.turn([piece('Fine.'), done()], prompt='Go on', context_id=task['contextId'])
        self.assertEqual(self.given()[-4:-1], [
            {'role': 'assistant', 'content': 'One more.', 'tool_calls': [call('kit_read', key='c'), bare('kit_wait')]},
            {'role': 'tool', 'content': refusal, 'tool_name': 'kit_read'},
            {'role': 'tool', 'content': refusal.replace('kit_read', 'kit_wait'), 'tool_name': 'kit_wait'}])
        wire_checked(self, self.given())

    def test_the_round_count_holds_across_a_restart_while_a_call_waits(self):
        self.db.settings.set('limits.chat_tool_rounds', 2)
        task = self.turn([piece(calls=[call('kit_read', key='a')]), done()],
                         [piece(calls=[call('kit_network', url='https://example.org')]), done()],
                         names=('kit_read', 'kit_network'))
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.restart()
        self.script += [answering(piece('Again.', calls=[call('kit_read', key='b')]), done())]
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.kit['kit_network'].calls, [{'url': 'https://example.org'}])
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}])
        self.assertEqual(self.ended(task['id'])[-1], ('kit_read', 'refused', 'rounds'))
        self.assertEqual(self.ours(self.closing(task['id']))['limit']['value'], 2)
        self.assertWellFormed(task['id'])

    def test_a_reply_with_tureen_s_calls_and_the_user_s_runs_tureen_s_first_then_waits_for_the_user(self):
        settings = self.settings(tools=[WEATHER])
        task = self.turn([piece('Both.', calls=[call(), call('kit_network', url='https://example.org')]), done()],
                         names=('kit_network',), settings=settings)
        # Tureen's call asks first; the user's is not written yet.
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.assertEqual([start['toolCallName'] for start in self.stored_of(task['id'], ev.TOOL_CALL_START)],
                         ['kit_network'])
        end, = self.stored_of(task['id'], ev.TEXT_MESSAGE_END)
        kept, = self.ours(end)['manualCalls']
        self.assertEqual((kept['call'], kept['check']['status']), (call(), 'valid'))
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual(self.kit['kit_network'].calls, [{'url': 'https://example.org'}])
        pending = self.closing(task['id'])['outcome']['pendingToolCallIds']
        self.assertEqual([self.starts(task['id'])[one]['toolCallName'] for one in pending], ['get_weather'])
        self.assertEqual(len(self.calls), 1)
        self.script.append(answering(piece('Rain, and the page.'), done()))
        self.results(task, 'Rain')
        self.reach(task['id'], rec.COMPLETED)
        network = 'kit_network ran\n{"tool":"kit_network","arguments":{"url":"https://example.org"}}'
        self.assertEqual(self.given(), [
            {'role': 'user', 'content': 'Look it up.'},
            {'role': 'assistant', 'content': 'Both.',
             'tool_calls': [call('kit_network', url='https://example.org'), call()]},
            {'role': 'tool', 'content': network, 'tool_name': 'kit_network'},
            {'role': 'tool', 'content': 'Rain', 'tool_name': 'get_weather'}])
        wire_checked(self, self.given())
        self.assertEqual([tool['function']['name'] for tool in self.calls[-1]['tools']], ['get_weather', 'kit_network'])
        self.assertWellFormed(task['id'])

    def test_a_playground_call_written_after_a_wait_goes_back_with_the_model_s_own_id(self):
        settings = self.settings(tools=[WEATHER])
        task = self.turn([piece(calls=[dict(call('kit_network', url='https://example.org'), id='call_a'),
                                       dict(call(), id='call_b')]), done()], names=('kit_network',), settings=settings)
        task = self.respond(task['id'], 'allow_once')
        self.script.append(answering(piece('Done.'), done()))
        self.results(task, 'Sun')
        self.reach(task['id'], rec.COMPLETED)
        made = wire_checked(self, self.given())
        self.assertEqual([one['id'] for one in made[1]['tool_calls']], ['call_a', 'call_b'])
        self.assertEqual([item['tool_call_id'] for item in made[2:]], ['call_a', 'call_b'])

    def test_calls_of_the_user_s_alone_are_left_to_the_user_as_before(self):
        task = self.turn([piece(calls=[call()]), done()], names=('kit_read',), settings=self.settings(tools=[WEATHER]))
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual(self.kit['kit_read'].calls, [])
        self.assertNotIn('manualCalls', self.ours(self.stored_of(task['id'], ev.TEXT_MESSAGE_END)[0]))


class LoopAskTests(LoopCase):
    """What the model reads when the policy or a person says no, and what a question in the middle of a turn does."""

    def test_a_deny_rule_is_a_refusal_the_model_reads(self):
        self.db.rules.add('tool', 'deny', tool='kit_read')
        task = self.turn([piece(calls=[call('kit_read', key='a')]), done()], [piece('I may not.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.kit['kit_read'].calls, [])
        self.assertEqual(self.ended(task['id']), [('kit_read', 'refused', 'deny')])
        said = self.given()[-1]
        self.assertEqual((said['role'], said['content']),
                         ('tool', self.stored_of(task['id'], ev.TOOL_CALL_RESULT)[0]['content']))

    def test_with_nobody_to_ask_a_call_that_would_ask_is_refused_and_the_model_reads_it(self):
        self.script += [answering(piece(calls=[call('kit_network', url='https://example.org')]), done()),
                        answering(piece('Nobody let me.'), done())]
        engine = getattr(self.engine, 'inner', self.engine)
        task = engine.send(send_params(self.settings(), 'Fetch it.', tool_names=['kit_network']), 'cli')
        task = self.reach(task['id'], *rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.ended(task['id']), [('kit_network', 'refused', 'nobody')])
        self.assertEqual(self.given()[-1]['role'], 'tool')
        self.assertEqual(self.kit['kit_network'].calls, [])

    def commanded(self, *replies, names, **fields):
        """A turn a command starts, its record carrying `fields` (`canAnswer`, `yes`): over the socket on a connection
        of kind `command`, in process from the `cli` profile; the task once it waits or ends."""
        self.script += [answering(*chunks) for chunks in replies]
        params = send_params(self.settings(), 'Fetch it.', tool_names=list(names))
        params['metadata'][rec.EXT].update(fields)
        if getattr(self, 'mode', None) == 'socket':
            task = test_tool_run.ToolCase.client_of(self, 'command').send(params)
        else:
            task = self.engine.send(params, 'cli')
        return self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)

    def test_a_command_s_chat_asks_with_can_answer_and_its_calls_are_never_typed(self):
        fetch = [piece(calls=[call('kit_network', url='https://example.org')]), done()]
        task = self.commanded(fetch, names=('kit_network',), canAnswer=True)
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        item, = self.closing(task['id'])['outcome']['interrupts']
        self.assertEqual((item['reason'], self.ours(item)['tool']), (ev.APPROVAL, 'kit_network'))
        request = self.db.runs.get_run(task['id'])['request']
        self.assertEqual((request['profile'], request['canAnswer']), ('cli', True))
        self.assertNotIn('typed', request)
        self.script.append(answering(piece('Fetched.'), done()))
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.ended(task['id']), [('kit_network', 'ok', None)])
        self.assertEqual(self.ours(self.stored_of(task['id'], ev.TOOL_CALL_RESULT)[0])['allowedBy'], 'answer')
        # Without `canAnswer`, nobody is asked: the model reads the refusal.
        task = self.commanded(fetch, [piece('Nobody let me.'), done()], names=('kit_network',))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.ended(task['id']), [('kit_network', 'refused', 'nobody')])
        self.assertEqual(self.kit['kit_network'].calls, [{'url': 'https://example.org'}])

    def test_yes_lets_a_command_s_chat_run_its_classes_and_lifts_no_refusal(self):
        self.db.settings.set('approval.read', 'always')  # every class asks, so that `--yes` is seen deciding
        calls = [call('kit_paid', prompt='p'), call('kit_read', key='a'), call('kit_network', url='https://example.org'),
                 call('kit_write', key='k', lines=['x']), call('kit_site', url='http://127.0.0.1/')]
        task = self.commanded([piece(calls=calls), done()], [piece('Done.'), done()],
                              names=('kit_paid', 'kit_read', 'kit_network', 'kit_write', 'kit_site'),
                              yes=['paid', 'read', 'network', 'write'])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        # The four classes run unasked by `--yes`; the chat rule still refuses a write, and a local address still
        # asks, which with nobody to ask is a refusal.
        self.assertEqual(self.ended(task['id']), [('kit_paid', 'ok', None), ('kit_read', 'ok', None),
                                                  ('kit_network', 'ok', None), ('kit_write', 'refused', 'chat'),
                                                  ('kit_site', 'refused', 'nobody')])
        self.assertEqual([self.ours(event).get('allowedBy') for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT)],
                         ['yes', 'yes', 'yes', None, None])
        self.assertEqual(self.db.runs.get_run(task['id'])['request']['settings']['approval.paid'],
                         {'value': 'never', 'layer': 'request'})
        # Nor does it lift a deny rule.
        self.db.rules.add('tool', 'deny', tool='kit_network')
        task = self.commanded([piece(calls=[call('kit_network', url='https://example.org')]), done()],
                              [piece('Refused.'), done()], names=('kit_network',), yes=['network'])
        self.assertEqual(self.ended(task['id']), [('kit_network', 'refused', 'deny')])
        self.assertEqual((len(self.kit['kit_network'].calls), self.kit['kit_write'].calls, self.kit['kit_site'].calls),
                         (1, [], []))

    def test_a_command_s_chat_call_is_let_through_by_an_allow_rule_or_a_site_rule_with_nobody_to_ask(self):
        self.db.rules.add('tool', 'allow', tool='kit_network')
        self.db.rules.add('site', 'allow', tool='kit_site', site='example.org')
        calls = [call('kit_network', url='https://example.org'), call('kit_site', url='https://example.org/a')]
        task = self.commanded([piece(calls=calls), done()], [piece('Both.'), done()], names=('kit_network', 'kit_site'))
        self.assertEqual(self.ended(task['id']), [('kit_network', 'ok', None), ('kit_site', 'ok', None)])
        self.assertEqual([self.ours(event)['allowedBy'] for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT)],
                         ['rule', 'rule'])

    def test_a_window_may_send_neither_field(self):
        for field, value in (('canAnswer', True), ('yes', ['paid'])):
            params = send_params(self.settings(), 'Fetch it.', tool_names=['kit_network'])
            params['metadata'][rec.EXT][field] = value
            with self.subTest(field=field), self.assertRaises(InvalidParamsError) as raised:
                self.engine.send(params)
            self.assertEqual(raised.exception.message, f'{field}: only a command may send {field}')

    def test_the_kit_s_write_tool_is_refused_in_a_chat_with_the_pointer_to_agents(self):
        task = self.turn([piece(calls=[call('kit_write', key='a', lines=['x'])]), done()], [piece('Agents, then.'), done()],
                         names=('kit_write',))
        self.assertEqual(self.ended(task['id']), [('kit_write', 'refused', 'chat')])
        self.assertIn('Agents section', self.given()[-1]['content'])
        self.assertEqual(self.kit['kit_write'].calls, [])

    def test_an_approval_in_the_middle_of_a_turn_lets_the_loop_go_on(self):
        task = self.turn([piece(calls=[call('kit_read', key='a')]), done()],
                         [piece(calls=[call('kit_network', url='https://example.org')]), done(4, 2)],
                         names=('kit_read', 'kit_network'))
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        item, = self.closing(task['id'])['outcome']['interrupts']
        self.assertEqual((item['reason'], self.ours(item)['tool']), (ev.APPROVAL, 'kit_network'))
        self.script.append(answering(piece('Both seen.'), done()))
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.kit['kit_network'].calls, [{'url': 'https://example.org'}])
        self.assertEqual(len(self.calls), 3)
        self.assertEqual([m['role'] for m in self.given()], ['user', 'assistant', 'tool', 'assistant', 'tool'])
        wire_checked(self, self.given())
        self.assertWellFormed(task['id'])

    def test_a_question_in_a_chat_and_its_result_say_what_was_put_in_and_the_model_is_told_no_more(self):
        task = self.turn([piece(calls=[call('kit_store', kind='text', text='https://example.org/a')]), done()],
                         [piece(calls=[call('kit_network', url='{{text#1}}')]), done()],
                         names=('kit_store', 'kit_network'))
        item, = self.closing(task['id'])['outcome']['interrupts']
        entry, = self.ours(item)['putIn']
        self.assertEqual((entry['handle'], entry['characters'], entry['count']), ('text#1', 21, 1))
        self.script.append(answering(piece('Seen.'), done()))
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.ours(self.stored_of(task['id'], ev.TOOL_CALL_RESULT)[-1])['putIn'], [entry])
        self.assertNotIn('put in for', self.given()[-1]['content'])
        self.assertWellFormed(task['id'])

    def test_a_no_with_a_message_is_read_by_the_model_which_answers(self):
        task = self.turn([piece(calls=[call('kit_network', url='https://example.org')]), done()], names=('kit_network',))
        self.script.append(answering(piece('As you wish.'), done()))
        task = self.respond(task['id'], ('reject_once', 'Not that site'))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.given()[-1]['content'],
                         'The user did not allow the call to kit_network, so it was not run. They said: Not that site')
        self.assertEqual(self.kit['kit_network'].calls, [])

    def test_walking_away_from_a_question_ends_the_turn_without_asking_the_model(self):
        task = self.turn([piece('Fetching.', calls=[call('kit_network', url='https://example.org')]), done()],
                         names=('kit_network',))
        task = self.respond(task['id'], None)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.ended(task['id']), [('kit_network', 'refused', 'unanswered')])
        self.assertIs(self.ours(self.closing(task['id']))['unanswered'], True)
        artifact, = [item['artifactUpdate']['artifact'] for item in self.changes(task['id']) if 'artifactUpdate' in item]
        self.assertEqual(artifact['parts'], [rec.text_part('Fetching.')])
        self.assertWellFormed(task['id'])

    def test_a_restart_while_a_call_waits_runs_it_once_after_the_answer(self):
        task = self.turn([piece(calls=[call('kit_network', url='https://example.org')]), done()], names=('kit_network',))
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.restart()
        self.assertEqual(self.state(task['id']), rec.AUTH_REQUIRED)
        self.script.append(answering(piece('Fetched.'), done()))
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.kit['kit_network'].calls, [{'url': 'https://example.org'}])
        self.assertEqual(self.ended(task['id']), [('kit_network', 'ok', None)])
        self.assertWellFormed(task['id'])

    def test_a_stop_during_a_call_ends_the_turn_and_leaves_nothing_running(self):
        waiting = self.kit['kit_wait']
        self.script.append(answering(piece('Waiting.', calls=[bare('kit_wait')]), done(5, 1)))
        task = self.send(tool_names=['kit_wait'])
        self.assertTrue(waiting.reached.wait(WAIT))
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        self.assertTrue(waiting.stopped.wait(WAIT))
        self.assertEqual(self.ended(task['id']), [('kit_wait', 'cancelled', None)])
        self.assertEqual(self.closing(task['id'])['usage'], [ev.token_usage('ollama', 'one', 5, 1)])
        self.assertWellFormed(task['id'])
        self.made('Never mind', task['contextId'], tool_names=['kit_wait'])
        self.assertEqual(self.given()[1:], [
            {'role': 'assistant', 'content': 'Waiting.', 'tool_calls': [bare('kit_wait')]},
            {'role': 'tool', 'content': CANCELLED, 'tool_name': 'kit_wait'},
            {'role': 'user', 'content': 'Never mind'}])

    def test_the_limit_of_tool_calls_counts_in_a_chat_and_is_asked_about(self):
        self.db.settings.set('limits.max_tool_calls', 1)
        two = [call('kit_read', key='a'), call('kit_read', key='b')]
        task = self.turn([piece(calls=two), done()])
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        item, = self.closing(task['id'])['outcome']['interrupts']
        self.assertEqual(item['reason'], ev.LIMIT)
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}])
        self.script.append(answering(piece('Both.'), done()))
        task = self.respond(task['id'], 'limit_raise')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}, {'key': 'b'}])
        # Finished: the turn completes, the limit named, and the model is not asked again.
        task = self.turn([piece('Again.', calls=two), done()], context_id=task['contextId'])
        asked = len(self.calls)
        task = self.respond(task['id'], 'limit_finish')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), asked)
        self.assertEqual(self.ours(self.closing(task['id']))['limit'], {'key': 'limits.max_tool_calls', 'value': 1})
        self.assertEqual(self.ended(task['id']), [('kit_read', 'ok', None), ('kit_read', 'refused', 'limit')])
        self.assertWellFormed(task['id'])

    def test_the_user_s_calls_do_not_count_toward_the_limit(self):
        self.db.settings.set('limits.max_tool_calls', 1)
        task = self.turn([piece(calls=[call(), call(city='York'), call('kit_read', key='a')]), done()],
                         settings=self.settings(tools=[WEATHER]))
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}])


class LoopRecordTests(LoopCase):
    """The record's tools of Tureen's, what refuses them, and what the model reads of calls it could not make."""

    def test_the_names_go_with_the_record_and_both_kinds_of_tool_are_offered(self):
        record = request_record(self.settings(tools=[WEATHER]), tool_names=['kit_read', 'view_image'])
        self.assertEqual(record['toolNames'], ['kit_read', 'view_image'])
        self.assertEqual(chat_run.tool_names_of(record), ['kit_read', 'view_image'])
        self.assertNotIn('toolNames', request_record(self.settings()))
        kind = ChatKind(self.context)
        offered = kind.tools(record)
        self.assertEqual([tool['name'] for tool in offered], ['get_weather', 'kit_read', 'view_image'])
        self.assertEqual(openai_tool(offered[1]), self.context.tools.tool_set(['kit_read']).wire_tools()[0])
        self.assertIsNone(kind.tools(request_record(self.settings())))
        twice = dict(record, toolNames=['kit_read', 'kit_read'])
        for bad in (twice, dict(record, toolNames=[3]), dict(record, toolNames='kit_read')):
            with self.subTest(bad=bad), self.assertRaises(InvalidParamsError):
                self.engine.send({'message': test_engine.user('Hi'), 'configuration': {'returnImmediately': True},
                                  'metadata': {rec.EXT: bad}})

    def test_an_unknown_name_and_one_a_manual_tool_also_has_are_refused_at_start(self):
        manual = dict(WEATHER, function=dict(WEATHER['function'], name='kit_read'))
        for names, settings, said in (
                (['kit_none'], self.settings(), 'There is no tool named kit_none.'),
                (['kit_read'], self.settings(tools=[manual]),
                 'A manual tool has the name of one of Tureen’s tools: kit_read.')):
            with self.subTest(said=said):
                task = self.send(settings=settings, tool_names=names)
                done_ = self.reach(task['id'], rec.REJECTED)
                self.assertEqual(''.join(part.get('text', '') for part in done_['status']['message']['parts']), said)
        self.assertEqual(self.chat.call_count, 0)

    def test_a_malformed_call_is_not_sent_back_and_the_model_reads_why(self):
        bad = {'function': {'name': 'kit_read', 'arguments': 'not an object'}}
        task = self.turn([piece('Trying.', calls=[bad, call('kit_read', key='a')]), done()],
                         [piece('Fixed.', calls=[call('kit_read', key='b')]), done()], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.ended(task['id'])[0], ('kit_read', 'invalid', 'malformed'))
        words = ('A tool call to kit_read in your reply could not be read, so it was not run: a call needs the name of '
                 'one of the tools and its arguments as a JSON object.')
        second = self.calls[1]['messages']
        self.assertEqual(second, [
            {'role': 'user', 'content': 'Look it up.'},
            {'role': 'assistant', 'content': 'Trying.', 'tool_calls': [call('kit_read', key='a')]},
            {'role': 'tool', 'content': 'kit_read ran\n{"tool":"kit_read","arguments":{"key":"a"}}',
             'tool_name': 'kit_read'},
            {'role': 'user', 'content': words}])
        wire_checked(self, second)
        wire_checked(self, self.given())
        # A reply that is nothing but such a call is left out, and the model reads why all the same: joined to the
        # user's message before it, as two user messages in a row are never sent for a note.
        task = self.turn([piece(calls=[{'function': {'name': '', 'arguments': {}}}]), done()],
                         [piece('Sorry.'), done()], prompt='Again')
        self.assertEqual(self.given(), [{'role': 'user', 'content': 'Again\n\nA tool call in your reply could not be '
                                         'read, so it was not run: a call needs the name of one of the tools and its '
                                         'arguments as a JSON object.'}])
        wire_checked(self, self.given())

    def test_a_handle_from_an_earlier_round_is_put_into_a_later_call(self):
        task = self.turn([piece(calls=[call('kit_store', kind='text', text='Blue light scatters.')]), done()],
                         [piece(calls=[call('kit_take', prompt='{{text#1}}')]), done()], [piece('Taken.'), done()],
                         names=('kit_store', 'kit_take'))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.kit['kit_take'].calls, [{'prompt': 'Blue light scatters.'}])
        # The model reads its call as it wrote it.
        self.assertEqual(self.given()[3]['tool_calls'], [call('kit_take', prompt='{{text#1}}')])

    def test_view_image_shows_a_model_that_sees_the_image_after_the_results(self):
        stored = call('kit_store', kind='image', data=GIF, media_type='image/gif')
        task = self.turn([piece(calls=[stored]), done()],
                         [piece(calls=[call('view_image', image={'ref': 'image#1'})]), done()],
                         [piece('A picture.'), done()], names=('kit_store', 'view_image'))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.ended(task['id']), [('kit_store', 'ok', None), ('view_image', 'ok', None)])
        last = self.given()
        self.assertEqual(last[-2]['role'], 'tool')
        self.assertEqual(last[-1], {'role': 'user', 'content': 'The image image#1, from view_image.', 'images': [GIF]})
        wire_checked(self, last)
        # The next turn reads it again from its artifact.
        self.turn([piece('Still.'), done()], prompt='And?', context_id=task['contextId'])
        self.assertEqual(self.given()[-3:], [last[-1], {'role': 'assistant', 'content': 'A picture.'},
                                             {'role': 'user', 'content': 'And?'}])

    def test_view_image_refuses_a_model_that_cannot_see(self):
        stored = call('kit_store', kind='image', data=GIF, media_type='image/gif')
        task = self.turn([piece(calls=[stored]), done()],
                         [piece(calls=[call('view_image', image={'ref': 'image#1'})]), done()],
                         [piece('Blind.'), done()], names=('kit_store', 'view_image'), settings=self.settings('seeless'))
        self.assertEqual(self.ended(task['id'])[1], ('view_image', 'error', None))
        self.assertEqual(self.given()[-1]['content'], 'The model seeless cannot see images, so it cannot view image#1.')
        self.assertFalse(any('images' in message for message in self.given()))

    def test_usage_and_cost_add_the_model_s_turns_and_the_tools_each_once(self):
        task = self.turn([piece(calls=[bare('kit_counted')]), done(10, 5)],
                         [piece(calls=[call('kit_network', url='https://example.org')]), done(20, 7)],
                         names=('kit_counted', 'kit_network'))
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        waited = self.closing(task['id'])
        first = ev.add_usage([ev.token_usage('ollama', 'one', 30, 12)], [ev.token_usage('ollama', 'other', 3, 4)])
        self.assertEqual(waited['usage'], first)
        self.assertEqual(self.ours(waited)['cost'], ev.cost(0.25))
        self.script.append(answering(piece('Done.'), done(40, 9)))
        task = self.respond(task['id'], 'allow_once')
        closing = self.closing(task['id'])
        self.assertEqual(closing['usage'], [ev.token_usage('ollama', 'one', 40, 9)])
        self.assertNotIn('cost', self.ours(closing))
        whole = self.tree(task['id'])['fields']
        self.assertEqual(whole['usage'], ev.add_usage(first, [ev.token_usage('ollama', 'one', 40, 9)]))
        self.assertEqual(whole['figures']['cost'], ev.cost(0.25))

    def test_the_next_turn_sends_the_earlier_turn_s_calls_as_they_were(self):
        task = self.turn([piece('Looking.', calls=[READ_CALL]), done()], [piece('Blue.'), done()])
        self.turn([piece('Still blue.'), done()], prompt='And now?', context_id=task['contextId'])
        self.assertEqual(self.given(), [
            {'role': 'user', 'content': 'Look it up.'},
            {'role': 'assistant', 'content': 'Looking.', 'tool_calls': [READ_CALL]},
            {'role': 'tool', 'content': READ_WORDS, 'tool_name': 'kit_read', 'tool_call_id': 'call_1'},
            {'role': 'assistant', 'content': 'Blue.'},
            {'role': 'user', 'content': 'And now?'}])
        wire_checked(self, self.given())

    def test_a_tool_call_tureen_runs_is_walk_through_ten(self):
        walk = walks.engine_tool_call()
        self.script.append(answering(piece('Let me fetch it.'), piece(calls=[call('kit_network', url='https://example.org')]),
                                     done()))
        task = self.send('What does example.org say?', settings=RequestSettings(target=ModelTarget('a41d', None,
                                                                                                  'qwen3.5:0.8b')),
                         tool_names=['kit_network'])
        reader = Reader(self.engine, task['id'])
        self.reach(task['id'], rec.AUTH_REQUIRED)
        self.script.append(answering(piece('It says hello,'), piece(' in a page.'), done()))
        self.respond(task['id'], 'allow_once')
        self.reach(task['id'], rec.COMPLETED)
        reader.wait()
        self.assertEqual(comparable([event for _s, event in reader.events()]), comparable(walk.stream()))
        self.assertEqual(spoken([event for _s, event in reader.events()]), spoken(walk.stream()))
        self.assertEqual([state for _g, state in walk.states],
                         [(item.get('statusUpdate') or item['task'])['status']['state'] for item in self.changes(task['id'])
                          if 'statusUpdate' in item or 'task' in item])
        for _s, event in walk.events:
            validate_event(event)
        StreamOrder(walk.thread_id).check_all(walk.stream())
        self.assertEqual(self.given()[-1], {'role': 'tool', 'content': walks.FETCHED, 'tool_name': 'kit_network'})
        self.assertWellFormed(task['id'])


class CutReasoningTests(unittest.TestCase):
    """The one rule every kind that asks a chat model reads (WP-241): a reply of reasoning alone cut off at its
    length, and whether its reasoning holds a model's own tool-call markers as text."""

    def test_the_rule_as_a_table(self):
        def reply(text='', thought='', calls=()):
            return types.SimpleNamespace(text=text, thought=thought, calls=list(calls))
        cut, stop = {'done_reason': 'length'}, {'done_reason': 'stop'}
        for name, given, last, found in (
                ('text', reply('Blue.'), stop, None),
                ('text, cut', reply('Blue'), cut, None),
                ('calls', reply(calls=[call()]), cut, None),
                ('calls and reasoning, cut', reply(thought='Hmm.', calls=[call()]), cut, None),
                ('reasoning alone, not cut', reply(thought='Hmm.'), stop, None),
                ('reasoning alone, no reason given', reply(thought='Hmm.'), {}, None),
                ('reasoning alone, cut', reply(thought='Hmm.'), cut, False),
                ('the same with <tool_call>', reply(thought='Then <tool_call>{"name": "shell"}</tool_call>'), cut,
                 True),
                ('the same with <function=', reply(thought='Then <function=shell>ls</function>'), cut, True),
                ('the stored run\'s second turn', reply(thought=REPLAYED), cut, True),
                ('nothing at all, cut', reply(), cut, None),
                ('reasoning and text, cut', reply('Blue', 'Hmm.'), cut, None),
                ('reasoning and spaces, cut', reply('  ', 'Hmm.'), cut, None),
                # A host that may give its reasoning's summary empty counts the tokens it reasoned with (WP-244).
                ('no reasoning text, its tokens counted, cut', reply(), dict(cut, eval_reasoning_count=40), False),
                ('no reasoning text, none counted, cut', reply(), dict(cut, eval_reasoning_count=0), None),
                ('a count that is no number', reply(), dict(cut, eval_reasoning_count='40'), None),
                ('reasoning tokens counted, not cut', reply(), dict(stop, eval_reasoning_count=40), None),
                ('reasoning tokens counted and text, cut', reply('Blue'), dict(cut, eval_reasoning_count=40), None),
                ('reasoning tokens counted and a call, cut', reply(calls=[call()]), dict(cut, eval_reasoning_count=40),
                 None),
                ('reasoning text and tokens counted, cut', reply(thought='Then <function=shell>'),
                 dict(cut, eval_reasoning_count=40), True)):
            with self.subTest(name):
                self.assertIs(chat_run.cut_reasoning(given, last), found)
        # `said_nothing` keeps its three answers for it: unsaid, not reasoned, no failure.
        self.assertEqual(chat_run.said_nothing(reply(thought='Hmm.'), dict(cut, eval_count=9), False, 'Local'),
                         (True, False, None))
        self.assertEqual(chat_run.said_nothing(reply(), dict(cut, eval_count=9, eval_reasoning_count=9), False, 'Local'),
                         (True, False, None))
        # Nothing at all and nothing reasoned is still an empty reply.
        self.assertEqual(chat_run.said_nothing(reply(), dict(cut, eval_count=9, eval_reasoning_count=0), False,
                                               'Local')[2], 'Local sent an empty reply, though it counted 9 output tokens.')

    def test_the_words_of_the_four_kinds(self):
        self.assertEqual(chat_run.cut_reasoning_words(300, False), CUT_WORDS.format(300))
        self.assertEqual(chat_run.cut_reasoning_words(300, True), CUT_WORDS.format(300) + AS_TEXT)
        for cap in (None, 0, -1, -2, '300'):
            with self.subTest(cap=cap):
                self.assertEqual(chat_run.cut_reasoning_words(cap, False), HOST_CUT_WORDS)
        self.assertEqual(chat_run.cut_reasoning_words(None, True), HOST_CUT_WORDS + AS_TEXT)


class SmallModelTests(LoopCase):
    """What the loop takes from small local models (architecture.md): reasoning alone is asked again once, and an
    empty reply after output tokens is a failure that names the host."""

    def test_a_reply_with_reasoning_alone_is_asked_again_once(self):
        task = self.turn([piece('', 'The answer is blue.'), done()], [piece('Blue.'), done()], names=())
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.calls[1]['messages'], self.calls[0]['messages'])
        task = self.turn([piece('', 'Hmm.'), done()], [piece('', 'Hmm again.'), done()], prompt='Again', names=())
        self.assertEqual(task['status']['state'], rec.FAILED)
        self.assertEqual(self.closing(task['id'])['message'],
                         'The model gave only its reasoning, and no answer when asked again.')
        self.assertWellFormed(task['id'])

    def test_an_empty_reply_after_output_tokens_is_a_failure_naming_the_host(self):
        task = self.turn([piece(''), done(10, 30)], names=())
        self.assertEqual(task['status']['state'], rec.FAILED)
        self.assertEqual(self.closing(task['id'])['message'], 'Local sent an empty reply, though it counted 30 output tokens.')
        ended = self.ours(self.stored_of(task['id'], ev.TEXT_MESSAGE_END)[0])
        self.assertEqual(ended['status'], 'failed')
        # With no tokens counted, an empty reply stands, as before.
        task = self.turn([piece(''), done()], names=())
        self.assertEqual(task['status']['state'], rec.COMPLETED)

    def test_both_apply_inside_a_round(self):
        task = self.turn([piece(calls=[call('kit_read', key='a')]), done()], [piece('', 'Now what?'), done()],
                         [piece('Blue.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 3)

    def test_a_reply_of_spaces_is_a_reply_with_tools_or_without(self):
        for names in ((), ('kit_read',)):
            with self.subTest(names=names):
                task = self.turn([piece('  '), done(5, 3)], names=names)
                self.assertEqual(task['status']['state'], rec.COMPLETED)

    def test_reasoning_cut_off_at_its_length_fails_at_once_in_words_and_is_not_asked_again(self):
        # WP-241: the cap the request named in the words, or the host where it named none; the calls written as text
        # in the reasoning said, and none run.
        for names, options, thinking, words in (
                ((), None, 'Thinking on and', HOST_CUT_WORDS),
                (('kit_read',), {'num_predict': 300}, 'Thinking on and', CUT_WORDS.format(300)),
                (('kit_read',), {'num_predict': -1}, REPLAYED, HOST_CUT_WORDS + AS_TEXT),
                ((), {'num_predict': 4096}, REPLAYED, CUT_WORDS.format(4096) + AS_TEXT)):
            with self.subTest(names=names, options=options):
                asked = len(self.calls)
                settings = self.settings(options=options) if options else None
                task = self.turn(cut_reply(thinking, 64), names=names, settings=settings)
                self.assertEqual(task['status']['state'], rec.FAILED)
                self.assertEqual(len(self.calls), asked + 1)
                closing = self.closing(task['id'])
                self.assertEqual((closing['code'], closing['message']), ('length', words))
                end, = self.stored_of(task['id'], ev.TEXT_MESSAGE_END)
                self.assertEqual((self.ours(end)['status'], self.ours(end)['error'], self.ours(end)['doneReason']),
                                 ('failed', words, 'length'))
                self.assertEqual(self.stored_of(task['id'], ev.TOOL_CALL_START), [])
                self.assertEqual(self.kit['kit_read'].calls, [])
        # Reasoning and text, cut at its length, is an answer cut short, as it always was.
        task = self.turn([piece('Blue', 'Thinking'), dict(done(5, 64), done_reason='length')], names=())
        self.assertEqual(task['status']['state'], rec.COMPLETED)

    def test_a_reply_of_calls_alone_is_never_empty(self):
        task = self.turn([piece(calls=[call()]), done(5, 8)], names=(), settings=self.settings(tools=[WEATHER]))
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        task = self.turn([piece(calls=[call('kit_read', key='a')]), done(5, 8)], [piece('Read.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)


MALFORMED_WORDS = ('A tool call to kit_read in your reply could not be read, so it was not run: a call needs the name '
                   'of one of the tools and its arguments as a JSON object.')
UNANSWERED_NOTE = 'Stopped: a question about a tool call was not answered.'


class ReplayTests(LoopCase):
    """What a model is sent of the calls of earlier rounds and turns: from the log and the results, never as the host
    wrote them."""

    def test_calls_the_executor_ran_go_back_as_calls_however_the_host_wrote_them(self):
        as_text = {'function': {'name': 'kit_read', 'arguments': '{"key": "a"}'}}
        as_none = {'function': {'name': 'kit_counted', 'arguments': None}}
        odd_id = {'id': 5, 'function': {'name': 'kit_read', 'arguments': {'key': 'b'}}}
        task = self.turn([piece(calls=[as_text, as_none, odd_id]), done()], [piece('All three.'), done()],
                         names=('kit_read', 'kit_counted'))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}, {'key': 'b'}])
        self.assertEqual(self.kit['kit_counted'].calls, [{}])
        self.assertEqual([ending for _name, ending, _code in self.ended(task['id'])], ['ok'] * 3)
        given = self.given()
        self.assertEqual([m['role'] for m in given], ['user', 'assistant', 'tool', 'tool', 'tool'])
        sent = given[1]['tool_calls']
        self.assertEqual([one['function'] for one in sent], [{'name': 'kit_read', 'arguments': {'key': 'a'}},
                                                             {'name': 'kit_counted', 'arguments': {}},
                                                             {'name': 'kit_read', 'arguments': {'key': 'b'}}])
        self.assertNotIn('id', sent[0])
        self.assertNotIn('id', sent[1])
        self.assertTrue(sent[2]['id'].startswith('call_'))
        self.assertEqual(given[4]['tool_call_id'], sent[2]['id'])
        self.assertNotIn('tool_call_id', given[2])
        wire_checked(self, given)
        # The next turn sends them the same way.
        self.turn([piece('Again.'), done()], prompt='And?', context_id=task['contextId'])
        self.assertEqual(self.given()[1:5], given[1:5])
        wire_checked(self, self.given())

    def test_a_view_image_whose_artifact_is_gone_sends_no_words_about_it(self):
        stored = call('kit_store', kind='image', data=GIF, media_type='image/gif')
        task = self.turn([piece(calls=[stored]), done()],
                         [piece(calls=[call('view_image', image={'ref': 'image#1'})]), done()],
                         [piece('A picture.'), done()], names=('kit_store', 'view_image'))
        result = self.stored_of(task['id'], ev.TOOL_CALL_RESULT)[1]
        self.assertTrue(self.db.artifacts.remove(chat_run.parse_artifact_url(self.ours(result)['artifactUrl'])))
        self.turn([piece('Gone.'), done()], prompt='And?', context_id=task['contextId'])
        self.assertFalse(any(str(m['content']).startswith('The image ') for m in self.given()))
        self.assertEqual([m['role'] for m in self.given()],
                         ['user', 'assistant', 'tool', 'assistant', 'tool', 'assistant', 'user'])
        wire_checked(self, self.given())

    def test_a_note_left_at_the_end_of_a_turn_leads_the_next_message(self):
        self.db.settings.set('limits.chat_tool_rounds', 1)
        bad = {'function': {'name': 'kit_read', 'arguments': 'oops'}}
        task = self.turn([piece(calls=[call('kit_read', key='a')]), done()],
                         [piece('Over.', calls=[bad, call('kit_read', key='b')]), done()])
        self.assertEqual(self.ended(task['id'])[1:], [('kit_read', 'invalid', 'malformed'), ('kit_read', 'refused', 'rounds')])
        self.turn([piece('Fine.'), done()], prompt='Next', context_id=task['contextId'])
        self.assertEqual(self.given()[-1], {'role': 'user', 'content': f'{MALFORMED_WORDS}\n\nNext'})
        self.assertEqual(self.given()[-3]['tool_calls'], [call('kit_read', key='b')])
        wire_checked(self, self.given())

    def test_a_new_turn_waits_for_a_session_s_run_that_waits(self):
        task = self.turn([piece(calls=[call('kit_network', url='https://example.org')]), done()], names=('kit_network',))
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        with self.assertRaises(UnsupportedOperationError):
            self.send('Meanwhile', task['contextId'], tool_names=['kit_network'])


class EndingTests(LoopCase):
    """How a turn ends before its round is done, with the playground's calls of the reply and a note for a person."""

    def kept(self, task_id):
        end = [event for event in self.stored_of(task_id, ev.TEXT_MESSAGE_END) if 'manualCalls' in self.ours(event)]
        return [item['call'] for item in self.ours(end[-1])['manualCalls']]

    def written(self, task_id, name):
        """The starts of the calls named `name`: once each, and each with its check."""
        starts = [event for event in self.stored_of(task_id, ev.TOOL_CALL_START) if event['toolCallName'] == name]
        self.assertTrue(all('check' in self.ours(event) for event in starts))
        return starts

    def test_a_mixed_round_over_the_round_limit_writes_the_user_s_calls_refused(self):
        self.db.settings.set('limits.chat_tool_rounds', 1)
        task = self.turn([piece(calls=[call('kit_read', key='a')]), done()],
                         [piece('Both.', calls=[call(), call('kit_read', key='b')]), done()],
                         settings=self.settings(tools=[WEATHER]))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.ended(task['id']), [('kit_read', 'ok', None), ('get_weather', 'refused', 'rounds'),
                                                  ('kit_read', 'refused', 'rounds')])
        self.assertEqual(self.kept(task['id']), [call()])
        self.assertEqual(len(self.written(task['id'], 'get_weather')), 1)
        self.assertEqual(self.ours(self.closing(task['id']))['note'], 'Stopped after 1 round of tool calls.')
        self.turn([piece('Fine.'), done()], prompt='Next', context_id=task['contextId'])
        wire_checked(self, self.given())

    def test_a_mixed_round_at_a_limit_nobody_raised_writes_the_user_s_calls_refused(self):
        self.db.settings.set('limits.max_tool_calls', 1)
        task = self.turn([piece('Three.', calls=[call('kit_read', key='a'), call('kit_read', key='b'), call()]),
                          done()], settings=self.settings(tools=[WEATHER]))
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual(self.written(task['id'], 'get_weather'), [])
        task = self.respond(task['id'], 'limit_finish')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.ended(task['id']), [('kit_read', 'ok', None), ('kit_read', 'refused', 'limit'),
                                                  ('get_weather', 'refused', 'ended')])
        self.assertEqual(len(self.written(task['id'], 'get_weather')), 1)
        figures = self.ours(self.closing(task['id']))
        self.assertEqual((figures['limit'], figures['note']), ({'key': 'limits.max_tool_calls', 'value': 1}, 'Limit reached'))
        self.assertEqual(len(self.calls), 1)
        self.turn([piece('Fine.'), done()], prompt='Next', context_id=task['contextId'])
        wire_checked(self, self.given())

    def test_a_mixed_round_nobody_answered_writes_the_user_s_calls_refused(self):
        task = self.turn([piece('Both.', calls=[call('kit_network', url='https://example.org'), call()]), done()],
                         names=('kit_network',), settings=self.settings(tools=[WEATHER]))
        task = self.respond(task['id'], None)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.ended(task['id']), [('kit_network', 'refused', 'unanswered'),
                                                  ('get_weather', 'refused', 'ended')])
        self.assertEqual(len(self.written(task['id'], 'get_weather')), 1)
        figures = self.ours(self.closing(task['id']))
        self.assertEqual((figures['unanswered'], figures['note']), (True, UNANSWERED_NOTE))
        self.assertEqual(len(self.calls), 1)
        self.turn([piece('Fine.'), done()], prompt='Next', context_id=task['contextId'], names=('kit_network',),
                  settings=self.settings(tools=[WEATHER]))
        wire_checked(self, self.given())

    def test_an_approval_nobody_answered_ends_the_turn_though_its_round_ends_later(self):
        self.db.settings.set('limits.max_tool_calls', 1)
        four = [call('kit_read', key='a'), *(call('kit_network', url=f'https://{name}.example') for name in 'abc')]
        task = self.turn([piece('Four.', calls=four), done()], names=('kit_read', 'kit_network'))
        # Each question as it comes: the first call's approval left, the others allowed, the limit raised; till the
        # round ends, in a later stretch than the one the first was left in.
        for _ in range(8):
            if task['status']['state'] not in rec.WAITING:
                break
            entries = []
            for item in self.closing(task['id'])['outcome']['interrupts']:
                if item['reason'] == ev.LIMIT:
                    entries.append(ev.resume_entry(item['id'], payload={'optionId': 'limit_raise'}))
                elif self.starts(task['id'])[item['toolCallId']]['toolCallName'] == 'kit_network' and \
                        'a.example' in json.dumps(self.ours(self.starts(task['id'])[item['toolCallId']])['call']):
                    entries.append(ev.resume_entry(item['id'], ev.CANCELLED))
                else:
                    entries.append(ev.resume_entry(item['id'], payload={'optionId': 'allow_once'}))
            self.engine.send(test_engine.answer(task['id'], entries, int(self.task(task['id'])['generation'])))
            task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        stored = self.stored(task['id'])
        stretch_of, stretch = {}, 0
        for _s, event in stored:
            stretch += event['type'] == ev.RUN_STARTED
            if event['type'] == ev.TOOL_CALL_RESULT:
                stretch_of[self.ours(event).get('code')] = stretch
        self.assertLess(stretch_of['unanswered'], stretch)
        self.assertEqual(self.kit['kit_network'].calls, [{'url': 'https://b.example'}, {'url': 'https://c.example'}])
        self.assertEqual(len(self.calls), 1)
        self.assertIs(self.ours(self.closing(task['id']))['unanswered'], True)
        self.assertWellFormed(task['id'])


class HostTests(LoopCase):
    """The host is checked for Tureen's tools as for the playground's, and only once the model will be asked."""

    def test_a_host_that_cannot_call_tools_is_refused_with_tureen_s_tools_alone_as_with_the_playground_s(self):
        provider = type(self.context.connection(self.db.hosts.get_host('a41d')))
        cannot = patch.object(provider, 'capabilities', dataclasses.replace(provider.capabilities, tools=False))
        cannot.start()
        self.addCleanup(cannot.stop)
        refused = []
        for names, settings in ((('kit_read',), self.settings()), ((), self.settings(tools=[WEATHER]))):
            task = self.turn(names=names, settings=settings)
            self.assertEqual(task['status']['state'], rec.FAILED)
            refused.append(self.closing(task['id'])['message'])
        self.assertEqual(refused, ['Local does not support: Tool Calling.'] * 2)
        self.assertEqual(self.calls, [])
        task = self.turn([piece('Plain.'), done()], names=())
        self.assertEqual(task['status']['state'], rec.COMPLETED)

    def test_the_estimate_counts_tureen_s_tools(self):
        estimates = []
        for names in ((), ('kit_read', 'kit_network')):
            task = self.turn([piece('Hi.'), done()], names=names)
            end, = self.stored_of(task['id'], ev.TEXT_MESSAGE_END)
            estimates.append(self.ours(end)['contextEstimate']['parts']['tools_schema'])
        self.assertEqual(estimates[0], 0)
        self.assertGreater(estimates[1], 0)

    def test_an_approval_that_expires_while_the_host_is_down_ends_the_turn_unanswered(self):
        self.db.settings.set('approval.wait_seconds', 1)
        task = self.turn([piece('Fetching.', calls=[call('kit_network', url='https://example.org')]), done()],
                         names=('kit_network',))
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.host_down = True
        task = self.reach(task['id'], *rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        figures = self.ours(self.closing(task['id']))
        self.assertEqual((figures['unanswered'], figures['note']), (True, UNANSWERED_NOTE))
        self.assertEqual(self.ended(task['id']), [('kit_network', 'refused', 'unanswered')])
        self.assertEqual(len(self.calls), 1)

    def test_run_again_and_an_edit_keep_tureen_s_tools(self):
        task = self.turn([piece('Hi.'), done()], names=('kit_read', 'kit_network'))
        tree = self.tree(task['id'])
        self.assertEqual(chat_run.tool_names_in([tree]), ['kit_read', 'kit_network'])
        self.assertIsNone(chat_run.tool_names_in([]))
        for params in (regenerate_params(self.settings(), [tree], task['contextId']),
                       edit_params(self.settings(), [tree], 'Other', [], task['contextId'])):
            self.assertEqual(rec.read_send(params).request['toolNames'], ['kit_read', 'kit_network'])
        params = regenerate_params(self.settings(), [tree], task['contextId'], tool_names=[])
        self.assertNotIn('toolNames', rec.read_send(params).request)


class LoopCountTests(LoopCase):
    """What counts toward the limits, and from when."""

    def test_the_user_s_answered_calls_do_not_count_toward_the_limit_of_tool_calls(self):
        self.db.settings.set('limits.max_tool_calls', 1)
        task = self.turn([piece(calls=[call(), call(city='York')]), done()], settings=self.settings(tools=[WEATHER]))
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.script += [answering(piece(calls=[call('kit_read', key='a')]), done()), answering(piece('Done.'), done())]
        self.results(task, 'Rain', 'Sun')
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}])
        wire_checked(self, self.given())

    def test_a_session_may_lower_the_round_limit(self):
        first = self.turn([piece('Hi.'), done()])
        self.assertTrue(self.db.runs.set_session_settings(first['contextId'],
                                                         {'overrides': {'limits.chat_tool_rounds': 1}}))
        task = self.turn([piece(calls=[call('kit_read', key='a')]), done()],
                         [piece(calls=[call('kit_read', key='b')]), done()], context_id=first['contextId'])
        self.assertEqual(self.ended(task['id']), [('kit_read', 'ok', None), ('kit_read', 'refused', 'rounds')])
        self.assertEqual(self.ours(self.closing(task['id']))['limit'], {'key': 'limits.chat_tool_rounds', 'value': 1})

    def test_each_turn_counts_its_rounds_from_none(self):
        self.db.settings.set('limits.chat_tool_rounds', 1)
        task = self.turn([piece(calls=[call('kit_read', key='a')]), done()], [piece('One.'), done()])
        task = self.turn([piece(calls=[call('kit_read', key='b')]), done()], [piece('Two.'), done()],
                         context_id=task['contextId'])
        self.assertEqual(self.ended(task['id']), [('kit_read', 'ok', None)])
        self.assertNotIn('limit', self.ours(self.closing(task['id'])))

    def test_the_empty_reply_rule_applies_inside_a_round(self):
        task = self.turn([piece(calls=[call('kit_read', key='a')]), done()], [piece(''), done(5, 9)])
        self.assertEqual(task['status']['state'], rec.FAILED)
        self.assertEqual(self.closing(task['id'])['message'], 'Local sent an empty reply, though it counted 9 output tokens.')
        self.turn([piece('Next.'), done()], prompt='Next', context_id=task['contextId'])
        wire_checked(self, self.given())


class LoopStopTests(LoopCase):
    """A stop at each place a turn of rounds can be."""

    def test_a_stop_while_an_approval_waits_ends_the_turn(self):
        task = self.turn([piece(calls=[call('kit_network', url='https://example.org')]), done()], names=('kit_network',))
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        self.assertEqual(self.ended(task['id']), [('kit_network', 'cancelled', None)])
        self.assertWellFormed(task['id'])
        self.turn([piece('Fine.'), done()], prompt='Next', context_id=task['contextId'], names=('kit_network',))
        wire_checked(self, self.given())

    def test_a_stop_while_the_user_s_calls_wait_after_a_round_ends_the_turn(self):
        task = self.turn([piece(calls=[call('kit_read', key='a'), call()]), done()], settings=self.settings(tools=[WEATHER]))
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        self.assertEqual(self.ended(task['id']), [('kit_read', 'ok', None), ('get_weather', 'cancelled', None)])
        self.turn([piece('Fine.'), done()], prompt='Next', context_id=task['contextId'])
        self.assertEqual([m['role'] for m in self.given()], ['user', 'assistant', 'tool', 'tool', 'user'])
        wire_checked(self, self.given())

    def test_a_reply_stopped_while_it_calls_tureen_s_tools_checks_them_as_tureen_s(self):
        entered = threading.Event()
        self.script.append(waiting(entered, (piece('Let me', calls=[call('kit_read', key='a')]),)))
        task = self.send(tool_names=['kit_read'])
        self.assertTrue(entered.wait(WAIT))
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        end, = self.stored_of(task['id'], ev.TEXT_MESSAGE_END)
        round_ = self.ours(end)['toolRound']
        self.assertEqual((round_['state'], [check['status'] for check in round_['validation']]), ('incomplete', ['valid']))
        self.assertEqual(self.stored_of(task['id'], ev.TOOL_CALL_START), [])
        self.assertEqual(self.kit['kit_read'].calls, [])

    def test_the_thinking_of_an_ask_stopped_before_it_said_anything_is_not_the_reply_s_before(self):
        entered = threading.Event()
        self.script += [answering(piece('', 'First thought.', calls=[call('kit_read', key='a')]), done()),
                        waiting(entered, (piece('', 'Second thought.'),))]
        task = self.send(tool_names=['kit_read'])
        self.assertTrue(entered.wait(WAIT))
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        self.turn([piece('Fine.'), done()], prompt='Next', context_id=task['contextId'])
        self.assertEqual(self.given()[1]['thinking'], 'First thought.')
        self.assertEqual([m['role'] for m in self.given()], ['user', 'assistant', 'tool', 'user'])
        wire_checked(self, self.given())


# A turn left working when its process dies: its host streams a piece and waits.
CRASH = """
import sys, threading, time
from unittest.mock import patch
sys.path[:0] = [sys.argv[1], sys.argv[1] + '/tests']
from provider_fixture import provider_patch
from src.chat_run import send_params
from src.records import ModelTarget, RequestSettings
from src.runtime import Runtime

def chat(host=None, **kwargs):
    yield dict(message={'content': 'Half'}, done=False)
    time.sleep(1.2)  # the text so far is kept at most once a second
    yield dict(message={'content': ' a reply'}, done=False)
    threading.Event().wait(60)
provider_patch('chat', side_effect=chat).start()
import runner_home
runner_home.skills_of_a_child()
runtime = Runtime(sys.argv[2]).start()
patch.object(runtime.context.services.catalog, 'models', return_value=[('one', None)]).start()
patch.object(runtime.context.services.catalog, 'details', return_value=None).start()
host = runtime.context.storage.get_all_hosts()[0]
task = runtime.engine.send(send_params(RequestSettings(target=ModelTarget(host['id'], None, 'one')), 'Left working'))
print(task['id'], flush=True)
store = runtime.context.storage.db.runs
for _ in range(1000):
    if any(row['type'] == 'TEXT_MESSAGE_START' and row['content'] == 'Half a reply' for row in store.read_events(task['id'])):
        break
    time.sleep(0.01)
print('waiting', flush=True)
threading.Event().wait(60)
"""


def crashed(folder, script=CRASH, *args):
    """The task id of a turn left working in `folder` by a process that died while its host answered (or while
    `script`, given `args` after the folder, says it is left working: it prints the task's id, then 'waiting')."""
    process = subprocess.Popen([sys.executable, '-c', script, str(ROOT), folder, *args], cwd=ROOT,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    guard = threading.Timer(60, process.kill)
    guard.start()
    found = None
    try:
        for line in process.stdout:
            if kit.UUID.fullmatch(line.strip()):
                found = line.strip()
            elif found and line.strip() == 'waiting':
                break
        return found
    finally:
        process.kill()
        process.wait(10)
        guard.cancel()
        process.stdout.close()


class RestartTests(unittest.TestCase):
    def test_a_turn_working_when_its_process_dies_is_closed_as_failed_and_keeps_its_text(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-chat-')
        self.addCleanup(temp.cleanup)
        task_id = crashed(temp.name)
        self.assertIsNotNone(task_id)
        runtime = Runtime(temp.name).start()
        self.addCleanup(runtime.stop)
        self.assertEqual(runtime.engine.get_task({'id': task_id})['status']['state'], rec.FAILED)
        store = runtime.context.storage.db.runs
        rows = store.read_events(task_id)
        self.assertEqual((rows[-1]['type'], rows[-1]['event']['code']), (ev.RUN_ERROR, 'interrupted'))
        session = store.get_run(task_id)['session_id']
        self.assertEqual([(m['role'], m['content']) for m in store.context_messages(session)],
                         [('user', 'Left working'), ('assistant', 'Half a reply')])
        self.assertEqual(runtime.context.services.models.active, {})


# A turn whose call Tureen runs, answered, and running when its process dies: the answer's stretch is left working.
LOOP_CRASH = """
import sys, threading, time, uuid
from unittest.mock import patch
sys.path[:0] = [sys.argv[1], sys.argv[1] + '/tests']
from provider_fixture import provider_patch
from tool_kit import KitTool, _object
from src.chat_run import send_params
from src.engine import events as ev
from src.engine import records as rec
from src.records import ModelTarget, RequestSettings
from src.runtime import Runtime
from src.tools import NETWORK

class Hang(KitTool):
    name, title, risk_class, kind = 'kit_hang', 'Hang', NETWORK, None
    description = 'Hang until the process ends.'
    input_schema = _object({})

    def run(self, args, ctx, cancel):
        print('waiting', flush=True)
        threading.Event().wait(60)

def chat(host=None, **kwargs):
    yield dict(message={'content': 'Calling', 'tool_calls': [{'function': {'name': 'kit_hang', 'arguments': {}}}]},
               done=False)
    yield dict(message={'content': ''}, done=True, done_reason='stop')
provider_patch('chat', side_effect=chat).start()
import runner_home
runner_home.skills_of_a_child()
runtime = Runtime(sys.argv[2]).start()
runtime.context.tools.register('kit', [Hang()])
patch.object(runtime.context.services.catalog, 'models', return_value=[('one', {'capabilities': ['tools']})]).start()
host = runtime.context.storage.get_all_hosts()[0]
task = runtime.engine.send(send_params(RequestSettings(target=ModelTarget(host['id'], None, 'one')), 'Hang',
                                       tool_names=['kit_hang']))
print(task['id'], flush=True)
for _ in range(1000):
    found = runtime.engine.get_task({'id': task['id']})
    if found['status']['state'] == rec.AUTH_REQUIRED:
        break
    time.sleep(0.01)
store = runtime.context.storage.db.runs
item, = store.read_events(task['id'])[-1]['event']['outcome']['interrupts']
entries = [ev.resume_entry(item['id'], payload={'optionId': 'allow_once'})]
runtime.engine.send(rec.send_params(rec.resume_message(str(uuid.uuid4()), task['id'], entries),
                                    if_generation_match=int(found['generation'])))
threading.Event().wait(60)
"""


class LoopRestartTests(unittest.TestCase):
    def test_a_call_running_when_its_process_dies_has_a_result_and_the_next_context_is_whole(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-chat-')
        self.addCleanup(temp.cleanup)
        task_id = crashed(temp.name, LOOP_CRASH)
        self.assertIsNotNone(task_id)
        runtime = Runtime(temp.name).start()
        self.addCleanup(runtime.stop)
        self.assertEqual(runtime.engine.get_task({'id': task_id})['status']['state'], rec.FAILED)
        store = runtime.context.storage.db.runs
        events = [row['event'] for row in store.read_events(task_id)]
        start, = [event for event in events if event['type'] == ev.TOOL_CALL_START]
        result, = [event for event in events if event['type'] == ev.TOOL_CALL_RESULT]
        self.assertEqual((result['toolCallId'], result['content']), (start['toolCallId'], 'Interrupted'))
        self.assertEqual([event['type'] for event in events].count(ev.RUN_STARTED), 2)
        session = store.get_run(task_id)['session_id']
        messages, _retrieval = chat_run.context_of(store.context_details(session))
        self.assertEqual([m['role'] for m in messages], ['user', 'assistant', 'tool'])
        self.assertEqual(messages[2]['content'], 'Interrupted')
        wire_checked(self, messages)

    def test_a_call_with_no_result_in_an_older_log_is_answered_with_fixed_words(self):
        details = {'runs': {'r': rec.FAILED}, 'messages': [
            {'uid': 'u', 'run_id': 'r', 'position': 1, 'role': 'user', 'content': 'Go', 'tool_calls': None,
             'tool_call_id': None, 'artifacts': []},
            {'uid': 'm', 'run_id': 'r', 'position': 2, 'role': 'assistant', 'content': 'Calling', 'tool_call_id': None,
             'artifacts': [], 'tool_calls': [{'id': 'c', 'type': 'function',
                                              'function': {'name': 'kit_read', 'arguments': '{"key":"a"}'}}]}],
            'events': [{'run_id': 'r', 'stretch_id': 's', 'type': ev.TOOL_CALL_START, 'owner': None, 'call_id': 'c',
                        'name': 'kit_read', 'parent': 'm', 'content': None, 'message_id': None, 'role': None,
                        'code': None, 'ours': {'call': {'id': 'call_9', 'function': {'name': 'kit_read',
                                                                                    'arguments': {'key': 'a'}}}}}]}
        messages, _retrieval = chat_run.context_of(details)
        self.assertEqual(messages[2], {'role': 'tool', 'content': 'This call has no result.', 'tool_name': 'kit_read',
                                       'tool_call_id': 'call_9'})
        wire_checked(self, messages)


class SearchQuestionTests(unittest.TestCase):
    def test_a_question_the_executor_asked_is_not_the_chat_s_own_after_a_search(self):
        def asked(reason, asker=None):
            return {'id': 'i', 'reason': reason,
                    'metadata': {ev.TUREEN: {'asker': asker}} if asker else {}}
        self.assertTrue(asked_after_search([asked(ev.QUESTION)]))
        self.assertFalse(asked_after_search([asked(ev.QUESTION, 'executor')]))
        self.assertFalse(asked_after_search([asked(ev.APPROVAL), asked(ev.LIMIT)]))
        self.assertTrue(asked_after_search([asked(ev.QUESTION, 'executor'), asked(ev.QUESTION)]))
        self.assertFalse(asked_after_search([]))


class KindTests(unittest.TestCase):
    def test_the_kind_is_the_applications_and_registered_by_the_runtime(self):
        self.assertIn(ChatKind, APP_KINDS)
        self.assertEqual(ChatKind.name, 'chat')
        self.assertEqual(chat_run.chat_title('  A first line that is longer than thirty\nand more'),
                         'A first line that is longer th...')
        self.assertEqual(chat_run.chat_title('Short'), 'Short')
        self.assertIsNone(chat_run.chat_title('  '))


# The tests that cannot apply over the socket: the mark in each one's source, and why (see `engine_modes`).
EXCLUDED: dict = {}
engine_modes.over_socket(globals(), test_engine.EngineCase, EXCLUDED)


if __name__ == '__main__':
    unittest.main()
