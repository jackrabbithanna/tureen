"""What is left on the account of a gateway's host (WP-354), against a loopback gateway: what OpenRouter's and Vercel's
types read of it, a figure that cannot be read among it; the lines it is said in; the call; and `tureen hosts account`.
No GTK."""
import contextlib
import io
import json
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from src.cli import main as cli, statuses
from src.cli.output import Output
from src.cli.service import Failed, Service
from src.engine import hosts as hosts_module
from src.engine import own
from src.engine.errors import (HostError, HostNotFoundError, HostTimedOutError, InvalidParamsError,
                               UnsupportedOperationError)
from src.host_account import account_lines, dollar_words
from src.providers import PROVIDERS, ProviderError
from test_gateway_routing import CallCase

LIMITED = {'limit': 10, 'limit_remaining': 7.5, 'limit_reset': 'monthly', 'usage': 2.5, 'usage_daily': 0.1,
           'usage_weekly': 0.9, 'usage_monthly': 2.5, 'is_free_tier': False, 'byok_usage': 0, 'expires_at': None}
OPEN = dict(LIMITED, limit=None, limit_remaining=None, limit_reset=None)
CREDIT = {'total_credits': 25, 'total_usage': 0.4}
BALANCE = {'balance': '95.50', 'total_used': '4.50', 'token_pass': None}
REFUSAL = 'Only management keys can fetch credits for an account'

SPENT = [('This key has spent in all', '$2.50'), ('This key has spent today (UTC)', '$0.10'),
         ('This key has spent this week (UTC)', '$0.90'), ('This key has spent this month (UTC)', '$2.50')]
LIMIT = [('This key’s limit', '$10'), ('Left of this key’s limit', '$7.50'),
         ('This key’s limit begins again', 'Every month (UTC)')]
NO_LIMIT = [('This key’s limit', 'No limit')]
LEFT = [('Account balance', '$24.60 of $25 bought')]
NOT_READ = [('Account balance', 'This key may not read the account’s balance.')]
GATE = [('Account balance', '$95.50'), ('The account has spent', '$4.50')]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        with contextlib.suppress(BrokenPipeError):  # an asker that went away
            self.tell_account()

    def tell_account(self):
        server = self.server
        server.received.append((self.path, self.headers.get('Authorization')))
        server.free.wait(20)
        status, body = server.answers[self.path.rsplit('/', 1)[1]]
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        self.server.received.append(('POST ' + self.path, None))
        self.send_error(405)


class Accounts:
    """A loopback gateway both types are moved to. `tell` sets what it says of the account."""
    def serve_accounts(self):
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        self.server.received, self.server.answers, self.server.free = [], {}, threading.Event()
        self.server.free.set()
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.server.free.set)
        self.url = f'http://127.0.0.1:{self.server.server_port}/api'
        for kind in ('openrouter', 'vercel'):
            moved = patch.object(PROVIDERS[kind], 'fixed_url', self.url)
            moved.start()
            self.addCleanup(moved.stop)

    def tell(self, key=None, credits=None, refused=None):
        self.server.answers = {'key': (200, {'data': key}), 'credits': (200, credits)}
        if refused:
            self.server.answers['credits'] = (refused, {'error': {'message': REFUSAL, 'code': refused}})

    @property
    def asked(self):
        return [path for path, _key in self.server.received]


