"""The web search a model's host runs as it answers (WP-254), through the engine with a scripted host that searches:
the tool of its own source, never a function, never an outside client's; asked once for a run as Network access says,
offered only where the model's host can search and calls are left, each search written after the fact as a call with
its result, counted, and withheld once the count is spent; the sources and suggestions kept on the reply's end; a chat's
switch and an agent session's tool; a recipe that names it, which only narrows. No GTK."""
import json
import unittest
from dataclasses import replace
from unittest.mock import patch

from src.agent import presets
from src import chat_run
from src.engine import events as ev
from src.engine import records as rec
from src.providers import LOCAL_SERVER, OllamaProvider, WEB_SEARCH, anthropic
from src.tools import host_search
from src.tools.executor import HOSTED
from src.tools.registry import HOST
from test_agent_loop import AgentCase
from test_chat_run import LoopCase, answering, call, done, piece
from test_mcp_server import McpCase
from test_recipe import PROMPT, Fixture, changed, steps_with
from test_recipe_run import RecipeCase, prompted
from tool_kit import kit_registry

ABLE = replace(LOCAL_SERVER, web_search=True)
SOURCES = [{'url': 'https://www.visitnorway.com/mountains/', 'title': 'Mountains in Norway'}]
SUGGESTIONS = [{'url': 'https://www.google.com/search?q=tallest+mountain', 'title': 'tallest mountain'}]
FOUND = [{'title': 'Mountains in Norway', 'url': 'https://www.visitnorway.com/mountains/'},
         {'title': '', 'url': 'https://example.com/peaks'}]


def searched(text='Galdhøpiggen.', searches=None, sources=SOURCES, suggestions=None, count=1):
    """A reply's chunks whose host searched: its text, then a last chunk with the searches, the sources and the
    count, as a provider gives them."""
    last = done(10, 5)
    message = last['message']
    message['searches'] = searches if searches is not None else [{'query': 'tallest mountain', 'results': FOUND}]
    if sources:
        message['sources'] = sources
    if suggestions:
        message['suggestions'] = suggestions
    if count:
        last['web_search_count'] = count
    return [piece(text), last]


def entry_of(sent, left=False):
    """The host's search among a request's tools, or None; without what was left beside it unless `left`."""
    found = next((tool for tool in sent.get('tools') or () if tool.get('type') == WEB_SEARCH), None)
    if found is None or left:
        return found
    return {key: value for key, value in found.items() if key != host_search.LEFT}


def entry(most):
    return {'type': 'web_search', 'max_uses': most}


