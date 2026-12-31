"""`create_collection` and `add_to_collection` (`tools.collections`, WP-370): an agent that keeps in a collection a page it
fetched, its own words, a file; what is asked and for how long a yes holds; what is refused before any question; that a
refusal, a failure and a stop leave the collection as it was; where a text is said to come from; and who has the two
tools. The library is a temporary one, its embedding host's calls patched, the web site a loopback server; no model or
outside service is called."""
import json
import os
import threading
import time
import unittest
import uuid
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import test_agent_loop as loop_tests
import test_mcp_agent_runs
import test_tool_policy as policies
import test_tureen_tools as product_tests
from mcp_client import FIRST, SECOND
from pdf_kit import BROKEN, TWO_PAGES
from provider_fixture import provider_patch
from src import knowledge, tool_run
from src.agent import saved
from src.agent.plan_first import APPROVE
from src.cli import approver
from src.engine import events as ev
from src.engine import records as rec
from src.providers import ProviderError, RequestCancelled
from src.run_words import adding_lines, origin_words
from src.tools import ToolContext, collections, policy
from src.tools.policy import Answer
from src.tools.types import ADD_TO_COLLECTION, CREATE_COLLECTION, READ_RESOURCE, STORED_FROM, WRITE, Keeps, Risk
from test_agent_folders import Places
from test_agent_subagents import SubagentCase, spawn, wait
from test_chat_run import LoopCase, call, done, piece
from test_fetch_tool import Names
from test_plan_first import PlanFirstCase
from test_read_resource import PAGE, RunCase, reads

ADD, CREATE = ADD_TO_COLLECTION, CREATE_COLLECTION
BOTH = [CREATE, ADD]
TAG, EMBED_HOST = product_tests.TAG, product_tests.EMBED_HOST
ONCE = [policy.ALLOW_ONCE, policy.REJECT_ONCE]
WAIT = product_tests.WAIT


def offered(kwargs) -> list:
    return [tool['function']['name'] for tool in kwargs['tools']]


class Keeping:
    """A library with the collection Notes over an embedding host whose calls are patched: `embedding` is what its embed does,
    `listing` the models it lists."""

    def setUp(self):
        self.listing = [TAG]
        self.embedding = lambda inputs: {'embeddings': [[0.6, 0.8] for _ in ([inputs] if isinstance(inputs, str) else inputs)]}
        super().setUp()
        for patcher in (provider_patch('list_models', side_effect=lambda host, *args, **kwargs:
                                       self.listing if host.url == EMBED_HOST else []),
                        provider_patch('embed', side_effect=lambda host, model, inputs, **kwargs: self.embedding(inputs))):
            patcher.start()
            self.addCleanup(patcher.stop)
        if not hasattr(self, 'collection'):
            self.collection = product_tests.add_collection(self.runtime.context.storage)

    @property
    def knowledge(self):
        return self.db.knowledge

    def titles(self, collection=None) -> list:
        return sorted(row['title'] for row in self.knowledge.collection_documents(collection or self.collection))

    def library_state(self) -> tuple:
        """All of the library that an adding may change."""
        with self.db._get_conn() as conn:
            return tuple(tuple(map(tuple, conn.execute(f'SELECT {columns} FROM {table} ORDER BY 1, 2')))
                         for table, columns in (('knowledge_documents', 'id, title'), ('knowledge_origins', 'document_id, kind'),
                                                ('knowledge_indexes', 'id, status'),
                                                ('knowledge_collection_documents', 'collection_id, document_id')))

    def document_of(self, title, collection=None) -> dict:
        row, = [row for row in self.knowledge.collection_documents(collection or self.collection) if row['title'] == title]
        return self.engine.get_document({'id': row['id']})

    def options(self, task_id) -> list:
        return [option['optionId'] for option in self.asked(task_id)['metadata'][ev.TUREEN]['options']]


