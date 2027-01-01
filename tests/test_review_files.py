"""A run that reviews a task of a project's plan changes no file (step 25, WP-467): its folders are read-only to `write`, `edit`, a command and its sub-agents,
unless the person lets it change files (`planWork`'s `mayChangeFiles`), and the git tool changes nothing and reaches no remote either way; what its agent is told of its
folders and of a refusal; who sets the switch, where it is kept, and that a run goes by it as the run was stored. Scripted models only, and repositories the test made. No
host and no display."""
import json
import os
import sqlite3
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import patch

from src import database
from src.agent import loop
from src.agent.request import request_message, request_record, send_params
from src.engine import events as ev
from src.engine import records as rec
from src.engine.errors import ClientNotPermittedError, InvalidParamsError, ProjectPlanRefusedError
from src.project_store import REVIEW, Work
from src.tools import contain, paths, policy, runner
from src.tools import git as git_tool
from src.tools.types import WRITE, Risk, ToolContext, ToolError
from test_agent_loop import TARGET
from test_agent_subagents import ON, SubagentCase, spawn, wait
from test_chat_run import answering, call, done, piece
from test_mcp_door import DoorCase
from test_os_shell import BY_RULE, CONTAINED
from test_project_plan_store import PlanCase
from test_project_plans_tool import Plans
from test_uncommitted import UncommittedCase

END = [piece('Done.'), done()]
TOOLS = ['ls', 'read', 'write', 'edit', 'shell', 'git']
MAY = {'mayChangeFiles': True}
WRITTEN = 'This run reviews a task of the project’s plan and changes no file, so {} may not change {}.'
GIT = 'This run reviews a task of the project\'s plan, and a review stages, commits and pushes nothing, so git {} is not run.'
# Each operation the git tool refuses a review, with the fields it must have.
REFUSED = {'add': {'paths': ['notes.txt']}, 'commit': {'message': 'x'}, 'branch': {}, 'switch': {'name': 'x'}, 'restore': {'paths': ['notes.txt']},
           'stash': {'action': 'push'}, 'fetch': {}, 'pull': {}, 'push': {}}


def reply(*calls):
    return [piece(calls=list(calls)), done()]


def edit(new='TWO', path='notes.txt'):
    return call('edit', path=path, old_text='two', new_text=new)


class ReviewCase(Plans, UncommittedCase, SubagentCase):
    """A project with a plan of two tasks, a repository the run works in, trusted, and a further folder the person made read-only."""

    def setUp(self):
        super().setUp()
        self.repository()
        self.docs = self.place('docs')
        self.db.folders.add(self.docs, trust='read_only')
        self.forms: list = []  # each call the sandbox was asked a form for
        self.project = self.engine.put_project({'name': 'Heron'})['project']['id']
        self.one = self.plan(self.project, 'One', None, ['First', 'Second'])

    def at(self, name, folder=None):
        return os.path.join(folder or self.work, name)

    def session(self, purpose='review', **more):
        context_id = str(uuid.uuid4())
        self.db.runs.create_session(context_id, 'agent', 'A')
        work = {'for': purpose, **({} if purpose == 'plan' else {'task': 1}), **more}
        self.engine.update_session({'contextId': context_id, 'projectId': self.project, 'planId': self.one, 'planWork': work})
        return context_id

    def work_of(self, context_id):
        return self.engine.get_session({'contextId': context_id})['planWork']

    def go(self, context_id, *replies, tools=TOOLS, **fields):
        return self.new_agent(*replies, context_id=context_id, tools=tools, allowed_folders=[self.docs], **fields)

    def said(self, task):
        return self.results(task['id'])

    def finished(self, task):
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        return self.said(task)

    def files(self):
        """What is in both folders, and what the repository holds and has staged."""
        held = {}
        for folder in (self.work, self.docs):
            for name in sorted(os.listdir(folder)):
                if name != '.git':
                    with open(self.at(name, folder), encoding='utf-8') as stream:
                        held[self.at(name, folder)] = stream.read()
        tool, folders = self.tool(), self.folders()
        return held, tool.differing(folders), self.head()

    def head(self):
        with open(self.at('.git/refs/heads/main'), encoding='utf-8') as stream:
            return stream.read()

    def sandbox(self):
        """The sandbox as `NewAgentCase.faked` has it, each call it was asked a form for kept in `forms`."""
        def form(made, system=None, cancel=None, budget=contain.MOST_BINDS):
            self.forms.append(made)
            return runner.Form(('/bin/sh', '-c'), contain.NO_NETWORK), contain.Scan()
        return patch.object(contain, 'prepared', side_effect=form)

    def bound(self):
        """How the last command's sandbox has each folder of the run."""
        args = contain.arguments(self.forms[-1], contain.Scan())
        return {args[index + 1]: word for index, word in enumerate(args) if word in ('--bind', '--ro-bind') and args[index + 1] in (self.work, self.docs)}

    def held(self, context_id):
        """Whether a run of the session is held to changing no file."""
        before = self.files()
        said = self.finished(self.go(context_id, reply(call('write', path='held.txt', content='x\n')), END))[-1]
        refused = said == WRITTEN.format('write', self.at('held.txt'))
        self.assertEqual(self.files() == before, refused, said)
        if not refused:
            os.remove(self.at('held.txt'))
        return refused