class ModuleTests(unittest.TestCase):
    def test_the_tool_is_of_its_own_source_and_never_a_function(self):
        registry = kit_registry()
        registry.register(HOST, host_search.host_tools())
        self.assertNotIn('web_search', registry.listed())
        self.assertIn('web_search', registry.listed((HOST,)))
        found = registry.tool_set(['kit_read', 'web_search'])
        self.assertEqual(found.offered(), ['kit_read'])
        self.assertEqual(found.hosted(), ['web_search'])
        self.assertEqual([tool['function']['name'] for tool in found.wire_tools()], ['kit_read'])
        self.assertEqual([tool['name'] for tool in found.mcp_tools()], ['kit_read'])
        # Every agent's run may name it, with a working folder or without; no default has it on.
        self.assertIn(HOST, presets.sources())
        for folder in (True, False):
            self.assertIn('web_search', presets.listed(registry, folder=folder))
        for name in (presets.CONDUCTOR, presets.AGENT):
            preset = presets.preset(name)
            self.assertIn(HOST, preset.sources)
            self.assertNotIn('web_search', presets.default_tools(preset, registry))

    def test_what_is_offered_and_what_is_written(self):
        # One number for a run: the run's Maximum tool calls where below `MOST`, at least one; what was left beside it.
        self.assertEqual(host_search.most_searches({}), 5)
        self.assertEqual(host_search.entry(4), {'type': 'web_search', 'max_uses': 4, 'left': None})
        self.assertEqual(host_search.entry(20, 17), {'type': 'web_search', 'max_uses': 5, 'left': 17})
        self.assertEqual(host_search.entry(0, 0), {'type': 'web_search', 'max_uses': 1, 'left': 0})
        self.assertEqual(host_search.entry(None), {'type': 'web_search', 'max_uses': 5, 'left': None})
        # Never sent: the type's body has `max_uses` alone.
        self.assertEqual(anthropic.tool_definitions([host_search.entry(20, 17)]),
                         [{'type': 'web_search_20250305', 'name': 'web_search', 'max_uses': 5}])
        search = {'query': 'tallest mountain', 'results': FOUND + [{'title': 'no address'}, 'x']}
        self.assertEqual(host_search.arguments(search), {'query': 'tallest mountain'})
        self.assertEqual(host_search.results(search), FOUND)
        self.assertEqual(host_search.words(search),
                         'Mountains in Norway\nhttps://www.visitnorway.com/mountains/\n\nhttps://example.com/peaks\n\n'
                         + host_search.OUTSIDE)
        self.assertIsNone(host_search.failure(search))
        self.assertEqual(host_search.failure({'query': 'q', 'error': 'max_uses_exceeded'}),
                         'The host\'s search failed (max_uses_exceeded).')
        self.assertEqual(host_search.words({'query': 'q', 'results': []}), 'The search found nothing.')
        # A search whose host does not say what it found (Gemini's but the first): no failure.
        self.assertTrue(host_search.unsaid({'query': 'q', 'results': None}))
        self.assertFalse(host_search.unsaid({'query': 'q', 'results': None, 'error': 'error'}))
        self.assertEqual(host_search.words({'query': 'q', 'results': None}),
                         'The host does not say what the search found.')
        self.assertIsNone(host_search.failure({'query': 'q', 'results': None}))

    def test_what_is_kept_is_capped(self):
        many = [{'url': f'https://{n}.example/', 'title': str(n)} for n in range(70)]
        self.assertEqual(host_search.sources(many), many[:host_search.MOST_SOURCES])
        self.assertEqual(len(host_search.results({'results': many})), 50)
        self.assertEqual(host_search.sources(many, host_search.MOST_SUGGESTIONS), many[:10])
        self.assertEqual(host_search.sources([{'url': 'https://a.example/', 'title': 'x' * 400}])[0]['title'],
                         'x' * 300)
        long = 'https://a.example/' + 'a' * 2000
        self.assertEqual(host_search.sources([{'url': long, 'title': 'long'}, {'url': long[:2000], 'title': 'fits'}]),
                         [{'url': long[:2000], 'title': 'fits'}])
        # On a reply's end: the first fifty sources, the first ten suggestions.
        last = done(1, 1)
        last['message'].update(sources=many, suggestions=many)
        kept = chat_run.found_on_end(last)
        self.assertEqual((len(kept['webSources']), len(kept['searchSuggestions'])), (50, 10))


class SearchCase(LoopCase):
    """The chat's scripted host as a type whose models search (`ABLE`)."""
    capabilities = ABLE

    def setUp(self):
        able = patch.object(OllamaProvider, 'capabilities', self.capabilities)
        able.start()
        self.addCleanup(able.stop)
        super().setUp()

    def permits(self, task_id):
        return [event for event in self.stored_of(task_id, ev.TOOL_CALL_START) if self.ours(event).get('permit')]

    def searches(self, task_id):
        """Each search written: (its start, its result)."""
        results = {event['toolCallId']: event for event in self.stored_of(task_id, ev.TOOL_CALL_RESULT)}
        return [(event, results.get(event['toolCallId'])) for event in self.stored_of(task_id, ev.TOOL_CALL_START)
                if self.ours(event).get('hosted')]

    def end_of(self, task_id):
        """Tureen's metadata on the run's last reply's end."""
        return self.ours(self.stored_of(task_id, ev.TEXT_MESSAGE_END)[-1])


