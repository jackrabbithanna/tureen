"""`read_resource` (`tools.resources`, step 17, WP-366), by which an agent lists and opens what outside MCP servers offer
to read. Alone, over a stand-in for the servers: a list with its query, its fit and its offset, templates and their
blanks, a text, an image and any other content given, and which addresses are opened, the requests counted. In an
agent's runs against the scripted server (`mcp_server_script.py`) and the chat's scripted host, with no model: a link a
tool gave opened, in both forms and over both transports; a server's switch turned on and off between calls; what each
trust level asks, and an answer kept as a rule of that server; who has the tool: an agent with such a server, its
sub-agent, no outside client and no agent one started.

The waits are generous where a slow machine must start Python in time. Every server ends by itself at its script's
`life`; the tests end their connections and look at the end that no process of theirs is left."""
import base64
import json
import os
import re
import threading
import time
import unittest
from collections import OrderedDict
from unittest.mock import patch

import test_mcp_agent_runs
from mcp_client import FIRST, SECOND
from src import rule_words
from src.cli.approver import question_lines
from src.cli.output import clean
from src.engine import records as rec
from src.mcp import addresses, client
from src.tools import mcp as outside
from src.tools import resources
from src.tools.types import (IMAGE_SHOWN, READ, READ_RESOURCE, RESOURCE_RULE, STORED_FROM, Caller, ToolContext)
from test_agent_subagents import SubagentCase, spawn, wait
from test_chat_run import call, done, piece
from test_mcp_client_http import Harness
from test_mcp_client_stdio import LIFE, SCRIPT, STARTED, gone
from test_mcp_runs import ECHO, RunsCase
from test_mcp_tools import CALLS, PNG, script_of

PAGE = 'doc://page/1'
SECRET = 'https://me:hunter22@example.org/private'
SHOWN = 'https://example.org/private'
OFFERS = ('resources/list', 'resources/templates/list', 'resources/read')


def tearDownModule():
    end = time.monotonic() + LIFE + 5
    while time.monotonic() < end and not all(gone(pid) for pid in STARTED):
        time.sleep(0.1)
    left = [pid for pid in STARTED if not gone(pid)]
    assert not left, f'Processes left running: {left}'


def entry(uri: str, name='A page', **more) -> dict:
    return dict({'uri': uri, 'name': name}, **more)


def text(uri: str, words: str, media='text/plain') -> dict:
    return {'uri': uri, 'mimeType': media, 'text': words}


class Servers:
    """The outside servers for the tool alone (`tools.mcp.OutsideTools`): `rows` can be read from, each offering `lists`,
    `templates` and `reads`; every request kept in `asked`. The addresses are shown and remembered by the real one's."""
    shown_address, own_address = outside.OutsideTools.shown_address, outside.OutsideTools.own_address

    def __init__(self, *names):
        self.rows = [{'id': f'id-{name}', 'name': name, 'trust': 'ask'} for name in names]
        self.lists, self.templates, self.reads = client.Listed((), False), client.Listed((), False), {}
        self.asked: list = []
        self._lock, self._addresses = threading.Lock(), OrderedDict()

    def readable(self):
        return list(self.rows)

    def resources(self, row, stop=None):
        self.asked.append((row['name'], 'list'))
        return self.lists

    def resource_templates(self, row, stop=None):
        self.asked.append((row['name'], 'templates'))
        return self.templates

    def read_resource(self, row, uri, stop=None):
        self.asked.append((row['name'], uri))
        found = self.reads[uri]
        if isinstance(found, Exception):
            raise found
        return found


class Runs:
    """The run store's part: what the session's results gave of the server's resources, the newest first."""

    def __init__(self):
        self.given: list = []

    def outside_resources(self, session_id, server_id):
        return self.given


