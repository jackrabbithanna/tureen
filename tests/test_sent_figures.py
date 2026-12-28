"""The figures that shape what a model is sent, which a person may set (step 14, WP-326), without widgets: each at its
least, its default and its most, on the function that reads it and on what that function feeds; each at its default as
the figure that was fixed before; no corner of them that leaves a request without room for its reply; and a run that goes
by them, the host's searches one number for the whole of it. And the limits' groups (WP-328): every one a session's
setting, the list of skills' share among them."""
import itertools
import json
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from src.agent import context as contexts
from src.agent import instructions, loop, presets
from src.agent import summary as summaries
from src.agent.skill_list import NAMES, SHORT, WHOLE
from src.context import describe_context, estimate_context
from src.engine import records as rec
from src.records import WireOptions
from src.settings_descriptors import SettingRefused, validate
from src.settings_policy import HOST_SEARCHES, MAX_TOOL_CALLS, RUNNING_COMMANDS
from src.settings_registry import (AUTO_OUTPUT_MOST, AUTO_OUTPUT_SHARE, AUTOCOMPACT, CHAT_AUTOCOMPACT, INSTRUCTIONS_KIB,
                                   LIMIT_KEYS, LIMIT_ROWS, LIST_SHARE, MAX_OUTPUT, NEAR_FULL, READING_FACTOR, SUMMARY_KEPT, SUMMARY_MODEL, default_registry)
from src.settings_store import LooserValue
from src.tools import host_search, paths, running, types, web
from src.tools import os as os_tools
from src.tools.executor import Executor
from test_agent_loop import AgentCase
from test_agent_summary import SummaryCase, counting, reading, summary
from test_chat_run import LoopCase, call, done, piece
from test_host_search import SearchCase, entry_of
from test_project_instructions import InstructionsCase
from test_skill_list import RunCase as SkillRunCase

