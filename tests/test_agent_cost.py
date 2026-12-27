"""An agent's run against what it costs and what fits (WP-106), without widgets: the orchestrator's own spending under
the cost budget with the tools', a host that reports no price, the request measured against the model's context and
refused before it is sent, the warning near it, the output cap, a reply cut off as it wrote a call or as it reasoned,
and thinking off unless switched on. A scripted host whose model lists may carry prices and a context length."""
import json
import unittest
from dataclasses import replace
from unittest.mock import patch

import engine_modes
import test_engine
from src.agent import context as contexts
from src.agent import loop
from src import chat_run, comparison, model_conversation
from src.chat_run import reply_cost, usage_of
from src.engine import events as ev
from src.engine import records as rec
from src.providers import LOCAL_SERVER, OllamaProvider, thinking_values
from src.settings_registry import DEFAULT_AUTO_OUTPUT_MOST, MAX_OUTPUT
from src.records import MODEL_DEFAULT
from test_agent_loop import AgentCase
from test_chat_run import REPLAYED, answering, bare, broken, call, done, piece

BUDGET = 'limits.cost_budget'
# A dollar per thousand input tokens, two per thousand output: a reply of done(1000, 500) costs 0.002.
PRICES = {'prompt': '0.000001', 'completion': '0.000002'}
CAPABLE = ['completion', 'tools', 'thinking']
# The most the scripted models take.
MOST = 131072


def priced(**more):
    return dict({'capabilities': CAPABLE, 'pricing': PRICES}, **more)


def cut(prompt=None, output=None):
    """The last chunk of a reply its host cut off at the output cap."""
    return dict(done(prompt, output), done_reason='length')


class CostCase(AgentCase):
    """The agent's run with models of the scripted host beside the chat tests': `extra`, by name, each with the
    details the catalog gives for it (prices, a context length); read at each request, so a test may change them."""

    def setUp(self):
        self.extra = {'priced': priced(), 'small': {'capabilities': CAPABLE}}
        super().setUp()

    def open(self):
        runtime = super().open()
        listed = runtime.context.services.catalog.models.side_effect
        runtime.context.services.catalog.models.side_effect = lambda connection, cancel=None, refresh=False: [
            *listed(connection, cancel, refresh), *[(name, dict(details)) for name, details in self.extra.items()]]
        return runtime

    def agent(self, model, *replies, **fields):
        return self.run_agent(*replies, target=rec.target('a41d', model), **fields)

    def ends(self, task_id):
        """Tureen's metadata on each of the run's replies' ends, in order."""
        return [self.ours(event) for event in self.stored_of(task_id, ev.TEXT_MESSAGE_END)
                if self.ours(event).get('status')]


