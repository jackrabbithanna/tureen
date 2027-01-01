"""A document of a project's plan too long for a model to rewrite, and what the model has of a plan already (step 25, WP-466: `tools.plan_rewrite`, `tools.plan_sight`, `agent.trimming`): the two
limits of a rewrite, each side of each, with a cap of the person's and with none; what is said and refused by them, and what works at every length; a reply cut off as it wrote a plan; what the list of
sections says of one that was given; the line in place of a long section the agent has; and old reads left out before a summary. Scripted models only. No host and no display."""
import contextlib
import json
import unittest
from unittest.mock import patch

from src.agent import context as contexts
from src.agent import loop, trimming
from src.agent.request import send_params
from src.engine import events as ev
from src.engine import records as rec
from src.engine.artifacts import read_whole
from src.settings_policy import PROJECT_PLANS_ASKING
from src.tools import executor
from src.tools import project_plan_changes as changing
from src.tools.plan_rewrite import SECTION_ALONE, SECTION_TOO_LONG, TOO_LONG, held, most_rewritten, too_long
from src.tools.types import EARLIER, PLAN_GIVEN, PLAN_READ, PROJECT_PLANS, READ_RESULT, WRITE_PROJECT_PLAN
from test_agent_cost import cut
from test_agent_summary import MAX_OUTPUT, SummaryCase, summary
from test_agent_summary import reading as long_read
from test_chat_run import answering, call, piece
from test_project_plan_changes import END, ONCE, see, write
from test_project_plan_seen import SeenCase, ask, both
from test_project_plans_tool import calls_in, read
from test_tool_policy import ALWAYS
from test_trimming import Big, big

UNSEEN = 'you have not been given'
KEPT = 'kept as version'
HAVE = 'You have this section, unchanged, from version'
HAS_IT = 'you have it, unchanged'


def words(size, name='word'):
    """Lines of prose of about `size` bytes."""
    line = f'Some {name} of a plan that says what is to be done here.\n'
    return line * max(1, size // len(line))


def parts(count, size, text=words):
    return '# Big\n\nWhat it is for.\n\n' + ''.join(f'## Part {n}\n\n{text(size, f"part {n}")}\n' for n in range(1, count + 1))


def exactly(tokens, **arguments):
    """A document whose call takes just so many tokens."""
    text = '# A\n\n'
    text += 'x' * (tokens * 4 - len(json.dumps({**arguments, 'content': text}, ensure_ascii=False).encode()))
    assert held(text, **arguments) == tokens
    return text


class PureTests(unittest.TestCase):
    def test_the_smaller_of_the_two_limits_holds_and_one_alone_where_the_other_is_not_known(self):
        for limit, fixed, output, most in ((32768, 768, 8192, 6144), (4096, 1024, 1024, 768), (4096, 3096, 1024, 0), (4096, 1572, 1500, 1024), (32768, 11050, 16384, 5334), (32768, 11050, None, 10859), (32768, 11050, 8192, 6144), (131072, 1000, 32768, 24576), (None, 500, 8192, 6144),
                                           (32768, 768, None, 16000), (32768, 768, 0, 16000), (None, 500, None, None), (None, 500, 0, None), (1000, 2000, 800, 0)):
            with self.subTest(limit=limit, fixed=fixed, output=output):
                self.assertEqual(most_rewritten(limit, fixed, output), most)

    def test_a_text_is_counted_as_the_call_holds_it(self):
        plain, marked = 'a' * 3000, 'a"\\\n' * 750
        self.assertEqual(len(plain), len(marked))
        most = held(plain, plan=1)
        self.assertFalse(too_long(plain, most, plan=1))
        self.assertTrue(too_long(marked, most, plan=1))
        self.assertEqual((too_long(plain, None), too_long(' \n', 0), too_long('a', 0)), (False, False, True))

    def test_the_line_for_several_old_reads_names_each_once_and_no_more_than_a_dozen(self):
        def of(number, what, **arguments):
            return {'number': number, 'what': what, 'call': {'plan': number, **arguments}}
        self.assertEqual(trimming.plan_line(3, [of(1, 'section "#a"', section='#a')]),
                         '[To make room, Tureen left out here what project_plans gave of plan 1, version 3: section "#a". To read it again: project_plans {"plan": 1, "section": "#a"}]')
        said = trimming.plan_line(3, [of(1, 'section "#a"', section='#a'), of(1, 'section "#b"', section='#b'), of(1, 'section "#a"', section='#a'), of(1, 'the whole document', whole=True)])
        self.assertIn('section "#a", section "#b" and the whole document. To read one again: project_plans {"plan": 1, "section": "#a"} or project_plans {"plan": 1, "whole": true}]', said)
        many = trimming.plan_line(None, [of(1, f'section "#{n}"', section=f'#{n}') for n in range(30)])
        self.assertIn('of plan 1: section "#0"', many)
        self.assertIn('section "#11" and 18 more.', many)

    def test_the_least_worth_leaving_out_follows_what_the_model_reads(self):
        self.assertEqual([trimming.least_read(4 * tokens) for tokens in (512, 1024, 4096, 32768)], [256, 512, 1024, 1024])


class LongCase(SummaryCase, SeenCase):
    def setUp(self):
        super().setUp()
        self.db.settings.clear(MAX_OUTPUT)
        self.figures = []  # of each request of a run that may change plans
        real = loop.most_rewritten

        def keep(*args):
            self.figures.append(real(*args))
            return self.figures[-1]
        patcher = patch.object(loop, 'most_rewritten', keep)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_in(self, *replies, tools=(PROJECT_PLANS, 'kit_read')):
        self.script += [each if callable(each) else answering(*each) for each in replies]
        task = self.sent(send_params('Do it.', rec.target('a41d', 'small'), tools=list(tools), project_id=self.project))
        return self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)

    def results(self, task):
        """What every call was answered, in order."""
        self.assertEqual(task['status']['state'], rec.COMPLETED, task['status'])
        return [event['content'] for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT)]

    def fixed(self):
        """The tokens of the last request's instructions and tools, as it was sent."""
        sent = self.calls[-1]
        return contexts.estimate([{'role': 'system', 'content': sent['messages'][0]['content']}], sent['tools'])

    def trims(self, task):
        return [event['value'] for event in self.stored_of(task['id'], ev.CUSTOM) if event['name'] == ev.TRIMMED]

    def next_page(self, kwargs):
        """The call the last result writes out for its next page."""
        last = [message['content'] for message in kwargs['messages'] if message['role'] == 'tool'][-1]
        return iter(ask(**calls_in(last)[-1]))

    def listed(self, said, name):
        """The line of the list for a section."""
        return next(line for line in said.split('\n') if line.strip().startswith(f'- "{name}"'))


