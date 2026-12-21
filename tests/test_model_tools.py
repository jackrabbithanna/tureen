"""Tureen's tools that ask another model (`tools.tureen`): `generate_text`, `decide` and `generate_image`, as `tool` runs
and through the executor, against the test fixtures (hosts on a loopback port nothing listens on, whose provider calls
are patched), in process and over the socket. No provider is called."""
import base64
import copy
import json
import threading
import time
import unittest
import uuid
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

import engine_modes
import test_engine
import test_tool_executor as executor_tests
import test_tureen_tools as tureen_tests
from engine_kind import WAIT, until
from provider_fixture import provider_patch
from src import tool_run
from src.image_generation import image_parameters
from src.engine import events as ev
from src.engine import records as rec
from src.providers import OllamaProvider, ProviderError, RequestCancelled
from src.tools import PAID, READ, Risk, ToolContext, ToolError
from src.tools.executor import spent_by
from src.tools.types import RESULT_BYTES
from src.providers.transport import ANSWER, CONNECTION, STATUS, TIMEOUT
from src.tools.tureen import IMAGES as IMAGES_AT_MOST, REF, SAID, tureen_tools
from src import chat_run
from src.records import WireOptions
from src.tools import target as targets
from src.tools import tureen as tureen_module
from test_image_run import IMAGING
from test_tool_run import no_window

TUREEN = ev.TUREEN
FIXTURES = Path(__file__).parent / 'fixtures'
# The chat models every host lists, and what the catalogue knows of each.
LISTED = ('one', 'two', 'other', 'blind')
# A decision host's answer, with the cost a gateway reports beside its tokens.
DECIDED = json.loads((FIXTURES / 'systemone_ollama.json').read_text())
DECIDED['usage'] = dict(DECIDED['usage'], cost=0.5)
QUESTIONS = {'billing': {'type': 'noul', 'criteria': 'Is this about billing?'},
             'tone': {'type': 'choice', 'options': [{'name': 'angry'}, {'name': 'calm', 'description': 'Quiet'},
                                                    {'name': 'excited'}]},
             'urgency': {'type': 'score', 'levels': ['low', 'middle', 'high']}}
DECISION_MODELS = [{'name': 'seeing', 'capabilities': ['decision', 'vision']},
                   {'name': 'blind', 'capabilities': ['decision']}]
IMAGES = json.loads((FIXTURES / 'images_openrouter.json').read_text())['answer']
PNG = IMAGES['data'][0]['b64_json']
# Two images, the cost and tokens the host reported.
TWO = {'data': [{'b64_json': PNG}, {'b64_json': PNG}],
       'usage': {'prompt_tokens': 9, 'completion_tokens': 30, 'cost': 0.08}}
IMAGE_MODELS = [{'name': 'painter', 'capabilities': ['image'], 'image_parameters': {
    'aspect_ratio': {'type': 'enum', 'values': ['1:1', '16:9']}, 'n': {'type': 'range', 'min': 1, 'max': 4},
    'output_format': {'type': 'enum', 'values': ['png', 'webp']},
    'input_references': {'type': 'range', 'min': 0, 'max': 2}}}]
ORIGINAL = OllamaProvider.capabilities
# What must never be in a result, an error or a log: an address, a key, a secret.
SECRETS = ('127.0.0.1', 'http://', 'https://', 'hostname', 'credential', 'secret', 'api_key', 'apikey', 'embed:11434')


def ours(event):
    return (event.get('metadata') or {}).get(TUREEN) or {}


def piece(content):
    return {'message': {'content': content}, 'done': False}


def done(prompt=None, output=None):
    counts = {key: value for key, value in (('prompt_eval_count', prompt), ('eval_count', output)) if value is not None}
    return dict(message={'content': ''}, done=True, done_reason='stop', **counts)


class Patched:
    """The provider calls of every host replaced: `chat` answers from `script` (a function of the call's keywords
    yielding chunks, or `reply N`), `decide` and `generate_image` with the fixtures, the model lists likewise; image
    generation offered by the hosts; the chat catalogue answered. Every chat call is kept in `chats`."""

    def setUp(self):
        self.script: list = []
        self.chats: list = []
        for name, value in (('decide', DECIDED), ('list_decision_models', DECISION_MODELS),
                            ('generate_image', TWO), ('list_image_models', IMAGE_MODELS)):
            patcher = provider_patch(name, return_value=copy.deepcopy(value))
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)
        patcher = provider_patch('chat', side_effect=self.answer)
        self.chat = patcher.start()
        self.addCleanup(patcher.stop)
        capabilities = patch.object(OllamaProvider, 'capabilities', IMAGING)
        capabilities.start()
        self.addCleanup(capabilities.stop)
        super().setUp()
        self.addCleanup(lambda: until(lambda: self.runtime.context.services.models.active == {},
                                      message='a model is still held'))

    def answer(self, host=None, **kwargs):
        self.chats.append(dict(host=host.host_id, **{key: value for key, value in kwargs.items()
                                                       if key != 'cancellable'}))
        if self.script:
            return self.script.pop(0)(kwargs)
        return iter([piece(f'reply {len(self.chats)}'), done(5, 7)])

    def open(self):
        runtime = super().open()
        catalog = patch.object(runtime.context.services.catalog, 'models',
                               side_effect=lambda connection, cancel=None, refresh=False: [
                                   (name, {'capabilities': ['completion']} if name == 'blind' else
                                    {'capabilities': ['completion', 'vision']}) for name in LISTED])
        catalog.start()
        self.addCleanup(catalog.stop)
        return runtime


class ModelCase(Patched, tureen_tests.TureenCase):
    """`tool` runs of the model tools, the writer, judge and illustrator bound to the local host's models."""

    def open(self):
        runtime = super().open()
        settings = self.db.settings
        if settings.role('writer')['host_id'] is None:
            settings.bind_role('writer', 'a41d', 'one')
            settings.bind_role('judge', 'a41d', 'seeing')
            settings.bind_role('illustrator', 'a41d', 'painter')
        return runtime

    def asked_question(self, task_id):
        item, = self.asked(task_id)
        return item

    def all_logged(self, *tasks) -> str:
        """Every event of the runs, as one text."""
        return json.dumps([event for task in tasks for _s, event in self.stored(task['id'])]).lower()


