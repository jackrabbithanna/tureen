"""The knowledge library as resources of Tureen's MCP server (`mcp.resources`, WP-363), driven by the scripted client in
both forms of the protocol and both ways, `tureen mcp`'s line and HTTP: the shared collections found, a collection's
list and a document read in parts by the addresses each part gives, each read a run of `read_document` in the client's
session, asked about and limited as its call is; one answer for all that is not there; what a client's own call cannot
get; and the links in the tools' answers. The library is a temporary one, its embedding host patched; no model or
outside service is called."""
import base64
import json
import types
import unittest
import uuid
from unittest.mock import patch

import test_mcp_http as over_http
import test_mcp_server as lines
import test_tureen_tools as product_tests
from engine_kind import WAIT, until
from mcp_client import FIRST
from provider_fixture import provider_patch
from src import tool_run
from src.artifact_ids import library_url, parse_library_url
from src.engine import records as rec
from src.engine.errors import EngineError
from src.mcp import resources, server as mcp_server
from src.settings_registry import MCP_TOOLS
from src.tools import tureen
from src.tools.types import RESULT_BYTES
from test_read_document import MIXED, Library, document, picture

PNG = product_tests.PNG
READ, LIST, TEMPLATES = 'resources/read', 'resources/list', 'resources/templates/list'


class AddressTests(unittest.TestCase):
    def test_an_address_is_read_as_it_is_made(self):
        named = str(uuid.uuid4())
        for kind in ('collection', 'document'):
            for offset, tail in ((0, ''), (7, '?offset=7'), (5_000_000, '?offset=5000000')):
                with self.subTest(kind=kind, offset=offset):
                    made = library_url(kind, named, offset)
                    self.assertEqual(made, f'tureen:{kind}/{named}{tail}')
                    self.assertEqual(parse_library_url(made), (kind, named, offset))
        self.assertEqual(parse_library_url(f'tureen:document/{named}?offset=0'), ('document', named, 0))

    def test_any_other_form_is_refused(self):
        for wrong in ('tureen:document/', 'tureen:document/a/b', 'tureen:documents/a', 'tureen:Document/a', 'document/a',
                      'tureen:document/a b', 'tureen:document/a?', 'tureen:document/a?offset=', 'tureen:document/a?offset=-1',
                      'tureen:document/a?offset=1.5', 'tureen:document/a?offset=x', 'tureen:document/a?offset=\u0663',
                      'tureen:document/a?offset=1&offset=2', 'tureen:document/a?limit=2', 'tureen:document/a#x',
                      'tureen:document/a\n', ' tureen:document/a', f'tureen:document/a?offset={"9" * 5000}',
                      'tureen:artifact/a', '', None, 3):
            with self.subTest(wrong=str(wrong)[:60]), self.assertRaises(ValueError):
                parse_library_url(wrong)


class LinkTests(unittest.TestCase):
    def test_each_document_is_linked_once_in_order_and_a_hundred_at_most(self):
        hits = [{'document_id': 'b', 'title': 'Two\n lines'}, {'document_id': 'a', 'title': 'A', 'media': {'type': 'image/x'}},
                {'document_id': 'b', 'title': 'Two\n lines'}]
        self.assertEqual(resources.links({'tool': 'search_collection', 'structured': {'hits': hits}}), [
            {'type': 'resource_link', 'uri': 'tureen:document/b', 'name': 'Two lines', 'mimeType': 'text/plain'},
            {'type': 'resource_link', 'uri': 'tureen:document/a', 'name': 'A', 'mimeType': 'image/x'}])
        rows = [{'id': str(number), 'title': 'T'} for number in range(150)]
        self.assertEqual([link['uri'] for link in resources.links({'tool': 'read_document',
                                                                   'structured': {'documents': rows}})],
                         [f'tureen:document/{number}' for number in range(100)])
        self.assertEqual(resources.links({'tool': 'kit_read', 'structured': {'documents': rows}}), [])