class HeldTests(ReviewCase):
    def test_a_review_writes_edits_and_commits_nothing_and_reads_all(self):
        before = self.files()
        said = self.finished(self.go(
            self.session(), reply(call('read', path='notes.txt')),
            reply(call('write', path='new.txt', content='x\n'), edit(), call('write', path=self.at('new.txt', self.docs), content='x\n')),
            reply(call('git', operation='add', paths=['notes.txt']), call('git', operation='commit', message='x'), call('git', operation='push')),
            reply(call('ls', path='.'), call('git', operation='log'), call('git', operation='status')), END))
        self.assertIn('two', said[0])
        self.assertEqual(said[1:3], [WRITTEN.format('write', self.at('new.txt')), WRITTEN.format('edit', self.at('notes.txt'))])
        self.assertEqual(said[3], f'{self.at("new.txt", self.docs)} is in a folder the user made read-only, so write may not change it.')  # the person's own choice
        for words, operation in zip(said[4:7], ('add', 'commit', 'push')):
            self.assertIn(GIT.format(operation), words)
        self.assertIn('notes.txt', said[7])
        self.assertIn('first', said[8])
        self.assertIn('main', said[9])
        self.assertEqual(self.files(), before)

    def test_git_refuses_a_review_each_changing_and_reaching_operation_before_anything_is_looked_at(self):
        self.assertEqual(set(REFUSED), {*git_tool.CHANGING, *git_tool.REACHING})
        request, store = {'folder': self.work}, self.db.folders
        for may in (False, True):
            ctx = ToolContext(folders=paths.folders_of_run(request, store, Work(REVIEW, 1, may)))
            for operation, fields in REFUSED.items():
                with self.subTest(may=may, operation=operation), patch.object(git_tool.Git, '_state', side_effect=AssertionError('The repository was looked at')):
                    with self.assertRaises(ToolError) as caught:
                        self.tool().risk({'operation': operation, **fields}, ctx)
                    self.assertEqual(str(caught.exception), GIT.format(operation))
            for operation in ('status', 'diff', 'log'):
                self.assertEqual(self.tool().risk({'operation': operation}, ctx).risk_class, 'read')

    def test_a_command_in_the_sandbox_finds_the_folders_read_only(self):
        # What the sandbox is handed is looked at, and not a sandbox: `test_contain_real` starts one with a read-only folder.
        self.mode(CONTAINED)
        with self.sandbox():
            self.finished(self.go(self.session(), reply(call('shell', command='cat notes.txt')), END))
            self.assertEqual(self.bound(), {self.work: '--ro-bind', self.docs: '--ro-bind'})
            self.finished(self.go(self.session(**MAY), reply(call('shell', command='cat notes.txt')), END))
            self.assertEqual(self.bound(), {self.work: '--bind', self.docs: '--ro-bind'})

    def test_a_command_outside_the_sandbox_asks_each_time_but_for_a_harmless_one(self):
        self.mode(BY_RULE)
        self.db.rules.add('command', 'allow', prefix=['touch'])
        task = self.go(self.session(), reply(call('shell', command='ls')), reply(call('shell', command='touch made.txt')), END)
        self.assertIn('notes.txt', self.said(task)[0])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED, self.said(task))
        item, = self.closing(task['id'])['outcome']['interrupts']
        self.assertEqual([each['optionId'] for each in item['metadata'][ev.TUREEN]['options']], [policy.ALLOW_ONCE, policy.REJECT_ONCE])
        self.respond(task['id'], policy.REJECT_ONCE)
        self.assertFalse(os.path.exists(self.at('made.txt')))
        self.finished(self.go(self.session(**MAY), reply(call('shell', command='touch made.txt')), END))  # by the rule, as in a folder the person trusts
        self.assertTrue(os.path.exists(self.at('made.txt')))

    def test_with_the_switch_on_files_go_by_the_folders_as_the_person_gave_them_and_git_stays_refused(self):
        head = self.head()
        said = self.finished(self.go(
            self.session(**MAY), reply(call('read', path='notes.txt')), reply(call('write', path='new.txt', content='x\n'), edit()),
            reply(call('write', path=self.at('new.txt', self.docs), content='x\n')),
            reply(*(call('git', operation=operation, **REFUSED[operation]) for operation in ('add', 'commit', 'fetch', 'push'))), END))
        held, _differing, now = self.files()
        self.assertEqual((held, now), ({self.at('new.txt'): 'x\n', self.at('notes.txt'): 'one\nTWO\nthree\n'}, head))
        self.assertIn('is in a folder the user made read-only', said[3])
        for words, operation in zip(said[4:], ('add', 'commit', 'fetch', 'push')):
            self.assertIn(GIT.format(operation), words)

    def test_a_run_for_the_plan_and_one_that_does_a_task_are_as_they_were(self):
        for number, purpose in enumerate(('plan', 'task')):
            with self.subTest(purpose=purpose):
                before = self.head()
                said = self.finished(self.go(self.session(purpose), reply(call('write', path=f'{purpose}.txt', content='x\n')),
                                             reply(call('git', operation='add', paths=[f'{purpose}.txt'])), reply(call('git', operation='commit', message=purpose)), END))
                self.assertNotEqual(self.head(), before, said)
                self.assertNotIn('It is read-only', self.system(len(self.calls) - 1))

    def test_a_sub_agent_of_a_review_is_held_the_same(self):
        before = self.files()
        self.mode(CONTAINED)
        self.child('Look.', answering(*reply(call('write', path='new.txt', content='x\n'), call('git', operation='add', paths=['notes.txt']),
                                             call('shell', command='cat notes.txt'))), answering(*END))
        with self.sandbox():
            said = self.finished(self.go(self.session(), reply(spawn('Look.')), reply(wait()), END, tools=[*ON, *TOOLS]))
        self.assertIn(WRITTEN.format('write', self.at('new.txt')), said)
        self.assertTrue(any(GIT.format('add') in each for each in said), said)
        self.assertEqual(self.bound()[self.work], '--ro-bind')
        self.assertIn('It is read-only', self.asked['Look.'][0]['messages'][0]['content'])
        self.assertEqual(self.files(), before)

    def test_no_rule_no_yes_and_no_earlier_answer_lifts_a_held_write(self):
        self.db.rules.add('tool', 'allow', tool='write')
        before, words = self.files(), WRITTEN.format('write', self.at('new.txt'))
        record = {**request_record(TARGET, tools=TOOLS, folder=self.work, allowed_folders=[self.docs]), 'yes': ['write']}
        for profile, may in (('tab', {}), ('cli', {}), ('cli', MAY)):  # the last is the control
            with self.subTest(profile=profile, may=may):
                self.script += [answering(*reply(call('write', path='new.txt', content='x\n'))), answering(*END)]
                fields = record if profile == 'cli' else {key: value for key, value in record.items() if key != 'yes'}
                task = self.sent(rec.send_params(request_message('Do it.', self.session(**may)), fields), profile)
                said = self.finished(self.reach(task['id'], *rec.TERMINAL, *rec.WAITING))
                self.assertEqual(said[-1] == words, not may, said)
                self.assertEqual(self.files() == before, not may)
        # A typed call is a run of its own, in a session that works on no plan: that one would be refused too is the check's alone to say.
        tool, path = self.runtime.context.tools.tool_set(['write']).get('write'), self.at('new.txt')
        values = {'approval.write': policy.ASKING[0], 'limits.max_tool_calls': 20, 'limits.cost_budget': None}
        for work, verdict in ((Work(REVIEW, 1), policy.Refuse), (None, policy.Allow)):
            where = paths.folders_of_run({'folder': self.work}, self.db.folders, work).where(path)
            for given in ({'kind': 'tool', 'profile': 'cli', 'typed': True}, {'kind': 'agent', 'profile': 'cli', 'yes': frozenset({WRITE})},
                          {'kind': 'agent', 'profile': 'tab', 'answers': (policy.Answer(policy.ALLOW_RUN, 'write', WRITE, source='os', path=path, folder=self.work),)}):
                found = policy.check(policy.Call(tool, Risk(WRITE, where=where), {'path': path}, settings=values, source='os', **given))
                self.assertIsInstance(found, verdict, given)
                if work is not None:
                    self.assertIn(words, str(found))

    def test_a_sub_agent_of_a_review_that_may_change_files_has_them_and_no_git(self):
        head = self.head()
        self.child('Look.', answering(*reply(call('write', path='new.txt', content='x\n'), call('write', path=self.at('new.txt', self.docs), content='x\n'),
                                             call('git', operation='add', paths=['notes.txt']), call('git', operation='push'))), answering(*END))
        said = self.finished(self.go(self.session(**MAY), reply(spawn('Look.')), reply(wait()), END, tools=[*ON, *TOOLS]))
        for words in (GIT.format('add'), GIT.format('push'), 'is in a folder the user made read-only'):
            self.assertTrue(any(words in each for each in said), (words, said))
        self.assertEqual((os.path.exists(self.at('new.txt')), os.path.exists(self.at('new.txt', self.docs)), self.head()), (True, False, head))

    def test_a_changing_git_typed_into_the_shell_is_not_sent_to_the_git_tool(self):
        before = self.files()
        lines = ('git commit -m x', 'sh -c "git push"', 'git diff > patch.txt')
        for mode in (BY_RULE, CONTAINED):
            for purpose, more in (('review', {}), ('review', MAY), ('plan', {})):
                with self.subTest(mode=mode.mode, purpose=purpose, more=more), self.sandbox():
                    self.mode(mode)
                    said = self.finished(self.go(self.session(purpose, **more), reply(*(call('shell', command=line) for line in lines)), END))
                    self.assertEqual(len(said), len(lines))
                    for words in said:
                        self.assertIn('a command may run git only to read', words)
                        self.assertEqual('use the git tool' in words, purpose == 'plan', words)
                        self.assertEqual(words.endswith(f'). {git_tool.REVIEWS}.'), purpose == 'review', words)
        self.assertEqual((self.files(), self.forms), (before, []))

    def test_a_folder_held_for_a_review_is_still_none_git_may_come_from(self):
        """Another run may have changed it, as no run could a folder the person made read-only."""
        given = self.place('given')
        folders = paths.folders_of_run({'folder': self.work, 'allowedFolders': [given, self.docs], 'runGrants': [{'path': given}]}, self.db.folders, Work(REVIEW, 1))
        self.assertEqual([(grant.trust, grant.held) for grant in folders.granted], [('read_only', True), ('read_only', True), ('read_only', False)])
        unsafe = self.tool()._unsafe(SimpleNamespace(folders=folders))
        self.assertEqual([path in unsafe for path in (self.work, given, self.docs)], [True, True, False])


