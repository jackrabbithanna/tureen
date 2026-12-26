"""The `phase` of an OpenAI reply's message items (WP-345), against a loopback server that answers with scripted
streams: read from the stream and kept with the reply as what it carried is, and sent back with its text, cut where
its items were; a reply with none, one of another model and one whose text is not what it was, sent as before; and a
chat and an agent's run through the engine, after a restart too, and a model-to-model conversation. No GTK."""
import copy
import json
import unittest
from dataclasses import replace

from src.engine import events as ev
from src.engine import records as rec
from src.engine.artifacts import read_whole
from src.providers import carried_for
from src.providers import openai_platform as platform
from src.providers.openai_platform import OpenAIProvider, input_items
from src.records import ModelTarget, RequestSettings, WireOptions
from test_agent_loop import AgentCase
from test_chat_run import LoopCase
from test_model_conversation_run import ConversationCase
from test_openai_search import NANO, USER, EngineHost, Host, ended, event, item

LUNA = 'gpt-6-luna'
LOOKING, ANSWER = 'I’ll look it up.', 'It’s blue.'
MADE = {'provider': 'openai_official', 'hostId': 'host', 'model': NANO, 'summarised': False}


def spoken(index, words, phase=None):
    """A message item as the stream gives it: begun, its text in two pieces, ended; `phase` on both ends."""
    fields = dict({'type': 'message', 'role': 'assistant'}, **({'phase': phase} if phase else {}))
    half = len(words) // 2
    return [event('response.output_item.added', output_index=index, item=dict(fields, content=[])),
            *[event('response.output_text.delta', output_index=index, delta=piece)
              for piece in (words[:half], words[half:])],
            item(index, **fields, content=[{'type': 'output_text', 'text': words, 'annotations': []}])]


def called(index, call_id='call_test_1'):
    return item(index, type='function_call', call_id=call_id, name='kit_read', arguments='{"key": "sky"}')


def phases(*spans):
    return {'value': json.dumps([list(span) for span in spans]), 'type': 'phase'}


def reply(words, phase=None):
    """An assistant message as it is sent back."""
    return dict({'role': 'assistant', 'content': words}, **({'phase': phase} if phase else {}))


class ReadTests(Host, unittest.TestCase):
    def last(self, *lines):
        self.server.replies = [[*lines, ended()]]
        chunks = list(OpenAIProvider(self.url).chat(NANO, USER))
        return ''.join(chunk['message']['content'] for chunk in chunks), chunks[-1]['message']

    def test_each_item_s_phase_is_kept_with_the_length_of_its_text(self):
        for lines, words, kept in (
                (spoken(0, ANSWER, 'final_answer'), ANSWER, [phases(('final_answer', len(ANSWER)))]),
                (spoken(0, LOOKING, 'commentary') + spoken(1, ANSWER, 'final_answer'), LOOKING + ANSWER,
                 [phases(('commentary', len(LOOKING)), ('final_answer', len(ANSWER)))]),
                (spoken(0, LOOKING) + spoken(1, ANSWER, 'final_answer'), LOOKING + ANSWER,
                 [phases((None, len(LOOKING)), ('final_answer', len(ANSWER)))]),
                (spoken(0, ANSWER, 'a_later_one'), ANSWER, [phases(('a_later_one', len(ANSWER)))]),
                (spoken(0, '', 'commentary') + spoken(1, ANSWER, 'final_answer'), ANSWER,
                 [phases(('final_answer', len(ANSWER)))])):
            with self.subTest(kept=kept):
                said, message = self.last(*lines)
                self.assertEqual((said, message['carried']), (words, kept))

    def test_a_reply_with_no_phase_or_no_text_keeps_none(self):
        for lines in (spoken(0, ANSWER), spoken(0, '', 'commentary') + [called(1)],
                      [event('response.output_text.delta', delta='Hi')]):
            self.assertNotIn('carried', self.last(*lines)[1])

    def test_it_is_kept_after_the_reasoning_whose_places_are_as_before(self):
        def thought(index, value):
            return item(index, type='reasoning', encrypted_content=value, summary=[])
        message = self.last(thought(0, 'a'), *spoken(1, LOOKING, 'commentary'), thought(2, 'b'), called(3))[1]
        self.assertEqual(message['carried'], [{'value': 'a', 'type': 'reasoning'},
                                              {'value': 'b', 'type': 'reasoning', 'call': 0},
                                              phases(('commentary', len(LOOKING)))])


