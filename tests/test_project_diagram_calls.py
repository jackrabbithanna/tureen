"""Tureen's own calls on the named diagrams of a project (step 25, WP-468), in both forms of the engine (`engine_modes`): listed with the plans that show them, read by a
version and removed, each change told and none that is refused; an approval of what was shown, and refused where that is no longer so; what becomes of a session's diagrams as its plan is made the project's, and each refusal in words, after which all is as it was;
and what a name in a document is: in a project's plan, in a session's, and in the version of either that was approved, through each thing that can change then. Over the socket only: a command, one an
agent started, and an outside MCP client are given nothing of one, by these calls, by a session's or in a notice. No host and no display; every wait has a deadline."""
import json
import unittest

import engine_modes
from engine_kind import WAIT, until
from src import named_diagrams
from src.agent import plan as steps
from src.directory import SIGNALS, Directory
from src.engine import events as ev
from src.engine import names, own
from src.engine import records as rec
from src.engine.artifacts import read_whole
from src.engine.calls import OWN_ACCESS, WINDOW
from src.engine.errors import ClientNotPermittedError, InvalidParamsError, ProjectNotFoundError, ProjectPlanRefusedError
from src.named_diagrams import Shown
from src.project_diagram_store import MOST_DIAGRAMS
from test_engine import finishing
from test_mcp_door import INITIALIZE, DoorCase
from test_project_calls import ProjectCase
from test_project_diagram_store import FLOW, block, drawn
from test_project_plan_calls import PlanCallCase

DIAGRAM_CALLS = sorted(method for method in own.CALLS if method.startswith('projectDiagrams/'))
TABLES = ('project_plans', 'project_plan_versions', 'project_tasks', 'project_diagrams', 'project_diagram_versions', 'sessions', 'plan_documents', 'named_diagrams')


class DiagramCallCase(PlanCallCase):
    def setUp(self):
        super().setUp()
        self.project = self.put(name='Heron')['id']
        task = self.begin([[finishing]], self.project)
        self.reach(task['id'], rec.COMPLETED)
        self.context, self.run_id = task['contextId'], task['id']

    def draw(self, name='flow', source=FLOW, title='The flow', project=None, **more):
        """A diagram of the project, as an agent's run draws it."""
        return self.db.project_diagrams.write(project or self.project, name, drawn(source, title), self.context, self.run_id, **more)[0]['id']

    def own(self, name='flow', source='session flow', title='The session’s'):
        self.db.diagrams.write(self.context, self.run_id, name, drawn(source, title))

    def documented(self, text):
        self.db.runs.write_plan_document(self.context, self.run_id, lambda _newest: text)

    def listed(self):
        return self.call('list_project_diagrams', {'projectId': self.project})['diagrams']

    def read(self, name='flow', **more):
        return self.call('get_project_diagram', {'projectId': self.project, 'name': name, **more})

    def approve(self, plan, version=1, **diagrams):
        return self.call('approve_plan_version', {'id': plan, 'version': version, 'diagrams': diagrams})['plan']['approved']

    def drawn_told(self, notices):
        return self.told(notices, own.PROJECT_DIAGRAMS_CHANGED)

    def kept(self):
        with self.db._get_conn() as conn:
            return {table: [tuple(row) for row in conn.execute(f'SELECT * FROM {table}')] for table in TABLES}