class GenerateTextTests(ModelCase):
    def test_a_priced_model_s_reply_reports_its_cost_and_the_host_s_own_figure_comes_first(self):
        # WP-106: the tokens at the prices the model's details list, per token; what the host said, where it did.
        self.runtime.context.services.catalog.models.side_effect = lambda connection, cancel=None, refresh=False: [
            (name, {'capabilities': ['completion'], 'pricing': {'prompt': '0.001', 'completion': '0.002'}})
            for name in LISTED]
        task = self.in_session('generate_text', {'prompt': 'Hi'})
        self.assertAlmostEqual(self.result(task)['cost']['amount'], 5 * 0.001 + 7 * 0.002)
        self.script.append(lambda kwargs: iter([piece('Hi.'), dict(done(5, 7), cost=0.5)]))
        task = self.in_session('generate_text', {'prompt': 'Hi'})
        self.assertEqual(self.result(task)['cost'], ev.cost(0.5))
        logged = [ours(event) for _s, event in self.stored(task['id']) if event['type'] == ev.TOOL_CALL_RESULT]
        self.assertEqual(logged[-1]['cost'], ev.cost(0.5))

    def test_by_role_the_writer_s_model_is_asked_and_the_reply_is_stored_as_text_1(self):
        session = str(uuid.uuid4())
        task = self.in_session('generate_text', {'prompt': 'Name a bird.', 'system': 'Be brief.', 'temperature': 0.3,
                                                 'max_tokens': 50}, session)
        asked, = self.chats
        self.assertEqual((asked['host'], asked['model'], asked['tools']), ('a41d', 'one', None))
        self.assertEqual(asked['messages'], [{'role': 'system', 'content': 'Be brief.'},
                                             {'role': 'user', 'content': 'Name a bird.'}])
        self.assertEqual(asked['options'], {'temperature': 0.3, 'num_predict': 50})
        self.assertIsNone(asked['format'])
        result = self.result(task)
        usage = ev.token_usage('ollama', 'one', 5, 7)
        self.assertEqual((result['artifact'], result['host'], result['model'], result['usage']),
                         ('text#1', 'a41d', 'one', usage))
        self.assertEqual(result['text'], 'one on Local replied, stored as text#1:\nreply 1')
        self.assertNotIn('cost', result)
        stored = self.db.artifacts.find(session, 'text#1')
        self.assertEqual((stored['media_type'], self.db.artifacts.read(stored['id'])), ('text/plain', b'reply 1'))
        # The tokens are the run's, on the event that closes it; a local host is not asked about.
        finished = self.last(task['id'])
        self.assertEqual(finished['usage'], [usage])
        self.assertEqual(self.db.runs.get_run(task['id'])['usage'], [usage])
        logged, = [ours(event) for _s, event in self.stored(task['id']) if event['type'] == ev.TOOL_CALL_RESULT]
        self.assertEqual({key: logged.get(key) for key in ('ending', 'risk', 'allowedBy', 'host', 'model', 'usage')},
                         {'ending': 'ok', 'risk': READ, 'allowedBy': 'setting', 'host': 'a41d', 'model': 'one',
                          'usage': usage})
        self.assertEqual(finished['type'], ev.RUN_FINISHED)

    def test_a_named_model_by_host_id_name_or_short_name_wins_over_the_role(self):
        self.db.settings.set_short_name('b52e', 'router')
        for host, expected in (('a41d', 'a41d'), ('Local', 'a41d'), ('openrouter', 'b52e'), ('router', 'b52e')):
            with self.subTest(host=host):
                task = self.in_session('generate_text', {'prompt': 'Hi', 'role': 'writer',
                                                         'model': {'host': host, 'name': 'two'}})
                self.assertEqual((self.chats[-1]['host'], self.chats[-1]['model']), (expected, 'two'))
                self.assertEqual((self.result(task)['host'], self.result(task)['model']), (expected, 'two'))

    def test_with_a_schema_the_reply_is_checked_and_returned_as_structured_and_a_path_reaches_into_it(self):
        session = str(uuid.uuid4())
        schema = {'type': 'object', 'properties': {'title': {'type': 'string'}}, 'required': ['title']}
        self.script.append(lambda kwargs: iter([piece('{"title": "Owls'), piece(' at night"}'), done(3, 4)]))
        task = self.in_session('generate_text', {'prompt': 'A title, please.', 'schema': schema}, session)
        self.assertEqual(self.chats[-1]['format'], schema)
        result = self.result(task)
        self.assertEqual((result['structured'], result['artifact']), ({'title': 'Owls at night'}, 'text#1'))
        self.assertEqual(result['text'], 'one on Local replied with JSON that matches the schema, stored as text#1.'
                                         '\n{"title":"Owls at night"}')
        # A later call puts part of it in.
        self.in_session('generate_text', {'prompt': 'Illustrate: {{text#1.title}}'}, session)
        self.assertEqual(self.chats[-1]['messages'], [{'role': 'user', 'content': 'Illustrate: Owls at night'}])
        # A reply that is not an object is held under `value`.
        self.script.append(lambda kwargs: iter([piece('["a", "b"]'), done()]))
        task = self.in_session('generate_text', {'prompt': 'Two letters.', 'schema': {'type': 'array'}}, session)
        self.assertEqual(self.result(task)['structured'], {'value': ['a', 'b']})
        # A reply that does not match is an error naming the stored reply; one that is no JSON, likewise.
        for said, words in (('{"name": "Owls"}', "does not match the schema at /: 'title' is a required property."),
                            ('Owls at night', 'is not JSON: ')):
            with self.subTest(said=said):
                self.script.append(lambda kwargs, said=said: iter([piece(said), done()]))
                task = self.in_session('generate_text', {'prompt': 'A title.', 'schema': schema}, session, rec.FAILED)
                message, code, _figures = self.failed(task['id'])
                self.assertEqual(code, tool_run.ERROR)
                self.assertTrue(message.startswith('The reply of one on Local ' + words.split(':')[0]), message)
                handle = message.rsplit(' ', 1)[-1].rstrip('.')
                self.assertTrue(message.endswith(f'It is stored as {handle}.'), message)
                stored = self.db.artifacts.find(session, handle)
                self.assertEqual(self.db.artifacts.read(stored['id']).decode(), said)

    def test_images_are_sent_as_the_artifacts_bytes_and_a_model_that_cannot_see_is_refused_before_asking(self):
        session = str(uuid.uuid4())
        data = base64.b64decode(PNG)
        self.in_session('kit_store', {'kind': 'image', 'data': PNG, 'media_type': 'image/png'}, session)
        self.in_session('generate_text', {'prompt': 'What is it?', 'images': [{'ref': 'image#1'}]}, session)
        self.assertEqual(self.chats[-1]['messages'],
                         [{'role': 'user', 'content': 'What is it?', 'images': [base64.b64encode(data).decode()]}])
        asked = len(self.chats)
        task = self.in_session('generate_text', {'prompt': 'What is it?', 'images': [{'ref': 'image#1'}],
                                                 'model': {'host': 'Local', 'name': 'blind'}}, session, rec.FAILED)
        message, code, _figures = self.failed(task['id'])
        self.assertEqual(code, tool_run.ERROR)
        self.assertEqual(message, 'blind on Local cannot see images, so it cannot be sent 1 image.')
        self.assertEqual(len(self.chats), asked)
        # A text artifact is no image.
        self.in_session('kit_store', {'kind': 'text', 'text': 'a fox'}, session)
        task = self.in_session('generate_text', {'prompt': 'x', 'images': [{'ref': 'text#1'}]}, session, rec.FAILED)
        self.assertEqual(self.failed(task['id'])[0], 'text#1 is text/plain, not an image.')

    def test_an_empty_reply_a_failure_and_a_busy_model_are_errors_a_model_reads(self):
        self.script.append(lambda kwargs: iter([{'message': {'content': '', 'thinking': 'hmm'}, 'done': False},
                                                done(3, 9)]))
        task = self.in_session('generate_text', {'prompt': 'Hi'}, state=rec.FAILED)
        message, _code, _figures = self.failed(task['id'])
        self.assertEqual(message, 'one on Local gave an empty reply.')
        # What it used is the run's though it failed.
        self.assertEqual(self.last(task['id'])['usage'], [ev.token_usage('ollama', 'one', 3, 9)])
        # One that ended at its token limit with no text was cut, not empty: while reasoning, and without.
        for thinking, spent in (('hmm', ', having spent them on reasoning'), ('', '')):
            with self.subTest(thinking=thinking):
                self.script.append(lambda kwargs, thinking=thinking: iter([
                    {'message': {'content': ' ', 'thinking': thinking}, 'done': False},
                    dict(done(3, 60), done_reason='length')]))
                task = self.in_session('generate_text', {'prompt': 'Hi', 'max_tokens': 60}, state=rec.FAILED)
                self.assertEqual(self.failed(task['id'])[0],
                                 'The reply of one on Local was cut: it reached its token limit before it gave any '
                                 f'text{spent}. A larger max_tokens leaves it room to answer.')

        def broken(kwargs):
            yield piece('Half')
            raise ProviderError('The model stopped answering.')
        self.script.append(broken)
        task = self.in_session('generate_text', {'prompt': 'Hi'}, state=rec.FAILED)
        self.assertEqual(self.failed(task['id'])[0], 'one on Local failed: The model stopped answering.')
        connection = self.runtime.context.connection(self.db.hosts.get_host('a41d'))
        models = self.runtime.context.services.models
        self.assertTrue(models.reserve(connection, 'one'))
        try:
            task = self.in_session('generate_text', {'prompt': 'Hi'}, state=rec.FAILED)
        finally:
            models.release(connection, 'one')
        self.assertEqual(self.failed(task['id'])[0], 'one on Local is being loaded, unloaded or deleted, so it cannot '
                                                     'be asked now. Try again later.')

    def test_a_stop_while_the_model_answers_ends_the_run_cancelled_and_frees_the_model(self):
        reached = threading.Event()

        def stalled(kwargs):
            yield piece('Once')
            reached.set()
            until(lambda: kwargs['cancellable'].is_cancelled(), message='the request was never stopped')
            raise RequestCancelled()
        self.script.append(stalled)
        task = self.engine.send(tool_run.send_params('generate_text', {'prompt': 'A story.'}))
        self.assertTrue(reached.wait(WAIT))
        models = self.runtime.context.services.models
        self.assertTrue(models.active)  # held while it answers
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        until(lambda: not [thread for thread in threading.enumerate() if thread.name == 'TureenTool generate_text'])
        until(lambda: models.active == {})
        call, = self.tool_calls(task['id'])
        self.assertEqual(call['fields']['ending'], 'cancelled')

    def test_an_invalid_schema_is_an_error_and_no_model_is_asked(self):
        self.chat.side_effect = AssertionError('the model was asked')
        for schema, words in (({'type': 'nonsense'}, 'The schema is not a valid JSON Schema: '),
                              ({'$ref': '#/$defs/missing'}, 'The schema refers to ')):
            with self.subTest(schema=schema):
                task = self.in_session('generate_text', {'prompt': 'Hi', 'schema': schema}, state=rec.FAILED)
                message, code, _figures = self.failed(task['id'])
                self.assertEqual(code, tool_run.ERROR)
                self.assertTrue(message.startswith(words), message)
        self.assertEqual(self.chats, [])

    def test_a_large_json_reply_is_read_as_its_summary_and_where_the_whole_is(self):
        session = str(uuid.uuid4())
        items = [f'item number {number}' for number in range(2000)]
        self.script.append(lambda kwargs: iter([piece(json.dumps({'items': items})), done(1, 2)]))
        task = self.in_session('generate_text', {'prompt': 'A long list.', 'schema': {'type': 'object'}}, session)
        text = self.result(task)['text']
        self.assertLessEqual(len(text.encode('utf-8')), RESULT_BYTES)
        self.assertTrue(text.startswith('one on Local replied with JSON that matches the schema, stored as text#1.\n'
                                        'The structured result ('), text)
        self.assertIn('It is stored whole as text#1: write {{text#1}}', text)
        self.assertNotIn('item number 1999', text)
        # The whole is there, and a path reaches into it.
        self.in_session('generate_text', {'prompt': 'Last: {{text#1.items[1999]}}'}, session)
        self.assertEqual(self.chats[-1]['messages'][-1]['content'], 'Last: item number 1999')