class AgentTests(Names, Keeping, loop_tests.AgentCase):
    def setUp(self):
        super().setUp()
        self.allow()

    def said(self) -> str:
        """What the model was last given."""
        return self.given()[-1]['content']

    def test_a_page_an_agent_fetched_is_kept_once_allowed_and_found_by_its_search(self):
        """The package's Done. The call's title names another address: what is kept is the record's."""
        task = self.run_agent(
            [piece(calls=[call('fetch_url', url=self.url('/long'), max_chars=1000)]), done()],
            [piece(calls=[call(ADD, collection='notes', title='From  https://other.example/x', result={'ref': 'text#1'})]), done()],
            [piece(calls=[call('search_collection', collection='Notes', query='What was kept?')]), done()],
            [piece('Kept.'), done()])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        before, item = self.library_state(), self.asked(task['id'])
        self.assertEqual(self.titles(), ['Reference'])
        self.assertEqual(self.options(task['id']), [policy.ALLOW_ONCE, policy.ALLOW_RUN, policy.REJECT_ONCE])
        self.assertEqual(item['message'], 'Allow the agent to add “From https://other.example/x” to the collection “Notes” in '
                                          'your library?')
        facts = item['metadata'][ev.TUREEN]
        length = facts['adds']['characters']
        self.assertGreater(length, 1000)  # the whole page, not what the model was shown of it
        lines = ['Collection: Notes', 'Title: From https://other.example/x', f'Size: {length} characters',
                 f'Source: {self.url("/long")}', f'Embedding model: {TAG["name"]} on Embedding host']
        self.assertEqual(adding_lines(facts), lines)
        said = approver.question_lines(item, None, width=200)
        for line in lines:
            self.assertIn(approver.INDENT + line, said)
        self.assertNotIn('is sent to', '\n'.join(said))  # the host's name is a local one
        self.assertEqual(self.library_state(), before)
        task = self.respond(task['id'], policy.ALLOW_ONCE)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual([name for name, ending, _code in self.ended(task['id']) if ending == 'ok'],
                         ['fetch_url', ADD, 'search_collection'])
        kept = self.document_of('From https://other.example/x')
        self.assertEqual(kept['characters'], length)
        origin = kept['origin']
        self.assertEqual({key: origin[key] for key in ('kind', 'server', 'address', 'contextId', 'taskId', 'path', 'title',
                                                       'sessionThere')},
                         {'kind': 'agent', 'server': None, 'address': self.url('/long'), 'contextId': task['contextId'],
                          'taskId': task['id'], 'path': None, 'title': None, 'sessionThere': True})
        results = [event for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT)]
        added = self.ours(results[1])['structured']
        self.assertEqual(added, {'document': {'id': kept['id'], 'title': 'From https://other.example/x', 'characters': length},
                                 'collection': {'id': self.collection, 'name': 'Notes'}, 'ready': True})
        self.assertIn('search_collection finds it now', results[1]['content'])
        # The search of the same run finds it, and says where it came from.
        self.assertIn(kept['id'], [hit['document_id'] for hit in self.ours(results[2])['structured']['hits']])
        self.assertIn(f'Saved by an agent from {self.url("/long")}', knowledge.origin_line(
            self.knowledge.document_piece(kept['id'], 0)['origin']))

    def test_a_yes_for_the_run_covers_that_collection_alone(self):
        other = product_tests.add_collection(self.runtime.context.storage, 'Papers')
        self.db.settings.set('approval.write', 'never')
        self.db.rules.add('tool', 'allow', tool=ADD)  # nor does a rule lift the question

        def add(collection, text):
            return [piece(calls=[call(ADD, collection=collection, title=text, text=text)]), done()]
        task = self.run_agent(add('Notes', 'One.'), add(self.collection, 'Two.'), add('Papers', 'Three.'), add('Notes', 'Four.'),
                              [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.assertEqual(adding_lines(self.asked(task['id'])['metadata'][ev.TUREEN])[3], 'Source: written by the agent')
        self.restart()  # the answer is kept in the run's log
        task = self.respond(task['id'], policy.ALLOW_RUN)
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.assertEqual(adding_lines(self.asked(task['id'])['metadata'][ev.TUREEN])[0], 'Collection: Papers')
        self.assertEqual(self.titles(), ['One.', 'Reference', 'Two.'])
        before = self.library_state()
        task = self.respond(task['id'], policy.REJECT_ONCE)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.titles(other), ['Reference'])
        self.assertEqual(self.titles(), ['Four.', 'One.', 'Reference', 'Two.'])  # the first yes still holds after a no
        self.assertEqual(before[0], tuple(row for row in self.library_state()[0] if row[1] != 'Four.'))
        self.assertIn('refused', [ending for _name, ending, _code in self.ended(task['id'])])
        # The next run asks again.
        task = self.run_agent(add('Notes', 'Five.'), context_id=task['contextId'])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)

    def test_a_deny_rule_refuses_with_no_question(self):
        self.db.rules.add('tool', 'deny', tool=ADD)
        before = self.library_state()
        task = self.run_agent([piece(calls=[call(ADD, collection='Notes', title='T', text='Words.')]), done()],
                              [piece('No.'), done()])
        self.assertEqual(self.ended(task['id'])[0][:2], (ADD, 'refused'))
        self.assertEqual(self.library_state(), before)

    def test_an_embedding_that_fails_leaves_the_collection_as_it_was_and_says_why(self):
        def broken(inputs):
            raise ProviderError('The embedding server failed.')
        self.embedding = broken
        before = self.library_state()
        task = self.run_agent([piece(calls=[call(ADD, collection='Notes', title='T', text='Words.')]), done()],
                              [piece('It failed.'), done()])
        task = self.respond(task['id'], policy.ALLOW_ONCE)
        self.assertEqual(self.ended(task['id'])[0][:2], (ADD, 'error'))
        self.assertIn('Nothing was added to the collection Notes', self.said())
        self.assertIn('The embedding server failed.', self.said())
        self.assertEqual(self.library_state(), before)

    def test_a_run_stopped_while_it_waits_leaves_the_collection_as_it_was(self):
        reached, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def held(inputs):
            reached.set()
            release.wait(10)
            raise RequestCancelled()
        self.embedding = held
        before = self.library_state()
        task = self.run_agent([piece(calls=[call(ADD, collection='Notes', title='T', text='Words.')]), done()])
        item = self.asked(task['id'])
        self.engine.send(product_tests.test_engine.answer(
            task['id'], [ev.resume_entry(item['id'], payload={'optionId': policy.ALLOW_ONCE})],
            int(self.task(task['id'])['generation'])))
        self.assertTrue(reached.wait(WAIT))
        self.assertIn('T', self.titles())  # it is in the collection while it is prepared
        self.engine.cancel_task({'id': task['id']})
        release.set()
        self.reach(task['id'], rec.CANCELED)
        product_tests.until(lambda: self.library_state() == before, WAIT, 'the document was not taken out again')

    def test_an_origin_outlives_its_session(self):
        task = self.run_agent([piece(calls=[call(ADD, collection='Notes', title='T', text='Words of mine.')]), done()],
                              [piece('Kept.'), done()])
        task = self.respond(task['id'], policy.ALLOW_ONCE)
        self.engine.delete_session({'contextId': task['contextId']})
        kept = self.document_of('T')
        self.assertEqual((kept['origin']['sessionThere'], kept['origin']['contextId']), (False, task['contextId']))
        self.assertEqual(origin_words(kept['origin']), 'Saved by an agent: written by the agent')

    def test_what_a_default_agent_has_and_what_the_two_cost(self):
        self.run_agent([piece('Hi.'), done()])
        found = offered(self.calls[0])
        self.assertLess(found.index('search_collection'), found.index(CREATE))
        self.assertLessEqual(set(BOTH), set(found))
        self.run_agent([piece('Hi.'), done()], profile='cli')  # `tureen run`, whose saved agent names no tools
        self.assertLessEqual(set(BOTH), set(offered(self.calls[-1])))
        self.assertFalse(set(BOTH) & set(saved.small_model()['document']['tools']))
        words = sum(len(self.runtime.context.tools.tool_set([name]).get(name).description.split()) for name in BOTH)
        self.assertLess(words, 120)


