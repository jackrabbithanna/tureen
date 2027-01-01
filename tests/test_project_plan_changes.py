"""The two tools that change a project's plans (`tools.project_plan_changes`, step 25, WP-466): each form of each call and what refuses it, what is asked and what one yes
covers, a status that is never asked about, a result that is left out where nobody allowed it, who has the tools, and what the person and the model are told. Scripted
models only. No host and no display."""
import json
import threading
import unittest
import uuid
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

from src.agent import loop, presets
from src.agent.request import send_params
from src.cli import approver, runner
from src.engine import engine as engine_module
from src.engine import events as ev
from src.engine import own
from src.engine import records as rec
from src.engine.errors import EngineError
from src.plan_sections import Sections
from src.project_plan_store import MOST_PLANS, PlanBusy
from src.run_store import MOST_DOCUMENT_BYTES
from src.run_words import plan_change_lines, plan_task_lines, project_plan_words
from src.settings_policy import PLAN_FIRST, PROJECT_PLANS_ASKING
from src.tools import executor, policy
from src.tools import project_plan_changes as changing
from src.tools.plan_looks import PlanLooks
from src.tools.plan_looks import place as changed_place
from src.tools.types import (NEVER_OUTSIDE, PLAN_CHANGES, PLAN_GIVEN, PROJECT_PLANS, UPDATE_PROJECT_TASKS, WRITE, WRITE_PROJECT_PLAN, Caller, PlanChange, Risk,
                             ToolContext, ToolError)
from test_agent_loop import TARGET
from test_agent_subagents import SubagentCase, spawn, wait
from test_chat_run import answering, call, done, piece
from test_project_plans_tool import TEXT, Plans
from test_tool_policy import ALWAYS, NEVER, ONCE_PER_RUN, settings

END = [piece('Done.'), done()]
ONCE, RUN, NO = policy.ALLOW_ONCE, policy.ALLOW_RUN, policy.REJECT_ONCE
MORE = TEXT.replace('Tables.', 'More tables.')
BIDI = '\u202e'


def write(**arguments):
    return [piece(calls=[call(WRITE_PROJECT_PLAN, **arguments)]), done()]


def see(*plans):
    """A reply that reads each plan (`1` for none): its document and its tasks, short as they are here."""
    return [piece(calls=[call(PROJECT_PLANS, plan=plan) for plan in plans or (1,)]), done()]


def tasks(*changes, plan=1):
    return [piece(calls=[call(UPDATE_PROJECT_TASKS, plan=plan, changes=list(changes))]), done()]


class Case(Plans, SubagentCase):
    def setUp(self):
        super().setUp()
        self.project = self.engine.put_project({'name': 'Heron'})['project']['id']

    def after(self, change, reply):
        """A reply before which the person changes something."""
        def answer(_kwargs):
            self.engine.write(change)
            return iter(reply)
        return answer

    def text_of(self, plan_id):
        found = self.db.project_plans.version(plan_id)
        return None if found is None else found['text']

    def tasks_of(self, plan_id):
        return [(task['number'], task['text'], task['status']) for task in self.db.project_tasks.tasks(plan_id)]

    def go_on(self, *replies, **fields):
        """An agent's run in the project; a reply is its chunks, or a function that gives them as it is asked for."""
        self.script += [each if callable(each) else answering(*each) for each in replies]
        return self.run_agent(**{'tools': [PROJECT_PLANS, 'kit_read', 'kit_write'], 'project_id': self.project, **fields})

    def said(self, task):
        """What each call was answered, but for those that read a plan."""
        names = {event['toolCallId']: event['toolCallName'] for event in self.stored_of(task['id'], ev.TOOL_CALL_START)}
        return [event['content'] for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT) if names[event['toolCallId']] != PROJECT_PLANS]

    def looks_now(self):
        """Every plan of the project as one that has read all of it knows it."""
        gave = []
        for plan in self.db.project_plans.plans(self.project):
            text = self.text_of(plan['id'])
            there, out = self.db.project_tasks.both(plan['id'])
            gave.append({'plan': plan['id'], 'project': self.project, 'version': (plan['newest'] or {}).get('version'), 'tasks': [
                {**{key: task[key] for key in ('number', 'revision', 'state')}, 'whole': True} for task in there + out],
                **({} if text is None else {'document': {'from': 0, 'to': len(text), 'of': len(text)}})})
        return PlanLooks(gave)

    def question(self, task):
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED, self.said(task))
        item = self.asked_of(task)
        return item['message'], item['metadata'][ev.TUREEN]

    def asked_of(self, task):
        item, = self.closing(task['id'])['outcome']['interrupts']
        return item

    def finished(self, task):
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        return self.said(task)