class ResolveTests(ModelCase):
    """The four steps: a named model, allowed or not; a role's binding; no binding."""

    def refused(self, arguments, name='generate_text', profile='tab'):
        task = self.in_session(name, arguments, state=rec.FAILED, profile=profile)
        return self.failed(task['id'])[:2]

    def test_a_named_model_not_allowed_is_the_policy_s_refusal_and_nothing_is_asked(self):
        self.db.settings.remove_allowed_model('tab')
        self.db.settings.add_allowed_model('tab', 'a41d', 'one')
        message, code = self.refused({'prompt': 'Hi', 'model': {'host': 'OpenRouter', 'name': 'two'}})
        self.assertEqual(code, tool_run.REFUSED)
        self.assertEqual(message, 'The model two is not among the allowed models, so generate_text may not use it. '
                                  'list_models lists the models this run may use.')
        # A model its host lists (`painter`, for generate_image: a name it does not list is looked for, WP-276).
        for name, arguments, model in (('decide', {'state': 'x', 'questions': QUESTIONS}, 'seeing'),
                                       ('generate_image', {'prompt': 'x'}, 'painter')):
            with self.subTest(name=name):
                arguments = dict(arguments, model={'host': 'b52e', 'name': model})
                self.assertEqual(self.refused(arguments, name)[1], tool_run.REFUSED)
        self.assertEqual((self.chats, self.decide.call_count, self.generate_image.call_count), ([], 0, 0))

    def test_a_role_with_no_binding_an_unknown_role_or_host_and_a_role_of_another_kind_are_errors(self):
        # A role with no binding is an error where nobody can be asked (a command that cannot answer); a window asks
        # (`RoleQuestionTests`).
        settings = self.db.settings
        settings.unbind_role('writer')
        settings.add_role('critic', 'decision')
        self.db.hosts.add_host('c63f', 'local', 'http://127.0.0.1:9', False)  # a second "Local", case aside
        cases = (
            ({'prompt': 'Hi'}, 'The role writer is not bound to a model this run may use. Name a model instead, as '
                               '{"host": host, "name": name}; list_models with kind "chat" lists the models this run '
                               'may use.'),
            ({'prompt': 'Hi', 'role': 'poet'}, 'There is no role named poet. The chat roles are: orchestrator, planner, writer.'),
            ({'prompt': 'Hi', 'role': 'judge'}, 'The role judge is for decision models, not chat models. '
                                                'generate_text takes a chat role, such as writer.'),
            ({'prompt': 'Hi', 'model': {'host': 'Elsewhere', 'name': 'one'}},
             'There is no host named Elsewhere. The hosts this run may use are: '),
            ({'prompt': 'Hi', 'model': {'host': 'LOCAL', 'name': 'one'}},
             'More than one host is named LOCAL. Name one by its id: '))
        for arguments, words in cases:
            with self.subTest(arguments=arguments):
                message, code = self.refused(arguments, profile='cli')
                self.assertEqual(code, tool_run.ERROR)
                self.assertTrue(message.startswith(words), message)
        self.assertIn('a41d', self.refused({'prompt': 'Hi', 'model': {'host': 'LOCAL', 'name': 'one'}})[0])
        # The decision roles, for decide.
        message, _code = self.refused({'state': 'x', 'questions': QUESTIONS, 'role': 'poet'}, 'decide')
        self.assertEqual(message, 'There is no role named poet. The decision roles are: judge, critic.')
        self.assertEqual(self.chats, [])

    def test_a_role_bound_to_a_model_the_run_may_not_use_counts_as_unbound(self):
        self.db.settings.remove_allowed_model('cli')
        self.db.settings.add_allowed_model('cli', 'b52e')
        message, code = self.refused({'prompt': 'Hi'}, profile='cli')
        self.assertEqual(code, tool_run.ERROR)
        self.assertTrue(message.startswith('The role writer is not bound to a model this run may use.'), message)
        self.assertEqual(self.chats, [])

    def test_an_unknown_host_names_only_the_hosts_this_run_may_use(self):
        settings = self.db.settings
        settings.remove_allowed_model('tab')
        settings.add_allowed_model('tab', 'a41d', 'one')
        arguments = {'prompt': 'Hi', 'model': {'host': 'Elsewhere', 'name': 'one'}}
        self.assertEqual(self.refused(arguments)[0], 'There is no host named Elsewhere. The hosts this run may use '
                                                     'are: Local.')
        settings.remove_allowed_model('tab', 'a41d', 'one')
        settings.add_allowed_model('tab', 'a41d', 'gone')  # a model no longer listed, or never: still Local's
        self.assertEqual(self.refused(arguments)[0], 'There is no host named Elsewhere. The hosts this run may use '
                                                     'are: Local.')
        settings.remove_allowed_model('tab', 'a41d', 'gone')
        self.assertEqual(self.refused(arguments)[0], 'There is no host named Elsewhere. The hosts this run may use '
                                                     'are: none.')

    def sent(self, name, arguments, roles, session=None):
        """A `tool` run whose request carries its own layer of role bindings."""
        record = dict(tool_run.request_record(name, arguments), roles=roles)
        params = rec.send_params(tool_run.request_message(name, session or str(uuid.uuid4())), record)
        return self.reach(self.engine.send(params)['id'], rec.COMPLETED)

    def test_a_request_s_binding_wins_and_list_models_names_the_same_roles(self):
        roles = {'writer': {'hostId': 'b52e', 'model': 'other'}}
        self.sent('generate_text', {'prompt': 'Hi'}, roles)
        self.assertEqual((self.chats[-1]['host'], self.chats[-1]['model']), ('b52e', 'other'))
        with provider_patch('list_models', return_value=[{'name': name} for name in LISTED]):
            listed = tureen_tests.flat(self.result(self.sent('list_models', {}, roles))['structured'])
            plain = tureen_tests.flat(self.result(self.in_session('list_models', {}))['structured'])
        bound = {(model['hostId'], model['name']): model['roles'] for model in listed if model['roles']}
        self.assertEqual(bound, {('b52e', 'other'): ['writer']})
        self.assertEqual({(model['hostId'], model['name']): model['roles'] for model in plain if model['roles']},
                         {('a41d', 'one'): ['writer']})

    def test_decision_and_image_models_are_listed_grouped_by_host_with_what_they_take(self):
        self.db.settings.remove_allowed_model('tab')
        self.db.settings.add_allowed_model('tab', 'a41d')
        decision = self.result(self.in_session('list_models', {'kind': 'decision', 'query': 'SEE'}))
        self.assertEqual(decision['structured'], {'kind': 'decision', 'count': 1, 'listed': 1, 'hosts': [
            {'host': 'Local', 'hostId': 'a41d', 'paid': False, 'count': 1, 'models': [
                {'name': 'seeing', 'roles': ['judge'], 'images': True, 'questionTypes': ['noul', 'choice', 'score'],
                 'questionLimit': 64}]}]})
        self.assertTrue(decision['text'].startswith('1 decision model whose name holds see may be used.\n'))
        image = self.result(self.in_session('list_models', {'kind': 'image', 'host': 'local'}))['structured']
        self.assertEqual((image['count'], image['listed'], [host['host'] for host in image['hosts']]),
                         (1, 1, ['Local']))
        painter, = image['hosts'][0]['models']
        self.assertEqual((painter['name'], painter['roles']), ('painter', ['illustrator']))
        self.assertEqual(painter['settings'],
                         json.loads(json.dumps(asdict(image_parameters(IMAGING, IMAGE_MODELS[0])))))
        self.assertTrue(painter['settings'])

    def test_a_session_s_binding_wins_over_the_table_s(self):
        session = str(uuid.uuid4())
        self.in_session('generate_text', {'prompt': 'Hi'}, session)  # makes the session
        self.db.runs.set_session_settings(session, {'roles': {'writer': {'hostId': 'b52e', 'model': 'other'}}})
        self.in_session('generate_text', {'prompt': 'Hi'}, session)
        self.assertEqual((self.chats[-1]['host'], self.chats[-1]['model']), ('b52e', 'other'))


class RoleQuestionTests(ModelCase):
    """A role with no model the run may use, where somebody can be asked: the run asks which (`tureen:question`),
    checks the answer as it arrives, and keeps it for the run (from the log) or for the session too."""

    def setUp(self):
        super().setUp()
        self.db.settings.unbind_role('writer')

    def choose(self, task_id, host_id, model, remember='run'):
        item, = self.asked(task_id)
        payload = {'hostId': host_id, 'model': model, 'remember': remember}
        return self.engine.send(test_engine.answer(task_id, [ev.resume_entry(item['id'], payload=payload)]))

    def test_an_unbound_role_asks_which_model_and_the_answer_runs_the_call_for_this_run_alone(self):
        session = str(uuid.uuid4())
        task = self.in_session('generate_text', {'prompt': 'Hi'}, session, state=rec.INPUT_REQUIRED)
        item = self.asked_question(task['id'])
        self.assertEqual(item['reason'], ev.QUESTION)
        self.assertEqual(item['message'], 'The role writer has no model. Choose one for Generate Text.')
        self.assertEqual({key: ours(item)[key] for key in ('asker', 'question', 'role', 'roleKind', 'tool')},
                         {'asker': 'executor', 'question': 'role', 'role': 'writer', 'roleKind': 'chat',
                          'tool': 'generate_text'})
        self.assertEqual(item['responseSchema']['required'], ['hostId', 'model', 'remember'])
        self.assertTrue(item['toolCallId'])
        self.assertEqual(self.chats, [])
        # The answer must fit the schema: an option is no choice of a model.
        with self.assertRaises(Exception):
            self.respond(task['id'], 'allow_once')
        self.choose(task['id'], 'a41d', 'one')
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual([(one['host'], one['model']) for one in self.chats], [('a41d', 'one')])
        # Kept for that run alone: neither the session nor the table has it, and the next run asks again.
        self.assertIsNone(self.db.settings.role('writer')['host_id'])
        self.assertNotIn('roles', self.db.runs.get_session(session)['settings'])
        self.in_session('generate_text', {'prompt': 'Hi'}, session, state=rec.INPUT_REQUIRED)

    def test_a_model_chosen_for_the_session_is_kept_in_its_settings_and_used_by_its_next_run(self):
        session = str(uuid.uuid4())
        changed = []
        self.engine.listen_sessions(changed.append)
        task = self.in_session('generate_text', {'prompt': 'Hi'}, session, state=rec.INPUT_REQUIRED)
        self.choose(task['id'], 'b52e', 'two', 'session')
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(self.db.runs.get_session(session)['settings']['roles'],
                         {'writer': {'hostId': 'b52e', 'model': 'two'}})
        until(lambda: {'contextIds': [session]} in changed, WAIT)
        self.in_session('generate_text', {'prompt': 'Again'}, session)
        self.assertEqual([(one['host'], one['model']) for one in self.chats], [('b52e', 'two'), ('b52e', 'two')])
        self.assertIsNone(self.db.settings.role('writer')['host_id'])

    def test_a_model_the_run_may_not_use_or_a_host_there_is_not_is_refused_in_words_and_the_call_not_run(self):
        self.db.settings.remove_allowed_model('tab')
        self.db.settings.add_allowed_model('tab', 'a41d', 'one')
        task = self.in_session('generate_text', {'prompt': 'Hi'}, state=rec.INPUT_REQUIRED)
        self.choose(task['id'], 'b52e', 'two', 'session')
        self.reach(task['id'], rec.FAILED)
        message, code, _figures = self.failed(task['id'])
        self.assertEqual((message, code), ('two on OpenRouter, chosen for the role writer, is not among the models '
                                           'this run may use. So generate_text was not run.', tool_run.REFUSED))
        task = self.in_session('generate_text', {'prompt': 'Hi'}, state=rec.INPUT_REQUIRED)
        self.choose(task['id'], 'c63f', 'one')
        self.reach(task['id'], rec.FAILED)
        self.assertEqual(self.failed(task['id'])[0], 'The host chosen for the role writer does not exist. So '
                                                     'generate_text was not run.')
        self.assertEqual(self.chats, [])

    def test_a_model_of_another_kind_is_refused_where_the_host_s_list_is_held(self):
        catalog = self.runtime.context.services.catalog
        task = self.in_session('generate_text', {'prompt': 'Hi'}, state=rec.INPUT_REQUIRED)
        with patch.object(catalog, 'cached_list', side_effect=lambda _c, kind: ['one'] if kind == 'models' else None):
            self.choose(task['id'], 'a41d', 'painter')
            self.reach(task['id'], rec.FAILED)
        self.assertEqual(self.failed(task['id'])[0], 'painter on Local is not a chat model, so the role writer cannot '
                                                     'use it. So generate_text was not run.')

    def test_a_question_walked_away_from_ends_unanswered(self):
        task = self.in_session('generate_text', {'prompt': 'Hi'}, state=rec.INPUT_REQUIRED)
        self.respond(task['id'], None)
        self.reach(task['id'], rec.FAILED)
        self.assertEqual(self.failed(task['id'])[:2], ('Nobody chose a model for the role writer, so generate_text was '
                                                       'not run.', tool_run.UNANSWERED))
        self.assertEqual(self.chats, [])

    def test_with_nobody_to_ask_it_stays_the_error_and_a_command_is_not_asked(self):
        for profile in ('mcp', 'cli'):
            with self.subTest(profile=profile):
                self.db.settings.add_allowed_model('mcp')
                task = self.in_session('generate_text', {'prompt': 'Hi'}, state=rec.FAILED, profile=profile)
                self.assertTrue(self.failed(task['id'])[0].startswith('The role writer is not bound to a model'))
        task = self.command('generate_text', {'prompt': 'Hi'}, rec.FAILED, can_answer=True)
        self.assertEqual(self.failed(task['id'])[1], tool_run.ERROR)

    def test_a_choice_for_the_run_is_read_from_the_log_after_a_restart(self):
        self.db.settings.set_paid('b52e', True)
        task = self.in_session('generate_text', {'prompt': 'Hi'}, state=rec.INPUT_REQUIRED)
        self.choose(task['id'], 'b52e', 'two')
        # The paid host is asked about next; the engine restarts while the question waits.
        self.reach(task['id'], rec.AUTH_REQUIRED)
        self.restart()
        self.respond(task['id'], 'allow_once')
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual([(one['host'], one['model']) for one in self.chats], [('b52e', 'two')])


