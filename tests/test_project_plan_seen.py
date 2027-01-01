"""What an agent has seen of its project's plans, and the changes made from something older that are refused (step 25, WP-466: `tools.plan_looks`, `tools.project_plan_changes.Sight`): each
row of what counts as seen and of the agent's own changes, for a document and for a task; the calls of one reply, which never help each other; a section that changed before its
task was marked done; what a summary took in or a trimming left out; and an answer that comes after the plan changed, after a restart too. Scripted models only. No host and no display."""
import itertools
import json
import threading
import unittest
from unittest.mock import patch

import test_engine
import test_project_plan_changes as base
from src import project_task_store
from src.agent import loop
from src.agent.request import send_params
from src.engine import events as ev
from src.engine import records as rec
from src.engine.errors import ProjectTaskChangedError
from src.plan_sections import Sections
from src.settings_policy import PROJECT_PLANS_ASKING
from src.tools import project_plan_changes as changing
from src.tools import project_plans as reading
from src.tools.executor import NO_RISK
from src.tools.plan_looks import ALL, NONE, PART, PlanLooks, place
from src.tools.plan_sight import VERSIONS_LOOKED
from src.tools.types import PLAN_GIVEN, PROJECT_PLANS, UPDATE_PROJECT_TASKS, WRITE_PROJECT_PLAN
from test_agent_subagents import spawn, wait
from test_agent_summary import SummaryCase, summary
from test_agent_summary import reading as long_read
from test_chat_run import answering, call, done, piece
from test_project_plan_changes import BIDI, END, NO, ONCE, TEXT, see, tasks, write
from test_project_plans_tool import calls_in, read, written
from test_tool_policy import ALWAYS, NEVER

STORE = '## Store\n\nTables.\n\n### Tests\n\nOf the store.\n'
MINE = '## Store\n\nMine.\n'
WHOLE = 'you have not been given all of its newest version'
UNSEEN = 'as it is now'
CHANGED = 'after you were last given it'


def ask(**arguments):
    return [piece(calls=[read(**arguments)]), done()]


def both(*calls):
    return [piece(calls=list(calls)), done()]


class SeenCase(base.Case):
    def setUp(self):
        super().setUp()
        self.db.settings.set(PROJECT_PLANS_ASKING, NEVER)
        self.numbers = itertools.count()

    def fresh(self, text=TEXT, names=('First', 'Second')):
        """The project with one plan, number 1 of a project of its own; its id."""
        self.project = self.engine.put_project({'name': f'P{next(self.numbers)}'})['project']['id']
        self.one = self.plan(self.project, 'One', text, list(names))
        return self.one

    def of(self, number):
        return next(each for each in sum(self.db.project_tasks.both(self.one), []) if each['number'] == number)

    def last(self, *replies, **fields):
        """What the last call that changes something was answered, nobody having been asked."""
        return self.finished(self.go_on(*replies, END, **fields))[-1]

    def refusal(self, *replies, **fields):
        before = self.text_of(self.one), [(each['number'], each['revision'], each['state']) for each in self.db.project_tasks.tasks(self.one)]
        said = self.last(*replies, **fields)
        self.assertTrue(said.startswith(changing.NOTHING), said)
        self.assertEqual((self.text_of(self.one), [(each['number'], each['revision'], each['state']) for each in self.db.project_tasks.tasks(self.one)]), before)
        return said

    def put(self, text):
        return lambda: self.put_text(self.one, text)

    def set(self, number, **fields):
        return lambda: self.change(self.one, number, **fields)


class LookTests(unittest.TestCase):
    """`PlanLooks` alone."""

    def test_the_words_for_how_much_are_the_store_s(self):
        self.assertEqual((ALL, PART, NONE), (project_task_store.ALL, project_task_store.PART, project_task_store.NONE))

    def test_pieces_add_up_within_a_version_and_blank_lines_between_them_count_for_nothing(self):
        text = 'one\n\ntwo\n\nthree\n'

        def part(*spans, start=0, end=len(text), version=1):
            return PlanLooks([{'plan': 'p', 'version': 1, 'document': {'from': a, 'to': b, 'of': len(text)}} for a, b in spans]).part('p', version, text, start, end)
        self.assertEqual([part(), part((3, 5)), part((0, 3)), part((0, 3), (5, 8)), part((10, 16), (0, 3), (5, 8)), part((0, 16)), part((0, 16), version=2)],
                         [NONE, NONE, PART, PART, ALL, ALL, NONE])
        self.assertEqual([part((0, 6), start=5, end=8), part((0, 5), start=5, end=8), part((4, 9), start=5, end=8)], [PART, NONE, ALL])

    def test_the_place_of_a_change(self):
        for old, new, at in (('abcd', 'abXd', (2, 1, 1)), ('', 'ab', (0, 0, 2)), ('aa', 'aaa', (2, 0, 1)), ('ab', '', (0, 2, 0)), ('ab', 'ab', (2, 0, 0)), ('xay', 'xaay', (2, 0, 1))):
            made = place(old, new)
            self.assertEqual(tuple(made.values()), at, (old, new))
            self.assertEqual(old[:made['at']] + new[made['at']:made['at'] + made['now']] + old[made['at'] + made['was']:], new)

    def test_what_was_seen_is_carried_over_the_agent_s_own_change(self):
        old, new = '0123456', '01abcd'

        def spans(*seen):
            gave = [{'plan': 'p', 'version': 1, 'document': {'from': a, 'to': b, 'of': 7}} for a, b in seen]
            looks = PlanLooks([*gave, {'plan': 'p', 'version': 2, 'wrote': {'form': 'passage', 'before': 1, 'place': place(old, new)}}])
            self.assertNotIn(1, looks.versions('p'))  # the version before it is looked at no more
            return looks._found[0].get('p', {}).get(2, [])
        self.assertEqual(place(old, new), {'at': 2, 'was': 5, 'now': 4})
        self.assertEqual(spans(), [])
        self.assertEqual(spans((0, 7)), [(0, 6)])  # with what stood there, so with what stands there now
        self.assertEqual(spans((0, 4)), [(0, 2)])
        self.assertEqual(spans((3, 5)), [])

    def test_a_task_in_pages_and_one_changed_without_its_words(self):
        def looks(*tasks):
            return PlanLooks([{'plan': 'p', 'tasks': [{'number': 1, 'revision': 1, 'state': 1, 'whole': False, **each}]} for each in tasks])
        first, second = {'words': {'from': 0, 'to': 300, 'of': 500}}, {'words': {'from': 300, 'to': 500, 'of': 500}}
        self.assertFalse(looks({}).words('p', 1, 1))
        self.assertFalse(looks(first).words('p', 1, 1))
        self.assertTrue(looks(second, first).words('p', 1, 1))
        self.assertFalse(looks(first, {**second, 'revision': 2}).words('p', 1, 2))
        self.assertTrue(looks({'whole': True}, {'revision': 2, 'state': 3, 'as': 1}).words('p', 1, 2))
        self.assertFalse(looks({'revision': 2, 'state': 3, 'as': 1}).words('p', 1, 2))
        self.assertEqual((looks({}, {'state': 3}, {'state': 2}).state('p', 1), looks().state('p', 1)), (3, None))


