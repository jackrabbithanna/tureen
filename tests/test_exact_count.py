"""An exact count, on OpenAI (WP-349): the count's body against the request's own, what the host answers and refuses; the
one place an engine asks unasked (`chat_run.counted`), which fails in silence and in time; an agent's run, whose count
decides in the estimate's place and is asked twice a turn at most; a chat's turn; what Compact reckons from one; and
`sessions/countTokens`, a person's own count, which writes nothing. No GTK."""
import base64
import functools
import json
import threading
import time
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from gi.repository import Gio

import store_reads
import test_openai_search
from src import chat_run
from src.agent import compact_run, loop
from src.agent.context import Fullness
from src.context import describe_context, estimate_context, nearly_full
from src.engine import events as ev
from src.engine import records as rec
from src.engine.reader import SessionReader
from src.engine.errors import EngineError, InvalidParamsError, SessionNotFoundError, UnsupportedOperationError
from src.providers import LOCAL_SERVER, PROVIDERS, OllamaProvider, ProviderError
from src.providers.openai_platform import NOT_COUNTED, OpenAIProvider, count_body, responses_body
from src.records import FAST, WireOptions
from src.tools import host_search
from pdf_kit import TWO_PAGES
from provider_fixture import provider_patch
from test_agent_loop import AgentCase
from test_agent_summary import OUT, SummaryCase, reading, summary
from test_anthropic import PNG
from test_chat_run import answering, done, piece
from test_compact_chat import CompactChatCase
from test_openai_search import NANO, TOOL, USER, Host

SCHEMA = {'type': 'object', 'properties': {'yes': {'type': 'boolean'}}}
COUNTS = replace(LOCAL_SERVER, exact_count=True)


class Handler(test_openai_search.Handler):
    """Answers a count with the next of the server's `replies`: (the status, the object), or a function called first."""

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))))
        self.server.received.append((self.path, body))
        status, answer = self.server.replies.pop(0)
        self.send_response(status)
        self.end_headers()
        if callable(answer):
            answer = answer(self.wfile)
        try:
            self.wfile.write(json.dumps(answer).encode())
        except OSError:
            pass  # the client gave up


class ProviderTests(Host, unittest.TestCase):
    def setUp(self):
        moved = patch.object(test_openai_search, 'Handler', Handler)
        moved.start()
        self.addCleanup(moved.stop)
        super().setUp()

    def test_the_count_s_body_is_the_request_s_without_what_the_host_refuses(self):
        messages = [{'role': 'system', 'content': 'Be brief.'}, {'role': 'user', 'content': 'What is it?', 'images': [PNG]}]
        settings = dict(options={'num_predict': 50, 'temperature': 0.5, 'top_p': 0.9}, format=SCHEMA,
                        tools=[host_search.entry(3, 2), TOOL])
        for model, more in ((NANO, {'verbosity': 'low', 'thinking': 'low'}),
                            ('gpt-5.5', {'verbosity': 'high', 'speed': FAST, 'thinking': 'high'}),
                            ('gpt-4.1-mini', {'logprobs': True, 'top_logprobs': 2})):
            with self.subTest(model=model):
                whole = responses_body(model, messages, **settings, **more)
                body = count_body(model, messages, **settings, **more)
                self.assertEqual(body, {name: value for name, value in whole.items() if name not in NOT_COUNTED})
                for name in ('model', 'input', 'tools', 'instructions', 'reasoning', 'text'):
                    self.assertEqual(body.get(name), whole.get(name), name)
                self.assertTrue({'input', 'tools', 'text'} <= set(body))
                # What is sent is this body and nothing more.
                self.server.replies = [(200, {'object': 'response.input_tokens', 'input_tokens': 9})]
                self.assertEqual(OpenAIProvider(self.url).count(model, messages, **settings, **more), 9)
                self.assertEqual(self.server.received[-1], ('/v1/responses/input_tokens', body))
        whole = responses_body('gpt-5.5', messages, **settings, verbosity='low', speed=FAST)
        self.assertEqual(whole['text']['verbosity'], 'low')
        self.assertIn('service_tier', whole)
        self.assertEqual(set(NOT_COUNTED), {'stream', 'store', 'max_output_tokens', 'include', 'max_tool_calls',
                                            'service_tier', 'temperature', 'top_p', 'top_logprobs'})

    def test_a_refusal_and_an_answer_that_is_no_count_are_raised_and_asked_once(self):
        refusal = {'error': {'message': "Unknown parameter: 'x'.", 'type': 'invalid_request_error'}}
        for status, answer in ((400, refusal), (500, refusal), (200, {}), (200, {'input_tokens': '9'}),
                               (200, {'input_tokens': True}), (200, {'input_tokens': -1})):
            with self.subTest(status=status, answer=answer), self.assertRaises(ProviderError) as refused:
                self.server.replies = [(status, answer)]
                OpenAIProvider(self.url).count(NANO, USER)
            if status == 400:
                self.assertIn("Unknown parameter: 'x'.", str(refused.exception))
        self.assertEqual(len(self.server.received), 6)

    def test_a_host_that_sends_its_answer_in_drips_is_left_at_the_time_in_all(self):
        """The transport's own time is of each wait: this answer would keep it for three seconds."""
        def drip(wire):
            for _index in range(30):
                try:
                    wire.write(b' ')
                    wire.flush()
                except OSError:
                    break
                time.sleep(0.1)
            return {'input_tokens': 9}
        self.server.replies = [(200, drip)]
        begun = time.monotonic()
        self.assertIsNone(chat_run.counted(OpenAIProvider(self.url), NANO, USER, WireOptions(), Gio.Cancellable(), 0.4))
        self.assertLess(time.monotonic() - begun, 2.0)

    def test_openai_s_own_type_alone_counts(self):
        self.assertEqual({kind for kind, provider in PROVIDERS.items() if provider.capabilities.exact_count},
                         {'openai_official'})
        for kind, provider in PROVIDERS.items():
            if kind != 'openai_official':
                with self.assertRaises(NotImplementedError):
                    provider('http://127.0.0.1:9').count('m', USER)