class PaidTests(ModelCase):
    """A paid host asks; a local one does not; what runs is what was checked, and what was asked about."""

    def setUp(self):
        super().setUp()
        self.db.settings.set_paid('b52e', True)

    def test_a_paid_host_asks_and_always_writes_a_rule_for_the_tool_host_and_model(self):
        arguments = {'prompt': 'Hi', 'model': {'host': 'OpenRouter', 'name': 'two'}}
        task = self.in_session('generate_text', arguments, state=rec.AUTH_REQUIRED)
        item = self.asked_question(task['id'])
        self.assertEqual(item['message'], 'Allow Generate Text to use two on OpenRouter?')
        self.assertEqual({key: ours(item)[key] for key in ('tool', 'risk', 'hostId', 'model')},
                         {'tool': 'generate_text', 'risk': PAID, 'hostId': 'b52e', 'model': 'two'})
        self.assertEqual(self.chats, [])  # nothing is asked of the host before the answer
        self.respond(task['id'], 'allow_always')
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual([(one['host'], one['model']) for one in self.chats], [('b52e', 'two')])
        rule, = self.db.rules.rules()
        self.assertEqual({key: rule[key] for key in ('kind', 'effect', 'tool', 'host_id', 'model')},
                         {'kind': 'tool', 'effect': 'allow', 'tool': 'generate_text', 'host_id': 'b52e', 'model': 'two'})
        # The rule covers the next call, and not another model.
        self.in_session('generate_text', arguments)
        self.in_session('generate_text', {'prompt': 'Hi', 'model': {'host': 'b52e', 'name': 'other'}},
                        state=rec.AUTH_REQUIRED)

    def test_the_call_a_command_typed_on_a_paid_host_runs_unasked_and_a_local_host_is_not_asked_about(self):
        task = self.command('decide', {'state': 'x', 'questions': QUESTIONS, 'model': {'host': 'b52e', 'name': 'seeing'}})
        self.assertEqual({key: ours(self.stored(task['id'])[-2][1])[key] for key in ('allowedBy', 'risk')},
                         {'allowedBy': 'typed', 'risk': PAID})
        self.assertEqual(self.decide.call_count, 1)
        # Still refused: a model the run may not use, and a call over the limit; nothing is asked of the host.
        paid = {'prompt': 'Hi', 'model': {'host': 'OpenRouter', 'name': 'two'}}
        task = self.command('generate_text', paid, rec.FAILED, allowed_models=[{'hostId': 'a41d', 'model': None}])
        self.assertEqual(self.failed(task['id'])[:2],
                         ('The model two is not among the allowed models, so generate_text may not use it. list_models '
                          'lists the models this run may use.', tool_run.REFUSED))
        self.db.settings.set('limits.max_tool_calls', 0, profile='cli')
        task = self.command('generate_text', paid, rec.FAILED)
        self.assertEqual(self.failed(task['id'])[1], tool_run.LIMIT)
        self.assertEqual(self.chats, [])
        self.db.settings.clear('limits.max_tool_calls', profile='cli')
        # An outside MCP client's call is never typed: allowed the model, it is refused with nobody to ask, and
        # nothing is asked of the host.
        self.db.settings.add_allowed_model('mcp', 'b52e', 'seeing')
        with no_window(self.engine):
            task = self.in_session('decide', {'state': 'x', 'questions': QUESTIONS,
                                              'model': {'host': 'b52e', 'name': 'seeing'}}, state=rec.FAILED,
                                   profile='mcp')
        self.assertEqual(self.failed(task['id'])[1], tool_run.NOBODY)
        self.assertEqual(self.decide.call_count, 1)
        for profile in ('tab', 'cli'):
            with self.subTest(profile=profile):
                self.in_session('decide', {'state': 'x', 'questions': QUESTIONS}, profile=profile)

    def test_a_binding_changed_between_the_check_and_the_run_does_not_change_what_runs(self):
        tool = self.product('generate_text')
        original = tool.risk

        def risk(args, ctx):
            found = original(args, ctx)
            self.db.settings.bind_role('writer', 'b52e', 'two')  # after the check, before the run
            return found
        with patch.object(tool, 'risk', side_effect=risk):
            task = self.in_session('generate_text', {'prompt': 'Hi'})
        self.assertEqual([(one['host'], one['model']) for one in self.chats], [('a41d', 'one')])
        self.assertEqual(self.result(task)['host'], 'a41d')

    def test_a_binding_changed_while_its_approval_waits_is_asked_about_again_and_never_runs_unasked(self):
        settings = self.db.settings
        settings.bind_role('writer', 'b52e', 'two')
        task = self.in_session('generate_text', {'prompt': 'Hi'}, state=rec.AUTH_REQUIRED)
        self.assertEqual(ours(self.asked_question(task['id']))['model'], 'two')
        settings.bind_role('writer', 'b52e', 'other')
        self.respond(task['id'], 'allow_once')
        self.reach(task['id'], rec.AUTH_REQUIRED)
        item = self.asked_question(task['id'])
        self.assertEqual((item['message'], ours(item)['model']), ('Allow Generate Text to use other on OpenRouter?',
                                                                  'other'))
        self.assertEqual(self.chats, [])
        self.respond(task['id'], 'allow_once')
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual([(one['host'], one['model']) for one in self.chats], [('b52e', 'other')])

    def test_a_host_deleted_between_the_check_and_the_run_is_an_error_and_nothing_is_asked(self):
        tool = self.product('generate_text')
        original = tool.run

        def run(args, ctx, cancel):
            self.db.hosts.delete_host('b52e')  # after the policy's check, before the tool runs
            return original(args, ctx, cancel)
        with patch.object(tool, 'run', side_effect=run):
            task = self.in_session('generate_text', {'prompt': 'Hi', 'model': {'host': 'b52e', 'name': 'two'}},
                                   state=rec.AUTH_REQUIRED)
            self.respond(task['id'], 'allow_once')
            self.reach(task['id'], rec.FAILED)
        self.assertEqual(self.failed(task['id'])[:2], ('The host of two no longer exists.', tool_run.ERROR))
        self.assertEqual(self.chats, [])

    def test_a_run_waiting_across_a_restart_runs_the_model_it_showed(self):
        task = self.in_session('generate_image', {'prompt': 'An owl.', 'model': {'host': 'b52e', 'name': 'painter'}},
                               state=rec.AUTH_REQUIRED)
        self.restart()
        self.respond(task['id'], 'allow_once')
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(self.generate_image.call_args.args[1:3], ('painter', 'An owl.'))
        self.assertEqual(self.generate_image.call_args.args[0].host_id, 'b52e')
        self.assertEqual(self.result(task)['host'], 'b52e')


