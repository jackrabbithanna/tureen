"""The tasks of a project's plan as they are stored (step 25, WP-465, `project_task_store`): a database of version 65 upgraded with its plans
as they were; numbers, bounds and places; each kind of change from an old revision and an old state; what a task was done by, its section and
its result; the hold, through each state of a run and each way it ends; a finished plan; what changed since an approval; and a plan that is not
deleted while a run holds one of its tasks. No engine and no display."""
import json
import threading
import time
import unittest
from unittest.mock import patch

from src import database, project_task_store
from src.engine import events as ev
from src.engine import own
from src.engine import records as rec
from src.project_plan_store import AGENT, PERSON, PlanBusy, PlanFinished
from src.project_store import PlanGone, VersionGone
from src.project_task_store import (ALL, CHANGED, DONE, HAD, IN_PROGRESS, MOST_CHANGES, MOST_TASKS, NEVER, NONE, PART, PENDING, RESULT_CHARS, SAME, STATUSES,
                                    TASK_CHARS, BadChange, TaskChanged, TaskDone, TaskGone, TaskHeld, TaskMarked, TaskOut, TooManyTasks,
                                    WordsRefused, hold, hold_again)
from src.run_store import MOST_DOCUMENT_BYTES
from test_project_plan_store import PlanCase, whole

TEXT = '# Plan\n\n## Store\n\nTables.\n\n## Window\n\nRows.\n'
NOTHING = {'added': 0, 'out': 0, 'reworded': 0, 'elsewhere': 0}


class TaskCase(PlanCase):
    def setUp(self):
        super().setUp()
        self.tasks = self.db.project_tasks
        self.plan = self.plans.make(self.project, 'One')

    def change(self, *changes, plan=None, **who):
        return self.tasks.change(plan or self.plan, changes, **who)

    def add(self, *texts, **more):
        return [task['number'] for task in self.change(*({'text': text, **more} for text in texts))[0]]

    def task(self, number):
        return next(task for out in (False, True) for task in self.tasks.tasks(self.plan, out) if task['number'] == number)

    def of(self, number, **fields):
        """A change of a task as it is now."""
        task = self.task(number)
        return {'number': number, 'revision': task['revision'], 'state': task['state'], **fields}

    def put(self, number, **fields):
        return self.change(self.of(number, **fields))[0][0]

    def places(self):
        return [task['number'] for task in self.tasks.tasks(self.plan)]

    def run_of(self, name, state=rec.WORKING):
        """A run named so, of a session of its own in the project, in a state; who an agent's changes are made as."""
        self.session(f's-{name}', self.project, self.plan)
        self.begin(f's-{name}', name)
        self.set_state(name, state)
        return self.agent(name)

    @staticmethod
    def agent(name):
        return {'by': AGENT, 'session_id': f's-{name}', 'run_id': name}

    def take(self, number, who):
        return self.change({'number': number, 'status': IN_PROGRESS}, **who)[0][0]

    def refused(self, error, *changes, **who):
        """The refusal of a call, of which nothing is kept."""
        before = self.rows(self.db, 'SELECT * FROM project_tasks'), self.rows(self.db, 'SELECT * FROM project_plans')
        with self.assertRaises(error) as raised:
            self.change(*changes, **who)
        self.assertEqual((self.rows(self.db, 'SELECT * FROM project_tasks'), self.rows(self.db, 'SELECT * FROM project_plans')), before)
        return raised.exception