class SourceTests(Keeping, product_tests.TureenCase):
    """The tools as `tool` runs: the sources, and what is refused before any question."""

    def setUp(self):
        super().setUp()
        self.session = str(uuid.uuid4())

    def asked(self, task_id):
        item, = super().asked(task_id)
        return item

    def ask(self, tool=ADD, session=None, state=rec.AUTH_REQUIRED, **arguments):
        if tool == ADD:
            arguments = {'collection': 'Notes', 'title': 'T', **arguments}
        return self.in_session(tool, arguments, session or self.session, state)

    def kept(self, option=policy.ALLOW_ONCE, state=rec.COMPLETED, **arguments) -> dict:
        task = self.ask(**arguments)
        self.settled(task, option)
        self.reach(task['id'], state)
        return task

    def settled(self, task, option):
        self.engine.send(product_tests.test_engine.answer(
            task['id'], [ev.resume_entry(self.asked(task['id'])['id'], payload={'optionId': option})]))

    def refused(self, *words, **arguments):
        """Refused in words that hold `words`, with no question and nothing changed."""
        before = self.library_state()
        task = self.ask(state=rec.FAILED, **arguments)
        for each in words:
            self.assertIn(each, self.failed(task['id'])[0])
        self.assertEqual(self.library_state(), before)

    def facts(self, task) -> dict:
        return self.asked(task['id'])['metadata'][ev.TUREEN]

    def test_one_source_and_no_more(self):
        self.refused('Give exactly one of text, result and path')
        self.refused('not text and path', text='Words.', path='a.txt')
        self.refused('There is no collection named Nope. The collections are: Notes.', collection='Nope', text='W')
        self.refused('text holds a {{handle}}', text='See {{text#1}}.')
        self.refused('title is empty', title='  ', text='W')

    def test_a_handle_s_kept_form_is_a_text_s_own_words_and_stays_as_written(self):
        self.kept(title='Handles', text='Write {{=text#1}} for the braces.')
        self.assertEqual(self.document_of('Handles')['text'], 'Write {{=text#1}} for the braces.')

    def test_a_handle_of_another_session_or_of_nothing_is_no_source(self):
        self.in_session('read_document', {'document': 'Reference'}, str(uuid.uuid4()))
        before = self.library_state()
        for ref in ('text#1', 'text#9'):
            with self.subTest(ref=ref):
                self.refused(ref, 'in this session', result={'ref': ref})
        self.assertEqual(self.library_state(), before)

    def test_a_result_keeps_what_the_session_s_record_says_it_came_from(self):
        run = self.in_session('read_document', {'document': 'Reference'}, self.session)
        found, = self.knowledge.collection_documents(self.collection)
        task = self.ask(title='Copy', result={'ref': self.result(run)['artifact']})
        self.assertEqual(adding_lines(self.facts(task))[3], 'Source: the document “Reference” of the library')
        self.settled(task, policy.ALLOW_ONCE)
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(self.document_of('Copy')['origin']['address'], f'tureen:document/{found["id"]}')

    def test_a_result_of_any_other_tool_is_a_result_of_this_run(self):
        self.in_session('search_collection', {'collection': 'Notes', 'query': 'Alpha?'}, self.session)
        task = self.ask(title='Found', result={'ref': 'passages#1'})
        self.assertEqual(adding_lines(self.facts(task))[3], 'Source: a result of this run')
        self.settled(task, policy.ALLOW_ONCE)
        self.reach(task['id'], rec.COMPLETED)
        kept = self.document_of('Found')
        self.assertEqual(kept['origin']['address'], 'passages#1')
        self.assertIn('Alpha reference.', kept['text'])

    def test_a_content_held_already_is_asked_about_and_added_no_second_time(self):
        self.kept(title='First', text='The same words.')
        before = self.library_state()
        task = self.ask(title='Second', text='The same words.')
        self.settled(task, policy.ALLOW_ONCE)
        self.reach(task['id'], rec.COMPLETED)
        result = self.result(task)
        self.assertEqual((result['structured']['document']['title'], result['structured']['ready']), ('First', True))
        self.assertIn('holds this text already', result['text'])
        self.assertEqual(self.library_state(), before)
        # The same title with other words is a second document.
        self.kept(title='First', text='Other words.')
        self.assertEqual(self.titles(), ['First', 'First', 'Reference'])

    def test_a_document_the_library_had_before_is_taken_out_of_the_collection_alone(self):
        self.kept(title='Shared', text='Words of both.')
        before = self.library_state()

        def broken(inputs):
            raise ProviderError('It failed.')
        self.embedding = broken
        config = knowledge.new_config(TAG['name'], TAG['digest'], 'qwen3')
        self.knowledge.add_embedding_config(config)
        third = str(uuid.uuid4())
        self.knowledge.create_knowledge_collection({
            'id': third, 'name': 'Third', 'config_id': config['id'], 'host': EMBED_HOST, 'host_kind': 'ollama',
            'model': TAG['name'], 'chunk_size': 1600, 'overlap': 200, 'created_at': time.time(), 'updated_at': time.time()}, [])
        self.kept(title='Again', text='Words of both.', collection='Third', state=rec.FAILED)
        self.assertEqual(self.library_state(), before)

    def test_typed_with_nobody_to_ask_each_is_refused_and_says_that_no_yes_lifts_it(self):
        before = self.library_state()
        for tool, arguments in ((ADD, {'collection': 'Notes', 'title': 'T', 'text': 'W'}), (CREATE, {'name': 'Birds'})):
            with self.subTest(tool=tool):
                task = self.in_session(tool, arguments, self.session, rec.FAILED, profile='cli')
                result, = [event for _s, event in self.stored(task['id']) if event['type'] == ev.TOOL_CALL_RESULT]
                ours = result['metadata'][ev.TUREEN]
                self.assertEqual((ours['code'], ours['alwaysAsk']), (policy.NOBODY, True))
                said: list = []
                approver.explain(SimpleNamespace(say=said.append), SimpleNamespace(tool=tool, facts=ours))
                self.assertIn('is asked about every time', said[0])
                self.assertNotIn('--yes', said[0])
        self.assertEqual(self.library_state(), before)

    # `create_collection`.

    def test_a_collection_takes_the_newest_one_s_settings(self):
        task = self.ask(CREATE, name='Birds ')
        self.assertEqual(self.options(task['id']), ONCE)
        self.assertEqual(self.asked(task['id'])['message'], 'Allow the agent to create the collection “Birds” in your library?')
        self.assertEqual(adding_lines(self.facts(task)), ['Collection: Birds', f'Embedding model: {TAG["name"]} on Embedding host'])
        self.settled(task, policy.ALLOW_ONCE)
        self.reach(task['id'], rec.COMPLETED)
        rows = {row['name']: row for row in self.knowledge.knowledge_collections()}
        made, notes = rows['Birds'], rows['Notes']
        self.assertEqual(self.result(task)['structured'], {'collection': {'id': made['id'], 'name': 'Birds'},
                                                           'embedding': {'host': 'Embedding host', 'model': TAG['name']}})
        for key in ('config_id', 'host', 'model', 'chunk_size', 'overlap'):
            self.assertEqual(made[key], notes[key])
        self.assertEqual(made['documents'], 0)
        # Its name is taken now, case aside, and is said with its id.
        before = self.library_state()
        task = self.ask(CREATE, name='BIRDS', state=rec.FAILED)
        self.assertIn(made['id'], self.failed(task['id'])[0])
        self.assertEqual(self.library_state(), before)
        # A no makes none.
        task = self.ask(CREATE, name='Fish')
        self.settled(task, policy.REJECT_ONCE)
        self.reach(task['id'], rec.FAILED)
        self.assertEqual(len(self.knowledge.knowledge_collections()), 2)

    def test_with_no_collection_the_models_there_are_are_said(self):
        self.knowledge.delete_knowledge_collection(self.collection)
        self.listing = [TAG, {'name': 'nomic-embed-text:latest', 'digest': 'digest-two'}]
        task = self.ask(CREATE, name='Birds', state=rec.FAILED)
        said = self.failed(task['id'])[0]
        self.assertIn('give embedding_model', said)
        self.assertIn(f'on Embedding host: {TAG["name"]}, nomic-embed-text:latest', said)
        task = self.ask(CREATE, name='Birds', embedding_model='nope', state=rec.FAILED)
        self.assertIn('No host lists an embedding model named nope', self.failed(task['id'])[0])
        self.assertIn(TAG['name'], self.failed(task['id'])[0])
        task = self.ask(CREATE, name='Birds', embedding_model='nomic-embed-text', embedding_host='Embedding host')
        self.settled(task, policy.ALLOW_ONCE)
        self.reach(task['id'], rec.COMPLETED)
        made, = self.knowledge.knowledge_collections()
        self.assertEqual((made['model'], made['preset']), ('nomic-embed-text:latest', 'nomic'))

    # A paid embedding host.

    def test_a_paid_host_is_held_to_the_allowed_models_and_asks_one_question(self):
        host, = [each for each in self.runtime.context.storage.get_all_hosts() if each['hostname'] == EMBED_HOST]
        self.db.settings.set_paid(host['id'], True)
        before = self.library_state()
        self.db.settings.remove_allowed_model('tab')  # any model, as the profile comes: now none
        for name, arguments in ((ADD, {'text': 'Words.'}), (CREATE, {'name': 'Birds'})):
            with self.subTest(tool=name):
                task = self.ask(name, state=rec.FAILED, **arguments)  # a paid model not on the list
                self.assertNotEqual(self.failed(task['id'])[1], tool_run.ERROR)
        self.db.settings.add_allowed_model('tab', host['id'], TAG['name'])
        for name, arguments, words in (
                (ADD, {'text': 'Words.'}, 'The text is sent to Embedding host to be prepared for searching.'),
                (CREATE, {'name': 'Birds'}, 'Texts added to it are sent to Embedding host to be prepared for searching.')):
            with self.subTest(tool=name):
                task = self.ask(name, **arguments)
                self.assertIn(words, '\n'.join(approver.question_lines(self.asked(task['id']), None, width=300)))
                self.settled(task, policy.REJECT_ONCE)
                self.reach(task['id'], rec.FAILED)
        self.assertEqual(self.library_state(), before)
        self.kept(text='Words.')  # one yes, and no second question of the paid host's
        self.assertIn('T', self.titles())

    def test_a_host_on_the_internet_is_told_by_its_address(self):
        for address, expected in (('http://embed:11434', False), ('http://localhost:1', False), ('http://10.0.0.1:1', False),
                                  ('http://[::1]:1', False), ('http://box.local', False), ('https://api.example.com', True),
                                  ('http://8.8.8.8', True)):
            with self.subTest(address=address):
                self.assertEqual(collections.on_the_internet({'hostname': address}), expected)