class PureTests(unittest.TestCase):
    def test_a_reply_s_cost_is_the_host_s_figure_else_its_tokens_at_the_listed_prices(self):
        usage = ev.token_usage('openrouter', 'm', 1000, 500, cached_input_tokens=400)
        self.assertAlmostEqual(reply_cost(priced(), usage, done()), 0.001 + 0.001)
        cached = priced(pricing=dict(PRICES, input_cache_read='0.0000001'))
        self.assertAlmostEqual(reply_cost(cached, [usage], done()), 600e-6 + 400e-7 + 0.001)
        self.assertEqual(reply_cost(None, usage, dict(done(), cost=0.25)), 0.25)
        # Written to a cache (WP-251): at its own price where listed, taken from those at the prompt's; without one,
        # at the prompt's; a count that does not fit beside the cached one is left out; the host's own cost wins.
        both = priced(pricing=dict(PRICES, input_cache_read='0.0000001', input_cache_write='0.00000125'))
        written = ev.token_usage('openrouter', 'm', 1000, 500, cached_input_tokens=400, cache_write_input_tokens=100)
        self.assertAlmostEqual(reply_cost(both, written, done()), 500e-6 + 400e-7 + 100 * 125e-8 + 0.001)
        self.assertAlmostEqual(reply_cost(cached, written, done()), 600e-6 + 400e-7 + 0.001)
        self.assertAlmostEqual(reply_cost(priced(), written, done()), 0.001 + 0.001)
        alone = priced(pricing=dict(PRICES, input_cache_write='0.00000125'))
        self.assertAlmostEqual(reply_cost(alone, written, done()), 900e-6 + 100 * 125e-8 + 0.001)
        for count in (601, -1):
            entry = dict(written, cacheWriteInputTokens=count)
            self.assertAlmostEqual(reply_cost(both, entry, done()), 600e-6 + 400e-7 + 0.001)
        self.assertEqual(reply_cost(both, written, dict(done(), cost=0.5)), 0.5)
        # Not known: no prices, a price missing, no counts, or a figure that is no amount.
        for details, given, last in (({'capabilities': CAPABLE}, usage, done()),
                                     ({'pricing': {'prompt': '0.1'}}, usage, done()),
                                     (priced(), None, done()), (priced(), ev.token_usage('o', 'm', 10), done()),
                                     (None, usage, dict(done(), cost=float('nan')))):
            self.assertIsNone(reply_cost(details, given, last))

    def test_a_reply_s_usage_holds_what_was_written_to_a_cache_within_its_prompt(self):
        last = dict(done(1000, 500), prompt_eval_cached_count=400, prompt_eval_cache_write_count=100)
        self.assertEqual(usage_of('openrouter', 'm', last), ev.token_usage(
            'openrouter', 'm', 1000, 500, cached_input_tokens=400, cache_write_input_tokens=100))
        # A zero is a count; one above the prompt's, or none to measure it against, is left out.
        self.assertEqual(usage_of('openrouter', 'm', dict(last, prompt_eval_cache_write_count=0))['cacheWriteInputTokens'],
                         0)
        for count, prompt in ((1001, 1000), (-1, 1000), (5, None), (601, 1000)):
            given = dict(last, prompt_eval_count=prompt, prompt_eval_cache_write_count=count)
            self.assertNotIn('cacheWriteInputTokens', usage_of('openrouter', 'm', given))
        # The two parts are disjoint: a usage whose parts overlap, as a marked Gemini request through OpenRouter gave
        # (WP-242), keeps the cached count and leaves the written one out, in each of the three that make a usage.
        overlap = {'prompt_eval_count': 7035, 'eval_count': 5, 'prompt_eval_cached_count': 7033,
                   'prompt_eval_cache_write_count': 7033}
        for make in (chat_run._usage, comparison._usage, model_conversation._usage):
            with self.subTest(module=make.__module__):
                made = make('openrouter', 'm', overlap)
                self.assertEqual((made['inputTokens'], made['cachedInputTokens']), (7035, 7033))
                self.assertNotIn('cacheWriteInputTokens', made)
                made = make('openrouter', 'm', dict(overlap, prompt_eval_cached_count=None))
                self.assertEqual(made['cacheWriteInputTokens'], 7033)  # no cached count: it fits alone
                made = make('openrouter', 'm', dict(overlap, prompt_eval_cached_count=2, prompt_eval_cache_write_count=2))
                self.assertEqual((made['cachedInputTokens'], made['cacheWriteInputTokens']), (2, 2))

    def test_the_estimate_counts_text_tools_and_images_and_takes_the_host_s_count_when_higher(self):
        messages = [{'role': 'system', 'content': 'x' * 400}, {'role': 'user', 'content': 'y' * 40, 'images': ['Zm9v']}]
        plain = contexts.estimate(messages)
        self.assertGreater(plain, 110 + contexts.IMAGE_TOKENS)
        self.assertLess(plain, 150 + contexts.IMAGE_TOKENS)  # the image's base64 is not counted as text
        tools = [{'type': 'function', 'function': {'name': 'n', 'description': 'd' * 400}}]
        self.assertGreater(contexts.estimate(messages, tools), plain + 100)
        size = contexts.measure(messages, None, 2000, 100)
        self.assertEqual((size.used, size.estimate, size.limit, size.over), (plain, plain, 2000, False))
        # The count the host gave the request before, and the estimate of what was added since.
        size = contexts.measure(messages, None, 2000, 200, previous=(plain - 50, 1800))
        self.assertEqual(size.used, 1850)
        self.assertTrue(size.over and size.near)
        self.assertEqual(contexts.measure(messages, None, None, previous=(plain, 1)).used, plain)  # never lower
        self.assertEqual(contexts.window({'context_length': 8192, 'max_context_length': 32768}).limit, 8192)
        self.assertEqual(contexts.window({'max_context_length': 32768}).limit, 32768)
        self.assertIsNone(contexts.window({'context_length': 0}).limit)
        self.assertFalse(contexts.measure(messages, None, None).near)

    def test_a_host_that_sets_the_context_per_request_has_the_one_the_model_is_loaded_with_or_none(self):
        ollama = {'context_length': 131072, 'parameters': 'num_ctx                        8192\nstop "<|end|>"'}
        most = {'context_length': 131072}
        for details, options, loaded, limit in ((ollama, None, None, 8192), (ollama, None, 4096, 4096),
                                                (most, None, 4096, 4096), (most, None, None, None),
                                                (most, {'num_ctx': 2048}, 4096, 2048), (ollama, {'num_ctx': 10 ** 6},
                                                                                        None, 131072),
                                                ({}, None, 4096, 4096), (None, None, None, None)):
            with self.subTest(details=details, options=options, loaded=loaded):
                found = contexts.window(details, options, True, loaded)
                self.assertEqual((found.limit, found.most), (limit, (details or {}).get('context_length')))
        # Elsewhere the details' own figure, a `num_ctx` sent first.
        self.assertEqual(contexts.window(most, {'num_ctx': 2048}).limit, 2048)
        self.assertEqual(contexts.window(ollama, None, False, 4096).limit, 131072)
        self.assertEqual(contexts.measure([], None, None, most=131072).figures(),
                         {'estimate': 0, 'tokens': 0, 'output': 0, 'most': 131072})

    def test_the_output_cap_is_worked_out_for_each_model(self):
        # WP-240: empty (None) is automatic, the least of the model's own most, a quarter of its context and
        # `DEFAULT_AUTO_OUTPUT_MOST`, `FLAT_OUTPUT` where neither of the first two is known; 0 sends none; a number is
        # fixed, brought down to the model's own most alone; a host or model that takes no cap is sent none.
        self.assertEqual((contexts.FLAT_OUTPUT, DEFAULT_AUTO_OUTPUT_MOST), (8192, 32768))

        def given(most=None, length=None):
            details = {'max_completion_tokens': most} if most else {}
            return details, contexts.Window(length, length)
        rows = (
            ('its own most within a large context', None, given(4096, 262144), True, 4096),
            ('its own most above a quarter of the context', None, given(100000, 65536), True, 16384),
            ('a local model at a 4096 context, no most', None, given(None, 4096), True, 1024),
            ('nothing known', None, given(), True, contexts.FLAT_OUTPUT),
            ('nothing known, no details at all', None, (None, contexts.Window(None)), True, contexts.FLAT_OUTPUT),
            ('its own most alone, above the ceiling', None, given(100000), True, DEFAULT_AUTO_OUTPUT_MOST),
            ('its own most alone', None, given(2048), True, 2048),
            ('a quarter of a large context, above the ceiling', None, given(None, 10 ** 6), True,
             DEFAULT_AUTO_OUTPUT_MOST),
            ('its own most and its context, above the ceiling', None, given(100000, 10 ** 6), True,
             DEFAULT_AUTO_OUTPUT_MOST),
            ('a number below its own most', 2000, given(4096, 131072), True, 2000),
            ('a number above its own most', 10000, given(4096, 131072), True, 4096),
            ('a number above the ceiling and the quarter, kept', 50000, given(100000, 131072), True, 50000),
            ('a number above the quarter, nothing else known', 3000, given(None, 4096), True, 3000),
            ('a number, nothing known', 300, given(), True, 300),
            ('0', 0, given(4096, 131072), True, None),
            ('0, nothing known', 0, given(), True, None),
            ('a model that takes no cap, automatic', None, given(4096, 131072), False, None),
            ('a model that takes no cap, a number', 2000, given(4096, 131072), False, None),
            ('a model that takes no cap, 0', 0, given(), False, None),
        )
        for name, setting, (details, window), takes, cap in rows:
            with self.subTest(name):
                self.assertEqual(contexts.output_cap(setting, window, details, takes), cap)

    def test_thinking_is_sent_where_the_model_offers_it_and_else_left_to_the_model(self):
        for details, wish, sent in (({'capabilities': CAPABLE}, False, False), ({'capabilities': CAPABLE}, True, True),
                                    ({'thinking_levels': ['low', 'high']}, False, None),
                                    ({'thinking_levels': [False, 'low']}, False, False),
                                    ({'details': {'family': 'gpt-oss'}}, False, None),
                                    ({'capabilities': ['completion']}, False, None),
                                    (None, False, None), ({'capabilities': CAPABLE}, None, None),
                                    ({'capabilities': CAPABLE}, 'default', None), (None, 'default', None),
                                    ({'thinking_levels': ['low', 'high']}, 'default', None),
                                    *[({'capabilities': CAPABLE}, level, level) for level in ('low', 'medium', 'high', 'max')],
                                    ({'thinking_levels': ['low', 'high']}, 'max', None),
                                    ({'thinking_levels': ['low', 'high']}, True, None),
                                    ({'capabilities': CAPABLE}, 'huge', None)):
            with self.subTest(details=details, wish=wish):
                self.assertIs(loop.sent_thinking(wish, details), sent)
        self.assertEqual(thinking_values({'capabilities': ['completion']}), [None])