class DocumentTests(SeenCase):
    def test_the_words_of_each_refusal(self):
        self.fresh()
        self.assertEqual(self.refusal(write(plan=1, content='# A\n')),
                         'Nothing was changed: content alone replaces the whole document of plan 1, and you have not been given all of its newest version, 1. Read it with project_plans '
                         '{"plan": 1, "whole": true} and send the document again in a later reply, or change one section or one passage of it.')
        self.assertEqual(self.refusal(write(plan=1, section='Store', content=MINE)),
                         'Nothing was changed: you have not been given all of section "Release > Store" as it is in version 1, the newest. Read it with project_plans '
                         '{"plan": 1, "section": "#store"}, with each smaller section in it, and send the section again in a later reply; or change one passage of it.')
        self.assertIn('all of section "#" as it is', self.refusal(write(plan=1, section='#', content='# R\n\nWhy.')))
        self.assertIn('section "Release > Calls"', self.refusal(write(plan=1, section='Calls', content='')))  # nor is it taken out

    def test_each_way_a_document_is_seen(self):
        whole, store, calls = write(plan=1, content='# A\n'), write(plan=1, section='Store', content=MINE), write(plan=1, section='Calls', content='## Calls\n\nMine.\n')
        opening = write(plan=1, section='#', content='# Release\n\nMine.')
        rows = [('the plan with its short document', [see()], (whole, store, calls, opening), ()),
                ('the whole', [ask(plan=1, whole=True)], (whole, store, calls, opening), ()),
                ('a section with those in it', [ask(plan=1, section='Store')], (store,), (whole, calls, opening)),
                ('the opening', [ask(plan=1, section='#')], (opening,), (whole, store, calls)),
                ('every piece', [ask(plan=1, section=each) for each in ('Calls', '#', 'Store')], (whole, store, calls, opening), ()),
                ('the lines that hold words', [ask(plan=1, find='Tables')], (), (whole, store, calls, opening)),
                ('the list of plans', [ask()], (), (whole, store, calls, opening)),
                ('a task', [ask(plan=1, task=1)], (), (whole, store, calls, opening))]
        for name, looks, taken, refused in rows:
            for number, change in enumerate((*taken, *refused)):
                with self.subTest(name, change=number):
                    self.fresh()
                    if number < len(taken):
                        self.assertIn('kept as version 2', self.last(*looks, change))
                    else:
                        self.refusal(*looks, change)

    def test_a_new_section_a_passage_and_a_document_that_is_not_there_need_nothing(self):
        for change in (write(plan=1, after='Store', content='## Order\n\nFirst.'), write(plan=1, old_text='Tables.', new_text='Views.')):
            self.fresh()
            self.assertIn('kept as version 2', self.last(change))
        self.fresh(None)
        self.assertIn('kept as version 1', self.last(write(plan=1, content='# A\n')))
        self.assertIn('is not in the newest version', self.last(see(), write(plan=1, old_text='Tables.', new_text='x')))

    def test_pages_add_up_and_the_first_alone_does_not(self):
        text = '# Long\n\n' + ''.join(f'## Part {n}\n\n' + f'Words of part {n}.\n' * 60 + '\n' for n in range(12))

        def on(kwargs):
            """The next page, by the call the last one wrote out; after the last the change, and then the end."""
            said = next(message['content'] for message in reversed(kwargs['messages']) if message['role'] == 'tool')
            given = written(said)
            return iter(ask(**given[-1]) if given else END if 'kept as version 2' in said else whole)
        self.db.settings.set('agent.max_result_tokens', 2000)
        first, whole = ask(plan=1, whole=True), write(plan=1, content='# A\n')
        self.fresh(text)
        self.refusal(first, whole)
        self.assertIn('kept as version 2', self.last(first, write(plan=1, section='Part 0', content='## Part 0\n\nMine.')))
        self.fresh(text)
        self.refusal(first, write(plan=1, section='Part 11', content='## Part 11\n\nMine.'))
        said, = self.finished(self.go_on(first, *[on] * 14))
        self.assertIn('kept as version 2', said)
        self.assertLessEqual(len(self.script), 11)  # there were more pages than one
        self.script.clear()

    def test_another_s_version_leaves_what_it_did_not_change(self):
        now = TEXT.replace('Tables.', 'Views.')
        for change, taken in ((write(plan=1, section='Calls', content='## Calls\n\nMine.'), True), (write(plan=1, section='Store', content=MINE), False),
                              (write(plan=1, content='# A\n'), False), (write(plan=1, section='Store > Tests', content='### Tests\n\nMine.'), True)):
            self.fresh()
            said = self.last(see(), self.after(self.put(now), ask()), change)
            (self.assertIn if taken else self.assertNotIn)('kept as version 3', said)
            self.assertIn('Views.', self.text_of(self.one))
        # An older version that reads as the newest does is a look at it, and the newest read by its number too.
        self.fresh()
        self.put_text(self.one, now)
        self.put_text(self.one, TEXT)
        self.assertIn('kept as version 4', self.last(ask(plan=1, version=1, whole=True), write(plan=1, content='# A\n')))
        self.fresh()
        self.put_text(self.one, now)
        self.refusal(ask(plan=1, version=1, whole=True), write(plan=1, content='# A\n'))

    def test_the_agent_s_own_changes_of_a_document(self):
        whole, store = write(plan=1, content='# A\n\n## B\n\nb\n'), write(plan=1, section='Store', content=MINE)
        passage, after = write(plan=1, old_text='What it is for.', new_text='Why.'), write(plan=1, after='Store', content='## Order\n\nFirst.')
        calls = write(plan=1, section='Calls', content='')
        rows = [('all it wrote', [see(), whole, write(plan=1, section='B', content='## B\n\nc')], True), ('and again whole', [see(), whole, write(plan=1, content='# C\n')], True),
                ('a section it wrote', [ask(plan=1, section='Store'), store, write(plan=1, section='Store', content='## Store\n\nAgain.')], True),
                ('which is not the document', [ask(plan=1, section='Store'), store, whole], False), ('nor another section', [ask(plan=1, section='Store'), store, calls], False),
                ('a new section', [after, write(plan=1, section='Order', content='## Order\n\nLast.')], True), ('and no other', [after, store], False),
                ('a passage in what it had not read', [passage, whole], False), ('nor the piece around it', [passage, write(plan=1, section='#', content='# R')], False),
                ('a passage in what it had', [see(), passage, whole], True), ('a section, then a passage, then the rest', [see(), store, passage, after, calls, whole], True)]
        for name, replies, taken in rows:
            with self.subTest(name):
                self.fresh()
                (self.assertIn if taken else self.assertNotIn)('is kept as version', self.last(*replies))

    GOALS = '## Goals\n\nWhy.\n\n## Steps\n\nDo it.\n\n## Risks\n\nFire.\n'

    def test_a_section_written_under_a_higher_heading_is_no_look_at_those_it_takes_in(self):
        firsts = (([], write(plan=1, after='Goals', content='# Notes\n\nMine.'), 'Notes'), ([ask(plan=1, section='Goals')], write(plan=1, section='Goals', content='# Goals\n\nMine.'), 'Goals'))
        steps = {'text': 'First', 'section': {'version': 1, 'name': 'steps'}}
        for looks, first, name in firsts:
            for change in (write(plan=1, section='Steps', content=''), write(plan=1, section='Risks', content='## Risks\n\nNone.'), write(plan=1, section=name, content=f'# {name}\n\nNew.')):
                with self.subTest(name, change=change):
                    self.fresh(self.GOALS, (steps,))
                    said = self.finished(self.go_on(*looks, first, change, END))
                    self.assertIn('kept as version 2', said[0])
                    self.assertIn('you have not been given all of section', said[1])
                    self.assertTrue('Do it.' in self.text_of(self.one) and 'Fire.' in self.text_of(self.one))
            # The new one is changed by a passage, or once the smaller sections in it were read.
            self.fresh(self.GOALS, (steps,))
            self.assertIn('kept as version 3', self.last(*looks, first, ask(plan=1, section='Steps'), ask(plan=1, section='Risks'), write(plan=1, section=name, content=f'# {name}\n\nNew.')))
            self.fresh(self.GOALS, (steps,))
            self.assertIn('marked done', self.last(*looks, ask(plan=1, task=1), first, tasks({'task': 1, 'status': 'done'})))
            self.assertEqual(self.of(1)['done']['had'], NONE)

    def test_the_opening_and_more_sections_than_one_that_it_wrote(self):
        for text, first, second in ((TEXT, '# Release\n\nMine.', '# Release\n\nAgain.'), ('Before.\n\n## Store\n\nTables.\n\n## Calls\n\nCalls.\n', 'Mine.', 'Again.')):
            self.fresh(text)
            self.assertIn('kept as version 3', self.last(ask(plan=1, section='#'), write(plan=1, section='#', content=first), write(plan=1, section='#', content=second)))
            self.assertIn('Tables.', self.text_of(self.one))
            self.assertIn(WHOLE, self.last(ask(plan=1, section='#'), write(plan=1, section='#', content=first), write(plan=1, content='# A\n')))
        self.fresh()
        two = write(plan=1, after='Store', content='## Order\n\nOne.\n\n## Last\n\nTwo.')
        self.assertIn('kept as version 3', self.last(two, write(plan=1, section='Last', content='')))
        self.assertIn('kept as version 2', self.last(write(new_plan='New', content='# N\n\n## A\n\na\n'), write(plan='New', content='# N\n\n## A\n\nb\n')))

    def test_a_section_s_own_text_with_the_list_of_those_in_it(self):
        self.db.settings.set('agent.max_result_tokens', 1000)
        text = '# R\n\n## Store\n\nTables.\n\n' + ''.join(f'### Part {n}\n\n' + f'Words of {n}.\n' * 200 + '\n' for n in (1, 2))
        change = write(plan=1, section='Store', content=MINE)
        store, one, two = (ask(plan=1, section=each) for each in ('Store', 'Part 1', 'Part 2'))
        self.fresh(text, ({'text': 'First', 'section': {'version': 1, 'name': 'store'}},))
        task = self.go_on(store, change, tasks({'task': 1, 'status': 'done'}), END)
        first = self.stored_of(task['id'], ev.TOOL_CALL_RESULT)[0]
        self.assertIn('The smaller sections in it', first['content'])
        self.assertNotIn('Words of 1.', first['content'])
        self.assertTrue(first['metadata'][ev.TUREEN]['facts'][PLAN_GIVEN]['sections'][0]['own'])
        self.assertIn('with each smaller section in it', self.said(task)[0])
        self.refusal(store, one, change)
        self.refusal(store, write(plan=1, section='Part 1', content='### Part 1\n\nx'))
        self.refusal(one, two, change)  # those in it, and not its own
        self.assertIn('kept as version 2', self.last(store, one, two, change))
        self.fresh(text, ({'text': 'First', 'section': {'version': 1, 'name': 'store'}},))
        self.last(store, ask(plan=1, task=1), tasks({'task': 1, 'status': 'done'}))
        self.assertEqual(self.of(1)['done']['had'], PART)

    def test_the_list_of_a_long_document_is_no_look_and_a_passage_after_which_all_is_read(self):
        self.db.settings.set('agent.max_result_tokens', 1000)
        whole = write(plan=1, content='# A\n')
        self.fresh('# R\n\n' + ''.join(f'## Part {n}\n\n' + f'Words of {n}.\n' * 60 + '\n' for n in range(8)))
        task = self.go_on(see(), whole, write(plan=1, section='Part 1', content='## Part 1\n\nx'), END)
        self.assertIn('Its sections', self.stored_of(task['id'], ev.TOOL_CALL_RESULT)[0]['content'])
        self.assertTrue(all(each.startswith(changing.NOTHING) for each in self.said(task)), self.said(task))
        self.db.settings.clear('agent.max_result_tokens')
        self.fresh()
        said = self.finished(self.go_on(write(plan=1, old_text='Tables.', new_text='Views.'), whole, ask(plan=1, whole=True), whole, END))
        self.assertIn('kept as version 2', said[0])
        self.assertIn(WHOLE + ', 2.', said[1])
        self.assertIn('kept as version 3', said[2])

    def test_two_sessions(self):
        self.fresh()
        context = [self.go_on(see(), END)['contextId'] for _each in range(2)]

        def then(which, *replies):
            return self.last(*replies, context_id=context[which], project_id=None)
        # A section each, of one version: both are kept, and what the session read before is still in its request.
        self.assertIn('kept as version 2', then(0, write(plan=1, section='Store', content=MINE)))
        self.assertIn('kept as version 3', then(1, write(plan=1, section='Calls', content='## Calls\n\nBy two.\n')))
        self.assertIn('Mine.', self.text_of(self.one))
        self.assertIn('By two.', self.text_of(self.one))
        said = then(0, write(plan=1, content='# All\n'))
        self.assertIn(WHOLE + ', 3.', said)
        self.assertIn('kept as version 4', then(0, ask(**calls_in(said)[0]), write(plan=1, content='# All\n')))


