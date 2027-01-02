"""The plans of a project an agent is told of by name (step 25, WP-467): the part of the instructions, at most 1 KiB, whatever the names hold; which plans are in it, and that
it is the same bytes in every request of a run; who is told; that What Is Sent shows it; and who reads it in a run's record. Scripted models only. No host and no display."""
import json
import unittest
import uuid

import test_mcp_agent_runs
from engine_kind import WAIT, until
from src import project_words
from src.agent import loop, presets
from src.agent.request import send_params
from src.chat_run import send_params as chat_params
from src.engine import events as ev
from src.engine import plan_work
from src.engine import records as rec
from src.hidden_text import quoted
from src.tools.types import PROJECT_PLANS
from test_agent_loop import TARGET
from test_agent_subagents import SubagentCase, spawn, wait
from test_agent_summary import SummaryCase, summary
from test_agent_summary import reading as long_read
from test_chat_run import ChatCase, answering, call, done, piece
from test_engine import finishing, user
from test_mcp_door import DoorCase
from test_project_plans_tool import Plans
from test_project_store import add_collection
from test_recipe_agent import Case as RecipeAgentCase, for_agent
from test_tool_run import in_process

END = [piece('Done.'), done()]
LOOK = [piece(calls=[call('kit_read', key='a')]), done()]
TOOLS = (PROJECT_PLANS, 'kit_read')
LINES = '{} more are not named here; project_plans {{}} lists them all.'


def part(*lines):
    """The part with these lines, whole."""
    return '\n'.join((project_words.PLANS_WORDS, *lines, project_words.PLANS_END))


def rows(*names, approved=()):
    return [{'number': number, 'name': quoted(name, project_words.PLAN_NAME_BYTES)[0], 'approved': number in approved}
            for number, name in enumerate(names, 1)]


class WordsTests(unittest.TestCase):
    def test_the_part_as_a_model_reads_it(self):
        value = project_words.told_plans(rows('Release 1.0', 'Store', approved=(1,)))
        self.assertEqual(value, {'plans': [{'number': 1, 'name': '"Release 1.0"', 'approved': True}, {'number': 2, 'name': '"Store"', 'approved': False}], 'more': 0})
        self.assertEqual(project_words.plans_block(value), part('- plan 1, approved: "Release 1.0"', '- plan 2: "Store"'))
        self.assertIsNone(project_words.told_plans([]))
        plan = value['plans'][0]
        for wrong in (None, {}, {**value, 'x': 1}, {**value, 'more': -1}, {**value, 'more': True}, {'plans': [], 'more': 0}, {**value, 'plans': [{**plan, 'number': 0}]},
                      {**value, 'plans': [{**plan, 'name': 'a\nb'}]}, {**value, 'plans': [{**plan, 'approved': 1}]}, {**value, 'plans': [{**plan, 'done': 3}]}):
            with self.subTest(wrong=wrong):
                self.assertIsNone(project_words.plans_block(wrong))

    def test_names_past_one_kib_are_counted_and_none_is_cut(self):
        for name, count in (('Plan', 50), ('é' * 60, 50), ('\U0001fabf' * 100, 3), ('\u200b' * 100, 4)):
            with self.subTest(name=name[:4]):
                given = rows(*(name for _each in range(count)))
                value = project_words.told_plans(given)
                self.assertEqual(value['plans'], given[:len(value['plans'])])
                self.assertEqual(len(value['plans']) + value['more'], count)
                self.assertTrue(value['plans'] and value['more'])
                block = project_words.plans_block(value)
                self.assertLessEqual(len(block.encode()), project_words.PLANS_BYTES)
                self.assertEqual(block.split('\n')[-2], LINES.format(value['more']))
        whole = rows('\U0001fabf' * 100)
        self.assertEqual(json.loads(whole[0]['name']), '\U0001fabf' * 100)
        # One too long for what is left is passed over, and those after it are named.
        value = project_words.told_plans(rows('\U0001fabf' * 100, 'é' * 20, '\U0001fabf' * 100, 'Short'))
        self.assertEqual(([plan['number'] for plan in value['plans']], value['more']), ([1, 2, 4], 1))
        self.assertIn('\n1 more is not named here; ', project_words.plans_block(value))

    def test_no_client_sends_it(self):
        record = {'kind': 'agent', 'target': TARGET, project_words.PLANS: project_words.told_plans(rows('One'))}
        self.assertEqual(rec.check_request(record, from_client=False), record)
        with self.assertRaises(rec.InvalidRequest):
            rec.check_request(record)

    def test_a_marked_caller_is_given_none_whatever_it_holds(self):
        for value in (project_words.told_plans(rows('One')), {'plans': 'of another form'}, None):
            with self.subTest(value=value):
                self.assertEqual(plan_work.untold({'events': [{'request': {'kind': 'agent', project_words.PLANS: value}}]}), {'events': [{'request': {'kind': 'agent'}}]})

    def test_which_run_is_told(self):
        record = {'kind': 'agent', 'tools': [PROJECT_PLANS]}
        self.assertTrue(presets.told_of_plans(record, 'agent'))
        for other, profile in ((record, 'mcp'), ({**record, 'startedFor': {'client': 'a', 'agent': 'b'}}, 'agent'), ({**record, 'tools': ['read']}, 'agent'),
                               ({**record, 'tools': []}, 'tab'), ({**record, 'kind': 'recipe'}, 'agent'), ({'kind': 'chat', 'toolNames': [PROJECT_PLANS]}, 'tab')):
            with self.subTest(record=other, profile=profile):
                self.assertFalse(presets.told_of_plans(other, profile))


