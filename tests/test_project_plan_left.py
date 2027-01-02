"""What a session leaves behind of a project's plan (step 25, WP-467: `agent.summary.project_notes`, `engine.sessions.move_effects`): once it is moved, works on another plan or on none, or its
plan is deleted or **Project Plans** is off, the whole of its next request has no note, no news, no text, no number and no name of the plan, over a restart too, but for what was said
and what the agent read itself; what a run under way keeps; what stands again once the plan is chosen again; that after a summary only its own words are left; that no stored result and no
call gives a word of the old plan, nor the result of a call that was not made since a task changed; who else is told what of it: a sub-agent, a program an agent started, a command the person typed, an outside client, an export; and what the
question before a move is asked with.
Scripted models only. No host and no display."""
import functools
import json
import re
import unittest
import uuid

import test_engine
import test_mcp_agent_runs
from src.agent import trimming
from src.agent.request import send_params as agent_params
from src.engine import events as ev
from src.engine import plan_work
from src.engine import records as rec
from src.engine.artifacts import read_whole
from src.engine.errors import EngineError, ProjectPlanRefusedError
from src.settings_registry import AUTOCOMPACT, MAX_OUTPUT
from src.tools.types import PROJECT_PLANS, READ_RESULT, UPDATE_PROJECT_TASKS, WRITE_PROJECT_PLAN
from engine_kind import WAIT, until
from test_agent_subagents import spawn, wait
from test_agent_summary import reading, summary
from test_chat_run import answering, call, done, piece
from test_mcp_door import DoorCase
from test_project_news import ALL_TOOLS, WAITS, NewsCase
from test_project_note_later import LONG, MARKS, SMALL
from test_project_note_sent import BEGINS, words
from test_project_plan_changes import END, ONCE, TEXT
from test_project_plans_tool import Plans
from test_recipe_agent import Case as RecipeAgentCase, for_agent
from test_trimming import Big, keys

NAME, NUMBER = 'Heron <b>nine</b> & co', 4
NEWS = 'While you were at work, somebody else changed'
TASK, REWORDED = 'Keep the orders.', 'Keep every order.'
# What only the plan says, and what says it.
WORDS = (*MARKS.values(), TASK, REWORDED, 'Call it.', 'Further 3.', 'What it is for.', BEGINS, NEWS)
SAYS = 'The orders are to be kept, the user said.'
WHY = 'The call to kit_write was not made: the user chose not to run what you asked for, since the plan of the project was changed.'


def twice(test):
    """The test as it is, and once over a restart (`restarts()`)."""
    @functools.wraps(test)
    def both(self):
        for over in (False, True):
            with self.subTest(restarts=over):
                test(self, self.restart if over else lambda: None)
    return both


class LeftCase(NewsCase):
    """A session on plan 4 of its project, whose next-door project has the plans 1 and 2."""

    def fresh(self, text=TEXT, names=('First', 'Second')):
        number = next(self.numbers)
        self.project, self.other = (self.engine.put_project({'name': f'{name} {number}'})['project']['id'] for name in ('Old', 'New'))
        for name in ('Crane', 'Stork', 'Ibis'):
            self.plan(self.project, name)
        self.one = self.plan(self.project, NAME, text, list(names))
        self.plan(self.other, 'Egret', '# Egret\n\nWhat the egret eats.\n', ['Feed it.'])
        self.plan(self.other, 'Dunlin')
        return self.one

    def worked(self, tools=ALL_TOOLS, **fields):
        """A session of a project of its own that was given the plan, its news and a later note, all of it in its last request; its id."""
        self.long()
        context = self.on('task', 1, **fields)
        task, value = self.at_work(self.set(1, text=REWORDED), context=context, tools=tools)
        later = self.noted(self.ran(context, tools=tools))
        self.assertHolds(self.noted(task), later)
        said = self.said()
        self.assertEqual([each for each in (NAME, MARKS['store'], REWORDED, NEWS, value['content'].split('\n')[0]) if each not in said.replace('\\"', '"')], [])
        self.assertTrue(re.search(rf'(?i)\bplan {NUMBER}\b', said))
        return context

    def move(self, context, project):
        self.engine.update_session({'contextId': context, 'projectId': project})

    def said(self, index=-1, read=True):
        """A whole request, its instructions and tools with it; without `read`, all but the calls and what they were answered."""
        asked = {key: value for key, value in self.calls[index].items() if key != 'cancellable'}
        if not read:
            asked = {**asked, 'messages': [{key: value for key, value in message.items() if key != 'tool_calls'} for message in asked['messages'] if message['role'] != 'tool']}
        return json.dumps(asked, ensure_ascii=False)

    def assertGone(self, index=-1, named=False, read=True):
        """Nothing of the plan is in a request; `named`, but for the one line that names it, as the project's other plans are. `read` is `said`'s."""
        said, line = self.said(index, read), f'- plan {NUMBER}: \\"{NAME}\\"'
        self.assertEqual(said.count(line), int(named))
        self.assertNothingOf(said.replace(line, ''))

    def assertNothingOf(self, said, but=()):
        self.assertEqual([each for each in (NAME, self.one, *WORDS) if each in said and each not in but], [])
        self.assertIsNone(re.search(rf'(?i)\bplan {NUMBER}\b', said))

    def assertNamed(self, *plans, index=-1):
        """These plans and no others are named in a request's instructions."""
        said = '\n'.join(str(message['content']) for message in self.calls[index]['messages'] if message['role'] == 'system')
        self.assertEqual(re.findall(r'^- plan \d+: "(.*)"$', said, re.M), list(plans))

    def next(self, context, *replies, tools=ALL_TOOLS, **fields):
        """A further run, which is given no note, no news and no word that earlier ones are left out; its task."""
        task = self.ran(context, *replies, prompt='Go on.', tools=tools, **fields)
        self.assertEqual((self.notes(task), self.news(task), self.left(task)), ([], [], []))
        return task

    def again(self, context, whole):
        """The plan chosen again: its next run's note, and whether that is a whole one, beside none."""
        self.works(context, 'task', 1)
        task = self.ran(context, prompt='Once more.')
        value = self.noted(task)
        self.assertEqual((value['whole'], self.text().count(BEGINS) == 1, self.text().count(NEWS)), (whole, whole, int(not whole)))
        return value

    def compacted(self, context):
        """The session goes on for a while, and is then compacted by hand."""
        self.db.settings.set(MAX_OUTPUT, 200)
        self.ran(context, *(reading(number, size=4000) for number in range(3, 6)), END, tools=ALL_TOOLS)
        self.script.append(answering(*summary(SAYS)))
        self.is_done(self.reach(self.engine.compact(context, SMALL, share=0)['task']['id'], *rec.TERMINAL))

    def moving(self, context, project, reply):
        """A reply as which is asked for the session is moved."""
        def answer(_kwargs):
            self.move(context, project)
            return iter(reply)
        return answer