class TaskTests(SeenCase):
    CHANGES = ({'status': 'done'}, {'text': 'Mine'}, {'after': 2}, {'out': True}, {'section': 'Store'})

    def test_the_words_of_the_refusal_and_that_it_is_a_look_for_the_next_reply(self):
        self.fresh(names=('First', {'text': f'Two <b>\nlines{BIDI}', 'section': {'version': 1, 'name': 'store'}}))
        change = tasks({'task': 2, 'status': 'done'})
        said = self.refusal(change)
        self.assertEqual(said, 'Nothing was changed: you have not been given task 2 as it is now. Do what is still missing by the words below, and then make the call again in your next '
                               f'reply.\n{reading.OUTSIDE}\nTask 2 is to do. Its section: project_plans {{"plan": 1, "section": "#store"}}:\n----- text of plan 1 -----\nTwo <b>\n'
                               'lines⟨U+202E⟩\n----- end of the text of plan 1 -----')
        self.assertIn('marked done', self.last(change, change))
        self.change(self.one, 1, status='done')
        self.assertIn('Task 1 is done, last marked by the user:', self.refusal(tasks({'task': 1, 'text': 'Mine'})))
        self.change(self.one, 1, out=True)
        said = self.refusal(tasks({'task': 1, 'out': False}, {'task': 2, 'text': 'Mine'}))
        self.assertIn('you have not been given tasks 1 and 2 as they are now.', said)
        self.assertIn('Task 1 was taken out of the plan:\n', said)

    def test_each_way_a_task_is_seen(self):
        long = 'word ' * 90 + 'end'
        rows = [('the plan with its tasks', [see()], True), ('the task', [ask(plan=1, task=1)], True), ('a refusal', [tasks({'task': 1, 'text': 'Mine'})], True),
                ('one task among several refused', [tasks({'task': 2, 'text': 'x'}, {'task': 1, 'text': 'x'})], True),
                ('taking it', [tasks({'task': 1, 'status': 'in progress'})], True), ('nothing', [], False), ('another task', [ask(plan=1, task=2)], False),
                ('a section', [ask(plan=1, section='Store')], False), ('the list of plans', [ask()], False)]
        for name, looks, taken in rows:
            for change in self.CHANGES:
                with self.subTest(name, change=change):
                    self.fresh()
                    (self.assertNotIn if taken else self.assertIn)('you have not been given', self.last(*looks, tasks({'task': 1, **change})))
        # A row of the list that cuts its words is no look at them; the task read whole is, and so is the refusal.
        self.db.settings.set('agent.max_result_tokens', 256)
        for looks, taken in (([see()], False), ([ask(plan=1, task=1)], True), ([tasks({'task': 1, 'text': 'x'})], True)):
            self.fresh(names=(long, *(f'{n} {long}'[:500] for n in range(20))))
            (self.assertNotIn if taken else self.assertIn)('you have not been given', self.last(*looks, tasks({'task': 1, 'out': True})))

    def test_a_task_reworded_by_the_person_or_another_agent_is_not_changed_by_its_old_words(self):
        other = self.go_on(END)

        def by_agent():
            self.db.project_tasks.change(self.one, [{'number': 1, 'revision': 1, 'text': 'Reworded'}], 'agent', other['contextId'], other['id'])
        for who in ('person', 'agent'):
            for change in self.CHANGES:
                with self.subTest(who, change=change):
                    self.fresh()
                    said = self.last(see(), self.after(self.set(1, text='Reworded') if who == 'person' else by_agent, ask()), tasks({'task': 1, **change}))
                    self.assertIn('you have not been given task 1 as it is now', said)
                    self.assertIn('\nReworded\n', said)
                    self.assertEqual((self.of(1)['text'], self.of(1)['revision'], self.of(1)['status'], self.of(1)['out_at']), ('Reworded', 2, 'pending', None))

    def test_a_refusal_is_no_longer_than_the_call_may_answer(self):
        names = [{'text': f'{n} '.ljust(500, 'é'), 'section': {'version': 1, 'name': 'store'}} for n in range(100)]
        for limit in (256, 2000):
            self.db.settings.set('agent.max_result_tokens', limit)
            self.fresh(names=names)
            said = self.refusal(tasks(*({'task': n, 'status': 'done'} for n in range(1, 101))))
            self.assertLessEqual(len(said.encode()), limit * 4)
            self.assertIn('There was no room for tasks' if limit > 256 else 'there is no room for the words in this answer', said)
            self.assertIn('project_plans {"plan": 1, "task": ', said)
            self.change(self.one, 1, section={'version': 1, 'name': 'calls'}, text='A')
            self.change(self.one, 2, text='B')
            again = self.after(self.put(TEXT.replace('Tables.', 'é' * 9000).replace('Calls of the engine.', 'New.')), tasks(*({'task': n, 'status': 'done'} for n in (1, 2))))
            said = self.last(ask(plan=1, section='Store'), ask(plan=1, section='Calls'), ask(plan=1, task=1), ask(plan=1, task=2), again)
            self.assertIn(CHANGED, said)
            self.assertLessEqual(len(said.encode()), limit * 4)

    def test_where_no_words_fit_it_is_told_to_read_first_and_gets_through(self):
        self.db.settings.set('agent.max_result_tokens', 256)
        change = tasks({'task': 1, 'status': 'done'})
        self.fresh(names=('é' * 500, 'x' * 500))
        said = self.refusal(change)
        self.assertEqual(said, 'Nothing was changed: you have not been given task 1 as it is now, and there is no room for the words in this answer. Read it first, to the last page, with '
                               'project_plans {"plan": 1, "task": 1}, and make the call again in a later reply.')
        self.assertIn('given tasks 1 and 2 as they are now, and there is no room for the words in this answer. Read each first, to the last page, with project_plans {"plan": 1, "task": 1}, and',
                      self.refusal(tasks({'task': 1, 'text': 'x'}, {'task': 2, 'text': 'y'})))

        def page(kwargs):
            """The task by the call the refusal wrote out, then each page by the last one's."""
            told = next(message['content'] for message in reversed(kwargs['messages']) if message['role'] == 'tool')
            given = written(told) or (calls_in(told) if told.startswith(changing.NOTHING) else [])
            return iter(ask(**given[-1]) if given else END if 'marked done' in told else change)
        said = self.finished(self.go_on(change, *[page] * 12))
        self.script.clear()
        self.assertEqual(len(said), 2, said)
        self.assertIn('marked done', said[1])

    def test_a_task_in_pages_read_with_the_tool(self):
        self.db.settings.set('agent.max_result_tokens', 256)
        change = tasks({'task': 1, 'out': True})
        self.fresh(names=('é' * 500, 'Second'))
        pages = []

        def page(kwargs):
            told = next(message['content'] for message in reversed(kwargs['messages']) if message['role'] == 'tool')
            pages.append(told)
            given = written(told)
            return iter(ask(**given[-1]) if given else END if 'taken out' in told else change)
        self.refusal(ask(plan=1, task=1), change)
        said = self.finished(self.go_on(ask(plan=1, task=1), *[page] * 12))
        self.script.clear()
        self.assertIn('taken out', said[0])
        self.assertGreater(len(pages), 2)  # more than one of the task, and what the change was answered

    def test_a_state_changed_since_the_request(self):
        rows = (({'status': 'to do'}, False), ({'status': 'done'}, False), ({'text': 'Mine'}, True), ({'after': 2}, True))
        for change, taken in rows:
            self.fresh()
            said = self.last(see(), self.after(self.set(1, status='in_progress'), ask()), tasks({'task': 1, **change}))
            if taken:
                self.assertNotIn('you have not been given', said)
            else:
                self.assertIn('Task 1 is in progress, last marked by the user:', said)
                self.assertEqual(self.of(1)['status'], 'in_progress')
        # To take one needs nothing, whatever changed; one that is done is not opened again unseen.
        self.fresh()
        self.assertIn('Task 1, which this run has now:', self.last(self.after(self.set(1, text='Reworded'), tasks({'task': 1, 'status': 'in progress'}))))
        self.fresh()
        self.assertIn('Task 1 is done, last marked by the user:', self.last(see(), self.after(self.set(1, status='done'), tasks({'task': 1, 'status': 'in progress'}))))
        self.assertEqual(self.of(1)['status'], 'done')

    def test_the_agent_s_own_changes_of_a_task(self):
        take, mark = tasks({'task': 1, 'status': 'in progress'}), tasks({'task': 1, 'status': 'done', 'result': 'So.'})
        reword, move = tasks({'task': 1, 'text': 'Mine'}), tasks({'task': 1, 'after': 2})
        section, out, back = (tasks({'task': 1, **each}) for each in ({'section': 'Store'}, {'out': True}, {'out': False}))
        for name, replies in (('taken', [take, mark]), ('reworded', [see(), reword, move, take, mark]), ('its section', [see(), section, reword]), ('out and back', [see(), out, back, reword]),
                              ('made by it', [tasks({'text': 'New'}), tasks({'task': 3, 'text': 'Newer'}), tasks({'task': 3, 'out': True})]), ('marked twice', [see(), tasks({'task': 1, 'status': 'done'}), reword])):
            with self.subTest(name):
                self.fresh()
                said = self.finished(self.go_on(*replies, END))
                self.assertFalse([each for each in said if each.startswith(changing.NOTHING)], said)

    def test_only_the_words_of_the_revision_before_make_those_of_its_own_change_seen(self):
        """A run that took a task is given it by the answer, so that one alone says `as` where the words were left out."""
        self.fresh()
        task = self.go_on(see(), tasks({'task': 1, 'section': 'Store'}), END)
        given = self.stored_of(task['id'], ev.TOOL_CALL_RESULT)[-1]['metadata'][ev.TUREEN]['facts'][PLAN_GIVEN]
        self.assertEqual(given['tasks'], [{'number': 1, 'revision': 2, 'state': self.of(1)['state'], 'whole': False, 'as': 1}])