class ChatTests(SearchCase):
    def test_off_the_request_has_no_search_and_nothing_is_asked(self):
        task = self.turn(searched(searches=[], sources=None, count=0), names=('kit_read',))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertIsNone(entry_of(self.calls[0]))
        self.assertEqual(self.permits(task['id']), [])

    def test_on_it_is_asked_once_sent_and_each_search_written_and_kept(self):
        task = self.turn(searched(suggestions=SUGGESTIONS), names=('web_search',))
        # Asked before the request, as Network access says (always, by default): nothing sent yet.
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.assertEqual(self.calls, [])
        item = self.closing(task['id'])['outcome']['interrupts'][0]
        self.assertIn('to search the web as the model answers, in this run? The host charges for each search beside '
                      'the tokens.', item['message'])
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        # `limits.max_tool_calls` for a chat is 100: five at most for a request, a hundred left.
        self.assertEqual(self.calls[0]['tools'], [{'type': 'web_search', 'max_uses': 5, 'left': 100}])
        # One permit, never counted; the search written after the reply, under it, with its result from outside.
        permit, = self.permits(task['id'])
        self.assertEqual(permit['toolCallName'], 'web_search')
        (start, result), = self.searches(task['id'])
        reply = self.stored_of(task['id'], ev.TEXT_MESSAGE_END)[-1]['messageId']
        self.assertEqual(start['parentMessageId'], reply)
        self.assertEqual(self.ours(result)['ending'], ev.ENDED_OK)
        self.assertEqual(self.ours(result)['structured'], {'query': 'tallest mountain', 'results': FOUND})
        self.assertTrue(result['content'].endswith(host_search.OUTSIDE))
        self.assertIn('https://www.visitnorway.com/mountains/', result['content'])
        # The sources, the suggestions and the count kept with the reply.
        end = self.end_of(task['id'])
        self.assertEqual((end['webSources'], end['searchSuggestions']), (SOURCES, SUGGESTIONS))
        self.assertEqual(end['metrics']['web_search_count'], 1)

    def test_refused_the_request_goes_without_it(self):
        task = self.turn(searched(searches=[], sources=None, count=0), names=('web_search',))
        task = self.respond(task['id'], 'reject_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertIsNone(entry_of(self.calls[0]))
        self.assertEqual(self.searches(task['id']), [])

    def test_a_second_turn_asks_again_and_sends_nothing_of_the_search_back(self):
        first = self.turn(searched(), names=('web_search',))
        first = self.respond(first['id'], 'allow_once')
        second = self.turn([piece('Innlandet.'), done(3, 2)], names=('web_search',), context_id=first['contextId'])
        self.assertEqual(second['status']['state'], rec.AUTH_REQUIRED)
        second = self.respond(second['id'], 'allow_once')
        self.assertEqual(second['status']['state'], rec.COMPLETED)
        sent = self.calls[-1]['messages']
        self.assertEqual([message['role'] for message in sent], ['user', 'assistant', 'user'])
        self.assertNotIn('tool_calls', sent[1])
        self.assertNotIn('web_search', json.dumps(sent))

    def test_a_model_whose_host_cannot_search_is_never_sent_it_nor_asked(self):
        with patch.object(OllamaProvider, 'capabilities', LOCAL_SERVER):
            task = self.turn([piece('Hi.'), done(1, 1)], names=('web_search',))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertIsNone(entry_of(self.calls[0]))
        self.assertEqual(self.permits(task['id']), [])

    def test_a_search_whose_host_does_not_say_what_it_found_ends_ok_and_says_so(self):
        self.db.settings.set('approval.network', 'never')
        task = self.turn(searched(searches=[{'query': 'a', 'results': FOUND}, {'query': 'b', 'results': None}],
                                  count=2), names=('web_search',))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        (_one, first), (_two, second) = self.searches(task['id'])
        self.assertEqual(self.ours(first)['structured'], {'query': 'a', 'results': FOUND})
        self.assertEqual(self.ours(second)['ending'], ev.ENDED_OK)
        self.assertEqual(self.ours(second)['structured'], {'query': 'b', 'results': None})
        self.assertEqual(second['content'], 'The host does not say what the search found.')

    def test_the_permit_is_no_round_of_the_chat_s_tools(self):
        self.db.settings.set('approval.network', 'never')
        self.db.settings.set('limits.chat_tool_rounds', 1)
        task = self.turn([piece(calls=[{'id': 'c1', 'function': {'name': 'kit_read', 'arguments': {'key': 'sky'}}}]),
                          done(1, 1)], [piece('Blue.'), done(1, 1)], names=('web_search', 'kit_read'))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.permits(task['id'])), 1)
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'sky'}])
        self.assertEqual(len(self.calls), 2)

    def test_export_leaves_the_host_s_searches_and_the_permit_out(self):
        self.db.settings.set('approval.network', 'never')
        task = self.turn(searched(), names=('web_search',))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.searches(task['id'])), 1)
        runs, _before = self.db.runs.read_session(task['contextId'])
        made = chat_run.snapshot(self.db.runs.get_session(task['contextId']), runs, self.db.artifacts.read)
        self.assertEqual([(message['role'], message['content']) for message in made['messages']][1:],
                         [('assistant', 'Galdhøpiggen.')])
        self.assertNotIn('tool_calls', made['messages'][1])
        self.assertNotIn('tool', [message['role'] for message in made['messages']])

    def test_a_model_s_own_call_of_it_is_never_run(self):
        self.db.settings.set('approval.network', 'never')
        task = self.turn([piece(calls=[{'id': 'c1', 'function': {'name': 'web_search', 'arguments': {'query': 'x'}}}]),
                          done(1, 1)], [piece('Done.'), done(1, 1)], names=('web_search',))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        ended = [item for item in self.ended(task['id']) if item[0] == 'web_search' and item[2] == HOSTED]
        self.assertEqual(ended, [('web_search', ev.ENDED_INVALID, HOSTED)])


