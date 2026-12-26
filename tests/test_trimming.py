"""Old tool results trimmed (step 15, WP-341, `agent.trimming`): what stands for each kind of result, as a pure function;
and through a real engine with a scripted model (none is called), a run whose large old results are sent in short before a
summary would be made, for Autocompact, a request that does not fit and a host's refusal: which are trimmed and which
kept, the same bytes in every later request, after a restart and in the session's next run, a result read again by its
handle, a summary that follows where trimming is not enough, the compacts asked for that trim nothing, a sub-agent by its
own context, and what the command's history, its notes and an export say of it."""
import base64
import json
import unittest
import uuid
from unittest.mock import patch

from src.agent import loop, presets, subagents, trimming
from src.agent import summary as summaries
from src.agent.request import send_params
from src.artifact_ids import artifact_url
from src.chat_run import context_of, summary_holds
from src.cli.history import Shown
from src.cli.runner import note_text
from src.engine import events as ev
from src.engine import records as rec
from src.engine.artifacts import read_whole
from src.engine.reader import SessionReader
from src.run_words import trimmed_words
from src.settings_registry import AUTOCOMPACT, MAX_OUTPUT, NEAR_FULL
from src.tools import READ, ToolResult
from src.tools.types import READ_RESULT
from test_agent_cost import CAPABLE, CostCase
from test_agent_subagents import SubagentCase, spawn, wait
from test_agent_summary import OUT, SAID, TOO_LONG, SummaryCase, summary
from test_chat_run import GIF, answering, broken, call, done, piece
from tool_kit import KitTool, _object

ON = ['kit_big', READ_RESULT]
LIMIT = 16000
ONE = str(uuid.uuid4())


def body(key, lines=130):
    """A stored result's text: `lines` lines of 40 characters, about 1,300 tokens in all."""
    return '\n'.join(f'{key} line {number:03d}: '.ljust(39, '.') for number in range(lines))


class Big(KitTool):
    """Answers with a long text it stores under a handle, headed as a command's output is; `kind` makes it another."""
    name, title, risk_class = 'kit_big', 'Big', READ
    description = 'Read something long.'
    input_schema = _object({'key': {'type': 'string'}, 'kind': {'type': 'string'}}, ['key'])

    def run(self, args, ctx, cancel):
        self.calls.append(args)
        key, kind = args['key'], args.get('kind')
        text = body(key, 60 if kind == 'small' else 130)
        if kind == 'image':
            handle = ctx.store_artifact('image', data=base64.b64decode(GIF), media_type='image/gif')
        else:
            handle = None if kind == 'page' else ctx.store_artifact('text', text=text)
        failed = kind == 'failed'
        words = f'Exit code {3 if failed else 0}. It ran {key}.\nIts output:\n{text}'
        return ToolResult(error=words, artifact=handle) if failed else ToolResult(summary=words, artifact=handle)


def big(key, kind=None):
    """A reply that calls the tool."""
    return [piece(calls=[call('kit_big', key=key, **({'kind': kind} if kind else {}))]), done()]


def keys(count, first=0):
    return [big(f'k{number}') for number in range(first, first + count)]


class Stored:
    """The part of a run's context the short line is made with: one artifact."""

    def __init__(self, data, media='text/plain', size=None, gone=False):
        self.data, self.media, self.gone = data.encode(), media, gone
        self.size = len(self.data) if size is None else size

    def artifact_named(self, handle):
        return {'id': ONE, 'media_type': self.media, 'size': self.size} if handle == 'text#1' else None

    def read_artifact(self, artifact_id):
        if self.gone:
            raise KeyError(artifact_id)
        return self.data, self.media