class ReplyTests(SeenCase):
    def test_calls_of_one_reply_do_not_help_each_other(self):
        self.fresh()
        look, mark = read(plan=1), call(UPDATE_PROJECT_TASKS, plan=1, changes=[{'task': 1, 'status': 'done'}])
        take, whole = call(UPDATE_PROJECT_TASKS, plan=1, changes=[{'task': 1, 'status': 'in progress'}]), call(WRITE_PROJECT_PLAN, plan=1, content='# A\n')
        self.assertIn(UNSEEN, self.refusal(both(look, mark)))
        self.assertIn(WHOLE, self.refusal(both(look, whole)))
        said = self.finished(self.go_on(both(mark, mark), END))  # refused, and tried again beside it
        self.assertTrue(all(UNSEEN in each for each in said) and len(said) == 2, said)
        said = self.finished(self.go_on(both(take, mark), END))
        self.assertIn('marked in progress', said[0])
        self.assertIn(UNSEEN, said[1])
        self.assertEqual(self.of(1)['status'], 'in_progress')
        said = self.finished(self.go_on(both(take, look), both(mark, whole), END))
        self.assertIn('marked done', said[-2])
        self.assertIn('kept as version 2', said[-1])

    def test_what_an_earlier_call_of_the_reply_did_is_found_in_the_transaction(self):
        self.fresh()
        said = self.finished(self.go_on(see(), both(call(WRITE_PROJECT_PLAN, plan=1, old_text='Tables.', new_text='Views.'), call(WRITE_PROJECT_PLAN, plan=1, content='# A\n'),
                                                    call(UPDATE_PROJECT_TASKS, plan=1, changes=[{'task': 1, 'text': 'Mine'}]),
                                                    call(UPDATE_PROJECT_TASKS, plan=1, changes=[{'task': 1, 'out': True}])), END))
        self.assertEqual([each.startswith(changing.NOTHING) for each in said], [False, True, False, True], said)
        self.assertIn('\nMine\n', said[3])


