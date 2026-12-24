"""The search tool (step 6, WP-160), against the scripted server (`mcp_server_script.py`) and the chat's scripted
host, with no model: over `mcp_client.max_tools` outside tools a run starts with none of their definitions and
`find_tools`; the scripted model finds a tool and calls it, and the next request offers its definition, as does a
stretch resumed after an approval; a tool not chosen, or of a server left out, is not found and a call of one is
refused as before; the definitions found count toward the context estimate; at or under the limit `find_tools` is
not offered; a chat over the limit likewise, finding among read-only tools alone; `find_tools` is in no tool list.

The ranking and the bounds are tested alone, with stand-in tools.

Every server ends by itself at its script's `life`; the tests end their connections and look at the end that no
process of theirs is left."""
import json
import unittest
from unittest.mock import patch

from src.agent import context as contexts
from src.context import estimate_tokens
from src.engine import events as ev
from src.engine import records as rec
from src.settings_registry import MCP_MAX_TOOLS
from src.tools import finding
from src.tools.registry import ToolRegistry
from src.tools.types import READ, Tool, ToolContext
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
        # A definition too large to give whole is given by its name and description, without its schema, and is
        # found all the same (WP-278); the rest are whole.
        big = {'type': 'object', 'properties': {'x': {'type': 'string', 'description': 'x' * finding.found_bytes(None)}}}
        result = finding.FindTools([Stand('huge', 'A thing.', schema=big), *tools[:2]]).run(
            {'query': 'thing'}, ToolContext(), None)
        self.assertEqual(sorted(one['name'] for one in result.structured['tools']),
                         ['srv__huge', 'srv__tool0', 'srv__tool1'])
        self.assertEqual(sorted(result.facts[finding.FOUND]), ['srv__huge', 'srv__tool0', 'srv__tool1'])
        huge = next(one for one in result.structured['tools'] if one['name'] == 'srv__huge')
        self.assertEqual(huge, {'name': 'srv__huge', 'description': 'A thing.'})
        self.assertIn('its parameters are in your tools now', result.summary)
        self.assertLessEqual(len(json.dumps(result.structured).encode()), finding.found_bytes(None))
        result = finding.FindTools(tools).run({'query': 'weather'}, ToolContext(), None)
        self.assertEqual(result.structured, {'tools': []})

    def test_its_class_is_read(self):
        self.assertEqual(finding.FindTools([]).risk({'query': 'x'}, ToolContext()), READ)

    def test_a_chat_finds_among_read_only_tools_alone_and_the_rest_stay_callable_and_held_back(self):
        registry = ToolRegistry()
        registry.register('srv', [Stand('look', 'Looks.'), Stand('change', 'Changes.', read_only=False)])
        tools = registry.tool_set(['srv__look', 'srv__change'])
        searched = finding.searching(tools, True, chat=True)
        self.assertEqual([tool.name for tool in searched.get(FIND).pool], ['srv__look'])
        self.assertEqual([tool['function']['name'] for tool in searched.wire_tools()], [FIND])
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

    def test_over_the_limit_a_run_starts_finds_a_tool_and_calls_it_and_is_offered_it_from_then_on(self):
        task = self.go([piece(calls=[find('say it back')]), done()], [piece(calls=[ECHO_CALL]), done()],
                       [piece('It said echoed.'), done()], tools=[ECHO, PICTURE, 'kit_read'])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.offered(0), ['kit_read', FIND])
        self.assertEqual(self.found(task['id']), [ECHO])
        self.assertEqual(self.offered(1), [ECHO, 'kit_read', FIND])
        self.assertEqual(self.offered(2), [ECHO, 'kit_read', FIND])
        self.assertEqual(self.called(), ['echo'])
        # The model read the definitions it found; the servers of every chosen tool were started first.
        sent = self.calls[1]['messages'][-1]
        self.assertEqual(sent['role'], 'tool')
        self.assertIn('"inputSchema"', sent['content'])
        self.assertEqual(self.server_starts(task['id']), [('scripted', 'done', 60.0)])
        # Recorded as one of Tureen's tools: no server named.
        self.assertEqual(self.outside_of(task['id'])[0], None)
        self.assertEqual(self.stretch_tools(task['id'])[0], ['kit_read', FIND])
        # Neither listed nor chosen anywhere.
        self.assertNotIn(FIND, [tool['name'] for tool in self.engine.list_tools()['tools']])
        self.assertIsNone(self.context.tools.get(FIND))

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
        self.assertNotIn('scripted__files_read', self.offered(-1))

    def test_a_tool_of_a_server_left_out_is_not_found(self):
        other = self.add('other')
        self.holder.down.add(other)
        task = self.go([piece(calls=[find('says it back')]), done()], [piece('Done.'), done()],
                       tools=[ECHO, 'other__echo'])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.found(task['id']), [ECHO])
        self.assertEqual(self.offered(-1), [ECHO, FIND])

    def test_a_stretch_resumed_after_an_approval_still_offers_what_was_found(self):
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
        self.assertEqual(self.offered(2), [ECHO, 'kit_read', FIND])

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
        self.assertEqual([tool['function']['name'] for tool in before], [FIND])
        self.assertEqual([tool['function']['name'] for tool in after], [ECHO, FIND])
        ends = [((event.get('metadata') or {}).get(ev.TUREEN) or {}).get('context')
                for _s, event in self.stored(task['id']) if event['type'] == ev.TEXT_MESSAGE_END]
        self.assertEqual(ends[1]['estimate'], contexts.estimate(messages, after))
        self.assertGreater(ends[1]['estimate'], contexts.estimate(messages, before))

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
        self.assertEqual(names, [[FIND], [ECHO, FIND], [ECHO, FIND]])
        self.assertEqual(self.called(), ['echo'])
        # The definitions found are in the turn's estimate of its tools.
        estimates = [((event.get('metadata') or {}).get(ev.TUREEN) or {}).get('contextEstimate')
                     for _s, event in self.stored(task['id']) if event['type'] == ev.TEXT_MESSAGE_END]
        for estimate, made in zip(estimates, self.calls):
            self.assertEqual(estimate['parts']['tools_schema'], estimate_tokens(json.dumps(made['tools'],
                                                                                         ensure_ascii=False)))
        self.assertGreater(estimates[1]['parts']['tools_schema'], estimates[0]['parts']['tools_schema'])
        # A tool its server does not mark read-only is still not a chat's, over the limit as under it.
        task = self.turn([piece('Never sent.'), done()], names=(ECHO, PICTURE, 'scripted__change'))
        self.assertEqual(task['status']['state'], rec.REJECTED)


if __name__ == '__main__':
    unittest.main()