class FormTests(Case):
    """The tools as the executor calls them, for a run that is there and may do all."""

    def setUp(self):
        super().setUp()
        self.run_id = self.run_agent(END, tools=[], project_id=self.project)['id']
        with self.db._get_conn() as conn:  # at work, so that it can hold a task
            conn.execute("UPDATE runs SET state='TASK_STATE_WORKING' WHERE id=?", (self.run_id,))
            conn.commit()
        self.one = self.plan(self.project, 'One', TEXT)

    def result(self, name, arguments, **more):
        tool = self.runtime.context.tools.get(name)
        ctx = ToolContext(run_id=self.run_id, session_id=self.db.runs.get_run(self.run_id)['session_id'], caller=Caller('a41d', 'one', True, 32768), result_bytes=8192,
                          plan_looks=self.looks_now)
        ctx = replace(ctx, risk=tool.risk(arguments, ctx), **more)
        self.risk = ctx.risk
        return tool.run(arguments, ctx, None)

    def wrote(self, **arguments):
        found = self.result(WRITE_PROJECT_PLAN, arguments)
        self.assertIsNone(found.error)
        self.facts = (found.facts or {}).get(PLAN_GIVEN)
        return found.summary

    def did(self, *changes, plan=1, **more):
        found = self.result(UPDATE_PROJECT_TASKS, {'plan': plan, 'changes': list(changes)}, **more)
        self.assertIsNone(found.error)
        self.facts = (found.facts or {}).get(PLAN_GIVEN)
        return found.summary

    def refused(self, name, words, **arguments):
        before = (self.text_of(self.one), self.tasks_of(self.one), len(self.db.project_plans.plans(self.project)))
        with self.assertRaises(ToolError) as caught:
            self.result(name, arguments)
        said = str(caught.exception)
        self.assertIn(words, said)
        self.assertEqual((self.text_of(self.one), self.tasks_of(self.one), len(self.db.project_plans.plans(self.project))), before)
        return said

    def test_the_whole_a_section_a_new_one_a_passage_and_one_taken_out(self):
        self.assertEqual(self.wrote(plan=1, section='Store', content='## Store\n\nOne table.\n'),
                         'Done: the document of plan 1 "One" is changed. It is kept as version 2, which the user has not approved yet. Do not send this change again.')
        self.assertEqual(self.text_of(self.one), '# Release\n\nWhat it is for.\n\n## Store\n\nOne table.\n\n## Calls\n\nCalls of the engine.\n\n### Tests\n\nOf the calls.\n')
        self.assertEqual((self.facts['version'], self.facts['wrote']), (2, {'form': 'section', 'before': 1, 'place': changed_place(TEXT, self.text_of(self.one))}))
        given, = self.facts['sections']
        sections = Sections(self.text_of(self.one))
        self.assertEqual(given['text'], sections.fingerprint(sections.named('store')))
        self.wrote(plan='one', after='Store', content='## Order\n\nFirst this.')
        self.assertIn('One table.\n\n## Order\n\nFirst this.\n\n## Calls\n', self.text_of(self.one))
        self.wrote(plan='1', section='', content='', old_text='First this.', new_text='First that.')
        self.assertIn('First that.', self.text_of(self.one))
        self.assertNotIn('sections', self.facts)
        self.wrote(plan=1, section='#order', content='')
        self.assertEqual(self.text_of(self.one).count('Order'), 0)
        self.wrote(plan=1, section='Calls > Tests', content='')
        self.assertTrue(self.text_of(self.one).endswith('Calls of the engine.\n'))
        self.wrote(plan=1, after='Calls', content='## Last\n\nEnd.')
        self.assertTrue(self.text_of(self.one).endswith('Calls of the engine.\n\n## Last\n\nEnd.\n'))
        self.wrote(plan=1, section='#', content='# Release 2\n\nWhy.')
        self.assertTrue(self.text_of(self.one).startswith('# Release 2\n\nWhy.\n\n## Store\n'), self.text_of(self.one))
        self.assertEqual(self.wrote(plan=1, content='# All\n'), 'Done: the document of plan 1 "One" is changed. It is kept as version 9, which the user has not approved yet. Do not send this change again.')
        self.assertEqual(self.facts['document'], {'from': 0, 'to': 6, 'of': 6})
        self.assertIn('says that already', self.wrote(plan=1, content='# All\n'))
        self.assertEqual(self.risk.risk_class, 'read')
        self.assertEqual(self.wrote(plan=1, section='All', content=''), 'The document of plan 1 "One" is cleared, in version 10.')
        row = self.db.project_plans.get(self.one)['versions'][0]
        self.assertEqual((row['author'], row['run_id'], row['seen']), ('agent', self.run_id, False))

    def test_what_a_small_model_tripped_on_is_said_in_words_that_lead_on(self):
        """Measured with two small models (WP-466): one gave a passage with its section seven times and was told the four forms each time, took the answer of a write
        for a refusal, and gave plan and new_plan together; the other wrote a section with a heading of another level."""
        for place in ({'after': 'Calls'}, {'section': 'Store', 'after': 'Calls'}):
            said = self.refused(WRITE_PROJECT_PLAN, 'Leave after out: give plan, old_text and new_text.', plan=1, **place, old_text='Tables.', new_text='One table.')
            self.assertNotIn('Give one form of change', said)
        # A passage with its section is looked for there alone: what is twice in the document and once in the section is changed.
        self.refused(WRITE_PROJECT_PLAN, '2 times (at lines 9, 17)', plan=1, old_text='### Tests', new_text='### Checks')
        said = self.refused(WRITE_PROJECT_PLAN, 'old_text is in section "Release" 2 times (at lines 9, 17), and it must be there once.', plan=1, section='Release',
                            old_text='### Tests', new_text='### Checks')
        self.refused(WRITE_PROJECT_PLAN, 'old_text is not in section "Release > Calls" of the newest version.', plan=1, section='Calls', old_text='Tables.', new_text='x')
        self.refused(WRITE_PROJECT_PLAN, 'has no section "Nowhere"', plan=1, section='Nowhere', old_text='Tables.', new_text='x')
        self.refused(WRITE_PROJECT_PLAN, 'are the same', plan=1, section='Store', old_text='Tables.', new_text='Tables.')
        before = self.text_of(self.one)
        self.assertIn('kept as version 2', self.wrote(plan=1, section='Calls', old_text='### Tests', new_text='### Checks'))
        self.assertEqual(self.text_of(self.one), before.replace('Calls of the engine.\n\n### Tests', 'Calls of the engine.\n\n### Checks'))
        self.assertEqual(self.text_of(self.one).count('### Tests'), 1)
        self.assertIn('kept as version 3', self.wrote(plan=1, section='', old_text='Tables.', new_text='One table.'))  # an empty section says nothing
        self.db.project_plans.write(self.one, lambda _newest: before, 'person')
        said = self.refused(WRITE_PROJECT_PLAN, 'Give plan or new_plan, not both', plan=1, new_plan='Two', content='# Two\n')
        self.assertIn('new_plan alone to make one', said)
        self.assertIn('as in "## Store"', self.refused(WRITE_PROJECT_PLAN, 'must begin with the heading', plan=1, section='Store', content='No heading.'))
        self.assertIn('as in "## Tests"', self.refused(WRITE_PROJECT_PLAN, 'must begin with the heading', plan=1, after='Store', content='No heading.'))
        said = self.wrote(plan=1, section='Store', content='# Store\n\nOne table.\n')
        self.assertTrue(said.startswith('Done: the document of plan 1 "One" is changed. It is kept as version 5, which the user has not approved yet.'), said)
        self.assertTrue(said.endswith('\n\nBut the heading of the section was of level 2 and is of level 1 now: "# Store". If that was not meant, write the section once more '
                                      'with "## Store" as its first line.'), said)
        self.assertNotIn('Do not send this change again', said)
        said = self.wrote(plan=1, section='Store', content='# Store\n\nTwo tables.\n')
        self.assertNotIn('level', said)
        self.assertTrue(said.endswith('Do not send this change again.'), said)
        self.assertTrue(self.wrote(new_plan='Two', content='# Two\n').startswith('Done: plan 2 "Two" is made. Its document is kept as version 1, which the user has not approved yet.'))

    def test_what_a_document_s_call_is_refused_for(self):
        said = self.refused(WRITE_PROJECT_PLAN, 'has 2 sections "Tests"', plan=1, section='Tests', content='### Tests\n')
        self.assertIn('- line 9: "Release > Store > Tests" #tests', said)
        self.assertIn('- line 17: "Release > Calls > Tests" #tests-1', said)
        self.refused(WRITE_PROJECT_PLAN, 'has no section "Nowhere"', plan=1, section='Nowhere', content='## Nowhere\n')
        self.refused(WRITE_PROJECT_PLAN, 'must begin with the heading', plan=1, section='Store', content='No heading.')
        self.refused(WRITE_PROJECT_PLAN, 'leaves a block of code open', plan=1, section='Store', content='## Store\n\n```\ncode')
        self.refused(WRITE_PROJECT_PLAN, 'is not in the newest version', plan=1, old_text='Nothing like it', new_text='x')
        self.refused(WRITE_PROJECT_PLAN, '2 times (at lines 9, 17)', plan=1, old_text='### Tests', new_text='x')
        self.refused(WRITE_PROJECT_PLAN, 'are the same', plan=1, old_text='Tables.', new_text='Tables.')
        for arguments in ({'plan': 1}, {'plan': 1, 'section': 'Store'}, {'plan': 1, 'section': 'Store', 'after': 'Calls', 'content': '## A'},
                          {'plan': 1, 'old_text': 'Tables.'}, {'plan': 1, 'new_text': 'x'}, {'plan': 1, 'content': 'a', 'old_text': 'b', 'new_text': 'c'},
                          {'new_plan': 'Two', 'section': 'Store', 'content': '## A'}):
            self.refused(WRITE_PROJECT_PLAN, 'Give one form of change', **arguments)
        for arguments in ({}, {'plan': 1, 'new_plan': 'Two'}, {'plan': ''}):
            self.refused(WRITE_PROJECT_PLAN, 'Give plan', **arguments, content='x')
        self.refused(WRITE_PROJECT_PLAN, 'There is no plan 7', plan=7, content='x')
        self.refused(WRITE_PROJECT_PLAN, f'262,146 bytes long, and it may have {MOST_DOCUMENT_BYTES:,}. Write some of its sections as a plan of their own, linked',
                     plan=1, content='x' * (MOST_DOCUMENT_BYTES + 2))
        self.refused(WRITE_PROJECT_PLAN, 'has a plan "ONE" already', new_plan='ONE')
        self.refused(WRITE_PROJECT_PLAN, 'has 101', new_plan='x' * 101)
        self.db.project_plans.change(self.one, finished=True)
        self.refused(WRITE_PROJECT_PLAN, 'plan 1 is finished, and only the user can open it again', plan=1, content='x')
        self.refused(UPDATE_PROJECT_TASKS, 'plan 1 is finished', plan=1, changes=[{'text': 'New'}])

    def test_a_heading_in_a_block_of_code_is_none_and_what_is_written_is_cleaned(self):
        two = self.plan(self.project, 'Two', '# A\n\n```\n# Not one\n```\n\nEnd.\n')
        self.refused(WRITE_PROJECT_PLAN, 'has no section "Not one"', plan=2, section='Not one', content='# Not one\n')
        self.wrote(plan=2, section='A', content='# A\r\n\r\nWith\x07 {{image#1}} and \u200bnothing.\u2028Next')
        self.assertEqual(self.text_of(two), '# A\n\nWith\ufffd {{image#1}} and \u200bnothing.\ufffdNext\n')
        # A character no reader sees stays in the text, is found where the model copies it, and goes with the passage it is in.
        self.refused(WRITE_PROJECT_PLAN, 'is not in the newest version', plan=2, old_text='and nothing.', new_text='x')
        self.wrote(plan=2, old_text='and \u200bnothing.', new_text='and something.')
        self.assertEqual(self.text_of(two), '# A\n\nWith\ufffd {{image#1}} and something.\ufffdNext\n')

    def test_a_long_document_in_parts(self):
        self.assertEqual(self.wrote(new_plan='Long'), 'Plan 2 "Long" is made, with no document yet. Write its beginning with content.')
        self.wrote(plan='Long', content='# Long\n\n' + '\n\n'.join(f'## Part {n}' for n in range(5)) + '\n')
        for n in range(5):
            self.wrote(plan='Long', section=f'Part {n}', content=f'## Part {n}\n\n' + f'Words of {n}. \n' * 1700)
        plan_id = self.db.project_plans.at(self.project, 2)
        text = self.text_of(plan_id)
        self.assertGreater(len(text), 100 * 1024)
        self.assertEqual([section.words for section in Sections(text).all if section.level], ['Long', *(f'Part {n}' for n in range(5))])
        self.assertEqual([text.count(f'Words of {n}.') for n in range(5)], [1700] * 5)

    def test_what_the_model_is_told_of_tasks_left_and_links_that_lead_nowhere(self):
        self.did({'text': 'Do the store', 'section': 'Store'})
        self.plan(self.project, 'Two', '# Two\n')
        said = self.wrote(plan=1, content='# Release\n\nSee [a](plan:2), [b](plan:2#none), [c](plan:9) and [d](plan:1#store).\n')
        self.assertIn('1 task of plan 1 lost the section with this version. Give each its section again with update_project_tasks:\n- task 1, whose section was "Release > Store"', said)
        self.assertIn('Links in it that lead nowhere:\n- plan:2#"none": that plan has no such heading\n- plan:9: this project has no plan 9\n'
                      '- plan:1#"store": this plan has no such heading', said)
        self.assertNotIn('lead nowhere', self.wrote(plan=1, old_text='See', new_text='Look at'))

    def test_what_the_model_is_told_of_a_diagram_that_cannot_be_drawn(self):
        def check(_source):
            return {'error': {'reason': 'syntax', 'message': 'Parse error', 'line': 2}}
        found = self.result(WRITE_PROJECT_PLAN, {'plan': 1, 'section': 'Store', 'content': '## Store\n\n```mermaid\nflowchart\nA --\n```'}, check_diagram=check)
        self.assertIn('kept as version 2', found.summary)
        self.assertIn('Parse error', found.summary)
        self.assertTrue(found.summary.endswith(changing.MEND), found.summary)
        found = self.result(WRITE_PROJECT_PLAN, {'plan': 1, 'old_text': 'What it is for.', 'new_text': 'Why.'}, check_diagram=check)
        self.assertNotIn('Parse error', found.summary)  # told once, as the version that brought it was written

    def test_every_change_of_a_task(self):
        said = self.did({'text': 'First'}, {'text': 'Second', 'section': 'Store'}, {'text': 'Zero', 'first': True}, {'text': 'Mid'})
        self.assertEqual(said, 'Plan 1 "One", tasks: 0 of 4 done.\n- task 1 is new\n- task 2 is new\n- task 3 is new\n- task 4 is new')
        self.assertEqual([number for number, _text, _status in self.tasks_of(self.one)], [3, 1, 2, 4])
        self.assertEqual([(each['number'], each['whole']) for each in self.facts['tasks']], [(1, True), (2, True), (3, True), (4, True)])
        said = self.did({'task': 4, 'after': 1}, {'task': 1, 'text': 'First of all', 'section': 'Calls'}, {'task': 3, 'out': True})
        self.assertEqual(said.split('\n')[1:], ['- task 4 is moved', '- task 1 is reworded and given its section', '- task 3 is taken out'])
        self.assertEqual(self.tasks_of(self.one), [(1, 'First of all', 'pending'), (4, 'Mid', 'pending'), (2, 'Second', 'pending')])
        self.did({'task': 3, 'out': False, 'status': ''})
        said = self.did({'task': 2, 'status': 'in progress'})
        self.assertIn('- task 2 is marked in progress\n', said)
        self.assertIn('Task 2, which this run has now. Its section: project_plans {"plan": 1, "section": "#store"}:\n----- text of plan 1 -----\nSecond\n', said)
        self.assertIn('1 of 4 done.\n- task 2 is marked done and given its result', self.did({'task': 2, 'status': 'done', 'result': 'Two tables.'}))
        task = next(each for each in self.db.project_tasks.tasks(self.one) if each['number'] == 2)
        self.assertEqual((task['result']['text'], task['done']['version'], task['done']['had'], task['result']['run_id']), ('Two tables.', 1, 'all', self.run_id))
        said = self.did({'task': 2, 'status': 'done', 'result': 'Two tables.', 'text': 'Second', 'section': 'Store', 'out': False})
        self.assertIn('as this call asks for already, so nothing was changed', said)

    def test_what_a_change_of_tasks_is_refused_for_and_then_all_of_it(self):
        self.did({'text': 'First'}, {'text': 'Second'})
        for words, change in (
                ('has no task 9', {'task': 9, 'status': 'done'}), ('a new task needs its text', {'section': 'Store'}), ('a new task is to do', {'text': 'x', 'status': 'done'}),
                ('has 501 characters, and it may have 500', {'task': 1, 'text': 'x' * 501}), ('has 2,001 characters, and it may have 2,000', {'task': 1, 'result': 'x' * 2001}),
                ('a result is taken from the run that took the task', {'task': 1, 'result': 'Did it.'}), ('has no section "Nowhere"', {'task': 1, 'section': 'Nowhere'}),
                ('under a heading alone', {'task': 1, 'section': '#'}), ('cannot stand after task 1, which is itself', {'task': 1, 'after': 1}),
                ('cannot stand after task 8, which plan 1 does not have', {'task': 1, 'after': 8}), ('not both', {'task': 1, 'after': 2, 'first': True}),
                ('task 2 is named twice', {'task': 2, 'text': 'y'})):
            with self.subTest(words=words):
                self.refused(UPDATE_PROJECT_TASKS, words, plan=1, changes=[{'task': 2, 'status': 'done'}, change])
        self.did({'task': 1, 'out': True})
        self.refused(UPDATE_PROJECT_TASKS, 'task 1 was taken out of the plan', plan=1, changes=[{'task': 1, 'status': 'done'}])
        self.refused(UPDATE_PROJECT_TASKS, 'has 1 tasks, and it may have 100', plan=1, changes=[{'text': f'n{n}'} for n in range(100)])

    def test_a_plan_changed_between_the_decision_and_the_write_is_left_as_it_is(self):
        self.did({'text': 'First'})
        ctx = ToolContext(run_id=self.run_id, session_id=self.db.runs.get_run(self.run_id)['session_id'], result_bytes=8192)

        def late(name, arguments, between, seen=None):
            tool = self.runtime.context.tools.get(name)
            looks = seen or self.looks_now()
            now = replace(ctx, plan_looks=lambda: looks)
            now = replace(now, risk=tool.risk(arguments, now))
            between()
            return tool.run(arguments, now, None).error
        self.put_text(self.one, MORE)
        both = PlanLooks([{'plan': self.one, 'version': version, 'document': {'from': 0, 'to': len(text), 'of': len(text)}} for version, text in ((1, TEXT), (2, MORE))])
        self.assertEqual(changing.MOVED, late(WRITE_PROJECT_PLAN, {'plan': 1, 'section': 'Store', 'content': '## Store\n'}, lambda: self.put_text(self.one, TEXT), both))
        self.assertIn('all of section "Release > Store" as it is in version 4', late(WRITE_PROJECT_PLAN, {'plan': 1, 'section': 'Store', 'content': '## Store\n'},
                                                       lambda: self.put_text(self.one, TEXT.replace('Tables.', 'Views.'))))
        self.assertIsNone(late(WRITE_PROJECT_PLAN, {'plan': 1, 'section': 'Store', 'content': '## Store\n'},
                               lambda: self.put_text(self.one, self.text_of(self.one).replace('Calls of', 'All calls of'))))
        self.assertIn('All calls of', self.text_of(self.one))  # another section of the version before is kept
        self.assertIn('you have not been given task 1 as it is now', late(UPDATE_PROJECT_TASKS, {'plan': 1, 'changes': [{'task': 1, 'text': 'x'}]}, lambda: self.change(self.one, 1, text='y')))
        # Deleted since, and another plan of its name and none of its number: that one is not reached.
        self.assertIn('plan 1 was deleted. project_plans {} lists', late(WRITE_PROJECT_PLAN, {'plan': 'One', 'content': 'x'}, lambda: (
            self.db.project_plans.delete(self.one), self.db.project_plans.make(self.project, 'One'))) or '')
        self.assertIsNone(self.text_of(self.db.project_plans.at(self.project, None, 'One')))

    def test_an_empty_content_alone_clears_nothing(self):
        filled = {'section': '', 'after': '', 'content': '', 'old_text': '', 'new_text': ''}
        for arguments in ({'content': ''}, {'content': ' \n\t'}, filled):
            self.assertEqual(self.refused(WRITE_PROJECT_PLAN, 'content alone is the whole document, and it is empty', plan=1, **arguments), changing.EMPTY)
        self.assertIn('is made, with no document yet', self.wrote(new_plan='Two', **filled))
        self.assertIn('says that already', self.wrote(plan='Two', content=''))  # none there, and none given
        self.assertIn('is cleared', self.wrote(plan=1, old_text=TEXT, new_text=''))

    def test_a_new_plan_s_name_is_held_to_the_window_s_rule(self):
        self.plan(self.project, 'Caf\u00e9')
        self.assertIn('has a plan "Caf\u00e9" already', self.refused(WRITE_PROJECT_PLAN, 'already', new_plan='Cafe\u0301'))
        self.assertIn('kept as version 1', self.wrote(plan='Cafe\u0301', content='# C\n'))  # and found by it
        for name, code in (('One\u200b', '200B'), (f'On{BIDI}e', '202E'), ('One\x07', '0007'), ('One\u00ad', '00AD')):
            self.refused(WRITE_PROJECT_PLAN, f'holds the character U+{code}, which nobody sees. Give the name without it.', new_plan=name)
        self.assertIn('"Two words" is made', self.wrote(new_plan=' Two\n words '))

    def test_a_task_held_by_a_run_that_waits_in_the_queue(self):
        self.db.project_tasks.change(self.one, [{'text': 'First'}])
        gate = threading.Event()
        self.addCleanup(gate.set)

        def held(_kwargs):
            gate.wait(60)
            return iter(END)
        self.script += [held] * engine_module.MAX_RUNNING
        busy = [self.sent(send_params('Wait.', TARGET))['id'] for _each in range(engine_module.MAX_RUNNING)]
        context_id = str(uuid.uuid4())
        self.db.runs.create_session(context_id, 'agent', 'Waits')
        self.engine.update_session({'contextId': context_id, 'projectId': self.project})
        self.engine.update_session({'contextId': context_id, 'planId': self.one, 'planWork': {'for': 'task', 'task': 1}})
        queued = self.sent(send_params('Do it.', TARGET, context_id=context_id))['id']
        self.assertEqual(self.task(queued)['status']['state'], rec.SUBMITTED)
        task, = self.db.project_tasks.tasks(self.one)
        self.assertEqual((task['holder']['run_id'], task['holder']['state']), (queued, 'queued'))
        for change in ({'status': 'done'}, {'status': 'in progress'}, {'result': 'Did it.'}, {'status': 'done', 'result': 'Did it.'}):
            self.refused(UPDATE_PROJECT_TASKS, 'another session has task 1, "Waits"', plan=1, changes=[{'task': 1, **change}])
        self.script.append(answering(*END))
        gate.set()
        for run in (*busy, queued):
            self.reach(run, rec.COMPLETED)

    def test_what_fails_after_the_write_leaves_a_call_that_says_what_was_kept(self):
        def fails(*_args, **_kwargs):
            raise ToolError('Broken.')
        for name in ('_tell', '_emit', '_tasks_left', '_links', '_gave', '_told', '_counts'):
            for tool in (WRITE_PROJECT_PLAN, UPDATE_PROJECT_TASKS):
                patcher = patch.object(self.runtime.context.tools.get(tool), name, fails, create=True)
                patcher.start()
                self.addCleanup(patcher.stop)
        with self.assertLogs('src.tools.project_plan_changes', 'WARNING'), patch.object(changing.diagram_faults, 'words', fails):
            said = self.wrote(plan=1, section='Store', content='## Store\n\n```mermaid\nflowchart\n```')
            self.assertEqual(said, 'Done: the document of plan 1 "One" is changed. It is kept as version 2, which the user has not approved yet. Do not send this change again.')
            self.assertEqual((self.facts['version'], self.did({'text': 'New'})), (2, 'Plan 1 "One", tasks: the changes are made.'))
        self.assertEqual((self.tasks_of(self.one), self.facts['tasks'][0]['number']), ([(1, 'New', 'pending')], 1))

    def test_the_facts_fit_with_every_change_a_call_may_have(self):
        self.did(*({'text': f'Task {n}'} for n in range(100)))
        said = self.did(*({'task': n + 1, 'text': f'Now {n}'} for n in range(100)))
        self.assertLessEqual(len(said.encode()), 8192)
        self.assertLessEqual(len(json.dumps(self.facts)), executor.LOG_BYTES)
        self.assertEqual(len(self.facts['tasks']), 100)


