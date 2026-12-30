"""A project's collections in its runs (step 23, WP-437), below the window: the block of names an agent is sent, at most 1 KiB, whatever
the names hold; what a scripted model receives, an agent's and its sub-agent's, in the project a run began in, also where the session is
moved while it works, and from run to run as the collections change; `list_models` in a project's run and in any other; what a move
says; and an outside MCP client, which sees no difference. No display, and no embedding model."""
import json
import threading
import unittest
import uuid

import test_mcp_agent_runs
from provider_fixture import provider_patch
from src import project_words
from src.agent import notes
from src.agent.request import send_params
from src.engine import records as rec
from src.settings_registry import MCP_COLLECTIONS
from test_agent_loop import TARGET
from test_agent_stuck import gated
from test_agent_subagents import SubagentCase, spawn, wait
from test_chat_run import answering, call, done, piece
from test_memory import Memory
from test_recipe_agent import ORCHESTRATOR
from test_recipe_run import RecipeCase, prompted
from test_project_store import add_collection

LISTS = [call('list_models', kind='collections')]
MARKUP = '<b>&amp; “all”'
BLOCK = f'{project_words.COLLECTIONS_WORDS}\n%s\n{project_words.COLLECTIONS_END}'


def named(*names):
    """The block that names these, whole."""
    return BLOCK % '\n'.join(f'- {name}' for name in names)


class WordsTests(unittest.TestCase):
    def test_the_block_as_a_model_reads_it(self):
        value = project_words.told('Heron', [('1', 'Atlas'), ('2', 'Manuals')])
        self.assertEqual(value, {'project': 'Heron', 'names': ['Atlas', 'Manuals'], 'more': 0, 'ids': ['1', '2']})
        self.assertEqual(project_words.collections_block(value), named('Atlas', 'Manuals'))
        self.assertIsNone(project_words.told('Heron', []))
        for wrong in (None, {}, {**value, 'more': -1}, {**value, 'ids': []}, {**value, 'names': ['a\nb']}, {**value, 'x': 1}):
            self.assertIsNone(project_words.collections_block(wrong))
            self.assertEqual(project_words.collection_ids({project_words.COLLECTIONS: wrong}), ())

    def test_names_past_one_kib_are_counted_and_none_is_cut(self):
        for letters, count in (('é' * 60, 200), ('z' * 2000, 3), ('a', 400)):
            names = [f'{letters}{number}' for number in range(count)]
            value = project_words.told('Heron', [(str(number), name) for number, name in enumerate(names)])
            with self.subTest(letters=letters[:2]):
                self.assertEqual((len(value['ids']), len(value['names']) + value['more']), (count, count))
                self.assertTrue(set(value['names']) <= set(names))
                for lists in (True, False):
                    block = project_words.collections_block(value, lists)
                    self.assertLessEqual(len(block.encode()), project_words.COLLECTIONS_BYTES)
                    lines = block.split('\n')
                    self.assertEqual(lines[1:-2], [f'- {name}' for name in value['names']])
                    self.assertTrue(lines[-2].startswith(f'{value["more"]} more are not named here'))
                    self.assertEqual('list_models' in lines[-2], lists)
        # One too long is passed over, and those after it are named.
        value = project_words.told('Heron', [('1', 'a' * 2000), ('2', 'Short')])
        self.assertEqual((value['names'], value['more']), (['Short'], 1))
        self.assertIn('\n1 more is not named here', project_words.collections_block(value))

    def test_no_client_sends_them(self):
        value = project_words.told('Heron', [('1', 'Atlas')])
        with self.assertRaises(rec.InvalidRequest):
            rec.check_request({'kind': 'agent', 'target': TARGET, project_words.COLLECTIONS: value})


