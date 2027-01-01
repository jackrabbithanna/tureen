"""`draw_project_diagram` (`tools.project_diagram`, step 25, WP-468): each form and what refuses it; what one yes covers, the diagrams a run makes, one that was there, and no plan, each the other way
round, after a wait and after a restart, and in the answers an older build's log has; what an agent has seen, by pages too, and a removal it was not told of; which versions an unfinished run keeps; what
the card shows; who has the tool; and what `project_plans` lists of the diagrams. Scripted models only. No host and no display."""
import json
import re
import time
import unittest
import uuid
from types import SimpleNamespace
from dataclasses import replace
from unittest.mock import patch

from src.agent import diagram_faults, draw_diagram, loop, plan_document, presets, trimming
from src.agent.request import send_params
from src.cli import approver, runner
from src.diagram_store import MOST_BYTES, MOST_DIAGRAMS, MOST_VERSIONS
from src.engine import events as ev
from src.engine import own
from src.engine import records as rec
from src.run_words import diagram_change_lines, plan_change_titles, project_plan_words
from src.settings_policy import PLAN_FIRST, PROJECT_PLANS_ASKING
from src.settings_registry import MAX_OUTPUT
from src.tools import executor, policy
from src.tools import project_diagram as drawing
from src.tools import project_plan_changes as changing
from src.tools import project_plans as reading_plans
from src.tools.plan_looks import PlanLooks, of_diagram
from src.tools.types import (DRAW_PROJECT_DIAGRAM, MADE, NEVER_OUTSIDE, PLAN_CHANGES, PLAN_GIVEN, PROJECT_PLANS, WRITE, WRITE_PROJECT_PLAN, Caller, PlanChange, Risk,
                             ToolContext, ToolError)
from test_agent_loop import TARGET
from test_agent_subagents import spawn, wait
from test_agent_summary import reading
from test_chat_run import answering, call, done, piece
from test_project_diagram_store import FLOW, block
from test_project_plan_changes import BIDI, END, NO, ONCE, RUN, Case, see, tasks, write
from test_project_news import ALL_TOOLS
from test_project_plan_left import LeftCase
from test_project_plans_tool import calls_in
from test_tool_policy import ALWAYS, NEVER, ONCE_PER_RUN, settings

NEXT, LAST = FLOW.replace('B', 'C'), FLOW.replace('B', 'D')
FENCED = re.compile(r'^----- source of diagram \S+ -----\n(.*?)\n?^----- end of the source of diagram \S+ -----$', re.M | re.S)
ONE_MORE = 'Covers every diagram this run makes'


def calling(tool, **arguments):
    """A call, whose arguments may have a `name`."""
    return {'function': {'name': tool, 'arguments': arguments}}


def draw(name='flow', source=None, title=None, **more):
    """A reply that draws `name`, or with nothing more reads it."""
    given = {key: value for key, value in (('source', source), ('title', title)) if value is not None}
    return [piece(calls=[calling(DRAW_PROJECT_DIAGRAM, name=name, **given, **more)]), done()]


def new(name='flow', source=FLOW, title='The flow'):
    return draw(name, source, title)


def both(*replies):
    """The calls of several replies in one."""
    return [piece(calls=[each for reply in replies for each in reply[0]['message']['tool_calls']]), done()]


class DrawCase(Case):
    def setUp(self):
        super().setUp()
        self.db.settings.set(PROJECT_PLANS_ASKING, ONCE_PER_RUN)
        self.drawings = self.db.project_diagrams

    def there(self, name='flow', source=FLOW, title='The flow', runs=None):
        """A diagram that was there before the run, drawn by an agent of an earlier one; its id."""
        run = runs or self.earlier()
        return self.drawings.write(self.project, name, lambda _newest: (title, source), run['contextId'], run['id'])[0]['id']

    def earlier(self):
        if not hasattr(self, '_earlier'):
            self._earlier = self.run_agent(END, tools=[], project_id=self.project)
        return self._earlier

    def newest(self, name='flow'):
        """The newest version's number and source, '' where it was removed."""
        found, versions = self.drawings.get({'projectId': self.project, 'name': name})
        return (found['version'], found['source']) if found is not None else (versions[0]['version'], '') if versions else None

    def removed(self, diagram):
        return self.engine.remove_project_diagram({'id': diagram})['removed']

    def asked_for(self, task):
        """The name a waiting run asks about, and what a yes would cover."""
        return self.question(task)[1]['changesDiagram']['name'], self.question(task)[1]['changesDiagram']['diagram']

    def yes(self, task, *replies, option=RUN):
        """The run after a yes, on through these replies."""
        self.script += [each if callable(each) else answering(*each) for each in replies]
        return self.respond(task['id'], option)