class AskTests(Case):
    def setUp(self):
        super().setUp()
        self.db.settings.set(PROJECT_PLANS_ASKING, ONCE_PER_RUN)
        self.one = self.plan(self.project, 'One', TEXT, ['First', 'Second'])

    def test_one_yes_covers_the_run_s_changes_of_that_plan_by_either_tool_and_nothing_else(self):
        two = self.plan(self.project, 'Two', '# Two\n')
        self.db.settings.set('approval.write', ALWAYS)
        for first, second in ((write(plan=1, content='# A\n'), tasks({'text': 'Third'})), (tasks({'text': 'Fourth'}), write(plan='one', content='# B\n'))):
            task = self.go_on(see(1, 2), first, second, write(plan='Two', content='# Not that one\n'))
            message, facts = self.question(task)
            self.assertIn('“One”', message)
            self.assertIn('Until this run ends, this agent may change the document and the tasks of “One” without asking again. Each version it writes is kept, '
                          'and is not approved.', message)
            self.assertEqual([option['optionId'] for option in facts['options']], [ONCE, RUN, NO])
            task = self.respond(task['id'], RUN)
            message, facts = self.question(task)  # the other plan
            self.assertIn('“Two”', message)
            self.assertEqual(len(self.said(task)), 2)
            self.script.append(answering(*END))
            self.finished(self.respond(task['id'], NO))
            self.assertEqual(self.text_of(two), '# Two\n')
        self.assertEqual(self.text_of(self.one), '# B\n')
        self.assertEqual([each['seen'] for each in self.db.project_plans.get(self.one)['versions']][:2], [False, True])
        # Nor a file or another tool of its class, and theirs no plan.
        task = self.go_on(see(1, 2), write(plan=1, content='# C\n'), [piece(calls=[call('kit_write', key='a', lines=['x'])]), done()])
        task = self.respond(task['id'], RUN)
        self.assertIn('kit_write', json.dumps(self.question(task)[1]))
        self.script += [answering(*write(plan=1, content='# D\n')), answering(*write(plan=2, content='# E\n'))]
        self.assertIn('“Two”', self.question(self.respond(task['id'], RUN))[0])

    def test_a_plan_the_asking_call_makes_is_covered_and_one_with_its_name_after_it_is_not(self):
        task = self.go_on(write(new_plan='New', content='# New\n'), write(plan='New', old_text='# New', new_text='# Newer'), tasks({'text': 'A'}, plan='New'), END)
        message, facts = self.question(task)
        self.assertIn('Allow Write Project Plan to make the project plan “New”?', message)
        self.assertIsNone(facts['changesPlan']['plan'])
        self.finished(self.respond(task['id'], ONCE))
        made = self.db.project_plans.at(self.project, None, 'New')
        self.assertEqual((self.text_of(made), self.tasks_of(made)), ('# Newer\n', [(1, 'A', 'pending')]))

        def swapped(_kwargs):
            self.engine.write(lambda: (self.db.project_plans.change(self.one, name='Old One'), self.db.project_plans.make(self.project, 'One')))
            return iter(write(plan='One', content='# Other\n'))
        self.script += [answering(*see()), answering(*write(plan='One', content='# A\n')), swapped]
        task = self.sent(send_params('Do it.', TARGET, tools=[PROJECT_PLANS], project_id=self.project))
        self.reach(task['id'], *rec.WAITING)
        task = self.respond(task['id'], RUN)
        self.assertIn('“One”', self.question(task)[0])

    def test_a_no_keeps_nothing_and_the_plan_deleted_or_renamed_while_it_waits(self):
        task = self.go_on(see(), write(plan='One', content='# A\n'))
        with self.assertRaises(PlanBusy):
            self.engine.write(lambda: self.db.project_plans.delete(self.one))
        self.script.append(answering(*END))
        self.finished(self.respond(task['id'], NO))
        self.assertEqual(self.text_of(self.one), TEXT)
        self.assertIn(self.one, [each['id'] for each in self.db.project_plans.plans(self.project)])
        task = self.go_on(see(), write(plan='One', content='# A\n'))

        def gone():  # past the store's own look
            with self.db._get_conn() as conn:
                conn.execute('DELETE FROM project_plans WHERE id=?', (self.one,))
                conn.commit()
            self.db.project_plans.make(self.project, 'One')
        self.engine.write(gone)
        self.script.append(answering(*END))
        said, = self.finished(self.respond(task['id'], RUN))
        self.assertIn(executor.PLAN_GONE_WORDS, said)
        self.assertEqual([plan['newest'] for plan in self.db.project_plans.plans(self.project)], [None])
        self.db.project_plans.delete(self.db.project_plans.at(self.project, None, 'One'))

    def test_a_status_never_asks_a_mixed_call_does_and_a_result_only_every_time(self):
        for asking in (NEVER, ONCE_PER_RUN, ALWAYS):
            self.db.settings.set(PROJECT_PLANS_ASKING, asking)
            self.finished(self.go_on(tasks({'task': 1, 'status': 'in progress'}), tasks({'task': 1, 'status': 'to do'}), END))
            task = self.go_on(see(), tasks({'task': 1, 'status': 'in progress', 'text': f'First, {asking}'}), END)
            self.assertEqual(task['status']['state'], rec.COMPLETED if asking == NEVER else rec.AUTH_REQUIRED)
            if asking != NEVER:
                self.finished(self.respond(task['id'], NO))
                self.assertEqual(self.tasks_of(self.one)[0], (1, 'First, never', 'pending'))
            result = tasks({'task': 2, 'status': 'done', 'result': f'So, {asking}.'})
            task = self.go_on(see(), tasks({'task': 2, 'status': 'in progress'}), result, END)
            if asking == ALWAYS:
                message, facts = self.question(task)
                self.assertEqual([option['optionId'] for option in facts['options']], [ONCE, NO])
                self.assertNotIn('Until this run ends', message)
                self.assertEqual(plan_task_lines(facts), ['Task 2 is marked done: Second', 'Result of task 2: So, always.'])
                task = self.respond(task['id'], (NO, 'Say more.'))
                self.assertIn('The mark is made, and the result was not kept: the user did not allow it. They said: Say more.', self.said(task)[1])
                kept = self.db.project_tasks.tasks(self.one)[1]
                self.assertEqual((kept['status'], kept['result']['text'], kept['result']['before']), ('done', 'So, once_per_run.', True))
            else:
                self.finished(task)
                self.assertEqual(self.db.project_tasks.tasks(self.one)[1]['result']['text'], f'So, {asking}.')

    def test_with_nobody_to_ask_the_mark_stays_and_all_else_is_refused(self):
        self.db.settings.set(PROJECT_PLANS_ASKING, ALWAYS)
        for place in (executor, loop):
            patcher = patch.object(place, 'can_ask', return_value=False)
            patcher.start()
            self.addCleanup(patcher.stop)
        said = self.finished(self.go_on(see(), tasks({'task': 1, 'status': 'in progress'}), tasks({'task': 1, 'status': 'done', 'result': 'Did it.'}),
                                        tasks({'text': 'New'}), write(plan=1, content='# X\n'), END))
        self.assertIn('The mark is made, and the result was not kept:', said[1])
        self.assertEqual(self.tasks_of(self.one), [(1, 'First', 'done'), (2, 'Second', 'pending')])
        self.assertEqual(self.text_of(self.one), TEXT)

    def test_an_answer_after_a_restart(self):
        task = self.go_on(see(), write(plan=1, content='# A\n'))
        self.restart()
        self.script += [answering(*tasks({'text': 'Third'})), answering(*END)]
        self.finished(self.respond(task['id'], ONCE))
        self.assertEqual((self.text_of(self.one), len(self.tasks_of(self.one))), ('# A\n', 3))

    def test_a_document_that_changed_while_the_question_waited_is_asked_about_again(self):
        # Its agent has read both texts, so neither is news to it.
        task = self.go_on(see(), self.after(lambda: self.put_text(self.one, MORE), see()), write(plan=1, section='Store', content='## Store\n\nNew.\n'))
        self.assertIn('-More tables.', self.question(task)[1]['planChange']['diff'])
        self.put_text(self.one, TEXT)
        task = self.respond(task['id'], ONCE)
        self.assertIn('-Tables.', self.question(task)[1]['planChange']['diff'])
        self.script.append(answering(*END))
        self.finished(self.respond(task['id'], ONCE))
        self.assertNotIn('Tables.', self.text_of(self.one))

    def test_a_version_is_seen_only_where_the_card_answered_showed_this_change(self):
        def seen():
            return self.db.project_plans.get(self.one)['versions'][0]['seen']
        for late, expected in ((False, True), (True, False)):
            self.put_text(self.one, TEXT)
            task = self.go_on(see(), self.after(lambda: self.put_text(self.one, MORE), see()), write(plan=1, section='Store', content='## Store\n\nNew.\n'))
            self.put_text(self.one, TEXT)
            task = self.respond(task['id'], ONCE)
            self.assertIn('-Tables.', self.question(task)[1]['planChange']['diff'])
            if late:
                self.put_text(self.one, MORE)
            self.script.append(answering(*END))
            self.finished(self.respond(task['id'], ONCE))
            self.assertIn('New.', self.text_of(self.one))
            self.assertEqual(seen(), expected)
        task = self.go_on(write(new_plan='New', content='# N\n'), END)
        self.finished(self.respond(task['id'], ONCE))
        self.assertTrue(self.db.project_plans.get(self.db.project_plans.at(self.project, None, 'New'))['versions'][0]['seen'])

    def test_a_no_to_more_than_a_mark_and_its_result_leaves_no_mark(self):
        self.db.settings.set(PROJECT_PLANS_ASKING, ALWAYS)
        for already in (False, True):
            words = f'Words {already}'
            task = self.go_on(tasks({'task': 1, 'status': 'in progress'}), tasks({'task': 1, 'text': words, 'status': 'done', 'result': 'Did it.'}))
            self.assertFalse(self.question(task)[1]['changesPlan']['parts'])
            if already:  # so that the call, worked out anew, is a mark and its result alone
                self.change(self.one, 1, text=words)
            self.script.append(answering(*END))
            self.finished(self.respond(task['id'], NO))
            self.assertEqual(self.ended(task['id'])[1][1:], (ev.ENDED_REFUSED, executor.REJECTED))
            first = self.db.project_tasks.tasks(self.one)[0]
            self.assertEqual((first['status'], first['result']), ('in_progress', None))

    def test_two_changes_in_one_reply(self):
        def both(name, first, second):
            return [piece(calls=[call(name, **first), call(name, **second)]), done()]
        self.db.settings.set(PROJECT_PLANS_ASKING, NEVER)
        section = {'plan': 1, 'section': 'Store', 'content': '## Store\n\nBy the second.\n'}
        first, second = self.said(self.go_on(see(), both(WRITE_PROJECT_PLAN, {'plan': 1, 'content': '# All\n\n## Store\n\nBy the first.\n'}, section), END))
        self.assertIn('kept as version 2', first)
        self.assertIn('you have not been given all of section "All > Store" as it is in version 2, the newest.', second)
        self.assertEqual(self.text_of(self.one), '# All\n\n## Store\n\nBy the first.\n')
        marks = [{'plan': 1, 'changes': [{'task': 1, 'status': status}]} for status in ('in progress', 'done')]
        first, second = self.said(self.go_on(see(), both(UPDATE_PROJECT_TASKS, *marks), END))
        self.assertIn('task 1 is marked in progress', first)
        self.assertIn('you have not been given task 1 as it is now', second)
        # With a result the second is refused as it is checked, before the first has run.
        marks[1]['changes'][0]['result'] = 'Did it.'
        first, second = self.said(self.go_on(both(UPDATE_PROJECT_TASKS, *marks), END))
        self.assertIn('task 1 is marked in progress', first)
        self.assertIn('a result is taken from the run that took the task, and this one has not taken task 1', second)
        kept = self.db.project_tasks.tasks(self.one)[0]
        self.assertEqual((kept['status'], kept['result']), ('in_progress', None))

    def test_a_yes_is_looked_at_where_a_task_of_the_run_was_reworded_since(self):
        task = self.go_on(see(), tasks({'task': 1, 'status': 'in progress'}), write(plan=1, content='# A\n'))
        self.assertTrue(self.question(task)[1][ev.PLAN_TASK]['changes'])
        self.change(self.one, 1, text='Other words')
        with self.assertRaises(EngineError) as caught:
            self.respond(task['id'], ONCE)
        self.assertEqual([each['number'] for each in caught.exception.data['tasks']], [1])
        self.assertEqual(self.text_of(self.one), TEXT)
        self.script.append(answering(*END))
        self.finished(self.respond(task['id'], NO))  # a no lets nothing change, so it is taken as it is

    def test_a_turn_made_again_leaves_the_versions_and_the_tasks(self):
        self.db.settings.set(PROJECT_PLANS_ASKING, NEVER)
        first = self.go_on(see(), write(plan=1, content='# A\n'), tasks({'text': 'Third'}), END)
        params = send_params('Again.', TARGET, context_id=first['contextId'])
        params['metadata'][rec.EXT]['supersedes'] = [row['uid'] for row in self.db.runs.context_messages(first['contextId'])]
        self.script.append(answering(*END))
        self.reach(self.sent(params)['id'], rec.COMPLETED)
        self.assertEqual((self.text_of(self.one), len(self.tasks_of(self.one))), ('# A\n', 3))

    def test_a_session_s_own_setting(self):
        context_id = str(uuid.uuid4())
        self.db.runs.create_session(context_id, 'agent', 'A')
        self.engine.update_session({'contextId': context_id, 'projectId': self.project, 'settings': {'overrides': {PROJECT_PLANS_ASKING: NEVER}}})
        self.finished(self.go_on(see(), write(plan=1, content='# A\n'), END, context_id=context_id, project_id=None))
        self.assertEqual(self.text_of(self.one), '# A\n')

    def test_a_planning_run_changes_them_and_nothing_else(self):
        self.db.settings.set(PLAN_FIRST, True)
        self.db.settings.set(PROJECT_PLANS_ASKING, NEVER)
        task = self.go_on(see(), write(plan=1, content='# A\n'), tasks({'text': 'T'}), [piece(calls=[call('kit_write', key='a', lines=['x'])]), done()], [piece('The plan.'), done()], tools=[PROJECT_PLANS, 'update_plan', 'kit_write'])
        said = self.said(task)
        self.assertEqual((self.text_of(self.one), len(self.tasks_of(self.one))), ('# A\n', 3))
        self.assertIn('with write_project_plan and update_project_tasks', said[2])

    def test_a_task_another_run_holds(self):
        self.db.settings.set(PROJECT_PLANS_ASKING, ALWAYS)
        first = self.go_on(tasks({'task': 1, 'status': 'in progress'}), tasks({'text': 'Asked'}))
        self.assertEqual(first['status']['state'], rec.AUTH_REQUIRED)
        said, = self.finished(self.go_on(see(), tasks({'task': 1, 'status': 'done'}, {'task': 2, 'status': 'done'}), END))
        self.assertIn('another session has task 1, "', said)
        self.assertEqual([status for _n, _t, status in self.tasks_of(self.one)], ['in_progress', 'pending'])
        self.script.append(answering(*END))
        self.finished(self.respond(first['id'], NO))
        self.finished(self.go_on(see(), tasks({'task': 1, 'status': 'done'}), END))
        self.assertEqual(self.tasks_of(self.one)[0][2], 'done')

    def test_two_sessions_each_write_a_section(self):
        self.db.settings.set(PROJECT_PLANS_ASKING, ONCE_PER_RUN)
        one = self.go_on(see(), write(plan=1, section='Store', content='## Store\n\nBy one.'))
        two = self.go_on(see(), write(plan=1, section='#calls', content='## Calls\n\nBy two.'))
        for task in (one, two):
            self.script.append(answering(*END))
            self.finished(self.respond(task['id'], ONCE))
        text = self.text_of(self.one)
        self.assertEqual(('By one.' in text, 'By two.' in text, 'Tables.' in text), (True, True, False))