class MovedTests(LeftCase):
    @twice
    def test_the_next_request_has_nothing_of_it_and_the_names_of_the_new_project(self, restarts):
        for target, named in ((self.other, ('Egret', 'Dunlin')), (None, ())):
            context = self.worked()
            self.move(context, target)
            restarts()
            self.next(context, reading(1), END)
            for index in (0, 1):
                self.assertGone(index)
                self.assertNamed(*named, index=index)
            self.assertEqual(PROJECT_PLANS in [tool['function']['name'] for tool in self.calls[-1]['tools']], target is not None)

    @twice
    def test_a_run_under_way_ends_with_what_it_began_with(self, restarts):
        """Its notes, the names, what it reads and what it is told of a change are the old project's to its end."""
        context = self.worked()
        task = self.ran(context, self.moving(context, self.other, reading(1)), self.after(self.set(1, text='Once more.'), reading(2)),
                        [piece(calls=[call(PROJECT_PLANS, plan=NUMBER, section='Calls')]), done()], END, tools=ALL_TOOLS)
        self.assertIn('Once more.', self.its_news(task)['content'])
        for index in range(4):
            self.assertNamed('Crane', 'Stork', 'Ibis', NAME, index=index)
            self.assertIn(self.noted(task)['content'], self.text(index))
        self.assertIn('Once more.', self.text())
        self.assertIn(MARKS['call'], self.answers(task)[-1])
        restarts()
        self.next(context)
        self.assertGone(read=False)
        self.assertNotIn('Once more.', self.said())
        self.assertIn(MARKS['call'], self.said())  # what it read itself is the conversation's
        self.assertNamed('Egret', 'Dunlin')

    def answers(self, task):
        return [event['content'] for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT)]

    @twice
    def test_a_run_under_way_that_is_summarised_after_the_move(self, restarts):
        context = self.worked()
        room = self.noted(self.ran(context, tools=ALL_TOOLS))['room']
        self.db.settings.set(MAX_OUTPUT, 200)
        self.kept(room['used'] + 800 + 200 + 5000)
        task = self.ran(context, self.moving(context, self.other, reading(2, size=9000)), reading(3, size=14000), summary(SAYS), END, tools=ALL_TOOLS)
        self.assertEqual(len(self.summaries(task['id'])), 1)
        self.assertEqual((self.notes(task)[-1]['planId'], self.notes(task)[-1]['whole']), (self.one, True))
        self.assertHolds(self.notes(task)[-1])
        self.assertNamed('Crane', 'Stork', 'Ibis', NAME)
        self.kept(131072)
        restarts()
        self.next(context)
        self.assertGone()
        self.assertIn(SAYS, self.said())

    @twice
    def test_there_and_back(self, restarts):
        """The move took the plan, how it is sent and the task. Chosen again, its old notes stand again, unless a summary came between."""
        for compacts in (False, True):
            context = self.worked(sent='whole')
            self.move(context, self.other)
            if compacts:
                self.compacted(context)
            self.move(context, self.project)
            restarts()
            session = self.engine.get_session({'contextId': context})
            self.assertEqual([session[key] for key in ('planId', 'planSent', 'planWork')], [None, 'automatic', None])
            self.next(context)
            self.assertGone(named=True)
            self.again(context, compacts)

    @twice
    def test_a_done_task_and_then_a_move(self, restarts):
        """What a run is told of it, in the plan's note or in a sentence alone, is not told after the move."""
        for tools in (ALL_TOOLS, ('kit_read',)):
            context = self.worked()
            self.change(self.one, 1, status='done', result='Kept them.')
            said = self.noted(self.ran(context, tools=tools))['content']
            self.assertIn('is marked done', said)
            self.change(self.one, 2, status='done')
            self.works(context, 'task', 2)  # done before a run of the session began it, and so one it may not take
            self.move(context, self.other)
            restarts()
            self.next(context, tools=tools)
            self.assertGone()
            self.assertNotIn('marked done', self.said())
            self.assertNotIn('Kept them.', self.said())

    def withheld(self, context, *replies, text=REWORDED, tools=ALL_TOOLS):
        """A run whose call waits as its task is reworded, and is then not to run, which goes on with these replies; its task, and what the call was answered."""
        self.db.settings.set('approval.write', 'always')
        task = self.run_on(context, WAITS, tools=tools)
        self.set(1, text=text)()
        item, = self.stored(task['id'])[-1][1]['outcome']['interrupts']
        answered = test_engine.answer(task['id'], [ev.resume_entry(item['id'], payload={'optionId': ONCE})], int(self.task(task['id'])['generation']))
        self.script += [answering(*each) for each in replies or (END,)]
        self.engine.send(rec.with_tasks_agreed(answered, [plan_work.told(each) for each in self.db.plan_work.news(task['id'])], False))
        task, (said,) = self.is_done(self.reach(task['id'], *rec.TERMINAL)), [each for each in self.answers(task) if each.startswith(WHY)]
        self.assertTrue(said.startswith(f'{WHY}\n') and text in said, said)
        return task, said

    def result(self):
        """What the last request has of it."""
        found, = [message['content'] for message in self.calls[-1]['messages'] if message['role'] == 'tool' and message['content'].startswith(WHY)]
        return found

    @twice
    def test_the_words_of_a_task_in_the_result_of_a_call_that_was_not_made(self, restarts):
        """Do Not Run tells the agent the task as it is then. That goes by the rule of the notes too; that the call was not made, and why, stays."""
        self.long()
        context = self.on('task', 1)
        _task, whole = self.withheld(context)
        self.assertEqual(self.result(), whole)
        self.ran(context, tools=ALL_TOOLS)
        self.assertEqual(self.result(), whole)  # a later run on the same plan
        self.next(context, tools=('kit_read',))
        self.assertGone()
        self.assertEqual(self.result(), WHY)
        self.works(context, plan=self.plan(self.project, 'Two', '# Two\n', ['Other']))
        self.ran(context, tools=ALL_TOOLS)
        self.assertEqual((self.result(), REWORDED in self.said()), (WHY, False))
        self.move(context, self.other)
        restarts()
        self.next(context)
        self.assertGone()
        self.assertEqual(self.result(), WHY)
        self.move(context, self.project)
        self.works(context, 'task', 1)
        self.ran(context, tools=ALL_TOOLS)
        self.assertEqual(self.result(), whole)
        self.move(context, self.other)
        self.compacted(context)
        self.assertIn(WHY, self.said())
        self.assertGone()  # nor is the model told that writes the summary

    def test_a_run_with_the_switch_off_that_was_told_them(self):
        """They are that run's alone: a later one is told of the task by its own note, or not at all."""
        self.long()
        context, off = self.on('task', 1), ('kit_read', 'kit_write')
        self.withheld(context, tools=off)
        self.next(context, tools=off)
        self.assertGone()
        self.assertEqual(self.result(), WHY)
        value = self.noted(self.ran(context, tools=ALL_TOOLS))
        self.assertEqual((self.result(), REWORDED in value['content'], self.said().count(REWORDED)), (WHY, True, 1))

    def test_the_model_that_summarises_the_run_s_own_work_is_not_told_them(self):
        self.db.settings.set(MAX_OUTPUT, 200)
        context = self.worked()
        room = self.noted(self.ran(context, tools=ALL_TOOLS))['room']
        self.kept(room['used'] - room['notes'] + 2000 + 200 + 14300)
        task, _said = self.withheld(context, *(reading(number, size=20000) for number in range(5, 8)), summary(SAYS), END, text='Keep all of them.')
        writer, = [index for index, asked in enumerate(self.calls) if not asked.get('tools')]
        self.assertEqual((len(self.summaries(task['id'])), writer), (1, len(self.calls) - 2))
        self.assertIn(WHY, self.said(writer))
        self.assertGone(writer)
        self.assertNotIn('Keep all of them.', self.said(writer))
        self.assertHolds(self.notes(task)[-1])
        self.assertIn('\nKeep all of them.\n', self.notes(task)[-1]['content'])

    @twice
    def test_the_line_of_a_read_that_was_trimmed(self, restarts):
        """It names the plan and the call that reads it again only to a run that can."""
        self.db.settings.set(MAX_OUTPUT, 200)
        self.kept(131072)
        self.long(LONG.replace(words(900, 'call'), words(9000, 'call')))
        context = self.on('task', 1)
        self.ran(context, *([piece(calls=[call(PROJECT_PLANS, plan=NUMBER, section=name)]), done()] for name in ('Calls', 'Last')), END, tools=ALL_TOOLS)
        room = self.noted(self.ran(context, tools=ALL_TOOLS))['room']
        self.kept(room['used'] + 200 + 4500)
        trimmed, = self.trims(self.ran(context, reading(1, size=8000), reading(2, size=12000), reading(3), END, tools=ALL_TOOLS))
        first, second = lines = [each['content'] for each in trimmed['results']]
        self.assertIn(f'of plan {NUMBER}, version 1: section "#calls" and section "#last". To read one again: project_plans {{"plan": {NUMBER}', first)
        self.assertEqual(second, trimming.PLAN_LEFT)
        self.kept(131072)

        def there():
            return [message['content'] for message in self.calls[-1]['messages'] if message['role'] == 'tool' and message['content'] in (*lines, trimming.PLAN_GONE)]
        self.ran(context, tools=ALL_TOOLS)
        self.assertEqual(there(), lines)
        self.next(context, tools=('kit_read',))
        self.assertEqual(there(), [trimming.PLAN_GONE] * 2)
        self.move(context, self.other)
        restarts()
        self.next(context)
        self.assertEqual(there(), [trimming.PLAN_GONE] * 2)
        self.assertGone(read=False)
        self.assertEqual([each for each in (first, second, f'plan {NUMBER}') if each in self.said()], [])
        self.move(context, self.project)
        self.ran(context, tools=ALL_TOOLS)
        self.assertEqual(there(), lines)
        self.move(context, self.other)
        self.compacted(context)
        said = self.said()
        self.assertEqual((said.count(trimming.PLAN_GONE), first[:40] in said, second in said), (2, False, False))


