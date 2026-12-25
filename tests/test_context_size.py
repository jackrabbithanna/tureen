"""A context size the person gives a model (step 14, WP-323), without widgets: what `agent.context.window` makes of it
on each kind of host, its bounds, the engine's calls and who may make them, and what a run does with it on a scripted
host. On a host that reports nothing it is what the warning, the summary, the cut of a result and the reply's cap go by;
on Ollama it goes with every request to the model as `num_ctx`, since a model loaded at one size and asked at another is
loaded again."""
import unittest
from dataclasses import replace
from unittest.mock import patch

import test_comparison_run
import test_generate_run
import test_model_conversation_run
import test_model_tools
import test_own_calls
from src import chat_run
from src.agent import blocks
from src.agent import context as contexts
from src.agent import loop, questions
from src.agent import summary as summaries
from src.context import describe_context, estimate_context
from src.engine import events as ev
from src.engine import records as rec
from src.engine.errors import HostNotFoundError, InvalidParamsError, SettingRefusedError
from src.providers import LOCAL_SERVER, OllamaProvider
from src.records import WireOptions
from src.settings_registry import MAX_OUTPUT
from test_agent_cost import CAPABLE, MOST
from test_agent_subagents import SubagentCase, spawn, wait
from test_agent_summary import SummaryCase, counting, reading, summary
from test_chat_run import ChatCase, call, done, piece
from tool_kit import KitTool

# A server that says nothing of its models' context and takes none with a request.
SILENT = replace(LOCAL_SERVER, context_size=False, running_models=False)


def silent():
    return patch.object(OllamaProvider, 'capabilities', SILENT)


class WindowTests(unittest.TestCase):
    def test_a_host_that_sets_it_per_request_is_sent_the_size_and_its_own_num_ctx_rules(self):
        most, file = {'context_length': MOST}, {'context_length': MOST, 'parameters': 'num_ctx 8192'}
        for details, options, loaded, limit in ((most, None, None, 32768), (most, None, 4096, 32768),
                                                (file, None, None, 32768), (None, None, None, 32768),
                                                (most, {'num_ctx': 2048}, 4096, 2048),
                                                ({'context_length': 16384}, None, None, 16384)):
            with self.subTest(details=details, options=options, loaded=loaded):
                found = contexts.window(details, options, True, loaded, given=32768)
                self.assertEqual((found.limit, found.most), (limit, (details or {}).get('context_length')))
                # The request holds the same, so that what the host loads and what Tureen reckons with agree.
                sent = contexts.with_context(WireOptions(options=options or {}), details, True, 32768)
                self.assertEqual(sent.options, {'num_ctx': limit})

    def test_elsewhere_it_only_lowers_what_the_host_reports_or_stands_alone(self):
        for details, limit in (({'context_length': 8192, 'max_context_length': MOST}, 8192),
                               ({'context_length': MOST}, 32768), ({'max_context_length': 16384}, 16384),
                               ({}, 32768), (None, 32768)):
            with self.subTest(details=details):
                self.assertEqual(contexts.window(details, None, False, given=32768).limit, limit)
                self.assertEqual(contexts.window(details, None, False, given=32768).most,
                                 contexts.window(details).most)
        self.assertEqual(contexts.window({'context_length': MOST}, {'num_ctx': 2048}, given=32768).limit, 2048)
        wire = WireOptions(options={'seed': 1})
        self.assertIs(contexts.with_context(wire, {'context_length': MOST}, False, 32768), wire)

    def test_with_none_given_every_window_request_and_estimate_is_as_before(self):
        for details in ({'context_length': MOST, 'parameters': 'num_ctx 8192'}, {'max_context_length': 4096}, {}, None):
            for options in (None, {}, {'num_ctx': 2048}):
                for per_request in (True, False):
                    for loaded in (None, 4096):
                        self.assertEqual(contexts.window(details, options, per_request, loaded, given=None),
                                         contexts.window(details, options, per_request, loaded))
                    wire = WireOptions(options=options or {})
                    self.assertIs(contexts.with_context(wire, details, per_request, None), wire)
                    self.assertIsNone(contexts.capacity(details, options, per_request, None))
        said = [{'role': 'user', 'content': 'x' * 400}]
        for options, warns in (({}, False), ({'num_ctx': 100}, True), ({'num_ctx': 200}, False)):
            self.assertEqual(estimate_context(said, WireOptions(options=options))['warning'], warns)

    def test_an_estimate_goes_by_the_size_and_says_it(self):
        said, wire = [{'role': 'user', 'content': 'x' * 6000}], WireOptions()
        made = estimate_context(said, wire, capacity=contexts.capacity(None, wire.options, False, 1800))
        self.assertTrue(made['warning'])
        words = describe_context(made)
        self.assertIn('Explicit context: 1800', words)
        self.assertNotIn('server default', words)

    def test_the_bounds(self):
        for value in (None, contexts.CONTEXT_LEAST, contexts.CONTEXT_MOST):
            self.assertEqual(contexts.check_size(value), value)
        for value in (0, 1023, 100_000_001, True, 4096.0, '4096'):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'from 1024 to 100000000'):
                contexts.check_size(value)
            self.assertIsNone(contexts.given_size(value))