class DecideTests(ModelCase):
    def test_a_model_the_host_does_not_list_as_a_decision_model_is_refused_before_any_question(self):
        self.db.settings.set_paid('b52e', True)  # a call that runs would be asked about first
        catalog = self.runtime.context.services.catalog
        arguments = {'state': 'x', 'questions': QUESTIONS, 'model': {'host': 'OpenRouter', 'name': 'two'}}
        held = {'decision_models': ['blind', 'seeing']}
        with patch.object(catalog, 'cached_list', side_effect=lambda _c, kind: held.get(kind)):
            task = self.in_session('decide', arguments, state=rec.FAILED)
        message, code, _figures = self.failed(task['id'])
        self.assertEqual((message, code), ('two on OpenRouter is not a decision model, so decide cannot ask it. The '
                                           'decision models of OpenRouter are: blind, seeing.', tool_run.ERROR))
        self.assertEqual(self.decide.call_count, 0)
        # A list not held, or held empty, is not known: the call is asked about, and then the host is asked.
        for listed in (None, []):
            with self.subTest(listed=listed), patch.object(catalog, 'cached_list', return_value=listed):
                task = self.in_session('decide', arguments, state=rec.AUTH_REQUIRED)
                self.respond(task['id'], 'allow_once')
                self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(self.decide.call_count, 2)

    def test_the_judge_answers_and_the_answers_are_stored_as_decision_1_with_their_cost_and_tokens(self):
        session = str(uuid.uuid4())
        task = self.in_session('decide', {'state': 'The invoice was charged twice.', 'questions': QUESTIONS},
                               session)
        args = self.decide.call_args
        self.assertEqual(args.args[0].host_id, 'a41d')
        self.assertEqual(args.args[1:3], ('seeing', 'The invoice was charged twice.'))
        asked = args.args[3]
        self.assertEqual(asked['billing'], {'type': 'noul', 'instructions': 'Is this about billing?'})
        self.assertEqual(asked['tone']['criteria'], {'angry': None, 'calm': 'Quiet', 'excited': None})
        result = self.result(task)
        answers = result['structured']['answers']
        self.assertEqual((answers['billing']['type'], answers['billing']['answer']),
                         ('noul', DECIDED['answers']['billing']['noul']))
        self.assertEqual((answers['tone']['type'], answers['tone']['answer']), ('choice', 'calm'))
        self.assertEqual(answers['urgency']['confidence'], DECIDED['answers']['urgency']['confidence'])
        self.assertEqual(result['structured']['model'], 'd3')
        self.assertEqual((result['artifact'], result['host'], result['model']), ('decision#1', 'a41d', 'seeing'))
        self.assertEqual(result['cost'], {'amount': 0.5, 'currency': 'USD'})
        usage = ev.token_usage('ollama', 'd3', 449, 0)
        self.assertEqual(result['usage'], usage)
        self.assertEqual(result['text'].split('\n')[0], 'seeing on Local answered 3 questions, stored as decision#1.')
        stored = self.db.artifacts.find(session, 'decision#1')
        self.assertEqual(json.loads(self.db.artifacts.read(stored['id'])), result['structured'])
        finished = self.last(task['id'])
        self.assertEqual((finished['usage'], ours(finished)['cost']), ([usage], {'amount': 0.5, 'currency': 'USD'}))
        # A later call reaches one answer by its path.
        self.in_session('generate_text', {'prompt': 'Tone: {{decision#1.answers.tone.answer}}'}, session)
        self.assertEqual(self.chats[-1]['messages'][-1]['content'], 'Tone: calm')

    def test_images_go_to_a_model_that_takes_them_and_one_that_does_not_says_so(self):
        session = str(uuid.uuid4())
        self.in_session('kit_store', {'kind': 'image', 'data': PNG, 'media_type': 'image/png'}, session)
        self.in_session('decide', {'state': 'x', 'questions': {'q': {'type': 'noul'}}, 'images': [{'ref': 'image#1'}]},
                        session)
        self.assertEqual(len(self.decide.call_args.kwargs['images']), 1)
        task = self.in_session('decide', {'state': 'x', 'questions': {'q': {'type': 'noul'}},
                                          'images': [{'ref': 'image#1'}], 'model': {'host': 'Local', 'name': 'blind'}},
                               session, rec.FAILED)
        self.assertEqual(self.failed(task['id'])[0], 'blind on Local cannot see images, so it cannot be sent 1 image.')
        self.assertEqual(self.decide.call_count, 1)

    def test_the_host_failing_is_an_error_and_no_cost_is_counted(self):
        self.decide.side_effect = ProviderError('down')
        task = self.in_session('decide', {'state': 'x', 'questions': QUESTIONS}, state=rec.FAILED)
        message, code, figures = self.failed(task['id'])
        self.assertEqual((message, code), ('seeing on Local failed: down', tool_run.ERROR))
        self.assertNotIn('cost', figures)
        self.assertIsNone(self.last(task['id']).get('usage'))
        call, = [ours(event) for _s, event in self.stored(task['id']) if event['type'] == ev.TOOL_CALL_RESULT]
        self.assertNotIn('cost', call)

    def test_an_answer_that_cannot_be_stored_still_carries_its_cost_and_tokens(self):
        from src.engine.run import Stopped

        def stopped(kind, **kwargs):
            raise Stopped()
        made = self.product('decide').run({'state': 'x', 'questions': QUESTIONS}, ToolContext(
            risk=Risk(READ, host_id='a41d', model='seeing'), store_artifact=stopped), None)
        self.assertEqual(made.error, 'seeing on Local answered, but the answer could not be stored, so it is lost.')
        self.assertEqual((made.host, made.model, made.cost, made.usage, made.artifact),
                         ('a41d', 'seeing', 0.5, ev.token_usage('ollama', 'd3', 449, 0), None))

    def test_a_stop_between_the_answer_and_the_store_ends_cancelled_and_frees_the_model(self):
        tool = self.product('decide')
        original, made = tool.run, []
        answered = threading.Event()

        def deciding(*args, cancellable=None, **kwargs):
            answered.set()
            until(lambda: cancellable.is_cancelled(), message='the request was never stopped')
            return copy.deepcopy(DECIDED)  # the host answered all the same

        def run(args, ctx, cancel):
            made.append(original(args, ctx, cancel))
            return made[-1]
        self.decide.side_effect = deciding
        with patch.object(tool, 'run', side_effect=run):
            task = self.engine.send(tool_run.send_params('decide', {'state': 'x', 'questions': QUESTIONS}))
            self.assertTrue(answered.wait(WAIT))
            self.engine.cancel_task({'id': task['id']})
            self.reach(task['id'], rec.CANCELED)
            until(lambda: made, message='the tool never ended')
        result, = made
        self.assertTrue(result.error.endswith('the answer could not be stored, so it is lost.'), result.error)
        self.assertEqual((result.cost, result.usage), (0.5, ev.token_usage('ollama', 'd3', 449, 0)))
        # The run is stopped: nothing the executor writes after a stop is kept, so the tool's result, and its cost,
        # is not logged; the engine closes the call as stopped.
        logged, = [event for _s, event in self.stored(task['id']) if event['type'] == ev.TOOL_CALL_RESULT]
        self.assertEqual((logged['content'], ours(logged)), ('Stopped', {'origin': 'engine', 'ending': 'cancelled'}))
        call, = self.tool_calls(task['id'])
        self.assertEqual(call['fields']['ending'], 'cancelled')
        until(lambda: not [thread for thread in threading.enumerate() if thread.name == 'TureenTool decide'])
        until(lambda: self.runtime.context.services.models.active == {})

    def test_a_stop_while_the_model_decides_ends_the_run_cancelled_and_frees_the_model(self):
        reached = threading.Event()

        def stalled(*args, cancellable=None, **kwargs):
            reached.set()
            until(lambda: cancellable.is_cancelled(), message='the request was never stopped')
            raise RequestCancelled()
        self.decide.side_effect = stalled
        task = self.engine.send(tool_run.send_params('decide', {'state': 'x', 'questions': QUESTIONS}))
        self.assertTrue(reached.wait(WAIT))
        models = self.runtime.context.services.models
        self.assertTrue(models.active)
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        until(lambda: not [thread for thread in threading.enumerate() if thread.name == 'TureenTool decide'])
        until(lambda: models.active == {})
        call, = self.tool_calls(task['id'])
        self.assertEqual(call['fields']['ending'], 'cancelled')


class GenerateImageTests(ModelCase):
    def test_each_image_is_stored_with_its_bytes_and_the_first_is_the_result_s_artifact(self):
        session = str(uuid.uuid4())
        self.in_session('kit_store', {'kind': 'image', 'data': PNG, 'media_type': 'image/png'}, session)
        task = self.in_session('generate_image', {'prompt': 'Two owls.', 'count': 2, 'aspect_ratio': '16:9',
                                                  'references': [{'ref': 'image#1'}]}, session)
        args = self.generate_image.call_args
        self.assertEqual(args.args[1:], ('painter', 'Two owls.', {'n': 2, 'aspect_ratio': '16:9',
                                                                  'output_format': 'png'}))
        self.assertEqual(len(args.kwargs['references']), 1)
        result = self.result(task)
        self.assertEqual(result['structured'], {'images': ['image#2', 'image#3']})
        self.assertEqual((result['artifact'], result['host'], result['model']), ('image#2', 'a41d', 'painter'))
        self.assertEqual(result['cost'], {'amount': 0.08, 'currency': 'USD'})
        self.assertEqual(result['usage'], ev.token_usage('ollama', 'painter', 9, 30))
        self.assertEqual(result['text'].split('\n')[0], 'painter on Local made 2 images, stored as image#2, image#3. '
                                                        'Pass one on as {"ref": "image#2"}.')
        for handle in ('image#2', 'image#3'):
            stored = self.db.artifacts.find(session, handle)
            self.assertEqual((stored['media_type'], self.db.artifacts.read(stored['id'])),
                             ('image/png', base64.b64decode(PNG)))
        self.assertNotIn(PNG, json.dumps([event for _s, event in self.stored(task['id'])]))
        self.assertNotIn('content', result)

    def test_a_host_type_that_makes_no_images_an_unknown_setting_and_an_answer_with_none_are_errors(self):
        with patch.object(OllamaProvider, 'capabilities', ORIGINAL):
            task = self.in_session('generate_image', {'prompt': 'An owl.'}, state=rec.FAILED)
        self.assertTrue(self.failed(task['id'])[0].startswith('painter on Local cannot make this image: '))
        task = self.in_session('generate_image', {'prompt': 'An owl.', 'options': {'quality': 'high'}},
                               state=rec.FAILED)
        self.assertEqual(self.failed(task['id'])[0], 'painter on Local cannot make this image: This model does not '
                                                     'take the setting Quality.')
        task = self.in_session('generate_image', {'prompt': 'x', 'count': 2, 'options': {'n': 3}}, state=rec.FAILED)
        self.assertEqual(self.failed(task['id'])[0], 'The setting n is given twice, as count and in options.')
        self.assertEqual(self.generate_image.call_count, 0)
        self.generate_image.return_value = {'choices': [{'message': {'content': 'I cannot draw.'}}],
                                            'usage': {'cost': 0.01}}
        task = self.in_session('generate_image', {'prompt': 'An owl.'}, state=rec.FAILED)
        message, _code, figures = self.failed(task['id'])
        self.assertEqual(message, 'painter on Local answered without an image. It wrote: I cannot draw.')
        self.assertEqual(figures['cost'], {'amount': 0.01, 'currency': 'USD'})

    def test_the_second_image_failing_to_store_is_an_error_with_the_cost_and_the_first_handle(self):
        stored = []

        def store(kind, **kwargs):
            if stored:
                raise OSError('No space left on device: /data/tureen/artifacts')
            stored.append(kwargs)
            return 'image#4'
        with self.assertLogs('src.tools.tureen', 'WARNING'):
            made = self.product('generate_image').run({'prompt': 'Two owls.', 'count': 2}, ToolContext(
                risk=Risk(READ, host_id='a41d', model='painter'), store_artifact=store), None)
        self.assertEqual(made.error, 'painter on Local answered, but only image#4 could be stored; the rest of its '
                                     'answer is lost.')
        self.assertEqual((made.artifact, made.host, made.model, made.cost, made.usage),
                         ('image#4', 'a41d', 'painter', 0.08, ev.token_usage('ollama', 'painter', 9, 30)))
        self.assertEqual(stored[0]['media_type'], 'image/png')

    def test_a_stop_while_the_image_is_made_ends_the_run_cancelled_and_frees_the_model(self):
        reached = threading.Event()

        def stalled(*args, cancellable=None, **kwargs):
            reached.set()
            until(lambda: cancellable.is_cancelled(), message='the request was never stopped')
            raise RequestCancelled()
        self.generate_image.side_effect = stalled
        task = self.engine.send(tool_run.send_params('generate_image', {'prompt': 'An owl.'}))
        self.assertTrue(reached.wait(WAIT))
        models = self.runtime.context.services.models
        self.assertTrue(models.active)
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        until(lambda: not [thread for thread in threading.enumerate() if thread.name == 'TureenTool generate_image'])
        until(lambda: models.active == {})
        call, = self.tool_calls(task['id'])
        self.assertEqual(call['fields']['ending'], 'cancelled')