class WorksOnTests(LeftCase):
    @twice
    def test_another_plan_none_and_back(self, restarts):
        context = self.worked()
        two = self.plan(self.project, 'Two', '# Two\n\nOther text.\n', ['Other'])
        self.works(context, plan=two)
        restarts()
        value = self.noted(self.ran(context, prompt='Go on.', tools=ALL_TOOLS))
        self.assertEqual((value['planId'], value['whole'], self.text().count(BEGINS)), (two, True, 1))
        self.assertEqual([each for each in (*MARKS.values(), TASK, REWORDED, NEWS) if each in self.said()], [])
        self.assertEqual(self.said().count(NAME), 1)  # among the names
        self.engine.update_session({'contextId': context, 'planId': None})
        self.next(context)
        self.assertGone(named=True)
        self.assertNotIn('Other text.', self.said())
        self.again(context, False)

    @twice
    def test_deleted(self, restarts):
        context = self.worked()
        self.engine.delete_project_plan({'id': self.one})
        restarts()
        self.next(context)
        self.assertGone()
        self.assertNamed('Crane', 'Stork', 'Ibis')

    @twice
    def test_finished(self, restarts):
        context, task = self.worked(), self.on('task', 2)
        self.ran(task)
        self.engine.update_session({'contextId': context, 'planWork': None})
        self.engine.put_project_plan({'id': self.one, 'finished': True})
        restarts()
        value = self.noted(self.ran(context, prompt='Go on.'))
        self.assertIn('which is marked finished', value['content'])
        self.assertEqual(self.text().count(BEGINS), 3)
        self.assertNamed('Crane', 'Stork', 'Ibis')
        self.calls.clear()
        with self.assertRaises(ProjectPlanRefusedError):
            self.sent(agent_params('Go on.', rec.target('a41d', 'small'), tools=list(ALL_TOOLS), context_id=task))
        self.assertEqual(self.calls, [])

    @twice
    def test_the_switch_off_and_on(self, restarts):
        context = self.worked()
        restarts()
        self.next(context, tools=('kit_read',))
        self.assertGone()
        self.assertNamed()
        self.again(context, False)