class CountedTests(unittest.TestCase):
    """`chat_run.counted`, the one way the engine asks unasked."""

    def host(self, **count):
        return SimpleNamespace(capabilities=COUNTS, count=MagicMock(**count))

    def ask(self, host, cancel=None, wire=None, **more):
        return chat_run.counted(host, 'm', USER, wire or WireOptions(), cancel or Gio.Cancellable(), **more)

    def test_the_host_is_handed_what_the_request_is(self):
        host = self.host(return_value=12)
        wire = WireOptions(options={'num_ctx': 9}, thinking='low', tools=[TOOL], verbosity='low', speed=FAST)
        self.assertEqual(self.ask(host, wire=wire), 12)
        given = dict(host.count.call_args.kwargs)
        self.assertIsNot(given.pop('cancellable'), None)
        self.assertEqual(given, dict(wire.provider_args(), model='m', messages=USER, tools=[TOOL], timeout=3))

    def test_whatever_fails_is_none_and_says_nothing(self):
        for error in (ProviderError('No.'), TimeoutError(), ValueError('x'), KeyError('y')):
            with self.assertNoLogs('src.chat_run', 'INFO'):
                self.assertIsNone(self.ask(self.host(side_effect=error)))

    def test_a_type_that_counts_nothing_is_not_asked(self):
        host = self.host(return_value=12)
        host.capabilities = LOCAL_SERVER
        self.assertIsNone(self.ask(host))
        host.count.assert_not_called()

    def test_one_that_comes_late_or_after_a_stop_is_dropped(self):
        def late(cancellable=None, **_kwargs):
            ended = threading.Event()
            cancellable.connect(lambda *_args: ended.set())
            self.assertTrue(ended.wait(10))
            return 1
        self.assertIsNone(self.ask(self.host(side_effect=late), seconds=0.05))
        cancel = Gio.Cancellable()
        stopper = threading.Timer(0.05, cancel.cancel)
        stopper.start()
        self.addCleanup(stopper.join)
        self.assertIsNone(self.ask(self.host(side_effect=late), cancel, seconds=10))
        self.assertIsNone(self.ask(self.host(return_value=1), cancel))  # stopped before it was asked


