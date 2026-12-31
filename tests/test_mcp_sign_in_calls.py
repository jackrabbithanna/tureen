"""Signing in to an outside MCP server through the engine's calls (WP-358; `engine.servers`): `servers/signIn`,
`servers/giveUpSignIn` and `servers/signOut`, how a server's record says it (`signIn`, its last failure with it), who may
call them, that the address the browser opens reaches the connection that asked and nothing else, and an agent's run that
uses a server signed in to and is refused once it is signed out of. Against the scripted server and sign-in server of
`test_mcp_sign_in`, both on 127.0.0.1, with the keyring in memory and a stand-in for the browser. Without GTK.

`Site` is the two servers, for the tests of the window too (`test_mcp_sign_in_page`)."""
import json
import logging
import threading
import unittest
from pathlib import Path

import test_mcp_runs
import test_mcp_servers
import test_mcp_sign_in
from engine_kind import WAIT, until
from src.engine import own
from src.engine import records as rec
from src.engine.errors import ClientNotPermittedError, ServerNotFoundError, SignInRefusedError
from src.mcp import client
from src.mcp.oauth_http import SignInFailed
from test_chat_run import call, done, piece
from test_mcp_client_forms import tool
from test_mcp_client_http import Harness, free_port
from test_mcp_sign_in import DOCUMENT, Signing, open_page

WHERE = ' Sign in to it in Preferences, under MCP Servers.'
MARKER = 'marker-of-the-address'
LOOK = 'tracker__look'


class Site:
    """A server that takes its sign-in server's tokens alone, and that sign-in server, both ended with `case`."""
    guard = test_mcp_sign_in.Case.guard

    def __init__(self, case, **script):
        self.signing = Signing()
        case.addCleanup(self.signing.stop)
        self.good = self.more = None
        self.challenge, self.named, self.prm_seen = '', True, []
        self.prm_places = ['/.well-known/oauth-protected-resource/mcp']
        self.harness = Harness(dict({'form': 'second', 'guard': self.guard, 'tools': [
            tool('look', 'Looks.', annotations={'readOnlyHint': True})]}, **script))
        case.addCleanup(self.harness.stop)
        self.url = self.harness.url
        self.prm = {'resource': self.url, 'authorization_servers': [self.signing.url]}

    @staticmethod
    def options(**more) -> dict:
        """The holder's options for sign-ins: free ports, never Tureen's own."""
        return dict({'client_id': DOCUMENT, 'ports': (free_port(), free_port(), free_port()), 'wait_seconds': WAIT},
                    **more)


def keeping(case):
    """What keeps a sign-in's state with its row, as the daemon does."""
    def keep(server_id, url, state):
        case.engine.write(lambda: case.engine.server_store.keep_sign_in(server_id, url, state))
    return keep


class CallCase(test_mcp_servers.ServerCase):
    connect = test_mcp_servers.ServerAccessTests.connect

    def setUp(self):
        super().setUp()
        self.site = Site(self)
        self.signing = self.site.signing
        self.hold()
        self.id = self.add()

    def hold(self, **options):
        self.holder = client.Servers(self.folder, self.keys, '0.0-test', start_seconds=lambda: 10.0,
                                     moved=self.engine.server_moved, keep=self.engine.keep_server_tools,
                                     signed=keeping(self), sign_in=Site.options(**options))
        self.addCleanup(self.holder.end_all)
        self.engine.context.outside_tools.attach(self.holder)

    def add(self, **fields) -> str:
        return self.call('add_server', dict({'name': 'tracker', 'transport': 'http', 'url': self.site.url}, **fields))['id']

    def signs(self, server_id=None):
        """The record's `signIn`, the same in the list and alone; None where it has none."""
        server_id = server_id or self.id
        alone = self.call('get_server', {'id': server_id})
        listed = next(each for each in self.call('list_servers')['servers'] if each['id'] == server_id)
        self.assertEqual('signIn' in alone, 'signIn' in listed)
        return alone.get('signIn')

    def begin(self) -> dict:
        return self.call('sign_in_server', {'id': self.id})

    def over(self) -> dict:
        """The record's `signIn` once no sign-in is under way."""
        return until(lambda: (lambda found: found if not found['waiting'] else None)(self.signs()), WAIT,
                     'The sign-in did not end')

    def signed_in(self) -> dict:
        open_page(self.begin()['opens'])
        found = self.over()
        self.assertEqual(found, {'state': 'signedIn', 'site': self.host, 'waiting': False})
        return found

    @property
    def host(self) -> str:
        return self.signing.url.removeprefix('http://')

    def refused(self, name) -> SignInRefusedError:
        with self.assertRaises(SignInRefusedError) as raised:
            getattr(self.engine, name)({'id': self.id})
        return raised.exception