class PurposeTests(ReviewCase):
    def test_the_run_s_own_purpose_decides_and_not_what_the_session_says(self):
        context_id = self.session()
        self.assertTrue(self.held(context_id))
        self.change(self.one, 1, status='done')
        self.assertTrue(self.held(context_id))  # a task that is done is reviewed
        self.change(self.one, 1, out=True)
        with self.assertRaises(ProjectPlanRefusedError):
            self.go(context_id, END)  # no run is made for the review of a task that is gone
        self.engine.update_session({'contextId': context_id, 'planWork': {'for': 'plan'}})
        self.script.clear()
        self.assertFalse(self.held(context_id))

    def test_a_run_that_waits_keeps_its_own_purpose_when_the_session_is_given_another(self):
        review = {'for': 'review', 'task': 1}
        for purpose, other in (('review', {'for': 'plan'}), ('plan', review)):
            with self.subTest(purpose=purpose):
                self.mode(BY_RULE)
                held = purpose == 'review'
                context_id = self.session(purpose)
                task = self.go(context_id, reply(call('shell', command='touch asked.txt')))
                self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED, self.said(task))
                self.engine.update_session({'contextId': context_id, 'planWork': other})
                self.assertEqual(self.work_of(context_id), other)
                self.script += [answering(*reply(call('write', path='new.txt', content='x\n'))), answering(*END)]
                said = self.finished(self.respond(task['id'], policy.ALLOW_ONCE))
                self.assertEqual(said[-1] == WRITTEN.format('write', self.at('new.txt')), held, said)
                self.assertEqual(os.path.exists(self.at('new.txt')), not held)
                self.assertEqual(self.held(context_id), not held)  # the next run is for what the session says now

    def test_a_session_whose_plan_was_deleted_reviews_nothing(self):
        context_id = self.session()
        self.engine.delete_project_plan({'id': self.one})
        self.assertFalse(self.held(context_id))