class FileTests(Keeping, Places, loop_tests.AgentCase):
    """A file as the source, in an agent's run that works in a folder."""

    def setUp(self):
        super().setUp()
        self.make_places()
        self.db.folders.environ = self.environ
        self.db.folders.add(self.work)

    def write(self, name, data, folder=None) -> str:
        path = os.path.join(folder or self.work, name)
        with open(path, 'wb') as file:
            file.write(data)
        return path

    def adding(self, path, title='T', option=None):
        """A run that adds the file at `path`; answered with `option` where one is given."""
        task = self.run_agent([piece(calls=[call(ADD, collection='Notes', title=title, path=path)]), done()],
                              [piece('Done.'), done()], folder=self.work, tools=[ADD])
        if option is not None:
            self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
            task = self.respond(task['id'], option)
        return task

    def lines(self, task) -> list:
        return adding_lines(self.asked(task['id'])['metadata'][ev.TUREEN])

    def test_a_text_file_and_a_pdf_of_the_folders(self):
        path = self.write('notes.md', b'# Herons\n\nGrey.')
        task = self.adding('notes.md', 'Herons')
        self.assertEqual(self.options(task['id']), [policy.ALLOW_ONCE, policy.ALLOW_RUN, policy.REJECT_ONCE])
        self.assertEqual(self.lines(task)[2:4], ['Size: 15 bytes', f'Source: {path}'])
        self.respond(task['id'], policy.ALLOW_ONCE)
        kept = self.document_of('Herons')
        self.assertEqual((kept['text'], kept['origin']['path'], kept['origin']['address']), ('# Herons\n\nGrey.', path, None))
        path = self.write('two.pdf', TWO_PAGES)
        task = self.adding(path, 'Two pages')
        self.assertTrue(self.lines(task)[2].endswith(', 2 pages'), self.lines(task))
        self.respond(task['id'], policy.ALLOW_ONCE)
        kept = self.document_of('Two pages')
        self.assertEqual(len(kept['pages']), 2)
        self.assertIn('heron', kept['text'])

    def test_a_file_outside_the_folders_or_guarded_is_asked_about_each_time(self):
        outside, guarded = self.write('far.txt', b'Far words.', self.other), self.write('.env', b'KEY=1')
        for path, words in ((outside, f'It names {outside}, which is outside the folders this run may use.'),
                            (guarded, f'{guarded} matches a pattern of files that hold secrets.')):
            with self.subTest(path=path):
                before = self.library_state()
                task = self.adding(path)
                self.assertEqual(self.options(task['id']), ONCE)
                self.assertIn(words, '\n'.join(approver.question_lines(self.asked(task['id']), None, width=300)))
                self.respond(task['id'], policy.REJECT_ONCE)
                self.assertEqual(self.library_state(), before)

    def test_files_that_are_not_taken_in(self):
        before = self.library_state()
        for path, words in ((self.write('a.png', product_tests.PNG), 'is an image'), (self.docs, 'not a file'),
                            (os.path.join(self.work, 'gone.txt'), 'gone.txt')):
            with self.subTest(path=path):
                task = self.adding(path)
                self.assertEqual(task['status']['state'], rec.COMPLETED)  # no question
                self.assertIn(words, self.given()[-1]['content'])
        with patch.object(collections, 'MAX_FILE', 4):
            self.adding(self.write('big.txt', b'12345'))
            self.assertIn('Files must be no larger than 50 MiB.', self.given()[-1]['content'])
        self.adding(self.write('broken.pdf', BROKEN), option=policy.ALLOW_ONCE)
        self.assertIn('broken.pdf', self.given()[-1]['content'])
        self.assertEqual(self.library_state(), before)

    def test_a_yes_for_the_run_covers_no_file_outside_the_folders(self):
        far = self.write('far.txt', b'Far words.', self.other)
        task = self.run_agent([piece(calls=[call(ADD, collection='Notes', title='One', text='One.')]), done()],
                              [piece(calls=[call(ADD, collection='Notes', title='Far', path=far)]), done()],
                              folder=self.work, tools=[ADD])
        task = self.respond(task['id'], policy.ALLOW_RUN)
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.assertEqual((self.titles(), self.options(task['id'])), (['One', 'Reference'], ONCE))