class CallTests(DiagramCallCase):
    def test_they_are_listed_with_their_versions_and_the_plans_that_show_them(self):
        self.assertEqual(self.listed(), [])
        diagram = self.draw('flow', 'one', 'First', agent_id='c1', agent_name='reader', seen=True, at=5.0)
        self.draw('flow', 'two', 'The <b>flow</b>', at=6.0)
        self.draw('parts')
        plan = self.plan(self.project, 'Plan & <b>')
        self.write(plan, block('flow'))
        self.assertEqual(self.approve(plan, flow=2)['diagrams'], {'flow': 2})
        self.draw('flow', 'three', 'The <b>flow</b>', at=7.0)
        flow, parts = self.listed()
        self.assertEqual({key: flow[key] for key in ('id', 'name', 'title', 'version', 'plans')}, {
            'id': diagram, 'name': 'flow', 'title': 'The <b>flow</b>', 'version': 3, 'plans': [{'id': plan, 'number': 1, 'name': 'Plan & <b>', 'approved': 2}]})
        self.assertEqual(flow['versions'][2], {'name': 'flow', 'version': 1, 'at': rec.timestamp(5.0), 'title': 'First', 'size': 3, 'author': 'agent', 'seen': True,
                                               'contextId': self.context, 'taskId': self.run_id, 'by': {'id': 'c1', 'name': 'reader'}})
        self.assertEqual(([each['version'] for each in flow['versions']], 'by' in flow['versions'][0]), ([3, 2, 1], False))
        self.assertEqual((parts['name'], parts['plans']), ('parts', []))
        self.assertEqual(self.call('get_project', {'id': self.project})['counts']['diagrams'], 2)
        self.refusal(ProjectNotFoundError, 'list_project_diagrams', {'projectId': 'gone'})
        for params in ({}, {'id': diagram, 'name': 'flow'}, {'name': 'flow'}, {'id': diagram, 'version': 0}):
            self.refusal(InvalidParamsError, 'get_project_diagram', params)

    def test_one_is_read_by_its_id_or_its_name_and_removed_by_the_person(self):
        diagram = self.draw('flow', 'one')
        self.draw('flow', 'two')
        plan = self.plan(self.project)
        self.write(plan, block('flow'))
        self.approve(plan, flow=2)
        found = self.read()
        self.assertEqual((found['id'], found['diagram']['version'], found['diagram']['source'], [each['version'] for each in found['versions']]), (diagram, 2, 'two', [2, 1]))
        self.assertEqual(self.call('get_project_diagram', {'id': diagram}), found)
        self.assertEqual((self.read(version=1)['diagram']['source'], self.read(version=9)['diagram']), ('one', None))
        self.assertEqual(self.read('none'), {'id': None, 'diagram': None, 'versions': []})
        notices = engine_modes.heard(self.engine, WAIT)
        self.assertEqual(self.call('remove_project_diagram', {'id': 'gone'}), {'removed': False, 'plans': []})
        self.assertEqual(self.call('remove_project_diagram', {'id': diagram}), {'removed': True, 'plans': [{'id': plan, 'number': 1, 'name': 'One', 'approved': 2}]})
        self.assertEqual(self.call('remove_project_diagram', {'id': diagram}), {'removed': False, 'plans': []})
        found = self.read()
        self.assertEqual((found['id'], found['diagram'], [(each['version'], each['size'], each['author']) for each in found['versions']]),
                         (diagram, None, [(3, 0, 'person'), (2, 3, 'agent'), (1, 3, 'agent')]))
        self.assertEqual((self.read(version=2)['diagram']['source'], self.listed()), ('two', []))
        self.call('put_project_plan', {'id': plan, 'name': 'Two'})
        until(lambda: self.told(notices), WAIT)
        self.assertEqual((self.drawn_told(notices), len(self.told(notices))), ([{'projectId': self.project, 'names': ['flow']}], 1))

    def test_an_approval_of_what_is_no_longer_shown_is_refused_in_words_and_told_to_nobody(self):
        self.draw('flow')
        diagram = self.draw('parts')
        plan = self.plan(self.project)
        self.write(plan, block('flow', 'parts'))
        self.draw('flow', 'unseen')
        notices = engine_modes.heard(self.engine, WAIT)

        def refused(**diagrams):
            exc = self.refusal(ProjectPlanRefusedError, 'approve_plan_version', {'id': plan, 'version': 1, **({'diagrams': diagrams} if diagrams else {})})
            self.assertEqual(exc.message, 'A diagram that this plan shows was drawn again or removed since you looked at it, so nothing was approved. Look at it again.')
            self.assertEqual(exc.data['reason'], 'diagramsChanged')
            self.assertIsNone(self.get(plan)['approved'])
            return exc.data['diagrams']
        self.assertEqual([refused(flow=1, parts=1), refused(flow=2), refused()], [{'flow': 2, 'parts': 1}] * 3)
        self.call('remove_project_diagram', {'id': diagram})
        self.assertEqual(refused(flow=2, parts=1), {'flow': 2})
        self.assertEqual(self.approve(plan, flow=2)['diagrams'], {'flow': 2})
        for diagrams in ({'flow': 0}, {'flow': '2'}, {'flow': None}, ['flow']):
            self.refusal(InvalidParamsError, 'approve_plan_version', {'id': plan, 'version': 1, 'diagrams': diagrams})
        until(lambda: self.told(notices), WAIT)
        self.assertEqual(self.told(notices), [{'projectId': self.project, 'planIds': [plan]}])

    def test_a_project_deleted_says_how_many_go_and_tells_of_them(self):
        self.draw('flow')
        self.draw('parts')
        self.call('remove_project_diagram', {'id': self.draw('gone')})
        other = self.put(name='Other')['id']
        self.draw(project=other)
        self.assertEqual([self.call('get_project', {'id': each})['counts']['diagrams'] for each in (self.project, other)], [2, 1])
        notices = engine_modes.heard(self.engine, WAIT)
        self.call('delete_project', {'id': self.project})
        until(lambda: self.drawn_told(notices), WAIT)
        self.assertEqual(self.drawn_told(notices), [{'projectId': self.project, 'names': ['flow', 'parts']}])
        self.assertEqual((self.read(), self.call('get_project_diagram', {'projectId': other, 'name': 'flow'})['diagram']['source']),
                         ({'id': None, 'diagram': None, 'versions': []}, FLOW))

    def test_nothing_of_one_is_in_the_settings_file_a_session_s_export_or_a_run_s_log(self):
        self.draw('grey-heron', 'flowchart LR\n  Heron --> Pond', 'The heron’s way')
        self.call('remove_project_diagram', {'id': self.draw('grey-egret', 'flowchart LR\n  Heron --> Reed', 'The heron’s way')})
        held = [json.dumps(self.engine.export_settings({}), ensure_ascii=False)]
        for form in ('json', 'markdown'):
            held.append(read_whole(self.engine, self.engine.export_session({'contextId': self.context, 'format': form})['artifactId'])[0].decode())
        with self.db._get_conn() as conn:
            held.extend(row[0] for row in conn.execute('SELECT event FROM run_events'))
        for text in held:
            for words in ('grey-heron', 'grey-egret', 'Heron -->', 'The heron’s way'):
                self.assertNotIn(words, text)