class SwitchTests(ReviewCase):
    def refused(self, call_, params):
        with self.assertRaises(InvalidParamsError) as caught:
            getattr(self.engine, call_)(params)
        return str(caught.exception)

    def test_it_is_a_session_s_and_goes_with_the_review(self):
        context_id = self.session()
        self.assertEqual(self.work_of(context_id), {'for': 'review', 'task': 1})
        for given, kept in ((MAY, MAY), ({'mayChangeFiles': False}, {}), (MAY, MAY), ({}, {})):  # left out it is false
            self.engine.update_session({'contextId': context_id, 'planWork': {'for': 'review', 'task': 1, **given}})
            self.assertEqual(self.work_of(context_id), {'for': 'review', 'task': 1, **kept})
        self.engine.update_session({'contextId': context_id, 'planWork': {'for': 'review', 'task': 1, **MAY}})
        self.engine.update_session({'contextId': context_id, 'planSent': 'whole'})
        self.assertEqual(self.work_of(context_id), {'for': 'review', 'task': 1, **MAY})
        other = self.engine.put_project({'name': 'Wren'})['project']['id']
        for project_id in (other, self.project):
            self.engine.update_session({'contextId': context_id, 'projectId': project_id})
        self.engine.update_session({'contextId': context_id, 'planId': self.one})
        self.assertEqual(self.work_of(context_id), {'for': 'plan'})

    def may_change(self, context_id):
        with self.db._get_conn() as conn:
            return tuple(conn.execute('SELECT plan_purpose, plan_task, plan_may_change FROM sessions WHERE id=?', (context_id,)).fetchone())

    def test_a_move_to_another_project_turns_it_off_by_itself(self):
        other = self.engine.put_project({'name': 'Wren'})['project']['id']
        for project_id in (other, None):
            context_id = self.session(**MAY)
            self.assertTrue(self.db.projects.move(context_id, self.project))
            self.assertEqual(self.may_change(context_id), ('review', 1, 1))  # where it is
            self.assertTrue(self.db.projects.move(context_id, project_id))
            self.assertEqual(self.may_change(context_id), ('plan', None, 0))

    def test_a_session_s_plan_made_the_project_s_leaves_it_off(self):
        context_id = self.session(**MAY)
        task = self.finished_run(context_id)
        self.db.runs.write_plan_document(context_id, task['id'], lambda _newest: '# Its own')
        made = self.engine.copy_session_plan({'contextId': context_id, 'name': 'Two'})['plan']['id']
        self.assertEqual((self.engine.get_session({'contextId': context_id})['planId'], self.may_change(context_id)), (made, ('plan', None, 0)))

    def finished_run(self, context_id):
        task = self.go(context_id, END)
        self.finished(task)
        return task

    def test_it_is_refused_in_words_for_any_other_work(self):
        context_id = self.session(**MAY)
        for work in ({'for': 'plan'}, {'for': 'task', 'task': 1}):
            for may in (True, False):
                given = {**work, 'mayChangeFiles': may}
                with self.subTest(given=given):
                    draft = {'id': 'd', 'mode': 'agent', 'revision': 1, 'projectId': self.project, 'planId': self.one, 'planWork': given}
                    for call_, params in (('update_session', {'contextId': context_id, 'planWork': given}), ('save_draft', {'draft': draft})):
                        self.assertIn('mayChangeFiles is said only of a review', self.refused(call_, params))
        self.refused('update_session', {'contextId': context_id, 'planWork': {'for': 'review', 'task': 1, 'mayChangeFiles': 'yes'}})
        self.assertEqual(self.work_of(context_id), {'for': 'review', 'task': 1, **MAY})
        self.assertIsNone(self.engine.get_draft({'id': 'd'}))

    def test_a_draft_keeps_it_and_hands_it_to_the_session_and_its_first_run(self):
        def save(revision, **fields):
            self.engine.save_draft({'draft': {'id': 'd', 'mode': 'agent', 'revision': revision, 'text': 'Go', 'projectId': self.project, **fields}})
            return self.engine.get_draft({'id': 'd'})['planWork']
        work = {'for': 'review', 'task': 1, 'revision': 1}
        self.assertEqual(save(1, planId=self.one, planWork=work), work)
        self.assertEqual(save(2, planWork={**work, **MAY}), {**work, **MAY})
        self.assertEqual(save(3), {**work, **MAY})
        sends = {'tools': TOOLS, 'folder': self.work, 'project_id': self.project, 'draft': ('d', 3)}
        folder, = [part['text'] for part in self.engine.instructions_preview(send_params('-', TARGET, **sends))['parts'] if self.work in part['text']]
        self.assertNotIn('It is read-only', folder)
        self.assertEqual(save(4, planWork=work), work)
        folder, = [part['text'] for part in self.engine.instructions_preview(send_params('-', TARGET, **{**sends, 'draft': ('d', 4)}))['parts'] if self.work in part['text']]
        self.assertIn('It is read-only', folder)
        self.assertEqual(save(5, planWork={**work, **MAY}), {**work, **MAY})
        task = self.run_agent(reply(call('write', path='new.txt', content='x\n')), END, **{**sends, 'draft': ('d', 5)})
        self.finished(task)
        self.assertEqual(self.work_of(task['contextId']), {'for': 'review', 'task': 1, **MAY})
        self.assertEqual(self.db.plan_work.of_run(task['id']), {'plan_id': self.one, 'project_id': self.project, 'purpose': 'review', 'task': 1, 'may_change': True, 'sent': 'automatic'})
        self.assertTrue(os.path.exists(self.at('new.txt')))

    def test_a_run_goes_by_it_as_it_was_stored_also_over_a_restart(self):
        for on in (True, False):
            with self.subTest(on=on):
                self.mode(BY_RULE)
                context_id = self.session(**({} if on else MAY))
                task = self.go(context_id, reply(call('shell', command='touch asked.txt')))
                self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED, self.said(task))
                self.engine.update_session({'contextId': context_id, 'planWork': {'for': 'review', 'task': 1, 'mayChangeFiles': on}})
                self.restart()
                self.mode(BY_RULE)
                self.script += [answering(*reply(call('write', path='new.txt', content=f'{on}\n'))), answering(*END)]
                said = self.finished(self.respond(task['id'], policy.ALLOW_ONCE))
                self.assertEqual(said[-1] == WRITTEN.format('write', self.at('new.txt')), on, said)
                self.assertEqual(os.path.exists(self.at('new.txt')), not on)
                self.assertEqual(self.held(context_id), not on)  # the next run has what is chosen now


