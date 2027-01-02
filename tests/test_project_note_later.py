"""The note of a project's plan in the session's later runs and after a summary (step 25, WP-467: `agent.summary.project_notes`, `agent.project_note.beside`, `agent.loop.AgentKind._give_note`):
that it stays, and that a later run is given what its request has not; when the earlier ones are left out, and that this comes before a trimming, a summary and the run's end; the whole one
made anew after each kind of summary, and none for the model that writes it; what becomes of them as the session moves, changes its plan or the plan is deleted, also while a run
works; a run that was dropped and a read that was trimmed; the same requests after a restart; and what a program an agent started reads of it.
Scripted models only. No host and no display."""
import json
import re
import unittest
from unittest.mock import patch

import test_engine
from src.agent import loop
from src.agent import plan as plans
from src.agent import project_note
from src.engine import events as ev
from src.engine import plan_work
from src.engine import records as rec
from src.settings_registry import AUTOCOMPACT, MAX_OUTPUT, NEAR_FULL, SUMMARY_KEPT
from src.tools import project_plan_changes as changing
from src.tools.types import PROJECT_PLANS, READ_RESULT
from test_agent_summary import TOO_LONG, reading, summary
from test_chat_run import answering, broken, call, done, piece
from test_project_note_sent import BEGINS, ON, NoteCase, words
from test_project_plan_changes import END, ONCE, tasks, write
from test_trimming import Big, keys

SMALL = {'hostId': 'a41d', 'model': 'small'}
# A document that is not sent whole unasked, its sections told apart by a word of each.
LONG = (f'# Release\n\nWhat it is for.\n\n## Store\n\n{words(1500, "store")}\n### Migration\n\n{words(300, "column")}\n## Calls\n\n{words(900, "call")}\n'
        f'## Testing\n\n{words(900, "rule")}\n## Last\n\n{words(6000, "last")}')
MARKS = {name: f'Some {name} of a plan' for name in ('store', 'column', 'call', 'rule', 'last')}


class LaterCase(NoteCase):
    def setUp(self):
        super().setUp()
        self.long()

    def long(self, text=LONG, marked=('testing',), section='store'):
        self.fresh(text, ())
        self.db.project_tasks.change(self.one, [{'text': 'Keep the orders.', 'section': {'version': 1, 'name': section}}, {'text': 'Call it.', 'section': {'version': 1, 'name': 'calls'}},
                                                *({'text': f'Further {number}.'} for number in range(3, 13))])
        self.mark(*marked)

    def mark(self, *names):
        """These sections, and no others, are for every agent."""
        sections = self.db.project_tasks.reading(self.one).sections
        self.db.project_plans.change(self.one, mark=lambda _marks: [sections.keep(sections.named(name)) for name in names], unmark=self.db.project_plans.get(self.one)['marked'])

    def ran(self, context, *replies, **fields):
        return self.is_done(self.run_on(context, *(replies or (END,)), **fields))

    def left(self, task):
        return [event['value'] for event in self.stored_of(task['id'], ev.CUSTOM) if event['name'] == ev.PROJECT_NOTES_LEFT]

    def trims(self, task):
        return [event['value'] for event in self.stored_of(task['id'], ev.CUSTOM) if event['name'] == ev.TRIMMED]

    def text(self, index=-1):
        """All a request says, in one."""
        return '\n\n'.join(str(message['content']) for message in self.calls[index]['messages'])

    def counts(self, index=-1):
        """How often each section's text is in a request."""
        said = self.text(index)
        return {name: said.count(mark) for name, mark in MARKS.items()}

    def assertOnce(self, *names, index=-1):
        """The text of these sections is in a request once, in all it holds, and that of no other."""
        lines = {name: LONG.count(mark) for name, mark in MARKS.items()}
        self.assertEqual(self.counts(index), {name: lines[name] if name in names else 0 for name in MARKS})

    def assertHolds(self, *notes, index=-1):
        """The notes in a request are these, in their order."""
        said = self.text(index)
        self.assertEqual(said.count(BEGINS), len(notes))
        places = [said.index(note['content']) for note in notes]
        self.assertEqual(places, sorted(places))

    def pausing(self, name):
        """The run is asked to pause as soon as this step of the loop is through."""
        real, done_once = getattr(loop.AgentKind, name), []

        def then(kind, context, *args, **fields):
            made = real(kind, context, *args, **fields)
            if not done_once:
                done_once.append(name)
                self.engine.pause({'taskId': context.task_id})
            return made
        return patch.object(loop.AgentKind, name, then)

    def compact(self, context):
        self.calls.clear()
        self.script.append(answering(*summary()))
        task = self.engine.compact(context, SMALL, share=0)['task']
        return self.is_done(self.reach(task['id'], *rec.TERMINAL))