class CallTests(test_own_calls.OwnCase):
    MODEL = {'hostId': 'a41d', 'model': 'one'}

    def test_it_is_set_read_changed_and_removed_beside_the_edit_format(self):
        get, change = self.engine.get_model_settings, self.engine.set_model_settings
        self.assertEqual(get(self.MODEL), {'editFormat': 'tool', 'layer': None, 'contextSize': None})
        self.assertEqual(change({**self.MODEL, 'contextSize': 32768}), {'changed': True})
        self.assertEqual(change({**self.MODEL, 'contextSize': 32768}), {'changed': False})
        self.assertEqual(get(self.MODEL), {'editFormat': 'tool', 'layer': None, 'contextSize': 32768})
        self.assertIsNone(get({'hostId': 'a41d', 'model': 'two'})['contextSize'])
        self.assertIsNone(get({'hostId': 'b52e', 'model': 'one'})['contextSize'])
        self.assertEqual(change({**self.MODEL, 'contextSize': None, 'editFormat': 'block'}), {'changed': True})
        self.assertEqual(get(self.MODEL), {'editFormat': 'block', 'layer': 'model', 'contextSize': None})
        self.assertIsNone(self.db.settings.model_setting('a41d', 'one', contexts.KEY))
        self.assertEqual(change({**self.MODEL, 'contextSize': None}), {'changed': False})

    def test_what_is_out_of_bounds_or_names_nothing_is_refused_and_writes_nothing(self):
        for size in (0, 1023, 100_000_001):
            with self.subTest(size=size), self.assertRaisesRegex(SettingRefusedError, 'from 1024 to 100000000'):
                self.engine.set_model_settings({**self.MODEL, 'contextSize': size, 'editFormat': 'block'})
        for params in ({}, {'contextSize': 'large'}, {'contextSize': True}, {'contextSize': 4096, 'more': 1}):
            with self.subTest(params=params), self.assertRaises(InvalidParamsError):
                self.engine.set_model_settings({**self.MODEL, **params})
        with self.assertRaises(HostNotFoundError):
            self.engine.set_model_settings({'hostId': 'gone', 'model': 'one', 'contextSize': 4096})
        self.assertIsNone(self.db.settings.model_setting('a41d', 'one', contexts.KEY))
        self.assertIsNone(self.db.settings.model_setting('a41d', 'one', blocks.KEY))

    def test_a_host_removed_takes_its_models_sizes(self):
        self.engine.set_model_settings({**self.MODEL, 'contextSize': 4096})
        self.engine.delete_host({'id': 'a41d'})
        self.assertIsNone(self.db.settings.model_setting('a41d', 'one', contexts.KEY))


class SizeCase(SummaryCase):
    """An agent's run with the model `small`, given a size."""

    def give(self, size, model='small'):
        self.db.settings.set_model_setting('a41d', model, contexts.KEY, size)