class FormTests(DrawCase):
    """Each form of a call, with nobody asked."""

    def setUp(self):
        super().setUp()
        self.db.settings.set(PROJECT_PLANS_ASKING, NEVER)

    def last(self, *replies, **fields):
        return self.finished(self.go_on(*replies, END, **fields))[-1]

    def test_drawn_changed_read_and_removed(self):
        said = self.finished(self.go_on(new(), draw(), draw(old_text='B', new_text='C'), draw(source=LAST), draw(source=LAST), draw(source=LAST, title='Another'), draw(source=''), draw(), END))
        self.assertEqual(said[0], f'Diagram flow is kept as version 1.\n\n{drawing.NOT_SHOWN}')
        self.assertIn('Diagram flow, version 1. Its title: "The flow"\n', said[1])
        self.assertIn('which others may have written', said[1])
        self.assertEqual(FENCED.search(said[1])[1], FLOW)
        self.assertEqual([each.split('.')[0] for each in said[2:4]], ['Diagram flow is kept as version 2', 'Diagram flow is kept as version 3'])
        self.assertEqual(said[4], 'Diagram flow is that already, in version 3, so nothing was changed and no version was made.')
        self.assertEqual((said[5].split('.')[0], said[6]), ('Diagram flow is kept as version 4', 'Diagram flow is removed.'))
        self.assertIn('There is no diagram named flow any more: this run removed it, in version 5. The project has no named diagram.', said[7])
        _found, versions = self.drawings.get({'projectId': self.project, 'name': 'flow'})
        self.assertEqual([(each['version'], each['title'], each['author'], each['seen']) for each in versions],
                         [(5, 'Another', 'agent', False), (4, 'Another', 'agent', False), (3, 'The flow', 'agent', False), (2, 'The flow', 'agent', False), (1, 'The flow', 'agent', False)])
        self.assertEqual(self.db.diagrams.listed(self.earlier()['contextId']), [])

    def test_what_a_call_is_refused_for(self):
        self.there('other')
        for replies, words in (([draw('Flow', FLOW, 'T')], draw_diagram.NAME_FORM), ([draw(source=FLOW)], draw_diagram.NO_TITLE.format('flow')),
                               ([draw(title='T')], draw_diagram.FORMS), ([draw(source=FLOW, title='T', old_text='a', new_text='b')], draw_diagram.FORMS),
                               ([draw(source=FLOW, title='T', page=1)], drawing.PAGE_ALONE), ([draw()], "There is no diagram named flow. The project's diagrams are: other."),
                               ([draw(old_text='a', new_text='b')], "There is no diagram named flow. The project's diagrams are: other."),
                               ([draw(source='')], "There is no diagram named flow. The project's diagrams are: other."),
                               ([draw('other', old_text='Z', new_text='b')], draw_diagram.MISSING), ([draw('other', old_text='-', new_text='b')], 'old_text appears'),
                               ([draw('other', page=2)], 'Diagram other, version 1, has one page, and no page 2. To read it from the first: draw_project_diagram {"name": "other"}'),
                               ([draw(source='x' * (MOST_BYTES + 1), title='T')], 'Nothing was written: make it shorter.')):
            with self.subTest(words):
                self.assertIn(words, self.last(*replies))
                self.assertEqual((self.newest(), self.newest('other')), (None, (1, FLOW)))

    def test_the_bounds_are_said_before_anybody_is_asked(self):
        self.db.settings.set(PROJECT_PLANS_ASKING, ALWAYS)
        for number in range(MOST_DIAGRAMS):
            self.there(f'd{number}')
        self.assertIn(drawing.TOO_MANY, self.last(new()))
        self.removed(self.drawings.get({'projectId': self.project, 'name': 'd1'})[1][0]['id'])
        task = self.go_on(self.after(lambda: self.db.projects.put({}, self.project, archived=True), new()), END)
        self.assertIn('the project is archived, so no diagram is made in it', self.finished(task)[-1])

    def test_one_run_makes_so_many_with_those_it_removed_and_no_more(self):
        with patch.object(drawing, 'MOST_MADE', 3):
            old = self.there('old')
            said = self.finished(self.go_on(new('a'), new('b'), draw('b', source=''), new('b'), new('c'), draw('old', old_text='B', new_text='C'), draw('a', old_text='B', new_text='C'), new('d'), END))
        self.assertEqual([each.split(', ')[0].split('.')[0] for each in said[:7]],
                         ['Diagram a is kept as version 1', 'Diagram b is kept as version 1', 'Diagram b is removed', 'Diagram b is kept as version 3', 'Diagram c is kept as version 1',
                          'Diagram old is kept as version 2', 'Diagram a is kept as version 2'])
        self.assertIn(drawing.TOO_MANY_MADE, said[7])
        self.assertEqual((self.newest('d'), self.drawings.get({'id': old})[0]['made_in']), (None, self.earlier()['id']))

    def test_the_plans_that_show_it_and_the_faults_of_its_source(self):
        one, two = self.plan(self.project, 'One <b>', block('flow')), self.plan(self.project, 'Two', block('flow'))
        self.there()
        self.db.project_plans.approve(one, 1, {'flow': 1})
        with patch.object(self.engine, 'draw_diagram', return_value={'error': {'reason': 'syntax', 'message': 'No end', 'line': 2}}):
            said = self.finished(self.go_on(draw(), draw(source=NEXT), draw(source=''), END))
        self.assertEqual(said[1], f'Diagram flow is kept as version 2.\n\n{drawing.SHOWN}\n- plan 1, whose approved version shows version 1 of it: "One <b>"\n- plan 2: "Two"\n\n'
                                  f'{diagram_faults.ONE_FAULTY.format("line 2 of the diagram: No end")}\n{draw_diagram.MEND}')
        self.assertEqual(said[2], f'Diagram flow is removed.\n\n{drawing.NAMED_STILL}\n- plan 1, whose approved version shows version 1 of it: "One <b>"\n- plan 2: "Two"')
        self.assertEqual(len({one, two}), 2)

    def test_what_a_plan_s_text_names_that_is_of_none(self):
        self.there('there')
        document = [piece(calls=[call(presets.WRITE_PLAN, content=block('there', 'mine', 'none'))]), done()]
        self.script.append(answering(piece(calls=[calling(presets.DRAW_DIAGRAM, name='mine', source=FLOW, title='Mine')]), done()))
        said = self.finished(self.go_on(write(new_plan='One', content=block('there', 'mine')), document, END, tools=[presets.PLAN, PROJECT_PLANS]))
        self.assertTrue(said[1].endswith(f'{diagram_faults.FAULTY}\n{diagram_faults.NOT_NAMED.format("mine", DRAW_PROJECT_DIAGRAM)}\nMend each with old_text and new_text.'), said[1])
        self.assertTrue(said[2].endswith(f'{diagram_faults.FAULTY}\n{diagram_faults.NOT_NAMED.format("none", "draw_diagram")}\n{plan_document.MEND}'), said[2])

    def test_one_name_is_the_session_s_own_and_the_project_s(self):
        self.there()
        task = self.go_on([piece(calls=[calling(presets.DRAW_DIAGRAM, name='flow', source=NEXT, title='Mine')]), done()], draw(), END, tools=[presets.PLAN, PROJECT_PLANS])
        self.assertIn(FLOW, self.finished(task)[1])
        self.assertEqual((self.newest(), self.db.diagrams.get(task['contextId'], 'flow')['source']), ((1, FLOW), NEXT))

    def test_a_change_between_the_check_and_the_write_leaves_it_as_it_is(self):
        diagram = self.there()
        tool, run = self.runtime.context.tools.get(DRAW_PROJECT_DIAGRAM), self.run_agent(END, tools=[], project_id=self.project)

        def late(arguments, between, *versions):
            seen = PlanLooks([{'plan': of_diagram(diagram), 'version': version, 'document': {'from': 0, 'to': len(FLOW), 'of': len(FLOW)}} for version in versions])
            ctx = ToolContext(run_id=run['id'], session_id=run['contextId'], caller=Caller('a41d', 'one', True, 32768), result_bytes=8192, plan_looks=lambda: seen)
            ctx = replace(ctx, risk=tool.risk(arguments, ctx))
            between()
            found = tool.run(arguments, ctx, None)
            self.assertIsNone(found.summary or None)
            return found.error
        self.assertIn('you have not been given all of its newest version, 2', late({'name': 'flow', 'source': LAST}, lambda: self.there(source=NEXT), 1))
        self.assertIn(draw_diagram.MISSING, late({'name': 'flow', 'old_text': 'C', 'new_text': 'X'}, lambda: self.there(source=FLOW)))
        # Another one of the name by then: nobody decided that.
        self.assertEqual(late({'name': 'new', 'source': FLOW, 'title': 'T'}, lambda: self.there('new')).split('.')[0],
                         drawing.UNSEEN.format('new', 1, '').split('.')[0])
        self.assertEqual(late({'name': 'flow', 'source': FLOW, 'title': 'Other'}, lambda: self.there(title='Third'), 1), drawing.MOVED)
        self.assertIn('the user removed diagram flow, in version 5', late({'name': 'flow', 'source': LAST}, lambda: self.removed(diagram), 1))
        self.assertEqual(self.newest(), (5, ''))