class TypeTests(Accounts, unittest.TestCase):
    def setUp(self):
        self.serve_accounts()

    def lines(self, kind):
        return account_lines(PROVIDERS[kind](self.url, 'h').account().record())

    def test_the_gateways_alone_say_it(self):
        self.assertEqual({kind for kind, cls in PROVIDERS.items() if cls.capabilities.account}, {'openrouter', 'vercel'})
        for kind, cls in PROVIDERS.items():
            if not cls.capabilities.account:
                with self.subTest(kind=kind), self.assertRaises(NotImplementedError):
                    cls('http://127.0.0.1:9', 'h').account()

    def test_a_key_with_a_limit_one_with_none_and_one_refused_the_balance(self):
        self.tell(LIMITED, {'data': CREDIT})
        self.assertEqual(self.lines('openrouter'), [SPENT + LIMIT, LEFT])
        self.assertEqual(self.asked, ['/api/v1/key', '/api/v1/credits'])
        self.tell(OPEN, {'data': CREDIT})
        self.assertEqual(self.lines('openrouter'), [SPENT + NO_LIMIT, LEFT])
        for status in (401, 403):
            self.tell(LIMITED, refused=status)
            self.assertEqual(self.lines('openrouter'), [SPENT + LIMIT, NOT_READ])

    def test_vercel_s_balance_and_what_was_spent(self):
        self.tell(credits=BALANCE)
        self.assertEqual(self.lines('vercel'), [GATE])
        self.assertEqual(self.asked, ['/api/v1/credits'])
        self.tell(credits={'balance': '-0.25', 'total_used': '0'})
        self.assertEqual(self.lines('vercel'), [[('Account balance', '-$0.25'), ('The account has spent', '$0')]])

    def test_a_figure_that_cannot_be_read_is_unknown_and_never_nothing(self):
        odd = {'limit': '10', 'usage': '2.5', 'usage_daily': None, 'usage_weekly': True, 'usage_monthly': [1],
               'limit_reset': 3}
        for key in (odd, {}, None, [], 'spent'):
            self.tell(key, {'data': {'total_credits': 25}})
            with self.subTest(key=key):
                found, account = self.lines('openrouter')
                self.assertEqual([title for title, _value in found], [title for title, _value in SPENT + LIMIT[:2]])
                self.assertEqual({value for _title, value in found}, {'Unknown'})
                self.assertEqual(account, [('Account balance', 'Unknown of $25 bought')])
        self.tell(dict(LIMITED, limit_remaining=None, limit_reset='yearly'), {'data': {'total_usage': 3}})
        found, account = self.lines('openrouter')
        self.assertEqual(found[4:], [('This key’s limit', '$10'), ('Left of this key’s limit', 'Unknown'),
                                     ('This key’s limit begins again', 'yearly')])
        self.assertEqual(account, [('Account balance', 'Unknown'), ('The account has spent', '$3')])
        for amount in (None, '', 'lots', '1,5', 'nan', '1e3', [], False, '9' * 400):
            self.tell(credits={'balance': amount})
            with self.subTest(amount=amount):
                self.assertEqual(self.lines('vercel'), [[('Account balance', 'Unknown'),
                                                         ('The account has spent', 'Unknown')]])

    def test_a_request_that_fails_is_a_failure(self):
        self.tell(LIMITED, refused=500)
        with self.assertRaisesRegex(ProviderError, REFUSAL):
            self.lines('openrouter')
        self.server.answers['key'] = (401, {'error': {'message': 'No such key'}})
        with self.assertRaisesRegex(ProviderError, 'rejected the API key'):
            self.lines('openrouter')
        self.tell(credits=BALANCE, refused=401)
        with self.assertRaisesRegex(ProviderError, 'rejected the API key'):
            self.lines('vercel')

    def test_an_amount_is_said_as_a_run_s_cost_is_and_to_the_cent(self):
        for value, words in ((0.0, '$0'), (0.00012345, '$0.0001234'), (0.4, '$0.40'), (95.5, '$95.50'), (123.456, '$123.46'),
                             (12345.67, '$12345.67'), (10000.0, '$10000'), (-3.5, '-$3.50'), (None, 'Unknown')):
            with self.subTest(value=value):
                self.assertEqual(dollar_words(value), words)