class CountTests(SearchCase):
    def test_searches_count_and_once_spent_it_is_not_offered(self):
        self.db.settings.set('limits.max_tool_calls', 3)
        self.db.settings.set('approval.network', 'never')
        two = [{'query': 'a', 'results': FOUND}, {'query': 'b', 'results': [], 'error': 'max_uses_exceeded'}]
        call = {'id': 'c1', 'function': {'name': 'kit_read', 'arguments': {'key': 'sky'}}}
        task = self.turn([piece(calls=[call])] + searched(searches=two, count=2)[1:],
                         [piece('Done.'), done(1, 1)], names=('web_search', 'kit_read'))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(entry_of(self.calls[0], left=True), {'type': 'web_search', 'max_uses': 3, 'left': 3})
        # Two searches written, the failed one ended in error; with the model's own call they spent the three, so
        # the next request has no search.
        self.assertEqual([self.ours(result)['ending'] for _start, result in self.searches(task['id'])],
                         [ev.ENDED_OK, ev.ENDED_ERROR])
        self.assertIsNone(entry_of(self.calls[1]))

    def test_searches_that_spend_the_limit_leave_the_model_s_call_to_the_limit_s_question(self):
        self.db.settings.set('limits.max_tool_calls', 2)
        self.db.settings.set('approval.network', 'never')
        call = {'id': 'c1', 'function': {'name': 'kit_read', 'arguments': {'key': 'sky'}}}
        two = [{'query': 'a', 'results': FOUND}, {'query': 'b', 'results': FOUND}]
        task = self.turn([piece(calls=[call])] + searched(searches=two, count=2)[1:], names=('web_search', 'kit_read'))
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        item, = self.closing(task['id'])['outcome']['interrupts']
        self.assertEqual(self.ours(item)['limit']['key'], 'limits.max_tool_calls')