class SummaryTests(LeftCase):
    """Of a session that was summarised and then moved, the summary's own words are all there is."""

    def assertLeft(self, context, restarts):
        self.move(context, self.other)
        restarts()
        self.kept(131072)
        self.next(context)
        self.assertGone()
        self.assertIn(SAYS, self.said())
        self.assertNamed('Egret', 'Dunlin')

    @twice
    def test_by_hand(self, restarts):
        context = self.worked()
        self.compacted(context)
        self.assertLeft(context, restarts)

    @twice
    def test_by_itself_before_a_run_s_first_request_and_in_its_middle(self, restarts):
        self.db.settings.set(MAX_OUTPUT, 200)
        for middle in (False, True):
            self.kept(131072)
            self.db.settings.set(AUTOCOMPACT, False)
            context = self.on('task', 1)
            self.at_work(self.set(1, text=REWORDED), context=context, replies=(reading(2, size=8000), END))
            room = self.noted(self.ran(context, reading(3, size=8000), END, tools=ALL_TOOLS))['room']
            used = room['used'] - room['notes'] + 2000
            if middle:
                self.kept(used + 200 + 14300)
                replies = (*(reading(number, size=20000) for number in range(5, 8)), summary(SAYS), END)
            else:
                self.db.settings.set(AUTOCOMPACT, True)
                self.kept((used + 200) * 100 // 85)
                replies = summary(SAYS), END
            task = self.ran(context, *replies, tools=ALL_TOOLS)
            self.assertEqual((len(self.summaries(task['id'])), len(self.notes(task)), self.script), (1, 1 + middle, []))
            self.assertHolds(self.notes(task)[-1])
            self.assertLeft(context, restarts)
            self.change(self.one, 1, text=TASK)


class AskedTests(LeftCase):
    """What the moved session can still ask for."""

    def open(self):
        self.kit['kit_big'] = Big()
        return super().open()

    def results(self, task, name):
        """What each call of a tool was answered."""
        calls = {event['toolCallId'] for event in self.stored_of(task['id'], ev.TOOL_CALL_START) if event['toolCallName'] == name}
        return [event['content'] for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT) if event['toolCallId'] in calls]

    @twice
    def test_no_stored_result_gives_a_word_of_it(self, restarts):
        """A session that was given the plan, read it, had its results trimmed and was compacted: every handle there is in it, and the ids of the calls that read of the plan."""
        tools = (*ALL_TOOLS, 'kit_big', READ_RESULT)
        self.db.settings.set(MAX_OUTPUT, 200)
        self.kept(131072)
        context = self.worked(tools=tools)
        reads = [[piece(calls=[call(PROJECT_PLANS, plan=NUMBER, section=name)]), done()] for name in ('Calls', 'Last')]
        read = self.ran(context, *reads, *keys(4), END, tools=tools)
        room = self.noted(self.ran(context, tools=tools))['room']
        self.kept(room['used'] - 2500)
        trimmed = [each for _number in range(3) for task in (self.ran(context, reading(7, size=4000), END, tools=tools),)
                   for event in self.trims(task) for each in event['results']]
        self.assertTrue([each for each in trimmed if each.get('handle')])
        self.kept(131072)
        self.compacted(context)
        self.assertEqual(self.engine.move_effects({'contextId': context, 'projectId': self.other})['plan'], {'id': self.one, 'number': NUMBER, 'name': NAME})
        self.move(context, self.other)
        restarts()
        self.next(context, tools=tools)
        self.assertGone()
        self.db.settings.set('agent.max_result_tokens', 1200)
        with self.db._get_conn() as conn:
            handles = [row[0] for row in conn.execute('SELECT name FROM artifacts WHERE session_id=? AND name IS NOT NULL', (context,))]
        self.assertGreaterEqual(len(handles), 4)
        for handle in handles:
            self.assertNothingOf(self.page_all(context, handle, tools))
        self.db.settings.clear('agent.max_result_tokens')
        others = ['text#99', *(event['toolCallId'] for event in self.stored_of(read['id'], ev.TOOL_CALL_RESULT)), self.one]
        task = self.next(context, [piece(calls=[call(READ_RESULT, result={'ref': each}) for each in others]), done()], END, tools=tools)
        answers = self.results(task, READ_RESULT)
        self.assertEqual(len(answers), len(others))
        for given in answers:
            self.assertNothingOf(given, but=(self.one,))  # the id it was asked for, said back
            self.assertLess(len(given), 200)

    def page_all(self, context, handle, tools):
        """All that `read_result` gives of a stored result of `kit_big`, page by page, in runs of the session."""
        said, offset = [], 0
        while offset is not None and len(said) < 20:
            task = self.next(context, [piece(calls=[call(READ_RESULT, result={'ref': handle}, offset=offset)]), done()], END, tools=tools)
            given, = self.results(task, READ_RESULT)
            said.append(given)
            following = re.search(r'again with offset (\d+) to go on', given)
            offset = int(following.group(1)) if following else None
        self.assertIsNone(offset)
        self.assertGreater(len(said), 1)
        self.assertIn('line 129', said[-1])
        return '\n'.join(said)

    @twice
    def test_the_tools_never_give_or_change_the_old_plan(self, restarts):
        """A number is the project's own: plan 4 is none there, and then the new project's."""
        ask = {'plan': NUMBER}, {'plan': NAME}, {'plan': NUMBER, 'section': 'Store'}, {'plan': NUMBER, 'task': 1}, {'plan': NUMBER, 'version': 1}
        context = self.worked()
        self.db.settings.set('agent.max_result_tokens', 1200)  # so that the section comes in pages
        read = self.ran(context, [piece(calls=[call(PROJECT_PLANS, plan=NUMBER, section='Last')]), done()], END, tools=ALL_TOOLS)
        self.db.settings.clear('agent.max_result_tokens')
        cursor = re.search(r'"cursor": ?"([^"]+)"', self.results(read, PROJECT_PLANS)[0]).group(1)
        self.move(context, self.other)
        restarts()
        before = self.text_of(self.one), self.tasks_of(self.one)
        reads = [piece(calls=[call(PROJECT_PLANS, **each) for each in (*ask, {'cursor': cursor}, {'finished': False})]), done()]
        writes = [piece(calls=[call(WRITE_PROJECT_PLAN, plan=NUMBER, section='Store', content='## Store\n\nMine.\n'),
                               call(UPDATE_PROJECT_TASKS, plan=NUMBER, changes=[{'task': 1, 'status': 'done'}])]), done()]
        task = self.next(context, reads, writes, END)
        *refused, listed = self.results(task, PROJECT_PLANS)
        refused += [*self.results(task, WRITE_PROJECT_PLAN), *self.results(task, UPDATE_PROJECT_TASKS)]
        self.assertEqual(len(refused), 8)
        for given in refused:
            self.assertRegex(given, r'^There is no plan (4|.*Heron .*) in this project\.')  # as it was asked for, and nothing else
            self.assertEqual([each for each in (self.one, *WORDS) if each in given], [])
        self.assertNothingOf(listed)
        self.assertIn('Egret', listed)
        self.plan(self.other, 'Third')
        self.plan(self.other, 'Fourth', '# Fourth\n\n## Store\n\nA shop.\n', ['Open it.'])
        task = self.next(context, reads, END)
        by_number, by_name, section, one, _version, old, _listed = self.results(task, PROJECT_PLANS)
        self.assertTrue('Fourth' in by_number and 'A shop.' in section and 'Open it.' in one)
        self.assertIn('There is no plan', by_name)
        self.assertIn('This cursor is none that project_plans gave here', old)
        for given in (by_number, section, one, _version, old):
            self.assertEqual([each for each in (NAME, self.one, *WORDS) if each in given], [])
        self.assertEqual((self.text_of(self.one), self.tasks_of(self.one)), before)


