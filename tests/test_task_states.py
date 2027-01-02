"""What a task of a project's plan is shown as, and who works on the plan, in words (step 25, WP-469, `task_states`): each state of the table apart from the others, how the run of an interrupted task ended,
the version said where those at work do not all use the newest, and what is there now of a task that somebody else changed. No widgets."""
import unittest
from gettext import gettext as _, ngettext

from src import task_states
from src.task_states import TaskState

BY = {'at': '2027-01-01T12:00:00Z', 'by': 'person'}


def task(number=1, status='pending', holder=None, **fields):
    held = {'taskId': f'run-{number}', 'contextId': f'session-{number}', 'title': f'Title {number}', 'state': holder} if holder else None
    return {'number': number, 'text': f'Task {number}', 'revision': 1, 'state': 1, 'status': status, 'section': None, 'result': None, 'doneBy': None, 'marked': BY, 'changed': BY,
            'contextId': held and held['contextId'], 'holder': held, 'outAt': None, **fields}


def worker(number=1, state='working', run=True, **fields):
    return {'contextId': f'session-{number}', 'title': f'Title {number}', 'state': state, 'for': 'task', 'task': number, 'taskId': f'run-{number}' if run else None, 'version': 1, **fields}


def plan(*tasks, workers=(), newest=1):
    return {'tasks': list(tasks), 'tasksOut': [], 'workers': list(workers), 'workersMore': 0, 'newest': {'version': newest} if newest else None}


class StateTests(unittest.TestCase):
    def test_each_state_is_told_from_the_others(self):
        ended = {'taskId': 'run-1', 'state': 'failed'}
        said = {}
        for found, state, words in (
                (task(), None, ''), (task(holder='queued'), 'queued', _('Queued')), (task(holder='working', status='in_progress'), 'working', _('Working')),
                (task(holder='waiting'), 'waiting', _('Waiting for you')), (task(holder='paused'), 'paused', _('Paused')),
                (task(status='in_progress', last=ended), 'interrupted', _('Interrupted')),
                # Marked done while its run goes on, it is done.
                (task(status='done', holder='working'), 'done', _('Done'))):
            with self.subTest(words=words):
                shown = task_states.task_state(plan(found), found)
                self.assertEqual((shown.state, shown.words), (state, words))
                said[shown.words] = state
        self.assertEqual(len(said), 7)

    def test_how_the_run_of_an_interrupted_one_ended(self):
        for last, words in (('failed', _('Its run failed.')), ('stopped', _('Its run was stopped.')), ('finished', _('Its run ended and did not mark it.')), (None, '')):
            with self.subTest(last=last):
                found = task(status='in_progress', last=last and {'taskId': 'run-1', 'state': last}, contextId='session-1')
                shown = task_states.task_state(plan(found, workers=[worker(run=False, state=None)]), found)
                self.assertEqual(shown, TaskState('interrupted', _('Interrupted'), words, 'session-1', 'Title 1', None))

    def test_the_session_is_the_one_that_holds_it_or_marked_it_and_the_person_is_none(self):
        held = task(holder='working')
        self.assertEqual(task_states.task_state(plan(held), held)[3:5], ('session-1', 'Title 1'))
        by_agent = task(status='done', marked={**BY, 'by': 'agent', 'contextId': 'session-9', 'taskId': 'run-9'}, contextId='session-1')
        self.assertEqual(task_states.task_state(plan(by_agent, workers=[worker()]), by_agent)[3:5], ('session-9', None))  # a session the plan names no more
        by_person = task(status='done', contextId='session-1')
        self.assertEqual(task_states.task_state(plan(by_person, workers=[worker()]), by_person)[3:5], (None, None))