class CardTests(Case):
    def test_what_the_question_shows_and_that_nothing_in_it_is_a_line_of_its_own(self):
        self.db.settings.set(PROJECT_PLANS_ASKING, ALWAYS)
        name = f'<b>R & D</b>{BIDI}'
        self.plan(self.project, name, TEXT, [f'<i>One</i>{BIDI}', 'Two'])
        task = self.go_on(see(), write(plan=1, section='Store', content=f'## Store\n\n<b>{BIDI}x'))
        message, facts = self.question(task)
        self.assertNotIn(BIDI, json.dumps(facts['planChange'], ensure_ascii=False) + message)
        self.assertIn('<b>R & D</b>', message)
        self.assertEqual((facts['planChange']['added'], facts['planChange']['removed']), (1, 5))
        lines = approver.question_lines(self.asked_of(task), None)
        self.assertTrue(any('-Tables.' in line for line in lines), lines)
        self.assertFalse(any(BIDI in line for line in lines))
        task = self.go_on(see(), tasks({'text': 'A\nB', 'first': True, 'section': 'Store'}, {'task': 1, 'text': 'Other', 'section': 'Calls', 'after': 2}, {'task': 2, 'out': True}))
        message, facts = self.question(task)
        said = plan_task_lines(facts)
        self.assertEqual(said[1], 'Section of the new task: Store')
        self.assertTrue(said[0].startswith('New task, in the first place: A'))
        self.assertEqual([line.split(':')[0] for line in said[2:]], ['Task 1 now', 'Its new words', 'Task 1 is moved after task 2', 'Task 1 gets the section “Calls”', 'Task 2 is taken out'])
        self.assertFalse(any('\n' in line or BIDI in line for line in said))
        lines = approver.question_lines(self.asked_of(task), None)
        self.assertTrue(any('Task 2 is taken out: Two' in line for line in lines), lines)

    def test_a_new_plan_short_and_long(self):
        self.db.settings.set(PROJECT_PLANS_ASKING, ALWAYS)
        _message, facts = self.question(self.go_on(write(new_plan='Short', content='# S\n\nText.\n')))
        self.assertEqual((facts['planChange'], plan_change_lines(facts)), ({'new': True, 'text': '# S\n\nText.', 'lines': 3}, ['A new plan.']))
        _message, facts = self.question(self.go_on(write(new_plan='Long', content=''.join(f'## H{n}\n\nText.\n\n' for n in range(60)))))
        self.assertEqual((len(facts['planChange']['headings']), facts['planChange']['moreHeadings']), (40, 20))
        self.assertEqual(plan_change_lines(facts)[:3], ['A new plan.', 'Its headings:', '## H0'])
        _message, facts = self.question(self.go_on(write(new_plan='None')))
        self.assertEqual(plan_change_lines(facts), ['A new plan, with no document yet.'])

    def test_the_lines_of_the_run_and_the_notices(self):
        self.db.settings.set(PROJECT_PLANS_ASKING, NEVER)
        one, told = self.plan(self.project, 'One', TEXT, ['First']), []
        real = self.engine._changed

        def keep(method, params):
            told.append((method, params, self.text_of(one)))
            return real(method, params)
        self.engine._changed = keep
        self.addCleanup(self.engine.__dict__.pop, '_changed', None)
        task = self.go_on(see(), write(plan=1, content='# A\n'), write(plan=1, content='# B\n'), tasks({'task': 1, 'status': 'done'}), write(plan=1, section='B', content=''), write(new_plan='E'), END)
        self.finished(task)
        lines = [(event['messageId'], project_plan_words(event)) for event in self.stored_of(task['id'], ev.ACTIVITY_SNAPSHOT) if project_plan_words(event)]
        self.assertEqual([words for _id, words in lines], ['Project plan “One”, version 2', 'Project plan “One”, version 3', 'Tasks of “One”: 1 done',
                                                           'Project plan “One” cleared, version 4', 'Project plan “E” made'])
        self.assertEqual(len({each for each, _words in lines}), 3)
        out = []
        steps = runner.Steps(SimpleNamespace(), {}, False)
        with patch.object(steps, '_say', out.append):
            for event in self.stored_of(task['id'], ev.ACTIVITY_SNAPSHOT):
                steps.take(event['type'], event, {})
        self.assertEqual(out, [words for _id, words in lines])
        found = [(params['planIds'], text) for method, params, text in told if method == own.PROJECT_PLANS_CHANGED]
        self.assertEqual(found[:2], [([one], '# A\n'), ([one], '# B\n')])  # after the write, so the version is there
        self.assertEqual(len(found), 5)