class BudgetTests(CostCase):
    def test_the_orchestrator_s_replies_alone_reach_the_budget_and_a_raise_lets_it_go_on(self):
        self.db.settings.set(BUDGET, 0.003)
        task = self.agent('priced', [piece('One.', calls=[call('kit_read', key='a')]), done(1000, 500)],
                          [piece('Two.', calls=[call('kit_read', key='b')]), done(1000, 500)])
        # Two replies spent 0.004, past the budget: the third request is asked about, not made.
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual([end['cost'] for end in self.ends(task['id'])], [ev.cost(0.002), ev.cost(0.002)])
        item = self.asked(task['id'])
        limit = self.ours(item)['limit']
        self.assertEqual((item['reason'], limit['key'], limit['value']), (ev.LIMIT, BUDGET, 0.003))
        self.assertEqual(item['message'], 'This run has spent its budget of $0.003. Allow $0.004 more?')
        self.assertEqual([option['optionId'] for option in self.ours(item)['options']], ['limit_raise', 'limit_finish'])
        self.assertAlmostEqual(self.ours(self.closing(task['id']))['cost']['amount'], 0.004)
        self.script += [answering(piece('All done.'), done(1000, 500))]
        task = self.respond(task['id'], 'limit_raise')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('All done.')])
        self.assertWellFormed(task['id'])

    def test_finish_here_ends_the_run_with_the_limit_s_note_and_its_last_words(self):
        self.db.settings.set(BUDGET, 0.001)
        task = self.agent('priced', [piece('Looking.', calls=[call('kit_read', key='a')]), done(1000, 500)])
        self.assertEqual(self.ours(self.asked(task['id']))['limit']['key'], BUDGET)
        task = self.respond(task['id'], 'limit_finish')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 1)
        figures = self.ours(self.closing(task['id']))
        self.assertEqual((figures['limit'], figures['note']), ({'key': BUDGET, 'value': 0.001}, 'Limit reached'))
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('Looking.')])

    def test_with_nobody_to_ask_the_budget_ends_the_run(self):
        self.db.settings.set(BUDGET, 0.001)
        task = self.agent('priced', [piece('Looking.', calls=[call('kit_read', key='a')]), done(1000, 500)],
                          profile='cli')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.ours(self.closing(task['id']))['limit'], {'key': BUDGET, 'value': 0.001})

    def test_the_tools_spending_and_the_replies_add_up(self):
        # The reply costs 0.002 and the counted tool 0.25: neither alone passes 0.251, together they do.
        self.db.settings.set(BUDGET, 0.251)
        task = self.agent('priced', [piece(calls=[bare('kit_counted')]), done(1000, 500)])
        self.assertEqual(self.kit['kit_counted'].calls, [{}])
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.ours(self.asked(task['id']))['limit']['key'], BUDGET)
        self.assertAlmostEqual(self.ours(self.closing(task['id']))['cost']['amount'], 0.252)

    def test_a_host_with_no_price_leaves_the_spending_unknown_and_stops_nothing(self):
        self.db.settings.set(BUDGET, 0)
        task = self.agent('small', [piece(calls=[call('kit_read', key='a')]), done(1000, 500)],
                          [piece('Done.'), done(1000, 500)])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual([end.get('cost') for end in self.ends(task['id'])], [None, None])
        self.assertNotIn('cost', self.ours(self.closing(task['id'])))

    def test_a_cost_the_host_reports_counts_where_no_price_is_listed(self):
        self.db.settings.set(BUDGET, 0.1)
        task = self.agent('small', [piece(calls=[call('kit_read', key='a')]), dict(done(10, 5), cost=0.2)])
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual(self.ends(task['id'])[0]['cost'], ev.cost(0.2))
        self.assertEqual(self.ours(self.asked(task['id']))['limit']['key'], BUDGET)