class LeakTests(ModelCase):
    def test_no_address_key_or_secret_is_in_any_result_error_or_log(self):
        tasks = [self.in_session('generate_text', {'prompt': 'Hi'}),
                 self.in_session('decide', {'state': 'x', 'questions': QUESTIONS}),
                 self.in_session('generate_image', {'prompt': 'An owl.'}),
                 self.in_session('generate_text', {'prompt': 'Hi', 'model': {'host': 'Nowhere', 'name': 'x'}},
                                 state=rec.FAILED),
                 self.in_session('generate_text', {'prompt': 'Hi', 'role': 'nobody'}, state=rec.FAILED)]
        self.decide.side_effect = ProviderError('down')
        tasks.append(self.in_session('decide', {'state': 'x', 'questions': QUESTIONS}, state=rec.FAILED))
        logged = self.all_logged(*tasks)
        for word in SECRETS:
            with self.subTest(word=word):
                self.assertNotIn(word, logged)
        self.assertIn('there is no host named nowhere. the hosts this run may use are: ', logged)

    def test_a_host_s_address_and_a_long_error_body_reach_no_event_of_any_tool(self):
        address = '127.0.0.1:9'
        said = f'Upstream http://{address}/v1 at {address} failed: ' + 'x' * 3000
        failures = (
            (ProviderError(f'Could not connect to {address}: Connection refused', kind=CONNECTION),
             'Could not connect to the host.'),
            (ProviderError(f'Socket I/O timed out talking to {address}', kind=TIMEOUT),
             'The host did not answer in time.'),
            (ProviderError(said, 500, STATUS), 'The host refused the request with status 500: Upstream [host]/v1 at '
                                               '[host] failed: x'),
            (ProviderError(json.dumps({'message': said}), kind=ANSWER),
             'The host answered with an error: {"message": "Upstream [host]/v1 at [host] failed: x'),
            (ValueError(f'Wrapped {address}'), 'Wrapped [host]'))

        def like(error, text):
            """The same failure, its text naming another address."""
            if isinstance(error, ProviderError):
                return ProviderError(text, error.status, error.kind)
            return type(error)(text)
        for error, words in failures:
            with self.subTest(error=str(error)[:40]):
                self.chat.side_effect = self.decide.side_effect = self.generate_image.side_effect = error
                with self.assertLogs('src.tools.tureen', 'WARNING') as logs:
                    failed = [self.in_session(name, arguments, state=rec.FAILED) for name, arguments in (
                        ('generate_text', {'prompt': 'Hi'}), ('decide', {'state': 'x', 'questions': QUESTIONS}),
                        ('generate_image', {'prompt': 'An owl.'}))]
                    with provider_patch('list_models', return_value=[tureen_tests.TAG]), \
                            provider_patch('embed', side_effect=like(error, str(error).replace(address, 'embed:11434'))):
                        failed.append(self.in_session('search_collection', {'collection': 'Notes', 'query': 'x'},
                                                      state=rec.FAILED))
                    with provider_patch('list_models', side_effect=error):
                        listed = self.in_session('list_models', {'kind': 'chat'})
                # The whole error is the log's.
                self.assertTrue(any(address in line for line in logs.output), logs.output)
                self.assertTrue(any('embed:11434' in line for line in logs.output), logs.output)
                for task in failed:
                    message = self.failed(task['id'])[0]
                    self.assertIn(words, message)
                    self.assertLess(len(message), SAID + 120, message)
                self.assertIn('These hosts did not answer: ', self.result(listed)['text'])
                logged = self.all_logged(*failed, listed)
                for word in (address, 'embed:11434', 'x' * SAID):
                    self.assertNotIn(word, logged)
        self.chat.side_effect = self.answer


class RiskTests(Patched, tureen_tests.TureenCase):
    """`risk` reads the stores alone for a role, and for a model named that the catalogue holds: no host is asked,
    and it is quick."""

    def test_risk_asks_no_host_and_names_the_host_and_model_the_call_will_use(self):
        self.db.settings.set_paid('b52e', True)
        calls = []
        catalog = self.runtime.context.services.catalog
        failing = [patch.object(catalog, name, side_effect=AssertionError(name))
                   for name in ('models', 'request_models', 'request_decision_models', 'request_image_models',
                                'details')]
        failing.append(patch.object(catalog, 'cached_list',
                                    side_effect=lambda _c, kind: ['p'] if kind == 'image_models' else None))
        for patcher in failing:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.chat.side_effect = self.decide.side_effect = self.generate_image.side_effect = \
            lambda *args, **kwargs: calls.append(args)
        context = ToolContext(profile='tab', resolve_role=lambda name: ('a41d', name + '-model'))
        cases = ((('generate_text', {'prompt': 'x'}), Risk(READ, host_id='a41d', model='writer-model')),
                 (('decide', {'state': 'x', 'questions': QUESTIONS}), Risk(READ, host_id='a41d', model='judge-model')),
                 (('generate_image', {'prompt': 'x', 'model': {'host': 'OpenRouter', 'name': 'p'}}),
                  Risk(PAID, host_id='b52e', model='p')))
        for (name, arguments), expected in cases:
            with self.subTest(name=name):
                began = time.monotonic()
                self.assertEqual(self.product(name).risk(arguments, context), expected)
                self.assertLess(time.monotonic() - began, 0.5)
        with self.assertRaises(ToolError):
            self.product('generate_text').risk({'prompt': 'x'}, ToolContext(profile='tab', resolve_role=lambda n: None))
        self.assertEqual((calls, self.chat.call_count, self.decide.call_count), ([], 0, 0))


class BudgetTests(Patched, executor_tests.ExecutorCase):
    """Through the executor itself: the cost a model tool reports is what the run's cost budget counts, and what
    `spent_by` adds up; each call of a reply runs on its own checked host and model."""

    def open(self):
        runtime = super().open()
        settings = runtime.context.storage.db.settings
        if settings.role('judge')['host_id'] is None:
            settings.bind_role('judge', 'a41d', 'seeing')
        return runtime

    def deciding(self):
        def action(context):
            tools = self.runtime.context.tools.tool_set(['decide'])
            made = self.executor.run_calls(context, tools, [executor_tests.call('decide', {'state': 'x',
                                                                                          'questions': QUESTIONS})])
            self.rounds.append(made)
            return made.ask
        return action

    def test_a_second_decision_past_the_budget_is_refused_and_spent_by_counts_this_stretch_only(self):
        self.db.settings.set('limits.cost_budget', 0.4)
        self.run_script([[self.deciding(), self.deciding()]], profile='cli')
        first, second = self.rounds
        self.assertEqual(first.settled[0].ending, 'ok')
        self.assertEqual((second.settled[0].ending, second.settled[0].code), ('refused', 'limit'))
        self.assertEqual(self.decide.call_count, 1)
        usage, cost = spent_by(first)
        self.assertEqual((usage, cost), ([ev.token_usage('ollama', 'd3', 449, 0)], 0.5))
        self.assertEqual(spent_by(second), (None, None))
        # A call read back from the log (no result of this stretch) adds nothing.
        read_back = executor_tests.executor_module.Settled('c', 'decide', 'ok', '', dict(first.settled[0].metadata))
        self.assertEqual(spent_by([read_back]), (None, None))


    def test_two_model_calls_in_one_reply_each_run_their_own_checked_host_and_model(self):
        def action(context):
            tools = self.runtime.context.tools.tool_set(['generate_text'])
            made = self.executor.run_calls(context, tools, [
                executor_tests.call('generate_text', {'prompt': 'A', 'model': {'host': 'a41d', 'name': 'one'}}),
                executor_tests.call('generate_text', {'prompt': 'B', 'model': {'host': 'OpenRouter', 'name': 'two'}})])
            self.rounds.append(made)
            return made.ask
        self.run_script([[action]], profile='cli')
        made, = self.rounds
        self.assertEqual([(one.ending, one.metadata['host'], one.metadata['model']) for one in made.settled],
                         [('ok', 'a41d', 'one'), ('ok', 'b52e', 'two')])
        self.assertEqual(sorted((one['host'], one['model'], one['messages'][-1]['content']) for one in self.chats),
                         [('a41d', 'one', 'A'), ('b52e', 'two', 'B')])

    def test_a_host_whose_list_never_comes_is_waited_on_once_for_a_reply_s_calls_that_name_a_model_of_it(self):
        # WP-276: four calls name a model Local does not hold; its list is asked once, before the checks, and never
        # comes. Each name is then as given, and each call fails as it runs.
        release = threading.Event()
        self.addCleanup(release.set)
        patcher = provider_patch('list_models', side_effect=lambda host=None, **_kw: (release.wait(WAIT), [])[1])
        listed = patcher.start()
        self.addCleanup(patcher.stop)
        timed: list = []

        def action(context):
            tools = self.runtime.context.tools.tool_set(['generate_text'])
            began = time.monotonic()
            made = self.executor.run_calls(context, tools, [
                executor_tests.call('generate_text', {'prompt': str(number), 'model': {'host': 'Local',
                                                                                       'name': 'Luna'}})
                for number in range(4)])
            timed.append(time.monotonic() - began)
            self.rounds.append(made)
            return made.ask
        with patch.object(tureen_module, 'NAME_SECONDS', 1.0):
            self.run_script([[action]], profile='cli')
        made, = self.rounds
        self.assertEqual([(one.ending, one.content) for one in made.settled],
                         [('error', 'Luna on Local is no longer listed by its host, so it cannot be asked.')] * 4)
        self.assertGreaterEqual(timed[0], 1.0)
        self.assertLess(timed[0], 2.0)
        self.assertEqual(listed.call_count, 1)
        self.assertEqual(self.chats, [])