class SentTests(Memory, SubagentCase):
    """What the scripted model is sent."""

    def project(self, name, *collections):
        for each in collections:
            if each not in [row['id'] for row in self.db.knowledge.knowledge_collections()]:
                add_collection(self.db, each)
        return self.engine.put_project({'name': name, 'collectionIds': list(collections)})['project']['id']

    def begun(self, *replies, project=None, context=None, tools=('search_collection', 'list_models')):
        self.script += replies
        return self.sent(send_params('Do it.', TARGET, tools=list(tools), context_id=context or str(uuid.uuid4()), project_id=project))

    def ran(self, *replies, **how):
        """The run, ended, and the system prompt of its last request."""
        task = self.reach(self.begun(*(replies or [answering(piece('Done.'), done())]), **how)['id'], rec.COMPLETED)
        return task, self.system(self.calls[-1])

    @staticmethod
    def system(request):
        return request['messages'][0]['content']

    def record(self, task):
        return self.db.runs.get_run(task['id'])['request']

    def listed(self, task):
        """What `list_models` gave the run: the summary line and the collections."""
        summary, _line, value = self.results(task['id'])[-1].partition('\n')
        return summary, json.loads(value)['collections']

    def test_an_agent_and_its_sub_agent_are_told_after_the_notes_and_nobody_else_is(self):
        project, bare = self.project('Heron', 'Atlas', MARKUP), self.project('Bare')
        self.note('Tests run with make check.')
        self.child('Look.', answering(piece('Looked.'), done()))
        self.ran(answering(piece(calls=[spawn('Look.', name='a')]), done()), answering(piece(calls=[wait('a', seconds=30)]), done()),
                 answering(piece('Done.'), done()), project=project, tools=('search_collection', 'spawn_agent', 'wait_agent', 'recall'))
        self.assertEqual(len(self.asked['Look.']), 1)
        for request in (*self.calls, *self.asked['Look.']):
            system = self.system(request)
            self.assertEqual(system.count(named(MARKUP, 'Atlas')), 1)
            self.assertLess(system.index(notes.ENDS), system.index(project_words.COLLECTIONS_WORDS))
        for how in ({}, {'project': bare}, {'project': project, 'tools': ('list_models',)}, {'project': project, 'tools': ()}):
            with self.subTest(**how):
                task, system = self.ran(**how)
                self.assertNotIn(project_words.COLLECTIONS_WORDS, system)
                self.assertEqual(project_words.COLLECTIONS in self.record(task), how.get('tools') == ('list_models',))

    def test_no_name_ends_the_block_or_is_two_lines(self):
        names = ['One\nTwo\u2028Three', project_words.COLLECTIONS_END, MARKUP]
        _task, system = self.ran(project=self.project('Heron', *names))
        lines = system[system.index(project_words.COLLECTIONS_WORDS):].split('\n')
        self.assertEqual(lines.count(project_words.COLLECTIONS_END), 1)
        told = lines[1:lines.index(project_words.COLLECTIONS_END)]
        self.assertEqual(sorted(told), sorted(['- One⟨U+000A⟩Two⟨U+2028⟩Three', f'- {project_words.COLLECTIONS_END}', f'- {MARKUP}']))

    def test_a_run_keeps_what_it_began_with_while_its_session_is_moved_and_the_next_has_the_other_s(self):
        one, two, context = self.project('One', 'Atlas'), self.project('Two', 'Atlas', 'Manuals'), str(uuid.uuid4())
        entered, go = threading.Event(), threading.Event()
        self.addCleanup(go.set)
        first = self.begun(gated(entered, go, piece(calls=LISTS), done()), answering(piece('Done.'), done()),
                           project=one, context=context)
        self.assertTrue(entered.wait(15))
        self.engine.update_session({'contextId': context, 'projectId': two})
        go.set()
        first = self.reach(first['id'], rec.COMPLETED)
        self.assertEqual([self.system(request).count(named('Atlas')) for request in self.calls], [1, 1])
        self.assertEqual([each['name'] for each in self.listed(first)[1] if each.get('project')], ['Atlas'])
        second, system = self.ran(context=context)
        self.assertIn(named('Atlas', 'Manuals'), system)  # one is in both projects
        self.assertEqual([self.record(task)[project_words.COLLECTIONS]['project'] for task in (first, second)], ['One', 'Two'])

    def test_a_run_taken_up_after_a_restart_names_what_it_began_with(self):
        project = self.project('Heron', 'Atlas')
        task = self.begun(answering(piece(calls=[call('kit_network', url='https://example.org')]), done()), project=project,
                          tools=('kit_network', 'search_collection'))
        self.reach(task['id'], rec.AUTH_REQUIRED)
        add_collection(self.db, 'Manuals')
        self.engine.put_project({'id': project, 'collectionIds': ['Manuals']})
        self.restart()
        self.script += [answering(piece('Done.'), done())]
        self.assertEqual(self.respond(task['id'], 'allow_once')['status']['state'], rec.COMPLETED)
        self.assertEqual([self.system(request).count(named('Atlas')) for request in self.calls], [1, 1])
        self.assertNotIn('Manuals', self.system(self.calls[-1]))

    def test_the_name_a_model_is_told_finds_its_collection(self):
        found = test_mcp_agent_runs.add_collection(self.runtime.context.storage, ' Two\nLines ')
        self.enterContext(provider_patch('list_models', return_value=[test_mcp_agent_runs.TAG]))
        self.enterContext(provider_patch('embed', return_value={'embeddings': [[1, 0]]}))
        project = self.engine.put_project({'name': 'Heron', 'collectionIds': [found]})['project']['id']

        def searches(request):
            """The name as the block of the request has it, given back."""
            name, = [line[2:] for line in self.system(request).split('\n') if line.startswith('- Two')]
            self.assertEqual(name, 'Two⟨U+000A⟩Lines')
            return answering(piece(calls=[call('search_collection', collection=name, query='Alpha?')]), done())(request)
        task, _system = self.ran(searches, answering(piece('Done.'), done()), project=project)
        self.assertTrue(self.results(task['id'])[0].startswith('2 passages found in the collection '), self.results(task['id']))
        # Two that read alike are told apart by their ids, as two of one name are.
        other = test_mcp_agent_runs.add_collection(self.runtime.context.storage, 'two\nlines')
        task, _system = self.ran(searches, answering(piece('Done.'), done()), project=project)
        said, = self.results(task['id'])
        self.assertTrue(said.startswith('More than one collection is named Two⟨U+000A⟩Lines.') and found in said and other in said, said)

    def test_each_run_has_the_collections_as_they_are_when_it_begins(self):
        project, context = self.project('Heron', 'Atlas', 'Manuals', 'Papers'), str(uuid.uuid4())
        self.assertIn(named('Atlas', 'Manuals', 'Papers'), self.ran(project=project, context=context)[1])
        self.engine.delete_collection({'id': 'Atlas'})
        self.db.knowledge.rename_knowledge_collection('Papers', 'Letters')
        self.assertIn(named('Letters', 'Manuals'), self.ran(context=context)[1])
        self.engine.put_project({'id': project, 'collectionIds': ['Manuals']})
        self.assertIn(named('Manuals'), self.ran(context=context)[1])
        self.engine.update_session({'contextId': context, 'projectId': None})
        self.assertNotIn(project_words.COLLECTIONS_WORDS, self.ran(context=context)[1])

    def test_list_models_gives_the_project_s_first_and_marks_them(self):
        for name in ('Atlas', 'Birds', 'Manuals', 'Papers'):
            add_collection(self.db, name)
        lists = (answering(piece(calls=LISTS), done()), answering(piece('Done.'), done()))
        plain_words, plain = self.listed(self.ran(*lists)[0])
        self.assertFalse(any('project' in each for each in plain))
        words, found = self.listed(self.ran(*lists, project=self.project('Heron', 'Manuals', 'Birds'))[0])
        mine = [each for each in plain if each['id'] in ('Birds', 'Manuals')]
        rest = [each for each in plain if each['id'] in ('Atlas', 'Papers')]
        self.assertEqual(found, [*({**each, 'project': True} for each in mine), *rest])
        self.assertEqual(words, plain_words + ' The first 2, marked project, are of the project this session is of.')

    def test_a_chat_with_the_tool_has_them_marked_and_its_prompt_says_nothing(self):
        project = self.project('Heron', 'Atlas')
        self.script += [answering(piece('Hello.'), done())]
        message = {'messageId': str(uuid.uuid4()), 'contextId': str(uuid.uuid4()), 'role': 'ROLE_USER', 'parts': [{'text': 'Go'}],
                   'metadata': rec.start_metadata(project_id=project)}
        task = self.sent(rec.send_params(message, rec.request_record('chat', target=TARGET, toolNames=['list_models'])))
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(self.record(task)[project_words.COLLECTIONS]['ids'], ['Atlas'])
        self.assertNotIn(project_words.COLLECTIONS_WORDS, json.dumps(self.calls[-1]['messages']))

    def test_a_move_says_the_collections_only_of_an_agent_that_may_search(self):
        project = self.project('Heron', 'Atlas')
        for tools, searches in ((('search_collection',), True), (('list_models',), False)):
            context = str(uuid.uuid4())
            self.engine.save_draft({'draft': {'id': context, 'mode': 'agent', 'text': 'x', 'revision': 1,
                                              'settings': {'tools': list(tools)}}})
            effects = self.engine.move_effects({'draftId': context, 'projectId': project})
            self.assertEqual(effects['searches'], searches)