class InstructionTests(ReviewCase):
    def test_what_is_said_of_the_folders_is_what_is_held(self):
        for may, work in ((False, ' It is read-only: its files can be read, not changed.'), (True, '')):
            with self.subTest(may=may):
                context_id = self.session(mayChangeFiles=may)
                self.finished(self.go(context_id, END))
                lines = [f'Your working folder is {self.work}; a relative path is taken from there.{work}', f'You may also use {self.docs} (read-only).']
                self.assertIn('\n'.join(lines), self.system(len(self.calls) - 1))
                parts = self.engine.instructions_preview(send_params('-', TARGET, context_id=context_id, tools=TOOLS, folder=self.work, allowed_folders=[self.docs]))['parts']
                self.assertTrue(any('\n'.join(lines) in part['text'] for part in parts), parts)

    def test_what_is_said_of_git_is_what_the_git_tool_does(self):
        # As it was before a review was told anything else, word for word.
        every = ('.git is read-only to commands. Use the git tool for status, diff, log, show, add, commit, branch, switch, restore and stash, and for fetch, pull '
                 "(fast-forward only) and push (asked every time); remotes are reached over SSH with the user's SSH agent, or https for a public fetch.")
        review = ('.git is read-only to commands. Use the git tool for status, diff, log and show. This run reviews a task, and a review stages, commits and '
                  'pushes nothing.')
        for purpose, more, said, other in (('review', {}, review, every), ('review', MAY, review, every), ('plan', {}, every, review), ('task', {}, every, review)):
            with self.subTest(purpose=purpose, more=more):
                context_id = self.session(purpose, **more)
                preview = '\n'.join(part['text'] for part in self.engine.instructions_preview(send_params(
                    '-', TARGET, context_id=context_id, tools=TOOLS, folder=self.work, allowed_folders=[self.docs]))['parts'])
                self.finished(self.go(context_id, END))
                for words in (preview, self.system(len(self.calls) - 1)):
                    self.assertIn(f'\n{said}\n', words)
                    self.assertNotIn(other, words)
        mode = SimpleNamespace(kind=contain.HOST, mode=contain.CONTAINED)
        with patch.object(loop.presets, 'has_git', return_value=True):
            self.assertEqual([loop._git_rules(mode, reviews) for reviews in (False, True)], [
                '.git is read-only to commands. Use the git tool for status, diff, log, show, add, commit, branch, switch, restore and stash; fetch, pull and push '
                'are not offered here.', review])