class SentTests(unittest.TestCase):
    def sent(self, words, *carried):
        return input_items([dict(reply(words), carried=list(carried))])

    def test_the_text_goes_back_as_its_items_each_with_its_phase(self):
        self.assertEqual(self.sent(ANSWER, phases(('final_answer', len(ANSWER)))), [reply(ANSWER, 'final_answer')])
        both = phases(('commentary', len(LOOKING)), (None, 3), ('a_later_one', len(ANSWER) - 3))
        self.assertEqual(self.sent(LOOKING + ANSWER, both), [
            reply(LOOKING, 'commentary'), reply(ANSWER[:3]), reply(ANSWER[3:], 'a_later_one')])

    def test_a_text_the_lengths_do_not_fit_goes_back_whole_with_no_phase(self):
        kept = phases(('commentary', 4), ('final_answer', 6))
        for words, part in (('Edited.', kept), ('0123456789 and more', kept), ('0123456789', phases()),
                            ('0123456789', phases(('commentary', 0), ('final_answer', 10))),
                            ('0123456789', phases(('commentary', -1), ('final_answer', 11))),
                            ('0123456789', phases((7, 10))), ('0123456789', phases(('commentary', '10'))),
                            ('0123456789', {'value': 'no JSON', 'type': 'phase'}),
                            ('0123456789', {'value': '7', 'type': 'phase'}), ('0123456789', {'type': 'phase'})):
            with self.subTest(words=words, part=part):
                self.assertEqual(self.sent(words, part), [reply(words)])

    def test_it_is_sent_beside_the_reasoning_and_also_where_that_was_refused(self):
        call = {'id': 'call_test_1', 'function': {'name': 'kit_read', 'arguments': {'key': 'sky'}}}
        history = [dict(reply(LOOKING), tool_calls=[call], carried=[
            {'value': 'enc', 'type': 'reasoning', 'call': 0}, phases(('commentary', len(LOOKING)))])]
        function = {'type': 'function_call', 'call_id': 'call_test_1', 'name': 'kit_read', 'arguments': '{"key": "sky"}'}
        self.assertEqual(input_items(history), [
            reply(LOOKING, 'commentary'), {'type': 'reasoning', 'encrypted_content': 'enc', 'summary': []}, function])
        self.assertEqual(input_items(history, carry=False), [reply(LOOKING, 'commentary'), function])

    def test_a_reply_of_another_model_or_host_is_sent_as_one_that_kept_none(self):
        plain = [USER[0], reply(ANSWER), USER[0]]
        history = copy.deepcopy(plain)
        history[1]['carried'] = [dict(MADE, **phases(('final_answer', len(ANSWER))))]

        def given(host, kind, model):
            return json.dumps(input_items(carried_for(history, OpenAIProvider.capabilities, host, kind, model)))
        self.assertIn('"phase": "final_answer"', given('host', 'openai_official', NANO))
        for made in (('host', 'openai_official', LUNA), ('other', 'openai_official', NANO), ('host', 'openai', NANO)):
            with self.subTest(made=made):
                self.assertEqual(given(*made), json.dumps(input_items(plain)))