class LineTests(unittest.TestCase):
    MARK = ('[To make room, Tureen left out here what shell gave, about 1300 tokens. It is kept as text#1. ')

    def short(self, content, stored, ending=ev.ENDED_OK, url=None):
        ours = {'artifact': 'text#1', 'artifactUrl': url or artifact_url(ONE), 'ending': ending}
        return trimming.shortened(stored, 'shell', ours, content, 1300)

    def lines(self, made):
        """The lines of a short text, the marker's as `MARK`."""
        self.assertIsNotNone(made)
        lines = made.split('\n')
        mark, = [line for line in lines if line.startswith(self.MARK)]
        self.assertIn(READ_RESULT, mark)
        self.assertIn('"text#1"', mark)
        return ['MARK' if line == mark else line for line in lines]

    def test_a_command_s_exit_and_its_notes_stay_and_its_output_goes(self):
        text = body('k')
        content = f'Exit code 3. It ran make.\nIts output:\n{text}\n[Two hidden files were left out.]'
        kept = ['Exit code 3. It ran make.', 'Its output:', 'MARK', '[Two hidden files were left out.]']
        for ending in (ev.ENDED_OK, ev.ENDED_ERROR):
            self.assertEqual(self.lines(self.short(content, Stored(text), ending)), kept)
        # The end of an output, cut in the middle of a line: a long piece is found, a short one stays.
        wide = '\n'.join(f'{number}: ' + 'lorem ipsum ' * 8 for number in range(60))
        for tail, kept in ((wide[-3000:], []), (wide[wide.index('\n30:') - 7:], [' ipsum '])):
            self.assertNotIn(tail.split('\n')[0].strip(), [line.strip() for line in wide.split('\n')])
            self.assertEqual(self.lines(self.short('Exit code 0.\n' + tail, Stored(wide))), ['Exit code 0.', *kept, 'MARK'])

    def test_the_first_line_of_a_call_that_failed_stays_even_where_it_is_stored(self):
        text = body('k')
        first = text.split('\n')[0]
        self.assertEqual(self.lines(self.short(text, Stored(text), ev.ENDED_ERROR)), [first, 'MARK'])
        self.assertEqual(self.lines(self.short(text, Stored(text))), ['MARK'])

    def test_a_json_result_goes_as_its_compact_line_and_as_the_strings_in_it(self):
        value = {'hits': [{'title': 'One', 'text': body('a')}, {'title': 'Two', 'text': body('b')}]}
        stored = Stored(json.dumps(value, indent=1), 'application/json')
        compact = json.dumps(value, ensure_ascii=False, separators=(',', ':'))
        self.assertEqual(self.lines(self.short(f'2 passages.\n{compact}', stored)), ['2 passages.', 'MARK'])
        self.assertEqual(self.lines(self.short(f'[S1] One\n{body("a")}\n[S2] Two\n{body("b")}', stored)),
                         ['[S1] One', 'MARK', '[S2] Two'])

    def test_what_the_artifact_does_not_hold_or_read_result_does_not_read_is_left_whole(self):
        text = body('k')
        for name, stored in (('other', Stored('{"rows": 3}', 'application/json')), ('image', Stored(text, 'image/png')),
                             ('gone', Stored(text, gone=True)), ('large', Stored(text, size=trimming.READ_MOST + 1)),
                             ('broken', Stored('{' + text, 'application/json'))):
            with self.subTest(name=name):
                self.assertIsNone(self.short(text, stored))
        self.assertIsNone(self.short(text, Stored(text), url=artifact_url(str(uuid.uuid4()))))
        self.assertIsNone(self.short(body('other') + '\n' + text, Stored(text)))  # half of it is nowhere else

    def test_a_record_with_no_text_is_no_summary_and_one_ill_made_is_passed_over(self):
        value = trimming.value('auto', [{'callId': 'c', 'name': 'shell', 'handle': 'text#1', 'tokens': 1300, 'left': 50,
                                         'content': 'x'}], 5000)
        self.assertEqual(value['tokens'], {'results': 1300, 'lines': 50, 'before': 5000, 'after': 3750})
        base = {'run_id': 'r', 'stretch_id': 'r', 'owner': None, 'content': None, 'type': ev.CUSTOM, 'name': ev.TRIMMED}
        events = [dict(base, sequence=5, ours=ours) for ours in (value, None, {'results': 3}, {'results': [None, {}]})]
        details = {'events': events, 'messages': [], 'runs': {'r': rec.COMPLETED}, 'given': {}}
        self.assertIsNone(summaries.latest(details))
        self.assertEqual(context_of(details)[0], [])
        self.assertEqual(trimming.left(details, None), 3750)