class OthersTests(LeftCase):
    def test_a_sub_agent_handed_the_work_is_told_the_names_and_given_no_note_and_no_news(self):
        """It reads the task itself, also as that is changed while it works; its parent reads its answer."""
        sees = [piece(calls=[call(PROJECT_PLANS, plan=NUMBER, task=1)]), done()]
        self.child('Do task 1.', answering(*reading(1)), self.after(self.set(1, text=REWORDED), sees), answering(piece('Task 1 is done.'), done()))
        task = self.ran(self.on('task', 1), [piece(calls=[spawn('Do task 1.', name='a')]), done()], [piece(calls=[wait('a', seconds=30)]), done()], END,
                        tools=('spawn_agent', 'wait_agent', *ALL_TOOLS))
        asked = [json.dumps(each['messages'], ensure_ascii=False) for each in self.asked['Do task 1.']]
        self.assertEqual(len(asked), 3)
        for said in asked:
            self.assertEqual(said.count(f'- plan {NUMBER}: \\"{NAME}\\"'), 1)
            self.assertEqual([part for part in (BEGINS, NEWS, *MARKS.values()) if part in said], [])
        self.assertEqual([REWORDED in said for said in asked], [False, False, True])
        self.assertEqual((len(self.notes(task)), len(self.news(task))), (1, 1))
        self.assertIn('Task 1 is done.', self.said())

    @twice
    def test_neither_form_of_an_export_holds_a_word_of_a_note(self, restarts):
        context = self.worked()
        self.change(self.one, 1, status='done')
        self.ran(context)
        for moves in (False, True):
            if moves:
                self.move(context, self.other)
                restarts()
            for form in ('markdown', 'json'):
                made = self.engine.export_session({'contextId': context, 'format': form})
                text = read_whole(self.engine, made['artifactId'])[0].decode()
                self.assertIn('Do it.', text)
                self.assertNothingOf(text)
                self.assertNotIn('marked done', text)