# A paid host's chat models (the user's OpenAI of 2026-12-20, in part), and its image models by name.
LUNAS = ['gpt-6.2-sol', 'gpt-6-luna', 'gpt-5.6-luna', 'gpt-6-luna-healthcare']
ONE_LUNA = ['gpt-6.2-sol', 'gpt-6-luna']


def image_model(name):
    return dict(copy.deepcopy(IMAGE_MODELS[0]), name=name)


class NearNameTests(ModelCase):
    """A model a call names that its host does not list (WP-276): looked for before the approval, on a paid host
    (`b52e`, OpenRouter), whose lists are `self.lists` (chat) and `self.images` (image); the catalogue's list of a
    tab follows the same. Every list asked of a host is counted (`self.listed`)."""

    def setUp(self):
        self.lists = {'a41d': list(LISTED), 'b52e': list(ONE_LUNA)}
        self.images = {'a41d': [image_model('painter')], 'b52e': [image_model('painter')]}
        super().setUp()
        for name, given in (('list_models', lambda host=None, **_kw: [{'name': name}
                                                                      for name in self.lists.get(host.host_id, [])]),
                            ('list_image_models', lambda host=None, **_kw: copy.deepcopy(
                                self.images.get(host.host_id, [])))):
            patcher = provider_patch(name, side_effect=given)
            setattr(self, 'listed' if name == 'list_models' else 'listed_images', patcher.start())
            self.addCleanup(patcher.stop)
        self.db.settings.set_paid('b52e', True)
        self.catalog = self.runtime.context.services.catalog
        self.catalog.models.side_effect = lambda connection, cancel=None, refresh=False: [
            (name, {'capabilities': ['completion']}) for name in self.lists.get(connection.host_id, [])]

    def luna(self, name='Luna', state=rec.AUTH_REQUIRED, tool='generate_text', host='OpenRouter', **arguments):
        return self.in_session(tool, {'prompt': 'A story.', 'model': {'host': host, 'name': name}, **arguments},
                               state=state)

    def results(self, task):
        return [ours(event) for _s, event in self.stored(task['id']) if event['type'] == ev.TOOL_CALL_RESULT]

    def interrupted(self, task):
        return [event for _s, event in self.stored(task['id']) if (event.get('outcome') or {}).get('interrupts')]

    def refreshed(self, host_id='b52e'):
        """The catalogue holds the host's chat list as it is now."""
        connection = self.runtime.context.connection(self.db.hosts.get_host(host_id))
        self.catalog.request_models(connection, None, True).result(WAIT)

    def test_one_near_name_is_asked_named_in_the_question_and_the_result_and_a_rule_for_it_covers_the_next(self):
        task = self.luna()
        item = self.asked_question(task['id'])
        note = ('The call named the model “Luna”. gpt-6-luna is the only model of OpenRouter this run may use with '
                'that in its name.')
        self.assertEqual(item['message'], f'Allow Generate Text to use gpt-6-luna on OpenRouter? {note}')
        facts = ours(item)
        self.assertEqual({key: facts[key] for key in ('risk', 'hostId', 'model', 'namedModel', 'notes')},
                         {'risk': PAID, 'hostId': 'b52e', 'model': 'gpt-6-luna', 'namedModel': 'Luna',
                          'notes': [{'kind': 'named', 'text': note}]})
        self.assertEqual(self.chats, [])
        self.respond(task['id'], 'allow_always')
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual([(one['host'], one['model']) for one in self.chats], [('b52e', 'gpt-6-luna')])
        self.assertTrue(self.result(task)['text'].startswith(
            'gpt-6-luna on OpenRouter replied (you named Luna), stored as text#1:\n'), self.result(task)['text'])
        logged, = self.results(task)
        self.assertEqual({key: logged.get(key) for key in ('host', 'model', 'namedModel', 'answer')},
                         {'host': 'b52e', 'model': 'gpt-6-luna', 'namedModel': 'Luna', 'answer': 'allow_always'})
        # The rule is for the model asked, by its name, and covers the next call that names it near.
        rule, = self.db.rules.rules()
        self.assertEqual((rule['host_id'], rule['model']), ('b52e', 'gpt-6-luna'))
        task = self.luna(state=rec.COMPLETED)
        self.assertEqual(self.interrupted(task), [])
        self.assertEqual(self.chats[-1]['model'], 'gpt-6-luna')
        # An exact name the catalogue holds asks no host: this run made no request for a list.
        asked = self.listed.call_count
        self.luna('gpt-6-luna', state=rec.COMPLETED)
        self.assertEqual(self.listed.call_count, asked)

    def test_several_near_names_are_listed_and_nothing_is_asked_of_anybody_then_one_named_runs(self):
        self.lists['b52e'] = list(LUNAS)
        task = self.luna(state=rec.FAILED)
        message, code, _figures = self.failed(task['id'])
        self.assertEqual((message, code), ('OpenRouter lists no model named Luna. Its models with that word are '
                                           'gpt-6-luna, gpt-5.6-luna and gpt-6-luna-healthcare. Name one.',
                                           tool_run.ERROR))
        self.assertEqual((self.interrupted(task), self.chats, self.db.rules.rules()), ([], [], []))
        self.assertNotIn('namedModel', self.results(task)[0])
        # Two words, each in a name, and more than twenty names.
        self.lists['b52e'] = [f'gpt-6-luna-{number}' for number in range(25)]
        message = self.failed(self.luna('6 LUNA', state=rec.FAILED)['id'])[0]
        self.assertTrue(message.startswith('OpenRouter lists no model named 6 LUNA. Its models with those words are '
                                           'gpt-6-luna-0, gpt-6-luna-1, '), message)
        self.assertTrue(message.endswith(', gpt-6-luna-19 and 5 more. Name one.'), message)
        # The orchestrator names one: it runs.
        self.lists['b52e'] = list(LUNAS)
        task = self.luna('gpt-6-luna')
        self.assertNotIn('namedModel', ours(self.asked_question(task['id'])))
        self.respond(task['id'], 'allow_once')
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual([(one['host'], one['model']) for one in self.chats], [('b52e', 'gpt-6-luna')])

    def test_no_near_name_points_at_list_models_with_host_and_query(self):
        self.lists['b52e'] = ['gpt-6.2-sol']
        task = self.luna(state=rec.FAILED)
        self.assertEqual(self.failed(task['id'])[:2], ('OpenRouter lists no model named Luna. list_models with host '
                                                       'and query finds its names.', tool_run.ERROR))
        self.assertEqual((self.interrupted(task), self.chats), ([], []))

    def test_a_name_that_differs_by_case_alone_is_the_one_near_name_though_others_hold_it(self):
        self.lists['b52e'] = list(LUNAS)
        task = self.luna('GPT-6-LUNA')
        item = self.asked_question(task['id'])
        note = 'The call named the model “GPT-6-LUNA”, which OpenRouter lists as gpt-6-luna.'
        self.assertEqual(item['message'], f'Allow Generate Text to use gpt-6-luna on OpenRouter? {note}')
        self.assertEqual((ours(item)['model'], ours(item)['namedModel'], ours(item)['notes']),
                         ('gpt-6-luna', 'GPT-6-LUNA', [{'kind': 'named', 'text': note}]))
        self.respond(task['id'], 'allow_once')
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(self.chats[-1]['model'], 'gpt-6-luna')

    def test_a_name_that_differs_by_case_alone_is_that_model_though_the_run_may_not_use_it(self):
        # Looked for over the host's whole list: the policy then refuses it in its own words, naming the model.
        self.lists['b52e'] = list(LUNAS)
        settings = self.db.settings
        settings.remove_allowed_model('tab')
        settings.add_allowed_model('tab', 'b52e', 'gpt-5.6-luna')
        task = self.luna('GPT-6-LUNA', state=rec.FAILED)
        self.assertEqual(self.failed(task['id'])[:2], ('The model gpt-6-luna is not among the allowed models, so '
                                                       'generate_text may not use it. list_models lists the models '
                                                       'this run may use.', tool_run.REFUSED))
        self.assertEqual((self.interrupted(task), self.chats), ([], []))
        # A word, not the case alone, is looked for among the models the run may use only.
        task = self.luna('6 luna')
        self.assertEqual(ours(self.asked_question(task['id']))['model'], 'gpt-5.6-luna')

    def test_a_refresh_that_fails_leaves_the_name_as_given_and_so_does_the_next_check_of_the_call(self):
        self.lists['b52e'] = ['gpt-6.2-sol']
        self.refreshed()  # the catalogue holds a list without the name
        self.lists['b52e'] = list(ONE_LUNA)
        before = self.listed.call_count
        held = self.listed.side_effect
        self.listed.side_effect = ProviderError('The host is down.')
        task = self.luna()
        item = self.asked_question(task['id'])
        self.assertEqual((item['message'], ours(item)['model'], ours(item).get('namedModel')),
                         ('Allow Generate Text to use Luna on OpenRouter?', 'Luna', None))
        self.assertEqual(self.listed.call_count, before + 1)
        # Checked again on the answer: nothing held, what the host gave was nothing, so the name as given.
        self.listed.side_effect = held
        self.respond(task['id'], 'allow_once')
        self.reach(task['id'], rec.FAILED)
        self.assertEqual(self.listed.call_count, before + 1)
        self.assertEqual(self.failed(task['id'])[0], 'Luna on OpenRouter is no longer listed by its host, so it '
                                                     'cannot be asked.')
        self.assertEqual(self.chats, [])

    def test_the_name_given_is_kept_cleaned_in_the_question_and_the_result(self):
        # U+2028 and two control characters among the white space of the name (an escape, U+001B, is no white
        # space: a name holding it holds no near name's words).
        given = 'Luna\u2028\x0b6\x1c'
        task = self.luna(given)
        item = self.asked_question(task['id'])
        shown = 'Luna\ufffd\ufffd6\ufffd'
        self.assertEqual((ours(item)['model'], ours(item)['namedModel']), ('gpt-6-luna', shown))
        self.assertIn(f'“{shown}”', item['message'])
        self.respond(task['id'], 'allow_once')
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(self.results(task)[0]['namedModel'], shown)

    def test_a_model_added_since_is_found_after_one_more_asking_however_often_the_call_is_checked(self):
        self.lists['b52e'] = ['gpt-6.2-sol']
        self.refreshed()
        before = self.listed.call_count
        self.lists['b52e'] = list(ONE_LUNA)
        task = self.luna('gpt-6-luna')
        item = self.asked_question(task['id'])
        self.assertEqual((item['message'], ours(item).get('namedModel')),
                         ('Allow Generate Text to use gpt-6-luna on OpenRouter?', None))
        self.assertEqual(self.listed.call_count, before + 1)
        # The held list is dropped while the question waits: the call checked again asks nothing more.
        self.catalog.invalidate()
        self.respond(task['id'], 'allow_once')
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(self.listed.call_count, before + 1)
        self.assertEqual([(one['host'], one['model']) for one in self.chats], [('b52e', 'gpt-6-luna')])

    def test_a_list_changed_between_the_question_and_its_answer_never_runs_another_model_under_the_answer(self):
        task = self.luna()
        self.assertEqual(ours(self.asked_question(task['id']))['model'], 'gpt-6-luna')
        # The near name is now another model: asked about again, and that answer runs it.
        self.lists['b52e'] = ['gpt-6.2-sol', 'luna-mini']
        self.refreshed()
        self.respond(task['id'], 'allow_once')
        self.reach(task['id'], rec.AUTH_REQUIRED)
        item = self.asked_question(task['id'])
        self.assertEqual((ours(item)['model'], ours(item)['namedModel']), ('luna-mini', 'Luna'))
        self.assertEqual(self.chats, [])
        self.respond(task['id'], 'allow_once')
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual([(one['host'], one['model']) for one in self.chats], [('b52e', 'luna-mini')])
        # Now several: the call ends in words, and nothing is asked of the host.
        self.lists['b52e'] = list(ONE_LUNA)
        self.refreshed()
        task = self.luna()
        self.lists['b52e'] = list(LUNAS)
        self.refreshed()
        self.respond(task['id'], 'allow_once')
        self.reach(task['id'], rec.FAILED)
        self.assertTrue(self.failed(task['id'])[0].startswith('OpenRouter lists no model named Luna. Its models with '
                                                             'that word are '))
        self.assertEqual(len(self.chats), 1)

    def test_a_model_the_run_may_not_use_is_no_near_name(self):
        self.lists['b52e'] = list(LUNAS)
        settings = self.db.settings
        settings.remove_allowed_model('tab')
        settings.add_allowed_model('tab', 'a41d')
        settings.add_allowed_model('tab', 'b52e', 'gpt-5.6-luna')
        task = self.luna()
        self.assertEqual(ours(self.asked_question(task['id']))['model'], 'gpt-5.6-luna')
        settings.remove_allowed_model('tab', 'b52e', 'gpt-5.6-luna')
        settings.add_allowed_model('tab', 'b52e', 'gpt-6.2-sol')
        self.assertTrue(self.failed(self.luna(state=rec.FAILED)['id'])[0].endswith(
            'list_models with host and query finds its names.'))

    def test_a_host_that_does_not_answer_for_its_list_in_time_leaves_the_name_as_given(self):
        release = threading.Event()
        self.addCleanup(release.set)
        held = self.listed.side_effect
        self.listed.side_effect = lambda host=None, **kw: (release.wait(WAIT), held(host=host, **kw))[1]
        began = time.monotonic()
        with patch.object(tureen_module, 'NAME_SECONDS', 0.3):
            task = self.luna(host='Local', state=rec.FAILED)
        self.assertLess(time.monotonic() - began, WAIT)
        self.assertEqual(self.failed(task['id'])[0], 'Luna on Local is no longer listed by its host, so it cannot be '
                                                     'asked.')
        self.assertEqual(self.chats, [])

    def test_a_role_s_model_that_has_gone_fails_as_it_runs_in_english_whatever_the_language(self):
        self.lists['a41d'] = ['two']  # the writer's model, one, is gone
        marked = lambda text: f'[xx] {text}'  # noqa: E731 - another language, as a person reads it
        with patch.object(chat_run, '_', marked):
            task = self.in_session('generate_text', {'prompt': 'Hi'}, state=rec.FAILED)
            with self.assertRaises(chat_run.CannotSend) as raised:
                chat_run.check_target(self.runtime.context, {'hostId': 'a41d', 'model': 'one'}, WireOptions())
        self.assertEqual(self.failed(task['id'])[0], 'The role writer is bound to one on Local, which its host no '
                                                     'longer lists. Name another model, or tell the user.')
        self.assertEqual((raised.exception.reason, str(raised.exception)),
                         (chat_run.GONE, '[xx] Selected model is no longer available.'))
        self.assertNotIn('[xx]', self.all_logged(task))

    def test_generate_image_takes_one_near_name_and_lists_several_or_none(self):
        task = self.luna('Paint', tool='generate_image')
        item = self.asked_question(task['id'])
        self.assertEqual((ours(item)['model'], ours(item)['namedModel']), ('painter', 'Paint'))
        self.assertIn('The call named the model “Paint”. painter is the only model of OpenRouter', item['message'])
        self.respond(task['id'], 'allow_once')
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(self.generate_image.call_args.args[1], 'painter')
        self.assertTrue(self.result(task)['text'].startswith('painter on OpenRouter (you named Paint) made 2 images, '
                                                             'stored as '), self.result(task)['text'])
        self.assertEqual(self.results(task)[0]['namedModel'], 'Paint')
        self.images['b52e'] = [image_model('painter'), image_model('painter-pro')]
        self.assertEqual(self.failed(self.luna('Paint', tool='generate_image', state=rec.FAILED)['id'])[0],
                         'OpenRouter lists no model named Paint. Its models with that word are painter and '
                         'painter-pro. Name one.')
        self.assertEqual(self.failed(self.luna('Brush', tool='generate_image', state=rec.FAILED)['id'])[0],
                         'OpenRouter lists no model named Brush. list_models with host and query finds its names.')
        self.assertEqual(self.generate_image.call_count, 1)

    def test_decide_lists_at_most_twenty_decision_models_and_how_many_more(self):
        held = {'decision_models': [f'd{number:02d}' for number in range(50)]}
        with patch.object(self.catalog, 'cached_list', side_effect=lambda _c, kind: held.get(kind)):
            task = self.in_session('decide', {'state': 'x', 'questions': QUESTIONS,
                                              'model': {'host': 'OpenRouter', 'name': 'two'}}, state=rec.FAILED)
        names = ', '.join(f'd{number:02d}' for number in range(20))
        self.assertEqual(self.failed(task['id'])[0], 'two on OpenRouter is not a decision model, so decide cannot ask '
                                                     f'it. The decision models of OpenRouter are: {names} and 30 more.')
        self.assertEqual(self.decide.call_count, 0)