class TrimCase(SummaryCase):
    """Runs of a model of a known context, with Autocompact on."""

    def setUp(self):
        super().setUp()
        self.db.settings.clear(AUTOCOMPACT)
        self.kept(LIMIT)

    def open(self):
        self.kit['kit_big'] = Big()
        return super().open()

    def go(self, *replies, tools=ON, **fields):
        self.first = len(self.calls)
        task = self.agent('small', *replies, tools=tools, **fields)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        return task

    def trims(self, task_id):
        return [event['value'] for event in self.stored_of(task_id, ev.CUSTOM) if event['name'] == ev.TRIMMED]

    def results_sent(self, index=-1):
        """What the request `index` was sent of each result of the tool, in order."""
        return [message['content'] for message in self.given(index)
                if message['role'] == 'tool' and message['tool_name'] == 'kit_big']

    def whole(self, key, code=0):
        return f'Exit code {code}. It ran {key}.\nIts output:\n{body(key)}'


class RunTests(TrimCase):
    def test_ten_large_results_need_no_summary_and_one_is_read_again_whole(self):
        seen = {}

        def again(kwargs):
            seen['line'] = next(message['content'] for message in kwargs['messages'] if message['role'] == 'tool')
            yield piece(calls=[call(READ_RESULT, result={'ref': 'text#1'}, limit=100000)])
            yield done()
        self.script += [answering(*reply) for reply in keys(10)] + [again, answering(piece('Done.'), done())]
        task = self.sent(send_params('Do it.', rec.target('a41d', 'small'), tools=ON))
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.summaries(task['id']), [])
        self.assertEqual(self.step_names(task['id']), [f'turn {number}' for number in range(1, 13)])  # no turn more
        value, = self.trims(task['id'])
        self.assertEqual(value['reason'], 'auto')
        first = value['results'][0]
        self.assertEqual((first['name'], first['handle']), ('kit_big', 'text#1'))
        self.assertGreaterEqual(first['tokens'], trimming.LEAST)
        self.assertLessEqual(first['left'] * trimming.SHARE, first['tokens'])
        # The line names the tool, the handle and the way to read it, and what the artifact lacks stays.
        self.assertEqual(seen['line'], first['content'])
        lines = seen['line'].split('\n')
        self.assertEqual(lines[:2], ['Exit code 0. It ran k0.', 'Its output:'])
        self.assertIn('what kit_big gave, about ' + str(first['tokens']), lines[2])
        self.assertIn('text#1', lines[2])
        self.assertIn(READ_RESULT, lines[2])
        self.assertEqual(len(lines), 3)
        # Read again by its handle, from its first line to its last.
        read = next(message['content'] for message in self.given() if message.get('tool_name') == READ_RESULT)
        self.assertIn(body('k0'), read)
        # The recent part is whole, and only the older part went; the figures are those of the next request.
        sent = self.results_sent()
        self.assertEqual(sent[-1], self.whole('k9'))
        trimmed = [each['content'] for each in value['results']]
        self.assertEqual(sent, trimmed + [self.whole(f'k{number}') for number in range(len(trimmed), 10)])
        tokens = value['tokens']
        self.assertEqual(tokens['after'], tokens['before'] - tokens['results'] + tokens['lines'])
        held = [end[loop.CONTEXT]['tokens'] for end in self.ends(task['id'])]
        self.assertTrue(any(abs(size - tokens['after']) < 100 for size in held), (held, tokens))
        self.assertWellFormed(task['id'])

    def test_the_same_bytes_in_every_later_request_after_a_restart_and_in_the_next_run(self):
        task = self.go(*keys(10), [piece('Done.'), done()])
        value, = self.trims(task['id'])
        trimmed = [each['content'] for each in value['results']]
        count = len(trimmed)
        after = [index for index in range(self.first, len(self.calls)) if trimmed[0] in self.results_sent(index)]
        self.assertGreater(len(after), 1)
        for index in after:
            self.assertEqual(self.results_sent(index)[:count], trimmed)
        for one, two in zip(after, after[1:]):  # each request begins with the one before it
            self.assertEqual(self.given(two)[:len(self.given(one))], self.given(one))
        last = self.given()
        self.restart()
        self.go([piece('Next.'), done()], prompt='And next?', context_id=task['contextId'])
        self.assertEqual(self.given()[1:len(last)], last[1:])
        self.assertEqual(self.results_sent()[:count], trimmed)

    def test_what_is_kept_whole(self):
        kinds = {'k0': 'page', 'k1': 'small', 'k2': 'image', 'k3': 'failed', 'k4': None}
        task = self.go(*[big(key, kind) for key, kind in kinds.items()], *keys(7, 5), [piece('Done.'), done()])
        value = self.trims(task['id'])[0]
        self.assertEqual([each['content'].split('\n')[0] for each in value['results']][:2],
                         ['Exit code 3. It ran k3.', 'Exit code 0. It ran k4.'])  # a failure is still told
        sent = self.results_sent()
        self.assertEqual(sent[0], self.whole('k0'))
        self.assertIn(body('k1', 60), sent[1])
        self.assertIn(body('k2'), sent[2])
        self.assertNotIn(body('k3'), sent[3])
        self.assertEqual(sent[-1], self.whole('k11'))

    def test_a_skill_s_text_an_artifact_gone_and_a_run_without_read_result_are_left_and_a_summary_is_made(self):
        def gone(kwargs):
            raise KeyError('gone')
        cases = (('skill', ON, patch.object(presets, 'SKILL_TOOLS', ('kit_big',))),
                 ('gone', ON, patch.object(trimming, '_stored', return_value=None)),
                 ('off', ['kit_big'], patch.object(trimming, 'find', side_effect=gone)))
        for name, tools, patched in cases:
            with self.subTest(name=name), patched:
                self.script.clear()
                before = len(self.calls)
                task = self.sent(send_params('Do it.', rec.target('a41d', 'small'), tools=tools))
                self.script += self.model(9)
                task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
                self.assertEqual(task['status']['state'], rec.COMPLETED)
                self.assertEqual((self.trims(task['id']), len(self.summaries(task['id']))), ([], 1))
                asked, = [sent for sent in self.calls[before:] if sent['messages'][0]['content'] == summaries.OUTLINE]
                self.assertIn(body('k0'), asked['messages'][1]['content'])

    def model(self, turns):
        """`turns` calls and an answer, whichever requests are summaries'."""
        left = iter([*keys(turns), [piece('Done.'), done()]])

        def reply(kwargs):
            asked = kwargs['messages'][0]['content'] == summaries.OUTLINE
            yield from (summary() if asked else next(left))
        return [reply] * (2 * turns + 2)

    def test_where_trimming_is_not_enough_a_summary_of_the_trimmed_messages_follows_in_the_same_turn(self):
        # Beside the results, replies too long to trim.
        def said(number):
            return [piece(f'Reply {number}: ' + 'lorem ipsum ' * 500, calls=big(f'k{number}')[0]['message']['tool_calls']),
                    done()]
        replies = iter([said(number) for number in range(6)] + [[piece('Done.'), done()]])
        sent = []

        def reply(kwargs):
            asked = kwargs['messages'][0]['content'] == summaries.OUTLINE
            if asked:
                sent.append(kwargs['messages'][1]['content'])
            yield from (summary() if asked else next(replies))
        self.db.settings.set(NEAR_FULL, 55)
        self.script += [reply] * 12
        task = self.sent(send_params('Do it.', rec.target('a41d', 'small'), tools=ON))
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        names = [event.get('name') or event.get('stepName') for _s, event in self.stored(task['id'])
                 if event['type'] in (ev.STEP_STARTED, ev.CUSTOM)]
        at = names.index(ev.SUMMARY)
        self.assertEqual(names[at - 2:at], [ev.TRIMMED, summaries.STEP])
        # The first trimming was enough by itself; the one before the summary was not.
        value, made = self.trims(task['id'])[names[:at].count(ev.TRIMMED) - 1], self.summaries(task['id'])[0]
        self.assertEqual((value['reason'], made['reason']), ('auto', 'auto'))
        self.assertIn(value['results'][0]['handle'], sent[0])
        self.assertIn('what kit_big gave, about', sent[0])
        self.assertNotIn(body('k0'), sent[0])
        self.assertLess(made['tokens']['before'], value['tokens']['before'])
        # Neither is made a summary by the other: what a summary holds is read past the trimming.
        details = self.db.runs.context_details(task['contextId'])
        self.assertEqual(summaries.latest(details).text, SAID)
        self.assertTrue(summary_holds(made, details['runs']))
        self.assertWellFormed(task['id'])

    def test_autocompact_off_it_waits_until_the_request_does_not_fit_and_is_not_made_again_at_the_next(self):
        self.db.settings.set(AUTOCOMPACT, False)
        task = self.go(*keys(13), [piece('Done.'), done()])
        value, = self.trims(task['id'])
        self.assertEqual((value['reason'], self.summaries(task['id'])), ('full', []))
        self.assertGreater(value['tokens']['before'] + OUT, LIMIT)
        self.assertLess(max(end[loop.CONTEXT]['tokens'] for end in self.ends(task['id'])) + OUT, LIMIT + 1)

    def test_long_runs_trim_again_only_after_the_request_grew_and_never_change_a_line(self):
        task = self.go(*keys(26), [piece('Done.'), done()])
        made = self.trims(task['id'])
        self.assertGreater(len(made), 1)
        self.assertEqual(self.summaries(task['id']), [])
        least = summaries.least_worth(OUT, LIMIT * 80 // 100)
        for one, two in zip(made, made[1:]):
            self.assertGreaterEqual(two['tokens']['before'] - one['tokens']['after'], least)
        calls = [each['callId'] for value in made for each in value['results']]
        self.assertEqual(len(calls), len(set(calls)))
        self.assertEqual(self.results_sent()[:len(calls)],
                         [each['content'] for value in made for each in value['results']])

    def test_a_host_s_refusal_is_tried_again_in_its_turn_with_the_results_trimmed(self):
        self.unknown()
        refusal = broken(message=TOO_LONG)
        self.script += [answering(*reply) for reply in keys(8)] + [refusal, answering(piece('Done.'), done())]
        task = self.sent(send_params('Do it.', rec.target('a41d', 'small'), tools=ON))
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        value, = self.trims(task['id'])
        self.assertEqual((value['reason'], self.summaries(task['id'])), ('refused', []))
        self.assertEqual(self.results_sent()[0], value['results'][0]['content'])
        self.assertEqual(max(int(name.split()[1]) for name in self.step_names(task['id'])), 9)  # no turn more

    def test_a_second_refusal_after_the_trimming_is_summarised_for(self):
        self.unknown()
        self.script += [answering(*reply) for reply in keys(8)] + [
            broken(message=TOO_LONG), broken(message=TOO_LONG), answering(*summary()), answering(piece('Done.'), done())]
        task = self.sent(send_params('Do it.', rec.target('a41d', 'small'), tools=ON))
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.trims(task['id'])), 1)
        self.assertEqual([value['reason'] for value in self.summaries(task['id'])], ['refused'])

    def test_a_compact_asked_for_between_runs_trims_nothing(self):
        task = self.go(*keys(5), [piece('Done.'), done()])
        self.script += [answering(*summary())]
        made = self.engine.compact(task['contextId'], rec.target('a41d', 'small'), share=0)['task']
        self.assertEqual(self.reach(made['id'], *rec.TERMINAL)['status']['state'], rec.COMPLETED)
        self.assertEqual((self.trims(made['id']), len(self.summaries(made['id']))), ([], 1))
        self.assertIn(body('k0'), self.given()[1]['content'])

    def test_a_compact_asked_for_in_a_run_trims_nothing(self):
        session = []

        def reply(kwargs):
            yield from big('k5')[:1]
            self.engine.compact_session({'contextId': session[0]})
            yield done()
        self.script += [answering(*each) for each in keys(5)] + [reply, answering(*summary()),
                                                                 answering(piece('Done.'), done())]
        with patch.object(trimming, 'find', side_effect=AssertionError('nothing is trimmed')):
            first = self.go_on(session)
        self.assertEqual([value['reason'] for value in self.summaries(first)], ['asked'])
        self.assertEqual(self.trims(first), [])

    def go_on(self, session):
        session.append(str(uuid.uuid4()))
        task = self.sent(send_params('Do it.', rec.target('a41d', 'small'), tools=ON, context_id=session[0]))
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        return task['id']


