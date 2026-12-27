"""What a model reads of one tool's result follows its context (step 12, WP-278): the one function
(`agent.context.result_tokens`) and its table; the executor's figure for a round, from the caller's context and the two
settings (`agent.result_share`, `agent.max_result_tokens`), with none for a run that has no calling model; a large and a
small model's reading of one result, the small one paging it with `read_result`; a sub-agent measured by its own model;
a chat's tools by its model and its session's layer; calls taken up in a later stretch measured as the first stretch
would; `find_tools` and `list_models` sized to the figure; the log's own fixed bound; and what two results at the limit
in one reply come to against the context and the point where the loop summarises. And the file tools' figures
(WP-279): the helper's table (`types.reading_bytes`), whether the context is known handed to each call and kept on a
question for a later stretch, and a `tool` run's `read` as before."""
import json
import os
import shutil
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import engine_modes
import test_agent_cost
import test_agent_subagents
import test_chat_run
import test_engine
import test_result_fits
import test_tool_executor as executor_tests
import test_tool_run
from src.agent import context as contexts
from src.agent import loop, subagents
from src.engine import events as ev
from src.engine import records as rec
from src.providers import openai_platform
from src.settings_registry import MAX_RESULT, RESULT_SHARE
from src.tools import Caller, ToolContext, ToolResult, finding
from src.tools import executor as executor_module
from src.tools import mcp as outside
from src.tools import os as os_tools
from src.tools import runner, web
from src.tools import tureen as tureen_module
from src.tools.types import RESULT_BYTES, reading_bytes, result_bytes, scaled
from test_chat_run import answering, call, done, piece
from test_find_tools import Stand
from test_mcp_client_forms import tool as defined

# The note the executor writes in place of a structured result too large to give.
NOTED = 'is too large to give here. It is stored whole as '
CAPABLE = ['completion', 'tools']


def filled(size: int) -> dict:
    """A structured value whose compact JSON is `size` bytes."""
    return {'text': 'x' * (size - len('{"text":""}'))}