class WordTests(unittest.TestCase):
    def test_the_count_is_said_in_the_estimate_s_place_and_the_estimate_kept(self):
        size = Fullness(900, 1000, 50, 700)
        made = size.counted_by(100)
        self.assertEqual((made.used, made.estimate, made.over, made.near), (100, 700, False, False))
        self.assertEqual(made.figures(), dict(size.figures(), tokens=100, counted=100))
        self.assertIs(size.counted_by(None), size)
        self.assertNotIn('counted', size.figures())

        wire = WireOptions(options={'num_ctx': 1000, 'num_predict': 100})
        estimate = estimate_context([{'role': 'user', 'content': 'x' * 8000}], wire)
        self.assertTrue(nearly_full(estimate))
        said = describe_context(dict(estimate, counted=50))
        self.assertIn('Counted by the host: 50 tokens', said)
        self.assertNotIn('stimate', said)
        self.assertNotIn('reach', said)
        self.assertIn('Counted input and output allowance reach 80%', describe_context(dict(estimate, counted=700)))
        self.assertFalse(nearly_full(dict(estimate, counted=699)))


class Counting:
    """The scripted hosts as a type that counts: `count` is the host's, which answers `tokens`, a number or a function of
    the call's keywords, and each count asked is in `asked`."""

    def setUp(self):
        self.tokens, self.asked = 10, []
        for patcher in (patch.object(OllamaProvider, 'capabilities', COUNTS),
                        provider_patch('count', side_effect=self.counts)):
            patcher.start()
            self.addCleanup(patcher.stop)
        super().setUp()

    def counts(self, host=None, **kwargs):
        self.asked.append(kwargs)
        return self.tokens(kwargs) if callable(self.tokens) else self.tokens


class RunTests(Counting, SummaryCase):
    def filled_by(self, tokens, *after):
        """A run of three reading turns whose fourth request would not fit by the estimate: its task."""
        self.three()
        self.asked.clear()
        self.tokens = tokens
        return self.go(reading(1), reading(2), reading(3), *after)

    def test_a_count_under_the_limit_stops_the_summary_the_estimate_would_have_made(self):
        task = self.filled_by(10, [piece('Done.'), done()])
        self.assertEqual((task['status']['state'], self.summaries(task['id'])), (rec.COMPLETED, []))
        self.assertEqual(self.step_names(task['id']).count('compact'), 0)
        last = self.ends(task['id'])[-1][loop.CONTEXT]
        self.assertEqual((last['tokens'], last['counted']), (10, 10))
        self.assertGreater(last['estimate'] + OUT, last['limit'])
        self.assertNotIn('nearFull', json.dumps(self.ends(task['id'])[-1]))
        # Asked with what the request was then sent.
        for name in ('messages', 'tools', 'model'):
            self.assertEqual(json.loads(json.dumps(self.asked[-1][name])), self.calls[-1][name])

    def test_a_count_over_it_brings_one(self):
        sizes, sent = self.sizes(reading(1), reading(2), reading(3), [piece('Done.'), done()])
        self.kept(sizes[3] + OUT + 10)  # room for the fourth by the estimate, which is only near
        self.tokens = lambda kwargs: sizes[3] + 400 if len(kwargs['messages']) >= len(sent[3]['messages']) else 10
        task = self.go(reading(1), reading(2), reading(3), summary(), [piece('Done.'), done()])
        self.assertEqual((task['status']['state'], len(self.summaries(task['id']))), (rec.COMPLETED, 1))
        self.assertTrue(self.asked)

    def test_one_that_never_comes_changes_nothing(self):
        def runs(tokens):
            task = self.filled_by(tokens, summary(), [piece('Done.'), done()])
            return ([event['type'] for _s, event in self.stored(task['id'])], len(self.summaries(task['id'])),
                    [ours[loop.CONTEXT] for ours in self.ends(task['id'])])

        def late(kwargs):
            ended = threading.Event()
            kwargs['cancellable'].connect(lambda *_args: ended.set())
            self.assertTrue(ended.wait(10))
            return 1

        def refused(_kwargs):
            raise ProviderError('Unknown parameter')
        with patch.object(OllamaProvider, 'capabilities', LOCAL_SERVER):
            plain = runs(10)
            self.assertEqual(self.asked, [])  # a type that counts nothing
        self.assertEqual(plain[1], 1)
        with patch.object(loop, 'counted', functools.partial(chat_run.counted, seconds=0.05)):
            self.assertEqual(runs(late), plain)
        self.assertTrue(self.asked)
        self.assertEqual(runs(refused), plain)

    def test_far_from_full_nothing_is_asked(self):
        self.kept(10**6)
        self.go(reading(1), [piece('Done.'), done()])
        self.assertEqual(self.asked, [])

    def test_twice_a_turn_at_most_and_the_same_request_once(self):
        context = SimpleNamespace(check=lambda: None)
        stretch = SimpleNamespace(connection=SimpleNamespace(capabilities=COUNTS, count=lambda **kwargs: self.counts(**kwargs)),
                                  model='m', wire=WireOptions(), first=False, turn=1, counts=(0, 0, None, None))
        near, far = Fullness(900, 1000, 0, 900), Fullness(10, 1000, 0, 10)

        def ask(text, size=near, **more):
            messages = [{'role': 'user', 'content': text, **more}]
            return loop.AgentKind._exact(context, stretch, messages, size, Gio.Cancellable())
        self.assertEqual([ask('a'), ask('a'), ask('b'), ask('c')], [10, 10, 10, None])
        self.assertEqual(len(self.asked), 2)
        stretch.turn = 2
        self.assertEqual((ask('c'), len(self.asked)), (10, 3))
        # A picture or a PDF: with the first request alone.
        self.assertIsNone(ask('d', far, images=[PNG]))
        stretch.first = True
        self.assertIsNone(ask('d', far))
        self.assertEqual((ask('d', far, images=[PNG]), len(self.asked)), (10, 4))
        stretch.turn = 3
        self.assertEqual((ask('d', far, documents=[{'data': 'x', 'pages': 1}]), len(self.asked)), (10, 5))


