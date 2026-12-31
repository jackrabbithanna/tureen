"""The search tool (step 6, WP-160), against the scripted server (`mcp_server_script.py`) and the chat's scripted
host, with no model: over `mcp_client.max_tools` outside tools a run is sent none of their definitions, `find_tools` and
`call_tool`; the scripted model finds a tool and calls it, and the tools sent stay the same (WP-454; what a call through
`call_tool` is, is in `test_call_tool`); a tool not chosen, or of a server left out, is not found and a call of one is
refused as before; the definitions found count toward the context estimate, in the search's result; at or under the limit
neither tool is offered; a chat over the limit likewise, finding among read-only tools alone; both are in no tool list.

The names, the ranking and the bounds are tested alone, with stand-in tools; the ranking by words against the one of
before WP-453, kept here (`before`).

Every server ends by itself at its script's `life`; the tests end their connections and look at the end that no
process of theirs is left."""
import json
import math
import unittest
from collections import Counter
from unittest.mock import patch

from src.agent import context as contexts
from src.context import estimate_tokens
from src.engine import events as ev
from src.engine import records as rec
from src.settings_registry import MCP_MAX_TOOLS
from src.called import CALL
from src.tools import finding
from src.tools import starting
from src.tools.registry import ToolRegistry
from src.tools.types import READ, Tool, ToolContext, result_bytes
from test_chat_run import answering, call, done, piece
from test_mcp_runs import ECHO, ECHO_CALL, RunsCase, tearDownModule  # noqa: F401 -- the processes looked for at the end

PICTURE = 'scripted__picture'
FIND = finding.NAME


def find(query, **more):
    return dict(call(FIND, query=query, **more), id='call_0')


class Stand(Tool):
    """A stand-in outside tool, for the ranking alone."""

    def __init__(self, name, description, server='srv', read_only=True, schema=None):
        self.name, self.title, self.description = f'{server}__{name}', name, description
        self.server_id, self.server_name, self.real_name = server, server, name
        self.read_only_hint = read_only
        self.input_schema = schema or {'type': 'object', 'properties': {}}

    def risk(self, args, ctx):
        return READ

    def chat_use(self):
        return 'marked' if self.read_only_hint else 'unmarked'


def before(query, tools) -> list:
    """`finding.ranked` as it was before WP-453: one BM25 over names, title and description, the names counted twice."""
    wanted = list(dict.fromkeys(finding.words(query)))
    documents = [Counter(finding.words(f'{tool.name} {tool.server_name} {tool.real_name}') * 2
                         + finding.words(tool.title) + finding.words(tool.description)) for tool in tools]
    lengths = [sum(document.values()) for document in documents]
    average, scores = sum(lengths) / len(lengths), []
    for position, (document, length) in enumerate(zip(documents, lengths)):
        score = 0.0
        for word in wanted:
            having = sum(1 for one in documents if word in one)
            weight = math.log(1 + (len(tools) - having + 0.5) / (having + 0.5))
            score += weight * document[word] * 2.2 / (document[word] + 1.2 * (0.25 + 0.75 * length / average))
        if score > 0:
            scores.append((-score, position))
    return [tools[position] for _score, position in sorted(scores)]


VERBS = ('create', 'update', 'move', 'list', 'archive', 'copy')
THINGS = ('pages', 'folder', 'comment', 'view', 'team', 'template', 'form', 'reminder', 'label', 'export', 'chart')
# Words no tool's name has, for descriptions of a hosted server's lengths.
FILLER = ('workspace', 'markdown', 'property', 'parent', 'nested', 'example', 'schema', 'cursor', 'schedule', 'colour',
          'person', 'heading', 'quota', 'draft', 'locale')