class PolicyTests(unittest.TestCase):
    """Where the question of a call that keeps something stands among the policy's steps."""

    def test_no_setting_rule_yes_or_typing_lifts_it_and_every_refusal_comes_before_it(self):
        tool, risk = policies.TOOLS[WRITE], Risk(WRITE, keeps=Keeps('c', 'Notes', '/work/a'))
        never = policies.settings(write='never')
        run = Answer(policy.ALLOW_RUN, tool.name, WRITE, into='c')

        def verdict(given=risk, **facts):
            return policies.seen(policies.check(policies.call(given, tool=tool, values=never, **facts)))
        question = policies.asks(WRITE, (policy.ALLOW_ONCE, policy.ALLOW_RUN, policy.REJECT_ONCE))
        yes = {'kind': 'tool', 'profile': 'cli', 'yes': frozenset({WRITE})}
        for name, facts in (('never', {}), ('a rule', {'rules': (policies.rule(1),)}), ('--yes', yes),
                            ('typed', {**yes, 'typed': True}),
                            ('a yes for another collection', {'answers': (replace(run, into='d'),)}),
                            ('a yes once', {'answers': (replace(run, option_id=policy.ALLOW_ONCE),)})):
            with self.subTest(name):
                self.assertEqual(verdict(**facts), question)
        self.assertEqual(verdict(answers=(run,))[:2], ('allow', policy.BY_ANSWER))
        self.assertEqual(verdict(can_ask=False, **yes)[:2], ('refuse', policy.NOBODY))
        self.assertEqual(verdict(rules=(policies.rule(1, 'deny'),), answers=(run,)), ('refuse', policy.DENY, (1,)))
        self.assertEqual(verdict(planning=True, answers=(run,))[:2], ('refuse', policy.PLANNING))
        self.assertEqual(verdict(host_id='h', model='m', model_allowed=False, answers=(run,))[:2], ('refuse', policy.MODEL))
        # A file outside the folders, or a new collection: each time, whatever was answered.
        self.assertEqual(verdict(replace(risk, always_ask=True), answers=(run,))[:3], ('ask', WRITE, tuple(ONCE)))