class FirstRequestTests(Counting, AgentCase):
    def test_a_run_s_first_request_with_a_picture_is_counted_and_no_later_one(self):
        params = loop.send_params('Look.', rec.target('a41d', 'one'), tools=['kit_read'])
        params['message']['parts'].append(rec.raw_part(base64.b64decode(PNG), 'image/png', 'a.png'))
        self.script += [answering(*reading(1, size=20)), answering(piece('A dot.'), done())]
        task = self.reach(self.sent(params)['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual((len(self.calls), len(self.asked)), (2, 1))
        self.assertTrue(chat_run.holds_files(self.asked[0]['messages']))
        ends = [self.ours(event)[loop.CONTEXT] for event in self.stored_of(task['id'], ev.TEXT_MESSAGE_END)
                if self.ours(event).get('status')]
        self.assertEqual([each.get('counted') for each in ends], [10, None])


class ChatTests(Counting, CompactChatCase):
    def estimates(self, task):
        return self.ours(self.stored_of(task['id'], ev.TEXT_MESSAGE_END)[-1])['contextEstimate']

    def test_a_first_message_with_a_picture_and_one_that_nearly_fills_the_context(self):
        task = self.made('What is it?', images=[PNG])
        made = self.estimates(task)
        self.assertEqual((made['counted'], len(self.asked)), (10, 1))
        self.assertEqual({key: value for key, value in made.items() if key != 'counted'},
                         estimate_context(self.given(), self.settings().wire) | {'context_source': made['context_source']})
        self.assertEqual(json.loads(json.dumps(self.asked[0]['messages'])), self.given())
        self.made('And now?', task['contextId'])
        self.made('No picture.')
        self.assertEqual(len(self.asked), 1)
        small = self.settings(options={'num_ctx': 400, 'num_predict': 100})
        full = self.made('x ' * 800, settings=small)
        self.assertEqual((self.estimates(full)['counted'], len(self.asked)), (10, 2))
        self.assertTrue(self.estimates(full)['warning'])

    def test_a_count_that_does_not_come_leaves_the_turn_as_on_a_type_that_counts_nothing(self):
        def refused(_kwargs):
            raise ProviderError('No.')

        def turn():
            task = self.made('What is it?', images=[PNG])
            self.assertEqual(task['status']['state'], rec.COMPLETED)
            return [event['type'] for _s, event in self.stored(task['id'])], self.estimates(task), self.given()
        self.tokens = refused
        first = turn()
        self.assertEqual(len(self.asked), 1)
        with patch.object(OllamaProvider, 'capabilities', LOCAL_SERVER):
            self.assertEqual(turn(), first)
        self.assertEqual(len(self.asked), 1)

    def test_compact_goes_by_the_count_lower_or_higher(self):
        settings = self.settings(options={'num_ctx': 128000})
        session, _tasks = self.talk(3, settings=settings)
        plain = self.look(session).whole.size.used

        def as_counted(tokens):
            with patch.object(compact_run, 'counted_tokens', lambda _estimate: tokens):
                return self.look(session).whole.size.used
        self.assertLess(as_counted(100), plain)
        self.assertGreater(as_counted(10 * plain), 5 * plain)


class AskedTests(Counting, CompactChatCase):
    """`sessions/countTokens`."""

    def params(self, prompt='And next?', session=None, settings=None, images=(), **more):
        if images:
            images = self.attach(images, session)
        return chat_run.send_params(settings or self.settings(), prompt, images, session, **more)

    def attach(self, images, session):
        return store_reads.attach(self.storage, list(images), session).result()

    def test_it_counts_what_the_next_turn_then_sends_and_writes_nothing(self):
        session, tasks = self.talk(2)
        settings = self.settings(system='Be brief.', thinking='low')
        for more in ({'session': session}, {}, {'session': session, 'images': [PNG]},
                     {'session': session, 'tool_names': ['kit_read']}):
            with self.subTest(**more):
                before = (self.db.runs.context_details(session), len(self.engine.list_tasks({'pageSize': 100})['tasks']))
                calls = len(self.calls)
                params = self.params(settings=settings, **more)
                self.assertEqual(self.engine.count_tokens(params), {'tokens': 10})
                self.assertEqual((self.db.runs.context_details(session),
                                  len(self.engine.list_tasks({'pageSize': 100})['tasks'])), before)
                self.assertEqual(len(self.calls), calls)
                asked = json.loads(json.dumps({key: self.asked[-1][key] for key in ('messages', 'tools', 'model', 'thinking')}))
                task = self.reach(self.engine.send(params)['id'], *rec.TERMINAL)
                self.assertEqual(task['status']['state'], rec.COMPLETED)
                self.assertEqual(asked, {key: self.calls[calls][key] for key in asked})
        self.assertEqual(self.asked[-1]['timeout'], 10)

    def test_an_edit_is_counted_without_what_it_replaces(self):
        session, tasks = self.talk(3)
        later = [tree.tree() for tree in self.readers(session)][1:]
        self.engine.count_tokens(chat_run.edit_params(self.settings(), later, 'Instead.', [], session))
        messages = self.asked[-1]['messages']
        self.assertEqual((len(messages), messages[-1]), (3, {'role': 'user', 'content': 'Instead.'}))

    def readers(self, session):
        details = self.engine.list_tasks({'contextId': session, 'pageSize': 100})['tasks']
        ids = sorted((task['id'] for task in details), key=lambda each: self.db.runs.get_run(each)['created_at'])
        return SessionReader.fold([self.db.runs.get_run(each) | {'events': self.db.runs.read_events(each)} for each in ids])

    def test_what_is_refused_and_the_host_s_words(self):
        session, _tasks = self.talk(1)
        with self.assertRaises(SessionNotFoundError):
            self.engine.count_tokens(self.params(session='00000000-0000-4000-8000-000000000000'))
        agent = loop.send_params('Go.', rec.target('a41d', 'one'))
        with self.assertRaises(UnsupportedOperationError):
            self.engine.count_tokens(agent)
        raw = self.params()
        raw['message']['parts'].append(rec.raw_part(TWO_PAGES, 'application/pdf', 'a.pdf'))
        with self.assertRaises(InvalidParamsError):
            self.engine.count_tokens(raw)
        with patch.object(OllamaProvider, 'capabilities', LOCAL_SERVER), self.assertRaises(UnsupportedOperationError):
            self.engine.count_tokens(self.params(session=session))
        self.assertEqual(self.asked, [])

        def refused(_kwargs):
            raise ProviderError('Unknown parameter: x.')
        self.tokens = refused
        with self.assertRaisesRegex(EngineError, 'Unknown parameter: x.'):
            self.engine.count_tokens(self.params(session=session))


if __name__ == '__main__':
    unittest.main()