class AccessTests(DoorCase):
    def test_the_person_s_window_sets_it_and_no_command(self):
        window, command = self.client('window'), self.client('command')
        self.marked = True
        marked = self.client('command')  # as a command an agent's run started is
        self.marked = False
        project = window.put_project({'name': 'Heron'})['project']['id']
        plan = window.put_project_plan({'projectId': project, 'name': 'One'})['plan']['id']
        window.change_plan_tasks({'id': plan, 'changes': [{'text': 'First'}]})
        context_id, work = self.session('window'), {'for': 'review', 'task': 1}
        window.update_session({'contextId': context_id, 'projectId': project, 'planId': plan, 'planWork': work})
        draft = {'id': 'd', 'mode': 'agent', 'revision': 1, 'projectId': project, 'planId': plan, 'planWork': {**work, **MAY}}
        for client in (command, marked):
            with self.assertRaises(ClientNotPermittedError):
                client.update_session({'contextId': context_id, 'planWork': {**work, **MAY}})
            with self.assertRaises(ClientNotPermittedError):
                client.save_draft({'draft': draft})
        self.assertEqual((window.get_session({'contextId': context_id})['planWork'], window.get_draft({'id': 'd'})), (work, None))
        window.update_session({'contextId': context_id, 'planWork': {**work, **MAY}})
        self.assertEqual(window.get_session({'contextId': context_id})['planWork'], {**work, **MAY})
        self.assertNotIn('mayChangeFiles', json.dumps(marked.get_session({'contextId': context_id})))