class ContextTests(CostCase):
    """The scripted host is Ollama's kind, which sets the context per request: the model's details give the most it
    takes (`MOST`), and the context it is loaded with is its parameters' `num_ctx`, or what its running models say."""

    def first_size(self):
        """The plain estimate of a run's first request, as the scripted host received it."""
        self.agent('small', [piece('Hello.'), done()])
        sent = self.calls[-1]
        return contexts.estimate(sent['messages'], sent['tools'])

    def kept(self, length):
        """The model's details: the most it takes, and `num_ctx` `length` among its parameters (a Modelfile's)."""
        self.extra['small'] = {'capabilities': CAPABLE, 'context_length': MOST,
                               'parameters': f'num_ctx                        {length}\ntemperature 0.7'}

    def loaded(self, length):
        """The model's details say the most it takes; the host's running models, that it is loaded with `length`."""
        self.extra['small'] = {'capabilities': CAPABLE, 'context_length': MOST}
        self.running.return_value = [{'name': 'small:latest', 'model': 'small:latest', 'context_length': length,
                                      'size': 1}]

    def test_a_request_too_large_for_the_context_loaded_is_not_sent_and_the_run_ends_in_words(self):
        self.kept(500)
        task = self.agent('small')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.calls, [])  # the host was asked nothing
        figures = self.ours(self.closing(task['id']))
        full = figures[loop.CONTEXT_FULL]
        # Automatic: a quarter of the context is kept for the reply (WP-240).
        self.assertEqual((full['limit'], full['most'], full['output']), (500, MOST, 125))
        self.assertGreater(full['tokens'], 500)
        self.assertEqual(figures['note'], f'The next request was not sent: with 125 tokens kept for the reply it would '
                                          f'need about {full["tokens"] + 125} tokens, and the model’s context holds 500.')
        self.assertEqual(self.steps(task['id']), [])  # no turn was made
        self.assertWellFormed(task['id'])

    def test_the_size_the_host_says_it_loaded_rules_and_the_count_before_is_used(self):
        # The first request is the one that loads the model, so the host is asked after it, once, what it loaded:
        # 20000. Its reply says the host counted 16000 tokens, so the second, with the cap worked out again for it
        # (a quarter, 5000) kept, would pass 20000 though its own estimate is far below, and far below the most the
        # model takes.
        size = self.first_size()
        self.assertLess(size + 5000, 0.8 * 20000)
        self.loaded(20000)
        self.running.reset_mock()
        task = self.agent('small', [piece('Partly done.', calls=[call('kit_read', key='a')]), done(16000, 20)])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 2)  # the probe's and this run's first: nothing older than the task to summarise
        self.assertTrue(self.ours(self.closing(task['id']))['note'].startswith('The next request was not sent: with '
                                                                               '5000 tokens kept for the reply'))
        self.assertEqual(self.running.call_count, 1)
        first, = self.ends(task['id'])
        self.assertNotIn('limit', first[loop.CONTEXT])  # not known before the model was loaded
        self.assertEqual(first[loop.CONTEXT]['most'], MOST)
        full = self.ours(self.closing(task['id']))[loop.CONTEXT_FULL]
        self.assertEqual((full['limit'], full['most']), (20000, MOST))
        self.assertGreaterEqual(full['tokens'], 16000)
        self.assertLess(full['estimate'], 16000)
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('Partly done.')])

    def test_a_num_ctx_the_request_is_sent_with_rules(self):
        self.loaded(20000)
        given = loop.AgentKind._wire
        own = patch.object(loop.AgentKind, '_wire', lambda kind, context, tools, *more: replace(
            given(kind, context, tools, *more), options={'num_ctx': 600}))
        own.start()
        self.addCleanup(own.stop)
        task = self.agent('small')
        self.assertEqual(self.calls, [])
        self.assertEqual(self.ours(self.closing(task['id']))[loop.CONTEXT_FULL]['limit'], 600)

    def test_a_request_near_the_context_is_warned_of_once(self):
        size = self.first_size()
        self.db.settings.set(MAX_OUTPUT, 100)
        self.kept(int((size + 100) / 0.85))
        task = self.agent('small', [piece(calls=[call('kit_read', key='a')]), done()],
                          [piece(calls=[call('kit_read', key='b')]), done()], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        ends = self.ends(task['id'])
        self.assertEqual([end.get(loop.NEAR_FULL) for end in ends], [True, None, None])
        self.assertTrue(all(contexts.was_near(end[loop.CONTEXT]) for end in ends))
        self.assertEqual(ends[0][loop.CONTEXT]['output'], 100)

    def test_the_loaded_size_warns_where_the_most_would_not(self):
        # The second request and a quarter of the context, its cap once the context is learned (WP-240), reach 85%.
        length = int(self.first_size() / 0.6)
        self.loaded(length)
        task = self.agent('small', [piece(calls=[call('kit_read', key='a')]), done()], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        ends = self.ends(task['id'])
        self.assertEqual([end.get(loop.NEAR_FULL) for end in ends], [None, True])  # the first, before it was loaded
        self.assertEqual((ends[1][loop.CONTEXT]['limit'], ends[1][loop.CONTEXT]['most']), (length, MOST))

    def test_with_neither_the_context_is_not_known_and_nothing_is_refused_or_warned(self):
        # The most the model takes is no limit: Ollama may have loaded it with far less.
        self.extra['small'] = {'capabilities': CAPABLE, 'context_length': 1000}
        task = self.agent('small', [piece(calls=[call('kit_read', key='a')]), done(10 ** 9, 5)],
                          [piece('Done.'), done(10 ** 9, 5)])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.running.call_count, 1)  # asked once the model was loaded, and it listed nothing
        ends = self.ends(task['id'])
        self.assertEqual([end.get(loop.NEAR_FULL) for end in ends], [None, None])
        self.assertNotIn('limit', ends[1][loop.CONTEXT])
        self.assertEqual(ends[1][loop.CONTEXT]['most'], 1000)
        self.assertGreaterEqual(ends[1][loop.CONTEXT]['tokens'], 10 ** 9)  # measured, and nothing refused

    def test_a_host_that_does_not_set_the_context_per_request_has_its_details_figure(self):
        # As LM Studio's or OpenRouter's: the context its details give is the model's, and no running model is asked.
        kind = patch.object(OllamaProvider, 'capabilities', replace(LOCAL_SERVER, context_size=False,
                                                                     running_models=False))
        kind.start()
        self.addCleanup(kind.stop)
        self.extra['small'] = {'capabilities': CAPABLE, 'context_length': 500}
        task = self.agent('small')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.ours(self.closing(task['id']))[loop.CONTEXT_FULL]['limit'], 500)
        self.assertEqual(self.running.call_count, 0)