class CoverTests(DrawCase):
    """What one yes covers."""

    def test_one_yes_covers_three_new_ones_and_a_later_version_of_each_and_neither_an_old_one_nor_a_plan(self):
        old = self.there('old')
        one = self.plan(self.project, 'One', 'Text.\n')
        task = self.go_on(see(), new('a'))
        message, facts = self.question(task)
        self.assertIn('Allow Draw Project Diagram to draw a new diagram of the project, “a”?', message)
        self.assertIn(ONE_MORE, message)
        self.assertEqual(([option['optionId'] for option in facts['options']], self.asked_for(task)), ([ONCE, RUN, NO], ('a', MADE)))
        self.assertNotIn('changesPlan', facts)
        task = self.yes(task, new('b'), new('c'), *(draw(name, old_text='B', new_text='C') for name in 'abc'), draw('b', source=''), draw('old', old_text='B', new_text='C'), option=ONCE)
        message, _facts = self.question(task)
        self.assertEqual((self.asked_for(task), [self.newest(name) for name in 'abc']), (('old', old), [(2, NEXT), (3, ''), (2, NEXT)]))
        self.assertIn('Until this run ends, this agent may change the diagram “old” without asking again. Each version it draws is kept.', message)
        self.assertNotIn(ONE_MORE, message)
        task = self.yes(task, draw('old', old_text='C', new_text='D'), new('d'), write(plan=1, content='# A\n'))
        self.assertEqual(self.question(task)[1]['changesPlan']['plan'], one)
        self.assertEqual((self.newest('old'), self.newest('d')), ((3, LAST), (1, FLOW)))
        task = self.yes(task, write(new_plan='New', content='# N\n'))
        self.assertIsNone(self.question(task)[1]['changesPlan']['plan'])
        self.assertEqual(self.text_of(one), '# A\n')
        self.finished(self.yes(task, new('e'), write(plan=1, content='# B\n'), END, option=NO))
        self.assertEqual((self.newest('e'), self.text_of(one), len(self.db.project_plans.plans(self.project))), ((1, FLOW), '# B\n', 1))

    def test_a_yes_for_a_plan_covers_no_diagram_and_one_for_an_old_diagram_no_new_one(self):
        old, other = self.there('old'), self.there('other')
        self.plan(self.project, 'old', 'Text.\n', ['First'])
        for first in (write(plan=1, content='# A\n'), write(new_plan='New', content='# N\n'), tasks({'text': 'Second'})):
            with self.subTest(first[0]['message']['tool_calls'][0]['function']['name']):
                task = self.go_on(see(), first)
                self.assertIn('changesPlan', self.question(task)[1])
                self.assertEqual(self.asked_for(self.yes(task, new(f'x{uuid.uuid4().hex[:6]}')))[1], MADE)
                task = self.go_on(see(), first if 'new_plan' not in json.dumps(first) else write(new_plan='Newer', content='# N\n'))
                if task['status']['state'] == rec.AUTH_REQUIRED:
                    self.assertEqual(self.asked_for(self.yes(task, draw('old', old_text='B', new_text='C'))), ('old', old))
        task = self.yes(self.go_on(draw('old', old_text='B', new_text='C')), draw('other', old_text='B', new_text='C'))
        self.assertEqual(self.asked_for(task), ('other', other))
        self.assertEqual(self.asked_for(self.yes(task, new('fresh'))), ('fresh', MADE))

    def test_one_of_over_fifty_versions_is_still_this_run_s(self):
        task = self.yes(self.go_on(new('a')))
        run = self.db.runs.get_run(task['id'])
        for number in range(MOST_VERSIONS + 4):
            self.there('a', f'{FLOW}\n  %% {number}', runs={'contextId': run['session_id'], 'id': run['id']})
        self.assertNotIn(1, [each['version'] for each in self.drawings.get({'projectId': self.project, 'name': 'a'})[1]])
        self.assertEqual(self.drawings.get({'projectId': self.project, 'name': 'a'})[0]['made_in'], run['id'])
        rule = policy.check(self.policy_call(PlanChange(self.project, None, words=True, diagram=drawing._which(self.drawings.get({'projectId': self.project, 'name': 'a'})[0], run['id']))))
        self.assertIsInstance(rule, policy.Allow)

    def policy_call(self, change):
        answer = policy.Answer(RUN, DRAW_PROJECT_DIAGRAM, WRITE, covers=True, plan=('diagram', self.project, MADE))
        return policy.Call(drawing.DrawProjectDiagram(None), Risk(WRITE, plan=change), {}, 'agent', 'tab', {**settings(), PROJECT_PLANS_ASKING: ONCE_PER_RUN}, can_ask=True, answers=(answer,))

    def test_one_the_person_removed_asks_for_itself_and_one_an_agent_removed_is_this_run_s(self):
        task = self.yes(self.go_on(new('a')), new('b'), END)
        self.finished(task)
        # By the run that had made it: the person takes it away while the run waits for something else.
        task = self.yes(self.go_on(new('c')), write(new_plan='One', content='# A\n'))
        gone = self.drawings.get({'projectId': self.project, 'name': 'c'})[0]['id']
        self.removed(gone)
        task = self.yes(task, new('c'), new('c'), option=NO)
        self.assertEqual(self.asked_for(task), ('c', gone))
        self.assertIn('the user removed diagram c, in version 2. If it is to be there again all the same, send it once more in a later reply', self.said(task)[-1])
        message, facts = self.question(task)
        self.assertIn('draw a new diagram of the project, “c”', message)
        self.assertIn('may change the diagram “c” without asking again', message)
        self.finished(self.yes(task, draw('c', old_text='B', new_text='C'), new('d'), END))
        found = self.drawings.get({'id': gone})[0]
        self.assertEqual((found['version'], found['made_in'], self.newest('d')), (4, None, (1, FLOW)))
        # One an earlier run's agent removed.
        old = self.there('old')
        self.there('old', '')
        task = self.go_on(new('old'), new('old'))
        self.assertIn('another agent removed diagram old, in version 2', self.said(task)[-1])
        self.assertEqual(self.asked_for(task), ('old', MADE))
        self.finished(self.yes(task, draw('old', old_text='B', new_text='C'), END))
        self.assertEqual(self.drawings.get({'id': old})[0]['made_in'], task['id'])

    def test_a_yes_ends_as_the_person_removes_the_diagram_and_the_next_one_covers_its_later_versions(self):
        """Each time anew, over a restart too: of one that was there before, whose yes was by its id, and of one this run made."""
        for number, name in enumerate(('old', 'made')):
            with self.subTest(name):
                diagram = self.there('old') if name == 'old' else None
                first = draw('old', old_text='B', new_text='C') if diagram else new('made')
                task = self.yes(self.go_on(first), draw(name, source=LAST), write(new_plan=f'One {number}', content='# A\n'))
                self.assertIn('changesPlan', self.question(task)[1])  # the version before asked nothing, and the run waits for something else
                diagram = self.drawings.get({'projectId': self.project, 'name': name})[0]['id']
                for again in range(2):
                    gone = self.newest(name)[0] + 1
                    self.assertTrue(self.removed(diagram))
                    if again == number:
                        self.restart()
                    task = self.yes(task, new(name), new(name))
                    self.assertIn(f'the user removed diagram {name}, in version {gone}', self.said(task)[-1])
                    self.assertEqual((self.asked_for(task), self.newest(name)), ((name, diagram), (gone, '')))
                    message, facts = self.question(task)
                    self.assertIn(f'may change the diagram “{name}” without asking again', message)
                    self.assertEqual(diagram_change_lines(facts)[:2], [f'You removed this diagram in version {gone}.', 'Title: The flow'])
                    task = self.yes(task, draw(name, old_text='B', new_text='C'), write(new_plan=f'Two {number} {again}', content='# A\n'))
                    self.assertIn('changesPlan', self.question(task)[1])
                    self.assertEqual(self.newest(name), (gone + 2, NEXT))
                self.finished(self.yes(task, END))

    def test_one_the_person_removed_before_the_run_asks_for_itself_and_then_no_more(self):
        old = self.there('old')
        self.removed(old)
        task = self.yes(self.go_on(new('a')), new('old'), new('old'))
        self.assertEqual(self.asked_for(task), ('old', old))  # the yes for what this run makes does not reach it
        task = self.yes(task, draw('old', old_text='B', new_text='C'), new('b'), END)
        self.finished(task)
        self.assertEqual((self.newest('old'), self.newest('b')), ((4, NEXT), (1, FLOW)))

    def test_one_it_removed_itself_is_drawn_again_as_any_it_makes(self):
        old = self.there('old')
        task = self.yes(self.go_on(draw('old'), draw('old', source='')), new('old'))
        self.assertIn('remove the diagram “old” of the project', self.stored_of(task['id'], ev.RUN_FINISHED)[0]['outcome']['interrupts'][0]['message'])
        self.assertEqual(self.asked_for(task), ('old', MADE))  # the yes was for the one that was there
        self.finished(self.yes(task, draw('old', old_text='B', new_text='C'), END))
        self.assertEqual(self.drawings.get({'id': old})[0]['version'], 4)

    def test_after_a_restart_the_same(self):
        old = self.there('old')
        self.plan(self.project, 'One', 'Text.\n')
        task = self.go_on(new('a'))
        self.restart()
        task = self.yes(task, draw('a', old_text='B', new_text='C'), new('b'), draw('old', old_text='B', new_text='C'))
        self.assertEqual((self.newest('a'), self.newest('b'), self.asked_for(task)), ((2, NEXT), (1, FLOW), ('old', old)))
        self.restart()
        task = self.yes(task, draw('old', old_text='C', new_text='D'), draw('a', old_text='C', new_text='D'), write(plan=1, old_text='Text', new_text='More'))
        self.assertIn('changesPlan', self.question(task)[1])
        self.restart()
        self.finished(self.yes(task, new('c'), draw('old', old_text='D', new_text='E'), END, option=NO))
        self.assertEqual((self.newest('old')[0], self.newest('c'), self.drawings.get({'projectId': self.project, 'name': 'a'})[1][0]['seen']), (4, (1, FLOW), False))

    def test_every_time_each_asks_never_none_and_a_no_or_nobody_keeps_nothing(self):
        self.there('old')
        self.db.settings.set(PROJECT_PLANS_ASKING, ALWAYS)
        task = self.go_on(new('a'))
        self.assertEqual([option['optionId'] for option in self.question(task)[1]['options']], [ONCE, NO])
        self.assertNotIn(ONE_MORE, self.question(task)[0])
        task = self.yes(task, draw('a'), new('b'), option=ONCE)
        self.assertEqual(self.asked_for(task), ('b', MADE))
        task = self.yes(task, draw('a', old_text='B', new_text='C'), option=NO)
        self.assertEqual((self.asked_for(task), self.newest('b')), (('a', MADE), None))
        self.assertTrue(self.drawings.get({'projectId': self.project, 'name': 'a'})[1][0]['seen'])
        for place in (executor, loop):
            patcher = patch.object(place, 'can_ask', return_value=False)
            patcher.start()
            self.addCleanup(patcher.stop)
        said = self.finished(self.go_on(draw('old'), draw('old', source=NEXT), new('c'), END))
        self.assertIn(FLOW, said[0])
        self.assertEqual(['nobody is there to approve it' in each for each in said[1:]], [True, True])
        self.db.settings.set(PROJECT_PLANS_ASKING, NEVER)
        self.finished(self.go_on(draw('old'), draw('old', source=NEXT), new('c'), END))
        self.assertEqual((self.newest('old'), self.newest('c')), ((2, NEXT), (1, FLOW)))

    def test_a_question_of_a_diagram_holds_no_plan_back_and_a_plan_s_look_finds_none_of_it(self):
        plan = self.plan(self.project, 'One', block('flow'))
        diagram = self.there()
        self.go_on(draw(old_text='B', new_text='C'))
        with self.db._get_conn() as conn:
            last, = conn.execute("SELECT e.event FROM run_events e JOIN runs r ON r.session_id=e.session_id AND r.ordinal=e.ordinal WHERE r.state=? AND e.sequence=r.last_sequence",
                                 (rec.AUTH_REQUIRED,)).fetchone()
        self.assertIn(diagram, last)
        self.assertNotIn('"changesPlan"', last)
        self.assertNotIn(plan, last)
        self.engine.write(lambda: self.db.project_plans.delete(plan))
        self.assertEqual(self.db.project_plans.plans(self.project), [])

    def test_the_yes_of_an_older_log_and_of_facts_that_lack_a_part(self):
        """What `executor` reads back: a plan's yes as before, and of a diagram's only what names one."""
        facts = {'tool': WRITE_PROJECT_PLAN, 'risk': WRITE, 'covers': True}
        self.assertEqual([executor._answer_of(RUN, {**facts, **more}).plan for more in (
            {'changesPlan': {'project': 'p', 'plan': '1', 'asks': 'x'}}, {'changesPlan': {'project': 'p', 'plan': None}}, {}, {'changesDiagram': {'project': 'p', 'diagram': '1'}},
            {'changesDiagram': {'project': 'p', 'diagram': MADE}}, {'changesDiagram': None})],
            [('p', '1'), ('p', None), None, ('diagram', 'p', '1'), ('diagram', 'p', MADE), ('diagram', None, None)])

    def test_three_in_one_reply_ask_each(self):
        """The calls of a reply are decided before the person has answered any, as those of a plan are."""
        task = self.go_on(both(new('a'), new('b'), new('c')))
        asked = self.closing(task['id'])['outcome']['interrupts']
        self.assertEqual([item['metadata'][ev.TUREEN]['changesDiagram']['name'] for item in asked], ['a', 'b', 'c'])