class UpgradeTests(PlanCase):
    def test_what_reviewed_in_a_store_of_version_68_may_change_no_file(self):
        self.path = self.folder / 'older.db'
        with patch.object(database, 'MIGRATIONS', database.MIGRATIONS[:37]):
            db = database.DatabaseManager(str(self.path))
        with db._get_conn() as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 68)
            conn.execute("INSERT INTO projects(id,name,created_at,updated_at) VALUES ('p','Heron',1,2)")
            conn.execute("INSERT INTO project_plans(id,project_id,number,name,marked,created_at,updated_at) VALUES ('x','p',1,'One','[]',1,2)")
            conn.execute("INSERT INTO sessions(id,kind,title,created_at,updated_at,project_id,plan_id,plan_purpose,plan_task) VALUES ('s','agent','A',1,2,'p','x','review',1)")
            conn.execute("INSERT INTO runs(id,session_id,ordinal,kind,state,request,created_at,updated_at,project_id,plan_id,plan_purpose,plan_task) "
                         "VALUES ('r','s',1,'agent',?,'{}',1,2,'p','x','review',1)", (rec.INPUT_REQUIRED,))
            conn.execute("INSERT INTO drafts(id,mode,text,settings,targets,revision,updated_at,project_id,plan_id,plan_purpose,plan_task,plan_task_revision) "
                         "VALUES ('d','agent','Go','{}','[]',1,2,'p','x','review',1,1)")
            conn.commit()
        before = {table: self.rows(db, f'SELECT * FROM {table}') for table in ('sessions', 'runs', 'drafts')}
        db.close()
        db = self.open()
        self.assertEqual((db.upgraded_from, self.rows(db, 'PRAGMA user_version')), (68, [(database.target_version(),)]))
        for table, rows in before.items():
            self.assertEqual(self.rows(db, f'SELECT * FROM {table}'), [(*row, 0, *(('automatic',) if table == 'runs' else ())) for row in rows], table)
        self.assertEqual(db.plan_work.review('r'), Work(REVIEW, 1, False))
        with db._get_conn() as conn, self.assertRaises(sqlite3.IntegrityError):
            conn.execute('UPDATE sessions SET plan_may_change=2')


if __name__ == '__main__':
    unittest.main()