class DoneTests(SeenCase):
    NOW = TEXT.replace('Tables.', 'Views.')

    def fresh(self, text=TEXT, names=({'text': 'First', 'section': {'version': 1, 'name': 'store'}}, 'Second')):
        return super().fresh(text, names)

    def had(self, number=1):
        return self.of(number)['done']['had']

    def test_a_section_that_changed_refuses_the_mark_once_and_keeps_no_result(self):
        self.fresh()
        mark = tasks({'task': 1, 'status': 'done', 'result': 'Did it.'})
        context = self.go_on(see(), tasks({'task': 1, 'status': 'in progress'}), self.after(self.put(self.NOW), mark), END)
        said = self.finished(context)[-1]
        self.assertEqual(said, 'Nothing was changed. The section of task 1 changed in version 2, after you were last given it. Check your work against it, and then mark the task again.\n'
                               f'Plan 1 "One", version 2, the newest, not approved, section "Release > Store".\n{reading.OUTSIDE}\n----- text of plan 1 -----\n'
                               f'{STORE.replace("Tables.", "Views.")}----- end of the text of plan 1 -----')
        self.assertEqual((self.of(1)['status'], self.of(1)['result']), ('in_progress', None))
        # The session's next message holds the task again, and its mark is taken by what the refusal gave; a second change refuses once more.
        context = context['contextId']
        again = tasks({'task': 1, 'status': 'in progress'})
        said = self.finished(self.go_on(again, self.after(self.put(self.NOW.replace('Views.', 'Rows.')), mark), mark, END, context_id=context, project_id=None))
        self.assertIn('changed in version 3, after', said[1])
        self.assertIn('marked done and given its result', said[2])
        self.assertEqual((self.had(), self.of(1)['done']['version'], self.of(1)['result']['text']), (ALL, 3, 'Did it.'))

    def test_what_is_kept_of_how_much_was_read(self):
        long = '# R\n\n## Store\n\n' + 'Tables and rows.\n' * 900 + '\n## Calls\n\nCalls.\n'
        self.db.settings.set('agent.max_result_tokens', 2000)
        mark = tasks({'task': 1, 'status': 'done'})
        first = ask(plan=1, section='Store')
        for replies, had in (([ask(plan=1, task=1)], NONE), ([ask(plan=1, task=1), first], PART), ([ask(plan=1, task=1), ask(plan=1, section='Calls')], NONE)):
            self.fresh(long)
            self.assertIn('marked done', self.last(*replies, mark))
            self.assertEqual(self.had(), had)
        # Changed since: the first page is given, and the next mark is taken by it.
        self.fresh(long)
        said = self.finished(self.go_on(ask(plan=1, task=1), first, self.after(self.put(long.replace('rows.', 'views.')), mark), mark, END))
        self.assertIn('changed in version 2', said[0])
        self.assertIn('For the next page: project_plans', said[0])
        self.assertLessEqual(len(said[0].encode()), 8000)
        self.assertIn('marked done', said[1])
        self.assertEqual(self.had(), PART)
        self.fresh()
        self.assertIn('marked done', self.last(see(), mark))
        self.assertEqual(self.had(), ALL)

    def test_no_section_given_another_that_changed_and_one_that_is_gone(self):
        mark = tasks({'task': 1, 'status': 'done'})
        for replies, text, had in (([ask(plan=1, task=1)], self.NOW, NONE), ([see()], TEXT.replace('Calls of the engine.', 'New.'), ALL),
                                   ([see()], TEXT.replace(STORE, ''), NONE), ([see()], TEXT.replace('What it is for.', 'Why.'), ALL)):
            self.fresh()
            self.assertIn('marked done', self.last(*replies, self.after(self.put(text), ask()), mark))
            self.assertEqual(self.had(), had)
        # A mark that is not of done, and a rewording, are no matter of the section.
        self.fresh()
        self.assertIn('marked in progress', self.last(see(), self.after(self.put(self.NOW), ask()), tasks({'task': 1, 'status': 'in progress', 'text': 'Mine'})))

    def test_the_section_before_and_after_it_is_read_again_and_one_its_agent_changed(self):
        mark = tasks({'task': 1, 'status': 'done'})
        changes = self.after(self.put(self.NOW), ask())
        self.fresh()
        self.assertIn(CHANGED, self.last(see(), changes, mark))
        self.fresh()
        self.assertIn('marked done', self.last(see(), changes, ask(plan=1, section='Store'), mark))
        for change in (write(plan=1, section='Store', content=MINE), write(plan=1, old_text='Tables.', new_text='Rows.')):
            self.fresh()
            self.assertIn('marked done', self.last(see(), change, mark))
            self.assertEqual(self.had(), ALL)

    def test_the_hash_of_the_section_is_kept_beside_the_mark(self):
        self.fresh()
        self.last(see(), tasks({'task': 1, 'status': 'done'}))
        with self.db._get_conn() as conn:
            row = conn.execute('SELECT done_version, done_section, done_had FROM project_tasks WHERE plan_id=? AND number=1', (self.one,)).fetchone()
        sections = Sections(TEXT)
        self.assertEqual(tuple(row), (1, sections.fingerprint(sections.named('store')), ALL))

    def test_the_version_that_changed_a_section_is_looked_for_in_a_few(self):
        mark = tasks({'task': 1, 'status': 'done'})
        for versions, words in ((VERSIONS_LOOKED, 'changed in version 2, after'), (VERSIONS_LOOKED + 1, 'changed in version 3 or one before it, after')):
            self.fresh()

            def change(count=versions):
                for n in range(count + 1):  # the first changes the section, the others another
                    self.put_text(self.one, self.NOW.replace('Calls of the engine.', f'New {n}.'))
            self.assertIn(words, self.last(see(), self.after(change, ask()), mark))

    def test_a_refusal_s_facts_are_bounded_with_many_sections(self):
        count, long = 70, 'heading ' * 25

        def text(word):
            return '# R\n\n' + ''.join(f'## {n} {long.strip()}\n\n{word} {n}.\n\n' for n in range(count))
        self.db.settings.set('agent.max_result_tokens', 60000)
        names = [{'text': f'T{n}', 'section': {'version': 1, 'name': section.name}} for n, section in enumerate(each for each in Sections(text('Old')).all if each.level == 2)]
        marks = [{'task': n + 1, 'status': 'done'} for n in range(count)]
        rewrite = call(WRITE_PROJECT_PLAN, plan=1, content=text('New'))
        for name, change in (('at the check', [ask(plan=1), self.after(lambda: self.put_text(self.one, text('New')), ask()), tasks(*marks)]),
                             ('in the transaction', [both(rewrite, call(UPDATE_PROJECT_TASKS, plan=1, changes=marks))])):
            with self.subTest(name):
                self.fresh(text('Old'), names)
                task = self.go_on(ask(plan=1), ask(plan=1, whole=True), *change, END)
                said = self.finished(task)[-1]
                self.assertTrue(said.startswith(changing.NOTHING + '. The section of task 1 changed in version 2, after'), said[:300])
                self.assertIn(changing.MORE_CHANGED, said)
                facts = self.stored_of(task['id'], ev.TOOL_CALL_RESULT)[-1]['metadata'][ev.TUREEN]['facts'][PLAN_GIVEN]
                given = len(facts['sections'])
                self.assertLessEqual(len(json.dumps(facts)), reading.FACTS_MOST)
                self.assertTrue(10 < given < count, given)
                # It is a look for the next reply: those it gave are marked, and the others given as they are.
                again = self.finished(self.go_on(tasks(*marks[:given]), tasks(*marks[given:]), tasks(*marks[given:]), *([tasks(*marks[given:])] * 2), END, context_id=task['contextId'], project_id=None))
                self.assertIn(f'{given} of {count} done', again[0])
                self.assertEqual(self.of(count)['status'], 'done')

    def test_several_tasks_of_sections_that_changed_are_said_once(self):
        def of(name):
            return {'version': 1, 'name': name}
        self.fresh(names=({'text': 'A', 'section': of('store')}, {'text': 'B', 'section': of('store')}, {'text': 'C', 'section': of('calls')}))
        marks = tasks(*({'task': n, 'status': 'done'} for n in (1, 2, 3)))
        said = self.finished(self.go_on(see(), self.after(self.put(self.NOW.replace('Calls of the engine.', 'New.')), marks), marks, END))
        self.assertTrue(said[0].startswith('Nothing was changed. The section of tasks 1 and 2 changed in version 2, after you were last given it. The section of task 3 changed in version 2, '
                                           'after you were last given it. Check your work against it, and then mark the tasks again.\n'), said[0])
        self.assertIn('3 of 3 done', said[1])