class SignInCallTests(CallCase):
    def test_signed_in_and_out_and_told_by_the_servers_notice(self):
        self.assertEqual(self.signs(), {'state': None, 'waiting': False})
        self.assertEqual(self.signing.seen, [])
        notices: list = []
        self.engine.listen_changes(notices.append)
        begun = self.begin()
        self.assertEqual(begun['site'], self.host)
        self.assertTrue(begun['opens'].startswith(f'{self.signing.url}/authorize?'))
        self.assertEqual(self.signs()['waiting'], True)
        self.assertEqual(self.signs()['state'], 'signedOut')  # it was asked, and it asks for one
        self.told(notices, 1)
        told = len(notices)
        self.assertIn('Tureen is signed in.', open_page(begun['opens']))
        self.assertEqual(self.over(), {'state': 'signedIn', 'site': self.host, 'waiting': False})
        until(lambda: len(notices) > told, WAIT)
        self.assertEqual({server for item in notices if item['method'] == own.SERVERS_CHANGED
                          for server in item['params']['serverIds']}, {self.id})
        self.assertEqual(self.call('sign_out_server', {'id': self.id}), {'revoked': True})
        self.assertEqual(self.signs()['state'], 'signedOut')
        self.assertEqual(self.keys.server_secrets, {})

    def test_a_sign_out_the_site_has_no_way_to_confirm(self):
        self.signing.metadata.pop('revocation_endpoint')
        self.signed_in()
        self.assertEqual(self.call('sign_out_server', {'id': self.id}), {'revoked': False})
        self.assertEqual(self.signs()['state'], 'signedOut')

    def test_the_last_failure_is_said_until_the_next_start_a_sign_in_or_a_sign_out(self):
        self.signing.answer = {'code': None, 'error': 'access_denied', 'error_description': 'Not today.'}
        open_page(self.begin()['opens'])
        found = self.over()
        self.assertEqual((found['state'], found['failed']['code']), ('signedOut', SignInFailed.REFUSED))
        self.assertIn('Not today.', found['failed']['words'])
        self.assertNotIn('Not today.', self.stored())  # a stranger's words are in memory alone
        begun = self.begin()
        self.assertNotIn('failed', self.signs())
        self.assertEqual(self.call('give_up_sign_in', {'id': self.id}), {})
        self.assertEqual(self.over()['failed'], {'code': SignInFailed.GIVEN_UP, 'words': 'The sign-in was given up.'})
        self.assertEqual(self.call('give_up_sign_in', {'id': self.id}), {})  # none under way is no error
        self.signing.answer = {}
        self.assertNotEqual(self.begin()['opens'], begun['opens'])
        self.call('give_up_sign_in', {'id': self.id})
        self.over()
        self.signed_in()  # with no failure left
        self.signing.answer = {'code': None, 'error': 'access_denied'}
        open_page(self.begin()['opens'])
        found = self.over()
        self.assertEqual((found['state'], found['failed']['code']), ('signedIn', SignInFailed.REFUSED))
        self.call('sign_out_server', {'id': self.id})
        self.assertNotIn('failed', self.signs())

    def test_a_start_that_fails_says_why_and_keeps_it_with_the_record(self):
        self.signing.metadata['code_challenge_methods_supported'] = ['plain']
        error = self.refused('sign_in_server')
        self.assertEqual(error.data, {'id': self.id, 'code': SignInFailed.PKCE})
        self.assertEqual(self.signs()['failed'], {'code': SignInFailed.PKCE, 'words': str(error)})
        # Another address is another server: nothing is said of the one before.
        self.call('update_server', {'id': self.id, 'url': 'https://b.example/mcp'})
        self.assertEqual(self.signs(), {'state': None, 'waiting': False})

    def test_ten_minutes_with_nobody(self):
        self.hold(wait_seconds=0.2)
        self.begin()
        self.assertEqual(self.over()['failed']['code'], SignInFailed.LATE)

    def test_given_up_while_it_is_still_finding(self):
        entered, let_go, guard = threading.Event(), threading.Event(), self.site.guard
        self.addCleanup(let_go.set)

        def held(handler):
            entered.set()
            let_go.wait(WAIT)
            return guard(handler)
        self.site.harness.options['guard'] = held
        found: list = []
        asking = threading.Thread(target=lambda: found.append(self.refused('sign_in_server')))
        asking.start()
        self.assertTrue(entered.wait(WAIT))
        self.assertTrue(self.signs()['waiting'])
        self.call('give_up_sign_in', {'id': self.id})
        asking.join(WAIT)
        self.assertEqual(found[0].data['code'], SignInFailed.GIVEN_UP)
        self.assertFalse(self.signs()['waiting'])
        self.assertEqual(self.signing.seen, [])

    def test_a_second_sign_in_is_refused_and_changes_nothing_of_the_first(self):
        other = self.add(name='other')
        self.begin()
        with self.assertRaises(SignInRefusedError) as raised:
            self.engine.sign_in_server({'id': other})
        self.assertEqual(raised.exception.data, {'id': other, 'code': SignInFailed.BUSY, 'server': 'tracker'})
        self.assertEqual((self.signs()['waiting'], self.signs(other)), (True, {'state': None, 'waiting': False}))

    def test_a_server_never_signed_in_to_has_no_such_part_and_refuses(self):
        for fields, code in (({'name': 'notes', 'transport': 'stdio', 'command': 'notes', 'url': None},
                              SignInFailed.HTTP_ONLY),
                             ({'name': 'own', 'headers': {'authorization': 'Bearer x'}}, SignInFailed.HEADER)):
            with self.subTest(code=code):
                self.id = self.add(**{key: value for key, value in fields.items() if value is not None}) \
                    if fields['name'] == 'own' else self.call('add_server', {
                        'name': 'notes', 'transport': 'stdio', 'command': 'notes'})['id']
                self.assertIsNone(self.signs())
                self.assertEqual(self.refused('sign_in_server').data['code'], code)
                self.assertIsNone(self.signs())
        for name in ('sign_in_server', 'sign_out_server'):
            with self.assertRaises(ServerNotFoundError):
                getattr(self.engine, name)({'id': 'x'})

    def test_with_no_daemon_the_record_says_nothing_and_a_sign_in_is_refused(self):
        self.engine.context.outside_tools.attach(None)
        self.assertIsNone(self.signs())
        self.assertEqual(str(self.refused('sign_in_server')), 'Only Tureen’s daemon signs in to MCP servers.')
        self.assertEqual(self.call('give_up_sign_in', {'id': self.id}), {})

    def test_a_test_of_a_server_starts_none(self):
        job = self.engine.test_server({'id': self.id, 'transport': 'http', 'url': self.site.url})
        until(lambda: self.engine.get_job({'id': job['jobId']})['state'] == 'failed', WAIT)
        self.assertIn('The server tracker asks you to sign in.' + WHERE,
                      json.dumps(self.engine.get_job({'id': job['jobId']}), ensure_ascii=False))
        self.assertEqual(self.signs(), {'state': 'signedOut', 'waiting': False})
        self.assertEqual(self.signing.seen, [])

    def test_a_test_says_beside_its_words_whether_a_sign_in_is_what_is_missing(self):
        """WP-459: by a code, for the page's Connect; a server with a header of its own is never signed in to."""
        def tested(**fields) -> dict:
            asked = self.engine.test_server(dict({'name': 'new', 'transport': 'http', 'url': self.site.url}, **fields))
            return until(lambda: (lambda job: job if job['state'] == 'failed' else None)(
                self.engine.get_job({'id': asked['jobId']})), WAIT)
        job = tested()
        self.assertEqual((job['error'], job['errorData']), ('The server new asks you to sign in.' + WHERE, {'code': 'signIn'}))
        for value in ('Bearer x', {'secret': 'Bearer x'}):
            job = tested(headers={'authorization': value})
            self.assertEqual((job['error'], job['errorData']),
                             ('The server new is given an Authorization header: remove that header first, then sign in.',
                              {'code': 'header'}))
        self.assertNotIn('errorData', tested(url=f'http://127.0.0.1:{free_port()}/mcp'))
        self.assertEqual(len(self.call('list_servers')['servers']), 1)

    def test_a_sign_in_that_ends_well_has_the_tools_read_once_unless_the_server_is_off(self):
        """WP-459: with no window waiting, the list then says that there are tools to look at."""
        notices: list = []
        self.engine.listen_changes(notices.append)
        self.signed_in()
        until(lambda: self.call('get_server', {'id': self.id})['toolCounts'] == {'accepted': 0, 'marked': 1}, WAIT)
        until(lambda: self.call('get_server', {'id': self.id})['state'] == {'state': 'connected'}, WAIT)
        self.assertEqual(self.site.harness.methods().count('tools/list'), 1)
        self.assertTrue([item for item in notices if item['method'] == own.SERVERS_CHANGED])
        self.id = self.add(name='quiet', isEnabled=False)
        read, made = threading.Event(), self.holder.sign_ins.made

        def looked(server_id):
            made(server_id)
            read.set()
        self.holder.sign_ins.made = looked
        self.signed_in()
        self.assertTrue(read.wait(WAIT))
        found = self.call('get_server', {'id': self.id})
        self.assertEqual((found['toolCounts'], found['state']), ({'accepted': 0, 'marked': 0}, {'state': 'off'}))