class CopyTests(DiagramCallCase):
    def setUp(self):
        super().setUp()
        self.own('flow')
        self.own('parts', 'session parts')
        self.documented(block('flow', 'parts', 'none'))

    def copy(self, **more):
        return self.call('copy_session_plan', {'contextId': self.context, 'name': 'The Copy', **more})['plan']

    def refused(self, **diagrams):
        before = self.kept()
        exc = self.refusal(ProjectPlanRefusedError, 'copy_session_plan', {'contextId': self.context, 'name': 'The Copy', 'diagrams': diagrams})
        self.assertEqual(self.kept(), before)
        return exc

    def test_they_become_the_project_s_and_each_change_is_told_once(self):
        session = self.call('session_diagrams', {'contextId': self.context})
        notices = engine_modes.heard(self.engine, WAIT)
        plan = self.copy()
        until(lambda: self.told(notices) and self.drawn_told(notices), WAIT)
        self.assertEqual((self.told(notices), self.drawn_told(notices)),
                         ([{'projectId': self.project, 'planIds': [plan['id']]}], [{'projectId': self.project, 'names': ['flow', 'parts']}]))
        self.assertEqual([(each['name'], each['versions'][0]['author'], each['versions'][0]['contextId'], [plan['name'] for plan in each['plans']]) for each in self.listed()],
                         [('flow', 'copied', self.context, ['The Copy']), ('parts', 'copied', self.context, ['The Copy'])])
        self.assertEqual(self.call('session_diagrams', {'contextId': self.context}), session)
        self.assertEqual(self.approve(plan['id'], flow=1, parts=1)['diagrams'], {'flow': 1, 'parts': 1})

    def test_a_name_taken_is_asked_about_and_then_gets_another_or_is_the_project_s(self):
        self.draw('flow')
        self.draw('parts')
        notices = engine_modes.heard(self.engine, WAIT)
        exc = self.refused()
        self.assertEqual((exc.message, exc.data), ('This project already has diagrams named flow, parts, so nothing was saved. Give each another name, or use the one of the project.',
                                                   {'reason': 'diagramsTaken', 'names': ['flow', 'parts']}))
        plan = self.copy(diagrams={'flow': 'flow-2', 'parts': None})
        self.assertEqual(self.call('project_plan_version', {'id': plan['id']})['text'], block('flow-2', 'parts', 'none'))
        self.assertEqual((self.read('flow-2')['diagram']['source'], self.read()['diagram']['source'], self.read('parts')['diagram']['source']), ('session flow', FLOW, FLOW))
        until(lambda: self.drawn_told(notices), WAIT)
        self.assertEqual(self.drawn_told(notices), [{'projectId': self.project, 'names': ['flow-2']}])

    def test_with_none_written_no_diagram_is_told_of(self):
        self.draw('flow')
        self.draw('parts')
        notices = engine_modes.heard(self.engine, WAIT)
        plan = self.copy(diagrams={'flow': None, 'parts': None})
        self.call('remove_project_diagram', {'id': self.read()['id']})
        until(lambda: self.drawn_told(notices), WAIT)
        self.assertEqual((self.drawn_told(notices), self.told(notices)), ([{'projectId': self.project, 'names': ['flow']}], [{'projectId': self.project, 'planIds': [plan['id']]}]))

    def test_each_refusal_says_why_and_leaves_all_as_it_was(self):
        self.draw('flow')
        self.draw('there')
        said = {'flow': 'there'}, {'flow': 'parts'}, {'flow': 'new', 'parts': 'new'}, {'flow': '<b>'}, {'flow': 'new', 'parts': None}
        self.assertEqual([(exc.message, exc.data) for exc in (self.refused(**each) for each in said)], [
            ('The name there is used for another diagram, so nothing was saved.', {'reason': 'diagramNameTaken', 'diagram': 'flow', 'name': 'there'}),
            ('The name parts is used for another diagram, so nothing was saved.', {'reason': 'diagramNameTaken', 'diagram': 'flow', 'name': 'parts'}),
            ('The name new is used for another diagram, so nothing was saved.', {'reason': 'diagramNameTaken', 'diagram': 'parts', 'name': 'new'}),
            ('The name of a diagram has only lower-case letters, digits and hyphens, begins with a letter and is at most 64 characters long, so nothing was saved.',
             {'reason': 'diagramName', 'most': 64, 'diagram': 'flow'}),
            ('This project has no diagram named parts, so nothing was saved.', {'reason': 'diagramGone', 'diagram': 'parts'})])
        for number in range(MOST_DIAGRAMS - 3):
            self.draw(f'd{number}')
        exc = self.refused(flow='new')
        self.assertEqual((exc.message, exc.data), ('This project would have more than 50 diagrams, which is the most it may have, so nothing was saved. Remove one first.',
                                                   {'reason': 'manyDiagrams', 'most': 50}))
        self.refusal(InvalidParamsError, 'copy_session_plan', {'contextId': self.context, 'name': 'The Copy', 'diagrams': {'flow': 2}})

    def test_steps_alone_bring_none_whatever_is_said(self):
        given = ev.activity_snapshot('plan', steps.TYPE, {'steps': [{'step': 'One', 'status': steps.PENDING}]})
        task = self.begin([[lambda context: context.emit(given), finishing]], self.project)
        self.reach(task['id'], rec.COMPLETED)
        plan = self.call('copy_session_plan', {'contextId': task['contextId'], 'name': 'Steps', 'diagrams': {'flow': 'x'}})['plan']
        self.assertEqual((plan['versions'], len(plan['tasks']), self.listed()), ([], 1, []))