class LeftTests(SummaryCase, SeenCase):
    """What was given and is no longer in the request."""

    def start_in(self, *replies):
        self.script += [each if callable(each) else answering(*each) for each in replies]
        task = self.sent(send_params('Do it.', rec.target('a41d', 'small'), tools=[PROJECT_PLANS, 'kit_read'], project_id=self.project))
        return self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)

    def test_what_a_summary_took_in_is_seen_no_more_until_it_is_given_again(self):
        self.fresh()
        change = write(plan=1, content='# A\n')
        rounds = [see(), long_read(1), long_read(2), long_read(3)]
        self.unknown()
        task = self.start_in(*rounds, change, END)
        self.assertIn('kept as version 2', self.said(task)[-1])
        sizes = [ours[loop.CONTEXT]['tokens'] for ours in self.ends(task['id'])]
        for again, taken in (([], False), ([see()], True)):
            self.fresh()
            self.kept(self.between(sizes, 4))
            task = self.start_in(*rounds, summary(), *again, change, END)
            self.assertEqual(len(self.summaries(task['id'])), 1)
            (self.assertIn if taken else self.assertNotIn)('kept as version 2', self.said(task)[-1])

    def test_a_result_that_was_trimmed_is_no_look_and_one_given_after_it_is(self):
        real = loop.AgentKind._details

        def details(context, dropped, works=None):
            """As if the first result that gave something of a plan had been trimmed."""
            found, latest = real(context, dropped, works)
            first = next((each for each in found['events'] if ((each.get('ours') or {}).get('facts') or {}).get(PLAN_GIVEN)), None)
            if first is None:
                return found, latest
            event = {**first, 'type': ev.CUSTOM, 'name': ev.TRIMMED, 'sequence': first['sequence'], 'ours': {'results': [{'callId': first['call_id'], 'content': '[Left out.]'}]}}
            return dict(found, events=[*found['events'], event]), latest
        with patch.object(loop.AgentKind, '_details', staticmethod(details)):
            for looks, taken in (([see()], False), ([see(), see()], True)):
                self.fresh()
                said = self.last(*looks, write(plan=1, content='# A\n'))
                self.assertIn('[Left out.]', json.dumps(self.calls[-1]['messages']))
                (self.assertIn if taken else self.assertNotIn)('kept as version 2', said)

    def test_what_an_older_build_kept_raises_nothing(self):
        """The facts of the first two parts of WP-466, in the same log."""
        real = loop.AgentKind._details

        def details(context, dropped, works=None):
            found, latest = real(context, dropped, works)
            events = json.loads(json.dumps(found['events']))
            for event in events:
                facts = ((event.get('ours') or {}).get('facts') or {}).get(PLAN_GIVEN) or {}
                (facts.get('wrote') or {}).pop('place', None)
                for each in (*facts.get('sections', ()), *facts.get('tasks', ())):
                    each.pop('at', None)
                    each.pop('as', None)
            return dict(found, events=events), latest
        store = write(plan=1, section='Store', content=MINE)
        with patch.object(loop.AgentKind, '_details', staticmethod(details)):
            self.fresh()
            said = self.finished(self.go_on(tasks({'task': 1, 'status': 'in progress'}), ask(plan=1, section='Store'), self.after(self.set(1, text='Reworded'), store),
                                            tasks({'task': 1, 'out': True}), write(plan=1, old_text='Tables.', new_text='Views.'), store, see(), store, END))
            self.assertIn('as it is in version 1', said[1])
            self.assertIn('you have not been given task 1', said[2])
            self.assertIn('as it is in version 2', said[4])
            self.assertIn('kept as version 3', said[5])
        whole = {'plan': 'p', 'version': 1}
        looks = PlanLooks([{}, whole, {**whole, 'document': {}}, {**whole, 'sections': [{'from': 0, 'to': 9, 'of': 9}, {}]}, {**whole, 'wrote': {}},
                           {**whole, 'tasks': [{}, {'number': 1, 'revision': 1, 'state': 1}, {'number': 1, 'revision': 1, 'state': 1, 'words': {}}]}])
        self.assertEqual((looks.versions('p'), looks.words('p', 1, 1), looks.state('p', 1)), ([], False, 1))

    def test_a_request_that_gave_nothing_of_a_plan_is_not_looked_up(self):
        self.fresh()
        with patch.object(type(self.db.plan_work), 'behind', side_effect=AssertionError('read')):
            self.finished(self.go_on(both(call('kit_read', key='a')), END))

    def test_another_agent_s_reading_is_not_its_own(self):
        found = []
        real = loop.PlanLooks

        def keep(gave):
            found.append((threading.current_thread().name, list(gave)))
            return real(found[-1][1])
        self.fresh()
        self.child('Look.', answering(*see()), answering(piece('Read.'), done()))
        with patch.object(loop, 'PlanLooks', keep):
            task = self.go_on(ask(plan=1, section='Calls'), [piece(calls=[spawn('Look.', name='a')]), done()], [piece(calls=[wait('a', seconds=30)]), done()], write(plan=1, content='# A\n'), END,
                              tools=['spawn_agent', 'wait_agent', PROJECT_PLANS])
        said = [event['content'] for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT)]
        self.assertTrue(any(WHOLE in each for each in said), said)
        child = [gave for name, gave in found if name == 'TureenSubagent']
        self.assertEqual([['document' in look for look in gave] for gave in child], [[], [True]])  # not its parent's section
        self.assertEqual([len(gave) for name, gave in found if name != 'TureenSubagent'][:4], [0, 1, 1, 1])

    def test_that_its_task_is_done_said_as_a_run_begins_is_no_look_at_its_words(self):
        self.fresh()
        context = self.go_on(tasks({'text': 'Other'}), END)['contextId']
        self.engine.update_session({'contextId': context, 'planId': self.one, 'planWork': {'for': 'task', 'task': 1}})
        self.finished(self.go_on(END, context_id=context, project_id=None, tools=['kit_read']))  # told of no plan, so no note of this run has the words
        self.change(self.one, 1, status='done')
        said = self.last(tasks({'task': 1, 'text': 'Mine'}), context_id=context, project_id=None)
        self.assertIn('is marked done. This run works on the plan', json.dumps(self.calls[-1]['messages']))
        self.assertIn('you have not been given task 1 as it is now', said)

    def test_the_words_of_a_done_task_in_the_note_of_an_earlier_run_are_a_look_while_they_are_as_they_were(self):
        for reworded in (False, True):
            with self.subTest(reworded=reworded):
                self.fresh()
                context = self.go_on(tasks({'text': 'Other'}), END)['contextId']
                self.engine.update_session({'contextId': context, 'planId': self.one, 'planWork': {'for': 'task', 'task': 1}})
                self.finished(self.go_on(END, context_id=context, project_id=None))
                self.change(self.one, 1, status='done', **({'text': 'Not as it was'} if reworded else {}))
                self.engine.update_session({'contextId': context, 'planWork': None})
                said = self.last(tasks({'task': 1, 'text': 'Mine'}), context_id=context, project_id=None)
                self.assertEqual(json.dumps(self.calls[-1]['messages']).count('Task 1, which this run does'), 1)  # the note of the run before
                self.assertIn('you have not been given task 1 as it is now' if reworded else 'task 1 is reworded', said)