class ReaderTests(LeftCase, DoorCase):
    """Who reads the log of a session that was given a note, news and a word of what was left out, and was moved since."""
    mode = 'in-process'

    def test_a_program_an_agent_started_an_outside_client_and_a_command_the_person_typed(self):
        context = self.on('task', 1)
        first, _value = self.at_work(self.set(1, text=REWORDED), self.put_now(store='shop'), context=context)
        self.kept(8192)
        self.db.settings.set(MAX_OUTPUT, 200)
        second = self.ran(context, tools=ALL_TOOLS)
        self.assertEqual(len(self.left(second)), 1)
        self.move(context, self.other)
        self.kept(131072)
        third = self.next(context)
        runs, events = [each['id'] for each in (first, second, third)], {ev.PROJECT_NOTE: 2, ev.PROJECT_NEWS: 1, ev.PROJECT_NOTES_LEFT: 1}
        command = self.client('command')
        self.marked = True
        marked = self.client('command')
        self.marked = False
        for client, told in ((command, True), (marked, False)):
            items: list = []
            for run in runs:
                client.subscribe_events({'taskId': run}, items.append, lambda _reason: None)
            until(lambda items=items: sum(ev.RUN_FINISHED in json.dumps(item) for item in items) == len(runs), WAIT)
            for number, read in enumerate(([client.read_events({'taskId': run}) for run in runs], client.read_session({'contextId': context}), items)):
                with self.subTest(told=told, number=number):
                    said = json.dumps(read, ensure_ascii=False)
                    for name, count in events.items():
                        self.assertGreaterEqual(said.count(f'"{name}"'), count)
                    there = [each for each in (self.one, BEGINS, NEWS, MARKS['store'], REWORDED, NAME) if each in said.replace('\\"', '"')]
                    self.assertEqual(len(there), 6 if told else 0, there)
            rest = [client.get_session({'contextId': context}), client.session_context({'contextId': context}), client.list_tasks({'contextId': context})]
            self.assertEqual([each for each in (BEGINS, NEWS, MARKS['store'], REWORDED) if each in json.dumps(rest)], [])
            with self.assertRaises(EngineError):
                client.run_instructions({'contextId': context})
        door = self.door()
        door.ask('initialize', {'protocolVersion': '2025-11-25', 'capabilities': {}, 'clientInfo': {'name': 'outside', 'version': '1'}})
        for method, params in (('events/read', {'taskId': runs[0]}), ('sessions/read', {'contextId': context}), ('runs/instructions', {'contextId': context})):
            answered = door.ask(method, params)
            self.assertIn('error', answered)
            self.assertNothingOf(json.dumps(answered, ensure_ascii=False))