class RequestTests(CostCase):
    def test_the_output_cap_is_sent_and_zero_leaves_it_to_the_host(self):
        # Automatic, with nothing of the model known: the flat cap (WP-240).
        self.agent('small', [piece('Done.'), done()])
        self.assertEqual(self.calls[-1]['options'], {'num_predict': contexts.FLAT_OUTPUT})
        for value, sent in ((300, {'num_predict': 300}), (0, {}), (None, {'num_predict': contexts.FLAT_OUTPUT})):
            with self.subTest(value=value):
                self.db.settings.set(MAX_OUTPUT, value)
                self.agent('small', [piece('Done.'), done()])
                self.assertEqual(self.calls[-1]['options'], sent)

    def test_a_reply_cut_off_as_it_wrote_a_call_runs_none_and_is_told_so(self):
        task = self.agent('small', [piece('Reading.', calls=[call('kit_read', key='a'), call('kit_read', key='b')]),
                                    cut()], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.kit['kit_read'].calls, [])
        self.assertEqual(self.stored_of(task['id'], ev.TOOL_CALL_START), [])
        self.assertEqual(self.calls[1]['messages'][-1], {'role': 'user', 'content': loop.CUT_OFF})
        first = self.ends(task['id'])[0]
        self.assertEqual((first['again'], first['cutCalls'], first['doneReason']), (loop.CUT, 2, 'length'))
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('Done.')])
        self.assertWellFormed(task['id'])

    def test_cut_off_twice_running_the_run_fails(self):
        task = self.agent('small', [piece(calls=[call('kit_read', key='a')]), cut()],
                          [piece(calls=[call('kit_read', key='b')]), cut()])
        task = self.reach(task['id'], *rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.FAILED)
        self.assertEqual(self.kit['kit_read'].calls, [])
        self.assertEqual(self.closing(task['id'])['code'], 'length')

    def test_a_reply_of_reasoning_alone_cut_off_is_told_once_and_then_fails_in_words_naming_the_cap(self):
        # WP-241, the stored run replayed: turn 1 reads, turn 2 is reasoning alone with its calls written as text in it,
        # cut at the cap; told once, cut so again, the run fails in words. Nothing of the reasoning is run.
        self.db.settings.set(MAX_OUTPUT, 4096)
        task = self.agent('small', [piece('Reading.', calls=[call('kit_read', key='a')]), done()],
                          [piece(thinking=REPLAYED), cut(10, 4096)], [piece(thinking=REPLAYED), cut(10, 4096)])
        task = self.reach(task['id'], *rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.FAILED)
        self.assertEqual(len(self.calls), 3)
        self.assertEqual([options['num_predict'] for options in (sent['options'] for sent in self.calls)],
                         [4096] * 3)
        self.assertEqual(self.calls[2]['messages'][-1], {
            'role': 'user', 'content': f'{loop.CUT_REASONING} You wrote tool calls as text in your reasoning. Those '
                                       'are never run.'})
        self.assertNotIn(loop.CUT_REASONING, json.dumps(self.calls[1]['messages']))
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}])
        self.assertEqual(len(self.stored_of(task['id'], ev.TOOL_CALL_START)), 1)
        ends = self.ends(task['id'])
        self.assertEqual([(end.get('again'), end.get(loop.CALLS_AS_TEXT), end['status']) for end in ends],
                         [(None, None, 'complete'), (loop.CUT_REASONED, True, 'complete'), (None, True, 'failed')])
        words = ('The model’s reply was cut off at its length limit of 4096 tokens while it was still reasoning, even '
                 'when told so. Raise Maximum reply length, or turn thinking off for this model. The model wrote its '
                 'tool calls as text in its reasoning, which Tureen does not run.')
        closing = self.closing(task['id'])
        self.assertEqual((closing['code'], closing['message']), ('length', words))
        self.assertEqual(ends[2]['error'], words)
        self.assertWellFormed(task['id'])

    def test_with_no_cap_sent_the_words_say_the_host_cut_it(self):
        self.db.settings.set(MAX_OUTPUT, 0)
        task = self.agent('small', [piece(thinking='Hmm, let me think.'), cut()],
                          [piece(thinking='Hmm, still.'), cut()])
        task = self.reach(task['id'], *rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.FAILED)
        self.assertEqual(self.calls[0]['options'], {})
        self.assertEqual(self.calls[1]['messages'][-1], {'role': 'user', 'content': f'Do it.\n\n{loop.CUT_REASONING}'})
        closing = self.closing(task['id'])
        self.assertEqual((closing['code'], closing['message']), (
            'length', 'The host cut the model’s reply off at its length limit while it was still reasoning, even when '
                      'told so. Turn thinking off for this model, or use a model with more room for a reply.'))

    def test_told_once_a_model_that_then_answers_completes(self):
        task = self.agent('small', [piece(thinking='Hmm.'), cut()], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('Done.')])
        self.assertEqual(self.ends(task['id'])[0]['again'], loop.CUT_REASONED)
        # A reply cut off as it wrote a call, after one cut off as it reasoned, is told of its own cut; the note sent
        # with the request before stays in its place (WP-243).
        task = self.agent('small', [piece(thinking='Hmm.'), cut()], [piece(calls=[call('kit_read', key='a')]), cut()],
                          [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.calls[-1]['messages'][-1]['content'],
                         f'Do it.\n\n{loop.CUT_REASONING}\n\n{loop.CUT_OFF}')
        self.assertEqual(self.kit['kit_read'].calls, [])

    def test_a_reply_cut_off_with_reasoning_and_a_call_is_a_cut_call(self):
        # Read before its calls are dropped, it is no reply of reasoning alone.
        task = self.agent('small', [piece(thinking='Hmm, <tool_call>', calls=[call('kit_read', key='a')]), cut()],
                          [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.kit['kit_read'].calls, [])
        self.assertTrue(self.calls[1]['messages'][-1]['content'].endswith(loop.CUT_OFF))
        self.assertNotIn(loop.CUT_REASONING, self.calls[1]['messages'][-1]['content'])
        first = self.ends(task['id'])[0]
        self.assertEqual((first['again'], first['cutCalls'], first.get(loop.CALLS_AS_TEXT)), (loop.CUT, 1, None))

    def test_a_cut_call_then_cut_reasoning_is_told_and_a_second_cut_reasoning_fails(self):
        task = self.agent('small', [piece(calls=[call('kit_read', key='a')]), cut()],
                          [piece(thinking='Hmm.'), cut()], [piece(thinking='Hmm again.'), cut()])
        task = self.reach(task['id'], *rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.FAILED)
        self.assertEqual(len(self.calls), 3)
        self.assertTrue(self.calls[1]['messages'][-1]['content'].endswith(loop.CUT_OFF))
        self.assertTrue(self.calls[2]['messages'][-1]['content'].endswith(loop.CUT_REASONING))
        self.assertEqual([end.get('again') for end in self.ends(task['id'])], [loop.CUT, loop.CUT_REASONED, None])
        self.assertEqual(self.closing(task['id'])['code'], 'length')

    def test_a_failed_request_between_two_cut_reasonings_keeps_the_note_and_the_second_fails(self):
        self.db.settings.set(MAX_OUTPUT, 300)
        self.script += [answering(piece(thinking='Hmm.'), cut()), broken(), answering(piece(thinking='Hmm.'), cut())]
        task = self.reach(self.agent('small')['id'], *rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.FAILED)
        self.assertEqual(len(self.calls), 3)
        for sent in self.calls[1:]:
            self.assertTrue(sent['messages'][-1]['content'].endswith(loop.CUT_REASONING))
        closing = self.closing(task['id'])
        self.assertEqual((closing['code'], closing['message']), ('length', loop.reasoning_cut_off(300, False)))
        self.assertIn('of 300 tokens', closing['message'])

    def test_thinking_is_the_model_s_default_unless_the_request_or_the_session_says(self):
        first = self.agent('small', [piece('Done.'), done()])
        self.assertIsNone(self.calls[-1]['thinking'])
        self.assertEqual(self.db.runs.get_run(first['id'])['request']['thinking'], MODEL_DEFAULT)
        self.agent('small', [piece('Done.'), done()], thinking=True)
        self.assertIs(self.calls[-1]['thinking'], True)
        # The session's choice is its next runs', a request's own choice first.
        context_id = first['contextId']
        self.engine.update_session({'contextId': context_id, 'settingsChange': {
            'request': {'kind': 'agent', 'thinking': True}}})
        task = self.agent('small', [piece('Done.'), done()], context_id=context_id)
        self.assertIs(self.calls[-1]['thinking'], True)
        self.assertIs(self.db.runs.get_run(task['id'])['request']['thinking'], True)
        self.agent('small', [piece('Done.'), done()], context_id=context_id, thinking=False)
        self.assertIs(self.calls[-1]['thinking'], False)
        # Model default by name, whatever the session holds.
        self.engine.update_session({'contextId': context_id, 'settingsChange': {
            'request': {'kind': 'agent', 'thinking': 'high'}}})
        self.agent('small', [piece('Done.'), done()], context_id=context_id)
        self.assertEqual(self.calls[-1]['thinking'], 'high')
        self.agent('small', [piece('Done.'), done()], context_id=context_id, thinking=MODEL_DEFAULT)
        self.assertIsNone(self.calls[-1]['thinking'])
        # What does not read in the session's settings is nothing said.
        self.engine.update_session({'contextId': context_id, 'settingsChange': {
            'request': {'kind': 'agent', 'thinking': 'huge'}}})
        task = self.agent('small', [piece('Done.'), done()], context_id=context_id)
        self.assertEqual(self.db.runs.get_run(task['id'])['request']['thinking'], MODEL_DEFAULT)
        # A model that does not think is sent nothing of it.
        self.extra['small'] = {'capabilities': ['completion', 'tools']}
        self.agent('small', [piece('Done.'), done()], thinking=True)
        self.assertIsNone(self.calls[-1]['thinking'])

    def test_the_request_is_light_with_the_figures_it_keeps(self):
        task = self.agent('priced', [piece('Done.'), done(1000, 500)])
        end, = self.ends(task['id'])
        self.assertEqual(set(end[loop.CONTEXT]), {'estimate', 'tokens', 'output'})
        self.assertEqual(json.loads(json.dumps(end[loop.CONTEXT])), end[loop.CONTEXT])
        self.assertEqual(self.ours(self.closing(task['id']))['cost'], ev.cost(0.002))


# The tests that cannot apply over the socket: the mark in each one's source, and why (see `engine_modes`).
EXCLUDED: dict = {}
engine_modes.over_socket(globals(), test_engine.EngineCase, EXCLUDED)

if __name__ == '__main__':
    unittest.main()