class SilentTests(SizeCase):
    """The done test: a server that reports no context."""

    def setUp(self):
        super().setUp()
        able = silent()
        able.start()
        self.addCleanup(able.stop)
        self.extra['small'] = {'capabilities': CAPABLE}

    def test_the_warning_at_the_share_and_a_summary_before_the_request_is_refused(self):
        self.give(32768)
        task = self.start(*(counting(reading(number), 15) for number in (1, 2, 3, 4)), summary(),
                          [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        ends = self.ends(task['id'])
        self.assertEqual([end[loop.CONTEXT]['limit'] for end in ends], [32768] * 5)
        # The host counts each request fifteen times its estimate: the fourth, reckoned at 27,577, is past four
        # fifths, and the fifth would not fit, so that what came before is summarised and the run goes on, its next
        # request near the end again.
        self.assertEqual([end.get(loop.NEAR_FULL) for end in ends], [None, None, None, True, True])
        self.assertEqual([made['reason'] for made in self.summaries(task['id'])], [summaries.FULL])
        self.assertTrue(all('num_ctx' not in call['options'] for call in self.calls))  # it only tells Tureen

    def test_a_result_is_held_to_an_eighth_of_it_and_the_cap_to_a_quarter(self):
        self.db.settings.clear(MAX_OUTPUT)
        handed = []
        given = KitTool.run

        def run(tool, args, ctx, cancel):
            handed.append(ctx.result_bytes)
            return given(tool, args, ctx, cancel)
        for size, tokens, cap in ((None, 4096, 8192), (32768, 4096, 8192), (65536, 8192, 16384)):
            with self.subTest(size=size), patch.object(KitTool, 'run', run):
                if size:
                    self.give(size)
                self.go([piece(calls=[call('kit_read', key='a')]), done()], [piece('Done.'), done()])
                self.assertEqual(handed.pop(), 4 * tokens)
                self.assertEqual(self.calls[-1]['options']['num_predict'], cap)

    def test_a_size_over_the_one_the_host_reports_changes_no_figure(self):
        self.extra['small'] = {'capabilities': CAPABLE, 'context_length': 16384}
        plain = self.go([piece('Done.'), done()])
        self.give(65536)
        given = self.go([piece('Done.'), done()])
        self.assertEqual(self.ends(plain['id'])[0][loop.CONTEXT], self.ends(given['id'])[0][loop.CONTEXT])
        self.assertEqual(self.calls[-1]['options'], self.calls[-2]['options'])

    def test_a_change_reaches_the_next_run(self):
        for size in (32768, 65536):
            self.give(size)
            task = self.go([piece('Done.'), done()])
            self.assertEqual(self.ends(task['id'])[0][loop.CONTEXT]['limit'], size)


class OllamaTests(SizeCase):
    def test_every_request_of_a_run_holds_it_and_what_the_host_says_loaded_does_not_undo_it(self):
        self.unknown()
        self.give(32768)
        self.running.return_value = [{'name': 'small', 'context_length': 4096}]
        task = self.go(reading(1), [piece('Done.'), done()])
        self.assertEqual([call['options']['num_ctx'] for call in self.calls], [32768, 32768])
        self.assertEqual([end[loop.CONTEXT]['limit'] for end in self.ends(task['id'])], [32768, 32768])
        self.running.assert_not_called()

    def test_a_summary_s_request_holds_it_too(self):
        self.unknown()
        self.give(8192)
        first = reading(1)
        self.go([*first[:-1], done(8000, 5)], summary(), [piece('Done.'), done()])
        self.assertEqual({call['options'].get('num_ctx') for call in self.calls}, {8192})

    def test_it_is_never_past_the_most_the_model_takes_and_none_is_sent_with_none_given(self):
        self.extra['small'] = {'capabilities': CAPABLE, 'context_length': 16384}
        self.go([piece('Done.'), done()])
        self.assertNotIn('num_ctx', self.calls[-1]['options'])
        self.give(65536)
        self.go([piece('Done.'), done()])
        self.assertEqual(self.calls[-1]['options']['num_ctx'], 16384)

    def test_the_answerer_of_a_server_s_question_asks_at_the_same_size(self):
        self.give(32768, 'one')
        app, target = self.runtime.context, {'hostId': 'a41d', 'model': 'one'}
        asked = questions.answerer(app, target, WireOptions(), None)
        with patch.object(questions, 'prompt', lambda question: [{'role': 'user', 'content': 'x'}]), \
                patch.object(questions, 'check_target', lambda *args: chat_run.check_target(*args[:4])), \
                patch.object(questions, 'stream_model', return_value=(['{"action": "decline"}'], {})) as stream:
            self.assertEqual(asked('question'), {'action': 'decline'})
            self.assertEqual(asked('another'), {'action': 'decline'})
        self.assertEqual([call.args[4].options for call in stream.call_args_list], [{'num_ctx': 32768}] * 2)


class ChildTests(SubagentCase):
    def test_a_sub_agent_with_another_model_goes_by_its_own_model_s_size(self):
        for model, size in (('one', 32768), ('two', 65536)):
            self.db.settings.set_model_setting('a41d', model, contexts.KEY, size)
        self.child('Look.', lambda kwargs: iter([piece('Seen.'), done()]))
        task = self.go([piece(calls=[spawn('Look.', name='Ada', model={'host': 'Local', 'name': 'two'})]), done()],
                       [piece(calls=[wait('Ada')]), done()], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        asked, = self.asked['Look.']
        self.assertEqual((asked['model'], asked['options']['num_ctx']), ('two', 65536))
        self.assertEqual({(call['model'], call['options']['num_ctx']) for call in self.calls}, {('one', 32768)})


class ChatTests(ChatCase):
    def give(self, size):
        self.db.settings.set_model_setting('a41d', 'one', contexts.KEY, size)

    def estimate(self, task):
        end, = [event for event in self.stored_of(task['id'], ev.TEXT_MESSAGE_END)
                if 'contextEstimate' in event.get('metadata', {}).get(ev.TUREEN, {})]
        return end['metadata'][ev.TUREEN]['contextEstimate']

    def test_a_turn_on_ollama_is_sent_it_and_its_own_option_wins(self):
        self.give(32768)
        kept = []
        made = chat_run.Caller

        def caller(*args):
            kept.append(made(*args))
            return kept[-1]
        with patch.object(chat_run, 'Caller', caller):
            task = self.made()
            self.assertEqual(self.calls[-1]['options'], {'num_ctx': 32768})
            self.assertEqual(self.estimate(task)['explicit_context'], 32768)
            own_size = self.made(settings=self.settings(options={'num_ctx': 2048}))
        self.assertEqual(self.calls[-1]['options'], {'num_ctx': 2048})
        self.assertEqual(self.estimate(own_size)['explicit_context'], 2048)
        self.assertEqual([one.context for one in kept], [32768, 2048])
        # The record is what the person sent: the size is the model's, and not kept as the turn's own option.
        self.assertIsNone(self.db.runs.get_run(task['id'])['request'].get('options'))

    def test_elsewhere_it_warns_and_is_not_sent(self):
        with silent():
            plain = self.made('word ' * 1000)
            self.assertEqual((self.estimate(plain)['explicit_context'], self.estimate(plain)['warning']), (None, False))
            self.give(1300)
            given = self.made('word ' * 1000)
        self.assertEqual((self.estimate(given)['explicit_context'], self.estimate(given)['warning']), (1300, True))
        self.assertEqual(self.calls[-1]['options'], self.calls[-2]['options'])

    def test_with_none_given_a_request_is_as_before(self):
        self.made()
        self.assertEqual(self.calls[-1]['options'], {})


class GenerateTextTests(test_model_tools.ModelCase):
    def test_the_request_holds_it(self):
        self.in_session('generate_text', {'prompt': 'Hi', 'max_tokens': 60})
        self.db.settings.set_model_setting('a41d', 'one', contexts.KEY, 32768)
        self.in_session('generate_text', {'prompt': 'Hi', 'max_tokens': 60})
        self.assertEqual([chat['options'] for chat in self.chats],
                         [{'num_predict': 60}, {'num_predict': 60, 'num_ctx': 32768}])


class ComparisonTests(test_comparison_run.ComparisonCase):
    def test_each_model_is_sent_its_own(self):
        self.db.settings.set_model_setting('a41d', 'one', contexts.KEY, 32768)
        self.made()
        self.assertEqual({kwargs['model']: kwargs['options'] for _host, kwargs in self.calls},
                         {'one': {'num_ctx': 32768}, 'two': {}})


class ConversationTests(test_model_conversation_run.ConversationCase):
    def test_each_participant_is_sent_its_own_model_s_and_its_estimate_goes_by_it(self):
        task = self.send(rounds=1)
        self.reach(task['id'], *rec.TERMINAL)
        plain = [kwargs['options'] for _host, kwargs in self.calls]
        self.assertTrue(all('num_ctx' not in options for options in plain))
        people = self.people()
        first = people[0].target
        self.db.settings.set_model_setting(first.host_id, first.model, contexts.KEY, 32768)
        task = self.send(rounds=1)
        self.reach(task['id'], *rec.TERMINAL)
        sent = [kwargs['options'].get('num_ctx') for _host, kwargs in self.calls[len(plain):]]
        self.assertEqual(sent, [32768, None])


class SingleTests(test_generate_run.GenerateCase):
    def test_a_single_response_is_sent_it(self):
        self.db.settings.set_model_setting('a41d', 'one', contexts.KEY, 32768)
        self.reach(self.single()['id'], *rec.TERMINAL)
        self.assertEqual(self.generated[-1]['options'], {'num_ctx': 32768})


if __name__ == '__main__':
    unittest.main()
