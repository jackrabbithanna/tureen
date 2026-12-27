"""What an outside MCP server offers to read, as Tureen's client asks for it (step 17, WP-366), against the scripted server
(`mcp_server_script.py`) in both forms of the protocol, over stdio and over HTTP: the two lists read page by page, cut at
each of their mosts and said to be, an entry that cannot be read left out and noted, kept while fresh and read again on
the server's notice; a server that declared no resources, or whose switch is off, never asked, the requests it got
counted; and one resource read, a text, a blob and several parts, too large, too slow and stopped. And the addresses
alone: a sign-in taken out and put back, and the templates (`mcp.addresses`).

The waits are generous where a slow machine must start Python in time. Every server ends by itself at its script's
`life`; the tests end their connections and look at the end that no process of theirs is left."""
import base64
import threading
import time
import unittest
from unittest.mock import patch

from engine_kind import until
from src.mcp import addresses, client
from test_mcp_client_forms import FormCase, check_written
from test_mcp_client_http import HttpCase
from test_mcp_client_stdio import LIFE, STARTED, WAIT, gone

OFFERS = ('resources/list', 'resources/templates/list', 'resources/read')
FORMS = ('first', 'second')


def tearDownModule():
    end = time.monotonic() + LIFE + 5
    while time.monotonic() < end and not all(gone(pid) for pid in STARTED):
        time.sleep(0.1)
    left = [pid for pid in STARTED if not gone(pid)]
    assert not left, f'Processes left running: {left}'


def resource(uri: str, name='A page', **more) -> dict:
    return dict({'uri': uri, 'name': name}, **more)


def pages(count: int) -> list:
    return [resource(f'doc://page/{number}', f'Page {number}') for number in range(count)]


def uris(listed: client.Listed) -> list:
    return [entry.get('uri', entry.get('uriTemplate')) for entry in listed.entries]