class WorkerTests(unittest.TestCase):
    def test_a_version_is_said_where_not_all_at_work_use_the_newest(self):
        """Two agents at work and a version written, one of which then reads it, and then the other."""
        tasks = task(1, holder='working'), task(2, holder='waiting')
        idle = worker(3, run=False, version=1)
        for newest, used, said in ((1, (1, 1), (None, None)), (2, (1, 1), (1, 1)), (2, (2, 1), (2, 1)), (2, (2, 2), (None, None)), (2, (None, 2), (None, None)), (2, (None, 1), (None, 1))):
            with self.subTest(newest=newest, used=used):
                found = plan(*tasks, workers=[worker(1, version=used[0]), worker(2, 'waiting', version=used[1]), idle], newest=newest)
                self.assertEqual(tuple(task_states.task_state(found, each).version for each in tasks), said)
                using = [task_states.worker_words(found, each) for each in found['workers']]
                ends = [f" · {_('Using v{n}').format(n=version)}" if version else '' for version in said]
                self.assertEqual(using, [f"{_('Working')} · {_('does task {number}').format(number=1)}{ends[0]}", f"{_('Waiting for you')} · {_('does task {number}').format(number=2)}{ends[1]}",
                                         f"{_('Working')} · {_('does task {number}').format(number=3)}"])
        self.assertEqual(task_states.versions_used(plan(workers=[worker(version=None)], newest=None)), {})

    def test_what_each_is_there_for(self):
        for fields, words in (({'for': 'task'}, _('does task {number}').format(number=5)), ({'for': 'review'}, _('reviews task {number}').format(number=5)),
                              ({'for': 'plan', 'task': None}, _('works on the plan'))):
            with self.subTest(fields=fields):
                self.assertEqual(task_states.work_words(worker(**{'task': 5, **fields})), words)

    def test_how_many_work_and_wait(self):
        working, waiting = (lambda n: ngettext('{n} agent working', '{n} agents working', n).format(n=n)), (lambda n: ngettext('{n} waiting for you', '{n} waiting for you', n).format(n=n))
        for states, words in ((('working', 'working', 'waiting'), f'{working(2)} · {waiting(1)}'), (('working', 'queued', 'paused'), working(1)), (('waiting',), waiting(1)), ((), ''), (('queued',), '')):
            with self.subTest(states=states):
                # One whose session is at work on another plan has a state, and no run here.
                found = plan(workers=[*(worker(number, state) for number, state in enumerate(states)), worker(9, 'working', run=False)])
                self.assertEqual(task_states.at_work_words(found), words)

    def test_which_of_the_queue_does_not_begin_once_the_plan_is_finished(self):
        """One that is there to do a task, which it holds; one on the plan begins, also where it has a task back from before, and so does one that reviews, and a compact, which holds none."""
        found = plan(task(1, holder='queued'), task(2, holder='queued'), task(3, holder='working'), task(4), workers=[
            worker(1, 'queued'), worker(2, 'queued', **{'for': 'plan', 'task': None}), worker(3), worker(4, 'queued', **{'for': 'review'}), worker(5, 'queued')])
        found['tasksOut'] = [task(6, holder='queued', outAt='2027-01-01T12:00:00Z')]
        found['workers'].append(worker(6, 'queued'))
        self.assertEqual(task_states.not_beginning(found), {'run-1', 'run-6'})

    def test_those_at_work_that_hold_no_task(self):
        found = plan(task(1, holder='working'), task(2), workers=[worker(1), worker(2, 'queued'), worker(3, run=False)])
        self.assertEqual([each['contextId'] for each in task_states.without_task(found)], ['session-2'])


class PlanTests(unittest.TestCase):
    def test_where_its_document_stands(self):
        def says(newest, approved, size=9):
            return task_states.document_words({'newest': newest and {'version': newest, 'size': size}, 'approved': approved and {'version': approved}})
        draft, approved = _('v{n} Draft'), _('v{n} Approved')
        self.assertEqual((says(5, 5), says(5, 4), says(2, None), says(None, None)), (approved.format(n=5), f'{draft.format(n=5)} · {approved.format(n=4)}', draft.format(n=2), ''))
        self.assertEqual((says(3, None, 0), says(3, 2, 0)), ('', approved.format(n=2)))  # cleared

    def test_how_many_of_its_tasks_are_done(self):
        self.assertEqual([task_states.done_words({'taskCounts': {'count': count, 'done': done}}) for count, done in ((12, 4), (0, 0))], [_('{done} of {count} done').format(done=4, count=12), ''])