class SignInAccessTests(CallCase):
    """Over the socket."""

    # An MCP client has none of the engine's calls at all (`test_mcp_door`).
    def test_only_a_window_nobody_marked_may_call_them(self):
        for marked, kind in ((False, 'command'), (True, 'command'), (True, 'window')):
            with self.subTest(marked=marked, kind=kind):
                asked, checker = self.connect(marked, kind)
                for name in ('sign_in_server', 'give_up_sign_in', 'sign_out_server'):
                    with self.assertRaises(ClientNotPermittedError):
                        getattr(asked, name)({'id': self.id})
                self.assertEqual(asked.get_server({'id': self.id})['signIn'], {'state': None, 'waiting': False})
                checker.assertClean(self)
        self.assertEqual(self.site.harness.posts, [])

    def test_the_address_reaches_the_connection_that_asked_and_nothing_else(self):
        self.signing.metadata['authorization_endpoint'] = f'{self.signing.url}/authorize?mark={MARKER}'
        records = test_mcp_sign_in.Records()
        root, level = logging.getLogger(), logging.getLogger().level
        root.addHandler(records)
        root.setLevel(logging.DEBUG)
        self.addCleanup(root.setLevel, level)
        self.addCleanup(root.removeHandler, records)
        window, checker = self.connect(False, 'window')
        others: list = []
        for kind in ('window', 'command'):
            other, _checker = self.connect(False, kind)
            others.append((other, []))
            other.listen_changes(others[-1][1].append)
        own_notices: list = []
        window.listen_changes(own_notices.append)
        begun = window.sign_in_server({'id': self.id})
        self.assertIn(MARKER, begun['opens'])
        said: list = [begun['site']]

        def look():
            for asked, _heard in (*others, (window, None)):
                said.append(json.dumps([asked.list_servers(), asked.get_server({'id': self.id})]))
        look()
        with self.assertRaises(SignInRefusedError) as raised:  # a second one while it waits
            window.sign_in_server({'id': self.id})
        said += [str(raised.exception), json.dumps(raised.exception.data)]
        self.signing.answer = {'iss': 'https://other.example'}
        open_page(begun['opens'])
        self.over()
        look()
        self.assertIn('failed', said[-1])
        until(lambda: all(heard for _other, heard in others) and own_notices, WAIT, 'The others were told nothing')
        said += [json.dumps([heard for _other, heard in others]), json.dumps(own_notices), self.stored(),
                 json.dumps(list(self.keys.server_secrets.values())), *records.lines]
        files = [path.read_bytes().decode('utf-8', 'replace') for path in Path(self.folder).rglob('*') if path.is_file()]
        self.assertTrue(files)
        state = self.signing.of('/authorize')[-1]['state'][0]
        self.assertIn(state, begun['opens'])
        for secret in (MARKER, state):
            for each in (*said, *files):
                self.assertNotIn(secret, each)
        checker.assertClean(self)