class ShownTests(TrimCase):
    def test_the_words_the_command_s_history_and_note_and_an_export(self):
        task = self.go(*keys(10), [piece('Done.'), done()])
        session = task['contextId']
        value, = self.trims(task['id'])
        tokens, count = value['tokens'], len(value['results'])
        words = (f'{count} old tool results were trimmed to make room: about {tokens["results"]} tokens became about '
                 f'{tokens["lines"]}. The next request holds about {tokens["after"]}, where it held {tokens["before"]}.')
        event = next(event for event in self.stored_of(task['id'], ev.CUSTOM) if event['name'] == ev.TRIMMED)
        self.assertEqual((trimmed_words(event), note_text(event)), (words, words))
        runs = self.engine.read_session({'contextId': session})['runs']
        trees = [(run, reader.tree()) for run, reader in zip(runs, SessionReader.fold(runs))]
        lines = Shown(self.engine.get_session({'contextId': session}), str).lines(trees)
        self.assertIn(words, [line.strip() for line in lines])
        made = self.engine.export_session({'contextId': session, 'format': 'markdown'})['artifactId']
        text = read_whole(self.engine, made)[0].decode()
        handles = ', '.join(each['handle'] for each in value['results'])
        self.assertIn(f'## Trimmed\n\nOld tool results trimmed to make room: {handles}, about {tokens["results"]} tokens '
                      f'became about {tokens["lines"]}.', text)
        self.assertIn(body('k0'), text)  # the result itself is whole
        made = self.engine.export_session({'contextId': session, 'format': 'json'})['artifactId']
        messages = json.loads(read_whole(self.engine, made)[0])['conversation']['messages']
        self.assertEqual([message['trimmed'] for message in messages if message['role'] == 'trimmed'], [value])

    def test_one_result_and_another_event(self):
        value = {'results': [{}], 'tokens': {'results': 1300, 'lines': 60, 'before': 9000, 'after': 7760}}
        self.assertEqual(trimmed_words({'name': ev.TRIMMED, 'value': value}),
                         '1 old tool result was trimmed to make room: about 1300 tokens became about 60. The next request '
                         'holds about 7760, where it held 9000.')
        self.assertIsNone(trimmed_words({'name': ev.SUMMARY, 'value': value}))