class Alone(unittest.TestCase):
    def setUp(self):
        self.servers, self.runs = Servers('docs', 'other'), Runs()
        self.tool = resources.ReadResource(self.servers, self.runs)
        self.stored: list = []

    def store(self, kind, *, text=None, data=None, media_type=None, structured=None):
        self.stored.append((kind, text if data is None else data))
        return f'{kind}#{len(self.stored)}'

    def ctx(self, **fields):
        return ToolContext(**dict({'store_artifact': self.store, 'session_id': 's', 'reads_results': True}, **fields))

    def read(self, ctx=None, **args):
        ctx = ctx or self.ctx()
        risk = self.tool.risk(args, ctx)
        ctx.risk = risk if not isinstance(risk, str) else None
        return self.tool.run(args, ctx, None)

    def opened(self) -> list:
        return [what for _server, what in self.servers.asked if what not in ('list', 'templates')]

    # Which server.

    def test_a_call_that_names_no_server_there_is_says_which_there_are_and_asks_none(self):
        self.assertEqual(self.read().summary, 'You can read from: docs, other. Give server to list what it offers.')
        self.assertEqual(self.read(server='nope', uri=PAGE).error,
                         'There is no server nope you can read from. You can read from: docs, other.')
        self.assertEqual(self.tool.risk({'server': 'nope'}, self.ctx()), READ)
        self.servers.rows = []
        self.assertTrue(self.read().summary.startswith('There is no server to read from now: the user switches on '))
        self.assertIn('There is no server to read from now', self.read(server='docs').error)
        self.assertEqual(self.servers.asked, [])

    def test_a_server_switched_on_since_the_call_was_checked_is_not_asked(self):
        risk = self.tool.risk({'server': 'late'}, self.ctx())
        self.servers.rows.append({'id': 'x', 'name': 'late', 'trust': 'ask'})
        ctx = self.ctx()
        ctx.risk = resources.Risk(risk)
        self.assertIsNotNone(self.tool.run({'server': 'late'}, ctx, None).error)
        self.assertEqual(self.servers.asked, [])

    def test_the_risk_names_the_server_its_trust_and_the_address_as_it_is_shown(self):
        found = self.tool.risk({'server': ' DOCS ', 'uri': f'{SECRET} {addresses.NOT_SHOWN}'}, self.ctx()).reads
        self.assertEqual((found.server_id, found.server, found.trust, found.address), ('id-docs', 'docs', 'ask', SHOWN))
        self.assertIsNone(self.tool.risk({'server': 'docs'}, self.ctx()).reads.address)

    def test_the_rule_word_is_the_type_s_and_the_description_names_no_server(self):
        self.assertEqual(rule_words.RESOURCE_RULE, RESOURCE_RULE)
        self.assertLess(len(json.dumps([self.tool.description, self.tool.input_schema])), 1500)

    # A list.

    def test_a_list_gives_resources_then_templates_with_their_blanks(self):
        self.servers.lists = client.Listed((entry(PAGE, mimeType='text/plain', description='d' * 300),
                                            entry(SECRET, 'With hunter22 in it')), False)
        self.servers.templates = client.Listed(({'uriTemplate': 'db://{table}/{id}', 'name': 'Row'},
                                                {'uriTemplate': 'db://{+any}', 'name': 'Any'}), False)
        made = self.read(server='docs')
        self.assertEqual(made.structured, {'server': 'docs', 'count': 4, 'offset': 0, 'resources': [
            {'name': 'A page', 'uri': PAGE, 'mimeType': 'text/plain', 'description': 'd' * 199 + '…'},
            {'name': 'With … in it', 'uri': SHOWN, 'note': addresses.NOT_SHOWN},
            {'name': 'Row', 'template': 'db://{table}/{id}', 'blanks': ['table', 'id']},
            {'name': 'Any', 'template': 'db://{+any}',
             'note': 'its addresses cannot be opened: Tureen does not read this form of template'}]})
        self.assertEqual(made.summary, 'The server docs lists 4 resources: all of them. read_resource with server and uri '
                                       'opens one. A template is opened by its address with each {blank} filled in.')
        self.assertNotIn('hunter22', str(made))

    def test_a_query_a_limit_and_an_offset_go_through_a_long_list_with_none_lost(self):
        self.servers.lists = client.Listed(tuple(entry(f'doc://{number}', f'Page {number}', description='Of the blue book')
                                                 for number in range(300)), True)
        made = self.read(server='docs', query='PAGE book 29', limit=4)
        self.assertEqual([each['uri'] for each in made.structured['resources']],
                         ['doc://29', 'doc://129', 'doc://229', 'doc://290'])
        self.assertIn('lists 13 resources that hold PAGE and book and 29 and more, which were not read: 4 of them from 0. '
                      'read_resource {"server": "docs", "query": "PAGE book 29", "offset": 4} lists on.', made.summary)
        self.assertIn('lists no resources that hold none, in the part', self.read(server='docs', query='none').summary)
        self.assertIn('offset 300 is past the end', self.read(server='docs', offset=300).error)
        for most in (1024, 4096):
            seen, offset = [], 0
            while offset < 300:
                made = self.read(self.ctx(result_bytes=most), server='docs', offset=offset)
                page = made.structured['resources']
                self.assertLessEqual(len(json.dumps(made.structured, ensure_ascii=False).encode()), most)
                seen += [each['uri'] for each in page]
                offset += len(page)
            self.assertEqual(seen, [f'doc://{number}' for number in range(300)])

    def test_a_server_with_nothing_or_that_fails_is_said(self):
        self.assertEqual(self.read(server='docs').summary, 'The server docs lists no resources.')
        for error in (client.NotOffered('The server docs offers no resources.'), client.SignInNeeded(
                client.asks_you('docs'))):
            with patch.object(self.servers, 'resources', side_effect=error):
                self.assertEqual(self.read(server='docs').error, str(error))
        with patch.object(self.servers, 'resources', side_effect=client.RequestCancelled('x')):
            self.assertEqual(self.read(server='docs').error, resources.STOPPED)

    # Which address.

    def refused(self, address, shown=None):
        before = self.opened()
        self.assertEqual(self.read(server='docs', uri=address).error,
                         f'The server docs did not give the address {shown or address}, so it is not opened. '
                         'read_resource with server alone lists what it offers.')
        self.assertEqual(self.opened(), before)

    def test_an_address_is_opened_only_where_the_server_gave_it(self):
        self.servers.lists = client.Listed((entry(PAGE),), False)
        self.servers.templates = client.Listed(({'uriTemplate': 'db://{table}/rows', 'name': 'Rows'},), False)
        link = {'type': 'resource_link', 'uri': 'doc://linked', 'name': 'L'}
        within = {'type': 'resource', 'resource': {'uri': 'doc://within', 'text': 'x'}}
        self.runs.given = [(None, ['doc://kept']), ([link, within, {'type': 'text', 'text': 'doc://said'}], None)]
        for address in (PAGE, 'db://people/rows', 'doc://linked', 'doc://within', 'doc://kept'):
            with self.subTest(address=address):
                self.servers.reads[address] = [text(address, 'Words.')]
                self.assertIn('Words.', self.read(server='docs', uri=address).summary)
        self.assertEqual(self.opened(), [PAGE, 'db://people/rows', 'doc://linked', 'doc://within', 'doc://kept'])
        for address in ('doc://said', 'doc://page', 'db://people', 'file:///etc/passwd', 'https://example.org/'):
            with self.subTest(address=address):
                self.refused(address)
        self.refused('db://' + 'x' * 2100 + '/rows', 'db://' + 'x' * 294 + '…')

    def test_a_sign_in_in_an_address_is_never_shown_and_is_put_back_as_it_is_opened(self):
        self.servers.reads[SECRET] = [text(SECRET, 'Private words.')]
        self.servers.lists = client.Listed((entry(SECRET),), False)
        made = self.read(server='docs', uri=SHOWN)
        self.assertIn('Private words.', made.summary)
        self.assertEqual(self.opened(), [SECRET])
        self.assertNotIn('hunter22', str(made))
        # By a template that holds one, and as a result of the session gave it, this daemon remembering it alone.
        self.servers.lists = client.Listed((), False)
        self.servers.templates = client.Listed(({'uriTemplate': 'https://me:hunter22@example.org/{p}', 'name': 'P'},), False)
        self.read(server='docs', uri=SHOWN)
        self.servers.templates = client.Listed((), False)
        self.runs.given = [(None, [{'uri': SHOWN, 'altered': True}])]
        self.servers._addresses.clear()
        self.refused(SHOWN)
        self.assertEqual(self.servers.shown_address('id-docs', 's', SECRET), SHOWN)
        self.read(server='docs', uri=f'{SHOWN} {addresses.NOT_SHOWN}')
        self.assertEqual(self.opened(), [SECRET] * 3)
        # A server's refusal that says it back is said without it.
        self.servers.reads[SECRET] = client.RemoteError({'code': -32002, 'message': f'No {SECRET} (hunter22)'})
        made = self.read(server='docs', uri=SHOWN)
        self.assertIn(f'refused to give {SHOWN}', made.error)
        self.assertNotIn('hunter22', made.error)

    # What is given.

    def give(self, *parts, ctx=None):
        self.servers.lists = client.Listed((entry(PAGE),), False)
        self.servers.reads[PAGE] = list(parts)
        return self.read(ctx, server='docs', uri=PAGE)

    def test_a_text_is_stored_whole_its_first_part_given_and_how_to_read_on(self):
        whole = 'line of words\n' * 2000
        made = self.give(text(PAGE, whole, 'text/markdown'), ctx=self.ctx(result_bytes=4096))
        self.assertTrue(made.summary.startswith(f'{PAGE} (text/markdown, 28000 characters), of the outside server docs, '
                                                'stored as text#1:\n\nline of words\n'), made.summary[:200])
        self.assertIn('read_result', made.summary[-300:])
        self.assertLessEqual(len(made.summary.encode()), 4096)
        self.assertEqual((made.artifact, self.stored), ('text#1', [('text', whole)]))
        self.assertIn('(It holds no text.)', self.give(text(PAGE, '')).summary)
        self.assertEqual(self.give().summary, f'{PAGE}, of the outside server docs, holds nothing.')

    def test_an_image_is_stored_and_shown_to_a_model_that_sees_images(self):
        blob = base64.b64encode(PNG).decode()
        part = {'uri': PAGE, 'mimeType': 'image/png', 'blob': blob}
        made = self.give(part)
        self.assertEqual((made.artifact, made.facts, self.stored), (
            'image#1', {STORED_FROM: {'image#1': {'server': 'docs', 'address': PAGE}}}, [('image', PNG)]))
        self.assertEqual(made.content, [{'type': 'image', 'data': blob, 'mimeType': 'image/png'}])
        caller = Caller('h', 'blind', sees_images=False)
        made = self.give(part, ctx=self.ctx(caller=caller))
        self.assertEqual((made.artifact, made.facts, made.content), (
            'image#2', {IMAGE_SHOWN: False, STORED_FROM: {'image#2': {'server': 'docs', 'address': PAGE}}}, []))
        self.assertIn('The model blind cannot see images, so it is not shown.', made.summary)

    def test_anything_else_is_described_and_not_stored(self):
        for part, said in (({'uri': PAGE, 'mimeType': 'application/zip', 'blob': base64.b64encode(b'abcd').decode()},
                            '(application/zip, 4 bytes)'),
                           ({'uri': PAGE, 'mimeType': 'application/zip', 'blob': base64.b64encode(PNG).decode()}, 'bytes)'),
                           ({'uri': PAGE, 'mimeType': 'image/png', 'blob': base64.b64encode(b'no image').decode()},
                            '(image/png, 8 bytes)'),
                           ({'uri': PAGE, 'blob': 'not base64!'}, '(of no stated type)')):
            with self.subTest(part=part):
                made = self.give(part)
                self.assertIn(said, made.summary)
                self.assertIn('is not given here: not stored.', made.summary)
        self.assertEqual(self.stored, [])

    def test_several_parts_are_given_in_order_eight_at_most_and_the_rest_counted(self):
        parts = [text(f'{PAGE}#{number}', f'Part {number}. ' + 'w ' * 4000) for number in range(11)]
        made = self.give(*parts, ctx=self.ctx(result_bytes=16384))
        self.assertEqual([made.summary.index(f'Part {number}.') for number in range(8)],
                         sorted(made.summary.index(f'Part {number}.') for number in range(8)))
        self.assertTrue(made.summary.endswith('… and 3 more parts, not given here.'))
        self.assertEqual(len(self.stored), 8)
        self.assertLessEqual(len(made.summary.encode()), 16384)

    def test_an_offset_to_read_on_from_holds_for_a_text_that_was_cleaned(self):
        whole = 'a\x1b\x1bword\r\n' * 2000
        made = self.give(text(PAGE, whole), ctx=self.ctx(result_bytes=4096))
        at = int(re.search(r'cut at (\d+) of 18000 characters', made.summary)[1])
        shown = made.content[0]['text']
        self.assertEqual(shown, clean(whole[:at]))
        self.assertGreater(at, 1000)
        self.assertLessEqual(len(made.summary.encode()), 4096)

    def test_control_characters_of_the_server_s_are_cleaned(self):
        made = self.give(text('doc://a\x1b[2J', 'Text \x1b[2J here.', 'text/\x1bplain'))
        self.assertNotIn('\x1b', made.summary)