class NamedCase(Plans, SubagentCase):
    def setUp(self):
        super().setUp()
        self.project = self.engine.put_project({'name': 'Heron'})['project']['id']

    def go(self, *replies, context=None, tools=TOOLS, project=True, **more):
        """A run in the project, or the next of the session `context`; the task once it waits or ends."""
        self.script += [each if callable(each) else answering(*each) for each in replies or (END,)]
        task = self.sent(send_params('Do it.', TARGET, tools=list(tools), context_id=context, project_id=self.project if project and context is None else None, **more))
        return self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)

    @staticmethod
    def system(request):
        return request['messages'][0]['content']

    def told(self, index=-1):
        """The part as a request had it; None for none."""
        system = self.system(self.calls[index])
        if project_words.PLANS_WORDS not in system:
            self.assertNotIn(project_words.PLANS_END, system)
            return None
        self.assertEqual(system.count(project_words.PLANS_WORDS), 1)
        found = system[system.index(project_words.PLANS_WORDS):]
        return found[:found.index('\n' + project_words.PLANS_END) + 1 + len(project_words.PLANS_END)]

    def record(self, task):
        return self.db.runs.get_run(task['id'])['request']


class SentTests(NamedCase):
    """What the scripted model is sent."""

    def test_no_plan_one_and_several_by_their_numbers(self):
        task = self.go()
        self.assertEqual((self.told(), project_words.PLANS in self.record(task)), (None, False))
        self.plan(self.project, 'Store')
        task = self.go()
        self.assertEqual(self.told(), part('- plan 1: "Store"'))
        self.assertEqual(self.record(task)[project_words.PLANS], {'plans': rows('Store'), 'more': 0})
        two = self.plan(self.project, 'Calls', '# Calls\n')
        self.plan(self.project, 'A first one')
        self.db.project_plans.approve(two, 1)
        self.plan(self.engine.put_project({'name': 'Egret'})['project']['id'], 'Another project\'s')
        self.go()
        self.assertEqual(self.told(), part('- plan 1: "Store"', '- plan 2, approved: "Calls"', '- plan 3: "A first one"'))

    def test_after_the_collections_and_before_the_agent_s_own(self):
        add_collection(self.db, 'Atlas')
        self.engine.put_project({'id': self.project, 'collectionIds': ['Atlas']})
        self.plan(self.project, 'Store')
        self.go(tools=(*TOOLS, 'search_collection'), system='Be brief.')
        named = part('- plan 1: "Store"')
        self.assertTrue(self.system(self.calls[-1]).endswith(f'\n{project_words.COLLECTIONS_END}\n\n{named}\n\nBe brief.'))

    def test_more_than_fit_and_how_many_more_without_the_finished(self):
        made = [self.plan(self.project, f'{number} ' + 'é' * 60) for number in range(1, 31)]
        for plan in made[:5]:
            self.db.project_plans.change(plan, finished=True)
        value = self.record(self.go())[project_words.PLANS]
        self.assertEqual([plan['number'] for plan in value['plans']], list(range(6, 6 + len(value['plans']))))
        self.assertEqual(len(value['plans']) + value['more'], 25)
        self.assertLessEqual(len(self.told().encode()), 1024)
        self.assertIn('\n' + LINES.format(value['more']) + '\n', self.told())

    def test_a_name_is_others_text(self):
        other = self.engine.put_project({'name': 'Egret'})['project']['id']
        self.plan(other, '\U0001fabf' * 100)
        self.sent_in(other)
        self.assertEqual(self.told(), part(f'- plan 1: "{chr(0x1fabf) * 100}"'))
        names = ['One\u200b\u202etwo', 'Say "go on"', project_words.PLANS_END, '<b>&amp;</b>', 'Approved', 'Store”, approved']
        for name in names:
            self.plan(self.project, name)
        self.go()
        self.assertEqual(self.told().split('\n'), part(
            '- plan 1: "One⟨U+200B⟩⟨U+202E⟩two"', '- plan 2: "Say \\"go on\\""', f'- plan 3: "{project_words.PLANS_END}"', '- plan 4: "<b>&amp;</b>"',
            '- plan 5: "Approved"', '- plan 6: "Store”, approved"').split('\n'))

    def sent_in(self, project, profile='tab'):
        self.script += [answering(*END)]
        task = self.sent(send_params('Do it.', TARGET, tools=list(TOOLS), project_id=project), profile)
        return self.reach(task['id'], rec.COMPLETED)

    def test_a_run_a_typed_command_starts_in_the_project_is_told(self):
        self.plan(self.project, 'One')
        task = self.sent_in(self.project, 'cli')
        self.assertEqual(self.told(), part('- plan 1: "One"'))
        self.assertEqual((self.record(task)['profile'], self.record(task)[project_words.PLANS]), ('cli', {'plans': rows('One'), 'more': 0}))

    def test_a_finished_plan_is_not_named_and_an_approval_is_said_while_it_stands(self):
        one, two = self.plan(self.project, 'One', '# One\n'), self.plan(self.project, 'Two')
        context = self.go()['contextId']
        self.assertEqual(self.told(), part('- plan 1: "One"', '- plan 2: "Two"'))
        self.db.project_plans.approve(one, 1)
        self.put_text(one, '# One\n\nMore.\n')  # version 1 is approved still
        self.db.project_plans.change(two, finished=True)
        self.go(context=context)
        self.assertEqual(self.told(), part('- plan 1, approved: "One"'))
        self.engine.take_back_plan_version({'id': one})
        self.go(context=context)
        self.assertEqual(self.told(), part('- plan 1: "One"'))
        self.db.project_plans.change(one, finished=True)
        task = self.go(context=context)
        self.assertEqual((self.told(), project_words.PLANS in self.record(task)), (None, False))

    def test_the_switch_goes_by_the_run(self):
        self.plan(self.project, 'One')
        first = self.go()
        context = first['contextId']
        for tools, there in ((('kit_read',), False), (TOOLS, True)):
            with self.subTest(tools=tools):
                task = self.go(context=context, tools=tools)
                self.assertEqual((self.told() is not None, project_words.PLANS in self.record(task)), (there, there))

        def off(_kwargs):
            self.engine.update_session({'contextId': context, 'settings': {'request': {'tools': ['kit_read']}}})
            return iter(LOOK)
        self.go(off, END, context=context)
        self.assertEqual([self.told(at) for at in (-2, -1)], [part('- plan 1: "One"')] * 2)

    def test_the_switch_turned_off_for_the_session_goes_by_the_next_run(self):
        self.plan(self.project, 'One')
        context = str(uuid.uuid4())
        self.db.runs.create_session(context, 'agent', 'A')
        for tools, there in ((TOOLS, True), (('kit_read',), False), (TOOLS, True)):
            with self.subTest(tools=tools):
                self.engine.update_session({'contextId': context, 'projectId': self.project, 'settings': {'request': {'tools': list(tools)}}})
                self.script += [answering(*END)]
                task = self.sent(send_params('Do it.', TARGET, context_id=context))  # which names no tools
                self.reach(task['id'], rec.COMPLETED)
                self.assertEqual(self.record(task)['tools'], list(tools))
                self.assertEqual((self.told() is not None, project_words.PLANS in self.record(task)), (there, there))

    def test_a_session_in_no_project_is_sent_what_it_was(self):
        self.plan(self.project, 'One')
        for tools in (TOOLS, ('kit_read',)):
            task = self.go(project=False, tools=tools)
            self.assertFalse(project_words.PLANS in self.record(task))
        self.assertEqual(self.system(self.calls[-1]), self.system(self.calls[-2]))

    def test_a_sub_agent_is_told_where_it_has_the_tool(self):
        self.plan(self.project, 'One', '# One\n')
        self.db.project_plans.approve(self.plan(self.project, 'Two', '# Two\n'), 1)
        for name in ('Look.', 'Count.'):
            self.child(name, answering(piece('Looked.'), done()))
        task = self.go([piece(calls=[spawn('Look.', name='a'), spawn('Count.', name='b', tools=['kit_read'])]), done()],
                       [piece(calls=[wait('a', 'b', all=True, seconds=30)]), done()], END, tools=(*TOOLS, 'spawn_agent', 'wait_agent'))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        named = part('- plan 1: "One"', '- plan 2, approved: "Two"')
        self.assertEqual(self.told(), named)
        for name, there in (('Look.', True), ('Count.', False)):
            with self.subTest(child=name):
                request, = self.asked[name]
                self.assertEqual(PROJECT_PLANS in [tool['function']['name'] for tool in request['tools']], there)
                self.assertEqual((self.system(request).count(named), self.system(request).count(project_words.PLANS_WORDS)), (there, there))