class Offered:
    """The tests, once for each transport: `server` starts one in a form and gives its connection, `asked` the methods
    of the requests it got, `lines` the messages."""

    def test_both_lists_are_read_page_by_page_and_kept_while_fresh(self):
        template = {'uriTemplate': 'doc://{name}', 'name': 'Any'}
        for form in FORMS:
            with self.subTest(form=form):
                made = self.server(form, resources=pages(5), templates=[template], offered=2)
                listed = made.resources(WAIT)
                self.assertEqual((uris(listed), listed.cut), ([f'doc://page/{number}' for number in range(5)], False))
                self.assertEqual(made.resource_templates(WAIT), client.Listed((template,), False))
                self.assertIs(made.resources(WAIT), listed)
                made.resource_templates(WAIT)
                self.assertEqual([self.asked().count(method) for method in OFFERS], [3, 1, 0])
                self.checked()

    def test_a_list_no_longer_fresh_is_read_again(self):
        made = self.server('second', resources=[pages(1), pages(2)], ttl=0)
        self.assertEqual([len(made.resources(WAIT).entries) for _read in range(3)], [1, 2, 2])
        self.assertEqual(self.asked().count(OFFERS[0]), 3)

    def test_each_most_cuts_a_list_and_it_says_so(self):
        for form in FORMS:
            for name, value, offered, kept in (('PAGES_MOST', 2, 2, 4), ('OFFERED_BYTES', 150, 0, 3)):
                with self.subTest(form=form, most=name), patch.object(client, name, value):
                    made = self.server(form, resources=pages(9), offered=offered)
                    self.assertEqual((len(made.resources(WAIT).entries), made.resources(WAIT).cut), (kept, True))
            with self.subTest(form=form, most='entries'):
                made = self.server(form, resources=pages(9), templates=[
                    {'uriTemplate': f'doc://{number}/{{name}}', 'name': 'T'} for number in range(9)])
                made._resources.most, made._templates.most = 9, 8
                self.assertFalse(made.resources(WAIT).cut)
                listed = made.resource_templates(WAIT)
                self.assertEqual((len(listed.entries), listed.cut), (8, True))
                self.assertIn('was cut at 8 entries', self.logged(made))
        self.assertEqual((client.PAGES_MOST, client.RESOURCES_MOST, client.TEMPLATES_MOST, client.OFFERED_BYTES),
                         (100, 2000, 200, 1024 * 1024))

    def test_an_entry_that_cannot_be_read_is_left_out_and_noted(self):
        long = 'doc://' + 'x' * client.ADDRESS_MOST
        made = self.server('first', resources=['text', {'name': 'No address'}, {'uri': 'doc://no-name'},
                                               resource(long), resource('doc://a'), resource('doc://a', 'Again'),
                                               resource('doc://b')])
        listed = made.resources(WAIT)
        self.assertEqual((uris(listed), listed.cut), (['doc://a', 'doc://b'], False))
        logged = self.logged(made)
        for why in ('it is no object', 'it has no uri', 'it has no name', 'its uri is longer than 2048 characters',
                    'its uri was given before'):
            self.assertIn(f'an entry of resources/list was left out: {why}', logged)
        self.assertNotIn('doc://', logged)

    def test_the_server_s_notice_has_the_list_read_again(self):
        made = self.server('first', resources=[pages(1), pages(2)], **self.NOTICE)
        self.assertEqual(len(made.resources(WAIT).entries), 1)
        until(lambda: self.asked().count(OFFERS[0]) == 2, WAIT, 'The list was not read again')
        self.assertEqual(len(made.resources(WAIT).entries), 2)
        self.assertEqual(self.asked().count(OFFERS[0]), 2)

    def test_a_server_that_declared_none_or_whose_switch_is_off_is_never_asked(self):
        for form in FORMS:
            for on, script, words in ((True, {}, 'The server scripted[-0-9]* offers no resources.'),
                                      (False, {'resources': pages(1), 'reads': {'doc://page/0': []}},
                                       'The switch Resources and Prompts of the server scripted[-0-9]* is off.')):
                with self.subTest(form=form, on=on):
                    made = self.server(form, on=on, **script)
                    for ask in (made.resources, made.resource_templates, lambda: made.read_resource('doc://page/0')):
                        with self.assertRaisesRegex(client.NotOffered, words):
                            ask()
                    self.assertEqual([method for method in self.asked() if method in OFFERS], [])

    def test_a_server_without_templates_has_none(self):
        for form in FORMS:
            with self.subTest(form=form):
                made = self.server(form, resources=pages(1))
                self.assertEqual(made.resource_templates(WAIT), client.Listed((), False))

    def test_a_resource_is_read_its_parts_in_order(self):
        parts = [{'uri': 'doc://a', 'mimeType': 'text/plain', 'text': 'one'},
                 {'uri': 'doc://a#2', 'mimeType': 'image/png', 'blob': base64.b64encode(b'\0\1').decode()}]
        for form in FORMS:
            with self.subTest(form=form):
                made = self.server(form, resources=[], reads={'doc://a': parts, 'doc://b': parts[:1],
                                                              'doc://odd': {'result': {'contents': 'text'}}})
                self.assertEqual(made.read_resource('doc://a', WAIT), parts)
                self.assertEqual(made.read_resource('doc://b', WAIT), parts[:1])
                with self.assertRaisesRegex(client.RemoteError, 'Resource not found: doc://none'):
                    made.read_resource('doc://none', WAIT)
                with self.assertRaises(client.ClientError):
                    made.read_resource('doc://odd', WAIT)
                asked = [line['params']['uri'] for line in self.lines() if line.get('method') == OFFERS[2]]
                self.assertEqual(asked, ['doc://a', 'doc://b', 'doc://none', 'doc://odd'])
                self.checked()

    def test_a_read_too_slow_ends_in_time_and_one_stopped_at_once(self):
        for form in FORMS:
            with self.subTest(form=form):
                made = self.server(form, resources=[], reads={'doc://slow': {'hang': True}})
                with self.assertRaises(client.RequestTimedOut):
                    made.read_resource('doc://slow', 1.0)
                stop = threading.Event()
                threading.Timer(0.5, stop.set).start()
                began = time.monotonic()
                with self.assertRaises(client.RequestCancelled):
                    made.read_resource('doc://slow', WAIT, stop=stop)
                self.assertLess(time.monotonic() - began, WAIT / 2)

    def test_a_read_past_what_one_message_may_be_fails_and_the_connection_goes_on(self):
        reads = {'doc://large': [{'uri': 'doc://large', 'text': 'x' * 5000}], 'doc://a': [{'uri': 'doc://a', 'text': 'a'}]}
        made = self.server('first', limit=4096, resources=[], reads=reads)
        with self.assertRaises(client.ClientError):
            made.read_resource('doc://large', 2.0)
        self.assertEqual(made.read_resource('doc://a', WAIT)[0]['text'], 'a')


class StdioServers(FormCase):
    """The servers over stdio, for these tests and those of the prompts (`test_mcp_client_prompts`)."""
    NOTICE = {'notify_resources': True}

    def server(self, form, on=True, limit=None, **script) -> client.Connection:
        server_id = self.add(dict({'form': form}, **script))
        self.store.update(server_id, {'resources': on})
        return self.start(server_id, **({} if limit is None else {'line_limit': limit}))

    def lines(self) -> list:
        return self.recorded()

    def asked(self) -> list:
        return self.methods()

    def checked(self):
        check_written(self.recorded())

    def logged(self, made) -> str:
        with open(client.log_path(self.folder, made.id), encoding='utf-8', errors='replace') as file:
            return file.read()