class WhoTests(Case):
    def offered_by(self, **fields):
        self.go_on(END, **fields)
        return [name for name in self.offered(self.calls[-1]) if name in PLAN_CHANGES]

    def test_who_has_the_two(self):
        self.assertEqual(self.offered_by(), sorted(PLAN_CHANGES))
        self.assertEqual(self.offered_by(project_id=None), [])
        self.assertEqual(self.offered_by(tools=['kit_read']), [])
        self.assertTrue(set(PLAN_CHANGES) <= set(NEVER_OUTSIDE))
        kind = self.runtime.engine.kind('agent')
        record = {'kind': 'agent', 'tools': [PROJECT_PLANS, 'kit_read']}
        self.assertFalse(set(PLAN_CHANGES) & set(kind.tool_set(record, 'mcp', True).names()))
        self.assertEqual(presets.tool_names([WRITE_PROJECT_PLAN, 'kit_read', UPDATE_PROJECT_TASKS]), [PROJECT_PLANS, 'kit_read'])
        self.assertTrue(set(PLAN_CHANGES) <= set(presets.LOOP_TOOLS))
        for listing in (None, {'clients': True}, {'preset': 'agent'}):
            self.assertFalse(set(PLAN_CHANGES) & {tool['name'] for tool in self.engine.list_tools(listing)['tools']})
        chat = self.runtime.engine.kind('chat')
        self.assertEqual(chat._tool_set({'toolNames': [PROJECT_PLANS, *PLAN_CHANGES]}, True).names(), [PROJECT_PLANS])
        for name in PLAN_CHANGES:
            with self.assertRaises(ToolError):
                self.runtime.context.tools.get(name).risk({'plan': 1, 'changes': [], 'content': 'x'}, ToolContext())

    def test_a_sub_agent_has_neither(self):
        self.plan(self.project, 'One', TEXT)
        self.child('Look.', answering(*write(plan=1, content='# X\n')), answering(piece('No.'), done()))
        self.script += [answering(piece(calls=[spawn('Look.', name='a')]), done()), answering(piece(calls=[wait('a', seconds=30)]), done()), answering(*END)]
        task = self.sent(send_params('Do it.', TARGET, tools=['spawn_agent', 'wait_agent', PROJECT_PLANS], project_id=self.project))
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(self.offered(self.asked['Look.'][0]), [PROJECT_PLANS])
        self.assertEqual(self.text_of(self.db.project_plans.at(self.project, 1)), TEXT)

    def test_a_review_adds_tasks_and_does_nothing_else(self):
        self.db.settings.set(PROJECT_PLANS_ASKING, NEVER)
        one = self.plan(self.project, 'One', TEXT, ['First', 'Second'])
        context_id = str(uuid.uuid4())
        self.db.runs.create_session(context_id, 'agent', 'A')
        self.engine.update_session({'contextId': context_id, 'projectId': self.project})
        self.engine.update_session({'contextId': context_id, 'planId': one, 'planWork': {'for': 'review', 'task': 1}})
        tries = [{'task': 2, 'status': 'done'}, {'task': 1, 'result': 'x'}, {'task': 2, 'text': 'x'}, {'task': 2, 'out': True}, {'task': 2, 'first': True}, {'task': 2, 'section': 'Store'}]
        task = self.go_on(*(tasks(each, {'text': 'With it'}) for each in tries), write(plan=1, content='# X\n'), tasks({'text': 'Mend it', 'section': 'Store'}), END,
                          context_id=context_id, project_id=None)
        said = self.finished(task)
        self.assertEqual([changing.REVIEWS in each for each in said], [True] * 6 + [False] * 2, said)
        self.assertEqual(self.tasks_of(one), [(1, 'First', 'pending'), (2, 'Second', 'pending'), (3, 'Mend it', 'pending')])
        self.assertEqual(self.text_of(one), TEXT)
        self.assertEqual([name for name in self.offered(self.calls[-1]) if name in PLAN_CHANGES], [UPDATE_PROJECT_TASKS])

    def test_an_archived_project_takes_no_new_plan(self):
        self.db.settings.set(PROJECT_PLANS_ASKING, NEVER)
        self.plan(self.project, 'One', TEXT)

        def archived(_kwargs):
            self.engine.write(lambda: self.db.projects.put({}, self.project, archived=True))
            return iter(write(new_plan='Two'))
        self.script += [answering(*see()), archived, answering(*write(plan=1, content='# A\n')), answering(*END)]
        task = self.sent(send_params('Do it.', TARGET, tools=[PROJECT_PLANS], project_id=self.project))
        self.reach(task['id'], rec.COMPLETED)
        said = self.said(task)
        self.assertIn('the project is archived, so no plan is made in it', said[0])
        self.assertIn('kept as version 2', said[1])

    def test_nobody_is_asked_about_a_new_plan_that_cannot_be_made(self):
        def archived(_kwargs):
            self.engine.write(lambda: self.db.projects.put({}, self.project, archived=True))
            return iter(write(new_plan='Two'))
        self.db.settings.set(PROJECT_PLANS_ASKING, ONCE_PER_RUN)
        for n in range(MOST_PLANS):
            self.db.project_plans.make(self.project, f'Plan {n}')
        said, = self.finished(self.go_on(write(new_plan='Two'), END))
        self.assertIn(f'this project has {MOST_PLANS} plans that are not finished, and it may have no more', said)
        self.db.project_plans.change(self.db.project_plans.at(self.project, 1), finished=True)
        self.script += [archived, answering(*END)]
        task = self.sent(send_params('Do it.', TARGET, tools=[PROJECT_PLANS], project_id=self.project))
        said, = self.finished(self.reach(task['id'], *rec.TERMINAL, *rec.WAITING))
        self.assertIn('the project is archived, so no plan is made in it', said)

    def test_the_person_s_delete_is_refused_while_a_change_waits(self):
        one = self.plan(self.project, 'One', TEXT)
        task = self.go_on(see(), write(plan=1, content='# A\n'))
        with self.assertRaises(EngineError) as caught:
            self.engine.delete_project_plan({'id': one})
        self.assertEqual([run['taskId'] for run in caught.exception.data['runs']], [task['id']])