class LinkTests(unittest.TestCase):
    """The line on a resource a tool's result links, and what the result keeps."""

    def made(self, *parts, on=True, reads=True, error=False):
        servers = Servers('srv')
        tool = outside.OutsideTool(None, {'id': 'id-srv', 'name': 'srv'}, 'srv__t',  # type: ignore[arg-type]
                                   {'name': 't', 'inputSchema': {'type': 'object'}})
        stored: list = []

        def store(kind, **_given):
            stored.append(kind)
            return f'{kind}#{len(stored)}'
        return outside.result_of({'content': list(parts), 'isError': error}, tool, ToolContext(
            store_artifact=store, session_id='s', reads_resources=reads),
            (lambda uri: servers.shown_address('id-srv', 's', uri)) if on else None)

    def test_the_line_says_how_to_open_it_only_where_the_run_can(self):
        link = {'type': 'resource_link', 'uri': 'doc://é', 'name': 'a.txt'}
        made = self.made(link)
        self.assertIn('The server linked a resource: doc://é. read_resource {"server": "srv", "uri": "doc://é"} opens it.',
                      made.summary)
        self.assertEqual((made.facts, made.content), ({'resources': ['doc://é']}, [link]))
        plain = 'The server linked a resource, not fetched: doc://é (a.txt)'
        for on, reads in ((False, True), (False, False), (True, False)):
            with self.subTest(on=on, reads=reads):
                self.assertIn(plain, self.made(link, on=on, reads=reads).summary)
        self.assertEqual((self.made(link, on=False).facts, self.made(link, on=False).content), (None, [link]))
        self.assertEqual(self.made(link, error=True).facts, {'resources': ['doc://é']})
        self.assertIn('not fetched', self.made(dict(link, uri='doc://' + 'x' * 3000)).summary)

    def test_a_sign_in_in_a_link_or_an_embedded_resource_is_in_nothing_kept(self):
        link = {'type': 'resource_link', 'uri': SECRET, 'name': 'Has hunter22'}
        within = {'type': 'resource', 'resource': {'uri': SECRET, 'text': 'Words.'}}
        for reads in (True, False):
            with self.subTest(reads=reads):
                made = self.made(link, within, reads=reads)
                self.assertNotIn('hunter22', json.dumps([made.summary, made.content, made.facts]))
                self.assertEqual(made.summary.count(addresses.NOT_SHOWN), 2)
                self.assertEqual(made.facts, {'resources': [{'uri': SHOWN, 'altered': True}]})

    def test_the_addresses_kept_are_bounded(self):
        parts = [{'type': 'resource_link', 'uri': f'doc://{number}/' + 'x' * 100, 'name': 'n'} for number in range(500)]
        made = self.made(*parts)
        self.assertLessEqual(len(json.dumps(made.facts['resources'])), outside.GIVEN_BYTES + 1024)
        self.assertLessEqual(len(made.facts['resources']), outside.GIVEN_MOST)