class RowTests(LaterCase):
    """What a second run is given, by what is different."""

    def second(self, change=None, purpose='task', number=1, works=None, **fields):
        """(The first run's note, the second's), with `change` made between them."""
        context = self.on(purpose, number if purpose != 'plan' else None)
        first = self.noted(self.ran(context))
        if change is not None:
            change()
        if works is not None:
            self.works(context, **works)
        second = self.noted(self.ran(context, prompt='Go on.', **fields))
        self.assertHolds(first, second)
        self.assertEqual((first['whole'], first['restsOn']), (True, {'notes': [], 'reads': []}))
        return first, second

    def replaced(self, **words_of):
        text = LONG
        for name, new in words_of.items():
            text = text.replace(f'Some {name} of', f'Some {new} of')
        return lambda: self.put_text(self.one, text)

    def test_nothing_changed(self):
        first, second = self.second()
        self.assertEqual((second['whole'], second['short'], second['sections'], second['restsOn']['reads'], len(second['restsOn']['notes'])), (False, False, [], [], 1))
        self.assertIn('Version 1 of the document, of which you were given parts above, still holds.\nIts section is "Release > Store", which you were given above.', second['content'])
        self.assertOnce('store', 'column', 'rule')
        self.assertEqual((first['taskSection'], len(first['taskSection'])), (second['taskSection'], 64))

    def test_one_section_changed_and_most_of_them(self):
        _first, second = self.second(self.replaced(column='pillar'))
        self.assertEqual((second['whole'], second['sections'], second['version']), (False, ['Migration'], 2))
        self.assertIn('Changed since: "Migration".', second['content'])
        self.assertOnce('store', 'column', 'rule')  # the older text of it stands in the first note
        self.assertIn('Some pillar of a plan', self.text())
        self.long()
        _first, second = self.second(self.replaced(store='shop', column='pillar'))
        self.assertEqual((second['whole'], second['sections'], second['restsOn']['notes']), (True, ['Store', 'Testing'], []))
        self.assertIn('Changed since: "Store" and "Migration".', second['content'])

    def test_one_taken_out(self):
        _first, second = self.second(lambda: self.put_text(self.one, LONG.replace(f'### Migration\n\n{words(300, "column")}\n', '')))
        self.assertEqual((second['whole'], second['sections']), (False, []))
        self.assertIn('Taken out: "Migration".', second['content'])

    def test_another_task_and_another_purpose(self):
        _first, second = self.second(works={'purpose': 'task', 'task': 2})
        self.assertEqual((second['whole'], second['sections'], second['task']), (False, ['Calls'], 2))
        self.assertIn('Call it.', second['content'])
        self.assertOnce('store', 'column', 'call', 'rule')
        self.long()
        _first, second = self.second(lambda: self.change(self.one, 1, status='done', result='Did it.'), works={'purpose': 'review', 'task': 1})
        self.assertEqual((second['whole'], second['sections'], second['purpose']), (False, [], 'review'))
        self.assertTrue(project_note.REVIEW_WORDS in second['content'] and 'Did it.' in second['content'])
        self.assertOnce('store', 'column', 'rule')

    def test_another_choice_of_what_is_sent(self):
        self.put_text(self.one, LONG.replace(words(6000, 'last'), 'Little.\n'))
        _first, second = self.second(works={'purpose': 'task', 'task': 1, 'sent': 'whole'})
        self.assertEqual((second['whole'], second['sections'], second['sent'], second['sentAs']), (False, ['Calls', 'Last'], 'whole', 'whole'))
        self.assertOnce('store', 'column', 'call', 'rule')

    def test_a_section_marked_since_and_one_that_is_no_more(self):
        _first, second = self.second(lambda: self.mark('testing', 'calls'))
        self.assertEqual((second['whole'], second['sections']), (False, ['Calls']))
        self.assertIn('"Testing" is above. "Calls" is in this note.', second['content'])
        self.assertOnce('store', 'column', 'call', 'rule')
        self.long()
        _first, second = self.second(lambda: self.mark())
        self.assertEqual(second['sections'], [])
        self.assertNotIn('for every agent', second['content'])

    def test_a_larger_model_a_smaller_one_and_back(self):
        self.db.settings.set(AUTOCOMPACT, True)
        context = self.on('task', 1)
        found = []
        for length in (8192, 131072, 8192, 131072):
            self.kept(length)
            task = self.ran(context)
            found.append((self.noted(task), self.left(task)))
            self.assertEqual((len(self.calls), self.summaries(task['id'])), (1, []))
            self.assertEqual('Before you begin' in found[-1][0]['content'], length == 8192)
        (one, _), (two, left), (three, gone), (four, _last) = found
        self.assertEqual((one['named'], two['named'], left), (['Testing'], [], []))
        self.assertEqual((two['whole'], two['sections'], one['sections']), (False, ['Testing'], ['Store']))
        self.assertEqual((three['whole'], three['named'], len(gone)), (True, ['Testing'], 1))
        self.assertEqual((four['whole'], four['sections'], len(four['restsOn']['notes'])), (False, ['Testing'], 1))
        self.assertHolds(three, four)
        self.assertOnce('store', 'column', 'rule')

    def test_what_an_earlier_note_gave_is_changed_without_a_read_and_what_it_named_is_not(self):
        self.db.settings.set('approval.project_plans', 'never')
        context = self.on('task', 1)
        self.ran(context)
        task = self.ran(context, write(plan=1, section='Migration', content='### Migration\n\nMine.\n'), write(plan=1, section='Calls', content='## Calls\n\nMine.\n'), END)
        mine, other = [event['content'] for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT)]
        self.assertEqual(self.noted(task)['sections'], [])
        self.assertFalse(mine.startswith(changing.NOTHING), mine)
        self.assertTrue(other.startswith(changing.NOTHING), other)
        # What the agent wrote itself stands in the next run, and is not given again.
        third = self.ran(context)
        self.assertEqual(self.noted(third)['sections'], [])
        self.assertIn('"Release > Store", which you were given above.', self.noted(third)['content'])
        self.assertEqual(len(self.noted(third)['restsOn']['reads']), 1)
        self.assertNotIn('Mine.', self.text())  # in the call alone
        self.assertEqual(json.dumps(self.calls[-1]['messages']).count('Mine.'), 2)