class RuleTests(unittest.TestCase):
    """The policy's one rule (`policy._plan`)."""
    TOOL = changing.WriteProjectPlan(None)
    WORDS, MARK, RESULT = PlanChange('p', '1', words=True), PlanChange('p', '1', marks=True), PlanChange('p', '1', marks=True, results=True)

    def check(self, change, asking=ONCE_PER_RUN, **facts):
        values = {**settings(), PROJECT_PLANS_ASKING: asking}
        return policy.check(policy.Call(self.TOOL, Risk(WRITE, plan=change), {}, 'agent', facts.pop('profile', 'tab'), values, can_ask=facts.pop('can_ask', True), **facts))

    def answer(self, plan=('p', '1'), **more):
        return policy.Answer(RUN, WRITE_PROJECT_PLAN, WRITE, **{'covers': True, 'plan': plan, **more})

    def test_by_each_setting(self):
        for change, never, once, always in ((self.WORDS, policy.Allow, policy.Ask, policy.Ask), (self.MARK, policy.Allow, policy.Allow, policy.Allow),
                                            (self.RESULT, policy.Allow, policy.Allow, policy.Ask)):
            for asking, verdict in ((NEVER, never), (ONCE_PER_RUN, once), (ALWAYS, always)):
                self.assertIsInstance(self.check(change, asking), verdict, (change, asking))
        self.assertEqual((self.check(self.WORDS).options, self.check(self.WORDS, ALWAYS).options), ((ONCE, RUN, NO), (ONCE, NO)))
        # No rule, no typed call and no --yes lifts it, and each profile has the same.
        for profile in ('tab', 'cli', 'agent'):
            for more in ({}, {'yes': frozenset({WRITE})}, {'rules': ({'id': 1, 'kind': 'tool', 'effect': 'allow', 'profile': ''},)}):
                self.assertIsInstance(self.check(self.WORDS, profile=profile, **more), policy.Ask)

    def test_what_a_yes_covers(self):
        self.assertIsInstance(self.check(self.WORDS, answers=(self.answer(),)), policy.Allow)
        for answer in (self.answer(('p', '2')), self.answer(('q', '1')), self.answer(('p', None)), self.answer(covers=False), self.answer(plan=None),
                       policy.Answer(RUN, 'kit_write', WRITE), policy.Answer(RUN, WRITE_PROJECT_PLAN, WRITE)):
            self.assertIsInstance(self.check(self.WORDS, answers=(answer,)), policy.Ask, answer)
        self.assertIsInstance(self.check(self.WORDS, ALWAYS, answers=(self.answer(),)), policy.Ask)
        self.assertIsInstance(self.check(PlanChange('p', None, words=True), answers=(self.answer(('p', None)),)), policy.Ask)

    def test_a_result_nobody_allowed(self):
        for more in ({'can_ask': False}, {'declined': True}):
            verdict = self.check(self.RESULT, ALWAYS, **more)
            self.assertTrue(verdict.without_results)
        self.assertIsInstance(self.check(self.WORDS, can_ask=False), policy.Refuse)
        self.assertFalse(self.check(self.RESULT).without_results)

    def test_no_other_call_is_decided_by_it(self):
        given = self.answer()
        from test_tool_policy import TOOLS
        for risk, tool in TOOLS.items():
            for asking in (NEVER, ONCE_PER_RUN, ALWAYS):
                plain = policy.Call(tool, risk, {}, 'agent', 'tab', settings(**{risk: asking}))
                for value in (NEVER, ONCE_PER_RUN, ALWAYS):
                    with_it = replace(plain, settings={**plain.settings, PROJECT_PLANS_ASKING: value}, answers=(given,))
                    self.assertEqual(policy.check(with_it), policy.check(plain), (risk, asking, value))


if __name__ == '__main__':
    unittest.main()