class MovedOnTests(unittest.TestCase):
    """What a person was shown of a task, once a change of their own is answered with the task as it is, what an agent did meanwhile among it."""

    def test_it_moves_on_as_far_as_the_change_accounts_for(self):
        was = task()
        marked = {'status': 'done', 'result': {'text': 'Theirs'}, 'state': 2}
        for what, change, after, seen in (
                ('its own mark', {'revision': 1, 'state': 1, 'status': 'done'}, {'status': 'done', 'state': 2}, {'status': 'done', 'state': 2}),
                ('a move, and a mark by an agent', {'revision': 1, 'after': None}, marked, {}),
                ('another section, and a mark by an agent', {'revision': 1, 'section': None}, {**marked, 'revision': 2}, {'revision': 2}),
                ('a mark from a state that was not shown here', {'revision': 1, 'state': 2, 'status': 'pending'}, {'state': 3}, {}),
                ('words from a revision that was not shown here', {'revision': 2, 'text': 'Mine'}, {'revision': 3, 'text': 'Mine'}, {})):
            with self.subTest(what=what):
                self.assertEqual(task_states.moved_on(was, change, {**was, **after}), {**was, **seen})


class ChangedTests(unittest.TestCase):
    def test_what_is_there_now_is_what_another_changed(self):
        was = task()
        section = {'section': {'words': 'The\u202e store', 'above': []}, 'state': 'found', 'name': 'the-store', 'tokens': 3}
        for fields, lines in (
                ({'text': 'Other\u202e\nwords'}, [_('It was: {text}').format(text='Task 1'), _('It is now: {text}').format(text='Other⟨U+202E⟩\nwords')]),
                ({'section': section}, [_('Its section was: {section}').format(section=_('None')), _('Its section is now: {section}').format(section='The⟨U+202E⟩ store')]),
                ({'status': 'done', 'result': {'text': 'So.'}}, [_('It is marked done now.'), _('Its result is now: {text}').format(text='So.')]),
                ({'status': 'in_progress'}, [_('It is marked in progress now.')]),
                ({'revision': 3}, [_('It reads: {text}').format(text='Task 1')])):
            with self.subTest(fields=fields):
                self.assertEqual(task_states.changed_lines(was, {**was, **fields}), lines)
        done = task(status='done', result={'text': 'So.'})
        self.assertEqual(task_states.changed_lines(done, was), [_('It is marked as still to do.'), _('It has no result now.')])

    def test_what_became_of_its_words_and_its_section_since_a_message_was_written_for_them(self):
        section = {'section': {'words': 'The\u202e store', 'above': ['Plan', 'Parts']}, 'state': 'found', 'name': 'the-store', 'tokens': 3}
        was, now = task(), task(text='Other', section=section, status='done', revision=4)
        self.assertEqual(task_states.words_of(was), {'text': 'Task 1', 'section': None})
        self.assertEqual(task_states.words_of(now), {'text': 'Other', 'section': 'Plan > Parts > The\u202e store'})
        self.assertEqual(task_states.reworded_lines(task_states.words_of(was), now), [
            _('It was: {text}').format(text='Task 1'), _('It is now: {text}').format(text='Other'),
            _('Its section was: {section}').format(section=_('None')), _('Its section is now: {section}').format(section='Plan > Parts > The⟨U+202E⟩ store')])
        # Marked or given a result, it is as it was; and with what it was not known, it is what it reads.
        self.assertEqual(task_states.reworded_lines(task_states.words_of(was), task(status='done', revision=7)), [])
        self.assertEqual(task_states.reworded_lines(None, now), [_('It reads: {text}').format(text='Other')])


if __name__ == '__main__':
    unittest.main()