def compact(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def loaded(length: int) -> dict:
    """A model's details whose context, as the scripted Ollama host loads it, is `length` (its parameters' num_ctx)."""
    return {'capabilities': CAPABLE, 'context_length': 262144, 'parameters': f'num_ctx {length}'}


def watched(test) -> list:
    """What the model's catalogue is asked from now on, its list and a model's details, in order: a call taken up in a
    later stretch must be measured with neither asked (WP-278)."""
    catalog = test.context.services.catalog
    asked: list = []
    models, details = catalog.models.side_effect, catalog.details

    def listing(*given, **named):
        asked.append('models')
        return models(*given, **named)

    def detailing(*given, **named):
        asked.append('details')
        return details(*given, **named)
    listed = patch.object(catalog, 'models', side_effect=listing)
    detailed = patch.object(catalog, 'details', side_effect=detailing)
    listed.start()
    detailed.start()
    test.addCleanup(listed.stop)
    test.addCleanup(detailed.stop)
    return asked


class FunctionTests(unittest.TestCase):
    def test_the_table(self):
        self.assertEqual((contexts.AUTO_SHARE, contexts.AUTO_RESULT, contexts.UNKNOWN_RESULT, contexts.RESULT_FLOOR),
                         (12.5, 32768, 4096, 256))
        rows = ((8000, 1000), (32768, 4096), (131072, 16384), (262144, 32768), (10 ** 6, 32768), (None, 4096))
        for window, tokens in rows:
            with self.subTest(window=window):
                self.assertEqual(contexts.result_tokens(None, None, window), tokens)
                self.assertEqual(contexts.RESULT_BYTES_PER_TOKEN * contexts.result_tokens(None, None, window),
                                 4 * tokens)
        # 32,768 tokens read 16 KiB, as every model did before; not known, the same.
        self.assertEqual(4 * contexts.result_tokens(None, None, 32768), RESULT_BYTES)
        self.assertEqual(4 * contexts.result_tokens(None, None, None), RESULT_BYTES)
        # A share of 25 doubles the first three rows, up to the ceiling; the unknown row does not follow the share.
        for window, tokens in ((8000, 2000), (32768, 8192), (131072, 32768), (262144, 32768), (None, 4096)):
            with self.subTest(share=25, window=window):
                self.assertEqual(contexts.result_tokens(25, None, window), tokens)
        # A ceiling of 2,000 bounds every row, the unknown one too.
        for window, tokens in ((8000, 1000), (32768, 2000), (131072, 2000), (262144, 2000), (None, 2000)):
            with self.subTest(ceiling=2000, window=window):
                self.assertEqual(contexts.result_tokens(None, 2000, window), tokens)
        # Unset, or anything that is not a setting's value, is automatic; rounded down; never under the floor.
        for share, ceiling in ((None, None), (0, 0), ('12.5', '32768'), (True, False), (float('nan'), -5), (101, None)):
            with self.subTest(share=share, ceiling=ceiling):
                self.assertEqual(contexts.result_tokens(share, ceiling, 131072), 16384)
        self.assertEqual(contexts.result_tokens(12.5, None, 8001), 1000)
        self.assertEqual(contexts.result_tokens(None, None, 1000), 256)
        self.assertEqual(contexts.result_tokens(1, None, 8192), 256)
        self.assertEqual(contexts.result_tokens(None, 256, 10 ** 6), 256)

    def test_a_call_reads_its_own_figure_or_the_fixed_one(self):
        self.assertEqual((result_bytes(None), result_bytes(ToolContext())), (RESULT_BYTES, RESULT_BYTES))
        self.assertEqual(result_bytes(ToolContext(result_bytes=4000)), 4000)
        self.assertEqual(executor_module.LOG_BYTES, 16 * 1024)
        self.assertIsNone(Caller('h', 'm').context)


class FileFiguresTests(unittest.TestCase):
    """What each file tool gives a call by its model's context and the two settings (WP-279): `read` at twice the
    figure and its lines scaled from 500 per 32 KiB, `ls` and `find` at the figure with 1,000 entries per 32 KiB,
    `grep` 200 lines per 32 KiB, a command and `git` 200 lines per 16 KiB, `fetch_url` by default at twice the figure
    in bytes and no more than 200,000 characters; today's caps where the context is not known, or the person's lower
    ceiling."""

    @staticmethod
    def row(share, ceiling, window):
        """(read's bytes and lines, ls's bytes and entries, grep's bytes and lines, a command's bytes and lines,
        fetch_url's characters and bytes by default) for a call whose round has the context `window`."""
        figure = contexts.RESULT_BYTES_PER_TOKEN * contexts.result_tokens(share, ceiling, window)
        ctx = ToolContext(result_bytes=figure, context_known=window is not None)
        read = reading_bytes(ctx, os_tools.READ_BYTES, reads=True)
        listed = reading_bytes(ctx, os_tools.SHOWN_BYTES)
        lines, tail = runner.tail_bounds(ctx)
        return ((read, scaled(os_tools.READ_LINES, read, os_tools.READ_BYTES)),
                (listed, scaled(os_tools.LIST_ENTRIES, listed, os_tools.SHOWN_BYTES)),
                (listed, scaled(os_tools.GREP_LINES, listed, os_tools.SHOWN_BYTES)), (tail, lines),
                web._bounds(None, ctx))

    def test_the_table(self):
        automatic = {
            8192: ((8192, 125), (4096, 125), (4096, 25), (4096, 50), (200000, 8192)),
            32768: ((32768, 500), (16384, 500), (16384, 100), (16384, 200), (200000, 32768)),
            131072: ((131072, 2000), (65536, 2000), (65536, 400), (65536, 800), (200000, 131072)),
            262144: ((262144, 4000), (131072, 4000), (131072, 800), (131072, 1600), (200000, 262144)),
            None: ((32768, 500), (32768, 1000), (32768, 200), (16384, 200), (50000, web.UNBOUND))}
        for window, cells in automatic.items():
            with self.subTest(window=window):
                self.assertEqual(self.row(None, None, window), cells)
        # A share of 25 doubles each known row up to the ceiling; the context not known keeps today's caps.
        quarter = {
            8192: ((16384, 250), (8192, 250), (8192, 50), (8192, 100), (200000, 16384)),
            32768: ((65536, 1000), (32768, 1000), (32768, 200), (32768, 400), (200000, 65536)),
            131072: automatic[262144], 262144: automatic[262144], None: automatic[None]}
        for window, cells in quarter.items():
            with self.subTest(share=25, window=window):
                self.assertEqual(self.row(25, None, window), cells)
        # A ceiling of 2,000 tokens, 8,000 bytes, bounds every known row but the smallest; with the context not known
        # it is lower than the fixed figure, and holds too.
        lower = ((16000, 244), (8000, 244), (8000, 48), (8000, 97), (200000, 16000))
        ceiling = {8192: automatic[8192], 32768: lower, 131072: lower, 262144: lower,
                   None: ((16000, 244), (8000, 244), (8000, 48), (8000, 97), (50000, 16000))}
        for window, cells in ceiling.items():
            with self.subTest(ceiling=2000, window=window):
                self.assertEqual(self.row(None, 2000, window), cells)
        # A ceiling not lower than the fixed figure leaves a context not known with today's caps.
        self.assertEqual(self.row(None, 4096, None), automatic[None])
        self.assertEqual(self.row(None, 100000, None), automatic[None])

    def test_a_call_with_no_calling_model_has_today_s_caps(self):
        for ctx in (None, ToolContext(), ToolContext(context_known=True)):
            with self.subTest(ctx=ctx):
                self.assertEqual(reading_bytes(ctx, os_tools.READ_BYTES, reads=True), os_tools.READ_BYTES)
                self.assertEqual(runner.tail_bounds(ctx), (runner.TAIL_LINES, runner.TAIL_BYTES))
                self.assertEqual(web._bounds(None, ctx), (web.DEFAULT_CHARS, web.UNBOUND))
                self.assertEqual(web._bounds(5000, ctx), (5000, 2 * web.UNBOUND))
        self.assertEqual((scaled(200, 1, 16384), scaled(500, 0, 32768)), (1, 1))  # never under one


class SizedTests(unittest.TestCase):
    """`find_tools` and `list_models` give three quarters of the figure, more to a large model than to a small one."""

    def test_find_tools_finds_every_match_whatever_the_model_and_gives_what_fits(self):
        # Five outside tools whose definitions are 3 to 5 KB, as an outside server's often are.
        tools = [Stand(f'tool{n}', f'A thing number {n}. ' + 'w' * 400, schema={'type': 'object', 'properties': {
            'x': {'type': 'string', 'description': 'p' * (2600 + 400 * n)}}}) for n in range(5)]
        sizes = [len(compact(finding.definition(tool)).encode('utf-8')) for tool in tools]
        self.assertTrue(all(3000 <= size <= 5000 for size in sizes), sizes)
        names = [tool.name for tool in tools]
        for figure, whole in ((1024, 0), (4096, 0), (65536, 5)):
            with self.subTest(figure=figure):
                found = finding.FindTools(tools).run({'query': 'thing'}, ToolContext(result_bytes=figure), None)
                given = found.structured['tools']
                self.assertEqual(found.facts, {finding.FOUND: names})  # each is offered from the next request
                self.assertNotIn('No tool matched', found.summary)
                self.assertEqual([one['name'] for one in given], names)
                self.assertEqual(sum('inputSchema' in one for one in given), whole)
                self.assertLessEqual(len(found.summary.encode('utf-8')) + 1 + len(compact(found.structured).encode(
                    'utf-8')), figure)
                for one in given:
                    self.assertTrue(one['description'].startswith('A thing number'), one)
                if whole < 5:
                    self.assertIn('its parameters are in your tools now', found.summary)
                else:
                    self.assertNotIn('inputSchema', found.summary)
        # Names too long for even the names of all five at the floor: the first that fit, and how many more matched.
        long = [Stand('t' * 200 + str(n), 'A thing.') for n in range(5)]
        found = finding.FindTools(long).run({'query': 'thing'}, ToolContext(result_bytes=1024), None)
        listed = len(found.structured['tools'])
        self.assertTrue(0 < listed < 5, listed)
        self.assertEqual(found.facts, {finding.FOUND: [tool.name for tool in long]})
        self.assertIn(f'Found 5, too many to describe here: the first {listed} are given', found.summary)
        self.assertIn(f'the {5 - listed} more are among your tools now too', found.summary)
        self.assertLessEqual(len(found.summary.encode('utf-8')) + 1 + len(compact(found.structured).encode('utf-8')),
                             1024)
        self.assertEqual(finding.found_bytes(None), 12 * 1024)

    def test_what_find_tools_found_is_read_from_its_facts_whatever_the_size_of_its_answer(self):
        start = {'type': ev.TOOL_CALL_START, 'toolCallId': 'c1', 'toolCallName': finding.NAME}

        def result(ours):
            return {'type': ev.TOOL_CALL_RESULT, 'toolCallId': 'c1', 'metadata': {ev.TUREEN: ours}}
        # A large model's answer, past what the log keeps: its names are in its facts.
        self.assertEqual(finding.found([start, result({'facts': {finding.FOUND: ['srv__a', 'srv__b']}})]),
                         ['srv__a', 'srv__b'])
        # One written before, with its structured value alone.
        self.assertEqual(finding.found([start, result({'structured': {'tools': [{'name': 'srv__c'}]}})]), ['srv__c'])

    def test_list_models_gives_more_to_a_large_model_and_each_fits(self):
        models = [{'name': f'model-{number:04d}', 'roles': [], 'vision': False, 'tools': True,
                   'structuredOutput': True} for number in range(600)]
        groups = [({'host': 'Local', 'hostId': 'a41d', 'paid': False}, models)]
        listed = {}
        for figure in (4096, RESULT_BYTES, 65536):
            most = tureen_module.list_bytes(ToolContext(result_bytes=figure))
            self.assertEqual(most, figure * 3 // 4)
            structured, summary = tureen_module._listed('chat', groups, 600, '', 'give a word', [], most)
            listed[figure] = structured['listed']
            self.assertLessEqual(len(compact(structured).encode('utf-8')), most)
            self.assertIn(f'{structured["listed"]} of 600 chat models', summary)
        self.assertEqual(tureen_module.list_bytes(None), 12 * 1024)
        self.assertLess(listed[4096], listed[RESULT_BYTES])
        self.assertLess(listed[RESULT_BYTES], listed[65536])
        # The collections, the same.
        rows = [{'name': f'notes {number}', 'id': f'c{number}', 'documents': 3, 'ready': 3} for number in range(900)]
        tool = tureen_module.ListModels(SimpleNamespace(storage=SimpleNamespace(library=SimpleNamespace(
            knowledge_collections=lambda: rows))), None)
        small = tool.run({'kind': 'collections'}, ToolContext(result_bytes=4096), None).structured
        large = tool.run({'kind': 'collections'}, ToolContext(result_bytes=65536), None).structured
        self.assertLess(small['listed'], large['listed'])
        self.assertLessEqual(len(compact(large).encode('utf-8')), 65536 * 3 // 4)


class MeasuredTests(unittest.TestCase):
    """The other tools this package moves off the fixed figure, at a small and a large model's: each fits its own,
    and the large one is given more."""
    FIGURES = (4096, 65536)

    def test_wait_agent_cuts_each_answer_to_the_figure(self):
        held = test_result_fits.children(8, 'z' * 20_000)
        states = [dict(agent=child.id, name=child.name, state='ended', turns=3, answer=child.answer,
                       handle=child.result['handle']) for child in held.values()]
        shown = {}
        for figure in self.FIGURES:
            made = subagents.Agents._shown([dict(state) for state in states], ToolContext(result_bytes=figure))
            self.assertLessEqual(len(compact({'agents': made}).encode('utf-8')), figure)
            shown[figure] = len(made[0]['answer'])
        self.assertLess(shown[4096], shown[65536])

    def test_list_agents_lists_as_many_as_the_figure_holds(self):
        import threading
        # Each with a plan whose step in progress is as long as a step may be (WP-284).
        held = test_result_fits.children(1000)
        hub = SimpleNamespace(start_again=lambda: None, lock=threading.Lock(), children=held,
                              context=test_result_fits.planned_log(held))
        listed = {}
        with patch('src.agent.loop.turns', lambda context, owner=None: 4):
            for figure in self.FIGURES:
                made = subagents.Agents.listed(hub, ToolContext(result_bytes=figure))
                self.assertLessEqual(len(made.summary.encode('utf-8')) + 1
                                     + len(compact(made.structured).encode('utf-8')), figure)
                listed[figure] = len(made.structured['agents'])
                self.assertTrue(all(one['plan'] == test_result_fits.PROGRESS for one in made.structured['agents']))
        self.assertLess(listed[4096], listed[65536])

    def test_an_outside_server_s_text_and_structured_part_follow_the_figure(self):
        tool = outside.OutsideTool(None, {'id': 'x', 'name': 'srv'}, 'srv__t',  # type: ignore[arg-type]
                                   defined('t'))
        text, structured = 'w' * 200_000, filled(20_000)
        shown = {}
        for figure in self.FIGURES:
            stored: list = []

            def store(kind, **given):
                stored.append(given)
                return f'{kind}#{len(stored)}'
            made = outside.result_of({'content': [{'type': 'text', 'text': text}], 'structuredContent': structured},
                                     tool, ToolContext(store_artifact=store, result_bytes=figure))
            self.assertLessEqual(len(made.summary.encode('utf-8')), figure)
            self.assertIn('the whole text is text#1', made.summary)
            shown[figure] = len(made.summary)
            # The structured part is stored as the result's handle where it passes the figure alone.
            self.assertEqual(made.artifact, 'text#2' if figure < 20_000 else 'text#1')
        self.assertLess(shown[4096], shown[65536])

    def test_an_outside_server_s_many_parts_and_long_text_fit_a_small_figure_line_by_line(self):
        import base64
        png = base64.b64encode(b'\x89PNG\r\n\x1a\n' + bytes(range(64))).decode()
        tool = outside.OutsideTool(None, {'id': 'x', 'name': 'srv'}, 'srv__t',  # type: ignore[arg-type]
                                   defined('t'))
        text = 'é' * 100_000
        parts = [{'type': 'text', 'text': text}, *[{'type': 'image', 'data': png, 'mimeType': 'image/png'}] * 20]
        for figure in (1024, 4096):
            for reads in (True, False):
                with self.subTest(figure=figure, reads=reads):
                    stored: list = []

                    def store(kind, **given):
                        stored.append(kind)
                        return f'{kind}#{len(stored)}'
                    made = outside.result_of({'content': parts}, tool, ToolContext(
                        store_artifact=store, result_bytes=figure, reads_results=reads))
                    self.assertLessEqual(len(made.summary.encode('utf-8')), figure)
                    lines = made.summary.split('\n')
                    # A first part of the text, then its note with the handle of the whole and how to read on.
                    self.assertTrue(lines[0].startswith('é' * 50), lines[0][:80])
                    self.assertTrue(lines[1].startswith('… (cut at '), lines[1])
                    self.assertIn('the whole text is text#1)', lines[1])
                    self.assertIn('read_result' if reads else 'Write {{text#1}}', lines[1])
                    # The images' lines whole and in order, then how many more.
                    images = [line for line in lines[2:] if line.startswith('Image ')]
                    self.assertEqual(images, [f'Image image#{number} (image/png, 72 bytes).'
                                              for number in range(2, 2 + len(images))])
                    if figure == 1024:  # a few, and how many more
                        self.assertTrue(0 < len(images) < 20, len(images))
                        self.assertEqual(lines[2:], [*images, f'… and {20 - len(images)} more parts, not described '
                                                              'here.'])
                    else:  # every one
                        self.assertEqual(lines[2:], images)
                        self.assertEqual(len(images), 20)

    def test_a_search_gives_as_many_passages_as_the_figure_holds(self):
        texts = [f'Passage {number}. ' + 'words ' * 700 for number in range(12)]
        given = {}
        for figure in self.FIGURES:
            made = tureen_module._passages_shown('12 passages found.', texts, 'passages#1',
                                                 ToolContext(result_bytes=figure))
            self.assertLessEqual(len(made.encode('utf-8')), figure)
            given[figure] = made.count('Passage ')
        self.assertEqual(given[4096], 1)
        self.assertGreater(given[65536], 10)


class ExecutorTests(executor_tests.ExecutorCase):
    """The round's figure, through the executor: a caller's context and the run's settings."""

    def setUp(self):
        super().setUp()
        self.handed: list = []  # each call's `ToolContext.result_bytes`, as the tool was handed it
        self.known: list = []  # and its `ToolContext.context_known`

    def tools(self):
        return self.runtime.context.tools.tool_set([*self.kit, 'read_result'])

    def caller_calling(self, calls, caller):
        def action(context):
            made = self.executor.run_calls(context, self.tools(), calls, None, caller=caller)
            self.settled.append(made.settled)
            return made.ask
        return action

    def giving(self, value, summary='s'):
        """kit_read gives `value` as its structured result, and keeps the figure it was handed."""
        def run(args, ctx, cancel):
            self.handed.append(ctx.result_bytes)
            self.known.append(ctx.context_known)
            return ToolResult(summary=summary, structured=value)
        return patch.object(self.kit['kit_read'], 'run', side_effect=run)

    def read(self, value, context=None, caller=True, **more):
        """What a model of `context` reads of kit_read giving `value`: (what it reads, the result's metadata)."""
        made = Caller('a41d', 'one', None, context) if caller else None
        with self.giving(value):
            task_id = self.run_script([[self.caller_calling([executor_tests.call('kit_read', {'key': 'a'})], made)]],
                                      **more)
        (settled,), = self.settled[-1:]
        return settled.content, self.results(task_id)[0][2]

    def test_a_large_model_reads_a_result_whole_and_a_small_one_has_it_stored_and_pages_it(self):
        value = {'items': [f'entry number {number:05d} of the list' for number in range(1200)]}
        size = len(compact(value).encode('utf-8'))
        self.assertTrue(38000 < size < 42000, size)
        whole, kept = self.read(value, 131072)
        self.assertEqual(whole, f's\n{compact(value)}')
        self.assertEqual(self.handed[-1], 4 * 16384)
        self.assertNotIn('structured', kept)  # past what the log keeps, whatever the model reads
        noted, kept = self.read(value, 8192)
        self.assertEqual(self.handed[-1], 4096)
        self.assertIn(NOTED + 'text#1.', noted)
        self.assertIn('read_result {"result": {"ref": "text#1"}} reads it a page at a time', noted)
        self.assertLessEqual(len(noted.encode('utf-8')), 4096)
        # read_result pages it for the small model in pages of its figure.
        small = Caller('a41d', 'one', None, 8192)
        with self.giving(value):
            self.run_script([[self.caller_calling([executor_tests.call('kit_read', {'key': 'a'})], small),
                              self.caller_calling([executor_tests.call('read_result', {'result': {'ref': 'text#1'}})],
                                                  small)]])
        (paged,), = self.settled[-1:]
        self.assertEqual(paged.ending, 'ok', paged.content)
        self.assertLessEqual(len(paged.content.encode('utf-8')), 4096)
        self.assertIn('[More follows: read_result again with offset', paged.content)
        # A large model's page is larger, and within its own figure.
        large = Caller('a41d', 'one', None, 131072)
        with self.giving(value):
            self.run_script([[self.caller_calling([executor_tests.call('kit_read', {'key': 'a'})], small),
                              self.caller_calling([executor_tests.call('read_result', {'result': {'ref': 'text#1'}})],
                                                  large)]])
        (whole_page,), = self.settled[-1:]
        self.assertGreater(len(whole_page.content), 4 * len(paged.content))
        self.assertLessEqual(len(whole_page.content.encode('utf-8')), 4 * 16384)

    def test_a_model_of_32768_tokens_reads_what_every_model_read_before(self):
        for size in (RESULT_BYTES - 1, RESULT_BYTES + 1):
            with self.subTest(size=size):
                before, _kept = self.read(filled(size), caller=False)
                now, _kept = self.read(filled(size), 32768)
                self.assertEqual(now, before)
                self.assertEqual(NOTED in now, size > RESULT_BYTES)

    def test_each_setting_changes_the_figure_and_a_run_with_no_caller_reads_neither(self):
        value = filled(20000)
        self.assertIn(NOTED, self.read(value, 32768)[0])
        self.db.settings.set(RESULT_SHARE, 25)
        self.assertEqual(self.read(value, 32768)[0], f's\n{compact(value)}')
        self.assertEqual(self.handed[-1], 4 * 8192)
        self.db.settings.set(RESULT_SHARE, 6.5)
        self.read(value, 32768)
        self.assertEqual(self.handed[-1], 4 * 2129)
        self.db.settings.clear(RESULT_SHARE)
        self.assertEqual(self.read(value, 131072)[0], f's\n{compact(value)}')
        self.db.settings.set(MAX_RESULT, 2000)
        self.assertIn(NOTED, self.read(value, 131072)[0])
        self.assertEqual(self.handed[-1], 8000)
        self.read(value, None)
        self.assertEqual(self.handed[-1], 8000)  # the context not known: the ceiling, lower than 4,096
        # A run with no calling model: no figure, the fixed one, whatever the settings say.
        self.db.settings.set(MAX_RESULT, 256)
        self.db.settings.set(RESULT_SHARE, 1)
        small = filled(10000)
        self.assertEqual(self.read(small, caller=False)[0], f's\n{compact(small)}')
        self.assertIsNone(self.handed[-1])

    def test_each_call_is_told_whether_its_model_s_context_is_known(self):
        for context, known in ((8192, True), (32768, True), (None, False), (0, False)):
            with self.subTest(context=context):
                self.read(filled(100), context)
                self.assertEqual(self.known[-1], known)
        self.read(filled(100), caller=False)
        self.assertEqual((self.handed[-1], self.known[-1]), (None, False))

    def test_the_log_keeps_at_most_its_own_bound_of_a_result_whatever_the_model(self):
        value = filled(60000)
        words, kept = self.read(value, 262144)
        self.assertEqual(self.handed[-1], 4 * 32768)
        self.assertEqual(words, f's\n{compact(value)}')  # read whole
        self.assertNotIn('structured', kept)  # and not in the event's metadata
        small = filled(executor_module.LOG_BYTES)
        _words, kept = self.read(small, 262144)
        self.assertEqual(kept['structured'], small)


class ToolRunTests(test_tool_run.ToolCase):
    """A `tool` run, and an outside client's call of Tureen's tools, have no calling model: the fixed figure."""

    def test_a_tool_run_and_an_outside_client_s_call_ignore_both_settings(self):
        self.db.settings.set(RESULT_SHARE, 1)
        self.db.settings.set(MAX_RESULT, 256)
        value = filled(10000)
        given = []

        def run(args, ctx, cancel):
            given.append(ctx.result_bytes)
            return ToolResult(summary='s', structured=value)
        for profile in ('tab', 'cli', 'mcp'):
            with self.subTest(profile=profile), patch.object(self.kit['kit_read'], 'run', side_effect=run):
                task = self.ran('kit_read', {'key': 'a'}, profile=profile)
                result, = [event for _s, event in self.stored(task['id']) if event['type'] == ev.TOOL_CALL_RESULT]
                self.assertEqual(result['content'], f's\n{compact(value)}')
        self.assertEqual(given, [None, None, None])


class ToolReadTests(test_tool_run.ToolCase):
    """A `tool` run of `read` gives what it gave before WP-279, whatever the settings: 500 lines or 32 KiB."""

    def test_a_tool_run_of_read_gives_today_s_page(self):
        self.db.settings.set(RESULT_SHARE, 1)
        self.db.settings.set(MAX_RESULT, 256)
        folder = tempfile.mkdtemp(prefix='tureen-read-')
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, 'long.txt')
        with open(path, 'w', encoding='utf-8') as file:
            file.write(''.join(f'line {number}\n' for number in range(1, 5001)))
        for profile in ('cli',):  # `tureen tools call read`: typing it is its approval
            with self.subTest(profile=profile):
                task = self.ran('read', {'path': path}, profile=profile)
                result, = [event for _s, event in self.stored(task['id']) if event['type'] == ev.TOOL_CALL_RESULT]
                self.assertIn('— lines 1 to 500:\n\nline 1\n', result['content'])
                self.assertTrue(result['content'].endswith('line 500\n\n[More follows: read again with offset 501 to '
                                                           'go on. A call gives at most 500 lines or 32 KiB.]'),
                                result['content'][-200:])


# Tureen's own tools, as a run with no folder has them by default.
OWN = ('decide', 'fetch_url', 'generate_image', 'generate_text', 'list_models', 'read_document', 'read_result',
       'search_collection', 'view_image')


class AgentTests(test_agent_cost.CostCase):
    """An agent's run on scripted models whose context is known: the round's figure is its model's."""

    def setUp(self):
        super().setUp()
        self.extra.update({'roomy': loaded(32768), 'tight': loaded(8192)})

    def contents(self, task_id):
        return [event['content'] for event in self.stored_of(task_id, ev.TOOL_CALL_RESULT)]

    def test_calls_taken_up_in_a_later_stretch_are_measured_as_the_first_stretch_would(self):
        # The round's figure is kept on its question, and the later stretch measures by it before any host is asked:
        # the tool runs with the catalogue not asked at all.
        value = filled(10000)
        asked = watched(self)
        ran: list = []

        known: list = []

        def run(args, ctx, cancel):
            ran.append((list(asked), ctx.result_bytes))
            known.append(ctx.context_known)
            return ToolResult(summary='s', structured=value)
        with patch.object(self.kit['kit_network'], 'run', side_effect=run):
            task = self.agent('tight', [piece(calls=[call('kit_network', url='https://example.org')]), done()],
                              [piece('Done.'), done()])
            self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
            item, = self.stored(task['id'])[-1][1]['outcome']['interrupts']
            self.assertEqual(item['metadata'][ev.TUREEN][executor_module.RESULT_KEY], 4096)
            # Whether the context is known goes with the figure (WP-279), for the file tools' caps.
            self.assertIs(item['metadata'][ev.TUREEN][executor_module.CONTEXT_KEY], True)
            asked.clear()
            task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual((ran, known), ([([], 4096)], [True]))
        given, = self.contents(task['id'])
        self.assertIn(NOTED, given)  # 4,096 bytes, as in the first stretch; 16 KiB would have read it whole
        self.assertLessEqual(len(given.encode('utf-8')), 4096)
        # The figure on a model of 32,768 tokens, in a later stretch too: read whole.
        ran.clear()
        with patch.object(self.kit['kit_network'], 'run', side_effect=run):
            task = self.agent('roomy', [piece(calls=[call('kit_network', url='https://example.org')]), done()],
                              [piece('Done.'), done()])
            asked.clear()
            task = self.respond(task['id'], 'allow_once')
        self.assertEqual(ran, [([], 16384)])
        self.assertEqual(self.contents(task['id']), [f's\n{compact(value)}'])

    def log_of(self, task_id):
        return SimpleNamespace(history=lambda: self.stored(task_id))

    def test_two_results_at_the_limit_in_one_reply_still_fit_before_the_loop_would_summarise(self):
        """Section 5 of the brief: each result fills what its model reads, exactly; the next request is measured as
        the loop measures it, against the context and against where it summarises (a request that, with its reply's
        cap, would pass the context). Measured when written: on 32,768 tokens the two results were reckoned at 8,238
        tokens and the request at 12,065 with 8,192 kept for the reply, 62% of the context; on 8,192, 2,094 and 5,921
        with 2,048 kept, 97%: the system prompt and the tools' definitions (3,774 tokens alone) leave a small model
        little room, and one more result would have it summarise. Since step 17 (WP-362, `read_document`, some 320
        tokens more) every tool's definition and two results no longer fit in 8,192 tokens: the small model is
        measured with the tools named: Tureen's own (`OWN`) and the one it calls here, without the test kit's thirteen
        others, whose definitions no person's run sends."""
        def run(args, ctx, cancel):
            return ToolResult(summary='', structured=filled(result_bytes(ctx)))
        measured = {}
        for model, length in (('roomy', 32768), ('tight', 8192)):
            with self.subTest(model=model), patch.object(self.kit['kit_read'], 'run', side_effect=run):
                named = {} if model == 'roomy' else {'tools': [*OWN, 'kit_read']}
                task = self.agent(model, [piece(calls=[call('kit_read', key='a'), call('kit_read', key='b')]),
                                          done()], [piece('Done.'), done()], **named)
                self.assertEqual(task['status']['state'], rec.COMPLETED)
                figure = 4 * contexts.result_tokens(None, None, length)
                given = self.contents(task['id'])
                self.assertEqual([len(text.encode('utf-8')) for text in given], [figure, figure])
                sent = self.calls[-1]
                both = contexts.estimate([message for message in sent['messages'] if message['role'] == 'tool'])
                first, second = self.ends(task['id'])
                size = contexts.Fullness(second[loop.CONTEXT]['tokens'], second[loop.CONTEXT]['limit'],
                                         second[loop.CONTEXT]['output'])
                measured[length] = (both, first[loop.CONTEXT]['tokens'], size.used, size.output, size.limit)
                self.assertEqual(size.limit, length)
                self.assertLessEqual(both, length // 4 + 64)  # two results: a quarter of the context
                self.assertFalse(size.over, measured[length])  # it fits: no summary is needed
                self.assertLessEqual(size.used + size.output, length)
        self.assertEqual(sorted(measured), [8192, 32768])


class OpenAIHostTests(test_agent_cost.CostCase):
    """An agent's run on a host of the OpenAI type, its model's details the type's own and its chat scripted: a model
    newer than the type's table of before has a known context (WP-291)."""
    HOST = 'f0a1'

    def setUp(self):
        super().setUp()
        self.db.hosts.add_host(self.HOST, 'OpenAI', openai_platform.URL, False, provider='openai_official')
        self.extra.update({name: openai_platform.describe({'id': name}) for name in ('gpt-6.2-sol', 'gpt-7-nova')})
        # The type's own chat sends a request: here the script answers in its place.
        chat = patch.object(openai_platform.OpenAIProvider, 'chat',
                            lambda provider, **given: self.answer(host=provider, **given))
        chat.start()
        self.addCleanup(chat.stop)

    def test_a_newer_model_s_result_its_window_and_its_reply_cap_follow_its_context(self):
        value = filled(200000)
        handed: list = []

        def run(args, ctx, cancel):
            handed.append((ctx.result_bytes, ctx.context_known))
            return ToolResult(summary='s', structured=value)
        for model, context, most in (('gpt-6.2-sol', 1050000, 128000), ('gpt-7-nova', 400000, 128000)):
            handed.clear()
            with self.subTest(model=model), patch.object(self.kit['kit_read'], 'run', side_effect=run):
                details = openai_platform.describe({'id': model})
                self.assertEqual((details['context_length'], details['max_completion_tokens']), (context, most))
                task = self.run_agent([piece(calls=[call('kit_read', key='a')]), done()], [piece('Done.'), done()],
                                      target=rec.target(self.HOST, model), tools=['kit_read'])
                self.assertEqual(task['status']['state'], rec.COMPLETED)
                self.assertTrue(all(host == openai_platform.URL for host in self.hosts[-2:]), self.hosts)
                # The ceiling: 32,768 tokens, 128 KiB, the model's context known.
                self.assertEqual(handed, [(4 * contexts.AUTO_RESULT, True)])
                self.assertEqual(4 * contexts.AUTO_RESULT, 131072)
                given, = self.contents(task['id'])
                self.assertIn(NOTED, given)
                self.assertLessEqual(len(given.encode('utf-8')), 131072)
                # The window has the model's context, and the cap is what `output_cap` gives for it.
                cap = contexts.output_cap(None, contexts.window(details), details, True)
                self.assertEqual(cap, 32768)
                self.assertEqual([request['options']['num_predict'] for request in self.calls[-2:]], [cap, cap])
                for end in self.ends(task['id']):
                    self.assertEqual((end[loop.CONTEXT]['limit'], end[loop.CONTEXT]['most'],
                                      end[loop.CONTEXT]['output']), (context, context, cap))

    def contents(self, task_id):
        return [event['content'] for event in self.stored_of(task_id, ev.TOOL_CALL_RESULT)]


class SubagentTests(test_agent_subagents.SubagentCase):
    """A sub-agent's results are measured by its own model."""

    def open(self):
        runtime = super().open()
        listed = runtime.context.services.catalog.models.side_effect
        runtime.context.services.catalog.models.side_effect = lambda connection, cancel=None, refresh=False: [
            *listed(connection, cancel, refresh), ('large', loaded(131072)), ('tiny', loaded(8192))]
        return runtime

    def test_a_sub_agent_on_a_smaller_model_is_cut_by_its_own_figure_and_its_parent_by_its_own(self):
        # 40 KB: past the fixed 16 KiB, within the parent's 65,536 bytes (131,072 tokens), past the child's 4,096.
        value = filled(40000)
        self.child('Task A.', answering(piece(calls=[call('kit_read', key='c')]), done()),
                   answering(piece('A done.'), done()))
        self.script += [answering(*chunks) for chunks in (
            [piece(calls=[test_agent_subagents.spawn('Task A.', name='a', model={'host': 'a41d', 'name': 'tiny'})]),
             done()],
            [piece(calls=[test_agent_subagents.wait('a', seconds=30)]), done()],
            [piece(calls=[call('kit_read', key='p')]), done()], [piece('Done.'), done()])]
        with patch.object(self.kit['kit_read'], 'run', side_effect=lambda *_given: ToolResult(summary='s', structured=value)):
            task = self.sent(loop.send_params('Do it.', rec.target('a41d', 'large'),
                                              tools=test_agent_subagents.ON))
            task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        starts = {event['toolCallId']: event for event in self.stored_of(task['id'], ev.TOOL_CALL_START)}
        read = [(event.get('subagentRunId') is not None, event['content'])
                for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT)
                if starts[event['toolCallId']]['toolCallName'] == 'kit_read']
        self.assertEqual(sorted(child for child, _content in read), [False, True])
        for child, content in read:
            with self.subTest(child=child):
                if child:
                    self.assertIn(NOTED, content)
                    self.assertLessEqual(len(content.encode('utf-8')), 4096)
                else:
                    self.assertEqual(content, f's\n{compact(value)}')
        self.assertWellFormed(task['id'])


class ChatTests(test_chat_run.LoopCase):
    """A chat's tools are measured by its model and the two settings, a session's own over the profile's."""

    def open(self):
        runtime = super().open()
        listed = runtime.context.services.catalog.models.side_effect
        runtime.context.services.catalog.models.side_effect = lambda connection, cancel=None, refresh=False: [
            *listed(connection, cancel, refresh), ('roomy', loaded(131072)), ('tight', loaded(8192))]
        return runtime

    def contents(self, task_id):
        return [event['content'] for event in self.stored_of(task_id, ev.TOOL_CALL_RESULT)]

    def test_a_chat_s_results_follow_its_model_and_its_session_s_own_setting_wins(self):
        # The large model (131,072 tokens, 65,536 bytes) reads 40 KB whole, past the fixed 16 KiB; the small one
        # (8,192 tokens, 4,096 bytes) has 10 KB stored.
        held = {'value': filled(40000)}
        with patch.object(self.kit['kit_read'], 'run', side_effect=lambda *_given: ToolResult(
                summary='s', structured=held['value'])):
            task = self.turn([piece(calls=[call('kit_read', key='a')]), done()], [piece('Read.'), done()],
                             settings=self.settings('roomy'))
            self.assertEqual(self.contents(task['id']), [f's\n{compact(held["value"])}'])
            held['value'] = value = filled(10000)
            whole = f's\n{compact(value)}'
            task = self.turn([piece(calls=[call('kit_read', key='a')]), done()], [piece('Read.'), done()],
                             settings=self.settings('tight'))
            noted, = self.contents(task['id'])
            self.assertIn(NOTED, noted)
            # The profile's share, a half: the small model reads it whole.
            self.db.settings.set(RESULT_SHARE, 50)
            task = self.turn([piece(calls=[call('kit_read', key='a')]), done()], [piece('Read.'), done()],
                             settings=self.settings('tight'))
            self.assertEqual(self.contents(task['id']), [whole])
            # The session's own, an eighth, wins over the profile's.
            session = task['contextId']
            self.engine.update_session({'contextId': session, 'settings': {'overrides': {RESULT_SHARE: 12.5}}})
            task = self.turn([piece(calls=[call('kit_read', key='a')]), done()], [piece('Read.'), done()],
                             settings=self.settings('tight'), context_id=session)
            again, = self.contents(task['id'])
            self.assertIn(NOTED, again)

    def test_a_chat_s_calls_taken_up_in_a_later_stretch_are_measured_by_its_model(self):
        # Measured as the first stretch measured them, with no host asked before the call is taken up.
        value = filled(10000)
        asked = watched(self)
        ran: list = []

        def run(args, ctx, cancel):
            ran.append((list(asked), ctx.result_bytes))
            return ToolResult(summary='s', structured=value)
        with patch.object(self.kit['kit_network'], 'run', side_effect=run):
            task = self.turn([piece(calls=[call('kit_network', url='https://example.org')]), done()],
                             [piece('Written.'), done()], names=('kit_network',), settings=self.settings('tight'))
            self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
            item, = self.stored(task['id'])[-1][1]['outcome']['interrupts']
            self.assertEqual(item['metadata'][ev.TUREEN][executor_module.RESULT_KEY], 4096)
            asked.clear()
            task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(ran, [([], 4096)])
        given, = self.contents(task['id'])
        self.assertIn(NOTED, given)
        self.assertLessEqual(len(given.encode('utf-8')), 4096)


EXCLUDED: dict = {}
engine_modes.over_socket(globals(), test_engine.EngineCase, EXCLUDED)

if __name__ == '__main__':
    unittest.main()