class OutsideTests(Plans, test_mcp_agent_runs.Case):
    """An outside client, through the door of `mcp/`, beside a person's project with a plan that a session was given."""

    def test_an_agent_it_starts_and_all_it_may_read_have_nothing_of_it(self):
        """The agent works in the folder of that project."""
        project = self.engine.put_project({'name': 'Heron', 'folder': self.work})['project']['id']
        plan, context = self.plan(project, NAME, LONG, [TASK]), str(uuid.uuid4())
        self.db.runs.create_session(context, 'agent', 'A')
        self.engine.update_session({'contextId': context, 'projectId': project, 'planId': plan})
        mine = self.run_agent([piece('Done.'), done()], tools=[PROJECT_PLANS], context_id=context)
        self.assertIn(BEGINS, json.dumps(self.calls[-1]['messages']))
        self.allow(self.agent(tools=['kit_read', PROJECT_PLANS]))
        client = self.client()
        self.script += [answering(piece(calls=[call(PROJECT_PLANS, plan=1)]), done()), answering(piece('Done.'), done())]
        self.calls.clear()
        made = self.run_it(client)
        others = [client.tool(name, arguments) for name, arguments in (('wait_agent_run', {'runId': mine['id']}), ('stop_agent_run', {'runId': mine['id']}),
                                                                       (PROJECT_PLANS, {'plan': 1}), ('read_result', {'result': {'ref': 'text#1'}}))]
        for answered in others:
            self.assertTrue('error' in answered or answered['result']['isError'], answered)
        self.assertEqual((len(self.calls), made['structuredContent']['state']), (2, 'completed'))
        asked = [[each['messages'], each['tools']] for each in self.calls]
        for said in (asked, [made, *others, client.result('tools/list')]):
            self.assertEqual([each for each in (NAME, plan, project, *WORDS) if each in json.dumps(said, ensure_ascii=False)], [])
        self.assertEqual({run['id'] for run in self.agents_runs() if ev.PROJECT_NOTE in [event['name'] for event in self.stored_of(run['id'], ev.CUSTOM)]}, {mine['id']})