class ChatTests(EngineHost, LoopCase):
    def ask(self, prompt, *replies, context_id=None):
        self.server.replies = list(replies)
        settings = self.settings(NANO)
        settings = replace(settings, target=replace(settings.target, host_id=self.HOST))
        task = self.made(prompt, context_id, settings, tool_names=['kit_read'])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        return task

    def said(self, index=-1):
        """The replies and calls request `index` holds, in order."""
        return [entry if 'role' in entry else entry['type'] for entry in self.bodies()[index]['input']
                if entry.get('role') != 'user']

    def test_a_preamble_a_call_and_an_answer_go_back_with_each_phase_after_a_restart_too(self):
        first = self.ask('Which colour?', [*spoken(0, LOOKING, 'commentary'), called(1), ended()],
                         [*spoken(0, ANSWER, 'final_answer'), ended()])
        turn = [reply(LOOKING, 'commentary'), 'function_call', 'function_call_output']
        self.assertEqual(self.said(), turn)
        self.restart()
        self.ask('Sure?', [*spoken(0, LOOKING, 'commentary'), *spoken(1, 'Yes.', 'final_answer'), ended()],
                 context_id=first['contextId'])
        self.assertEqual(self.said(), [*turn, reply(ANSWER, 'final_answer')])
        # Two items of one response, their text one reply of the chat's.
        self.ask('Thanks.', [*spoken(0, 'Bye.'), ended()], context_id=first['contextId'])
        self.assertEqual(self.said(), [*turn, reply(ANSWER, 'final_answer'), reply(LOOKING, 'commentary'),
                                       reply('Yes.', 'final_answer')])
        # Kept in the log alone.
        kept = self.stored_of(first['id'], ev.REASONING_ENCRYPTED_VALUE)
        self.assertEqual([self.ours(event)['encryptedValueType'] for event in kept], [platform.PHASE] * 2)
        for format in ('json', 'markdown'):
            made = self.engine.export_session({'contextId': first['contextId'], 'format': format})
            self.assertNotIn(b'final_answer', read_whole(self.engine, made['artifactId'])[0])

    def test_a_reply_with_no_phase_is_sent_back_as_before(self):
        first = self.ask('Which colour?', [*spoken(0, LOOKING), called(1), ended()], [*spoken(0, ANSWER), ended()])
        self.ask('Sure?', [*spoken(0, 'Yes.'), ended()], context_id=first['contextId'])
        self.assertEqual(self.said(), [reply(LOOKING), 'function_call', 'function_call_output', reply(ANSWER)])
        self.assertNotIn('phase', json.dumps(self.bodies()))


class AgentTests(EngineHost, AgentCase):
    def test_a_run_sends_each_reply_back_with_its_phase_and_a_later_run_does(self):
        self.server.replies = [[*spoken(0, LOOKING, 'commentary'), called(1), ended()],
                               [*spoken(0, LOOKING, 'commentary'), called(1, 'call_test_2'), ended()],
                               [*spoken(0, ANSWER, 'final_answer'), ended()]]
        task = self.run_agent(target=rec.target(self.HOST, NANO), tools=['kit_read'])
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.closing(task['id']))
        self.restart()
        self.server.replies = [[*spoken(0, ANSWER, 'final_answer'), ended()]]
        later = self.run_agent(target=rec.target(self.HOST, NANO), tools=['kit_read'], context_id=task['contextId'])
        self.assertEqual(later['status']['state'], rec.COMPLETED, self.closing(later['id']))
        spoken_in = [[entry for entry in body['input'] if entry.get('role') == 'assistant'] for body in self.bodies()]
        looking = reply(LOOKING, 'commentary')
        self.assertEqual(spoken_in, [[], [looking], [looking] * 2, [looking, looking, reply(ANSWER, 'final_answer')]])
        # Each request begins with the bytes of the one before it.
        for before, after in zip(self.bodies(), self.bodies()[1:]):
            self.assertEqual(json.dumps(after['input'][:len(before['input'])]), json.dumps(before['input']))


class ConversationTests(EngineHost, ConversationCase):
    def test_a_participant_s_own_turn_goes_back_with_its_phase_and_the_other_s_as_the_user_s(self):
        self.server.replies = [[*spoken(0, words, 'final_answer'), ended()] for words in ('One.', 'Two.', 'Three.', 'Four.')]
        people = [RequestSettings(ModelTarget(self.HOST, None, NANO), WireOptions()) for _ in range(2)]
        task = self.send(rounds=2, people=people)
        self.assertEqual(self.reach(task['id'], *rec.TERMINAL)['status']['state'], rec.COMPLETED)
        self.assertEqual([entry for entry in self.bodies()[2]['input'] if entry['role'] != 'system'][-2:],
                         [reply('One.', 'final_answer'), {'role': 'user', 'content': 'Two.'}])


if __name__ == '__main__':
    unittest.main()