class RecipeTests(RecipeCase):
    def test_a_recipe_s_run_in_the_project_is_told_where_it_may_search(self):
        add_collection(self.db, 'Atlas')
        project, context = self.engine.put_project({'name': 'Heron', 'collectionIds': ['Atlas']})['project']['id'], str(uuid.uuid4())
        for tools, count, put in ((['search_collection'], 0, None), (['search_collection'], 1, project), (['kit_read'], 0, project)):
            if put is not None:
                self.engine.update_session({'contextId': context, 'projectId': put})
            with self.subTest(tools=tools, project=put is not None):
                self.script += [answering(piece('Done.'), done())]
                task = self.play(prompted('Sum it up.', tools=tools, roles=ORCHESTRATOR), context_id=context)
                self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
                system = self.calls[-1]['messages'][0]['content']
                self.assertEqual((system.count(named('Atlas')), system.count(project_words.COLLECTIONS_WORDS)), (count, count))
                self.assertEqual(project_words.COLLECTIONS in self.record(task['id']), bool(count))


class OutsideTests(Memory, test_mcp_agent_runs.Case):
    def test_an_outside_client_and_its_agent_see_no_project(self):
        notes_id = test_mcp_agent_runs.add_collection(self.runtime.context.storage, 'Notes')
        self.engine.set_setting({'key': MCP_COLLECTIONS, 'value': [notes_id]})
        self.enterContext(provider_patch('list_models', return_value=[test_mcp_agent_runs.TAG]))
        self.enterContext(provider_patch('embed', return_value={'embeddings': [[1, 0]]}))
        self.allow(self.agent())
        client = self.client()

        def seen():
            before = len(self.calls)
            self.script += [answering(piece(calls=LISTS), done()), test_mcp_agent_runs.answers('Done.')]
            self.assertFalse(self.run_it(client)['isError'])
            run = self.agents_runs()[0]
            self.assertNotIn(project_words.COLLECTIONS, self.db.runs.get_run(run['id'])['request'])
            return (client.tool('list_models', {'kind': 'collections'})['result'], client.tool('search_collection', {
                'collection': 'Notes', 'query': 'Alpha?'})['result']['structuredContent']['hits'], self.results(run['id']),
                [request['messages'][0]['content'] for request in self.calls[before:]], self.names(client))
        found = seen()
        self.engine.put_project({'name': 'Heron', 'collectionIds': [notes_id]})
        self.assertEqual(seen(), found)
        self.assertNotIn('Heron', json.dumps(found))


if __name__ == '__main__':
    unittest.main()
