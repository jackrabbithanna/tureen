"""Single responses without widgets: the request record a tab fills in, and a run through the engine from its
request to the prompt its model is sent, its events, and how it ends."""
import base64
import threading
import unittest
from unittest.mock import patch

import engine_modes
import test_engine
from engine_kind import WAIT, until
from provider_fixture import LIMITED, limited_host, provider_patch
from src import generate_run
from src.engine import events as ev
from src.engine import reader as rd
from src.engine import records as rec
from src.providers import REFUSAL, Declined, RequestCancelled
from src.providers.registry import PROVIDERS
from src.records import ModelTarget, RequestSettings, ViewState, WireOptions
from test_chat_run import AS_TEXT, CUT_WORDS, DECLINED, DECLINED_PLAIN, HOST_CUT_WORDS, REPLAYED, ChatCase
import store_reads

PNG = base64.b64encode(b'\x89PNG\r\n\x1a\n' + b'a lantern').decode('ascii')


class GenerateCase(ChatCase):
    """The application's generate kind, its host's raw generate replaced: each call takes the next of `script`."""
    leave_out = ('chat', 'generate')

    def setUp(self):
        self.generated = []
        self.script_generate = []
        patcher = provider_patch('generate', side_effect=self.generate)
        patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()

    def generate(self, host=None, **kwargs):
        self.generated.append({key: value for key, value in kwargs.items() if key != 'cancellable'})
        self.generated[-1]['cancellable'] = kwargs['cancellable']
        if self.script_generate:
            return self.script_generate.pop(0)(kwargs)
        return iter([dict(response='A lantern.', done=False), dict(response='', done=True, done_reason='stop',
                                                                 prompt_eval_count=4, eval_count=2)])

    def single(self, prompt='Describe a lantern.', settings=None, images=(), context_id=None):
        attached = store_reads.attach(self.storage, list(images), context_id).result() if images else []
        return self.engine.send(generate_run.send_params(settings or self.settings(), prompt, attached, context_id))


class RecordTests(GenerateCase):
    def test_the_record_holds_what_is_sent_and_reads_back_the_same(self):
        settings = RequestSettings(ModelTarget('a41d', None, 'one'), WireOptions(
            options={'temperature': 0.3}, system='Be brief.', thinking=True, format={'type': 'object'}, keep_alive=60,
            logprobs=True, top_logprobs=2, tools=[{'type': 'function', 'function': {'name': 'never'}}]))
        record = generate_run.request_record(settings)
        self.assertEqual(record['kind'], 'generate')
        self.assertNotIn('tools', record)  # a single response offers none
        again = generate_run.settings_from_record(record)
        self.assertEqual(again.wire, WireOptions(options={'temperature': 0.3}, system='Be brief.', thinking=True,
                                                 format={'type': 'object'}, keep_alive=60, logprobs=True,
                                                 top_logprobs=2))
        self.assertEqual((again.target.host_id, again.target.model, again.endpoint), ('a41d', 'one', 'generate'))
        self.assertIn('generate', rec.KINDS)

    def test_the_panel_s_state_and_the_host_s_name_go_with_the_record(self):
        # Whether statistics are shown, and the panel's own state, as a chat's; tools and sources are offered
        # in neither, so kept in neither. The host's name and address as it was sent, to be shown after.
        view = ViewState(show_stats=False, output_mode='json', schema_text='{"type": "object"}', tools_enabled=True,
                         tools_text='[]', knowledge={'enabled': False, 'selection': {'a': 1}}, query_override='q')
        settings = RequestSettings(ModelTarget('a41d', 'http://127.0.0.1:11434', 'one', 'Study box'),
                                   WireOptions(format={'type': 'object'}), view)
        record = generate_run.request_record(settings)
        self.assertEqual(record['editor'], {'showStats': False, 'outputMode': 'json',
                                            'schemaText': '{"type": "object"}'})
        self.assertEqual(record['target'], rec.target('a41d', 'one', 'Study box', 'http://127.0.0.1:11434'))
        again = generate_run.settings_from_record(record)
        self.assertEqual(again.view, ViewState(show_stats=False, output_mode='json', schema_text='{"type": "object"}'))
        self.assertEqual(again.target, ModelTarget('a41d', 'http://127.0.0.1:11434', 'one', 'Study box'))
        task = self.single(settings=self.settings(view=ViewState(show_stats=False)))
        self.reach(task['id'], rec.COMPLETED)
        self.assertFalse(generate_run.settings_from_record(self.tree(task['id'])['fields']['request']).view.show_stats)

    def test_a_stop_before_anything_is_said_closes_with_how_long_the_host_was_asked(self):
        entered = threading.Event()

        def silent(kwargs):
            entered.set()
            until(kwargs['cancellable'].is_cancelled, timeout=WAIT, message='The request was never stopped')
            raise RequestCancelled()
            yield  # a generator
        self.script_generate.append(silent)
        task = self.single()
        self.assertTrue(entered.wait(WAIT))
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        figures = self.stored(task['id'])[-1][1]['metadata'][ev.TUREEN]
        self.assertTrue(figures['asked'])
        self.assertGreater(figures['elapsedSeconds'], 0)


