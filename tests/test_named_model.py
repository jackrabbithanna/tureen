"""The agent's default instructions on a model the user names (step 12, WP-280): the two sentences, and the user's own
task on the scripted catalogue of eight hosts (`test_tureen_tools.store`), run by a scripted model that does what they
say: it finds the name with `list_models` by host and a word, or names a near one and is told the three, asks
`gpt-6-luna` on OpenAI and says so. A session's own instructions and a saved agent's are sent as they are."""
import json
import unittest

import test_agent_loop
from provider_fixture import provider_patch
from src.cli import agents as cli_agents
from src.engine import records as rec
from src.settings_registry import DEFAULT_AGENT_PROMPT
from src.tools.tureen import ListModels
from src.tools.types import RESULT_BYTES
from test_chat_run import call, done, piece
from test_tureen_tools import BIG_HOSTS, LUNAS, OPENAI, UNREAD, store

# The two sentences the default holds, as a model reads them.
FIND = ('To use a model the user names, find its exact name first where you do not know it: call list_models with '
        'host and query, a word of the name.')
GO_ON = ('If a model the user named cannot be used, use the likeliest other and go on without asking, and say in your '
         'answer which model you used and why.')
# And when to choose for a sub-agent (step 18, WP-381).
CHOOSE = ('When you start a sub-agent you may choose its model and how much it thinks: a cheaper model or less thinking for '
          'a simple search, a stronger model or more thinking for hard reasoning. Leave both out where nothing speaks for a '
          'choice.')
TASK = ("Using our tools, generate a short story about two friends, a parakeet and a hawk, using OpenAI's Luna.")
STORY = 'A parakeet and a hawk shared a branch.'
ANSWER = 'I used gpt-6-luna on OpenAI, the model named Luna there, and it wrote: ' + STORY
OWN = 'Be exact.\nBe brief.'


class DefaultTests(unittest.TestCase):
    def test_the_default_holds_both_sentences_and_names_what_list_models_takes(self):
        self.assertIn(f'try another way or tell the user. {FIND} {GO_ON} {CHOOSE} When the task is done',
                      DEFAULT_AGENT_PROMPT)
        self.assertNotIn('\n', DEFAULT_AGENT_PROMPT)
        self.assertEqual(ListModels.name, 'list_models')
        self.assertIn('call list_models with host and query', FIND)
        self.assertLessEqual({'host', 'query'}, set(ListModels.input_schema['properties']))