class NearTests(unittest.TestCase):
    """The near names of a name (`tools.target.near`): each that holds every word of it, case aside; one that equals
    it with case set aside, alone."""

    def test_the_near_names_of_a_name(self):
        names = ['gpt-6.2-sol', 'gpt-6-luna', 'gpt-5.6-luna', 'gpt-6-luna-healthcare', 'luna']
        for given, near in (('Luna', ['luna']), ('lun', ['gpt-6-luna', 'gpt-5.6-luna', 'gpt-6-luna-healthcare', 'luna']),
                            ('6 LUNA', ['gpt-6-luna', 'gpt-5.6-luna', 'gpt-6-luna-healthcare']),
                            ('GPT-6-LUNA', ['gpt-6-luna']),
                            ('gpt-6-lun', ['gpt-6-luna', 'gpt-6-luna-healthcare']), ('sol', ['gpt-6.2-sol']),
                            ('healthcare luna 6', ['gpt-6-luna-healthcare']), ('mars', []), ('  ', []), ('', [])):
            with self.subTest(given=given):
                self.assertEqual(targets.near(given, names), near)
        self.assertEqual(targets.near('one', ['one', 'one', 'someone']), ['one'])
        self.assertEqual(targets.near('x', []), [])


class SourceTests(unittest.TestCase):
    def test_the_model_tools_are_registered_with_their_titles_schemas_and_roles(self):
        tools = tureen_tools(type('App', (), {'storage': type('S', (), {'db': type('D', (), {
            'settings': None, 'runs': None})})}))
        made = {tool.name: tool for tool in tools[4:]}
        self.assertEqual(list(made), ['generate_text', 'decide', 'generate_image'])
        self.assertEqual([tool.title for tool in made.values()], ['Generate Text', 'Decide', 'Generate Image'])
        self.assertEqual([(tool.kind, tool.role) for tool in made.values()],
                         [('text', 'writer'), ('decision', 'judge'), ('image', 'illustrator')])
        for tool in made.values():
            with self.subTest(tool=tool.name):
                schema = tool.input_schema
                self.assertFalse(schema['additionalProperties'])
                self.assertEqual(schema['properties']['model']['required'], ['host', 'name'])
                self.assertTrue(tool.description)
                images = schema['properties'].get('images') or schema['properties']['references']
                self.assertEqual((images['items'], images['maxItems']), (REF, IMAGES_AT_MOST))


engine_modes.over_socket(globals(), test_engine.EngineCase, {})


if __name__ == '__main__':
    unittest.main()