class SignInRunTests(test_mcp_runs.RunsCase):
    """An agent's run, over the scripted model."""

    USED = ([piece(calls=[call(LOOK)]), done()], [piece('Said.'), done()])
    ASKED = 'The server tracker asks you to sign in.' + WHERE

    def signed_in(self, form) -> str:
        """A server of the form signed in to, its tool accepted and its connection ended: its id."""
        self.site = Site(self, form=form)
        self.holder._sign_in_options, self.holder._signed = Site.options(), keeping(self)
        store = self.db.servers
        server_id = self.engine.write(lambda: store.add({'name': 'tracker', 'transport': 'http', 'url': self.site.url,
                                                         'trust': 'never_ask'}))['id']
        open_page(self.engine.sign_in_server({'id': server_id})['opens'])
        until(lambda: self.engine.get_server({'id': server_id})['signIn']['state'] == 'signedIn', WAIT)
        self.outside.tools(store.get(server_id), WAIT)
        self.engine.write(lambda: store.accept(server_id, ['look']))
        self.outside.refresh(server_id)
        self.outside.end(server_id)
        return server_id

    def used(self) -> int:
        """How often the server's tool was called."""
        return self.site.harness.methods().count('tools/call')

    def test_a_run_uses_a_server_signed_in_to_and_goes_on_without_it_once_signed_out(self):
        server_id = self.signed_in('first')
        task = self.go(*self.USED, tools=[LOOK, 'kit_read'])
        self.assertEqual((task['status']['state'], self.used()), (rec.COMPLETED, 1))
        self.engine.sign_out_server({'id': server_id})
        begun = len(self.site.signing.seen)
        task = self.go(*self.USED, tools=[LOOK, 'kit_read'])
        self.assertEqual((task['status']['state'], self.used()), (rec.COMPLETED, 1))
        started, = self.server_starts(task['id'])
        self.assertEqual(started[1], 'The MCP server tracker did not start, so its tools are left out of this run: '
                                     + self.ASKED)
        # Required, the run fails, as for any server that does not start.
        self.engine.write(lambda: self.db.servers.update(server_id, {'is_required': True}))
        task = self.go(self.USED[1], tools=[LOOK, 'kit_read'])
        self.assertEqual(task['status']['state'], rec.FAILED)
        self.assertEqual(self.closing(task['id'])['message'],
                         'The MCP server tracker is required, and it did not start: ' + self.ASKED)
        self.assertEqual(len(self.site.signing.seen), begun)  # no run starts a sign-in

    def test_a_server_whose_start_sends_nothing_refuses_the_run_s_call_in_the_same_words(self):
        """One known to speak the newer form is asked nothing as it starts: the call is what it refuses."""
        server_id = self.signed_in('second')
        self.engine.sign_out_server({'id': server_id})
        begun = len(self.site.signing.seen)
        task = self.go(*self.USED, tools=[LOOK, 'kit_read'])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertIn(self.ASKED, json.dumps(self.calls[-1]['messages']))
        self.assertEqual(len(self.site.signing.seen), begun)


if __name__ == '__main__':
    unittest.main()