class NamedModelTests(test_agent_loop.AgentCase):
    """An agent's run on the orchestrator `one` of Local, whose context is not known (16 KiB of a result), over the
    scripted catalogue of 871 chat models on eight hosts: each host's list is the store's, Local's with the chat
    tests' models beside it. Every request is kept in `calls` and the id of the host it went to in `host_ids`."""

    def setUp(self):
        self.host_ids: list = []
        self.lists = store(871)
        listing = provider_patch('list_models', side_effect=lambda *args, host=None, **_kwargs: [
            {'name': name} for name in self.lists.get((args[0] if args else host).host_id, [])])
        listing.start()
        self.addCleanup(listing.stop)
        super().setUp()

    def answer(self, host=None, **kwargs):
        self.host_ids.append(getattr(host, 'host_id', None))
        return super().answer(host, **kwargs)

    def open(self):
        runtime = super().open()
        for host_id, name in BIG_HOSTS:
            if self.db.hosts.get_host(host_id) is None:
                self.db.hosts.add_host(host_id, name, f'http://127.0.0.{len(name)}:9', False)
        catalog = runtime.context.services.catalog
        listed = catalog.models.side_effect
        catalog.models.side_effect = lambda connection, cancel=None, refresh=False: [
            *(listed(connection, cancel, refresh) if connection.host_id == 'a41d' else []),
            *[(name, {'capabilities': ['completion', 'tools']}) for name in self.lists.get(connection.host_id, [])]]
        return runtime

    def tool_message(self, index) -> str:
        """What the model read of the last call's result, in its request `index`."""
        return [message for message in self.calls[index]['messages'] if message['role'] == 'tool'][-1]['content']

    def asked_of(self, index) -> tuple:
        """(host id, model) of the request `index`."""
        return self.host_ids[index], self.calls[index]['model']

    def test_the_user_s_task_finds_luna_by_host_and_word_asks_it_and_says_so(self):
        luna = {'host': 'OpenAI', 'name': 'gpt-6-luna'}
        task = self.run_agent([piece(calls=[call('list_models', host='OpenAI', query='luna')]), done()],
                              [piece(calls=[call('generate_text', model=luna, prompt='A short story.')]), done()],
                              [piece(STORY), done()],
                              [piece(ANSWER), done()], prompt=TASK)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 4)
        system = self.calls[0]['messages'][0]
        self.assertEqual(system['role'], 'system')
        self.assertIn(f'{FIND} {GO_ON}', system['content'])
        self.assertTrue(system['content'].endswith(DEFAULT_AGENT_PROMPT))
        # The list as the model read it: the three names, whole, within the bound.
        read = self.tool_message(1)
        self.assertLessEqual(len(read.encode('utf-8')), RESULT_BYTES)
        for word in UNREAD:
            self.assertNotIn(word, read)
        summary, _newline, structured = read.partition('\n')
        self.assertEqual(summary, '3 chat models on OpenAI whose name holds luna may be used.')
        self.assertEqual([model['name'] for host in json.loads(structured)['hosts'] for model in host['models']],
                         list(LUNAS))
        # The text was asked of gpt-6-luna on OpenAI, and the model told so; the run answered naming it.
        self.assertEqual(self.asked_of(2), (OPENAI, 'gpt-6-luna'))
        self.assertTrue(self.tool_message(3).startswith('gpt-6-luna on OpenAI replied, stored as text#1:\n'),
                        self.tool_message(3))
        self.assertEqual([self.asked_of(index) for index in (0, 1, 3)], [('a41d', 'one')] * 3)
        self.assertEqual(self.answer_text(task['id']), [rec.text_part(ANSWER)])

    def test_luna_ends_listing_the_three_near_names_and_the_one_named_next_is_asked(self):
        named = {'host': 'OpenAI', 'name': 'Luna'}
        luna = {'host': 'OpenAI', 'name': 'gpt-6-luna'}
        task = self.run_agent([piece(calls=[call('generate_text', model=named, prompt='A short story.')]), done()],
                              [piece(calls=[call('generate_text', model=luna, prompt='A short story.')]), done()],
                              [piece(STORY), done()],
                              [piece(ANSWER), done()], prompt=TASK)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertIn('OpenAI lists no model named Luna. Its models with that word are gpt-6-luna, gpt-5.6-luna and '
                      'gpt-6-luna-healthcare. Name one.', self.tool_message(1))
        self.assertEqual(self.ended(task['id']), [('generate_text', 'error', 'risk'),
                                                  ('generate_text', 'ok', None)])
        self.assertEqual([self.asked_of(index) for index in range(4)],
                         [('a41d', 'one'), ('a41d', 'one'), (OPENAI, 'gpt-6-luna'), ('a41d', 'one')])
        self.assertEqual(self.answer_text(task['id']), [rec.text_part(ANSWER)])

    def system_sent(self, index=-1) -> str:
        return self.calls[index]['messages'][0]['content']

    def test_a_session_s_own_instructions_and_a_saved_agent_s_are_sent_without_the_two_sentences(self):
        # A session that keeps its own instructions: its next run, which names none, is sent them.
        first = self.run_agent([piece('Done.'), done()], session_settings={'request': {'kind': 'agent',
                                                                                       'system': 'Answer in French.'}})
        self.assertTrue(self.system_sent().endswith('\n\nAnswer in French.'))
        self.run_agent([piece('Fait.'), done()], context_id=first['contextId'])
        self.assertTrue(self.system_sent().endswith('\n\nAnswer in French.'))
        # A session made with the default keeps none: its next run is sent the default as it is now.
        plain = self.run_agent([piece('Done.'), done()])
        self.run_agent([piece('Done.'), done()], context_id=plain['contextId'])
        self.assertTrue(self.system_sent().endswith(DEFAULT_AGENT_PROMPT))
        # A saved agent's run, as `tureen run --agent` sends it, and the next run of its session.
        self.engine.put_agent({'document': {'format': 1, 'name': 'Reviewer', 'system': OWN}})
        lay = cli_agents.laid(None, self.engine.get_agent({'name': 'Reviewer'}))
        part = cli_agents.request_part(None, lay.system, lay.thinking, None)
        made = self.run_agent([piece('Done.'), done()], system=lay.system,
                              session_settings={**lay.session, 'request': part})
        self.run_agent([piece('Done.'), done()], context_id=made['contextId'])
        for index in (-2, -1):
            sent = self.system_sent(index)
            self.assertTrue(sent.endswith(f'\n\n{OWN}'), sent)
            for words in (FIND, GO_ON, 'list_models with host'):
                self.assertNotIn(words, sent)


if __name__ == '__main__':
    unittest.main()