class RunCase(RunsCase):
    """Runs against the scripted server, its resources switched on."""

    def offering(self, form='first', http=False, on=True, name='scripted', trust='never_ask', **script) -> str:
        """A server that offers `PAGE`, whose echo links `doc://linked`; its id. `requests()` gives what it was asked."""
        link = {'type': 'resource_link', 'uri': 'doc://linked', 'name': 'Linked'}
        script = dict({'form': form, 'resources': [entry(PAGE)], 'calls': dict(CALLS, echo={'result': {'content': [link]}}),
                       'reads': {PAGE: [text(PAGE, 'The page.')], 'doc://linked': [text('doc://linked', 'The link.')]}},
                      **script)
        if http:
            self.at = Harness(script_of('', **script))
            self.addCleanup(self.at.stop)
            return self.add(name, transport='http', url=self.at.url, command=None, arguments=[], trust=trust, resources=on)
        self.at = None
        record = os.path.join(self.folder, f'record-offering-{self.records}')
        made = self.add(name, arguments=[str(SCRIPT), json.dumps(script_of(record, **script))], trust=trust, resources=on)
        self.recorded_at = record
        return made

    def requests(self) -> list:
        """The requests of what it offers, each method with the address read."""
        if self.at is not None:
            lines = self.at.bodies()
        else:
            with open(self.recorded_at, encoding='utf-8') as file:
                lines = [json.loads(line) for line in file if line.strip()]
        return [(line['method'], line['params'].get('uri')) for line in lines if line.get('method') in OFFERS]

    def said(self, index=-1) -> str:
        """The last message of the model's request `index`: the result of the call before."""
        return self.calls[index]['messages'][-1]['content']