class AskedTests(SeenCase):
    def setUp(self):
        super().setUp()
        self.db.settings.set(PROJECT_PLANS_ASKING, ALWAYS)
        self.fresh()

    def test_nobody_is_asked_about_a_change_from_something_older(self):
        later = TEXT.replace('Tables.', 'Views.')
        for change in (write(plan=1, content='# A\n'), write(plan=1, section='Store', content=MINE), tasks({'task': 1, 'text': 'Mine'}), tasks({'task': 1, 'out': True})):
            self.fresh()
            self.refusal(change)  # `last` finds the run completed
            self.fresh()
            said = self.last(see(), self.after(lambda: (self.put_text(self.one, later), self.change(self.one, 1, text='Reworded')), ask()), change)
            self.assertTrue(said.startswith(changing.NOTHING), said)

    def test_an_answer_after_the_plan_changed(self):
        rows = ((write(plan=1, content='# A\n'), self.put(TEXT + '\nMore.\n'), WHOLE), (write(plan=1, section='Store', content=MINE), self.put(TEXT.replace('Tables.', 'Views.')), 'as it is in version 2'),
                (tasks({'task': 1, 'text': 'Mine'}), self.set(1, text='Reworded'), '\nReworded\n'))
        for change, between, words in rows:
            for restarts in (False, True):
                for changed in (False, True):
                    with self.subTest(words, restarts=restarts, changed=changed):
                        self.fresh()
                        task = self.go_on(see(), change)
                        self.question(task)
                        if changed:
                            between()
                        if restarts:
                            self.restart()
                        self.script.append(answering(*END))
                        said = self.finished(self.respond(task['id'], ONCE))[-1]
                        (self.assertIn if changed else self.assertNotIn)(words, said)
                        self.assertEqual(said.startswith(changing.NOTHING), changed, said)

    def test_a_round_that_waited_goes_by_the_request_it_was_made_in(self):
        """Not by what a call of the same reply read, which ran before the question."""
        found = []
        real = loop.PlanLooks

        def keep(gave):
            found.append(list(gave))
            return real(found[-1])
        task = self.go_on(ask(plan=1, section='Store'), both(read(plan=1), call(WRITE_PROJECT_PLAN, plan=1, section='Store', content=MINE)))
        self.question(task)
        self.script.append(answering(*END))
        with patch.object(loop, 'PlanLooks', keep):
            self.finished(self.respond(task['id'], ONCE))
        self.assertEqual([['sections' in look for look in gave] for gave in found], [[True], [True, False, True]])
        self.assertIn('Mine.', self.text_of(self.one))

    def test_a_mark_with_its_result_whose_task_is_reworded_while_the_card_waits(self):
        for answer in (ONCE, NO, None):
            with self.subTest(answer=answer):
                self.fresh()
                task = self.go_on(see(), tasks({'task': 1, 'status': 'in progress'}), tasks({'task': 1, 'status': 'done', 'result': 'Did it.'}))
                self.question(task)
                self.change(self.one, 1, text='Reworded')
                self.script.append(answering(*END))
                try:
                    task = self.respond(task['id'], answer)
                except ProjectTaskChangedError as exc:  # the run holds it, so a yes is asked about first (WP-465)
                    self.assertEqual(answer, ONCE)
                    task = self.agreed_to(task, exc)
                said = self.finished(task)[-1]
                self.assertIn('you have not been given task 1 as it is now', said)
                self.assertIn('\nReworded\n', said)
                self.assertEqual((self.of(1)['status'], self.of(1)['result']), ('in_progress', None))
                self.assertEqual(self.ended(task['id'])[-1][1:], (ev.ENDED_ERROR, NO_RISK))

    def agreed_to(self, task, exc):
        item = self.asked_of(task)
        params = test_engine.answer(task['id'], [ev.resume_entry(item['id'], payload={'optionId': ONCE})], int(self.task(task['id'])['generation']))
        self.engine.send(rec.with_tasks_agreed(params, exc.data['tasks'], True))
        return self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)