class KeptTests(NamedCase):
    """The same bytes for a run, whatever happens beside it."""

    def setUp(self):
        super().setUp()
        self.one, self.two = self.plan(self.project, 'One', '# One\n', ['First', 'Second']), self.plan(self.project, 'Two')

    def changed(self):
        """What another session and the person do meanwhile."""
        self.plan(self.project, 'Three')
        self.db.project_plans.change(self.one, name='One anew')
        self.db.project_plans.change(self.two, finished=True)
        self.db.project_plans.approve(self.one, 1)
        self.change(self.one, 1, status='done')

    def test_a_change_beside_a_run_changes_none_of_its_requests_and_the_next_has_it(self):
        def meanwhile(_kwargs):
            self.changed()
            return iter(LOOK)
        context = self.go(meanwhile, LOOK, END)['contextId']
        self.assertEqual(len(self.calls), 3)
        self.assertEqual({self.system(request) for request in self.calls}, {self.system(self.calls[0])})
        self.assertEqual(self.told(), part('- plan 1: "One"', '- plan 2: "Two"'))
        self.go(context=context)
        self.assertEqual(self.told(), part('- plan 1, approved: "One anew"', '- plan 3: "Three"'))

    def test_marks_change_nothing_in_the_next_run_either(self):
        context = self.go()['contextId']
        for number in (1, 2):
            self.change(self.one, number, status='done')
            self.go(context=context)
        self.assertEqual({self.system(request) for request in self.calls}, {self.system(self.calls[0])})
        self.assertIsNotNone(self.told())

    def test_a_restart_while_the_run_waits(self):
        task = self.go([piece(calls=[call('kit_network', url='https://example.org')]), done()], tools=(*TOOLS, 'kit_network'))
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.changed()
        self.restart()
        self.script += [answering(*END)]
        self.assertEqual(self.respond(task['id'], 'allow_once')['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.system(self.calls[0]), self.system(self.calls[1]))
        self.assertEqual(self.told(), part('- plan 1: "One"', '- plan 2: "Two"'))

    def test_what_is_sent_shows_it_before_and_after(self):
        def shown(found):
            return [(each['kind'], each['text']) for each in found['parts'] if each['kind'] == 'plans']
        context = self.go()['contextId']
        self.changed()
        params = {'tools': list(TOOLS), 'context_id': context}
        preview = self.engine.instructions_preview(send_params('-', TARGET, **params))
        self.go(context=context)
        kept = self.engine.run_instructions({'contextId': context})
        self.assertEqual(shown(preview), [('plans', self.told())])
        self.assertEqual(preview['parts'], kept['parts'])
        self.assertEqual('\n\n'.join(each['text'] for each in kept['parts']), self.system(self.calls[-1]))
        new = self.engine.instructions_preview(send_params('-', TARGET, tools=list(TOOLS), project_id=self.project))  # one not made yet
        self.assertEqual(shown(new), shown(preview))
        self.assertEqual(shown(self.engine.instructions_preview(send_params('-', TARGET, **{**params, 'tools': ['kit_read']}))), [])


class SummaryTests(SummaryCase, Plans):
    def test_a_summary_in_the_run_leaves_it_as_it_was(self):
        project = self.engine.put_project({'name': 'Heron'})['project']['id']
        plan = self.plan(project, 'One')
        rounds = [long_read(number) for number in (1, 2, 3)]

        def go(*replies):
            return self.run_agent(*replies, target=rec.target('a41d', 'small'), tools=list(TOOLS), project_id=project)
        self.unknown()
        sizes = [ours[loop.CONTEXT]['tokens'] for ours in self.ends(go(*rounds, END)['id'])]
        self.kept(self.between(sizes, 3))
        first = len(self.calls)
        self.script += [answering(*each) for each in rounds[:2]]

        def renamed(_kwargs):
            self.db.project_plans.change(plan, name='Other')
            return iter(rounds[2])
        self.script.append(renamed)
        task = go(summary(), END)
        self.assertEqual((task['status']['state'], len(self.summaries(task['id']))), (rec.COMPLETED, 1))
        asked = [request['messages'][0]['content'] for request in self.calls[first:]]
        told = [system for system in asked if project_words.PLANS_WORDS in system]
        self.assertEqual((len(told), len(set(told))), (4, 1))
        self.assertIn(part('- plan 1: "One"'), told[0])


class ChatTests(Plans, ChatCase):
    def test_a_chat_with_the_tool_is_not_told(self):
        project = self.engine.put_project({'name': 'Heron'})['project']['id']
        self.plan(project, 'One')
        self.script += [answering(*END)]
        task = self.engine.send(chat_params(self.settings(), 'What is planned?', tool_names=[PROJECT_PLANS], project_id=project))
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual([tool['function']['name'] for tool in self.calls[0]['tools']], [PROJECT_PLANS])
        self.assertNotIn(project_words.PLANS_WORDS, json.dumps(self.calls[0]['messages']))
        self.assertNotIn(project_words.PLANS, self.db.runs.get_run(task['id'])['request'])


class RecipeTests(Plans, RecipeAgentCase):
    def test_a_recipe_s_run_in_the_project_is_not_told(self):
        project, context = self.engine.put_project({'name': 'Heron'})['project']['id'], str(uuid.uuid4())
        self.plan(project, 'One')
        self.run_recipe(for_agent(), [piece('Tidied.'), done()], context_id=context)
        self.engine.update_session({'contextId': context, 'projectId': project})
        task = self.run_recipe(for_agent(), [piece('Tidied.'), done()], context_id=context)
        self.assertEqual(self.db.runs.get_session(context)['project_id'], project)
        self.assertNotIn(project_words.PLANS_WORDS, self.calls[-1]['messages'][0]['content'])
        self.assertNotIn(project_words.PLANS, self.db.runs.get_run(task['id'])['request'])


class OutsideTests(Plans, test_mcp_agent_runs.Case):
    def test_a_run_of_an_outside_client_is_not_told_even_in_the_project(self):
        project, context = self.engine.put_project({'name': 'Heron'})['project']['id'], str(uuid.uuid4())
        self.plan(project, 'One')
        self.db.runs.create_session(context, 'agent', 'A')
        self.engine.update_session({'contextId': context, 'projectId': project})
        for profile, there in (('mcp', False), ('tab', True)):
            with self.subTest(profile=profile):
                self.script += [answering(*END)]
                task = in_process(self.engine).send(send_params('Do it.', TARGET, tools=list(TOOLS), context_id=context), profile)
                self.reach(task['id'], rec.COMPLETED)
                self.assertEqual(project_words.PLANS_WORDS in self.calls[-1]['messages'][0]['content'], there)
                self.assertEqual(project_words.PLANS in self.db.runs.get_run(task['id'])['request'], there)


class AccessTests(DoorCase):
    def test_a_window_and_a_typed_command_read_it_in_the_record_and_a_marked_one_and_an_outside_client_do_not(self):
        window, command = self.client('window'), self.client('command')
        self.marked = True
        marked = self.client('command')
        self.marked = False
        project = window.put_project({'name': 'Heron'})['project']['id']
        window.put_project_plan({'projectId': project, 'name': 'Grey bird'})
        context = self.session('window')
        window.update_session({'contextId': context, 'projectId': project})
        self.kinds['agent'].script(context, [[finishing]])
        run = window.send(rec.send_params(user('Go', context), rec.request_record('agent', target=TARGET, tools=[PROJECT_PLANS])))['id']
        self.reach(run, rec.COMPLETED)
        member = {'plans': rows('Grey bird'), 'more': 0}
        for name, client, told in (('window', window, True), ('command', command, True), ('marked', marked, False)):
            items: list = []
            client.subscribe_events({'taskId': run}, items.append, lambda _reason: None)
            until(lambda items=items: any(ev.RUN_FINISHED in json.dumps(item) for item in items), WAIT)
            changes: list = []
            client.subscribe_task({'id': run}, changes.append, lambda _reason: None)
            with_record = {'runs/get': client.get_run({'taskId': run}), 'sessions/read': client.read_session({'contextId': context}),
                           'events/read': client.read_events({'taskId': run}), 'events/subscribe': items}
            without = {'GetTask': client.get_task({'id': run}), 'ListTasks': client.list_tasks({'contextId': context}), 'SubscribeToTask': changes,
                       'sessions/context': client.session_context({'contextId': context}), 'sessions/get': client.get_session({'contextId': context})}
            for method, found in with_record.items():
                with self.subTest(client=name, method=method):
                    said = json.dumps(found)
                    self.assertIn(PROJECT_PLANS, said)  # the record is there, with its tools
                    self.assertEqual((json.dumps(project_words.PLANS) in said, 'Grey bird' in said), (told, told))
            for method, found in without.items():
                with self.subTest(client=name, method=method):
                    self.assertNotIn('Grey bird', json.dumps(found))
            self.assertEqual(client.get_run({'taskId': run})['request'].get(project_words.PLANS), member if told else None)
        door = self.door()
        for method, params in (('runs/get', {'taskId': run}), ('sessions/read', {'contextId': context}), ('events/read', {'taskId': run}), ('GetTask', {'id': run})):
            with self.subTest(client='outside', method=method):
                answer = door.ask(method, params)
                self.assertIn('error', answer)
                self.assertNotIn('Grey bird', json.dumps(answer))


if __name__ == '__main__':
    unittest.main()