def reads(**arguments):
    return [piece(calls=[call(READ_RESOURCE, **arguments)]), done()]


class RunTests(RunCase):
    def test_an_agent_opens_the_resource_a_tool_linked_in_both_forms_over_both_transports(self):
        for number, (form, http) in enumerate((form, http) for form in ('first', 'second') for http in (False, True)):
            with self.subTest(form=form, http=http):
                name = f'srv{number}'
                self.offering(form, http, name=name)
                before = len(self.calls)
                task = self.go([piece(calls=[call(f'{name}__echo', q='x')]), done()],
                               reads(server=name, uri='doc://linked'), [piece('Read.'), done()],
                               tools=[f'{name}__echo', READ_RESOURCE])
                self.assertEqual(task['status']['state'], rec.COMPLETED)
                self.assertIn(READ_RESOURCE, self.offered(before))
                self.assertIn(f'The server linked a resource: doc://linked. read_resource {{"server": "{name}", "uri": '
                              '"doc://linked"} opens it.', self.said(before + 1))
                self.assertIn(f'of the outside server {name}, stored as text#', self.said(before + 2))
                self.assertIn('The link.', self.said(before + 2))
                self.assertEqual(self.requests(), [('resources/read', 'doc://linked')])

    def test_with_the_switch_off_the_link_is_said_as_before_and_the_tool_is_not_there(self):
        self.offering(on=False)
        task = self.go([piece(calls=[call(ECHO, q='x')]), done()], reads(server='scripted', uri='doc://linked'),
                       [piece('No.'), done()], tools=[ECHO, READ_RESOURCE])
        self.assertEqual(self.offered(), [ECHO])
        self.assertIn('The server linked a resource, not fetched: doc://linked (Linked)', self.said(1))
        self.assertIn('Unknown tool', self.said(2))
        self.assertEqual(self.requests(), [])
        self.assertEqual(task['status']['state'], rec.COMPLETED)

    def test_the_default_tools_have_it_only_with_such_a_server_and_named_tools_never_gain_it(self):
        self.go([piece('One.'), done()])
        without = self.calls[-1]['tools']
        server_id = self.offering()
        self.go([piece('Two.'), done()])
        self.assertEqual([tool for tool in self.calls[-1]['tools'] if tool['function']['name'] != READ_RESOURCE], without)
        self.assertEqual(len(self.calls[-1]['tools']), len(without) + 1)
        self.go([piece('Three.'), done()], tools=['kit_read'])
        self.assertEqual(self.offered(-1), ['kit_read'])
        for change in ({'isEnabled': False}, {'isEnabled': True, 'resources': False}):
            self.engine.update_server({'id': server_id, **change})
            self.go([piece('Four.'), done()])
            self.assertEqual(self.calls[-1]['tools'], without)

    def test_the_switch_holds_from_the_next_call(self):
        server_id = self.offering()
        self.offering(name='second')

        def off(kwargs):
            self.engine.update_server({'id': server_id, 'resources': False})
            return iter(reads(server='scripted', uri=PAGE))

        def on(kwargs):
            self.engine.update_server({'id': server_id, 'resources': True})
            return iter(reads(server='scripted', uri=PAGE))
        self.script += [lambda kwargs: iter(reads(server='scripted', uri=PAGE)), off, on]
        self.go([piece('Done.'), done()], tools=[READ_RESOURCE])
        self.assertIn('The page.', self.said(-3))
        self.assertIn('There is no server scripted you can read from. You can read from: second.', self.said(-2))
        self.assertIn('The page.', self.said(-1))

    def test_a_link_with_a_sign_in_is_opened_by_what_is_shown_and_the_record_holds_no_sign_in(self):
        link = {'type': 'resource_link', 'uri': SECRET, 'name': 'Private'}
        self.offering(calls={'echo': {'result': {'content': [link]}}}, reads={SECRET: [text(SECRET, 'Private words.')]})
        task = self.go([piece(calls=[call(ECHO, q='x')]), done()], reads(server='scripted', uri=SHOWN),
                       [piece('Read.'), done()], tools=[ECHO, READ_RESOURCE])
        self.assertIn('Private words.', self.said())
        self.assertEqual(self.requests(), [('resources/read', SECRET)])
        self.assertNotIn('hunter22', json.dumps([[each['messages'] for each in self.calls], self.stored(task['id'])]))

    def test_an_address_another_server_or_session_gave_is_not_opened(self):
        self.offering(name='second', resources=[])
        self.offering()
        self.go([piece(calls=[call(ECHO, q='x')]), done()], reads(server='second', uri='doc://linked'),
                [piece('No.'), done()], tools=[ECHO, READ_RESOURCE])
        self.assertIn('The server second did not give the address doc://linked, so it is not opened.', self.said())
        self.go(reads(server='scripted', uri='doc://linked'), [piece('No.'), done()], tools=[READ_RESOURCE])
        self.assertIn('The server scripted did not give the address doc://linked', self.said())
        self.assertNotIn(('resources/read', 'doc://linked'), self.requests())

    def test_an_image_is_seen_by_the_model(self):
        self.offering(reads={PAGE: [{'uri': PAGE, 'mimeType': 'image/png', 'blob': base64.b64encode(PNG).decode()}]})
        self.go(reads(server='scripted', uri=PAGE), [piece('Seen.'), done()], tools=[READ_RESOURCE])
        self.assertEqual(self.calls[-1]['messages'][-1]['content'], 'The image image#1, from read_resource.')
        self.assertTrue(self.calls[-1]['messages'][-1].get('images'))

    # What is asked.

    def test_each_trust_level_asks_as_for_a_read_only_tool_of_that_server(self):
        for trust, asks in (('ask', True), ('ask_writes', False), ('never_ask', False)):
            self.offering(trust=trust, name=trust)
            for given, message, lines in (
                    ({}, f'Allow Read Resource to list what the outside server {trust} offers to read?',
                     [f'Server: {trust}']),
                    ({'uri': PAGE}, f'Allow Read Resource to open {PAGE} from the outside server {trust}?',
                     [f'Server: {trust}', f'Address: {PAGE}'])):
                with self.subTest(trust=trust, given=given):
                    before = self.requests()
                    task = self.go(reads(server=trust, **given), [piece('Done.'), done()], tools=[READ_RESOURCE])
                    if asks:
                        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
                        asked = self.asked(task['id'])
                        self.assertEqual(asked['message'], message)
                        self.assertEqual([said for said in map(str.strip, question_lines(asked, None)) if said in lines], lines)
                        self.assertEqual(self.requests(), before)
                        self.respond(task['id'], 'allow_once')
                        task = self.reach(task['id'], *rec.TERMINAL)
                    self.assertEqual(task['status']['state'], rec.COMPLETED)
                    self.assertGreater(len(self.requests()), len(before))

    def test_always_allowed_is_for_that_server_alone(self):
        self.offering(trust='ask', name='second')
        self.offering(trust='ask')
        task = self.go(reads(server='scripted'), [piece('Done.'), done()], tools=[READ_RESOURCE])
        self.respond(task['id'], 'allow_always')
        self.reach(task['id'], *rec.TERMINAL)
        rule, = self.db.rules.rules()
        self.assertEqual((rule['kind'], rule['tool'], rule['server_id'] is not None), ('mcp_tool', RESOURCE_RULE, True))
        task = self.go(reads(server='scripted', uri=PAGE), [piece('Done.'), done()], tools=[READ_RESOURCE])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        task = self.go(reads(server='second', uri=PAGE), [piece('Done.'), done()], tools=[READ_RESOURCE])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.engine.cancel_task({'id': task['id']})