class UpgradeTests(PlanCase):
    def test_a_store_of_version_65_keeps_its_plans_and_has_no_task(self):
        self.path = self.folder / 'older.db'
        with patch.object(database, 'MIGRATIONS', database.MIGRATIONS[:34]):
            db = database.DatabaseManager(str(self.path))
        with db._get_conn() as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 65)
            conn.execute("INSERT INTO projects(id,name,created_at,updated_at,next_plan) VALUES ('p','Heron',1,2,3)")
            conn.execute("INSERT INTO project_plans(id,project_id,number,name,marked,created_at,updated_at,approved_version,approved_at) "
                         "VALUES ('x','p',2,'One','[]',1,2,1,3)")
            conn.execute("INSERT INTO project_plan_versions(plan_id,version,at,size,author,text) VALUES ('x',1,1,4,'person','Text')")
            conn.execute("INSERT INTO sessions(id,kind,title,created_at,updated_at,project_id,plan_id,plan_sent) VALUES ('s','agent','A',1,2,'p','x','whole')")
            conn.execute("INSERT INTO runs(id,session_id,ordinal,kind,state,request,created_at,updated_at,project_id,plan_id) "
                         "VALUES ('r','s',1,'agent',?,'{}',1,2,'p','x')", (rec.INPUT_REQUIRED,))
            conn.commit()
        tables = ('projects', 'project_plans', 'project_plan_versions', 'sessions', 'runs')
        before = {table: self.rows(db, f'SELECT * FROM {table}') for table in tables}
        db.close()
        db = self.open()
        self.assertEqual((db.upgraded_from, self.rows(db, 'PRAGMA user_version')), (65, [(database.target_version(),)]))
        for table in tables:
            self.assertEqual([row[:len(before[table][0])] for row in self.rows(db, f'SELECT * FROM {table}')], before[table], table)
        self.assertEqual((db.project_tasks.tasks('x'), db.project_plans.get('x')['tasks']), ([], {'count': 0, 'done': 0}))
        self.assertEqual(db.project_plans.get('x')['approved']['since'], NOTHING)
        self.assertEqual(db.project_tasks.change('x', [{'text': 'First'}])[0][0]['number'], 1)

    def test_the_words_kept_twice_are_the_same(self):
        schema = own.DEFS['ProjectTask']['properties']
        self.assertEqual(schema['status']['enum'], list(STATUSES))
        self.assertEqual(own.PLAN_TASK_CHANGES, MOST_CHANGES)
        done = schema['doneBy']['oneOf'][1]['properties']
        self.assertEqual((done['had']['enum'], done['section']['enum']), (list(HAD), [None, SAME, CHANGED, 'gone', 'lost', NEVER]))