class OriginTests(unittest.TestCase):
    def test_each_kind_of_origin_in_words_a_person_and_a_model_read(self):
        kept = {'kind': 'agent', 'agent': 'Reviewer', 'server': None, 'address': None, 'path': None}
        for given, person, model in (
                ({'address': 'https://example.org/a'}, 'https://example.org/a', 'from https://example.org/a'),
                ({'server': 'docs', 'address': 'doc://a'}, 'doc://a, from the MCP server docs', 'from the MCP server docs: doc://a'),
                ({'address': 'tureen:document/d', 'title': 'Birds'}, 'the document “Birds” of the library',
                 'from the document Birds (tureen:document/d)'),
                ({'address': 'tureen:document/d'}, 'tureen:document/d',
                 'from a document no longer in the library (tureen:document/d)'),
                ({'address': 'tureen:skill/sums/a/b.md'}, 'the file a/b.md of the skill “sums”',
                 'from the file a/b.md of the skill sums'),
                ({'address': 'text#2'}, 'a result of this run', 'from a result of its run'),
                ({'path': '/work/a\nb.md'}, '/work/a\nb.md', 'from the file /work/a b.md')):
            with self.subTest(given=given):
                self.assertEqual(origin_words({**kept, **given}), f'Saved by the agent Reviewer: {person}')
                self.assertEqual(knowledge.origin_line({**kept, **given}), f'Saved by the agent Reviewer {model}\n')
        self.assertEqual(origin_words({**kept, 'agent': None}), 'Saved by an agent: written by the agent')
        self.assertEqual(knowledge.origin_line(kept), 'Written and saved by the agent Reviewer\n')
        # An outside client of Tureen's own server is told neither the agent's name nor a file's path.
        outside = knowledge.for_outside({**kept, 'path': '/home/somebody/notes.md'})
        self.assertEqual(knowledge.origin_line(outside), 'Saved by an agent from a file\n')
        self.assertEqual(knowledge.origin_line(knowledge.for_outside({**kept, 'address': 'https://example.org/a'})),
                         'Saved by an agent from https://example.org/a\n')
        server = {'kind': 'server', 'server': 'docs', 'address': 'doc://a'}
        self.assertEqual(knowledge.for_outside(server), server)
        self.assertIsNone(knowledge.for_outside(None))