class AgentTests(SearchCase, AgentCase):
    def test_the_session_s_tool_is_asked_once_for_the_run_counted_and_withheld_when_spent(self):
        self.db.settings.set('limits.max_tool_calls', 3)
        call = {'id': 'c1', 'function': {'name': 'kit_read', 'arguments': {'key': 'sky'}}}
        first = searched(searches=[{'query': 'a', 'results': FOUND}, {'query': 'b', 'results': FOUND}], count=2)
        task = self.run_agent([first[0], piece(calls=[call]), first[1]], [piece('Done.'), done(1, 1)],
                              tools=['kit_read', 'web_search'])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.assertEqual(self.calls, [])
        task = self.respond(task['id'], 'allow_run')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        # Asked once; the first request may make all three; two searches and the kit's call spent them.
        self.assertEqual(len(self.permits(task['id'])), 1)
        self.assertEqual(entry_of(self.calls[0]), entry(3))
        self.assertEqual(len(self.searches(task['id'])), 2)
        self.assertIsNone(entry_of(self.calls[1]))
        # Its sources on the reply's end; nothing of the searches in the next request.
        self.assertEqual(self.ours(self.stored_of(task['id'], ev.TEXT_MESSAGE_END)[0])['webSources'], SOURCES)
        self.assertNotIn('"web_search"', json.dumps(self.calls[1]['messages']))

    def test_the_entry_is_the_same_bytes_in_every_request_until_the_count_is_spent(self):
        self.db.settings.set('limits.max_tool_calls', 6)
        self.db.settings.set('approval.network', 'never')
        one = [{'query': 'a', 'results': FOUND}]
        replies = [[piece(calls=[call('kit_read', key=key)])] + searched(searches=one)[1:] for key in ('a', 'b')]
        task = self.run_agent(*replies, [piece(calls=[call('kit_read', key='c')])] + searched(searches=one)[1:],
                              [piece('Done.'), done(1, 1)], tools=['kit_read', 'web_search'])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 4)
        # Six calls, three of them before the last request: what was left changes; what is sent does not.
        self.assertEqual([entry_of(sent, left=True)['left'] for sent in self.calls[:3]], [6, 4, 2])
        sent = [json.dumps(anthropic.tool_definitions(request['tools'])) for request in self.calls[:3]]
        self.assertEqual(set(sent), {json.dumps(anthropic.tool_definitions([entry(5)]) + anthropic.tool_definitions(
            [tool for tool in self.calls[0]['tools'] if tool.get('type') == 'function']))})
        bare = [json.dumps([entry_of(request)] + [tool for tool in request['tools'] if tool.get('type') == 'function'])
                for request in self.calls[:3]]
        self.assertEqual(len(set(bare)), 1)
        # Spent by the third reply's search and call: the last request has none.
        self.assertIsNone(entry_of(self.calls[3]))

    def test_a_refusal_holds_for_every_request_of_the_run(self):
        task = self.run_agent([piece(calls=[call('kit_read', key='a')]), done(1, 1)],
                              [piece(calls=[call('kit_read', key='b')]), done(1, 1)], [piece('Done.'), done(1, 1)],
                              tools=['kit_read', 'web_search'])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        task = self.respond(task['id'], 'reject_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 3)
        self.assertEqual([entry_of(sent) for sent in self.calls], [None, None, None])
        self.assertEqual(len(self.permits(task['id'])), 1)

    def test_the_host_s_searches_are_no_repeated_call(self):
        self.db.settings.set('approval.network', 'never')
        same = [{'query': 'a', 'results': FOUND}] * 4
        task = self.run_agent([piece(calls=[call('kit_read', key='a')])] + searched(searches=same, count=4)[1:],
                              [piece('Done.'), done(1, 1)], tools=['kit_read', 'web_search'])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.searches(task['id'])), 4)
        self.assertEqual(len(self.calls), 2)

    def test_a_session_with_it_off_is_never_sent_it(self):
        task = self.run_agent([piece('Done.'), done(1, 1)])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertIsNone(entry_of(self.calls[0]))
        self.assertEqual(self.permits(task['id']), [])


class RecipeTests(Fixture):
    def setUp(self):
        super().setUp()
        self.tools.register(HOST, host_search.host_tools())

    def test_a_recipe_may_name_it_in_a_folder_or_not_and_no_step_may_call_it(self):
        self.assertEqual(self.found(changed(PROMPT, tools=['kit_read', 'web_search'])), [])
        self.assertEqual(self.found(changed(PROMPT, preset='agent', tools=['web_search'])), [])
        self.refused(steps_with('web_search'), 'steps[1].tool', 'there is no tool named web_search', alone=False)


class RecipeRunTests(SearchCase, RecipeCase):
    ORCHESTRATOR = {'orchestrator': {'hostId': 'a41d', 'model': 'one'}}

    def test_a_recipe_that_names_it_runs_with_it_and_one_that_does_not_without(self):
        self.db.settings.set('approval.network', 'never')
        self.script += [answering(*searched())]
        # The session has it on; the recipe names it (a recipe's tools only narrow the session's).
        on = {'request': {'preset': presets.CONDUCTOR, 'tools': ['kit_read', 'web_search']}}
        task = self.play(prompted('Tallest mountain?', tools=['kit_read', 'web_search'], roles=self.ORCHESTRATOR),
                         session_settings=on)
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        self.assertEqual(entry_of(self.calls[0]), entry(5))
        self.assertEqual(len(self.searches(task['id'])), 1)
        # Not named by the recipe, or not on in the session: none.
        for document, settings in ((prompted('Tallest?', tools=['kit_read'], roles=self.ORCHESTRATOR), on),
                                   (prompted('Tallest?', tools=['kit_read', 'web_search'], roles=self.ORCHESTRATOR),
                                    None)):
            self.script += [answering(piece('Galdhøpiggen.'), done(1, 1))]
            task = self.play(document, session_settings=settings)
            self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
            self.assertIsNone(entry_of(self.calls[-1]))
            self.assertEqual(self.permits(task['id']), [])


class McpTests(McpCase):
    def test_an_outside_client_never_has_it(self):
        client = self.client()
        self.assertNotIn('web_search', [tool['name'] for tool in client.result('tools/list')['tools']])
        self.assertEqual(client.tool('web_search', {'query': 'x'})['error'],
                         {'code': -32602, 'message': 'Unknown tool: web_search'})


if __name__ == '__main__':
    unittest.main()