def hosted() -> list:
    """66 made-up tools of one server, whose names all begin `notion-`: descriptions of 60 to 2,600 characters, the
    longest that of `notion-create-pages`."""
    tools = []
    for number, (verb, thing) in enumerate((verb, thing) for verb in VERBS for thing in THINGS):
        most = 2600 if (verb, thing) == ('create', 'pages') else 60 if thing == 'folder' else 150 + number * 293 % 2200
        text = f'{verb.capitalize()} a {thing} here' + (', for the pages.' if thing == 'folder' else '.')
        step = number
        while len(text) < most:
            text += ' ' + FILLER[(step * step + number) % len(FILLER)]
            step += 1
        tools.append(Stand(f'notion-{verb}-{thing}', text[:most], server='Notion'))
    return tools


def given(result) -> list:
    """The names of the tools a call gives."""
    return [one['name'] for one in result.structured['tools']]


def own(tools) -> list:
    return [tool.real_name for tool in tools]


class NameTests(unittest.TestCase):
    """A tool the query names comes first (WP-453)."""

    def ask(self, tools, query, **more):
        return finding.FindTools(tools).run({'query': query, **more}, ToolContext(), None)

    def test_the_queries_of_a_run_over_a_hosted_servers_66_tools(self):
        tools = hosted()
        lengths = [len(tool.description) for tool in tools]
        self.assertEqual((len(tools), min(lengths), max(lengths)), (66, 60, 2600))
        self.assertGreater(sum(length >= 2000 for length in lengths), 5)
        # The fault: the words alone put a tool with a short description before the one named.
        for query in ('notion-create-pages', 'create pages'):
            self.assertEqual(own(before(query, tools))[0], 'notion-create-folder')
        for query in ('notion-create-pages', 'Notion__notion-create-pages', 'create pages'):
            with self.subTest(query=query):
                self.assertEqual(given(self.ask(tools, query, limit=1)), ['Notion__notion-create-pages'])
        # By words alone too, with no name read.
        self.assertEqual(own(finding.ranked('create pages', tools))[0], 'notion-create-pages')
        self.assertEqual(own(finding.matching('move-label, then notion-archive-chart', tools))[:2],
                         ['notion-move-label', 'notion-archive-chart'])
        words = 'nested markdown quota'
        self.assertEqual(own(finding.matching(words, tools)), own(before(words, tools)))
        self.assertGreater(len(finding.matching(words, tools)), 5)

    def test_a_query_with_no_word_of_a_name_ranks_as_before(self):
        # Names of several lengths and equal descriptions among them: a name's length counts as it did.
        tools = [*hosted(), Stand('a-much-longer-name-than-the-others', 'Reads a nested draft.'),
                 Stand('brief', 'Reads a nested draft.', server='other')]
        for query in ('nested', 'draft of a nested', 'a schema for each person', 'locale quota heading', 'reads'):
            with self.subTest(query=query):
                ranked = own(finding.ranked(query, tools))
                self.assertTrue(ranked)
                self.assertEqual(ranked, own(before(query, tools)))
                self.assertEqual(own(finding.matching(query, tools)), ranked)

    def test_each_form_of_a_name_in_any_case_and_as_it_stands_in_a_sentence(self):
        tools = hosted()
        for query in ('Notion__notion-create-pages', 'notion-create-pages', 'create-pages', 'NOTION-CREATE-PAGES',
                      'notion__NOTION-create-Pages', 'Create-Pages', 'the tool `create-pages`.',
                      'use notion-create-pages. Then stop', 'tool:create-pages', '"create-pages"'):
            with self.subTest(query=query):
                self.assertEqual(own(finding.named(query, tools)), ['notion-create-pages'])

    def test_a_name_inside_a_longer_name_is_none(self):
        tools = hosted()
        for query in ('recreate-pages-now', 'create-pages-now', 're-create-pages', 'xnotion-create-pages',
                      'create-pages2', 'create-pages_v2', 'create-pages.v2', 'v2.create-pages', 'other__create-pages'):
            with self.subTest(query=query):
                self.assertEqual(finding.named(query, tools), [])
        # A longer name is not the shorter one's too; the shorter named after it still is.
        pair = [Stand('get-page', 'One.'), Stand('get-page-title', 'Two.')]
        self.assertEqual(own(finding.named('get-page-title', pair)), ['get-page-title'])
        self.assertEqual(own(finding.named('get-page-title get-page', pair)), ['get-page-title', 'get-page'])

    def test_a_shared_beginning_is_a_servers_own_and_ends_at_a_separator(self):
        # Each beginning its tools share is one that may be left out.
        pair = [Stand('acme.wiki_read_page', 'One.'), Stand('acme.wiki_read_note', 'Two.')]
        for query in ('wiki_read_page', 'read_page'):
            self.assertEqual(own(finding.named(query, pair)), ['acme.wiki_read_page'])
        # None within a word, for a tool alone, or where one of the server's tools begins otherwise.
        self.assertEqual(finding.named('ate-pages', [Stand('create-pages', '.'), Stand('creole-pages', '.')]), [])
        self.assertEqual(finding.named('create-pages', [Stand('acme-create-pages', '.')]), [])
        self.assertEqual(finding.named('create-pages', [Stand('acme-create-pages', '.'), Stand('look-up', '.')]), [])
        self.assertEqual(own(finding.named('create-pages', [*hosted(), Stand('look', 'Looks.', server='other')])),
                         ['notion-create-pages'])

    def test_a_name_of_one_word_is_one_only_where_the_query_is_nothing_else(self):
        tools = [Stand('find-pages', 'Search for pages by words.'), Stand('acme-fetch', 'Gets it.', server='b'),
                 Stand('acme-search', 'Looks through all.', server='b'), Stand('search', 'Asks the web.', server='c')]
        self.assertEqual(finding.named('search for pages', tools), [])
        self.assertEqual(own(finding.matching('search for pages', tools))[0], 'find-pages')
        for query in ('search', ' Search ', '`search`.'):
            self.assertEqual(own(finding.named(query, tools)), ['acme-search', 'search'])
        self.assertEqual(own(finding.named('fetch', tools)), ['acme-fetch'])
        # Its longer forms are names anywhere.
        self.assertEqual(own(finding.named('c__search or acme-fetch', tools)), ['search', 'acme-fetch'])

    def test_names_come_in_the_order_asked_and_the_sixth_is_said_to_have_matched(self):
        tools = [Stand(f'{verb}_{thing}', 'Does it.') for verb, thing in (
            ('add', 'ant'), ('bend', 'bow'), ('cut', 'cord'), ('dig', 'den'), ('eat', 'egg'), ('fry', 'fig'))]
        asked = ['fry_fig', 'bend_bow', 'eat_egg', 'add_ant', 'dig_den', 'cut_cord']
        found = self.ask(tools, ', '.join([*asked, 'fry_fig']), limit=5)
        self.assertEqual([one['name'] for one in found.structured['tools']], [f'srv__{name}' for name in asked[:5]])
        self.assertTrue(found.summary.endswith(
            " 1 more matched after these and is not given: ask again with other words or a tool's name."), found.summary)

    def test_a_name_two_servers_have_gives_both_in_the_order_of_the_pool(self):
        tools = [Stand('look_up', 'x' * 900, server='one'), Stand('other', 'Look up.', server='one'),
                 Stand('look_up', 'Short.', server='two')]
        self.assertEqual([tool.name for tool in finding.matching('look_up', tools)],
                         ['one__look_up', 'two__look_up', 'one__other'])
        self.assertEqual([tool.name for tool in finding.named('two__look_up', tools)], ['two__look_up'])

    def test_what_matched_past_the_limit_is_counted(self):
        tools = [Stand(f'tool{n}', f'Does thing number {n}.') for n in range(12)]
        words = "7 more matched after these and are not given: ask again with other words or a tool's name."
        found = self.ask(tools, 'thing')
        self.assertTrue(found.summary.endswith(words), found.summary)
        self.assertEqual(set(found.structured), {'tools'})
        self.assertEqual(len(given(found)), 5)
        self.assertNotIn('more matched', self.ask(tools[:5], 'thing').summary)
        self.assertEqual(self.ask(tools, 'weather').summary, 'No tool matched those words. Try other words.')
        # With the words in it, a small model's answer still fits what it reads.
        big = {'type': 'object', 'properties': {'x': {'type': 'string', 'description': 'p' * 4000}}}
        for name in ('tool', 't' * 200):
            large = [Stand(f'{name}{n}', 'A thing. ' + 'w' * 400, schema=big) for n in range(12)]
            for most in (1024, 4096, 65536):
                with self.subTest(name=len(name), most=most):
                    ctx = ToolContext(result_bytes=most)
                    found = finding.FindTools(large).run({'query': 'thing'}, ctx, None)
                    self.assertIn(words, found.summary)
                    self.assertTrue(found.structured['tools'])
                    text = json.dumps(found.structured, ensure_ascii=False, separators=(',', ':'))
                    self.assertLessEqual(len(f'{found.summary}\n{text}'.encode()), result_bytes(ctx))

    def test_a_tool_of_a_server_left_out_or_not_a_chats_is_not_found_by_its_name(self):
        registry = ToolRegistry()
        registry.register('srv', [Stand('look_up', 'Looks.'), Stand('change_it', 'Changes.', read_only=False)])
        registry.register('gone', [Stand('take_away', 'Takes.', server='gone')])
        chosen = registry.tool_set(['srv__look_up', 'srv__change_it', 'gone__take_away'])
        run = finding.searching(starting.without(chosen, {'gone'}), True).get(FIND)
        chat = finding.searching(chosen, True, chat=True).get(FIND)
        for finder, query in ((run, 'gone__take_away'), (run, 'take_away'), (chat, 'srv__change_it'),
                              (chat, 'change_it')):
            with self.subTest(query=query):
                found = finder.run({'query': query}, ToolContext(), None)
                self.assertNotIn(query.rpartition('__')[2], json.dumps(found.structured))
                self.assertEqual(finding.named(query, finder.pool), [])

    def test_the_model_is_told_that_a_name_may_be_given(self):
        finder = finding.FindTools([])
        self.assertIn("a tool's name", finder.description)
        self.assertIn("a tool's name", finder.input_schema['properties']['query']['description'])