class RuleTests(unittest.TestCase):
    """The policy's rule, with ids that are alike."""
    TOOL = drawing.DrawProjectDiagram(None)
    CHANGES = {'made': PlanChange('p', None, words=True, diagram=MADE), 'old': PlanChange('p', None, words=True, diagram='1'), 'other': PlanChange('p', None, words=True, diagram='2'),
               'elsewhere': PlanChange('q', None, words=True, diagram='1'), 'plan': PlanChange('p', '1', words=True), 'called made': PlanChange('p', MADE, words=True)}

    def check(self, change, *answers, asking=ONCE_PER_RUN, **facts):
        return policy.check(policy.Call(self.TOOL, Risk(WRITE, plan=change), {}, 'agent', facts.pop('profile', 'tab'), {**settings(), PROJECT_PLANS_ASKING: asking}, can_ask=facts.pop('can_ask', True),
                                        answers=answers, **facts))

    def yes(self, change, **more):
        return policy.Answer(RUN, self.TOOL.name, WRITE, **{'covers': True, 'plan': change.covered, **more})

    def test_a_yes_is_for_its_own_kind_and_its_own_diagram(self):
        for name, change in self.CHANGES.items():
            for other, answered in self.CHANGES.items():
                with self.subTest(change=name, answered=other):
                    self.assertIsInstance(self.check(change, self.yes(answered)), policy.Allow if name == other else policy.Ask)
        new_plan = PlanChange('p', None, words=True)
        self.assertEqual(len({*(each.covered for each in self.CHANGES.values()), new_plan.covered}), len(self.CHANGES) + 1)
        for change in self.CHANGES.values():
            self.assertIsInstance(self.check(change, self.yes(new_plan)), policy.Ask)
            self.assertIsInstance(self.check(new_plan, self.yes(change)), policy.Ask)
            self.assertIsInstance(self.check(change, self.yes(change, covers=False)), policy.Ask)
            self.assertIsInstance(self.check(change, self.yes(change), asking=ALWAYS), policy.Ask)

    def test_it_is_a_change_of_words_in_every_setting_and_profile(self):
        made = self.CHANGES['made']
        self.assertFalse(made.parts)
        for more in ({}, {'yes': frozenset({WRITE})}, {'rules': ({'id': 1, 'kind': 'tool', 'effect': 'allow', 'profile': ''},)}, {'profile': 'cli'}, {'profile': 'agent'}, {'planning': True}):
            self.assertIsInstance(self.check(made, **more), policy.Ask)
            self.assertIsInstance(self.check(made, asking=NEVER, **more), policy.Allow)
        for more in ({'can_ask': False}, {'can_ask': False, 'declined': True}):
            self.assertIsInstance(self.check(made, **more), policy.Refuse)
        for bad in ({'plan': '1'}, {'marks': True}, {'results': True}, {'diagram': ''}, {'words': False}):
            with self.assertRaises(ValueError):
                PlanChange(**{'project': 'p', 'plan': None, 'words': True, 'diagram': '1', **bad})