class ChangeTests(TaskCase):
    def test_a_number_is_given_once_also_after_one_was_taken_out(self):
        self.assertEqual(self.add('One', 'Two', 'Three'), [1, 2, 3])
        self.put(2, out=True)
        self.put(3, out=True)
        self.assertEqual(self.add('Four'), [4])
        self.assertEqual((self.places(), [task['number'] for task in self.tasks.tasks(self.plan, True)]), ([1, 4], [2, 3]))
        self.assertEqual(self.plans.get(self.plan)['tasks'], {'count': 2, 'done': 0})
        second = self.plans.make(self.project, 'Two')
        self.assertEqual(self.change({'text': 'Its own'}, plan=second)[0][0]['number'], 1)

    def test_the_bounds_of_a_list_a_text_and_a_result(self):
        self.assertEqual((MOST_TASKS, TASK_CHARS, RESULT_CHARS), (100, 500, 2000))
        self.add(*(f'Task {number}' for number in range(MOST_TASKS)))
        self.refused(TooManyTasks, {'text': 'One more'})
        self.change({'text': 'One more'}, self.of(1, out=True))  # what is there in the end counts
        self.refused(TooManyTasks, self.of(1, out=False))
        self.put(2, out=True)
        self.put(1, out=False)
        self.put(3, text=' ' + 'é' * 500 + '\n')
        self.assertEqual(self.task(3)['text'], 'é' * 500)
        for field, words, size in (('text', 'x' * 501, 501), ('text', ' \n', 0), ('result', 'x' * 2001, 2001)):
            exc = self.refused(WordsRefused, self.of(3, **{field: words}))
            self.assertEqual((exc.field, exc.size, exc.number), (field, size, 3))
        self.assertEqual(len(self.put(3, result='x' * 2000)['result']['text']), 2000)

    def test_a_call_has_at_most_two_hundred_changes(self):
        self.assertEqual(MOST_CHANGES, 200)
        self.refused(BadChange, *({'text': 'x'} for _number in range(MOST_CHANGES + 1)))
        self.add(*(f'Task {number}' for number in range(MOST_TASKS)))
        made, _written = self.change(*(self.of(number, out=True) for number in range(1, 101)), *({'text': 'x'} for _number in range(MOST_TASKS)))
        self.assertEqual((len(made), self.places()), (MOST_CHANGES, list(range(101, 201))))

    def test_each_kind_of_change_from_an_old_revision_keeps_nothing_of_the_call(self):
        self.write(self.plan, TEXT)
        self.add('One', 'Two', 'Three')
        old = self.of(2)
        self.put(2, text='Two, reworded')
        for fields in ({'text': 'Mine'}, {'section': {'version': 1, 'name': 'store'}}, {'after': None}, {'status': DONE}, {'result': 'Done.'}, {'out': True}):
            with self.subTest(fields=fields):
                exc = self.refused(TaskChanged, {'text': 'New'}, self.of(1, text='Not kept'), {**old, **fields})
                self.assertEqual((exc.task['number'], exc.task['text'], exc.task['revision'], exc.task['changed']['by']),
                                 (2, 'Two, reworded', 2, PERSON))
        self.assertEqual(self.change({**old, 'text': 'Two, reworded', 'status': PENDING, 'out': False})[1], False)  # what is there already
        self.put(2, out=True)
        self.assertIsNotNone(self.refused(TaskChanged, {**old, 'after': None}).task['out_at'])
        self.refused(TaskOut, self.of(2, after=None))
        self.refused(TaskOut, self.of(2, status=DONE))
        self.assertEqual(self.put(2, out=False, text='Back')['revision'], 4)

    def test_a_change_no_caller_that_knows_the_task_makes_is_refused(self):
        self.write(self.plan, TEXT)
        self.add('One', 'Two')
        for changes in ([self.of(1, text='A'), self.of(1, after=2)], [{'number': 1, 'text': 'A'}], [{'number': 1, 'revision': 9, 'text': 'A'}],
                        [{'number': 1, 'revision': 1, 'status': DONE}], [{'number': 1, 'revision': 1, 'state': 9, 'status': DONE}],
                        [self.of(1, after=1)], [self.of(1, section={'version': 1, 'name': 'none'})]):
            with self.subTest(changes=changes):
                self.refused(BadChange, *changes)
        self.assertEqual(self.refused(TaskGone, {'number': 7, 'revision': 1, 'text': 'A'}).number, 7)
        self.refused(TaskGone, self.of(1, after=9))
        self.refused(VersionGone, self.of(1, section={'version': 5, 'name': 'store'}))
        self.refused(BadChange, self.of(1, text='A'), by=AGENT)
        with self.assertRaises(PlanGone):
            self.change({'text': 'A'}, plan='gone')

    def test_the_revision_goes_up_with_the_words_and_the_state_with_a_mark(self):
        self.write(self.plan, TEXT)
        self.add('One', 'Two')
        who = self.run_of('r')

        def after(**fields):
            task = self.put(1, **fields)
            return task['revision'], task['state']
        store = {'version': 1, 'name': 'store'}
        self.assertEqual([after(text='A'), after(section=store), after(out=True), after(out=False), after(text='B', section=None), after(section=None)],
                         [(2, 1), (3, 1), (4, 1), (5, 1), (6, 1), (6, 1)])
        self.assertEqual([after(after=2), after(status=IN_PROGRESS), after(status=DONE, result='It is.'), after(result='It was.'), after(result='It was.')],
                         [(6, 1), (6, 2), (6, 3), (6, 4), (6, 4)])
        with self.db._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            hold(conn, self.plan, 2, 's-r', 'r')
            conn.commit()
        held = self.task(2)
        self.assertEqual((held['revision'], held['state'], held['status'], held['holder']['run_id'], held['changed']['by']), (1, 1, PENDING, 'r', PERSON))
        self.take(2, who)
        self.assertEqual((self.task(2)['revision'], self.task(2)['state']), (1, 2))

    def test_of_two_marks_of_one_state_the_second_is_told_of_the_first_unless_they_agree(self):
        self.add('One', 'Two')
        who = self.run_of('r')
        window = self.of(1)
        self.change({**window, 'status': DONE})
        exc = self.refused(TaskMarked, {**window, 'status': IN_PROGRESS})
        self.assertEqual((exc.task['status'], exc.task['state'], exc.task['marked']['by']), (DONE, 2, PERSON))
        self.assertEqual(self.change({**window, 'status': DONE})[1], False)
        exc = self.refused(TaskMarked, {**window, 'status': PENDING, 'had': NONE}, **who)
        self.assertEqual(exc.task['marked']['by'], PERSON)
        self.assertEqual(self.change({**window, 'status': DONE, 'had': ALL}, **who)[1], False)
        self.refused(TaskMarked, {'number': 1, 'status': IN_PROGRESS}, **who)  # one that is done is not taken unseen
        window = self.of(2)
        self.change({**window, 'status': DONE, 'had': ALL}, **who)
        exc = self.refused(TaskMarked, {**window, 'status': IN_PROGRESS})
        self.assertEqual({key: exc.task['marked'][key] for key in ('by', 'session_id', 'run_id')}, who)
        self.put(2, text='Reworded')  # who made the state is said, not who changed the task last
        self.assertEqual((self.task(2)['marked']['by'], self.task(2)['changed']['by']), (AGENT, PERSON))

    def test_two_sessions_that_mark_two_tasks_at_once_both_do(self):
        self.add('One', 'Two')
        who = [self.run_of('a'), self.run_of('b')]
        gate, failed = threading.Barrier(2, timeout=10), []

        def mark(number):
            change = {'number': number, 'revision': 1, 'state': 1, 'status': DONE, 'had': NONE}
            gate.wait()
            try:
                self.change(change, **who[number - 1])
            except Exception as exc:
                failed.append(exc)
        threads = [threading.Thread(target=mark, args=(number,), daemon=True) for number in (1, 2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(20)
        self.assertEqual((failed, [(task['status'], task['marked']['run_id']) for task in self.tasks.tasks(self.plan)]), ([], [(DONE, 'a'), (DONE, 'b')]))

    def test_moves_say_which_task_they_come_after_so_that_two_can_stand(self):
        self.add('One', 'Two', 'Three', 'Four', 'Five')
        second, first = self.of(2), self.of(1)
        self.change({**second, 'after': 5})
        self.change({**first, 'after': 5})
        self.assertEqual(self.places(), [3, 4, 5, 1, 2])
        self.change({'text': 'Six', 'after': 4}, self.of(3, after=4), {'text': 'Seven', 'after': None}, {'text': 'Eight', 'after': None})
        self.assertEqual(self.places(), [7, 8, 4, 6, 3, 5, 1, 2])  # several after one stand as they were given
        self.assertEqual([self.change(self.of(6, after=4))[1], self.change(self.of(7, after=None))[1]], [False, False])
        self.put(6, out=True)
        self.assertEqual(self.change(self.of(3, after=4))[1], False)
        self.put(2, after=6)  # after one that is taken out, whose place is kept
        self.put(6, out=False)
        self.assertEqual(self.places(), [7, 8, 4, 6, 2, 3, 5, 1])
        # One that is moved itself leaves what the call put after it.
        self.change(self.of(1, after=4), self.of(4, after=5), self.of(2, after=4))
        self.assertEqual(self.places(), [7, 8, 1, 6, 3, 5, 4, 2])
        self.refused(BadChange, self.of(1, after=4), self.of(4, after=4))

        def begin(count):  # so many tasks in their order, of a plan of its own
            self.plan = self.plans.make(self.project, f'Plan of {count}')
            self.add(*(f'Task {number}' for number in range(1, count + 1)))
        # One that is reworded, or put where it stands already, does not.
        begin(4)
        self.change({'text': 'A', 'after': 4}, self.of(4, text='Reworded'), {'text': 'B', 'after': 4})
        self.assertEqual(self.places(), [1, 2, 3, 4, 5, 6])
        self.change({'text': 'C', 'after': 2}, self.of(2, after=1), {'text': 'D', 'after': 2})
        self.assertEqual(self.places(), [1, 2, 7, 8, 3, 4, 5, 6])
        # One put after what the call put after another stays right after it.
        begin(5)
        self.change(self.of(1, after=4), self.of(2, after=1), self.of(3, after=4))
        self.assertEqual(self.places(), [4, 1, 2, 3, 5])
        begin(9)
        self.change({'text': 'A', 'after': 4}, self.of(4, after=9), {'text': 'B', 'after': 4})
        self.assertEqual(self.places(), [1, 2, 3, 10, 5, 6, 7, 8, 9, 4, 11])

    def test_words_are_kept_as_they_are_given(self):
        words = '<b>A & b</b> *not* markup\n\n\u200bA second paragraph'
        number, = self.add(words)
        self.put(number, result=words)
        self.assertEqual((self.task(number)['text'], self.task(number)['result']['text']), (words, words))


class SectionTests(TaskCase):
    def setUp(self):
        super().setUp()
        self.write(self.plan, TEXT)
        self.store = {'version': 1, 'name': 'store'}
        self.add('One', section=self.store)

    def since(self, number=1):
        return self.task(number)['done']

    def test_a_task_says_whether_its_section_is_there_and_its_writer_is_told_at_once(self):
        self.assertEqual({key: value for key, value in self.task(1)['section'].items() if key != 'tokens'},
                         {'section': {'words': 'Store', 'above': ['Plan']}, 'state': 'found', 'name': 'store'})
        self.add('Two', section={'version': 1, 'name': 'window'})
        self.add('Three')
        self.put(self.add('Four', section=self.store)[0], out=True)
        self.assertEqual(self.write(self.plan, TEXT.replace('Tables', 'More tables'))[2], [])
        _row, _written, left = self.write(self.plan, TEXT.replace('## Store', '## The store'), AGENT)
        self.assertEqual(left, [{'number': 1, 'text': 'One', 'section': {'words': 'Store', 'above': ['Plan']}, 'state': 'gone'}])
        self.assertEqual((self.task(1)['section']['state'], self.task(1)['revision']), ('gone', 1))
        self.assertEqual(self.write(self.plan, 'Only words.')[2][0]['number'], 2)  # the first had none before
        self.assertEqual(self.plans.restore(self.plan, 1)[2], [])
        self.assertEqual([self.task(number)['section']['state'] for number in (1, 2)], ['found', 'found'])
        self.assertEqual([each['number'] for each in self.plans.restore(self.plan, 3)[2]], [1])
        self.assertEqual([each['number'] for each in self.write(self.plan, '')[2]], [2])

    def test_a_section_that_is_named_twice_can_no_longer_be_told_apart(self):
        twins = '# A\n\n## Tests\n\none\n\n## Tests\n\ntwo\n'
        self.write(self.plan, twins)
        number, = self.add('Two', section={'version': 2, 'name': 'tests-1'})
        self.assertEqual(self.task(number)['section']['name'], 'tests-1')
        left = self.write(self.plan, twins.replace('two', 'three'))[2]
        self.assertEqual([(each['number'], each['state']) for each in left], [(number, 'lost')])
        self.assertEqual(self.put(number, section={'version': 3, 'name': 'tests-1'})['revision'], 2)
        self.assertEqual(self.change(self.of(number, section={'version': 3, 'name': 'tests-1'}))[1], False)

    def test_what_a_task_was_done_by_and_what_became_of_its_section(self):
        self.assertIsNone(self.since())
        self.put(1, status=DONE)
        self.assertEqual(self.since(), {'version': 1, 'had': ALL, 'section': SAME})
        self.write(self.plan, TEXT.replace('Rows', 'More rows'))
        self.assertEqual(self.since()['section'], SAME)
        self.write(self.plan, TEXT.replace('Tables', 'More tables'))
        self.assertEqual(self.since(), {'version': 1, 'had': ALL, 'section': CHANGED})
        self.put(1, result='By the new words.')  # a result says it anew
        self.assertEqual(self.since(), {'version': 3, 'had': ALL, 'section': SAME})
        self.write(self.plan, '# Plan\n')
        self.assertEqual(self.since()['section'], 'gone')
        self.put(1, status=PENDING)
        self.assertEqual(self.since()['version'], 3)  # opened again, it stays as it was
        number, = self.add('With no section')
        self.assertEqual(self.put(number, status=DONE)['done'], {'version': 4, 'had': ALL, 'section': None})
        self.assertEqual(self.put(number, section=self.store)['done']['section'], NEVER)

    def test_an_agent_s_caller_says_what_it_had_and_of_which_version(self):
        who = self.run_of('r')
        self.write(self.plan, TEXT.replace('Tables', 'More tables'))
        for had, version, section in ((ALL, 1, CHANGED), (PART, None, SAME), (NONE, None, NEVER)):
            number, = self.add('A task', section=self.store)
            given = {} if version is None else {'version': version}
            done = self.change(self.of(number, status=DONE, had=had, **given), **who)[0][0]['done']
            self.assertEqual(done, {'version': version or 2, 'had': had, 'section': section})
        number, = self.add('With no section')
        done = self.change(self.of(number, status=DONE, had=NONE), **who)[0][0]['done']
        self.assertEqual(done, {'version': 2, 'had': NONE, 'section': None})
        self.refused(BadChange, self.of(1, status=DONE), **who)
        self.refused(VersionGone, self.of(1, status=DONE, had=ALL, version=9), **who)

    def test_a_result_takes_the_place_of_the_one_it_was_made_from_and_says_when_it_is_from_before(self):
        old = self.of(1)
        self.put(1, status=DONE, result='First.')
        exc = self.refused(TaskMarked, {**old, 'result': 'Second.'})
        self.assertEqual((exc.task['result']['text'], exc.task['marked']['by']), ('First.', PERSON))
        self.assertEqual(self.put(1, result='Second.')['result']['before'], False)
        self.assertEqual(self.put(1, text='Reworded')['result']['before'], True)
        found = self.put(1, result='Second.')['result']  # said again, of the words as they are
        self.assertEqual((found['revision'], found['before']), (2, False))
        self.put(1, status=IN_PROGRESS)
        self.assertEqual((self.task(1)['result']['text'], self.task(1)['result']['before']), ('Second.', True))
        self.assertEqual(self.put(1, status=DONE)['result']['before'], True)
        self.assertEqual(self.put(1, result='Third.')['result']['before'], False)
        self.assertIsNone(self.put(1, result='')['result'])
        who = self.run_of('r')
        found = self.change(self.of(1, result='An agent’s.', had=ALL), **who)[0][0]['result']
        self.assertEqual({key: found[key] for key in who}, who)
        # Taken out and brought back is neither reworded nor another task, and another section is.
        self.put(1, out=True)
        self.assertEqual((self.put(1, out=False)['result'], self.task(1)['revision']), (found, 4))
        self.assertEqual(self.change(self.of(1, result='An agent’s.', had=ALL), **who)[1], False)
        self.assertEqual(self.put(1, section=None)['result']['before'], True)

    def test_a_result_of_the_change_that_opens_or_rewords_the_task_is_not_from_before(self):
        def said(**fields):
            task = self.put(1, **fields)
            return task['result']['text'], task['result']['revision'], task['revision'], task['result']['before']
        self.put(1, status=DONE, result='First.')
        self.assertEqual(said(status=IN_PROGRESS, result='Second.'), ('Second.', 1, 1, False))
        self.assertEqual(said(text='Reworded', result='Third.'), ('Third.', 2, 2, False))
        self.assertEqual(said(section=None, result='Third.'), ('Third.', 3, 3, False))  # the same words, said of the task as it is made
        self.put(1, status=DONE)
        self.assertEqual(said(status=PENDING, result='Third.'), ('Third.', 3, 3, False))

    def test_a_version_is_taken_apart_once_for_a_call_and_for_a_plan_that_is_read(self):
        self.write(self.plan, TEXT + 'Two.')
        self.write(self.plan, TEXT + 'Three.')
        self.put(self.add('Out', section=self.store)[0], out=True)
        with patch.object(project_task_store, 'Sections', wraps=project_task_store.Sections) as made:
            self.change(*({'text': 'x', 'section': {'version': 1 + number % 2, 'name': 'store'}} for number in range(8)))
            self.assertEqual(made.call_count, 3)  # two old ones named in turn, and the newest for what is answered
            tasks, out = self.tasks.both(self.plan)
            self.assertEqual(made.call_count, 4)
        self.assertEqual((tasks, out), (self.tasks.tasks(self.plan), self.tasks.tasks(self.plan, True)))
        self.assertEqual((len(tasks), len(out)), (9, 1))

    def test_what_changed_since_an_approval(self):
        self.add('Two', 'Three', 'Four', 'Five')
        self.put(5, out=True)
        self.plans.approve(self.plan, 1)
        self.assertEqual(self.plans.get(self.plan)['approved']['tasks'], {'1': 1, '2': 1, '3': 1, '4': 1})

        def since():
            return self.plans.plans(self.project)[0]['approved']['since']
        self.put(1, status=DONE, result='Done.')
        self.put(4, after=None)
        self.put(4, out=True)
        self.put(4, out=False)
        self.assertEqual(since(), NOTHING)
        self.add('Six', 'Seven')
        self.put(7, out=True)
        self.put(2, text='Two, reworded')
        self.put(2, text='Again')
        self.put(3, section=self.store)
        self.put(4, out=True)
        self.assertEqual(since(), {'added': 1, 'out': 1, 'reworded': 1, 'elsewhere': 1})
        self.put(5, out=False)
        self.put(3, text='Both')
        self.assertEqual(since(), {'added': 2, 'out': 1, 'reworded': 2, 'elsewhere': 1})
        self.plans.approve(self.plan, 1)
        self.assertEqual(since(), NOTHING)

    def test_a_hundred_tasks_of_a_text_of_one_heading_over_and_over_are_read_in_good_time(self):
        self.write(self.plan, '# a\n' * (MOST_DOCUMENT_BYTES // 4))
        begun = time.monotonic()
        self.add(*(f'Task {number}' for number in range(MOST_TASKS - 1)), section={'version': 2, 'name': 'a-60000'})
        with self.db._get_conn() as conn:  # and none of them told apart by anything but its place
            conn.execute('UPDATE project_tasks SET status=?, done_had=?, done_section=?', (DONE, ALL, 'x'))
            conn.commit()
        self.assertEqual({task['done']['section'] for task in self.tasks.tasks(self.plan)[1:]}, {CHANGED})
        self.assertEqual(len(self.write(self.plan, '# a\n' * 1000)[2]), MOST_TASKS - 1)
        self.assertLess(time.monotonic() - begun, 40)  # a few seconds here: each call takes a version apart once


class HoldTests(TaskCase):
    def setUp(self):
        super().setUp()
        self.add('One', 'Two', 'Three', 'Four')

    def held(self, number=1):
        holder = self.task(number)['holder']
        return None if holder is None else (holder['run_id'], holder['state'])

    def in_transaction(self, call, *args, **more):
        with self.db._get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            found = call(conn, self.plan, *args, **more)
            conn.commit()
        return found

    def pause(self, name):
        """A run waits for nothing but the end of the person's own pause."""
        event = ev.run_finished(f's-{name}', name, ev.interrupted([ev.interrupt('i', ev.PAUSED)]))
        with self.db._get_conn() as conn:
            conn.execute('''INSERT INTO run_events(session_id, ordinal, sequence, stretch_id, type, at, event)
                SELECT session_id, ordinal, 1000, 'x', ?, 1.0, ? FROM runs WHERE id=?''', (event['type'], json.dumps(event), name))
            conn.execute('UPDATE runs SET last_sequence=1000 WHERE id=?', (name,))
            conn.commit()

    def test_a_task_is_held_while_its_run_is_not_finished_in_each_state(self):
        first, second = self.run_of('a'), self.run_of('b')
        task = self.take(1, first)
        self.assertEqual((task['status'], task['session_id'], task['holder']),
                         (IN_PROGRESS, 's-a', {'run_id': 'a', 'session_id': 's-a', 'title': 'A', 'state': 'working'}))
        for state, said in ((rec.SUBMITTED, 'queued'), (rec.WORKING, 'working'), (rec.INPUT_REQUIRED, 'waiting'), (rec.AUTH_REQUIRED, 'waiting'),
                            (rec.INPUT_REQUIRED, 'paused')):
            self.set_state('a', state)
            if said == 'paused':
                self.pause('a')
            with self.subTest(state=state, said=said):
                self.assertEqual(self.held(), ('a', said))
                self.assertEqual(self.refused(TaskHeld, {'number': 1, 'status': IN_PROGRESS}, **second).task['holder']['session_id'], 's-a')
                for fields in ({'status': DONE}, {'status': PENDING}, {'result': 'Mine.'}):
                    self.refused(TaskHeld, self.of(1, had=ALL, **fields), **second)
        self.assertEqual(self.change(self.of(1, text='Reworded'), **second)[0][0]['holder']['run_id'], 'a')
        found = self.put(1, status=DONE)  # the person changes any, and is told who is at work on it
        self.assertEqual((found['status'], found['holder']['run_id']), (DONE, 'a'))

    def test_a_task_is_taken_over_once_its_run_ended_in_any_way(self):
        second = self.run_of('b')
        for number, state in enumerate((rec.COMPLETED, rec.FAILED, rec.CANCELED, rec.REJECTED), 1):
            with self.subTest(state=state):
                self.take(number, self.run_of(f'a{number}'))
                self.set_state(f'a{number}', state)
                found = self.task(number)
                self.assertEqual((found['holder'], found['session_id'], found['status']), (None, f's-a{number}', IN_PROGRESS))
                found = self.take(number, second)
                self.assertEqual((found['holder']['run_id'], found['session_id'], found['state']), ('b', 's-b', 3))
        self.assertEqual({self.held(number) for number in range(1, 5)}, {('b', 'working')})  # one run holds several
        self.assertEqual(self.change({'number': 1, 'status': IN_PROGRESS}, **second)[1], False)

    def test_after_a_restart_only_a_run_that_waits_holds_its_task(self):
        for number, state in enumerate((rec.SUBMITTED, rec.WORKING, rec.INPUT_REQUIRED), 1):
            self.take(number, self.run_of(f'r{number}', state))
        self.runs.close_interrupted()
        self.assertEqual([self.held(number) for number in (1, 2, 3)], [None, None, ('r3', 'waiting')])

    def test_the_holder_marks_its_task_and_one_marked_to_do_is_given_back(self):
        first = self.run_of('a')
        self.take(1, first)
        found = self.change(self.of(1, status=DONE, result='It is.', had=NONE), **first)[0][0]
        self.assertEqual((found['status'], found['state'], found['holder']['run_id']), (DONE, 3, 'a'))
        found = self.change(self.of(1, status=PENDING), **first)[0][0]
        self.assertEqual((found['holder'], found['session_id'], found['result']['before']), (None, 's-a', True))
        self.take(2, first)
        self.set_state('a', rec.COMPLETED)
        self.put(2, status=PENDING)
        self.assertIsNone(self.put(2, status=IN_PROGRESS)['session_id'])  # the person's own now

    def test_a_session_or_a_run_that_is_deleted_leaves_its_marks_empty(self):
        first = self.run_of('a')
        self.take(1, first)
        self.change(self.of(1, status=DONE, result='It is.', had=ALL), **first)
        self.runs.delete_session('s-a')
        found = self.task(1)
        nobody = {'by': AGENT, 'session_id': None, 'run_id': None}
        for mark in (found['marked'], found['changed'], found['result']):
            self.assertEqual({key: mark[key] for key in nobody}, nobody)
        self.assertEqual((found['status'], found['result']['text'], found['holder'], found['session_id']), (DONE, 'It is.', None, None))

    def test_the_hold_taken_as_a_run_is_stored_and_each_reason_it_is_not(self):
        self.run_of('a', rec.SUBMITTED)
        self.run_of('b', rec.SUBMITTED)
        self.in_transaction(hold, 1, 's-a', 'a', revision=1)
        self.assertEqual((self.held(), self.task(1)['status']), (('a', 'queued'), PENDING))
        self.in_transaction(hold, 1, 's-a', 'a')  # its own
        self.change(self.of(2, status=DONE), self.of(3, out=True), self.of(4, text='Reworded'))
        before = self.rows(self.db, 'SELECT * FROM project_tasks')
        for number, revision, error in ((1, 1, TaskHeld), (2, 1, TaskDone), (3, 1, TaskOut), (4, 1, TaskChanged)):
            with self.subTest(error=error), self.assertRaises(error) as raised:
                self.in_transaction(hold, number, 's-b', 'b', revision=revision)
            self.assertEqual(raised.exception.task['number'], number)
        with self.assertRaises(TaskGone):
            self.in_transaction(hold, 9, 's-b', 'b')
        with self.assertRaises(PlanGone), self.db._get_conn() as conn:
            hold(conn, 'gone', 4, 's-b', 'b')
        self.plans.change(self.plan, finished=True)
        with self.assertRaises(PlanFinished):
            self.in_transaction(hold, 4, 's-b', 'b')
        self.assertEqual(self.rows(self.db, 'SELECT * FROM project_tasks'), before)
        self.plans.change(self.plan, finished=False)
        self.in_transaction(hold, 4, 's-b', 'b', revision=2)
        self.set_state('a', rec.CANCELED)  # stopped in the queue
        self.assertIsNone(self.held())

    def test_a_session_has_back_what_it_had_in_progress_and_nobody_else_took(self):
        first, second = self.run_of('a'), self.run_of('b')
        for number in (1, 2, 3, 4):
            self.take(number, first)
        self.change(self.of(3, status=DONE, had=NONE), **first)
        self.set_state('a', rec.COMPLETED)
        self.take(2, second)
        self.put(4, out=True)
        self.begin('s-a', 'later')
        self.assertEqual(self.in_transaction(hold_again, 's-a', 'later'), [1])
        self.assertEqual([self.held(number) for number in (1, 2, 3, 4)], [('later', 'queued'), ('b', 'working'), None, None])
        self.assertEqual(self.task(1)['state'], 2)
        self.set_state('later', rec.FAILED)
        self.set_state('b', rec.COMPLETED)
        self.plans.change(self.plan, finished=True)
        self.begin('s-a', 'last')
        self.assertEqual(self.in_transaction(hold_again, 's-a', 'last'), [])
        self.plans.change(self.plan, finished=False)
        self.assertEqual(self.in_transaction(hold_again, 's-a', 'last'), [1])  # the other session took the second last

    def test_a_finished_plan_lets_an_agent_mark_what_it_holds_and_nothing_else(self):
        self.write(self.plan, TEXT)
        first = self.run_of('a')
        self.take(1, first)
        self.plans.change(self.plan, finished=True)
        for change in ({'number': 2, 'status': IN_PROGRESS}, {'text': 'New'}, self.of(1, text='Reworded'), self.of(1, after=3), self.of(1, out=True),
                       self.of(2, status=DONE, had=ALL)):
            with self.subTest(change=change):
                self.refused(PlanFinished, change, **first)
        with self.assertRaises(PlanFinished):
            self.plans.write(self.plan, whole('Mine'), AGENT)
        self.change(self.of(1, status=DONE, result='It is.', had=ALL), **first)
        self.change({'text': 'The person’s'}, self.of(2, text='Reworded', status=DONE), self.of(3, out=True))
        self.plans.change(self.plan, finished=False)
        self.change({'number': 4, 'status': IN_PROGRESS}, {'text': 'New'}, self.of(1, text='Reworded'), **first)
        self.write(self.plan, 'Mine', AGENT)

    def test_a_plan_is_not_deleted_while_a_run_that_is_not_finished_holds_one_of_its_tasks(self):
        first = self.run_of('a')
        self.take(1, first)
        self.take(2, first)
        self.assertEqual([run['id'] for run in self.plans.unfinished(self.plan)], ['a'])  # once
        second = self.plans.make(self.project, 'Two')
        self.change({'text': 'Its own'}, plan=second)
        self.change({'number': 1, 'status': IN_PROGRESS}, plan=second, **first)
        with self.assertRaises(PlanBusy) as raised:
            self.plans.delete(second)
        self.assertEqual([(run['id'], run['session_id']) for run in raised.exception.runs], [('a', 's-a')])
        self.set_state('a', rec.COMPLETED)
        self.assertTrue(self.plans.delete(second))
        with self.assertRaises(PlanGone):
            self.change({'text': 'More'}, plan=second)
        self.assertEqual(len(self.tasks.tasks(self.plan)), 4)
        self.assertTrue(self.projects.delete(self.project))
        self.assertEqual(self.rows(self.db, 'SELECT count(*) FROM project_tasks'), [(0,)])


if __name__ == '__main__':
    unittest.main()