class LimitTests(LongCase):
    def test_a_document_at_each_limit_and_one_token_over_it(self):
        rows = ((self.kept, 32768, None), (self.kept, 32768, 1000), (self.kept, 4096, None), (self.kept, 8192, 5500), (self.kept, 8192, 0), (self.unknown, None, None), (self.unknown, None, 600))
        for known, length, cap in rows:
            with self.subTest(context=length, cap=cap):
                known(*([length] if length else []))
                self.db.settings.set(MAX_OUTPUT, cap)
                self.fresh()
                self.run_in(END)
                self.figures.clear()
                self.run_in(ask(), END)
                most = self.figures[0]
                if length is None or cap == 1000:
                    self.assertEqual(most, {None: 6144, 1000: 750, 600: 450}[cap])
                elif cap == 5500:  # what the cap leaves for the text as read is less than three quarters of the cap
                    self.assertEqual(most, 8192 - self.fixed() - 5500)
                elif cap == 0:
                    self.assertEqual(most, (8192 - self.fixed()) // 2)
                for over in (0, 1):
                    self.fresh(exactly(most + over, plan=1))
                    said, = self.results(self.run_in(write(plan=1, content='# B\n'), END))
                    self.assertEqual(self.figures[-1], most)
                    self.assertIn(TOO_LONG if over else UNSEEN, said)
                    self.assertNotIn(UNSEEN if over else TOO_LONG, said)

    def test_what_the_cap_leaves_for_the_text_as_read_bounds_it_and_is_said_from_the_first_list(self):
        self.kept(8192)
        self.db.settings.set(MAX_OUTPUT, 4096)
        text = parts(11, 1000)
        self.fresh(text)
        listed, refused = self.results(self.run_in(see(), write(plan=1, content='# B\n'), END))
        most = 8192 - self.fixed() - 4096
        self.assertEqual(set(self.figures), {most})
        self.assertLess(most, held(text, plan=1))
        self.assertLess(held(text, plan=1), min((8192 - self.fixed()) // 2, 3072))  # by half of the room it would have passed
        self.assertIn(TOO_LONG, listed)
        self.assertIn('Its sections', listed)
        self.assertIn(TOO_LONG, refused)

    def test_a_short_document_given_whole_says_so_too(self):
        self.kept(8192)
        self.db.settings.set(MAX_OUTPUT, 100)
        self.fresh(words(400))
        said, = self.results(self.run_in(see(), END))
        self.assertEqual(self.figures[-1], 75)
        self.assertEqual(said.split('\n')[2:4], [TOO_LONG, '----- text of plan 1 -----'])
        self.assertIn(words(400), said)
        self.db.settings.set(MAX_OUTPUT, 1000)
        self.assertNotIn(TOO_LONG, self.results(self.run_in(see(), END))[0])

    def test_it_is_said_before_what_else_is_wrong_with_the_call(self):
        self.kept(4096)
        self.fresh(parts(3, 4000))
        whole, section, gone = self.results(self.run_in(write(plan=1, content=''), write(plan=1, section='Part 1', content='No heading.'), write(plan=1, section='Part 1', content=''), END))
        self.assertIn(TOO_LONG, whole)
        self.assertEqual({section, gone}, {f'{changing.NOTHING}. {SECTION_ALONE}'})

    def test_what_a_note_of_an_earlier_run_gave_is_marked_as_a_result_s_is(self):
        gave = []
        real = loop.PlanLooks

        def keep(each):
            gave.append(list(each))
            return real(gave[-1])
        emit = loop.AgentKind._emit_given

        def emitted(context, value, held):
            """With what a note of WP-467's gives: none says anything of a plan's text yet."""
            emit(context, value and {**value, PLAN_GIVEN: {'plan': self.one, 'project': self.project, 'version': 1}}, held)
        self.fresh()
        context = self.go_on(END)['contextId']
        self.engine.update_session({'contextId': context, 'planId': self.one, 'planWork': {'for': 'task', 'task': 1}})
        self.finished(self.go_on(END, context_id=context, project_id=None))
        self.change(self.one, 1, status='done')
        with patch.object(loop, 'PlanLooks', keep), patch.object(loop.AgentKind, '_emit_given', staticmethod(emitted)):
            self.finished(self.go_on(see(), END, context_id=context, project_id=None))
            own = gave[:]
            gave.clear()
            self.finished(self.go_on(see(), END, context_id=context, project_id=None))
        self.assertEqual([[bool(facts.get(EARLIER)) for facts in each] for each in (own[0], gave[0])], [[False], [True, True, False]])

    def test_with_neither_known_it_goes_by_what_was_seen_alone(self):
        self.unknown()
        self.db.settings.set(MAX_OUTPUT, 0)
        self.fresh(parts(60, 4096))
        said = self.results(self.run_in(see(), write(plan=1, content='# B\n'), END))
        self.assertEqual(set(self.figures), {None})
        self.assertNotIn(TOO_LONG, said[0])
        self.assertIn(UNSEEN, said[1])

    def test_one_under_the_limit_is_read_in_pages_and_rewritten_and_marks_and_breaks_count(self):
        self.kept(32768)
        plain = parts(20, 1000)
        self.fresh(plain)
        said = self.results(self.run_in(ask(plan=1, whole=True), self.next_page, write(plan=1, content='# B\n'), END))
        self.assertIn(f'{KEPT} 2', said[-1])
        self.assertNotIn(TOO_LONG, said[0])
        marked = parts(20, 1000, lambda size, _name: '"\\\n' * (size // 3))
        self.assertLess(len(marked) // 4, self.figures[-1])
        self.fresh(marked)
        said = self.results(self.run_in(write(plan=1, content='# B\n'), END))
        self.assertIn(TOO_LONG, said[-1])

    def test_a_document_of_the_most_a_plan_holds_on_a_small_context(self):
        self.kept(4096)
        smaller = ''.join(f'### Item {n}\n\n{words(500, f"item {n}")}\n' for n in range(1, 13))
        text = f'# Big\n\nWhat it is for.\n\n## Long\n\nIts own.\n\n{smaller}## Alone\n\n{words(8000, "alone")}\n' + ''.join(f'## Part {n}\n\n{words(1000, f"part {n}")}\n' for n in range(1, 230))
        text += '## Last\n\n' + words(256 * 1024 - len(text.encode()) - 100, 'last')
        self.assertGreater(len(text.encode()), 255 * 1024)
        listing = 'project_plans {"plan": 1} lists its sections.'

        def of(*replies):
            self.fresh(text)
            return self.results(self.run_in(*replies, END))
        listed, = of(see())
        self.assertEqual(listed.split('\n')[2], TOO_LONG, listed)
        self.assertIn('- "Long": ~', listed)
        first, second = of(ask(plan=1, whole=True), self.next_page)
        self.assertEqual(first.split('\n')[2], TOO_LONG, first)
        self.assertIn('What it is for.', first)
        self.assertNotIn(TOO_LONG, second)
        for said in (first, second):
            self.assertLessEqual(len(said.encode()), 2048)
        self.assertEqual(of(write(plan=1, content='# B\n')), [f'{changing.NOTHING}. {TOO_LONG} {listing}'])
        self.assertIn(KEPT, of(ask(plan=1, section='Part 5'), write(plan=1, section='Part 5', content='## Part 5\n\nMine.\n'))[-1])
        self.assertIn('## Part 5\n\nMine.\n\n## Part 6\n', self.text_of(self.one))
        self.assertIn(KEPT, of(write(plan=1, old_text='Its own.', new_text='Mine.'))[-1])
        self.assertIn(KEPT, of(write(plan=1, after='Part 5', content='## New\n\nMine.\n'))[-1])
        # A section over it: by a smaller heading, and by a passage where it has none.
        said, those = of(write(plan=1, section='Long', content='## Long\n'), self.next_page)
        self.assertTrue(said.startswith(f'{changing.NOTHING}. {SECTION_TOO_LONG} project_plans {{"cursor": '), said)
        self.assertTrue(said.endswith(' lists those in it.'), said)
        self.assertIn('"Item 1": ~', those)
        self.assertIn(KEPT, of(ask(plan=1, section='Item 2'), write(plan=1, section='Item 2', content='### Item 2\n\nMine.\n'))[-1])
        self.assertEqual(of(write(plan=1, section='Alone', content='## Alone\n'))[-1], f'{changing.NOTHING}. {SECTION_ALONE}')
        self.assertIn(KEPT, of(write(plan=1, old_text='## Alone\n', new_text='## Alone now\n'))[-1])

    def test_an_agent_that_changes_no_plan_has_no_limit(self):
        self.kept(4096)
        self.fresh(parts(60, 4096))
        task = self.sent(send_params('Do it.', rec.target('a41d', 'small'), tools=['kit_read']))
        self.reach(task['id'], *rec.TERMINAL)
        self.assertEqual(self.figures, [])  # in no project

    def test_a_reply_cut_off_as_it_wrote_a_plan(self):
        self.kept(32768)
        self.fresh()
        before = self.text_of(self.one)
        cut_off = [piece(calls=[call(WRITE_PROJECT_PLAN, plan=1, content='# B')]), cut()]
        task = self.run_in(see(), cut_off, write(plan=1, section='Store', content='## Store\n\nMine.\n'), END)
        said = self.results(task)
        self.assertEqual(len(said), 2)  # the one cut off ran nothing
        self.assertIn(f'{KEPT} 2', said[-1])
        notes = [message['content'] for message in self.calls[-1]['messages'] if message['content'].startswith(loop.CUT_OFF)]
        self.assertEqual(notes, [f'{loop.CUT_OFF} {loop.CUT_PLAN_NOTE}'])  # the same in each later request
        self.fresh()
        task = self.run_in(cut_off, cut_off)
        self.assertEqual((task['status']['state'], self.closing(task['id'])['code'], self.text_of(self.one)), (rec.FAILED, 'length', before))

    def test_an_answer_after_a_restart_goes_by_the_figure_the_round_asked_with(self):
        self.db.settings.set(PROJECT_PLANS_ASKING, ALWAYS)
        self.kept(32768)
        for later, taken in ((parts(20, 1000), True), (parts(40, 1000), False)):
            for key in (True, False):
                with self.subTest(taken=taken, key=key):
                    self.fresh(parts(20, 1000))
                    task = self.run_in(ask(plan=1, whole=True), self.next_page, write(plan=1, content='# B\n'))
                    self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
                    self.assertEqual(self.asked_of(task)['metadata'][ev.TUREEN][executor.REWRITES_KEY], self.figures[-1])
                    self.assertEqual(self.figures[-1], 6144)
                    if not taken:
                        self.put_text(self.one, later)
                    self.kept(4096)  # what the model has now is not asked
                    self.restart()
                    self.script.append(answering(*END))
                    if key:
                        said = self.results(self.respond(task['id'], ONCE))[-1]
                    else:  # a question an older build asked
                        real = executor._ours
                        with patch.object(executor, '_ours', lambda item: {name: value for name, value in real(item).items() if name != executor.REWRITES_KEY}):
                            said = self.results(self.respond(task['id'], ONCE))[-1]
                    self.assertIn(KEPT if taken else TOO_LONG if key else UNSEEN, said)
                    self.kept(32768)


class ListTests(LongCase):
    def setUp(self):
        super().setUp()
        self.kept(32768)
        self.text = parts(30, 400)

    def test_what_the_list_says_of_a_section_that_was_given(self):
        self.fresh(self.text)
        changed = self.text.replace('part 2 of', 'part two of')
        said = self.results(self.run_in(see(), ask(plan=1, section='Part 1'), ask(plan=1, section='Part 2'), see(), self.after(self.put(changed), see()),
                                        self.after(self.put(changed.replace('part 3 of', 'part three of')), see()), ask(plan=1, section='Part 2'), see(), END))
        self.assertNotIn(HAS_IT, said[0])
        self.assertNotIn('changed in', said[0])
        self.assertEqual([HAS_IT in self.listed(said[3], f'Part {n}') for n in (1, 2, 3)], [True, True, False])
        for at in (4, 5):
            self.assertIn(HAS_IT, self.listed(said[at], 'Part 1'))
            self.assertIn('changed in version 2, after you were given it', self.listed(said[at], 'Part 2'))
            self.assertNotIn('version', self.listed(said[at], 'Part 3'))  # it was never given
        self.assertIn(HAS_IT, self.listed(said[7], 'Part 2'))

    def test_a_section_given_and_left_out_by_a_summary_is_as_one_never_given(self):
        rounds = [ask(plan=1, section='Part 1'), long_read(1, size=6000), long_read(2, size=6000), long_read(3, size=6000)]
        self.fresh(self.text)
        self.unknown()
        self.db.settings.set(MAX_OUTPUT, 100)
        task = self.run_in(*rounds, see(), END)
        self.assertIn(HAS_IT, self.listed(self.results(task)[-1], 'Part 1'))
        sizes = [ours[loop.CONTEXT]['tokens'] for ours in self.ends(task['id'])]
        self.fresh(self.text)
        self.kept(self.between(sizes, 4))
        with patch.object(trimming, 'find', return_value=[]):
            task = self.run_in(*rounds, summary(), see(), END)
        self.assertEqual(len(self.summaries(task['id'])), 1)
        said = self.results(task)[-1]
        self.assertNotIn(HAS_IT, said)
        self.assertNotIn('after you were given it', said)


class LineTests(LongCase):
    """Of a model that reads 4,096 tokens of one result, so a section of over 8 KiB is long."""

    def setUp(self):
        super().setUp()
        self.kept(32768)
        self.text = f'# Big\n\nWhat it is for.\n\n## Long\n\n{words(9000, "long")}\n## Short\n\n{words(2000, "short")}\n'
        self.long, self.short = ask(plan=1, section='Long'), ask(plan=1, section='Short')

    def test_a_long_one_is_answered_with_the_line_once_and_then_given_and_a_short_one_always_given(self):
        self.fresh(self.text)

        def copied(kwargs):
            """The call as the line writes it out."""
            return iter(ask(**calls_in(kwargs['messages'][-1]['content'])[0]))
        first, line, again, fourth, short, twice, thrice = self.results(self.run_in(self.long, self.long, copied, self.long, self.short, self.short, self.short, END))
        self.assertIn('Some long of a plan', first)
        self.assertEqual(line.split('\n')[2], f'{HAVE} 1. Ask again to have it once more: project_plans {{"plan": 1, "section": "#long"}}')
        self.assertLess(len(line), 400)
        self.assertEqual((again, fourth), (first, line))
        self.assertEqual({short, twice, thrice}, {short})
        self.assertIn('Some short of a plan', short)

    def test_where_the_text_is_not_as_it_was_or_is_not_there_it_is_given(self):
        self.fresh(self.text)
        said = self.results(self.run_in(self.long, self.after(self.put(self.text.replace('long of', 'other of')), self.long), END))
        self.assertIn('Some other of a plan', said[1])
        # Another section changed: it stands as it was, from the version it was given in.
        self.fresh(self.text)
        said = self.results(self.run_in(self.long, self.after(self.put(self.text.replace('short of', 'other of')), self.long), END))
        self.assertIn(f'{HAVE} 1. ', said[1])
        # Given in an earlier run of the session, though the request has it still.
        self.fresh(self.text)
        task = self.run_in(self.long, END)
        self.script += [answering(*self.long), answering(*END)]
        task = self.sent(send_params('Go on.', rec.target('a41d', 'small'), tools=[PROJECT_PLANS], context_id=task['contextId']))
        self.assertIn('Some long of a plan', self.results(self.reach(task['id'], *rec.TERMINAL))[-1])

    def test_the_line_counts_as_the_text_while_that_is_in_the_request(self):
        mine = write(plan=1, section='Long', content='## Long\n\nMine.\n')
        self.fresh(self.text)
        said = self.results(self.run_in(self.long, self.long, mine, END))
        self.assertIn(HAVE, said[1])
        self.assertIn(f'{KEPT} 2', said[2])
        real = loop.AgentKind._details

        def details(context, dropped):
            """As if the first result, the text, had been trimmed once so `many` were given."""
            found, latest = real(context, dropped)
            given = [each for each in found['events'] if ((each.get('ours') or {}).get('facts') or {}).get(PLAN_GIVEN)]
            if len(given) < many:
                return found, latest
            event = {**given[0], 'type': ev.CUSTOM, 'name': ev.TRIMMED, 'ours': {'results': [{'callId': given[0]['call_id'], 'content': '[Left out.]'}]}}
            return dict(found, events=[*found['events'], event]), latest
        with patch.object(loop.AgentKind, '_details', staticmethod(details)):
            many = 2  # the text and the line
            self.fresh(self.text)
            said = self.results(self.run_in(self.long, self.long, mine, END))
            self.assertIn(HAVE, said[1])
            self.assertIn(UNSEEN, said[2])
            many = 1  # the text alone, so that nothing but its being gone has it given again
            self.fresh(self.text)
            said = self.results(self.run_in(self.long, self.long, END))
            self.assertIn('Some long of a plan', said[1])
            self.assertNotIn(HAVE, said[1])


class TrimTests(LongCase):
    """Sections of about 500 tokens each, read one at a time, with no `read_result`."""

    def open(self):
        self.kit['kit_big'] = Big()
        return super().open()

    def setUp(self):
        super().setUp()
        self.db.settings.set(MAX_OUTPUT, 1000)  # a section of them may be rewritten
        self.text = parts(8, 1900)

    def of(self, *numbers, plan=1):
        return [ask(plan=plan, section=f'Part {n}') for n in numbers]

    def sized(self, rounds, fits, tools=(PROJECT_PLANS,)):
        """The context the first `fits` requests of `rounds` fit and the next does not."""
        self.unknown()
        task = self.run_in(*rounds, END, tools=tools)
        self.results(task)
        return self.between([ours[loop.CONTEXT]['tokens'] for ours in self.ends(task['id'])], fits) + 900

    def plan_results(self, index=-1):
        return [message['content'] for message in self.calls[index]['messages'] if message['role'] == 'tool']

    def test_old_reads_go_together_before_a_summary_and_are_seen_no_more(self):
        rounds = self.of(1, 2, 3, 4, 5, 6)
        self.fresh(self.text)
        self.kept(self.sized(rounds, 6))
        change = write(plan=1, section='Part 1', content='## Part 1\n\nMine.\n')
        for again, taken in (([], False), (self.of(1), True)):
            self.fresh(self.text)
            task = self.run_in(*rounds, *again, change, END, tools=[PROJECT_PLANS])
            said = self.results(task)
            self.assertIn(f'{KEPT} 2' if taken else UNSEEN, said[-1])
            if again:  # its text, not the line that the agent has it
                self.assertIn('Some part 1 of a plan', said[6])
                self.assertNotIn(HAVE, said[6])
            self.assertEqual(self.summaries(task['id']), [])
            value = self.trims(task)[0]
            count = len(value['results'])
            self.assertGreater(count, 1)
            line, *others = [each['content'] for each in value['results']]
            self.assertTrue(line.startswith('[To make room, Tureen left out here what project_plans gave of plan 1, version 1: section "#part-1"'), line)
            self.assertIn('project_plans {"plan": 1, "section": "#part-1"}', line)
            self.assertEqual(set(others), {trimming.PLAN_LEFT})
            self.assertNotIn('handle', value['results'][0])
            self.assertEqual(value['results'][0]['read'], 'section "#part-1" of plan 1')
            self.assertEqual(self.plan_results()[:count], [line, *others])
            self.assertLess(value['tokens']['after'], value['tokens']['before'])
            made = self.engine.export_session({'contextId': task['contextId'], 'format': 'markdown'})['artifactId']
            self.assertIn('Old tool results trimmed to make room: section "#part-1" of plan 1, section "#part-2" of plan 1', read_whole(self.engine, made)[0].decode())

    def test_what_the_least_is_and_who_can_read_them_again(self):
        for text, count, trimmed in ((parts(8, 1900), 6, True), (parts(14, 300), 14, False)):
            with self.subTest(trimmed=trimmed):
                rounds = self.of(*range(1, count + 1))
                self.fresh(text)
                self.kept(self.sized(rounds, count))
                self.fresh(text)
                task = self.run_in(*rounds, *([] if trimmed else [summary()]), END, tools=[PROJECT_PLANS])
                self.results(task)
                self.assertEqual((len(self.trims(task)), len(self.summaries(task['id']))), (1, 0) if trimmed else (0, 1))
        # At 32,768 the least is 1,024 tokens.
        for size, trimmed in ((5000, True), (3500, False)):
            with self.subTest(size=size):
                self.fresh(parts(40, size))
                found = []
                real = trimming.find

                def keep(*args, **more):
                    found.append(real(*args, **more))
                    return found[-1]
                self.kept(32768)
                with patch.object(trimming, 'find', keep):
                    task = self.run_in(*self.of(*range(1, 40)), *([] if trimmed else [summary()]), END, tools=[PROJECT_PLANS])
                self.assertEqual(bool(found[0]), trimmed)

    def test_the_least_at_a_context_of_4096(self):
        self.kept(4096)
        real = trimming.find
        for size, least, trimmed in ((900, trimming.least_read, True), (500, trimming.least_read, False), (500, lambda _bytes: 1, True)):  # the last: nothing but the least kept them
            with self.subTest(size=size, trimmed=trimmed):
                self.fresh(parts(12, size))
                found = []

                def keep(*args, **more):
                    found.append((more['plans'].least, real(*args, **more)))
                    return found[-1][1]
                with patch.object(trimming, 'find', keep), patch.object(trimming, 'least_read', least):
                    self.run_in(*self.of(*range(1, 10)), summary(), END, tools=[PROJECT_PLANS])
                self.script.clear()
                self.assertEqual((found[0][0], bool(found[0][1])), (256 if size == 900 or not trimmed else 1, trimmed))

    def test_a_run_that_can_read_neither_again_trims_nothing(self):
        for tools, trimmed in (([PROJECT_PLANS], True), (['kit_read'], False)):
            with self.subTest(tools=tools):
                self.fresh(self.text)
                self.unknown()
                session = self.run_in(*self.of(1, 2, 3, 4, 5, 6), END, tools=[PROJECT_PLANS])['contextId']
                self.kept(5000)
                self.script += [answering(*each) for each in ([] if trimmed else [summary()]) + [END]]
                task = self.sent(send_params('Go on.', rec.target('a41d', 'small'), tools=tools, context_id=session))
                with contextlib.nullcontext() if trimmed else patch.object(trimming, 'find', side_effect=AssertionError('nothing is trimmed')):
                    task = self.reach(task['id'], *rec.TERMINAL)
                self.assertEqual(task['status']['state'], rec.COMPLETED)
                self.assertEqual((len(self.trims(task)), len(self.summaries(task['id']))), (1, 0) if trimmed else (0, 1))

    def test_a_result_with_a_handle_and_reads_of_a_plan_go_in_one_trimming(self):
        text, tools = parts(8, 4800), [PROJECT_PLANS, 'kit_big', READ_RESULT]
        rounds = [each for n in range(1, 6) for each in (big(f'k{n}'), *self.of(n))]
        self.fresh(text)
        self.kept(self.sized(rounds, 9, tools))
        self.fresh(text)
        task = self.run_in(*rounds, END, tools=tools)
        self.results(task)
        results = self.trims(task)[0]['results']
        self.assertEqual([each['name'] for each in results[:4]], ['kit_big', PROJECT_PLANS] * 2)
        self.assertEqual([('handle' in each, 'read' in each) for each in results[:4]], [(True, False), (False, True)] * 2)
        self.assertIn('read_result', results[0]['content'])
        self.assertIn('section "#part-1" and section "#part-2"', results[1]['content'])
        self.assertEqual(results[3]['content'], trimming.PLAN_LEFT)
        self.assertEqual(self.plan_results()[:len(results)], [each['content'] for each in results])

    def test_two_plans_and_two_versions_have_a_line_each(self):
        self.fresh(self.text)
        self.plan(self.project, 'Two', self.text, [])
        rounds = [*self.of(1), *self.of(1, plan=2), *self.of(2), self.after(self.put(self.text.replace('part 3 of', 'part three of')), self.of(3)[0]), *self.of(4, 5, 6, 7)]
        self.unknown()
        task = self.run_in(*rounds, END, tools=[PROJECT_PLANS])
        limit = self.between([ours[loop.CONTEXT]['tokens'] for ours in self.ends(task['id'])], 8) + 900
        self.fresh(self.text)
        self.plan(self.project, 'Two', self.text, [])
        self.kept(limit)
        task = self.run_in(*rounds, END, tools=[PROJECT_PLANS])
        self.results(task)
        lines = [each['content'] for each in self.trims(task)[0]['results'] if each['content'] != trimming.PLAN_LEFT]
        self.assertEqual([line[line.index('of plan'):line.index(':')] for line in lines], ['of plan 1, version 1', 'of plan 2, version 1', 'of plan 1, version 2'], lines)

    def test_a_result_with_no_words_of_how_it_was_read_and_a_writing_tool_s_are_left(self):
        plans = trimming.PlansRead('p', 256)
        facts = {PLAN_GIVEN: {'plan': 'one', 'project': 'p', 'version': 1}, PLAN_READ: {'number': 1, 'what': 'it', 'call': {'plan': 1}}}
        ours = {'ending': ev.ENDED_OK, 'facts': facts}
        self.assertIsNotNone(trimming._read_of(ours, plans))
        for other in ({}, {**ours, 'ending': ev.ENDED_ERROR}, {**ours, 'facts': {PLAN_GIVEN: facts[PLAN_GIVEN]}}, {**ours, 'facts': {**facts, PLAN_GIVEN: {'plan': 'one', 'project': 'q'}}}):
            self.assertIsNone(trimming._read_of(other, plans), other)
        self.kept(32768)
        self.fresh()
        task = self.run_in(both(read()), see(), write(plan=1, old_text='Tables.', new_text='Views.'), END)
        kept = [((event.get('metadata') or {}).get(ev.TUREEN) or {}).get('facts') or {} for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT)]
        self.assertEqual([PLAN_READ in each for each in kept], [False, True, False])
        self.assertEqual(kept[1][PLAN_READ], {'number': 1, 'what': 'its sections and tasks', 'call': {'plan': 1}})

    def test_what_twenty_reads_leave_without_a_summary(self):
        text = parts(20, 5000)
        rounds = self.of(*range(1, 21))
        self.fresh(text)
        self.kept(self.sized(rounds, 20))
        for off in (False, True):
            self.fresh(text)
            with patch.object(trimming, 'find', return_value=[]) if off else contextlib.nullcontext():
                task = self.run_in(*rounds, *([summary()] if off else []), END, tools=[PROJECT_PLANS])
            self.assertEqual((len(self.trims(task)), len(self.summaries(task['id']))), (0, 1) if off else (1, 0))
            if not off:
                value = self.trims(task)[0]
        self.assertLess(value['tokens']['lines'] * 10, value['tokens']['results'])

    def test_a_table_of_the_limits_with_the_automatic_cap(self):
        self.db.settings.clear(MAX_OUTPUT)
        found = {}
        for length in (4096, 8192, 32768, 131072):
            self.kept(length)
            self.fresh()
            self.run_in(see(), END)
            found[length] = self.figures[-1]
        self.assertEqual(found, {4096: 768, 8192: 1536, 32768: 6144, 131072: 24576})


if __name__ == '__main__':
    unittest.main()