class SeenTests(DrawCase):
    def setUp(self):
        super().setUp()
        self.db.settings.set(PROJECT_PLANS_ASKING, NEVER)
        self.diagram = self.there()

    def put(self, source):
        return lambda: self.there(source=source)

    def last(self, *replies, **fields):
        return self.finished(self.go_on(*replies, END, **fields))[-1]

    def test_a_whole_source_and_a_removal_need_the_newest_seen_and_a_passage_nothing(self):
        self.db.settings.set(PROJECT_PLANS_ASKING, ALWAYS)  # the refusal comes before anybody is asked
        for first in ((), (draw(), self.after(self.put(NEXT), END))):
            unseen = self.last(*first[:1], *([self.after(self.put(NEXT), draw(source=LAST))] if first else [draw(source=LAST)]))
            version = self.newest()[0]
            self.assertIn(drawing.UNSEEN.format('flow', version, 'draw_project_diagram {"name": "flow"}'), unseen)
            self.assertIn(drawing.UNSEEN_REMOVAL.format('flow', version, 'draw_project_diagram {"name": "flow"}'), self.last(draw(source='')))
        self.assertEqual(self.newest(), (2, NEXT))
        self.db.settings.set(PROJECT_PLANS_ASKING, NEVER)
        self.assertIn('version 4', self.last(draw(), self.after(self.put(LAST), draw(old_text='A', new_text='Z'))))
        self.assertIn('is removed', self.last(draw(), draw(source='')))

    def test_its_own_changes_and_one_with_the_same_source_count_and_a_passage_of_one_it_did_not_see_does_not(self):
        self.assertIn('version 3', self.last(draw(), draw(source=NEXT), draw(source=LAST)))
        self.assertIn('version 5', self.last(draw(), draw(old_text='D', new_text='B'), draw(source=NEXT)))
        self.assertIn('you have not been given all', self.last(draw(old_text='C', new_text='D'), draw(source=FLOW)))
        self.assertIn('version 9', self.last(draw(), self.after(lambda: (self.there(source=NEXT), self.there(source=LAST)), draw(source=FLOW))))  # read as 6, drawn again and back

    def test_the_calls_of_one_reply_do_not_help_each_other(self):
        said = self.finished(self.go_on(both(draw(), draw(source=NEXT)), both(draw(source=NEXT), draw(source=LAST)), both(new('a'), new('a', NEXT)), END))
        self.assertIn('you have not been given all of its newest version, 1', said[1])
        self.assertIn('kept as version 2', said[2])
        self.assertIn('you have not been given all of its newest version, 2', said[3])
        self.assertIn('kept as version 1', said[4])
        self.assertIn('you have not been given all of its newest version, 1', said[5])

    def test_a_long_source_is_read_by_pages_all_of_which_count_as_the_whole(self):
        long = 'flowchart LR\n' + '\n'.join(f'  A{number} --> B{number}["{"é" * 40}"]' for number in range(560))
        self.there(source=long)

        def page(kwargs):
            """Reads on by the call each page writes out, and then writes the whole."""
            said = next(message['content'] for message in reversed(kwargs['messages']) if message['role'] == 'tool')
            left = re.search(r'That is not all of it: ~[\d,]+ tokens are left. Before you change it, read the rest: draw_project_diagram (\{.*\})$', said)
            if left is None:
                return iter(new(source=LAST))
            self.script.insert(0, page)
            return iter(draw(**json.loads(left[1])))
        with patch.object(executor.Executor, '_result_bytes', lambda *_args: 2048):
            self.assertIn('you have not been given all of its newest version, 2', self.last(draw(), draw(source=LAST)))
            self.assertEqual(self.newest(), (2, long))
            self.assertIn('kept as version 3', self.last(draw(), page))
        self.there(source=long)
        ctx = ToolContext(run_id=self.earlier()['id'], caller=Caller('a41d', 'one', True, 4096), result_bytes=2048)
        tool, at, found, looks = self.runtime.context.tools.get(DRAW_PROJECT_DIAGRAM), 1, [], []
        for at in range(1, 200):
            mine = replace(ctx, risk=tool.risk({'name': 'flow', 'page': at}, ctx))
            result = tool.run({'name': 'flow', 'page': at}, mine, None)
            self.assertLessEqual(len(result.summary.encode()), 2048)
            found.append(FENCED.search(result.summary)[1])
            looks.append(result.facts[PLAN_GIVEN])
            if 'read the rest' not in result.summary:
                break
            self.assertTrue(result.summary.endswith(f'draw_project_diagram {{"name": "flow", "page": {at + 1}}}'))
        self.assertEqual(('\n'.join(found), f'page {at} of {at}' in result.summary), (long, True))
        for looked, refused in ((looks, False), (looks[:-1], True), (looks[1:], True), (looks[:3] + looks[4:], True)):
            mine = replace(ctx, plan_looks=lambda looked=looked: PlanLooks(looked))
            if refused:
                with self.assertRaises(ToolError):
                    tool.risk({'name': 'flow', 'source': LAST}, mine)
            else:
                self.assertEqual(tool.risk({'name': 'flow', 'source': LAST}, mine).plan.diagram, MADE)
        # Drawn again between two pages: the next one says so, once, and the pages from there join.
        self.there(source=long + '\n  Z')
        mine = replace(ctx, plan_looks=lambda: PlanLooks(looks[:1]))
        said = tool.run({}, replace(mine, risk=tool.risk({'name': 'flow', 'page': 2}, mine)), None).summary
        since = drawing.DRAWN_SINCE.format(4, 'draw_project_diagram {"name": "flow"}')
        self.assertIn(since, said)
        source = self.newest()[1]
        for most in (1500, 2048, 3000, 4096):
            with self.subTest(most=most):
                read, given = [], looks[:1]
                for at in range(2, 200):
                    mine = replace(ctx, plan_looks=lambda: PlanLooks(list(given)), result_bytes=most)
                    result = tool.run({}, replace(mine, risk=tool.risk({'name': 'flow', 'page': at}, mine)), None)
                    self.assertLessEqual(len(result.summary.encode()), most)
                    self.assertEqual(since in result.summary, at == 2)
                    given.append(result.facts[PLAN_GIVEN])
                    read.append(result.facts[PLAN_GIVEN]['document'])
                    if 'read the rest' not in result.summary:
                        break
                first = tool.run({}, replace(mine, risk=tool.risk({'name': 'flow'}, mine)), None).facts[PLAN_GIVEN]['document']
                self.assertEqual([each['from'] for each in read], [first['to'], *(each['to'] for each in read[:-1])])
                self.assertEqual((read[-1]['to'], len(read) > 5), (len(source), True))

    def test_a_removal_it_was_not_told_of_is_refused_once_and_a_read_tells_of_it(self):
        self.removed(self.diagram)
        said = self.finished(self.go_on(new(), draw(old_text='a', new_text='b'), new(source=LAST), END))
        self.assertIn(drawing.GONE_SINCE.format('flow', 'the user', 2), said[0])
        self.assertIn('There is no diagram named flow any more: the user removed it, in version 2.', said[1])
        self.assertIn('kept as version 3', said[2])
        self.there(source='')
        self.assertIn('kept as version 5', self.last(draw(), new()))
        self.assertIn('another agent removed diagram flow, in version 6', self.last(draw(), self.after(self.put(''), new())))
        self.assertEqual(self.newest(), (6, ''))

    def test_another_s_version_while_the_card_waits(self):
        self.db.settings.set(PROJECT_PLANS_ASKING, ONCE_PER_RUN)
        for change, then, left in (('source', 'you have not been given all of its newest version', NEXT), ('old_text', None, 'flowchart LR\n  Z --> C')):
            with self.subTest(change):
                self.there()
                task = self.go_on(draw(), draw(source=LAST) if change == 'source' else draw(old_text='A', new_text='Z'))
                self.there(source=NEXT)
                task = self.yes(task, END)
                said = self.finished(task)[-1]
                self.assertIn(then or 'is kept as version', said)
                self.assertEqual(self.newest()[1], left)
        # Asked as a new one, and there by the time of the yes: what the person allowed was another.
        task = self.go_on(new('late', NEXT))
        self.there('late')
        self.assertIn('you have not been given all', self.finished(self.yes(task, END))[-1])
        self.assertEqual(self.newest('late'), (1, FLOW))

    def test_a_version_an_unfinished_run_has_read_is_kept_whatever_removes_others(self):
        self.db.settings.set(PROJECT_PLANS_ASKING, ONCE_PER_RUN)
        task = self.go_on(draw(), new('a'))

        def kept():
            return [each['version'] for each in self.drawings.get({'id': self.diagram})[1]]

        def written(number, keep=True):
            run = self.earlier()
            self.drawings.write(self.project, 'flow', lambda _newest: ('T', f'{FLOW}\n  %% {number}'), run['contextId'], run['id'],
                                keep=self.db.plan_work.diagram_in_use(self.diagram) if keep else ())
        for number in range(MOST_VERSIONS + 2):
            written(number)
        self.assertEqual((kept()[-1], len(kept())), (1, MOST_VERSIONS + 1))
        self.assertTrue(self.removed(self.diagram))  # the person's removal keeps it too
        self.assertEqual(kept()[-1], 1)
        self.finished(self.yes(task, END, option=NO))
        written('last')
        self.assertEqual(len(kept()), MOST_VERSIONS)
        self.assertEqual([*self.db.plan_work.diagram_in_use(self.diagram)], [])

    def test_a_session_moved_while_its_run_works_draws_for_the_project_it_began_in(self):
        other = self.engine.put_project({'name': 'Other'})['project']['id']

        def moved():
            with self.db._get_conn() as conn:
                session = conn.execute("SELECT session_id FROM runs WHERE state='TASK_STATE_WORKING'").fetchone()[0]
                conn.execute('UPDATE sessions SET project_id=? WHERE id=?', (other, session))
                conn.commit()
        said = self.finished(self.go_on(draw(), self.after(moved, draw(source=NEXT)), draw(), new('a'), END))
        self.assertIn('version 2', said[1])
        self.assertIn(NEXT, said[2])
        self.assertEqual((self.newest(), self.newest('a'), self.drawings.names(other)), ((2, NEXT), (1, FLOW), []))