class RunTests(GenerateCase):
    def test_one_prompt_is_sent_to_raw_generate_with_no_history_and_ends_as_a_chat_reply_does(self):
        self.script_generate.append(lambda kwargs: iter([
            dict(thinking='Light. ', done=False), dict(response='A lantern ', done=False),
            dict(response='glows.', done=False),
            dict(response='', done=True, done_reason='stop', prompt_eval_count=4, eval_count=3)]))
        task = self.single(settings=self.settings(system='Be brief.', thinking=True, options={'temperature': 0.3},
                                                  format={'type': 'object'}, keep_alive='5m', logprobs=True,
                                                  top_logprobs=2), images=[PNG])
        self.reach(task['id'], rec.COMPLETED)
        sent = {key: value for key, value in self.generated[-1].items() if key != 'cancellable'}
        self.assertEqual(sent, dict(model='one', prompt='Describe a lantern.', system='Be brief.', thinking=True,
                                    images=[PNG], options={'temperature': 0.3}, format={'type': 'object'},
                                    keep_alive='5m', logprobs=True, top_logprobs=2))
        kinds = [event['type'] for _s, event in self.stored(task['id'])]
        self.assertEqual(kinds, [ev.RUN_STARTED, ev.REASONING_START, ev.REASONING_MESSAGE_START,
                                 ev.REASONING_MESSAGE_END, ev.REASONING_END, ev.TEXT_MESSAGE_START,
                                 ev.TEXT_MESSAGE_END, ev.RUN_FINISHED])
        end = self.stored_of(task['id'], ev.TEXT_MESSAGE_END)[-1]['metadata'][ev.TUREEN]
        self.assertEqual((end['status'], end['metrics']['eval_count'], end['doneReason']), ('complete', 3, 'stop'))
        messages = self.messages(task['id'])
        self.assertEqual([m['text'] for m in messages], ['Describe a lantern.', 'A lantern glows.'])
        self.assertEqual(rd.find(self.tree(task['id']), rd.REASONING)['fields']['text'], 'Light. ')
        # Each response is its own: the next one in the session is sent no history.
        second = self.single('And a candle?', context_id=task['contextId'])
        self.reach(second['id'], rec.COMPLETED)
        self.assertEqual(self.generated[-1]['prompt'], 'And a candle?')
        self.assertEqual(self.engine.get_session({'contextId': task['contextId']})['title'], 'Describe a lantern.')

    def test_a_host_without_raw_generate_refuses_in_today_s_words(self):
        with patch.dict(PROVIDERS, LIMITED):
            host = limited_host(self.storage)
            settings = RequestSettings(ModelTarget(host['id'], None, 'one'))
            task = self.single(settings=settings)
            self.reach(task['id'], rec.FAILED)
        self.assertEqual(self.generated, [])
        status = self.task(task['id'])['status']
        self.assertIn('This server does not offer single responses. Open a chat to use it.', str(status['message']))

    def test_a_stop_mid_stream_keeps_the_text_and_cancels_the_run(self):
        entered = threading.Event()

        def stalled(kwargs):
            yield dict(response='Half', done=False)
            entered.set()
            until(kwargs['cancellable'].is_cancelled, timeout=WAIT, message='The request was never stopped')
            raise RequestCancelled()
        self.script_generate.append(stalled)
        task = self.single()
        self.assertTrue(entered.wait(WAIT))
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        end = self.stored_of(task['id'], ev.TEXT_MESSAGE_END)[-1]['metadata'][ev.TUREEN]
        self.assertEqual(end['status'], 'stopped')
        self.assertEqual(self.messages(task['id'])[-1]['text'], 'Half')

    def test_reasoning_alone_cut_off_at_its_length_fails_in_words(self):
        # WP-241: the stored run's second turn, replayed; the cap the tab named in the words, or the host.
        for options, words in (({'num_predict': 4096}, CUT_WORDS.format(4096) + AS_TEXT),
                               (None, HOST_CUT_WORDS + AS_TEXT)):
            with self.subTest(options=options):
                self.script_generate.append(lambda kwargs: iter([
                    dict(thinking=REPLAYED, done=False),
                    dict(response='', done=True, done_reason='length', prompt_eval_count=4, eval_count=4096)]))
                task = self.single(settings=self.settings(thinking=True, options=options))
                self.reach(task['id'], rec.FAILED)
                closing = self.stored(task['id'])[-1][1]
                self.assertEqual((closing['type'], closing['code'], closing['message']),
                                 (ev.RUN_ERROR, 'length', words))
                end = self.stored_of(task['id'], ev.TEXT_MESSAGE_END)[-1]['metadata'][ev.TUREEN]
                self.assertEqual((end['status'], end['error'], end['doneReason']), ('failed', words, 'length'))
                self.assertEqual(len(self.generated), 1)  # not asked again
                self.generated.clear()
                self.assertWellFormed(task['id'])

    def test_a_response_the_model_declined_fails_with_its_code_and_keeps_what_came(self):
        # WP-245: by a type whose single responses may be declined; before any output and mid-stream.
        for before, text, words in (((), '', DECLINED), ((dict(response='Part', done=False),), 'Part', DECLINED_PLAIN)):
            with self.subTest(text=text):
                def refused(kwargs, before=before, words=words):
                    yield from before
                    raise Declined(words, kind='answer')
                self.script_generate.append(refused)
                task = self.single()
                self.reach(task['id'], rec.FAILED)
                closing = self.stored(task['id'])[-1][1]
                self.assertEqual((closing['type'], closing['code'], closing['message']), (ev.RUN_ERROR, REFUSAL, words))
                end = self.stored_of(task['id'], ev.TEXT_MESSAGE_END)[-1]['metadata'][ev.TUREEN]
                self.assertEqual((end['status'], end['error']), ('failed', words))
                self.assertEqual(self.messages(task['id'])[-1]['text'], text)
                self.assertEqual(len(self.generated), 1)  # not asked again
                self.generated.clear()
                self.assertWellFormed(task['id'])

    def test_a_reply_that_ends_early_fails_with_what_it_said(self):
        self.script_generate.append(lambda kwargs: iter([dict(response='Cut', done=False)]))
        task = self.single()
        self.reach(task['id'], rec.FAILED)
        end = self.stored_of(task['id'], ev.TEXT_MESSAGE_END)[-1]['metadata'][ev.TUREEN]
        self.assertEqual((end['status'], end['error']), ('failed', 'Response ended before completion.'))
        self.assertEqual(self.messages(task['id'])[-1]['text'], 'Cut')

    def test_the_model_is_in_use_only_while_the_run_works(self):
        entered, release = threading.Event(), threading.Event()

        def held(kwargs):
            yield dict(response='Hold', done=False)
            entered.set()
            release.wait(WAIT)
            yield dict(response='', done=True)
        self.script_generate.append(held)
        task = self.single()
        self.assertTrue(entered.wait(WAIT))
        from src.lanes import model_key
        # Held twice while the host answers: by the run, from its start to its end, and by its request.
        self.assertEqual(self.context.services.models.active,
                         {model_key(self.storage.get_host('a41d'), 'one'): 2})
        release.set()
        self.reach(task['id'], rec.COMPLETED)
        until(lambda: self.context.services.models.active == {}, timeout=WAIT)


# The tests that cannot apply over the socket: the mark in each one's source, and why (see `engine_modes`).
EXCLUDED: dict = {}
engine_modes.over_socket(globals(), test_engine.EngineCase, EXCLUDED)


if __name__ == '__main__':
    unittest.main()