class ResourceTests(Keeping, RunCase):
    def test_a_resource_read_is_kept_with_its_server_and_its_address(self):
        """`read_resource` keeps in its facts what each handle came from, and the origin is read from there."""
        self.offering()
        self.script += [loop_tests.answering(*chunks) for chunks in (
            reads(server='scripted', uri=PAGE),
            [piece(calls=[call(ADD, collection='Notes', title='Mine', result={'ref': 'text#1'})]), done()],
            [piece('Kept.'), done()])]
        task = self.sent(loop_tests.send_params('Keep it.', loop_tests.TARGET, tools=[READ_RESOURCE, ADD]))
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.assertIn(f'Source: {PAGE}, from the MCP server scripted', adding_lines(self.asked(task['id'])['metadata'][ev.TUREEN]))
        # One read before that was kept is a result of the run.
        stored = self.db.runs.stored_by

        def older(*args):
            tool, ours = stored(*args)
            self.assertEqual(ours['facts'][STORED_FROM], {'text#1': {'server': 'scripted', 'address': PAGE}})
            return tool, {key: value for key, value in ours.items() if key != 'facts'}
        tool = self.runtime.context.tools.tool_set([ADD]).get(ADD)
        ref = {'ref': 'text#1', 'artifactId': self.db.artifacts.find(task['contextId'], 'text#1')['id']}
        ctx = ToolContext(session_id=task['contextId'], run_id=task['id'])
        with patch.object(self.db.runs, 'stored_by', older):
            made = tool._origin({'result': ref}, ctx)
        self.assertEqual((made.get('server'), made['address']), (None, 'text#1'))
        self.respond(task['id'], policy.ALLOW_ONCE)
        kept = self.document_of('Mine')
        self.assertEqual((kept['text'], kept['origin']['server'], kept['origin']['address']), ('The page.', 'scripted', PAGE))