class CardTests(DrawCase):
    def test_what_the_question_shows_of_a_new_one_a_change_and_a_removal(self):
        self.db.settings.set(PROJECT_PLANS_ASKING, ALWAYS)
        title = f'<b>A & B</b>{BIDI}'
        one = self.plan(self.project, f'<i>R & D</i>{BIDI}', block('flow'))
        self.plan(self.project, 'Two', block('flow'))
        task = self.go_on(new(source=f'{FLOW}\n  %% <b>{BIDI}', title=title))
        message, facts = self.question(task)
        self.assertEqual({key: facts['diagramChange'][key] for key in ('what', 'lines', 'morePlans')}, {'what': 'new', 'lines': 3, 'morePlans': 0})
        self.assertEqual(diagram_change_lines(facts)[1:], ['Shown in the plan “<i>R & D</i>⟨U+202E⟩”.', 'Shown in the plan “Two”.'])
        self.assertNotIn(BIDI, json.dumps(facts, ensure_ascii=False) + message)
        lines = approver.question_lines(self.asked_of(task), None)
        self.assertTrue(any('Title: <b>A & B</b>' in line for line in lines), lines)
        self.assertTrue(any('A --> B' in line for line in lines), lines)
        self.assertFalse(any(BIDI in line for line in lines))
        self.finished(self.yes(task, END, option=ONCE))
        self.db.project_plans.approve(one, 1, {'flow': 1})
        task = self.go_on(draw(), draw(source=NEXT, title='Now'))
        message, facts = self.question(task)
        self.assertIn('Allow Draw Project Diagram to change the diagram “flow” of the project?', message)
        self.assertEqual(diagram_change_lines(facts), ['Title: Now', 'Title before: <b>A & B</b>\ufffd', 'Shown in the plan “<i>R & D</i>⟨U+202E⟩”, which was approved with version 1 of it.',
                                                       'Shown in the plan “Two”.'])
        self.assertEqual((facts['diagramChange']['added'], facts['diagramChange']['removed']), (1, 2))
        self.assertIn('+  A --> C', facts['diagramChange']['diff'])
        self.assertTrue(any('-  A --> B' in line for line in approver.question_lines(self.asked_of(task), None)))
        task = self.go_on(draw(), draw(source=''))
        message, facts = self.question(task)
        self.assertIn('Allow Draw Project Diagram to remove the diagram “flow” of the project?', message)
        self.assertEqual((facts['diagramChange']['what'], facts['diagramChange']['added'], facts['diagramChange']['removed']), ('removed', 0, 3))

    def test_many_plans_and_a_source_of_many_lines(self):
        self.db.settings.set(PROJECT_PLANS_ASKING, ALWAYS)
        for number in range(14):
            self.plan(self.project, f'Plan {number}', block('flow'))
        _message, facts = self.question(self.go_on(new('other', '\n'.join('x' * 24000))))
        self.assertEqual(facts['diagramChange']['lines'], 24000)
        self.assertLess(len(json.dumps(facts)), 200_000)
        drawn = drawing.Drawing('whole', 'flow', {'size': 1, 'version': 1, 'title': 'T', 'source': '\n'.join('x' * 24000)}, 'T', 'y', 'made', 'h')
        tool = self.runtime.context.tools.get(DRAW_PROJECT_DIAGRAM)
        risk = Risk(WRITE, carried=SimpleNamespace(project={'id': self.project}, change=drawn), plan=PlanChange(self.project, None, 'flow', words=True, diagram=MADE))
        facts = tool.preview({}, ToolContext(), risk).facts
        self.assertEqual((len(facts['diagramChange']['plans']), facts['diagramChange']['morePlans'], 'diff' in facts['diagramChange']), (12, 2, False))
        self.assertEqual(diagram_change_lines(facts)[-2:], ['Shown in 2 more plans.', 'The diagram is too long to show the change line by line: it has 24000 lines now, and would have 1.'])

    def test_texts_that_are_not_compared_in_time_are_said_to_be_too_long_and_the_rest_of_the_card_is_there(self):
        """Of a diagram and of a plan's document."""
        self.there()
        self.plan(self.project, 'One', block('flow'))
        with patch.object(changing, 'DIFF_SECONDS', -1):
            task = self.go_on(draw(), draw(source=NEXT, title='Now'))
            message, facts = self.question(task)
            self.assertIn('change the diagram “flow” of the project?', message)
            self.assertEqual(diagram_change_lines(facts), ['Title: Now', 'Title before: The flow', 'Shown in the plan “One”.',
                                                           'The diagram is too long to show the change line by line: it has 2 lines now, and would have 2.'])
            self.assertEqual({'diff', 'added', 'removed'} & set(facts['diagramChange']), set())
            _message, facts = self.question(self.go_on(see(), write(plan=1, old_text='flow', new_text='other')))
            self.assertEqual(facts['planChange'], {'hidden': True, 'was': 3, 'lines': 3})
        # Few kinds of lines, many of each: the time is held to.
        kinds = [f'  A{number} --> B' for number in range(110)]
        old, new_lines = ([kinds[number * step % 110] for number in range(20000)] for step in (7, 13))
        with patch.object(changing, 'DIFF_SECONDS', 0.2):
            began = time.monotonic()
            self.assertIsNone(changing.changed_lines(old, new_lines, 1))
        self.assertLess(time.monotonic() - began, 2)

    def test_the_lines_of_the_run_and_the_notice(self):
        self.db.settings.set(PROJECT_PLANS_ASKING, NEVER)
        told, real = [], self.engine._changed

        def keep(method, params):
            told.append((method, params, self.newest()))
            return real(method, params)
        self.engine._changed = keep
        self.addCleanup(self.engine.__dict__.pop, '_changed', None)
        task = self.go_on(new(title='<b>A</b>'), draw(source=NEXT), draw(source=NEXT), draw(source=''), END)
        self.finished(task)
        events = [event for event in self.stored_of(task['id'], ev.ACTIVITY_SNAPSHOT) if project_plan_words(event)]
        said = ['Project diagram drawn, version 1: <b>A</b>', 'Project diagram drawn, version 2: <b>A</b>', 'Project diagram removed: <b>A</b>']
        self.assertEqual(([project_plan_words(event) for event in events], len({event['messageId'] for event in events})), (said, 1))
        self.assertNotIn('flowchart', json.dumps(events))
        out = []
        steps = runner.Steps(SimpleNamespace(), {}, False)
        with patch.object(steps, '_say', out.append):
            for event in events:
                steps.take(event['type'], event, {})
        self.assertEqual(out, said)
        self.assertEqual([(params, newest) for method, params, newest in told if method == own.PROJECT_DIAGRAMS_CHANGED],
                         [({'projectId': self.project, 'names': ['flow']}, newest) for newest in ((1, FLOW), (2, NEXT), (3, ''))])