class ChildTests(SubagentCase, CostCase):
    def open(self):
        self.kit['kit_big'] = Big()
        return super().open()

    def test_a_sub_agent_on_a_smaller_model_trims_its_own_by_its_own_context(self):
        self.db.settings.set(MAX_OUTPUT, OUT)
        self.extra['small'] = {'capabilities': CAPABLE, 'context_length': 100_000, 'parameters': f'num_ctx {LIMIT}'}
        self.child('Task A.', *[answering(*reply) for reply in keys(10)], answering(piece('A.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='a', model={'host': 'a41d', 'name': 'small'})]), done()],
                       [piece(calls=[wait('a', seconds=60)]), done()], [piece('Done.'), done()],
                       tools=[*ON, *subagents.NAMES])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        customs = self.stored_of(task['id'], ev.CUSTOM)
        made = [event for event in customs if event['name'] == ev.TRIMMED]
        self.assertEqual([event['subagentRunId'] for event in made], [self.child_id(task['id'], 'a')])
        self.assertEqual([event for event in customs if event['name'] == ev.SUMMARY], [])
        sent = [message['content'] for message in self.asked['Task A.'][-1]['messages'] if message['role'] == 'tool']
        self.assertEqual(sent[0], made[0]['value']['results'][0]['content'])


if __name__ == '__main__':
    unittest.main()