class ChildTests(SubagentCase, RunCase):
    def test_a_sub_agent_has_it_where_its_parent_does_and_opens_what_the_parent_was_given(self):
        self.offering()
        self.child('Read it.', lambda kwargs: iter(reads(server='scripted', uri='doc://linked')),
                   lambda kwargs: iter([piece('It says The link.'), done()]))
        self.go([piece(calls=[call(ECHO, q='x')]), done()], [piece(calls=[spawn('Read it.', name='a')]), done()],
                [piece(calls=[wait('a', seconds=30)]), done()], [piece('Done.'), done()],
                tools=[ECHO, READ_RESOURCE, 'spawn_agent', 'wait_agent'])
        first, second = self.asked['Read it.']
        self.assertIn(READ_RESOURCE, [tool['function']['name'] for tool in first['tools']])
        self.assertIn('The link.', second['messages'][-1]['content'])
        self.child('No tool.', lambda kwargs: iter([piece('Nothing.'), done()]))
        self.go([piece(calls=[spawn('No tool.', name='a')]), done()], [piece(calls=[wait('a', seconds=30)]), done()],
                [piece('Done.'), done()], tools=[ECHO, 'spawn_agent', 'wait_agent'])
        self.assertNotIn(READ_RESOURCE, [tool['function']['name'] for tool in self.asked['No tool.'][0]['tools']])