class NameTests(DiagramCallCase):
    """What a name in a document is (`named_diagrams`)."""

    def of_session(self, text, approved=None, project=True):
        return named_diagrams.read(self.engine, self.context, text, approved, self.project if project else None)

    def of_plan(self, text, approved=None):
        return named_diagrams.read_project(self.engine, self.project, text, approved)

    def test_a_diagram_after_many_names_of_none_is_read_and_can_be_approved(self):
        plan = self.call('put_project_plan', {'projectId': self.project, 'name': 'Many'})['plan']['id']
        text = block(*(f'none-{number}' for number in range(2 * named_diagrams.MOST)), 'flow')
        self.call('write_plan_version', {'id': plan, 'text': text, 'from': None})
        self.draw('flow')
        found = self.of_plan(text)
        self.assertEqual({name: shown.version for name, shown in found.items() if shown is not None}, {'flow': 1})
        self.assertEqual(len(found), 2 * named_diagrams.MOST + 1)
        shown = {name: each.version for name, each in found.items() if each is not None}
        self.assertEqual(self.call('approve_plan_version', {'id': plan, 'version': 1, 'diagrams': shown})['plan']['approved']['diagrams'], {'flow': 1})

    def test_one_name_in_both_places(self):
        self.own('flow')
        self.draw('flow')
        self.draw('parts', 'project parts', 'Parts')
        self.own('alone', 'a')
        text = block('flow', 'parts', 'alone', 'none', 'Not a name!')
        flow, parts, alone = Shown('flow', 1, 'session flow', 'The session’s'), Shown('parts', 1, 'project parts', 'Parts', of_project=True), Shown('alone', 1, 'a', 'The session’s')
        self.assertEqual(self.of_session(text), {'flow': flow, 'parts': parts, 'alone': alone, 'none': None, 'Not a name!': None})
        self.assertEqual(self.of_session(text, project=False), {'flow': flow, 'parts': None, 'alone': alone, 'none': None, 'Not a name!': None})
        self.assertEqual(self.of_plan(text), {'flow': Shown('flow', 1, FLOW, 'The flow', of_project=True), 'parts': parts, 'alone': None, 'none': None, 'Not a name!': None})
        self.db.diagrams.write(self.context, self.run_id, 'flow', drawn(''))  # the session's removed: the name is the project's
        self.assertEqual(self.of_session(text)['flow'], Shown('flow', 1, FLOW, 'The flow', of_project=True))
        self.assertEqual(named_diagrams.standing(block('parts'), self.of_session(text)), '```mermaid\nproject parts\n```\n')
        # No call on a session gives a project's.
        self.assertEqual([each['name'] for each in self.call('session_diagrams', {'contextId': self.context})['diagrams']], ['alone'])
        self.assertEqual(self.call('session_diagram', {'contextId': self.context, 'name': 'parts'}), {'diagram': None, 'versions': []})

    def test_what_stays_approved(self):
        diagram = self.draw('flow', 'as approved')
        self.draw('parts', 'p')
        plan = self.plan(self.project)
        text = block('flow', 'parts', 'late')
        self.write(plan, text)
        self.approve(plan, flow=1, parts=1)

        def approved():
            return self.of_plan(text, self.get(plan)['approved']['diagrams'])
        flow = Shown('flow', 1, 'as approved', 'The flow', None, True)
        parts = Shown('parts', 1, 'p', 'The flow', None, True)
        self.assertEqual(approved(), {'flow': flow, 'parts': parts, 'late': None})
        self.write(plan, 'Another version.', 1)
        self.assertEqual(approved(), {'flow': flow, 'parts': parts, 'late': None})
        self.draw('flow', 'again')
        self.draw('late', 'l')  # drawn after the approval, which names none of it
        late = Shown('late', 1, 'l', 'The flow', None, True)
        self.assertEqual(approved(), {'flow': flow._replace(newer=2), 'parts': parts, 'late': late})
        self.assertEqual(self.of_plan(text)['flow'], Shown('flow', 2, 'again', 'The flow', None, True))  # a version that is not the approved one
        for number in range(50):
            self.draw('flow', f'again {number}')
            self.write(plan, f'Text {number}', number + 2)
        self.assertEqual(approved()['flow'], flow._replace(newer=52))
        self.call('remove_project_diagram', {'id': diagram})
        self.assertEqual((approved()['flow'], self.of_plan(text)['flow']), (flow, None))  # removed: there is no newer one to show
        self.assertEqual(self.call('project_plan_version', {'id': plan, 'version': 1})['text'], text)
        self.assertEqual(self.approve(plan, **{name: each.version for name, each in approved().items()})['diagrams'], {'flow': 1, 'parts': 1, 'late': 1})  # approved again as it is shown
        self.draw('flow', 'anew')
        self.assertEqual(approved()['flow'], flow._replace(newer=54))
        self.call('approve_plan_version', {'id': plan, 'version': 51})  # another version is approved, and that one alone
        self.assertEqual(self.get(plan)['approved']['diagrams'], {})
        self.draw('flow', 'and again')
        self.assertIsNone(self.read(version=1)['diagram'])

    def test_a_session_s_approval_names_its_own_and_shows_a_project_s_at_its_newest(self):
        self.own('flow', 'session one')
        self.draw('parts', 'p1')
        text = block('flow', 'parts')
        self.own('flow', 'session two')
        self.draw('parts', 'p2')
        found = self.of_session(text, {'flow': 1})
        self.assertEqual(found, {'flow': Shown('flow', 1, 'session one', 'The session’s', 2), 'parts': Shown('parts', 2, 'p2', 'The flow', None, True)})