class FollowTests(SeenCase):
    """A task of the run's reworded since: the question before a call that changes something (WP-465) is not asked of what its agent was given."""

    def waits(self, *replies):
        self.fresh()
        self.db.settings.set('approval.write', ALWAYS)
        task = self.go_on(tasks({'task': 1, 'status': 'in progress'}), *replies)
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED, self.said(task))
        return task

    WRITE = call('kit_write', key='k', lines=['x'])

    def test_a_call_asked_for_after_the_new_words_were_given_is_not_asked_about(self):
        for look in (see(), ask(plan=1, task=1), tasks({'task': 1, 'status': 'done'})):  # the last a refusal
            task = self.waits(self.after(lambda: self.change(self.one, 1, text='Reworded'), look), both(self.WRITE))
            self.assertEqual(self.db.plan_work.news(task['id']), [])
            self.script.append(answering(*END))
            self.finished(self.respond(task['id'], ONCE))

    def test_one_asked_for_before_or_beside_them_is(self):
        for replies in ([self.after(lambda: self.change(self.one, 1, text='Reworded'), both(self.WRITE))], [self.after(lambda: self.change(self.one, 1, text='Reworded'), both(read(plan=1), self.WRITE))],
                        [self.after(lambda: self.change(self.one, 1, text='Reworded'), ask(plan=1, section='Store')), both(self.WRITE)]):
            task = self.waits(*replies)
            with self.assertRaises(ProjectTaskChangedError):
                self.respond(task['id'], ONCE)
            self.script.append(answering(*END))
            self.finished(self.respond(task['id'], NO))


if __name__ == '__main__':
    unittest.main()