class EffectsTests(LeftCase):
    """What the question before a move is asked with (`sessions/moveEffects`)."""

    def effects(self, project, **named):
        found = self.engine.move_effects({**named, 'projectId': project})
        return found['toldOfPlans'], *(None if found[side] is None else found[side]['plans'] for side in ('from', 'to')), (found.get('plan') or {}).get('name')

    def test_by_the_session_s_switch_and_with_the_plans_that_are_not_finished(self):
        context = self.worked()

        def switched(*tools):
            self.engine.update_session({'contextId': context, 'settings': {'request': {'tools': list(tools)}}})
        switched(PROJECT_PLANS)
        self.assertEqual(self.effects(self.other, contextId=context), (True, 4, 2, NAME))
        self.engine.put_project_plan({'id': self.one, 'finished': True})
        self.assertEqual(self.effects(None, contextId=context), (True, 3, None, NAME))
        for tools, told in ((['kit_read'], False), ([PROJECT_PLANS], True)):
            switched(*tools)
            self.assertEqual(self.effects(self.other, contextId=context), (told, 3, 2, NAME))
        self.move(context, self.other)
        self.assertEqual(self.effects(self.project, contextId=context), (True, 2, 3, None))

    def given(self, context):
        """Whether the plan it works on was given to a run of it, and whether its next one is told of it."""
        found = self.engine.move_effects({'contextId': context, 'projectId': self.other})
        return found['planWasGiven'], found['toldOfPlans']

    def test_whether_a_run_of_the_session_was_given_that_very_plan(self):
        self.long()
        two = self.plan(self.project, 'Two', '# Two\n', ['Other'])
        chosen, context = {'settings': {'request': {'tools': [PROJECT_PLANS]}}}, self.on('task', 1)
        self.engine.update_session({'contextId': context, **chosen})
        self.assertEqual(self.given(context), (False, True))
        self.ran(context)
        self.assertEqual(self.given(context), (True, True))
        self.works(context, plan=two)  # chosen after the last run, and another was given before
        self.assertEqual(self.given(context), (False, True))
        self.works(context, 'task', 1)
        self.assertEqual(self.given(context), (True, True))
        other = self.on('task', 1)  # whose runs have the switch off, one under way among them, and which is switched on since
        self.engine.update_session({'contextId': other, **chosen})
        seen = []

        def looks(_kwargs):
            seen.append((*self.given(other), self.engine.move_effects({'contextId': other, 'projectId': None})['unfinished']))
            return iter(END)
        self.ran(other, looks, tools=('kit_read',))
        self.assertEqual((seen, self.given(other)), ([(False, True, True)], (False, True)))
        self.change(self.one, 1, status='done')
        self.assertIsNotNone(self.noted(self.ran(other, tools=('kit_read',))))  # the sentence alone, which names no plan
        self.assertEqual(self.given(other), (False, True))
        self.ran(other)
        self.assertEqual(self.given(other), (True, True))
        self.engine.update_session({'contextId': other, 'planId': None})
        self.assertEqual(self.given(other), (False, True))

    def test_a_draft_and_a_chat(self):
        for mode, tools, told in (('agent', [PROJECT_PLANS], True), ('agent', ['kit_read'], False), ('chat', [PROJECT_PLANS], False)):
            with self.subTest(mode=mode, tools=tools):
                draft = str(uuid.uuid4())
                self.engine.save_draft({'draft': {'id': draft, 'mode': mode, 'text': 'x', 'revision': 1, 'projectId': self.project, 'settings': {'tools': tools}}})
                self.assertEqual(self.effects(self.other, draftId=draft), (told, 4, 2, None))
                if mode == 'agent':
                    self.engine.save_draft({'draft': {'id': draft, 'mode': mode, 'text': 'x', 'revision': 2, 'projectId': self.project, 'planId': self.one, 'settings': {'tools': tools}}})
                    self.assertEqual(self.effects(self.other, draftId=draft)[3], NAME)
                    self.assertFalse(self.engine.move_effects({'draftId': draft, 'projectId': self.other})['planWasGiven'])
        chat = str(uuid.uuid4())
        self.db.runs.create_session(chat, 'chat', 'A chat')
        self.assertEqual(self.effects(self.other, contextId=chat), (False, None, 2, None))


class RecipeTests(Plans, RecipeAgentCase):
    def test_a_recipe_s_session_is_told_of_no_plans(self):
        project, context = self.engine.put_project({'name': 'Heron'})['project']['id'], str(uuid.uuid4())
        self.plan(project, NAME)
        self.run_recipe(for_agent(), [piece('Tidied.'), done()], context_id=context)
        found = self.engine.move_effects({'contextId': context, 'projectId': project})
        self.assertEqual((found['kind'], found['toldOfPlans'], found['to']['plans']), ('agent', False, 1))


if __name__ == '__main__':
    unittest.main()