class OutsideClient:
    """An outside client of Tureen's own server, and an agent it started, in the form of `FORM`."""

    def test_it_is_neither_listed_to_nor_called_by_a_client_nor_had_by_its_agent(self):
        store = self.db.servers
        self.engine.write(lambda: store.add({'name': 'scripted', 'transport': 'stdio', 'command': 'not-run',
                                             'resources': True}))
        self.assertEqual(len(self.runtime.context.outside_tools.readable()), 1)
        client_ = self.client()
        self.assertNotIn(READ_RESOURCE, self.names(client_))
        errors = [client_.call('tools/call', {'name': name, 'arguments': {}}) for name in (READ_RESOURCE, 'no_such_tool')]
        self.assertEqual(json.dumps(errors[0]['error']['message']).replace(READ_RESOURCE, '*'),
                         json.dumps(errors[1]['error']['message']).replace('no_such_tool', '*'))
        self.allow(self.agent(), self.agent('Named', tools=[READ_RESOURCE, 'list_models']))
        for name in ('Reviewer', 'Named'):
            with self.subTest(agent=name):
                self.script += [lambda kwargs: iter(reads(server='scripted')), test_mcp_agent_runs.answers('Done.')]
                found = self.run_it(client_, agent=name)
                self.assertFalse(found['isError'], found)
                self.assertNotIn(READ_RESOURCE, [tool['function']['name'] for tool in self.calls[-1]['tools']])
                self.assertIn('Unknown tool', self.calls[-1]['messages'][-1]['content'])


class FirstClientTests(OutsideClient, test_mcp_agent_runs.Case):
    FORM = FIRST


class SecondClientTests(OutsideClient, test_mcp_agent_runs.Case):
    FORM = SECOND


if __name__ == '__main__':
    unittest.main()