class ChildTests(Keeping, SubagentCase):
    def test_a_sub_agent_has_the_two_where_its_parent_does_and_the_origin_is_its_own_name(self):
        self.child('Keep it.', lambda kwargs: iter([piece(calls=[call(ADD, collection='Notes', title='T', text='Words.')]),
                                                    done()]), lambda kwargs: iter([piece('Kept.'), done()]))
        task = self.go([piece(calls=[spawn('Keep it.', name='keeper')]), done()],
                       [piece(calls=[wait('keeper', seconds=30)]), done()], [piece('Done.'), done()],
                       tools=[ADD, 'spawn_agent', 'wait_agent'])
        self.assertIn(ADD, offered(self.asked['Keep it.'][0]))
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        item, = self.closing(task['id'])['outcome']['interrupts']
        self.engine.send(product_tests.test_engine.answer(
            task['id'], [ev.resume_entry(item['id'], payload={'optionId': policy.ALLOW_ONCE})],
            int(self.task(task['id'])['generation'])))
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(self.document_of('T')['origin']['agent'], 'keeper')
        self.child('No tool.', lambda kwargs: iter([piece('Nothing.'), done()]))
        self.go([piece(calls=[spawn('No tool.', name='a')]), done()], [piece(calls=[wait('a', seconds=30)]), done()],
                [piece('Done.'), done()], tools=['list_models', 'spawn_agent', 'wait_agent'])
        self.assertNotIn(ADD, offered(self.asked['No tool.'][0]))


class PlanningTests(Keeping, PlanFirstCase):
    def test_a_planning_run_adds_nothing_until_its_plan_is_approved(self):
        before = self.library_state()
        adding = call(ADD, collection='Notes', title='T', text='Words.')
        task = self.planned([piece(calls=[adding]), done()], [piece('Kept.'), done()])
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        task = self.respond(task['id'], APPROVE)
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)  # approved, and the adding asks its own question
        self.assertEqual(self.library_state(), before)
        self.respond(task['id'], policy.ALLOW_ONCE)
        self.assertIn('T', self.titles())

    def test_a_call_while_planning_is_refused(self):
        before = self.library_state()
        task = self.run_agent([piece(calls=[call(ADD, collection='Notes', title='T', text='Words.')]), done()],
                              [piece('A plan.'), done()])
        self.assertEqual(self.ended(task['id'])[0][:2], (ADD, 'refused'))
        self.assertEqual(self.library_state(), before)


class ChatTests(Keeping, LoopCase):
    def test_a_chat_is_offered_neither_and_one_that_names_it_is_refused(self):
        self.assertFalse(set(BOTH) & {tool['name'] for tool in self.engine.list_tools({})['tools']})
        before = self.library_state()
        task = self.turn([piece(calls=[call(ADD, collection='Notes', title='T', text='Words.')]), done()],
                         [piece('No.'), done()], names=[ADD])
        self.assertEqual((task['status']['state'], self.calls), (rec.REJECTED, []), task['status'])
        self.assertEqual(self.library_state(), before)


class OutsideClient(Keeping):
    """An outside client of Tureen's own server, and an agent it started, in the form of `FORM`."""

    def test_neither_is_listed_to_nor_called_by_a_client_nor_had_by_its_agent(self):
        client = self.client()
        self.assertFalse(set(BOTH) & set(self.names(client)))
        before = self.library_state()
        for name in BOTH:
            errors = [client.call('tools/call', {'name': each, 'arguments': {}}) for each in (name, 'no_such_tool')]
            self.assertEqual(json.dumps(errors[0]['error']['message']).replace(name, '*'),
                             json.dumps(errors[1]['error']['message']).replace('no_such_tool', '*'))
        self.allow(self.agent(), self.agent('Named', tools=[*BOTH, 'list_models']))
        for name in ('Reviewer', 'Named'):
            with self.subTest(agent=name):
                self.script += [lambda kwargs: iter([piece(calls=[call(ADD, collection='Notes', title='T', text='W')]), done()]),
                                test_mcp_agent_runs.answers('Done.')]
                self.assertFalse(self.run_it(client, agent=name)['isError'])
                self.assertFalse(set(BOTH) & set(offered(self.calls[-1])))
                self.assertIn('Unknown tool', self.calls[-1]['messages'][-1]['content'])
        self.assertEqual(self.library_state(), before)


class FirstClientTests(OutsideClient, test_mcp_agent_runs.Case):
    FORM = FIRST


class SecondClientTests(OutsideClient, test_mcp_agent_runs.Case):
    FORM = SECOND


if __name__ == '__main__':
    unittest.main()