class StdioOfferedTests(Offered, StdioServers):
    def test_a_form_remembered_is_asked_once_what_it_declares(self):
        for script, declared in (({'resources': pages(1)}, True), ({}, False)):
            with self.subTest(declared=declared):
                server_id = self.add(dict({'form': 'second'}, **script))
                self.store.update(server_id, {'resources': True})
                self.start(server_id).close()
                made = self.start(server_id)
                self.assertNotIn('server/discover', self.methods())
                for _again in range(2):
                    if declared:
                        self.assertEqual(len(made.resources(WAIT).entries), 1)
                    else:
                        self.assertRaises(client.NotOffered, made.resources, WAIT)
                self.assertEqual(self.methods().count('server/discover'), 1)
                self.assertEqual(self.methods().count(OFFERS[0]), 1 if declared else 0)


class HttpServers(HttpCase):
    """As `StdioServers`, over HTTP."""
    NOTICE = {'notify_resources': 'before', 'stream': True}  # a notice comes on the stream of a request

    def server(self, form, on=True, limit=None, **script):
        self.at = self.harness(dict({'form': form}, **script))
        server_id = self.add(self.at)
        self.store.update(server_id, {'resources': on})
        return self.start(server_id, **({} if limit is None else {'line_limit': limit}))

    def lines(self) -> list:
        return self.at.bodies()

    def asked(self) -> list:
        return self.at.methods()

    def checked(self):
        self.written(self.at)

    def logged(self, made) -> str:
        with open(client.log_path(self.folder, made.id), encoding='utf-8', errors='replace') as file:
            return file.read()


class HttpOfferedTests(Offered, HttpServers):
    pass


class AddressTests(unittest.TestCase):
    def test_a_sign_in_is_taken_out_to_the_character(self):
        for address, shown, secret in (
                ('https://me:pw@example.org/a?b=c@d', 'https://example.org/a?b=c@d', 'me:pw@'),
                ('https://me@example.org', 'https://example.org', 'me@'),
                ('ftp://a@b:c@example.org:21/x', 'ftp://example.org:21/x', 'a@b:c@'),
                ('https://me:p/w@example.org/a', 'https://example.org/a', 'me:p/w@'),
                ('file:///home/a@b', 'file:///home/a@b', ''), ('mailto:a@example.org', 'mailto:a@example.org', ''),
                ('https://example.org:8080/a@b', 'https://example.org:8080/a@b', ''),
                ('https://[::1]:80/a@b', 'https://[::1]:80/a@b', ''), ('', '', '')):
            with self.subTest(address=address):
                found = addresses.split(address)
                self.assertEqual((found.shown, found.secret), (shown, secret))
                self.assertEqual(''.join(found), address)

    def test_words_beside_an_address_lose_its_sign_in_and_its_password(self):
        hidden = addresses.split('https://me:secret@example.org/')
        self.assertEqual(hidden.out_of('No https://me:secret@example.org/ for secret, some'),
                         'No https://example.org/ for …, some')
        self.assertEqual(addresses.split('doc://a').out_of('as it is'), 'as it is')

    def test_a_template_s_blanks_and_what_it_makes(self):
        for template, names, makes, not_these in (
                ('file:///{path}', ['path'], ['file:///a/b.txt'], ['file:///', 'http:///a', 'file://']),
                ('db://{table}/rows/{id}', ['table', 'id'], ['db://a/rows/1'], ['db:///rows/1', 'db://a/rows/', 'db://a/1']),
                ('doc://find{?q,limit}', ['q', 'limit'], ['doc://find?q=a&limit=2', 'doc://find'], ['doc://fin', 'doc://findq=a']),
                # A `{?…}` may be absent (RFC 6570): how another Tureen lists a document.
                ('tureen:document/{id}{?offset}', ['id', 'offset'], ['tureen:document/a?offset=5', 'tureen:document/a'],
                 ['tureen:document/', 'tureen:collection/a']),
                ('doc://one', [], ['doc://one'], ['doc://one/', 'doc://on']),
                ('doc://{+path}', None, [], ['doc://a']), ('doc://{a,b}', None, [], ['doc://1,2']),
                ('doc://{name', None, [], ['doc://{name'])):
            with self.subTest(template=template):
                self.assertEqual(addresses.blanks(template), names)
                self.assertTrue(all(addresses.fits(template, address) for address in makes))
                self.assertFalse(any(addresses.fits(template, address) for address in not_these))

    def test_an_address_made_by_a_template_with_a_sign_in_is_made_whole(self):
        template = 'https://me:pw@example.org/{page}'
        self.assertEqual(addresses.made_whole(template, 'https://example.org/a'), 'https://me:pw@example.org/a')
        self.assertIsNone(addresses.made_whole(template, 'https://other.org/a'))
        self.assertIsNone(addresses.made_whole('https://{user}@example.org/a', 'https://example.org/a'))
        self.assertEqual(addresses.made_whole('doc://{page}', 'doc://a'), 'doc://a')

    def test_a_long_address_is_matched_in_a_moment(self):
        began = time.monotonic()
        addresses.fits('doc://' + '{a}x' * 200, 'doc://' + 'x' * 2000 + 'y')
        addresses.split('https://' + ':@' * 5000)
        self.assertLess(time.monotonic() - began, 1.0)


if __name__ == '__main__':
    unittest.main()