class Case(Library, lines.Eliciting):
    """The server's case with one collection shared, `Notes`, of the document `Reference`, and one not."""

    def setUp(self):
        super().setUp()
        storage = self.runtime.context.storage
        self.collection = product_tests.add_collection(storage)
        self.secret = product_tests.add_collection(storage, 'Secret papers')
        self.hidden = self.add(document('Not to be read.', 'Hidden plans'), self.secret)
        self.share(self.collection)

    def read(self, client, uri) -> list:
        return client.result(READ, {'uri': uri})['contents']

    def refused(self, client, uri) -> dict:
        return client.call(READ, {'uri': uri})['error']

    def run_calls(self) -> list:
        """The arguments of each run's call, the oldest first, every one a completed run of `read_document`."""
        rows, _total = self.db.runs.list_runs(limit=100)
        self.assertEqual({(row['request']['name'], row['state']) for row in rows}, {('read_document', rec.COMPLETED)})
        return [row['request']['arguments'] for row in reversed(rows)]


class ReadTests(Case):
    def test_a_client_goes_from_the_list_to_a_document_s_second_part(self):
        text = ''.join(f'line {number} é\n' for number in range(9000))
        self.assertTrue(resources.DOCUMENT_MOST < len(text) < 2 * resources.DOCUMENT_MOST)
        made = self.add(document(text, 'Long\n one'), self.collection)
        client = self.client()
        shown, = client.result(LIST)['resources']
        self.assertEqual(shown, {
            'uri': f'tureen:collection/{self.collection}', 'name': 'Notes', 'mimeType': 'application/json',
            'description': 'A collection of the user’s knowledge library: 2 documents. Read it for their titles and '
                           'addresses.'})
        self.assertEqual([each['uriTemplate'] for each in client.result(TEMPLATES)['resourceTemplates']],
                         ['tureen:collection/{id}{?offset}', 'tureen:document/{id}{?offset}'])
        entry, = self.read(client, shown['uri'])
        self.assertEqual((entry['uri'], entry['mimeType']), (shown['uri'], 'application/json'))
        listed = json.loads(entry['text'])
        self.assertEqual({key: listed[key] for key in listed if key != 'documents'},
                         {'collection': {'id': self.collection, 'name': 'Notes'}, 'count': 2, 'offset': 0, 'listed': 2})
        opened = next(row for row in listed['documents'] if row['title'] == 'Long one')
        self.assertEqual(opened, {'uri': f'tureen:document/{made}', 'title': 'Long one', 'characters': len(text),
                                  'pages': 0})
        first, = self.read(client, opened['uri'])
        following = first['_meta'][resources.NEXT]
        self.assertEqual(first['_meta'][resources.CHARACTERS], len(text))
        note = f'\n[More follows: read {following} to go on.]'
        self.assertTrue(first['text'].endswith(note))
        part = first['text'][:-len(note)]
        self.assertLessEqual(len(part), resources.DOCUMENT_MOST)
        self.assertGreater(len(part), resources.DOCUMENT_MOST * 4 // 5)
        self.assertTrue(part.endswith('\n'))  # ended at a line
        second, = self.read(client, following)
        self.assertEqual(second, {'uri': following, 'mimeType': 'text/plain', 'text': text[len(part):]})
        self.assertEqual(part + second['text'], text)
        # Each read is a run of the client's session, as the Activity window lists it, with what it read kept.
        self.assertEqual(self.run_calls(), [{'collection': self.collection, 'limit': 500},
                                            {'document': made, 'limit': 100_000},
                                            {'document': made, 'limit': 100_000, 'offset': len(part)}])
        session, = self.engine.list_sessions({'origin': 'mcp'})['sessions']
        self.assertEqual((session['title'], self.db.runs.list_runs(session_id=session['contextId'])[1]),
                         ('MCP: scripted', 3))
        self.assertEqual(self.db.artifacts.read(self.db.artifacts.find(session['contextId'], 'text#1')['id']).decode(),
                         part)

    def test_a_part_is_a_hundred_thousand_characters_whatever_they_are(self):
        text = '𝔘' * (resources.DOCUMENT_MOST + 5)  # four bytes each, and no line to end at
        made = self.add(document(text), self.collection)
        client = self.client()
        first, = self.read(client, library_url('document', made))
        self.assertEqual(first['_meta'][resources.NEXT], library_url('document', made, resources.DOCUMENT_MOST))
        self.assertEqual(self.read(client, first['_meta'][resources.NEXT])[0]['text'], '𝔘' * 5)

    def test_a_collection_s_list_goes_on_from_the_address_it_gives(self):
        for number in range(4):
            self.add(document('x', f'T{number}', created_at=float(number)), self.collection)
        client = self.client()
        with patch.object(resources, 'LISTED_MOST', 3):
            first = json.loads(self.read(client, library_url('collection', self.collection))[0]['text'])
            self.assertEqual((first['listed'], first['next']), (3, library_url('collection', self.collection, 3)))
            second = json.loads(self.read(client, first['next'])[0]['text'])
        self.assertEqual((second['offset'], second['listed'], 'next' in second), (3, 2, False))
        self.assertEqual([row['title'] for row in first['documents'] + second['documents']],
                         ['Reference', 'T3', 'T2', 'T1', 'T0'])

    def test_an_image_document_is_its_image_and_its_caption_and_an_empty_one_is_empty(self):
        bare, told = (self.add(picture(title, words), self.collection) for title, words in (('Bare', ''), ('Told', 'Sales.')))
        empty = self.add(document('', 'Empty'), self.collection)
        client = self.client()
        listed = json.loads(self.read(client, library_url('collection', self.collection))[0]['text'])['documents']
        self.assertEqual({row['title'] for row in listed if row.get('image')}, {'Bare', 'Told'})
        for made, more in ((bare, []), (told, [{'mimeType': 'text/plain', 'text': 'Sales.'}])):
            uri = library_url('document', made)
            with self.subTest(more=more):
                image, *rest = self.read(client, uri)
                self.assertEqual((image['uri'], image['mimeType'], base64.b64decode(image['blob'])), (uri, 'image/png', PNG))
                self.assertEqual(rest, [{'uri': uri, **each} for each in more])
        uri = library_url('document', empty)
        self.assertEqual(self.read(client, uri), [{'uri': uri, 'mimeType': 'text/plain', 'text': ''}])


class NotFoundTests(Case):
    def names_nothing(self, client, uri):
        """`uri` is not found, in the one answer, and starts no run."""
        before = self.runs()
        self.assertEqual(self.refused(client, uri), self.not_found(uri))
        self.assertEqual(self.runs(), before)

    def test_what_is_not_shared_not_there_or_not_an_address_is_one_answer(self):
        loose = self.add(document('In no collection.', 'Loose'))
        client = self.client()
        self.assertNotIn('Secret', json.dumps(client.result(LIST)))
        named = self.add(document('x', self.hidden), self.collection)  # a shared document titled as the other's id
        for uri in (library_url('collection', self.secret), library_url('document', self.hidden),
                    library_url('document', loose), library_url('document', str(uuid.uuid4())),
                    library_url('collection', str(uuid.uuid4())), 'tureen:collection/Notes', 'tureen:document/Reference',
                    library_url('document', named) + '?limit=3', library_url('document', named) + '?offset=-1'):
            with self.subTest(uri=uri):
                self.names_nothing(client, uri)
        self.assertEqual(self.read(client, library_url('document', named))[0]['text'], 'x')

    def test_the_tool_switched_off_takes_them_all_away_and_leaves_an_artifact(self):
        client = self.client()
        client.tool('kit_store', {'kind': 'text', 'text': 'kept'})
        artifact = lines.artifact_url(self.db.artifacts.find(self.newest()['session_id'], 'text#1')['id'])
        self.db.settings.set(MCP_TOOLS, ['read_document'])
        self.assertEqual((client.result(LIST), client.result(TEMPLATES)), ({'resources': []}, {'resourceTemplates': []}))
        self.names_nothing(client, library_url('collection', self.collection))
        self.assertEqual(self.read(client, artifact)[0]['text'], 'kept')
        self.db.settings.set(MCP_TOOLS, [])
        self.assertEqual(len(client.result(LIST)['resources']), 1)

    def test_a_marked_connection_is_listed_none_and_reads_none(self):
        reference = self.knowledge.documents_titled('Reference', [self.collection], 1)[0]
        client = self.client(marked=True)
        self.assertEqual((client.result(LIST), client.result(TEMPLATES)), ({'resources': []}, {'resourceTemplates': []}))
        self.names_nothing(client, library_url('collection', self.collection))
        self.names_nothing(client, library_url('document', reference))

    def test_a_collection_taken_back_between_two_parts_and_during_a_read(self):
        made = self.add(document('x' * (resources.DOCUMENT_MOST + 5)), self.collection)
        client = self.client()
        following = self.read(client, library_url('document', made))[0]['_meta'][resources.NEXT]
        self.share()
        self.names_nothing(client, following)
        self.assertEqual(client.result(LIST), {'resources': []})
        self.share(self.collection)
        # Taken back once the read was let through: its run finds nothing, and the answer is the same.
        send = self.engine.send

        def taken_back(*args, **kwargs):
            self.share()
            return send(*args, **kwargs)
        with patch.object(self.engine, 'send', taken_back):
            self.assertEqual(self.refused(client, following), self.not_found(following))
        self.assertEqual(self.newest()['state'], rec.FAILED)


class PolicyTests(Case):
    def could_not(self, client, uri, words):
        self.assertEqual(self.refused(client, uri), {'code': -32603, 'data': {'uri': uri},
                                                     'message': f'The resource could not be read: {words}'})

    def test_a_read_counts_toward_the_limit_of_calls_and_past_it_is_refused_in_words(self):
        self.db.settings.set('limits.max_tool_calls', 2, profile='mcp')
        client, uri = self.client(), library_url('collection', self.collection)
        self.read(client, uri)
        self.assertFalse(client.tool('kit_read', {'key': 'a'})['result']['isError'])
        self.could_not(client, uri, 'The run has reached its limit of tool calls, so read_document was not run.')
        self.assertEqual(self.failed(self.newest()['id'])[1], tool_run.LIMIT)

    def test_an_offset_past_the_end_says_so(self):
        made = self.add(document('abc', 'Short'), self.collection)
        self.could_not(self.client(), library_url('document', made, 3), 'Short has 3 characters; offset 3 is past its end.')

    def test_where_reading_asks_the_client_s_user_is_asked_and_a_no_refuses_it(self):
        self.db.settings.set('approval.read', 'always', profile='mcp')
        uri = library_url('collection', self.collection)
        self.could_not(self.client(name='plain'), uri,
                       'The call to read_document needs approval, and nobody is there to approve it.')
        client = self.asking()
        for action in ('accept', 'decline'):
            with self.subTest(action=action):
                before = self.runs()
                asked = client.request(READ, {'uri': uri})
                if self.modern:
                    result = client.answer(asked)['result']
                    (key, question), = result['inputRequests'].items()
                    again = {'uri': uri, 'requestState': result['requestState'], 'inputResponses': {key: {'action': action}}}
                    # The state is this read's: a call of the tool with the same arguments does not take it.
                    call = {**again, 'name': 'read_document', 'arguments': resources.reading(uri).arguments}
                    self.assertEqual(client.call('tools/call', call)['error']['message'], mcp_server.STATE_WORDS)
                    asked = client.request(READ, again)
                else:
                    question = client.question()
                    client.respond(question['id'], {'action': action})
                self.assertIn('Tool: read_document', question['params']['message'])
                answered = client.answer(asked)
                self.assertEqual(self.runs(), before + 1)
                if action == 'accept':
                    self.assertEqual(json.loads(answered['result']['contents'][0]['text'])['count'], 1)
                else:
                    self.assertTrue(answered['error']['message'].startswith('The resource could not be read: '))
                    self.assertEqual(self.failed(self.newest()['id'])[1], tool_run.REJECTED)

    def test_a_client_s_own_call_gets_a_page_of_the_model_s_size_whatever_it_asks(self):
        made = self.add(document(MIXED * 4000), self.collection)
        client = self.client()
        result = client.tool('read_document', {'document': made, 'limit': resources.DOCUMENT_MOST},
                             _meta={'resource': True}, resource=True)['result']
        self.assertLessEqual(len(result['content'][0]['text'].encode()), RESULT_BYTES)
        self.assertNotIn('resource', self.newest()['request'])
        misfit = client.tool('read_document', {'document': made, 'resource': True})['result']
        self.assertTrue(misfit['isError'])
        self.read(client, library_url('document', made))
        self.assertIs(self.newest()['request']['resource'], True)
        # Nor may a run of any other profile say it.
        with self.assertRaisesRegex(EngineError, 'resource'):
            self.engine.send(tool_run.send_params('read_document', {'document': made}, resource=True))

    def test_a_read_cancelled_while_it_waits_its_turn_is_never_started(self):
        client = self.client()
        waiting = client.request('tools/call', {'name': 'kit_wait', 'arguments': {}})
        until(lambda: self.runs() == 1, WAIT, 'the call did not start')
        asked = client.request(READ, {'uri': library_url('collection', self.collection)})
        client.notify('notifications/cancelled', {'requestId': asked})
        client.barrier()
        self.kit['kit_wait'].release()
        self.assertFalse(client.answer(waiting)['result']['isError'])
        client.quiet()
        self.assertEqual(self.runs(), 1)


class ToolLinkTests(Case):
    def setUp(self):
        super().setUp()
        self.enterContext(provider_patch('list_models', return_value=[product_tests.TAG]))
        self.enterContext(provider_patch('embed', return_value={'embeddings': [[1, 0]]}))
        self.reference = self.knowledge.documents_titled('Reference', [self.collection], 1)[0]

    def linked(self, result) -> list:
        """The links of an answer, all after its text."""
        kinds = [part['type'] for part in result['content']]
        self.assertEqual(kinds, sorted(kinds, key=lambda kind: kind != 'text'))
        return [part for part in result['content'] if part['type'] == 'resource_link']

    def test_a_search_and_a_list_link_to_their_documents_and_a_page_does_not(self):
        client = self.client()
        found = client.tool('search_collection', {'collection': 'Notes', 'query': 'Alpha?'})['result']
        link = {'type': 'resource_link', 'uri': library_url('document', self.reference), 'name': 'Reference',
                'mimeType': 'text/plain'}
        self.assertEqual((len(found['structuredContent']['hits']), self.linked(found)), (2, [link]))
        self.assertEqual(self.read(client, link['uri'])[0]['text'], product_tests.TEXT)
        chart = self.add(picture('Chart'), self.collection)
        asked = client.request('tools/call', {'name': 'read_document', 'arguments': {'collection': 'Notes'}})
        answered = client.answer(asked)
        links = self.linked(answered['result'])
        self.assertCountEqual(links, [link, {'type': 'resource_link', 'uri': library_url('document', chart),
                                             'name': 'Chart', 'mimeType': 'image/png'}])
        self.assertEqual(self.linked(client.tool('read_document', {'document': self.reference})['result']), [])
        # None past where the answer's line, as it was written, would be too long: room for one of the two.
        whole = {**answered, 'result': {**answered['result'], **client.envelopes.get(asked, {})}}
        line = len(json.dumps(whole, ensure_ascii=False, separators=(',', ':')).encode()) + 1
        with patch.object(mcp_server, 'LINE_MOST', line - 10):
            self.assertEqual(self.linked(client.tool('read_document', {'collection': 'Notes'})['result']), links[:1])
        self.db.settings.set(MCP_TOOLS, ['read_document'])
        self.assertEqual(self.linked(client.tool('search_collection', {'collection': 'Notes', 'query': 'Alpha?'})
                                     ['result']), [])


class FirstFormLinkTests(Case):
    def test_a_revision_that_has_no_links_is_given_none(self):
        for revision, count in (('2025-03-26', 0), ('2025-06-18', 1)):
            with self.subTest(revision=revision):
                client = self.client(initialize=False)
                client.initialize(version=revision)
                content = client.tool('read_document', {'collection': 'Notes'})['result']['content']
                self.assertEqual([part['type'] for part in content], ['text'] + ['resource_link'] * count)

    def test_a_marked_connection_s_server_links_nothing(self):
        # A marked connection's call is refused before it runs; the links ask the same all the same.
        for marked, count in ((True, 0), (False, 1)):
            server = mcp_server.Connection(self.engine, types.SimpleNamespace(kind='mcp', profile='mcp', marked=marked),
                                           lambda message: True, '0.0-test')
            made: dict = {'content': []}
            server._links({'tool': 'read_document', 'structured': {'documents': [{'id': 'a', 'title': 'A'}]}}, made, 0)
            self.assertEqual(len(made['content']), count)
            server.close()


class ConstantTests(unittest.TestCase):
    def test_a_part_of_a_list_is_the_most_the_tool_lists(self):
        self.assertEqual(resources.LISTED_MOST, tureen.LIMIT_MOST)


class SecondFormReadTests(lines.SecondForm, ReadTests):
    def test_what_is_read_of_the_library_is_kept_a_minute_and_an_artifact_a_day(self):
        client = self.client()
        reference = self.knowledge.documents_titled('Reference', [self.collection], 1)[0]
        client.tool('kit_store', {'kind': 'text', 'text': 'kept'})
        artifact = lines.artifact_url(self.db.artifacts.find(self.newest()['session_id'], 'text#1')['id'])
        for method, params, ttl, scope in (
                (LIST, None, 60_000, 'private'), (TEMPLATES, None, 3_600_000, 'public'),
                (READ, {'uri': library_url('collection', self.collection)}, 60_000, 'private'),
                (READ, {'uri': library_url('document', reference)}, 60_000, 'private'),
                (READ, {'uri': artifact}, 86_400_000, 'private')):
            with self.subTest(method=method, params=params):
                asked = client.request(method, params)
                self.assertIn('result', client.answer(asked))
                self.assertEqual((client.envelopes[asked]['ttlMs'], client.envelopes[asked]['cacheScope']), (ttl, scope))
        client.initialize()
        self.assertEqual(set(client.result(LIST, form=FIRST)), {'resources'})


class SecondFormNotFoundTests(lines.SecondForm, NotFoundTests): pass  # noqa: E701
class SecondFormPolicyTests(lines.SecondForm, PolicyTests): pass  # noqa: E701
class SecondFormToolLinkTests(lines.SecondForm, ToolLinkTests): pass  # noqa: E701
class HttpReadTests(over_http.Http, ReadTests): pass  # noqa: E701
class HttpNotFoundTests(over_http.Http, NotFoundTests): pass  # noqa: E701
class HttpPolicyTests(over_http.Http, PolicyTests): pass  # noqa: E701
class HttpSecondFormReadTests(over_http.Http, SecondFormReadTests): pass  # noqa: E701
class HttpSecondFormNotFoundTests(over_http.Http, SecondFormNotFoundTests): pass  # noqa: E701
class HttpSecondFormPolicyTests(over_http.Http, SecondFormPolicyTests): pass  # noqa: E701


if __name__ == '__main__':
    unittest.main()