class WindowNoticeTests(unittest.TestCase):
    def test_a_view_is_told_which_and_once_attached_again_of_any_and_no_job_or_plan_is(self):
        directory = Directory.__new__(Directory)  # its notices alone: no engine, nothing read
        directory._listeners = {signal: [] for signal in SIGNALS}
        told = {signal: [] for signal in ('project-diagrams', 'project-plans', 'jobs')}
        for signal, given in told.items():
            directory.connect(signal, given.append)
        directory._notice({'method': own.PROJECT_DIAGRAMS_CHANGED, 'params': {'projectId': 'p', 'names': ['flow']}})
        self.assertEqual(told, {'project-diagrams': [{'projectId': 'p', 'names': ['flow']}], 'project-plans': [], 'jobs': []})
        directory._missed()
        self.assertEqual(told['project-diagrams'][1:], [{'projectId': None, 'names': []}])


class AccessTests(DoorCase):
    def test_every_call_is_the_window_s_alone_and_no_other_learns_of_one(self):
        self.assertEqual([method.partition('/')[2] for method in DIAGRAM_CALLS], ['get', 'list', 'remove'])
        self.assertEqual({OWN_ACCESS[method] for method in DIAGRAM_CALLS}, {WINDOW})
        project = self.engine.put_project({'name': 'Heron'})['project']['id']
        window, command = self.client('window'), self.client('command')
        self.marked = True
        marked, marked_window = self.client('command'), self.client('window')
        self.marked = False
        heard = [engine_modes.heard(engine_modes.SocketEngine(self.engine, client), WAIT) for client in (window, command, marked, marked_window)]
        context_id = self.session('window')
        window.update_session({'contextId': context_id, 'projectId': project})
        self.db.runs.start_run(context_id, 'run', 'agent', {}, {})
        with self.db._get_conn() as conn:
            conn.execute("UPDATE runs SET state=? WHERE id='run'", (rec.COMPLETED,))
            conn.commit()
        diagram = self.db.project_diagrams.write(project, 'grey-heron', drawn('flowchart LR\n  Heron --> Pond', 'The heron’s way'), context_id, 'run')[0]['id']
        door = self.door()
        told = [door.ask('initialize', INITIALIZE)]
        sent = {'list': {'projectId': project}, 'get': {'projectId': project, 'name': 'grey-heron'}, 'remove': {'id': diagram}}
        for method in DIAGRAM_CALLS:
            params = sent[method.partition('/')[2]]
            for client in (command, marked, marked_window):
                with self.subTest(method=method), self.assertRaises(ClientNotPermittedError):
                    getattr(client, own.CALLS[method])(params)
            told.append(door.ask(method, params))
            self.assertEqual(told[-1]['error']['code'], -32601)
        given = []
        for client in (command, marked, marked_window):
            self.assertEqual(client.session_diagram({'contextId': context_id, 'name': 'grey-heron'}), {'diagram': None, 'versions': []})
            self.assertEqual(client.session_diagrams({'contextId': context_id}), {'diagrams': []})
            given.extend([client.get_session({'contextId': context_id}), client.list_projects({}), client.get_project({'id': project}), client.list_sessions({}),
                          client.project_overview({'id': project})])
        for name in ('diagrams', 'plans', 'notes'):
            self.assertEqual([name in client.get_project({'id': project})['counts'] for client in (window, command, marked, marked_window)], [True, True, False, False])
        self.assertEqual(window.get_project_diagram(sent['get'])['diagram']['version'], 1)
        self.assertEqual(window.remove_project_diagram({'id': diagram})['removed'], True)
        window.put_project({'id': project, 'name': 'Heron 2'})
        for notices in heard:
            until(lambda notices=notices: any(item['method'] == own.PROJECTS_CHANGED for item in notices), WAIT)
        self.assertEqual([[item['params'] for item in notices if item['method'] == names.PROJECT_DIAGRAMS_CHANGED] for notices in heard],
                         [[{'projectId': project, 'names': ['grey-heron']}], [], [], []])
        told.append(door.ask('tools/list', {}))
        for text in (json.dumps(given, ensure_ascii=False), json.dumps(heard[1:], ensure_ascii=False), json.dumps(told, ensure_ascii=False)):
            for word in ('grey-heron', diagram, 'Heron -->', 'The heron’s way', names.PROJECT_DIAGRAMS_CHANGED):
                self.assertNotIn(word, text)


EXCLUDED: dict = {}
engine_modes.over_socket(globals(), ProjectCase, EXCLUDED)

if __name__ == '__main__':
    unittest.main()