class BoundTests(LaterCase):
    """When the earlier notes are left out, and that it comes first."""

    def open(self):
        self.kit['kit_big'] = Big()
        return super().open()

    def test_ten_runs_in_a_row_at_a_context_of_4096(self):
        """With little kept for the reply the notes are in full, and with what is kept unasked in short. The runs have the tools of a project's
        plans alone: their definitions take a third of the context."""
        self.db.settings.set(AUTOCOMPACT, True)
        self.kept(4096)
        for name, output in (('Release', 20), ('\U0001f426\U0001f980 ' * 12, 20), ('Release', None), ('\U0001f426\U0001f980 ' * 12, None)):
            with self.subTest(name=name, output=output):
                self.db.settings.clear(MAX_OUTPUT) if output is None else self.db.settings.set(MAX_OUTPUT, output)
                self.long(LONG, marked=())
                self.db.project_plans.change(self.one, name=name)
                context, values, left = self.on(), [], []
                for number in range(1, 11):
                    task = self.ran(context, prompt=f'Do {number}.', tools=[PROJECT_PLANS])
                    values.append(self.noted(task))
                    left += self.left(task)
                    self.assertEqual((len(self.calls), self.summaries(task['id']), self.trims(task)), (1, [], []))
                    there = values[-self.text().count(BEGINS):]
                    self.assertHolds(*there)
                    self.assertLessEqual(sum(value['tokens'] for value in there), 2 * 512)
                    self.assertEqual((values[-1]['room']['own'], values[-1]['short']), (512, output is None))
                    if output is not None:
                        self.assertIn(f'{number - 1} of 12 tasks are done', values[-1]['content'])
                    self.change(self.one, number, status='done')
                if output is not None:  # some runs go by what stands, and not each one leaves it out
                    self.assertTrue(1 < len(left) < 9, len(left))
                    self.assertEqual({value['whole'] for value in values}, {True, False})

    def test_a_session_that_goes_to_a_small_model_pays_for_no_summary_for_its_notes(self):
        self.db.settings.set(AUTOCOMPACT, True)
        self.put_text(self.one, LONG.replace(words(6000, 'last'), words(20000, 'last')))
        context = self.on(sent='whole')
        big = [self.ran(context), self.ran(context)]
        first, second = (self.noted(task) for task in big)
        self.assertGreater(first['tokens'] + second['tokens'], 6000)
        self.kept(8192)
        task = self.ran(context)
        event, = self.left(task)
        self.assertEqual((self.summaries(task['id']), self.trims(task), len(self.calls)), ([], [], 1))
        self.assertEqual({key: event[key] for key in ('planId', 'projectId', 'notes')}, {'planId': self.one, 'projectId': self.project, 'notes': [each['id'] for each in big]})
        self.assertAlmostEqual(event['tokens'], first['tokens'] + second['tokens'], delta=3)
        self.assertNotIn('text', event)
        third = self.noted(task)
        self.assertEqual((third['whole'], third['short'], third['room']['notes'], third['restsOn']), (True, False, 0, {'notes': [], 'reads': []}))
        self.assertHolds(third)
        self.kept(131072)
        since = [third]
        for _number in range(2):  # with a large one again they are not sent either
            later = self.ran(context)
            since.append(self.noted(later))
            self.assertEqual(self.left(later), [])
            self.assertHolds(*since)

    def older(self, length=131072, **fields):
        """A session with a note behind it at this context, and that."""
        self.kept(length)
        context = self.on('task', 1)
        return context, self.noted(self.ran(context, **fields))

    def test_each_of_the_reasons(self):
        """Over the context; near it, at which a compact would be made; over twice the note's own share; and a note that would be in short beside them."""
        self.db.settings.set(AUTOCOMPACT, True)
        self.db.settings.set(MAX_OUTPUT, 200)
        context, first = self.older()
        probe = self.noted(self.ran(context))['room']
        alone = probe['used'] - probe['notes']  # a request with no note, but for one message and one answer
        for length, over, near in ((alone + first['tokens'], True, True), ((alone + first['tokens'] + 200) * 100 // 85, False, True)):
            with self.subTest(length=length):
                context, first = self.older()
                self.kept(length)
                real, seen = loop.AgentKind._leave_notes, []

                def leaves(kind, run, stretch, request, real=real, seen=seen):
                    seen.append((request.size.over, request.size.near))
                    return real(kind, run, stretch, request)
                with patch.object(loop.AgentKind, '_leave_notes', leaves):
                    task = self.ran(context)
                self.assertEqual((seen, len(self.left(task)), self.summaries(task['id'])), ([(over, near)], 1, []))
                self.assertHolds(self.noted(task))

    def test_past_twice_the_note_s_own_share(self):
        self.db.settings.set('agent.max_result_tokens', 1200)
        context, first = self.older()
        self.assertEqual((first['room']['own'], first['short']), (1200, False))
        values = [first]
        for _number in range(6):
            task = self.ran(context)
            values.append(self.noted(task))
            if self.left(task):
                break
        gone, = self.left(task)
        self.assertEqual((len(gone['notes']), values[-1]['whole'], values[-1]['short']), (len(values) - 1, True, False))
        self.assertLessEqual(sum(value['tokens'] for value in values[:-1]), 2400)
        self.assertGreater(sum(value['tokens'] for value in values[:-1]) + values[-2]['tokens'], 2400)
        self.assertHolds(values[-1])

    def crowded(self, *replies, beside, tools=ON):
        """A session whose next note is in full with its first note gone, and in short beside it: so many tokens of the mark are left beside the two parts of its conversation."""
        self.db.settings.set(MAX_OUTPUT, 200)
        self.kept(131072)
        context = self.on('task', 1)
        self.ran(context, *replies, END, tools=tools)
        room = self.noted(self.ran(context, tools=tools))['room']
        self.kept((room['used'] + 200 + beside) * 100 // 80)
        return context

    def test_a_note_that_would_be_in_short_beside_them_comes_before_a_trimming_a_summary_and_the_end(self):
        self.db.settings.set('agent.max_result_tokens', 1500)
        tools = (*ON, 'kit_big', READ_RESULT)
        for automatic in (True, False):
            with self.subTest(automatic=automatic):
                self.db.settings.set(AUTOCOMPACT, automatic)
                context = self.crowded(*keys(3), reading(1, size=3000), beside=1700, tools=tools)
                task = self.ran(context, tools=tools)
                self.assertEqual((len(self.calls), self.trims(task), self.summaries(task['id']), len(self.left(task))), (1, [], [], 1))
                value = self.noted(task)
                self.assertEqual((value['whole'], value['short'], value['room']['notes']), (True, False, 0))
                self.assertHolds(value)
        # With no room at all beside them, the run does not end for that.
        self.db.settings.set(NEAR_FULL, 95)
        context = self.on('task', 1)
        self.ran(context)
        second = self.noted(self.ran(context))
        used = second['room']['used'] + second['tokens']
        self.kept(used + 200 + 256 + 90)
        task = self.ran(context)
        self.assertEqual((len(self.calls), len(self.left(task)), self.noted(task)['whole']), (1, 1, True))


class SummarisedCase(LaterCase):
    def three_runs(self, purpose='task', number=1):
        """Three runs on a plan that does not change; the session, and what a request of it holds without notes."""
        self.db.settings.set(MAX_OUTPUT, 200)
        self.kept(131072)
        context, values = self.on(purpose, number), []
        for index in range(1, 4):
            values.append(self.noted(self.ran(context, reading(index, size=4000), END, prompt=f'Do {index}.')))
        self.assertHolds(*values)
        self.assertEqual([value['whole'] for value in values], [True, False, False])
        room = values[-1]['room']
        return context, room['used'] - room['notes'], values

    def full_in_the_middle(self, context, used, *first, prompt='Go on.', unasked=0, **fields):
        """A run whose request after three long replies would not fit, whatever notes it has, so that its work is summarised, and then an answer; its task."""
        self.db.settings.set(SUMMARY_KEPT, 10)
        self.kept(used + 200 + 14300)
        task = self.ran(context, *first, *(reading(number, size=20000) for number in range(5, 8)), summary(), END, prompt=prompt, **fields)
        self.assertEqual((len(self.script), len(self.summaries(task['id']))), (unasked, 1))
        return task


class SummaryTests(SummarisedCase):
    """After each kind of summary: one whole note, no text of an older one, and none for the model that wrote it."""

    def assertWhole(self, value, index=-1, prompt='Go on.'):
        """The one note in a request is this whole one, after the run's message; its document's text is there once."""
        self.assertHolds(value, index=index)
        self.assertEqual((value['whole'], value['restsOn'], value['room']['notes']), (True, {'notes': [], 'reads': []}, 0))
        self.assertTrue(any(message['content'].endswith(f'{prompt}\n\n{value["content"]}') for message in self.calls[index]['messages'] if message['role'] == 'user'))
        if value['short']:  # a part of its section
            self.assertFalse([name for name, count in self.counts(index).items() if count > LONG.count(MARKS[name])])
        else:
            self.assertOnce('store', 'column', 'rule', index=index)

    def writers(self):
        """The requests that asked for a summary, none of which has a word of a note."""
        found = [asked for asked in self.calls if not asked.get('tools')]
        for asked in found:
            said = json.dumps(asked['messages'])
            self.assertFalse([part for part in (BEGINS, project_note.HOLDS, project_note.HOLDS_LATER, *MARKS.values()) if part in said])
        return found

    def test_by_hand_between_two_runs(self):
        context, _used, _values = self.three_runs()
        made = self.compact(context)
        self.assertEqual((len(self.writers()), self.notes(made), self.left(made)), (1, [], []))
        task = self.ran(context, reading(4), END, prompt='Go on.')
        self.assertEqual((self.summaries(task['id']), self.left(task), len(self.calls)), ([], [], 2))
        for index in (0, 1):
            self.assertWhole(self.noted(task), index)
        self.assertIn(project_note.HOLDS, self.noted(task)['content'])
        later = self.ran(context, prompt='And on.')  # from here it goes as before
        self.assertHolds(self.noted(task), self.noted(later))
        self.assertFalse(self.noted(later)['whole'])

    def test_what_changed_since_is_named_from_the_log(self):
        context, _used, _values = self.three_runs()
        self.compact(context)
        self.put_text(self.one, LONG.replace('Some column of', 'Some pillar of'))
        value = self.noted(self.ran(context))
        self.assertTrue(value['whole'])
        self.assertIn('Version 2 of the document is newer than version 1, of which you were told before. Changed since: "Migration".', value['content'])

    def test_by_itself_before_the_first_request(self):
        context, used, values = self.three_runs()
        self.db.settings.set(AUTOCOMPACT, True)
        self.kept((used + 200) * 100 // 85)
        task = self.ran(context, summary(), END, prompt='Go on.')
        self.assertEqual((len(self.writers()), len(self.calls), len(self.left(task)), len(self.summaries(task['id']))), (1, 2, 1, 1))
        self.assertWhole(self.noted(task))
        self.assertNotIn(values[0]['content'], self.text())

    def test_in_the_middle_of_a_run(self):
        context, used, values = self.three_runs()
        task = self.full_in_the_middle(context, used)
        later, anew = self.notes(task)
        at, = [index for index, asked in enumerate(self.calls) if not asked.get('tools')]
        self.assertEqual((len(self.writers()), at), (1, len(self.calls) - 2))
        for index in range(at):
            self.assertHolds(*values, later, index=index)
        self.assertEqual((later['whole'], later['version']), (False, 1))
        self.assertWhole(anew)
        self.assertIn(project_note.HOLDS_AGAIN, anew['content'])
        self.assertNotIn(later['content'], self.text())
        self.assertGreater(anew['room']['message'], 0)
        self.assertLess(anew['room']['message'], 60)
        self.assertEqual(anew['room']['used'], sum(anew['room'][key] for key in ('instructions', 'tools', 'conversation', 'notes', 'message', 'ownPlan')))

    def test_after_a_host_refused_a_request(self):
        """Its context is smaller than Tureen knows: the note is made for no more than the summary was."""
        for known in (False, True):
            with self.subTest(known=known):
                self.long()
                context, _used, values = self.three_runs()
                if not known:
                    self.unknown()
                task = self.ran(context, reading(5, size=9000), broken(message=TOO_LONG), summary(), END, prompt='Go on.')
                later, anew = self.notes(task)
                self.assertEqual((len(self.writers()), self.summaries(task['id'])[0]['reason']), (1, 'refused'))
                self.assertHolds(*values, later, index=1)
                self.assertHolds(anew)
                self.assertEqual((anew['whole'], anew['room']['of']), (True, loop.WITHIN))
                before = self.summaries(task['id'])[0]['tokens']['before']
                self.assertLess(anew['room']['context'], before)
                self.assertGreater(anew['room']['context'], before * 3 // 4)
                sent = self.ends(task['id'])[-1][loop.CONTEXT]['tokens']
                self.assertLess(sent + anew['room']['output'], anew['room']['context'])

    def test_a_task_that_is_done_by_then_is_not_ordered_again(self):
        self.db.settings.set('approval.project_plans', 'never')
        context, used, _values = self.three_runs()
        task = self.full_in_the_middle(context, used, tasks({'task': 1, 'status': 'done', 'result': 'Did it.'}))
        later, anew = self.notes(task)
        self.assertIn(project_note.TASK_WORDS, later['content'])
        self.assertNotIn(project_note.TASK_WORDS, anew['content'])
        self.assertIn('This run has marked task 1 done. What is left to do is what the message asks for. Take no other task.', anew['content'])

    def test_a_task_in_the_message_is_there_after_it_too(self):
        context, used, _values = self.three_runs()
        prompt = 'Do task 1: Keep the orders.'
        task = self.full_in_the_middle(context, used, prompt=prompt)
        later, anew = self.notes(task)
        for value in (later, anew):
            self.assertIn('\n\nTask 1 is the one in the message.\n\n', value['content'])
        self.assertWhole(anew, prompt=prompt)

    def test_a_done_task_of_the_session_is_said_again(self):
        context, used, _values = self.three_runs()
        self.change(self.one, 1, status='done')
        later, anew = self.notes(self.full_in_the_middle(context, used))
        for value in (later, anew):
            self.assertEqual((value['purpose'], value['doneTask']), ('plan', 1))
            self.assertIn('Task 1, which this session worked on, is marked done.', value['content'])
        context, used, _values = self.three_runs('task', 2)
        self.change(self.one, 2, status='done')

        def reopens(_kwargs):
            self.change(self.one, 2, status='pending')
            return iter(reading(4))
        later, anew = self.notes(self.full_in_the_middle(context, used, reopens))
        self.assertEqual((later['doneTask'], 'doneTask' in anew), (2, False))

    def test_the_sentence_of_a_run_that_is_told_of_no_plan_stays_over_one(self):
        context, used, _values = self.three_runs()
        self.change(self.one, 1, status='done')
        task = self.full_in_the_middle(context, used - 600, tools=('kit_read',))
        said, = self.notes(task)
        self.assertEqual((said['doneAlone'], len(self.summaries(task['id']))), (1, 1))
        for asked in self.calls:
            self.assertEqual((json.dumps(asked['messages']).count(said['content']), BEGINS in json.dumps(asked['messages'])), (int(bool(asked.get('tools'))), False))
        self.ran(context, tools=('kit_read',), prompt='And on.')
        self.assertEqual(self.text().count(said['content']), 1)  # its own, and not the one before

    def test_a_run_that_began_with_none_is_given_none_later(self):
        """As one an older build began, which goes on with this one."""
        context, _used, _values = self.three_runs()
        self.db.settings.set('approval.write', 'always')
        with patch.object(loop.AgentKind, '_note_due', lambda _kind, _context: None):
            task = self.run_on(context, [piece(calls=[call('kit_write', key='k', lines=['x'])]), done()], prompt='Go on.')
        self.assertIn(task['status']['state'], rec.WAITING)
        self.script.append(answering(*END))
        task = self.is_done(self.respond(task['id'], ONCE))
        self.assertEqual((self.notes(task), len(self.calls), BEGINS in json.dumps([asked['messages'] for asked in self.calls])), ([], 2, False))

    def test_with_no_room_for_it_the_run_ends_in_words_of_its_own(self):
        context, used, _values = self.three_runs()
        make = project_note.make

        def made(given, room, measure):
            return project_note.Note(None, 321, True) if given.again else make(given, room, measure)
        with patch.object(project_note, 'make', made):
            task = self.full_in_the_middle(context, used, unasked=1)
        self.assertEqual((len(self.notes(task)), self.calls[-1].get('tools')), (1, None))
        said = self.ours(self.closing(task['id']))['note'].split('\n')
        self.assertEqual(said[0], 'The run ended after its earlier work was compacted: the model’s context has no room for what the agent has to be told of the project’s plan.')
        self.assertIn('Needed for the project’s plan: at least 321.', said[1])
        self.script.clear()


class BecomesTests(LaterCase):
    """What becomes of the notes as the session, its plan or the switch changes."""

    def setUp(self):
        super().setUp()
        self.context_id = self.on('task', 1)
        self.values = [self.noted(self.ran(self.context_id)) for _number in range(2)]

    def delete(self):
        """The plan's row goes. `ProjectPlanDatabase.delete` refuses it while a run that works on it is not finished, as the run here is."""
        with self.db.project_plans._get_conn() as conn:
            conn.execute('DELETE FROM project_plans WHERE id=?', (self.one,))
            conn.commit()

    def next(self, *held, **fields):
        """A further run, in whose request these notes stand, and its own where it has one; that."""
        value = self.noted(self.ran(self.context_id, **fields))
        self.assertHolds(*held, *([value] if value is not None else []))
        return value

    def test_moved_and_back(self):
        other = self.engine.put_project({'name': 'Other'})['project']['id']
        self.engine.update_session({'contextId': self.context_id, 'projectId': other})
        self.assertIsNone(self.next())
        mine = self.project
        self.engine.update_session({'contextId': self.context_id, 'projectId': mine})
        self.assertIsNone(self.next())  # it works on no plan until one is chosen
        self.works(self.context_id, 'task', 1)
        self.assertFalse(self.next(*self.values)['whole'])

    def test_another_plan_none_and_back(self):
        two = self.plan(self.project, 'Two', '# Two\n\nOther text.\n', ['Other'])
        self.works(self.context_id, plan=two)
        value = self.next()
        self.assertEqual((value['planId'], value['whole']), (two, True))
        self.engine.update_session({'contextId': self.context_id, 'planId': None})
        self.assertIsNone(self.next())
        self.works(self.context_id, 'task', 1)
        self.assertFalse(self.next(*self.values)['whole'])

    def test_finished_and_deleted(self):
        self.engine.put_project_plan({'id': self.one, 'finished': True})
        self.engine.update_session({'contextId': self.context_id, 'planWork': None})
        value = self.next(*self.values)
        self.assertIn('which is marked finished', value['content'])
        self.db.project_plans.delete(self.one)
        self.assertIsNone(self.next())

    def test_the_switch_off_and_on(self):
        self.assertIsNone(self.next(tools=('kit_read',)))
        self.assertFalse(self.next(*self.values)['whole'])

    def test_a_new_store_s_reading_gives_the_same(self):
        self.restart()
        self.assertFalse(self.next(*self.values)['whole'])

    def test_a_plan_that_goes_as_the_note_is_to_be_made(self):
        """The request that was built has the earlier notes, and is built again without them."""
        real = loop.AgentKind._noted_plan

        def gone(kind, context, stretch):
            self.delete()
            return real(kind, context, stretch)
        with patch.object(loop.AgentKind, '_noted_plan', gone):
            self.assertIsNone(self.next())
        self.assertEqual(len(self.calls), 1)

    def while_it_works(self, change, *after):
        def changes(_kwargs):
            change()
            return iter(reading(2, size=9000))
        return self.ran(self.context_id, changes, *after, END)

    def test_deleted_or_moved_while_a_run_works(self):
        other = self.engine.put_project({'name': 'Other'})['project']['id']
        for change in (lambda: self.engine.update_session({'contextId': self.context_id, 'projectId': other}), self.delete):
            self.works(self.context_id, 'task', 1)
            task = self.while_it_works(change, reading(3))
            value = self.noted(task)
            self.values.append(value)
            self.assertEqual(len(self.calls), 3)
            for index in range(3):
                self.assertHolds(*self.values, index=index)
            self.assertIsNone(self.next())

    def test_deleted_while_a_run_works_that_is_then_summarised(self):
        """Nothing is left to make a note from: the run goes on, and the store is asked once."""
        room = self.values[-1]['room']
        self.db.settings.set(MAX_OUTPUT, 200)
        self.kept(room['used'] + self.values[-1]['tokens'] + 200 + 5000)
        real, asked = loop.AgentKind._noted_plan, []

        def noted(kind, context, stretch):
            asked.append(1)
            return real(kind, context, stretch)
        with patch.object(loop.AgentKind, '_noted_plan', noted):
            task = self.while_it_works(self.delete, reading(3, size=14000), summary(), reading(4), reading(5))
        self.assertEqual((len(self.summaries(task['id'])), len(self.notes(task)), len(asked)), (1, 1, 2))
        self.assertHolds(index=-1)
        self.assertNotIn(BEGINS, self.text(-3))

    def test_moved_while_a_run_works_that_is_then_summarised(self):
        """It goes on with what it began with."""
        other = self.engine.put_project({'name': 'Other'})['project']['id']
        room = self.values[-1]['room']
        self.db.settings.set(MAX_OUTPUT, 200)
        self.kept(room['used'] + self.values[-1]['tokens'] + 200 + 5000)
        task = self.while_it_works(lambda: self.engine.update_session({'contextId': self.context_id, 'projectId': other}), reading(3, size=14000), summary())
        later, anew = self.notes(task)
        self.assertEqual((len(self.summaries(task['id'])), later['whole'], anew['whole'], anew['planId']), (1, False, True, self.one))
        self.assertHolds(anew)


class StopTests(SummarisedCase):
    """A run that is stopped between what it writes of its notes goes on as if it had not been, over a restart too: every request is built from the log."""

    def resumed(self, task, restarts):
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        if restarts:
            self.restart()
        item, = self.closing(task['id'])['outcome']['interrupts']
        self.assertEqual(item['reason'], ev.PAUSED)
        self.engine.send(test_engine.answer(task['id'], [ev.resume_entry(item['id'])], int(task['generation'])))
        return self.is_done(self.reach(task['id'], *rec.TERMINAL))

    def said(self, index=-1):
        """All a request says, without what a call's cursor has of its plan's id, which each session here has of its own."""
        return re.sub(r'(?<=\.\d\.)[a-z2-7]{4}(?="\})', '', self.text(index))

    def compacting(self):
        """A session whose next run leaves its notes out, is summarised, and is then given a whole note."""
        self.db.settings.set(AUTOCOMPACT, False)
        self.long()
        context, used, _values = self.three_runs()
        self.db.settings.set(AUTOCOMPACT, True)
        self.kept((used + 200) * 100 // 85)
        return context

    def test_before_the_first_request(self):
        whole = self.ran(self.compacting(), summary(), END, prompt='Go on.')
        said = [self.said(index) for index in range(2)]
        self.assertEqual((len(self.calls), len(self.left(whole))), (2, 1))
        for name, asked in (('_leave_notes', 0), ('_summarise', 1), ('_give_note', 1)):
            for restarts in (False, True):
                with self.subTest(name=name, restarts=restarts):
                    context = self.compacting()
                    with self.pausing(name):
                        task = self.run_on(context, summary(), END, prompt='Go on.')
                    self.assertEqual((len(self.calls), len(self.left(task)), len(self.summaries(task['id'])), len(self.notes(task))), (asked, 1, asked, int(name == '_give_note')))
                    task = self.resumed(task, restarts)
                    self.assertEqual((len(self.left(task)), len(self.summaries(task['id'])), len(self.notes(task))), (1, 1, 1))
                    self.assertEqual([self.said(index) for index in range(len(self.calls))], said)

    def test_between_a_summary_in_the_middle_and_the_note_after_it(self):
        context, used, _values = self.three_runs()
        self.full_in_the_middle(context, used)
        said = self.said()
        self.long()
        context, used, _values = self.three_runs()
        self.kept(used + 200 + 14300)
        with self.pausing('_full'):
            task = self.run_on(context, *(reading(number, size=20000) for number in range(5, 8)), summary(), END, prompt='Go on.')
        self.assertEqual((len(self.summaries(task['id'])), len(self.notes(task))), (1, 1))
        task = self.resumed(task, True)
        self.assertEqual((len(self.notes(task)), self.said()), (2, said))

    def test_between_a_summary_for_a_refusal_and_the_note_after_it(self):
        found = []
        for name in (None, '_refused'):
            self.long()
            context, _used, _values = self.three_runs()
            self.unknown()
            replies = reading(5, size=9000), broken(message=TOO_LONG), summary(), END
            if name is None:
                task = self.ran(context, *replies, prompt='Go on.')
            else:
                with self.pausing(name):
                    task = self.run_on(context, *replies, prompt='Go on.')
                self.assertEqual(len(self.notes(task)), 1)
                task = self.resumed(task, True)
            found.append((self.notes(task)[1]['room'], self.said()))
        self.assertEqual(found[0], found[1])
        self.assertEqual(found[0][0]['of'], loop.WITHIN)


class RestsTests(LaterCase):
    """What a later note goes by is in its request."""

    def open(self):
        self.kit['kit_big'] = Big()
        return super().open()

    def reads(self, name):
        return [piece(calls=[call(PROJECT_PLANS, plan=1, section=name)]), done()]

    def call_of(self, task, number=0):
        return [event['toolCallId'] for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT)][number]

    def test_notes_and_reads_by_their_ids(self):
        context = self.on('task', 1)
        first = self.ran(context, self.reads('Calls'), END)
        self.works(context, 'task', 2)
        second = self.ran(context)
        value = self.noted(second)
        self.assertEqual((value['whole'], value['sections']), (False, []))
        self.assertEqual(value['restsOn'], {'notes': [first['id']], 'reads': [self.call_of(first)]})
        self.assertIn('Its section is "Release > Calls", which you were given above.', value['content'])
        self.assertOnce('store', 'column', 'call', 'rule')
        self.works(context, 'task', 1)
        third = self.noted(self.ran(context))  # of the notes only that which has the text
        self.assertEqual(third['restsOn'], {'notes': [first['id']], 'reads': []})

    def test_a_read_that_is_trimmed_has_its_section_in_the_next_run(self):
        text = LONG.replace(words(900, 'call'), words(9000, 'call'))
        self.put_text(self.one, text)
        self.db.settings.set(MAX_OUTPUT, 200)
        context = self.on('task', 1)
        first = self.ran(context, self.reads('Calls'), END)
        self.works(context, 'task', 2)
        room = self.noted(self.ran(context))['room']
        self.kept(room['used'] + room['output'] + 4500)
        task = self.ran(context, reading(1, size=8000), reading(2, size=12000), reading(3), END)
        trimmed, = self.trims(task)
        self.assertIn(self.call_of(first), [each['callId'] for each in trimmed['results']])
        value = self.noted(task)  # the one note, as it was
        self.assertEqual((value['restsOn']['reads'], value['sections'], self.summaries(task['id'])), ([self.call_of(first)], [], []))
        self.assertEqual((self.text(0).count(MARKS['call']), self.text().count(MARKS['call'])), (text.count(MARKS['call']), 0))
        self.kept(131072)
        value = self.noted(self.ran(context))
        self.assertEqual(('Calls' in value['sections'], value['restsOn']['reads']), (True, []))
        self.assertEqual(self.text().count(MARKS['call']), text.count(MARKS['call']))

    def test_nothing_rests_on_the_note_of_a_run_that_was_dropped(self):
        """It was stopped after its note was made and before its host was asked: neither its message nor its note is sent."""
        context = self.on('task', 1)
        first = self.ran(context)
        self.works(context, 'task', 2)
        with self.pausing('_give_note'):
            task = self.run_on(context, prompt='Dropped.')
        gone = self.noted(task)
        self.assertEqual((task['status']['state'], self.calls, gone['sections']), (rec.INPUT_REQUIRED, [], ['Calls']))
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], *rec.TERMINAL)
        value = self.noted(self.ran(context))
        self.assertEqual((value['sections'], value['restsOn']), (['Calls'], {'notes': [first['id']], 'reads': []}))
        self.assertNotIn('Dropped.', self.text())
        self.assertHolds(self.noted(first), value)
        self.assertOnce('store', 'column', 'call', 'rule')

    def test_the_bytes_before_a_later_run_s_message_are_those_of_the_run_before(self):
        context, before = self.on('task', 1), None
        for number in range(3):
            self.ran(context, reading(number), END, prompt=f'Do {number}.')
            one, two = (asked['messages'] for asked in self.calls)
            self.assertEqual(two[:len(one)], one)
            if before is not None:
                self.assertEqual(one[:len(before)], before)
            before = two

    def test_what_a_program_an_agent_started_is_given_of_what_was_left_out(self):
        self.kept(4096)
        context = self.on('task', 1)
        self.ran(context)
        task = self.ran(context)
        value, = self.left(task)
        for key in ('value', 'ours'):
            told = plan_work.untold({'events': [{'type': ev.CUSTOM, 'name': ev.PROJECT_NOTES_LEFT, key: value}]})['events'][0][key]
            self.assertEqual(told, {'tokens': value['tokens']})
        details = plan_work.untold_details(self.db.runs.context_details(context))
        found = [event['ours'] for event in details['events'] if event.get('name') == ev.PROJECT_NOTES_LEFT]
        self.assertEqual(found, [{'tokens': value['tokens']}])
        self.assertNotIn(self.one, json.dumps(details))


class MadeOfTests(SummarisedCase):
    """A plan that was made of the session's own (WP-470, **Make Project Plan**): its agent is told so, once."""

    def made(self, document='# Mine\n\n## Store\n\nTables.\n', steps=({'step': 'Look', 'status': 'pending'},), name='<b>Mine & yours'):
        """A session in the project whose agent wrote a plan, which is then made the project's: (the session, the plan)."""
        context = self.on()
        self.engine.update_session({'contextId': context, 'planId': None})
        task = self.ran(context, *([[piece(calls=[call(plans.NAME, plan=list(steps))]), done()], END] if steps else [END]), tools=(*ON, plans.NAME))
        if document is not None:
            self.db.runs.write_plan_document(context, task['id'], lambda _newest: document)
        return context, self.engine.copy_session_plan({'contextId': context, 'name': name})['plan']['id']

    def says(self, context, **fields):
        """Whether the note of the session's next run says it."""
        value = self.noted(self.ran(context, **fields))
        self.assertEqual(value['content'].count(project_note.BEGAN_HERE), value['content'].split('\n')[0].count(project_note.BEGAN_HERE))
        return project_note.BEGAN_HERE in value['content']

    def test_its_next_run_is_told_so_and_none_after_it_nor_another_session(self):
        context, plan = self.made()
        other = self.on()
        self.works(other, plan=plan)
        self.assertEqual([self.says(other), self.says(context), self.says(context)], [False, True, False])
        self.assertIn('"<b>Mine & yours". It began as this session\'s own plan, which stays as it was. Neither follows the other\'s later changes. Version 1 of its document, the newest, was copied '
                      "from a session's plan;", self.text())  # the first run's, which stands in the third's request
        # Made once more: another plan, which its agent is told the same of.
        self.engine.copy_session_plan({'contextId': context, 'name': 'Again'})
        self.assertEqual([self.says(context), self.says(context)], [True, False])
        self.works(context, plan=self.one)
        self.assertFalse(self.says(context))

    def test_of_a_document_alone_and_of_steps_alone(self):
        for given in ({'steps': ()}, {'document': None}, {'document': None, 'steps': ({'step': 'Look', 'status': 'in_progress'},)}):
            with self.subTest(given=given):
                context, plan = self.made(**given)
                self.assertEqual([self.says(context), self.says(context)], [True, False])
                self.engine.delete_project_plan({'id': plan})

    def test_where_the_first_version_is_no_longer_kept_nothing_is_said(self):
        context, plan = self.made(steps=())
        with self.db._get_conn() as conn:
            conn.execute("UPDATE project_plan_versions SET version=2, author='agent' WHERE plan_id=?", (plan,))
            conn.commit()
        self.assertFalse(self.says(context))

    def test_the_note_made_anew_in_the_run_s_middle_does_not_say_it_again(self):
        self.db.settings.set(MAX_OUTPUT, 200)
        context, other = self.made()[0], self.made(name='Other')[0]
        task = self.full_in_the_middle(context, self.noted(self.ran(other))['room']['used'])
        first, anew = self.notes(task)
        self.assertEqual([project_note.BEGAN_HERE in each['content'] for each in (first, anew)], [True, False])
        self.assertIn(project_note.HOLDS_AGAIN, anew['content'])


if __name__ == '__main__':
    unittest.main()