class WhoTests(DrawCase):
    def offers(self, **fields):
        self.go_on(END, **fields)
        return DRAW_PROJECT_DIAGRAM in self.offered(self.calls[-1])

    def test_who_has_it(self):
        self.assertTrue(self.offers())
        self.assertFalse(self.offers(project_id=None))
        self.assertFalse(self.offers(tools=['kit_read', presets.PLAN]))  # a saved agent's list, or a switch that is off
        self.assertEqual(presets.tool_names([DRAW_PROJECT_DIAGRAM, 'kit_read']), [PROJECT_PLANS, 'kit_read'])
        self.assertIn(DRAW_PROJECT_DIAGRAM, {*NEVER_OUTSIDE} & {*PLAN_CHANGES} & {*presets.PLAN_CHANGES} & {*presets.LOOP_TOOLS})
        self.assertEqual(presets.PLAN_CHANGES, PLAN_CHANGES)
        self.assertNotIn(DRAW_PROJECT_DIAGRAM, self.runtime.engine.kind('agent').tool_set({'kind': 'agent', 'tools': [PROJECT_PLANS]}, 'mcp', True).names())
        self.assertNotIn(DRAW_PROJECT_DIAGRAM, self.runtime.engine.kind('chat')._tool_set({'toolNames': [PROJECT_PLANS, DRAW_PROJECT_DIAGRAM]}, True).names())
        for listing in (None, {'clients': True}, {'preset': 'agent'}):
            self.assertNotIn(DRAW_PROJECT_DIAGRAM, {tool['name'] for tool in self.engine.list_tools(listing)['tools']})
        self.assertEqual(self.runtime.context.tools.get(DRAW_PROJECT_DIAGRAM).title, plan_change_titles()[DRAW_PROJECT_DIAGRAM])

    def test_it_is_refused_where_it_cannot_be_used_before_anything_else(self):
        tool = self.runtime.context.tools.get(DRAW_PROJECT_DIAGRAM)
        outside = self.run_agent(END, tools=[], project_id=None)
        for ctx, words in ((ToolContext(), 'it cannot be called by itself'), (ToolContext(run_id=self.earlier()['id'], profile='mcp'), 'it cannot be called by itself'),
                           (ToolContext(run_id=outside['id']), 'This session was in no project when the run began, so there is no diagram to change.')):
            for arguments in ({'name': 'flow'}, {'name': 'flow', 'source': FLOW, 'title': 'T'}, {'name': 'NO NAME'}):
                with self.assertRaises(ToolError) as caught:
                    tool.risk(arguments, ctx)
                self.assertIn(words, str(caught.exception))

    def test_a_sub_agent_and_a_review_have_none(self):
        self.db.settings.set(PROJECT_PLANS_ASKING, NEVER)
        one = self.plan(self.project, 'One', 'Text.\n', ['First'])
        self.child('Look.', answering(*new()), answering(piece('No.'), done()))
        self.script += [answering(piece(calls=[spawn('Look.', name='a')]), done()), answering(piece(calls=[wait('a', seconds=30)]), done()), answering(*END)]
        task = self.sent(send_params('Do it.', TARGET, tools=['spawn_agent', 'wait_agent', PROJECT_PLANS], project_id=self.project))
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(self.offered(self.asked['Look.'][0]), [PROJECT_PLANS])
        context_id = str(uuid.uuid4())
        self.db.runs.create_session(context_id, 'agent', 'A')
        self.engine.update_session({'contextId': context_id, 'projectId': self.project})
        self.engine.update_session({'contextId': context_id, 'planId': one, 'planWork': {'for': 'review', 'task': 1}})
        task = self.go_on(new(), END, context_id=context_id, project_id=None)
        self.finished(task)
        self.assertNotIn(DRAW_PROJECT_DIAGRAM, self.offered(self.calls[-1]))
        self.assertEqual(self.newest(), None)
        with self.assertRaises(ToolError) as caught:
            self.runtime.context.tools.get(DRAW_PROJECT_DIAGRAM).risk({'name': 'flow'}, ToolContext(run_id=task['id']))
        self.assertEqual(str(caught.exception), drawing.REVIEWS)

    def test_a_planning_run_draws_and_its_refusal_of_another_write_names_the_tool(self):
        self.db.settings.set(PLAN_FIRST, True)
        task = self.go_on(new(), tools=[PROJECT_PLANS, presets.PLAN, 'kit_write'])
        self.assertEqual(self.asked_for(task), ('flow', MADE))
        self.script += [answering(*new('b')), answering(piece(calls=[call('kit_write', key='a', lines=['x'])]), done()), answering(piece('The plan.'), done())]
        said = self.said(self.respond(task['id'], RUN))
        self.assertEqual((self.newest(), self.newest('b')), ((1, FLOW), (1, FLOW)))
        self.assertIn('with write_project_plan and update_project_tasks, and its diagrams with draw_project_diagram, and it is no approval of your plan', said[2])

    def test_what_a_session_s_calls_give_of_it(self):
        """A program an agent started and an outside client may read a session's diagrams and its plan: nothing of the project's stands there."""
        self.db.settings.set(PROJECT_PLANS_ASKING, NEVER)
        task = self.go_on(new(), END)
        self.finished(task)
        session = {'contextId': task['contextId']}
        for found in (self.engine.session_diagrams(session), self.engine.session_diagram({**session, 'name': 'flow'}), self.engine.session_plan(session), self.engine.session_plan_document(session)):
            self.assertEqual([word for word in ('flowchart', 'The flow') if word in json.dumps(found)], [])
        self.assertEqual(self.engine.session_diagrams(session)['diagrams'], [])