def registry_of(count):
    registry = ToolRegistry()
    registry.register('srv', [Stand(f'tool{n}', 'Does a thing.') for n in range(count)])
    return registry.tool_set(registry.names())


class RankingTests(unittest.TestCase):
    def test_words_are_folded_split_and_a_plural_dropped(self):
        self.assertEqual(finding.words('readFile files.read_Issues class'), ['read', 'file', 'file', 'read', 'issue',
                                                                           'class'])

    def test_the_best_match_comes_first_and_a_tool_that_shares_no_word_is_not_found(self):
        tools = [Stand('echo', 'Says it back.'), Stand('read_file', 'Reads a file from the disk.'),
                 Stand('list_issues', 'Lists the issues of a repository.'), Stand('picture', 'Draws a picture.')]
        self.assertEqual([tool.real_name for tool in finding.ranked('read a file', tools)][:1], ['read_file'])
        self.assertEqual([tool.real_name for tool in finding.ranked('repository issues', tools)], ['list_issues'])
        self.assertEqual(finding.ranked('weather', tools), [])
        self.assertEqual(finding.ranked('  ', tools), [])

    def test_a_call_gives_at_most_five_and_no_more_than_its_bound_of_definitions(self):
        tools = [Stand(f'tool{n}', f'Does thing number {n}.') for n in range(9)]
        result = finding.FindTools(tools).run({'query': 'thing'}, ToolContext(), None)
        self.assertEqual(len(result.structured['tools']), finding.MOST)
        self.assertEqual(set(result.structured['tools'][0]), {'name', 'description', 'inputSchema'})
        self.assertIn('Found 5: srv__tool0', result.summary)
        result = finding.FindTools(tools).run({'query': 'thing', 'limit': 2}, ToolContext(), None)
        self.assertEqual(len(result.structured['tools']), 2)
        # A definition too large to give whole is given by its name and description, without its schema, and the handle
        # it is stored under, once (WP-454); the rest are whole.
        big = {'type': 'object', 'properties': {'x': {'type': 'string', 'description': 'x' * finding.found_bytes(None)}}}
        stored = []

        def store(kind, **what):
            stored.append(what)
            return f'{kind}#{len(stored)}'
        finder = finding.FindTools([Stand('huge', 'A thing.', schema=big), *tools[:2]])
        ctx = ToolContext(store_artifact=store, reads_results=True)
        result = finder.run({'query': 'thing'}, ctx, None)
        self.assertEqual(sorted(one['name'] for one in result.structured['tools']),
                         ['srv__huge', 'srv__tool0', 'srv__tool1'])
        huge = next(one for one in result.structured['tools'] if one['name'] == 'srv__huge')
        self.assertEqual(huge, {'name': 'srv__huge', 'description': 'A thing.', 'definition': 'text#1'})
        self.assertIn('One given with "definition" has a definition too long to give here: read_result {"result": {"ref": '
                      '"text#1"}} reads it a page at a time.', result.summary)
        self.assertNotIn('ask again by its name alone', result.summary)
        self.assertEqual(finder.run({'query': 'huge'}, ctx, None).structured['tools'], [huge])
        self.assertEqual(stored, [{'structured': finding.definition(finder.pool[0])}])
        # With nothing to store or read it, it says that it may be called.
        result = finder.run({'query': 'huge'}, ToolContext(), None)
        self.assertEqual(result.structured['tools'], [{'name': 'srv__huge', 'description': 'A thing.'}])
        self.assertIn('may still be called', result.summary)
        result = finder.run({'query': 'thing'}, ctx, None)
        self.assertLessEqual(len(json.dumps(result.structured).encode()), finding.found_bytes(None))
        result = finding.FindTools(tools).run({'query': 'weather'}, ToolContext(), None)
        self.assertEqual(result.structured, {'tools': []})

    def test_a_limit_past_the_most_gives_the_most(self):
        registry = ToolRegistry()
        registry.register('srv', [Stand(f'tool{n}', 'Does a thing.') for n in range(9)])
        tools = finding.searching(registry.tool_set(registry.names()), True)
        self.assertEqual(tools.get(FIND).input_schema['properties']['limit']['maximum'], 5)
        for limit, count in ((10, 5), (5, 5), (2, 2)):
            arguments, wrong = tools.check_arguments(FIND, {'query': 'thing', 'limit': limit})
            self.assertIsNone(wrong)
            self.assertEqual(len(given(tools.get(FIND).run(arguments, ToolContext(), None))), count)
        self.assertIsNotNone(tools.check_arguments(FIND, {'query': 'thing', 'limit': 0})[1])

    def test_a_definition_that_fits_alone_is_given_when_asked_for_alone(self):
        schema = {'type': 'object', 'properties': {'x': {'type': 'string', 'description': 'p' * 1500}}}
        finder = finding.FindTools([Stand(f'thing_{n}', 'A thing.', schema=schema) for n in range(5)])
        ctx = ToolContext(result_bytes=4096)
        found = finder.run({'query': 'thing'}, ctx, None)
        self.assertIn('For the parameters of one given with no inputSchema, ask again by its name alone.', found.summary)
        cut = next(one['name'] for one in found.structured['tools'] if 'inputSchema' not in one)
        again, = finder.run({'query': cut, 'limit': 1}, ctx, None).structured['tools']
        self.assertEqual(again['inputSchema'], schema)

    def test_asked_by_its_name_alone_a_tool_is_given_alone_and_whole_or_by_its_handle(self):
        things = ['page', 'page_comment', 'page_view', 'page_team', 'page_form']

        def store(kind, **_what):
            return f'{kind}#1'
        for figure, sizes in ((4096, range(2000, 3400, 40)), (1024, range(0, 700, 20))):
            ctx = ToolContext(result_bytes=figure, store_artifact=store, reads_results=True)
            seen = set()
            for size in sizes:
                schema = {'type': 'object', 'properties': {'x': {'type': 'string', 'description': 'p' * size}}}
                finder = finding.FindTools([Stand(f'read_{thing}', f'Reads the {thing}.', schema=schema if thing == 'page' else None)
                                            for thing in things])
                found = finder.run({'query': 'read page'}, ctx, None)
                self.assertEqual(given(found)[0], 'srv__read_page')
                for one in found.structured['tools']:
                    if 'inputSchema' in one:
                        continue
                    own_name = one['name'].partition('__')[2]
                    for query in (one['name'], own_name.upper(), f'`{own_name}`'):
                        again = finder.run({'query': query}, ctx, None)  # as a model asks, with no limit
                        self.assertEqual(given(again), [one['name']])
                        self.assertNotIn('more matched', again.summary)
                        alone, = again.structured['tools']
                        if 'definition' in one:
                            self.assertTrue('inputSchema' in alone or alone['definition'] == 'text#1')
                        else:
                            self.assertIn('ask again by its name alone', found.summary)
                            self.assertIn('inputSchema', alone)
                    if one['name'] == 'srv__read_page':
                        seen.add('stored' if 'definition' in one else 'cut')
            self.assertEqual(seen, {'cut', 'stored'})

    def test_a_query_that_is_more_than_one_tool_s_name_is_not_one_s_alone(self):
        tools = [Stand('look_up', 'Looks.', server='one'), Stand('look_up', 'Looks.', server='two'),
                 Stand('search', 'Asks.', server='two')]
        self.assertIsNone(finding.only('look_up', tools))
        self.assertIsNone(finding.only('two__look_up and more', tools))
        self.assertIsNone(finding.only(' ', tools))
        self.assertIs(finding.only('two__look_up', tools), tools[1])
        self.assertIs(finding.only(' TWO__Search. ', tools), tools[2])
        # A tool's shorter name is words too: the tool it names comes first, and the rest are not lost.
        self.assertIsNone(finding.only('Search', tools))
        self.assertEqual(given(finding.FindTools(tools).run({'query': 'look_up'}, ToolContext(), None)),
                         ['one__look_up', 'two__look_up'])

    def test_what_the_model_reads_of_the_two_says_nothing_that_changes(self):
        few, many = (finding.searching(registry_of(count), True) for count in (2, 7))
        self.assertEqual(few.wire_tools(), many.wire_tools())
        found = few.get(FIND).run({'query': 'thing'}, ToolContext(), None).summary
        self.assertEqual(found, 'Found 2: srv__tool0, srv__tool1. Call each through call_tool, with its name and its '
                                'arguments.')

    def test_its_class_is_read(self):
        self.assertEqual(finding.FindTools([]).risk({'query': 'x'}, ToolContext()), READ)

    def test_a_chat_finds_among_read_only_tools_alone_and_the_rest_stay_callable_and_held_back(self):
        registry = ToolRegistry()
        registry.register('srv', [Stand('look', 'Looks.'), Stand('change', 'Changes.', read_only=False)])
        tools = registry.tool_set(['srv__look', 'srv__change'])
        searched = finding.searching(tools, True, chat=True)
        self.assertEqual([tool.name for tool in searched.get(FIND).pool], ['srv__look'])
        self.assertEqual([tool['function']['name'] for tool in searched.wire_tools()], [FIND, CALL])
        self.assertIn('srv__change', searched.names())
        searched = finding.searching(tools, True)
        self.assertEqual([tool.name for tool in searched.get(FIND).pool], ['srv__look', 'srv__change'])
        self.assertIs(finding.searching(tools, False), tools)