# Each setting's least, default (the figure fixed before) and most, and the function that reads it from a run's settings.
FIGURES = {
    NEAR_FULL: (50, 80, 95, contexts.near_share),
    AUTO_OUTPUT_SHARE: (5, 25, 50, lambda values: contexts.auto_output(values)[0]),
    AUTO_OUTPUT_MOST: (1024, 32768, 1_000_000, lambda values: contexts.auto_output(values)[1]),
    SUMMARY_KEPT: (10, 50, 80, summaries.kept_share),
    READING_FACTOR: (1, 2, 4, types.reading_factor),
    INSTRUCTIONS_KIB: (4, 32, 256, lambda values: instructions.most_bytes(values) // 1024),
    HOST_SEARCHES: (1, 5, 20, host_search.most_searches),
    RUNNING_COMMANDS: (1, 4, 16, running.most_running),
}
LIMITS = (HOST_SEARCHES, RUNNING_COMMANDS)


class FigureTests(unittest.TestCase):
    """The done test: a table of each setting on its reader and on what the reader feeds."""

    def test_each_is_read_within_its_bounds_and_is_its_default_for_anything_else(self):
        registry = default_registry()
        for key, (least, default, most, read) in FIGURES.items():
            descriptor = registry.get(key)
            with self.subTest(key=key):
                self.assertEqual((descriptor.minimum, descriptor.default, descriptor.maximum, descriptor.integer,
                                  descriptor.nullable, descriptor.per_profile, descriptor.session, descriptor.tighter),
                                 (least, default, most, True, False, True, True, 'smaller' if key in LIMITS else None))
                for value in (least, default, most):
                    validate(descriptor, value, 'global')
                    self.assertEqual(read({key: value}), value)
                for value in (least - 1, most + 1, default + .5, None, True, str(default)):
                    self.assertEqual(read({key: value}), default)
                    with self.assertRaises(SettingRefused):
                        validate(descriptor, value, 'global')
                self.assertEqual((read(None), read({})), (default, default))
                self.assertIn(f'The default is {default:,}', descriptor.help())

    def test_a_request_is_warned_of_from_the_share(self):
        for share, tokens in ((50, 500), (80, 800), (95, 950)):
            with self.subTest(share=share):
                for used, near in ((tokens - 101, False), (tokens - 100, True)):
                    found = contexts.Fullness(used, 1000, 100, share=share)
                    self.assertEqual(found.near, near)
                    self.assertEqual(contexts.was_near(found.figures(), share), near)
                    self.assertNotIn('share', found.figures())
                self.assertFalse(contexts.Fullness(10 ** 9, None, share=share).near)

    def test_a_chat_s_estimate_warns_from_the_share_and_says_it(self):
        said, wire = [{'role': 'user', 'content': 'x' * 2400}], WireOptions()  # 600 tokens
        for share, capacity, warns, words in ((80, 750, True, '80%'), (80, 751, False, None), (80, 610, True, '80%'),
                                              (50, 1000, True, '50%'), (50, 1201, False, None),
                                              (95, 700, False, None), (95, 610, True, '95%'), (60, 1000, True, '60%')):
            with self.subTest(share=share, capacity=capacity):
                made = estimate_context(said, wire, capacity=capacity, near=share)
                self.assertEqual(made['warning'], warns)
                line = f'Estimated input and output allowance reach {words} of this context.'
                self.assertEqual(line in describe_context(made), warns)
                # The share is held where it is not the default; the rest is the same.
                plain = {**estimate_context(said, wire, capacity=capacity), 'warning': warns}
                self.assertEqual(made, plain if share == 80 else {**plain, 'near_share': share})
        # With nothing set, the bytes kept before the share was a setting.
        self.assertEqual(json.dumps(estimate_context(said, wire, capacity=750, source='host')),
                         '{"parts": {"history": 0, "prompt": 600, "system": 0, "tools_schema": 0, "retrieval": 0}, '
                         '"text_tokens": 600, "output_allowance": 0, "explicit_context": 750, "context_source": "host", '
                         '"warning": true, "image_overhead_unknown": false, "template_overhead_unknown": true}')

    def test_the_automatic_cap_follows_its_share_and_its_most(self):
        def cap(limit, share=25, most=32768, writes=None, setting=None):
            details = {'max_completion_tokens': writes} if writes else {}
            return contexts.output_cap(setting, contexts.Window(limit), details, True,
                                       *contexts.auto_output({AUTO_OUTPUT_SHARE: share, AUTO_OUTPUT_MOST: most}))
        self.assertEqual([cap(100_000, share) for share in (5, 25, 50)], [5000, 25000, 32768])
        self.assertEqual([cap(4_000_000, most=most) for most in (1024, 32768, 1_000_000)], [1024, 32768, 1_000_000])
        self.assertEqual(cap(4_000_000, most=1_000_000, writes=64000), 64000)  # never over what the model writes
        self.assertEqual([cap(None, most=most) for most in (1024, 32768, 1_000_000)], [1024, 8192, 8192])
        self.assertEqual((cap(100_000, 50, 1024, setting=2000), cap(100_000, 50, 1024, setting=0)), (2000, None))

    def test_a_summary_keeps_its_share_of_the_room(self):
        self.assertEqual([summaries.keep(10_000, 1000, 1000, share) for share in (10, 50, 80)], [800, 4000, 6400])
        self.assertEqual([summaries.keep(1000, 900, 200, share) for share in (10, 50, 80)], [0, 0, 0])

    def test_reading_gives_as_many_results_as_the_factor(self):
        for factor in (1, 2, 4):
            ctx = types.ToolContext(settings={READING_FACTOR: factor}, result_bytes=8192, context_known=True)
            with self.subTest(factor=factor):
                self.assertEqual(types.reading_bytes(ctx, os_tools.READ_BYTES, reads=True), 8192 * factor)
                self.assertEqual(web._bounds(None, ctx), (web.MOST_CHARS, 8192 * factor))
                self.assertEqual(types.reading_bytes(ctx, os_tools.SHOWN_BYTES), 8192)  # `ls`, `grep`, a command
                # Where the context is not known, and with no calling model, the tool's own cap.
                unknown = types.ToolContext(settings={READING_FACTOR: factor}, result_bytes=types.RESULT_BYTES)
                self.assertEqual(types.reading_bytes(unknown, os_tools.READ_BYTES, reads=True), os_tools.READ_BYTES)
                alone = types.ToolContext(settings={READING_FACTOR: factor})
                self.assertEqual(types.reading_bytes(alone, os_tools.READ_BYTES, reads=True), os_tools.READ_BYTES)

    def test_read_gives_a_file_s_lines_by_the_factor(self):
        folder = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(os.rmdir, folder)
        path = os.path.join(folder, 'long.txt')
        with open(path, 'w', encoding='utf-8') as stream:
            stream.write(('x' * 99 + '\n') * 400)  # 40,000 bytes
        self.addCleanup(os.unlink, path)
        read = next(tool for tool in os_tools.os_tools() if tool.name == 'read')
        shown = []
        for factor in (1, 2, 4):
            ctx = types.ToolContext(settings={READING_FACTOR: factor}, result_bytes=8192, context_known=True,
                                    folders=paths.run_folders(folder, (folder,), (), ()))
            result = read.run({'path': 'long.txt'}, ctx, None)
            self.assertIsNone(result.error)
            shown.append(result.content[0]['text'].count('x' * 99))
        self.assertEqual([lines * 100 // 8192 for lines in shown], [0, 1, 3])  # whole lines under 1, 2 and 4 times

    def test_the_searches_offered_and_the_run_s_calls_the_lower_of_the_two(self):
        for most in (1, 5, 20):
            with self.subTest(most=most):
                self.assertEqual([host_search.entry(calls, None, most)['max_uses'] for calls in (None, 0, 3, 100)],
                                 [most, 1, min(3, most), most])

    def test_as_many_commands_stay_as_the_run_allows(self):
        class Running:
            def __init__(self):
                self.done = SimpleNamespace(is_set=lambda: False)
                self.output = SimpleNamespace(size=0)

            def then(self, hook):
                pass
        tools = SimpleNamespace(names=lambda: [presets.COMMAND], source=lambda name: 'os')
        executor = SimpleNamespace(_last_handle=lambda context: 0)
        for most, words in ((1, '1 command running (c1)'), (4, '4 commands running (c1, c2, c3, c4)'),
                            (16, '16 commands running (c1, ')):
            context = SimpleNamespace(settings={RUNNING_COMMANDS: most}, task_id=f'figures-{most}')
            # A holder of this test's own: the process's is closed with the first daemon a test closes.
            with self.subTest(most=most), patch.object(running, '_holder', running.Holder()):
                commands = Executor._commands(executor, context, tools)  # type: ignore[arg-type]

                def keep():
                    return commands.keep(Running(), command='x', folder='/', where='here', risk=None, report=str)
                self.assertEqual([keep() for _ in range(most)], [f'c{number + 1}' for number in range(most)])
                with self.assertRaises(running.Unkept) as refused:
                    keep()
                self.assertIn(f'this run already keeps {words}', str(refused.exception))


# The limits that are no number: the switches (WP-339), and the model that writes a summary (WP-340).
KINDS = {AUTOCOMPACT: 'switch', CHAT_AUTOCOMPACT: 'switch', SUMMARY_MODEL: 'model'}


class GroupTests(unittest.TestCase):
    """The limits as Preferences and the agent's tab show them (WP-328)."""

    def test_each_limit_is_in_its_group_once_and_may_be_a_session_s_own(self):
        registry = default_registry()
        self.assertEqual(len(set(LIMIT_KEYS)), len(LIMIT_KEYS))
        for group, keys in LIMIT_ROWS:
            # A limit declared in the group and not listed, or listed and declared in another, is found here.
            self.assertEqual({entry.key for entry in registry if entry.group is group}, set(keys), group.id)
            for key in keys:
                entry = registry.get(key)
                with self.subTest(key=key):
                    self.assertEqual((entry.kind, entry.shown, entry.per_profile, entry.session),
                                     (KINDS.get(key, 'number'), True, True, True))
        self.assertLessEqual({entry.key for entry in registry if entry.key.startswith('limits.')}, set(LIMIT_KEYS))


class SameTests(unittest.TestCase):
    """With nothing set, each figure is what it was."""

    def test_the_arithmetic_gives_what_the_fixed_figures_gave(self):
        for limit in (*range(4, 3000), *range(4096, 1_100_000, 9973), 32768, 128_000, 131_072, 262_144):
            edge = 0.8 * limit
            for used in (int(edge) - 1, int(edge), int(edge) + 1):
                if contexts.Fullness(used, limit).near is not (used >= edge):
                    self.fail(f'{used} of {limit}')
            cap = contexts.output_cap(None, contexts.Window(limit), {}, True, *contexts.auto_output({}))
            if cap != min(limit // 4, 32768):
                self.fail(f'a cap of {cap} for {limit}')
            for left in (limit // 3, limit):
                if summaries.keep(limit, limit - left, 0, summaries.kept_share({})) != int(left * 0.5):
                    self.fail(f'kept of {left}')
        self.assertEqual(contexts.output_cap(None, contexts.Window(None), {}, True, *contexts.auto_output({})), 8192)


class CornerTests(unittest.TestCase):
    def test_no_corner_leaves_a_request_without_room_for_its_reply(self):
        """Every figure at its least, default and most together, over contexts small and large: the reply has a token at
        least and is under the context, a summary keeps less than the room and what it keeps fits with the reply, and
        the warning comes before the context is full."""
        keys = (NEAR_FULL, AUTO_OUTPUT_SHARE, AUTO_OUTPUT_MOST, SUMMARY_KEPT)
        cases = 0
        for values in itertools.product(*(FIGURES[key][:3] for key in keys)):
            settings = dict(zip(keys, values))
            for limit in (contexts.CONTEXT_LEAST, 8192, 128_000, contexts.CONTEXT_MOST):
                for writes in (None, 1, 10 ** 9):
                    for part in (0, 4, 2):  # the system prompt and the tools: none, a quarter, a half
                        cases += 1
                        fixed = limit // part if part else 0
                        details = {'max_completion_tokens': writes} if writes else {}
                        cap = contexts.output_cap(None, contexts.Window(limit), details, True,
                                                  *contexts.auto_output(settings))
                        kept = summaries.keep(limit, cap, fixed, summaries.kept_share(settings))
                        room = limit - cap - fixed
                        size = summaries.cap(cap, limit)
                        near = contexts.near_share(settings) * limit / 100
                        good = (1 <= cap < limit and room >= 0 and (0 <= kept < room or room == kept == 0)
                                and fixed + kept + cap <= limit and 1 <= size <= cap and near < limit
                                # What fills the context is warned of, and what cannot fit is not sent.
                                and contexts.Fullness(limit - cap, limit, cap, share=settings[NEAR_FULL]).near
                                and contexts.Fullness(limit - cap + 1, limit, cap).over)
                        if not good:
                            self.fail(f'{settings}, {limit}, {writes}, {fixed}: {cap}, {kept}, {size}')
        self.assertEqual(cases, 81 * 4 * 3 * 3)
        # A context of a few tokens has a cap of one, never none at all.
        self.assertEqual(contexts.output_cap(None, contexts.Window(10), {}, True, 5, 1024), 1)


class LayerTests(LoopCase):
    def test_each_layer_gives_its_own_and_only_the_limits_may_not_be_raised_from_elsewhere(self):
        resolve = self.db.settings.resolve
        for key, (least, default, most, _read) in FIGURES.items():
            with self.subTest(key=key):
                self.assertEqual(tuple(resolve(key, 'agent')), (default, 'default'))
                self.db.settings.set(key, default + 1)
                self.db.settings.set(key, default + 2, 'agent')
                self.assertEqual((resolve(key, 'tab').value, resolve(key, 'agent').value), (default + 1, default + 2))
                self.assertEqual(tuple(resolve(key, 'agent', session={'overrides': {key: most}})), (most, 'session'))
                recipe = {'overrides': {key: least}}
                self.assertEqual(tuple(resolve(key, 'agent', recipe=recipe)), (least, 'recipe'))
                if key in LIMITS:
                    with self.assertRaises(LooserValue):
                        resolve(key, 'agent', recipe={'overrides': {key: most}})
                else:
                    self.assertEqual(resolve(key, 'agent', recipe={'overrides': {key: most}}).value, most)


class RunTests(SummaryCase):
    """An agent's run that goes by them."""

    def test_the_cap_a_request_is_sent(self):
        self.kept(40000)
        self.db.settings.clear(MAX_OUTPUT)
        for key, value, cap in ((None, None, 10000), (AUTO_OUTPUT_SHARE, 50, 20000), (AUTO_OUTPUT_MOST, 1024, 1024)):
            if key:
                self.db.settings.set(key, value)
            with self.subTest(key=key):
                self.go([piece('Done.'), done()])
                self.assertEqual(self.calls[-1]['options']['num_predict'], cap)

    def test_the_first_request_past_the_share_is_marked_once(self):
        self.kept(32768)
        marked = {}
        for share in (50, 80, 95):
            self.db.settings.set(NEAR_FULL, share)
            # Reckoned at 18,073 and 27,493 tokens in the third and the fourth request: past a half, past four fifths.
            task = self.start(*(counting(reading(number, size=2200), 15) for number in (1, 2, 3)),
                              [piece('Done.'), done()])
            ends = self.ends(task['id'])
            sizes = [end[loop.CONTEXT]['tokens'] + end[loop.CONTEXT]['output'] for end in ends]
            past = [index for index, size in enumerate(sizes) if 100 * size >= share * 32768]
            marked[share] = [index for index, end in enumerate(ends) if end.get(loop.NEAR_FULL)]
            self.assertEqual(marked[share], past[:1], sizes)
        self.assertLess(marked[50], marked[80])
        self.assertEqual(marked[95], [])

    def test_a_summary_keeps_more_of_the_recent_work_with_a_larger_share(self):
        sent = {}
        for share in (10, 80):
            self.db.settings.set(SUMMARY_KEPT, share)
            task, _fourth = self.filled([piece('Done.'), done()], summarised=summary())
            self.assertEqual((task['status']['state'], len(self.summaries(task['id']))), (rec.COMPLETED, 1))
            sent[share] = len(self.calls[-1]['messages'])
        self.assertLess(sent[10], sent[80])


class ReadIntoRunTests(InstructionsCase):
    def test_the_project_s_file_is_cut_where_the_run_says(self):
        self.engine.update_folder({'id': str(self.folder_id), 'instructions': 'yes'})
        self.instructions('a' * (40 * 1024))
        for size in (4, 32, 256):
            self.db.settings.set(INSTRUCTIONS_KIB, size)
            with self.subTest(size=size):
                value, = self.kept(self.done_run()['id'])
                self.assertEqual((value['bytes'], value['cut']), (min(size, 40) * 1024, size < 40))
                self.assertIn(value['content'], self.system(-1))


class SkillShareTests(SkillRunCase):
    def test_a_session_s_own_share_is_its_run_s(self):
        """The list of skills fits whole or not by the share the session holds, whatever is set below it (WP-328)."""
        self.small(65536)
        for number in range(20):
            self.add(f's{number:02}', 'x' * 900)
        target = {'target': rec.target('a41d', 'small')}
        forms = []
        for overrides in ({}, {LIST_SHARE: 10}, {LIST_SHARE: 1}):
            session = {'session_settings': {'overrides': overrides}} if overrides else {}
            task = self.done_run(**target, **session)
            forms.append(self.lists(task['id'])[0]['form'])
            self.assertEqual(self.db.runs.get_session(task['contextId'])['settings'].get('overrides', {}), overrides)
        self.db.settings.set(LIST_SHARE, 10, 'agent')
        task = self.done_run(**target, session_settings={'overrides': {LIST_SHARE: 1}})
        forms.append(self.lists(task['id'])[0]['form'])
        self.assertEqual(forms, [SHORT, WHOLE, NAMES, NAMES])


class SearchTests(SearchCase, AgentCase):
    def test_a_change_during_a_run_does_not_reach_it(self):
        """The number is the run's record's: the same in each of its requests, whatever the setting becomes, also after
        a question it waited on; the next run has the new one."""
        self.db.settings.set(MAX_TOOL_CALLS, 50)
        self.db.settings.set(HOST_SEARCHES, 8)
        task = self.run_agent([piece(calls=[call('kit_read', key='a')]), done(1, 1)], [piece('Done.'), done(1, 1)],
                              tools=['kit_read', 'web_search'])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.db.settings.set(HOST_SEARCHES, 2)
        self.assertEqual(self.respond(task['id'], 'allow_run')['status']['state'], rec.COMPLETED)
        self.assertEqual([entry_of(sent)['max_uses'] for sent in self.calls], [8, 8])
        self.db.settings.set('approval.host_search', 'never')
        self.run_agent([piece('Done.'), done(1, 1)], tools=['kit_read', 'web_search'])
        self.assertEqual(entry_of(self.calls[-1])['max_uses'], 2)


class ChatTests(LoopCase):
    def test_a_chat_s_reply_warns_from_the_share(self):
        settings = self.settings(options={'num_ctx': 2000})
        warned = []
        for share in (95, 50):
            self.db.settings.set(NEAR_FULL, share)
            task = self.turn([piece('Blue.'), done()], prompt='word ' * 1000, names=(), settings=settings)
            estimate = self.ours(self.stored_of(task['id'], 'TEXT_MESSAGE_END')[-1])['contextEstimate']
            self.assertEqual(estimate['explicit_context'], 2000)
            warned.append((estimate['warning'], estimate['near_share']))
        self.assertEqual(warned, [(False, 95), (True, 50)])


if __name__ == '__main__':
    unittest.main()