class ListTests(DrawCase):
    """What `project_plans` says of the diagrams."""

    def read(self, most=8192, **arguments):
        tool = self.runtime.context.tools.get(PROJECT_PLANS)
        ctx = ToolContext(run_id=self.earlier()['id'], caller=Caller('a41d', 'one', True, most * 2), result_bytes=most)
        found = tool.run(arguments, replace(ctx, risk=tool.risk(arguments, ctx)), None)
        said = found.summary or found.error
        self.assertLessEqual(len(said.encode()), most, said)
        return said

    def test_they_come_after_the_plans_and_a_plan_says_which_it_shows(self):
        self.assertNotIn('diagram', self.read())
        self.there('b', title=f'<b>"B"</b>{BIDI}')
        self.assertEqual(self.read(), f'This project has no plans yet.\nThe named diagrams of this project, which a plan shows by the name:\n{reading_plans.TITLES_OUTSIDE}\n- b, version 1: "<b>\\"B\\"</b>⟨U+202E⟩"')
        self.there('a', NEXT)
        self.there('gone')
        self.there('gone', '')
        self.plan(self.project, 'One', '# One\n\n' + block('b', 'none', 'gone'))
        finished = self.plan(self.project, 'Two', 'Text.\n')
        self.db.project_plans.change(finished, finished=True)
        said = self.read().split('\n')
        self.assertEqual(said[-3:], ['The named diagrams of this project, which a plan shows by the name:', '- a, version 1: "The flow"', '- b, version 1: "<b>\\"B\\"</b>⟨U+202E⟩"'])
        self.assertTrue(said[2].startswith('- 1 "One"'))
        self.assertNotIn('diagram', self.read(finished=True))
        self.assertIn('\nIts document shows these diagrams of the project: b (version 1).\n', self.read(plan=1))
        self.assertNotIn('Its document shows', self.read(plan=2))
        self.assertNotIn(FLOW, self.read())

    def test_every_one_is_reached_at_each_size(self):
        names = [f'diagram-{number:02}' for number in range(MOST_DIAGRAMS)]
        for name in names:
            self.there(name, title=f'{name} ' + 'é' * 150)
        for plans in (0, 30):
            for number in range(plans):
                self.plan(self.project, f'Plan {number} ' + 'é' * 60, block(*names))
            for most in (1024, 2048, 16384):
                with self.subTest(plans=plans, most=most):
                    found, given, pages = [], {}, 0
                    while True:
                        said = self.read(most, **given)
                        found += re.findall(r'^- (diagram-\d\d), version 1: ', said, re.M)
                        calls = [each for each in calls_in(said) if 'cursor' in each]
                        pages += 1
                        self.assertLess(pages, 60)
                        if not calls:
                            break
                        given = calls[-1]
                    self.assertEqual(found, names)
                    self.read(most, plan=1) if plans else None
        first = [each for each in calls_in(self.read(1024)) if 'cursor' in each][-1]
        while '.d.' not in first['cursor']:
            first = [each for each in calls_in(self.read(1024, **first)) if 'cursor' in each][-1]
        second = [each for each in calls_in(self.read(1024, **first)) if 'cursor' in each][-1]
        self.removed(self.drawings.get({'projectId': self.project, 'name': names[0]})[0]['id'])
        self.assertIn('Since the page before, diagrams were added, moved or taken out among those already given', self.read(1024, **second))
        self.assertIn('asks for something else', self.read(1024, **second, plan=1))


class LeftTests(LeftCase):
    def test_a_read_that_was_trimmed_is_no_look_and_says_how_it_is_read_again(self):
        """Nor is one a summary took in: then the agent is refused, and reads."""
        self.db.settings.set(MAX_OUTPUT, 200)
        self.db.settings.set(PROJECT_PLANS_ASKING, NEVER)
        long = 'flowchart LR\n' + '\n'.join(f'  A{number} --> B{number}' for number in range(900))
        self.kept(131072)
        self.fresh()
        run = self.run_agent(END, tools=[], project_id=self.project)
        self.db.project_diagrams.write(self.project, 'flow', lambda _newest: ('T', long), run['contextId'], run['id'])
        context = self.on('task', 1)
        self.ran(context, draw(), draw(), END, tools=ALL_TOOLS)
        room = self.noted(self.ran(context, tools=ALL_TOOLS))['room']
        self.kept(room['used'] + 200 + 4500)
        task = self.ran(context, reading(1, size=8000), reading(2, size=12000), draw(source=LAST), END, tools=ALL_TOOLS)
        trimmed, = self.trims(task)
        first, second = [each['content'] for each in trimmed['results'] if each['name'] == DRAW_PROJECT_DIAGRAM]
        self.assertEqual(first, trimming.DIAGRAM_WORDS.format('flow', 1, 'draw_project_diagram {"name": "flow"}'))
        self.assertEqual(second, trimming.DIAGRAM_LEFT)
        self.assertEqual(self.db.project_diagrams.get({'projectId': self.project, 'name': 'flow'})[0]['version'], 1)
        self.assertIn('you have not been given all of its newest version, 1', self.stored_of(task['id'], ev.TOOL_CALL_RESULT)[-1]['content'])
        self.kept(131072)
        self.ran(context, tools=ALL_TOOLS)

        def there():
            return [message['content'] for message in self.calls[-1]['messages'] if message['role'] == 'tool' and message['content'] in (first, second, trimming.PLAN_GONE)]
        self.assertEqual(there(), [first, second])
        # A run that reviews has not the tool, so neither its name nor its call is there; nor in what a compact after it is sent.
        self.works(context, 'review', 1)
        self.ran(context, tools=ALL_TOOLS)
        self.assertEqual(there(), [trimming.PLAN_GONE] * 2)
        self.works(context, 'task', 1)
        self.ran(context, tools=ALL_TOOLS)
        self.assertEqual(there(), [first, second])
        self.move(context, self.other)
        self.next(context)
        self.assertEqual(there(), [trimming.PLAN_GONE] * 2)
        self.move(context, self.project)
        self.works(context, 'review', 1)
        self.compacted(context)
        said = self.said()
        self.assertEqual((said.count(trimming.PLAN_GONE), first[:60] in said, second in said), (2, False, False))
        self.kept(131072)
        # One a summary took in: the whole was in the request, and is not any more.
        self.fresh()
        self.db.project_diagrams.write(self.project, 'flow', lambda _newest: ('T', FLOW), run['contextId'], run['id'])
        context = self.on('task', 1)
        self.assertIn('kept as version 2', self.stored_of(self.ran(context, draw(), draw(source=NEXT), END, tools=ALL_TOOLS)['id'], ev.TOOL_CALL_RESULT)[-1]['content'])
        self.compacted(context)
        self.kept(131072)
        task = self.ran(context, draw(source=LAST), END, tools=ALL_TOOLS)
        self.assertIn('you have not been given all of its newest version, 2', self.stored_of(task['id'], ev.TOOL_CALL_RESULT)[-1]['content'])


del Case, LeftCase
if __name__ == '__main__':
    unittest.main()