class CallAndCommandTests(Accounts, CallCase):
    def setUp(self):
        super().setUp()
        self.serve_accounts()

    def ask(self, host):
        found = self.engine.host_account({'id': host['id']})
        own.result('hosts/account', found)
        return found

    def test_the_call_asks_anew_each_time_with_the_host_s_key(self):
        router, gate = self.gateway('openrouter', name='Router'), self.gateway()
        self.assertEqual(self.server.received, [])
        self.tell(LIMITED, {'data': CREDIT})
        self.assertEqual(self.ask(router), {
            'key': {'spent': 2.5, 'spentToday': 0.1, 'spentWeek': 0.9, 'spentMonth': 2.5, 'limited': True, 'limit': 10.0,
                    'limitLeft': 7.5, 'limitReset': 'monthly'},
            'account': {'readable': True, 'bought': 25.0, 'spent': 0.4, 'left': 24.6}})
        self.assertEqual({key for _path, key in self.server.received}, {'Bearer gateway-secret'})
        self.tell(OPEN, refused=403)
        found = self.ask(router)
        self.assertEqual((found['key']['limited'], found['account']),
                         (False, {'readable': False, 'bought': None, 'spent': None, 'left': None}))
        self.assertEqual(len(self.server.received), 4)
        self.tell(credits=BALANCE)
        self.assertEqual(self.ask(gate), {'key': None, 'account': {'readable': True, 'bought': None, 'spent': 4.5,
                                                                   'left': 95.5}})

    def test_the_call_refuses_in_words_what_it_cannot_ask(self):
        plain = self.engine.add_host({'name': 'Desk', 'url': 'http://127.0.0.1:9', 'provider': 'ollama'})
        router = self.gateway('openrouter')
        self.tell(LIMITED, refused=500)
        for params, error in (({'id': plain['id']}, UnsupportedOperationError), ({'id': 'gone'}, HostNotFoundError),
                              ({}, InvalidParamsError), ({'id': router['id'], 'more': 1}, InvalidParamsError),
                              ({'id': router['id']}, HostError)):
            with self.subTest(params=params), self.assertRaises(error) as caught:
                self.engine.host_account(params)
        self.assertEqual(caught.exception.message, REFUSAL)
        lost = patch.object(self.runtime.context.storage.credentials, 'lookup',
                            side_effect=hosts_module.CredentialError('The keyring is locked.'))
        with lost, self.assertRaisesRegex(HostError, 'The keyring is locked.'):
            self.engine.host_account({'id': router['id']})

    def test_a_host_that_does_not_answer_is_left_at_the_engine_s_time(self):
        router = self.gateway('openrouter')
        self.tell(LIMITED, {'data': CREDIT})
        self.server.free.clear()
        began = time.monotonic()
        with patch.object(hosts_module, 'HOST_SECONDS', 0.5), self.assertRaises(HostTimedOutError):
            self.engine.host_account({'id': router['id']})
        self.assertLess(time.monotonic() - began, 5)

    def tureen(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        output = Output(out, err)
        service = Service('0', output)
        service._engine = self.engine
        arguments = cli.parser('0', output).parse_args(['hosts', 'account', *argv])
        try:
            status = arguments.run(arguments, service)
        except Failed as failed:
            status = failed.status
        return status, out.getvalue(), err.getvalue()

    def test_the_command_says_each_line_and_the_call_s_result_as_json(self):
        router = self.gateway('openrouter', name='Router', shortName='rt')
        self.gateway(name='Vercel')
        for key, refused, lines in ((LIMITED, None, SPENT + LIMIT + LEFT), (OPEN, None, SPENT + NO_LIMIT + LEFT),
                                    (LIMITED, 403, SPENT + LIMIT + NOT_READ)):
            self.tell(key, {'data': CREDIT}, refused)
            with self.subTest(lines=lines):
                self.assertEqual(self.tureen('rt'), (statuses.OK, ''.join('\t'.join(line) + '\n' for line in lines), ''))
        status, out, err = self.tureen('router', '--json')
        self.assertEqual((status, json.loads(out), err), (statuses.OK, self.ask(router), ''))
        self.tell(credits=BALANCE)
        self.assertEqual(self.tureen('Vercel')[:2], (statuses.OK, ''.join('\t'.join(line) + '\n' for line in GATE)))

    def test_the_command_s_refusals_and_a_failure(self):
        self.engine.add_host({'name': 'Desk', 'url': 'http://127.0.0.1:9', 'provider': 'ollama'})
        self.gateway('openrouter', name='Router')
        self.tell(LIMITED, refused=500)
        self.assertEqual(self.tureen('Desk'), (
            statuses.USAGE, '', 'tureen: A host of the type Ollama Server does not say what is left on its account.\n'))
        self.assertEqual(self.tureen('nowhere')[:2], (statuses.USAGE, ''))
        self.assertEqual(self.tureen('Router'), (statuses.FAILED, '', f'tureen: {REFUSAL}\n'))


if __name__ == '__main__':
    unittest.main()