class FindTests(RunsCase):
    def setUp(self):
        super().setUp()
        self.server_id = self.add()
        self.engine.set_setting({'key': MCP_MAX_TOOLS, 'value': 1})

    def results(self, task_id) -> dict:
        starts = {event['toolCallId']: event['toolCallName'] for _s, event in self.stored(task_id)
                  if event['type'] == ev.TOOL_CALL_START}
        return {starts[event['toolCallId']]: event for _s, event in self.stored(task_id)
                if event['type'] == ev.TOOL_CALL_RESULT}

    def found(self, task_id) -> list:
        given = ((self.results(task_id)[FIND].get('metadata') or {}).get(ev.TUREEN) or {}).get('structured')
        return [one['name'] for one in given['tools']]

    def test_over_the_limit_a_run_starts_finds_a_tool_and_calls_it_and_its_tools_stay_the_same(self):
        task = self.go([piece(calls=[find('say it back')]), done()], [piece(calls=[ECHO_CALL]), done()],
                       [piece('It said echoed.'), done()], tools=[ECHO, PICTURE, 'kit_read'])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.found(task['id']), [ECHO])
        for index in range(3):
            self.assertEqual(self.offered(index), ['kit_read', FIND, CALL])
        self.assertEqual(self.called(), ['echo'])
        # The model read the definitions it found; the servers of every chosen tool were started first.
        sent = self.calls[1]['messages'][-1]
        self.assertEqual(sent['role'], 'tool')
        self.assertIn('"inputSchema"', sent['content'])
        self.assertEqual(self.server_starts(task['id']), [('scripted', 'done', 60.0)])
        # Recorded as one of Tureen's tools: no server named.
        self.assertEqual(self.outside_of(task['id'])[0], None)
        self.assertEqual(self.stretch_tools(task['id'])[0], ['kit_read', FIND, CALL])
        # Neither listed nor chosen anywhere.
        for name in (FIND, CALL):
            self.assertNotIn(name, [tool['name'] for tool in self.engine.list_tools()['tools']])
            self.assertIsNone(self.context.tools.get(name))

    def test_a_chosen_tool_called_before_it_is_found_runs_and_one_not_chosen_is_refused(self):
        task = self.go([piece(calls=[dict(ECHO_CALL, id='call_1'), dict(call('scripted__files_read'), id='call_2')]),
                        done()], [piece('Done.'), done()], tools=[ECHO, PICTURE])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.ended(task['id']), [(ECHO, ev.ENDED_OK, None),
                                                  ('scripted__files_read', ev.ENDED_REFUSED, 'switched_off')])
        self.assertEqual(self.called(), ['echo'])

    def test_a_tool_not_chosen_is_not_found(self):
        task = self.go([piece(calls=[find('read a file, change something, says it back')]), done()],
                       [piece('Done.'), done()], tools=[ECHO, PICTURE])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.found(task['id']), [ECHO])
        task = self.go([piece(calls=[find('read a file')]), done()], [piece('Done.'), done()], tools=[ECHO, PICTURE])
        self.assertEqual(self.found(task['id']), [])

    def test_a_tool_of_a_server_left_out_is_not_found(self):
        other = self.add('other')
        self.holder.down.add(other)
        task = self.go([piece(calls=[find('says it back')]), done()], [piece('Done.'), done()],
                       tools=[ECHO, 'other__echo'])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.found(task['id']), [ECHO])
        # Nor by its exact name.
        task = self.go([piece(calls=[find('other__echo', limit=1)]), done()], [piece('Done.'), done()],
                       tools=[ECHO, 'other__echo'])
        self.assertNotIn('other__echo', self.found(task['id']))
        self.assertEqual(self.offered(-1), [FIND, CALL])

    def test_a_stretch_resumed_after_an_approval_is_sent_the_same_tools(self):
        self.engine.update_server({'id': self.server_id, 'trust': 'ask'})
        task = self.go([piece(calls=[find('says it back')]), done()], [piece(calls=[ECHO_CALL]), done()],
                       tools=[ECHO, PICTURE, 'kit_read'])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.assertEqual(self.asked(task['id'])['reason'], ev.APPROVAL)
        self.script += [answering(piece('It said echoed.'), done())]
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.called(), ['echo'])
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(self.offered(2), ['kit_read', FIND, CALL])

    def test_the_definitions_found_count_toward_the_context_estimate(self):
        measured = []
        real = contexts.measure

        def measure(messages, tools, *args, **kwargs):
            measured.append((list(messages), tools))
            return real(messages, tools, *args, **kwargs)
        with patch.object(contexts, 'measure', measure):
            task = self.go([piece(calls=[find('says it back')]), done()], [piece('Done.'), done()],
                           tools=[ECHO, PICTURE])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        (_first, before), (messages, after) = measured
        self.assertEqual([tool['function']['name'] for tool in before], [FIND, CALL])
        self.assertEqual(after, before)
        ends = [((event.get('metadata') or {}).get(ev.TUREEN) or {}).get('context')
                for _s, event in self.stored(task['id']) if event['type'] == ev.TEXT_MESSAGE_END]
        self.assertEqual(ends[1]['estimate'], contexts.estimate(messages, after))
        self.assertIn('inputSchema', messages[-1]['content'])
        self.assertGreater(ends[1]['estimate'], contexts.estimate(messages[:-1], before))

    def test_at_or_under_the_limit_find_tools_is_not_offered(self):
        task = self.go([piece('Done.'), done()], tools=[ECHO, 'kit_read'])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.offered(0), [ECHO, 'kit_read'])
        self.engine.set_setting({'key': MCP_MAX_TOOLS, 'value': 2})
        task = self.go([piece(calls=[find('picture')]), done()], [piece('Done.'), done()],
                       tools=[ECHO, PICTURE, 'kit_read'])
        self.assertEqual(self.offered(-2), [ECHO, PICTURE, 'kit_read'])
        # Called anyway, it names no tool the run has.
        self.assertEqual(self.ended(task['id'])[0][:2], (FIND, ev.ENDED_INVALID))

    def test_a_chat_over_the_limit_finds_a_read_only_tool_and_calls_it(self):
        task = self.turn([piece(calls=[find('says it back')]), done()], [piece(calls=[ECHO_CALL]), done()],
                         [piece('Echoed.'), done()], names=(ECHO, PICTURE))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        names = [[tool['function']['name'] for tool in made['tools']] for made in self.calls]
        self.assertEqual(names, [[FIND, CALL]] * 3)
        self.assertEqual(self.called(), ['echo'])
        # The turn's estimate of its tools is of those sent, the same in each request.
        estimates = [((event.get('metadata') or {}).get(ev.TUREEN) or {}).get('contextEstimate')
                     for _s, event in self.stored(task['id']) if event['type'] == ev.TEXT_MESSAGE_END]
        for estimate, made in zip(estimates, self.calls):
            self.assertEqual(estimate['parts']['tools_schema'], estimate_tokens(json.dumps(made['tools'],
                                                                                         ensure_ascii=False)))
        # A tool its server does not mark read-only is still not a chat's, over the limit as under it.
        task = self.turn([piece('Never sent.'), done()], names=(ECHO, PICTURE, 'scripted__change'))
        self.assertEqual(task['status']['state'], rec.REJECTED)


if __name__ == '__main__':
    unittest.main()
