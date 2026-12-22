"""A search of SkillsMP (step 13, WP-309), in both forms of the engine (`engine_modes`), against the scripted SkillsMP of
`skillsmp_kit`, a server of this process's own on 127.0.0.1. First that nothing here can reach SkillsMP itself, or the desktop's
keyring; then that the token is nowhere but in the keyring and in the one header, whatever SkillsMP answers. Then what is sent,
word for word; each form an answer is taken in; each failure in its words; the token's states; and a result installed from the
scripted GitHub, with what is kept of where it was found.

`skillsmp_kit` holds every request of every test here to the name, the address and the headers that may be sent."""
import inspect
import json
import logging
import os
import shutil
import sqlite3
import threading
import time
import unittest
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import quote

from gi.repository import Gio, GLib

import engine_modes
import runner_home
from engine_kind import WAIT, until
from github_kit import COMMIT, GitHub, several
from host_kit import MemoryKeys
from skillsmp_kit import TOKEN, SkillsMP, result
from src import credentials
from src.credentials import CredentialError, CredentialStore
from src.engine.artifacts import read_whole
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.errors import (ClientNotPermittedError, CredentialRefusedError, InvalidParamsError,
                               SkillRefusedError)
from src.skills import github, reaching, skillsmp, words
from test_daemon import DaemonCase, tearDownModule  # noqa: F401  (the daemons' end is checked as in `test_daemon`)
from test_skill_calls import SkillAccessTests, SkillCase, tables
from test_skill_imports import ImportCase

OPENSSL = shutil.which('openssl')
ENDED = ('completed', 'failed', 'canceled')
LOCKED = GLib.Error('Cannot get secret of a locked object', 'secret-error', credentials.Secret.Error.IS_LOCKED)
ABSENT = GLib.Error('The name is not activatable', 'g-dbus-error-quark', 2)
SECRET = ('password_search_sync', 'password_lookup_sync', 'password_store_sync', 'password_clear_sync')


class GuardTests(unittest.TestCase):
    def test_a_test_that_put_no_server_there_connects_to_nothing(self):
        self.assertEqual((runner_home.TESTS, os.environ.get(reaching.TESTS), skillsmp.REACH, github.REACH),
                         (reaching.TESTS, '1', None, None))
        with patch.object(reaching, 'resolve', side_effect=AssertionError('looked up')), \
                patch.object(reaching, 'session', side_effect=AssertionError('connected')):
            for client in (skillsmp, github):
                self.assertRaises(reaching.NoReach, client.reach)
            self.assertRaises(reaching.NoReach, github.Client, Gio.Cancellable())
            self.assertRaises(reaching.NoReach, skillsmp.search, 'sums', 'stars', 1, None, Gio.Cancellable())
        ours = reaching.Reach()
        with patch.object(skillsmp, 'REACH', ours):
            self.assertIs(skillsmp.reach(), ours)
        self.assertEqual(skillsmp.NAME, 'skillsmp.com')


class KeyringTests(unittest.TestCase):
    def secret(self, collection=None, **answers):
        """libsecret's calls, each a stand-in: one a test gives no answer for fails the test."""
        made = {}
        for name in SECRET:
            answer = answers.get(name, AssertionError(f'{name} was called'))
            raises = isinstance(answer, BaseException)
            named = patch.object(credentials.Secret, name, **{'side_effect' if raises else 'return_value': answer})
            made[name] = named.start()
            self.addCleanup(named.stop)
        # The default collection, asked for where no token is kept: `collection` is what is given, or an error.
        class Collection:
            @staticmethod
            def for_alias_sync(_service, alias, _flags, _cancel):
                self.assertEqual(alias, credentials.Secret.COLLECTION_DEFAULT)
                if isinstance(collection, BaseException):
                    raise collection
                return collection
        named = patch.object(credentials.Secret, 'Collection', Collection)
        named.start()
        self.addCleanup(named.stop)
        return made

    def test_every_method_that_asks_the_keyring_is_the_tests_own_in_memory(self):
        # These touch what is kept for the session alone, in memory.
        in_memory = {'validate', 'has_session', 'set_session', 'forget_session'}
        public = {name for name, _value in inspect.getmembers(CredentialStore, callable) if not name.startswith('_')}
        self.assertEqual(public - set(vars(MemoryKeys)), in_memory)
        for name in in_memory:
            self.assertNotIn('Secret', inspect.getsource(getattr(CredentialStore, name)))

    def test_the_token_is_kept_read_and_cleared_under_a_schema_of_its_own(self):
        store = CredentialStore()
        made = self.secret(password_store_sync=True, password_search_sync=[object()], password_lookup_sync=TOKEN)
        store.save_skillsmp_token(TOKEN)
        schema, attributes, collection, label, token, _cancel = made['password_store_sync'].call_args.args
        self.assertEqual((schema.name, attributes, collection, label, token),
                         ('io.github.jackrabbithanna.Tureen.SkillsMPToken', {'service': 'skillsmp'},
                          credentials.Secret.COLLECTION_DEFAULT, 'Tureen SkillsMP token', TOKEN))
        self.assertNotIn(schema, (store.schema, store.token_schema, store.server_schema, store.folder_schema))
        self.assertEqual((store.has_skillsmp_token(), store.skillsmp_token(), store.keyring), (True, TOKEN, 'available'))
        self.assertIs(made['password_lookup_sync'].call_args.args[0], schema)
        made['password_clear_sync'].side_effect = None
        self.assertRaises(CredentialError, store.clear_skillsmp_token)  # it is there yet
        self.assertEqual(store.keyring, 'locked')
        made['password_search_sync'].return_value = []
        store.clear_skillsmp_token()
        self.assertIs(made['password_clear_sync'].call_args.args[0], schema)
        self.assertEqual((store.has_skillsmp_token(), store.skillsmp_token(), store.keyring), (False, None, 'available'))

    def test_with_none_kept_the_keyring_is_told_as_it_is_now(self):
        store = CredentialStore()
        for collection, state in ((SimpleNamespace(get_locked=lambda: True), 'locked'),
                                  (SimpleNamespace(get_locked=lambda: False), 'available'), (None, 'available'),
                                  (ABSENT, 'available')):
            for before in ('locked', 'absent', 'available'):
                self.secret(collection, password_search_sync=[])
                store.keyring = before  # as another call found it, a while ago
                self.assertEqual((store.has_skillsmp_token(), store.skillsmp_token(), store.keyring), (False, None, state))

    def test_a_locked_one_is_told_without_a_question_and_no_message_has_the_token(self):
        class Item:
            def get_locked(self):
                return True
        store = CredentialStore()
        self.secret(password_search_sync=[Item()])
        with patch.object(credentials.Secret, 'Item', Item):
            self.assertTrue(store.has_skillsmp_token())
            self.assertRaises(CredentialError, store.skillsmp_token)  # not looked up, which would ask the person
        self.assertEqual(store.keyring, 'locked')
        for error, state in ((LOCKED, 'locked'), (ABSENT, 'absent')):
            self.secret(**dict.fromkeys(SECRET, error))
            for call in (store.has_skillsmp_token, store.skillsmp_token, lambda: store.save_skillsmp_token(TOKEN),
                         store.clear_skillsmp_token):
                store.keyring = 'available'
                with self.assertRaises(CredentialError) as raised:
                    call()
                self.assertEqual(store.keyring, state)
                self.assertNotIn(TOKEN, str(raised.exception))
        self.secret(password_store_sync=False)
        self.assertRaises(CredentialError, store.save_skillsmp_token, TOKEN)


@unittest.skipUnless(OPENSSL, 'openssl makes the certificates of this test')
class SearchCase(ImportCase):
    def open(self):
        runtime = super().open()
        self.keys = runtime.context.storage.credentials = MemoryKeys()
        return runtime

    def setUp(self):
        super().setUp()
        self.served = SkillsMP(self, result())

    def search(self, q='sums', **more):
        return self.call('search_skillsmp', {'q': q, **more})

    def failure(self, code, **more):
        """Why a search failed, in words."""
        exc = self.refused(self.search, **more)
        self.assertEqual((exc.data['reason'], exc.data['code']), ('search', code))
        self.assertNotEqual(str(exc), code)
        return str(exc)

    def status(self):
        return self.call('skillsmp_status')


def echoes() -> list:
    """Answers (status, body, headers) that say the token back, in every place one could and in each form."""
    slashed = json.dumps(TOKEN).replace('_', '\\u005f')
    return [
        (200, {'data': {'skills': [result(TOKEN, author=TOKEN, description=f'Your key {TOKEN}.', updatedAt=TOKEN,
                                          skillUrl=f'https://skillsmp.com/x?key={TOKEN}',
                                          githubUrl=f'https://github.com/owner/{TOKEN}')]}}, {'x-ratelimit-remaining': TOKEN}),
        (200, {'message': f'no results for {TOKEN}'}, {}), (200, f'<html>{TOKEN}</html>'.encode(), {}),
        (302, b'', {'Location': f'https://evil.example/?key={TOKEN}'}),
        *((status, {'error': {'code': TOKEN, 'message': f'The key {TOKEN} is not known'}}, {'retry-after': TOKEN})
          for status in (400, 401, 403, 404, 418, 429, 500)),
        (401, f'{{"error": {slashed}}}'.encode(), {}), (401, {'message': [TOKEN], 'code': 7}, {}),
        (401, TOKEN.encode(), {})]


class TokenTests(SearchCase):
    """The token is in the keyring and in the one header, and nowhere else."""

    def test_it_is_in_no_answer_no_log_no_table_and_no_file(self):
        logged: list = []
        handler = logging.Handler(logging.DEBUG)
        handler.emit = lambda record: logged.append(handler.format(record))  # type: ignore[method-assign]
        root, level = logging.getLogger(), logging.getLogger().level
        root.addHandler(handler)
        root.setLevel(logging.DEBUG)
        self.addCleanup(root.setLevel, level)
        self.addCleanup(root.removeHandler, handler)
        answers: list = [self.call('set_skillsmp_token', {'token': TOKEN})]
        for status, body, headers in echoes():
            self.served.reply(status, body, **headers)
            try:
                answers.append(self.search('lantern'))
            except SkillRefusedError as exc:
                answers.append([str(exc), exc.data])
        answers += [self.status(), self.engine.get_settings({}), self.engine.list_jobs({}), self.engine.export_settings()]
        self.assertEqual([made[3] for made in self.served.queries()], [True] * len(echoes()))
        with self.assertRaises(CredentialRefusedError) as raised:
            self.engine.set_skillsmp_token({'token': TOKEN + ' \n x'})
        answers.append([str(raised.exception), raised.exception.data])
        for wrong in ({'token': TOKEN, 'clear': True}, {'token': [TOKEN]}, {'tokens': TOKEN}, {'token': TOKEN * 200}):
            with self.assertRaises(InvalidParamsError) as invalid:
                self.engine.set_skillsmp_token(wrong)
            answers.append([str(invalid.exception), invalid.exception.data])
        exported = read_whole(self.engine, answers[-6]['artifactId'])[0].decode()
        for where, text in (('answers', repr(answers)), ('log', '\n'.join(logged)), ('export', exported),
                            ('tables', repr(tables(self.db)))):
            with self.subTest(where=where):
                self.assertTrue(text)
                self.assertNotIn(TOKEN, text)
                self.assertNotIn('lantern', text)
        self.assertIn('SkillsMP answered in a form Tureen does not know: {"message": "no results for …"}', '\n'.join(logged))

    def test_it_is_kept_told_of_and_cleared_and_a_refusing_keyring_is_said(self):
        self.assertEqual(self.status(), {'hasToken': False, 'keyring': 'available'})
        self.served.headers = {'X-RateLimit-Remaining': '9'}
        self.search()
        self.assertEqual(self.status()['left'], {'remaining': 9})
        self.served.headers = {}
        # What was left was another's to use.
        self.assertEqual(self.call('set_skillsmp_token', {'token': f' {TOKEN} '}), {'hasToken': True, 'keyring': 'available'})
        self.assertEqual(self.keys.skillsmp, TOKEN)
        self.search()
        self.assertEqual(self.call('set_skillsmp_token', {'clear': True}), {'hasToken': False, 'keyring': 'available'})
        self.search()
        self.assertEqual([each[3] for each in self.served.queries()], [False, True, False])
        for state in ('locked', 'absent'):
            self.keys.refusing = state
            exc = self.refused(self.engine.set_skillsmp_token, {'token': TOKEN}, error=CredentialRefusedError)
            self.assertIn('Unlock' if state == 'locked' else 'No keyring', str(exc))
            self.assertIsNone(self.keys.skillsmp)
            self.assertEqual(self.status(), {'hasToken': False, 'keyring': state})
            self.assertNotIn('without', self.search())  # there is none it could have gone without
        self.assertEqual(self.served.queries()[-1][3], False)

    def test_a_locked_keyring_is_searched_without_and_said(self):
        self.call('set_skillsmp_token', {'token': TOKEN})
        self.keys.refusing = 'locked'
        self.assertEqual(self.status(), {'hasToken': True, 'keyring': 'locked'})
        made = self.search()
        self.assertEqual((made['without'], len(made['results'])), ('locked', 1))
        self.assertEqual(self.served.queries()[-1][3], False)
        self.keys.refusing = None
        self.assertNotIn('without', self.search())
        self.assertEqual(self.served.queries()[-1][3], True)

    def test_a_redirect_is_not_followed_and_the_token_does_not_go_on(self):
        self.call('set_skillsmp_token', {'token': TOKEN})
        for status, to in ((301, 'https://evil.example/'), (302, '/api/v1/skills/search?q=x'), (307, 'https://api.github.com/'),
                           (308, 'https://skillsmp.com/api/v2')):
            self.served.reply(status, b'', Location=to)
            self.assertEqual(self.failure('skillsmp_elsewhere'),
                             'SkillsMP sent the request elsewhere, which Tureen does not follow.')
        self.assertEqual(len(self.served.seen), 4)


class SentTests(SearchCase):
    def test_what_is_sent_whole(self):
        self.search('  tax\t forms\u2003& "ü"\n', sort='recent', page=3)
        (name, path, headers), = self.served.seen
        self.assertEqual((name, path), ('skillsmp.com', '/api/v1/skills/search?q=tax+forms+%26+%22%C3%BC%22&sortBy=recent&page=3'
                                                        '&limit=20'))
        self.assertEqual(headers, {'host': 'skillsmp.com', 'user-agent': 'Tureen', 'accept': 'application/json',
                                   'connection': 'Keep-Alive'})
        self.keys.skillsmp = TOKEN
        self.search('x' * 200)
        self.assertEqual(self.served.seen[1][2], {**headers, 'authorization': f'Bearer {TOKEN}'})
        self.assertEqual([each[1:3] for each in self.served.queries()], [('recent', '3'), ('stars', '1')])

    def test_no_words_and_too_many_ask_nothing(self):
        self.assertEqual(self.failure('skillsmp_empty', q=' \n'), 'Type the words to search for.')
        self.assertEqual(self.failure('skillsmp_long', q='x' * 201), 'SkillsMP takes 200 characters of words at most.')
        for wrong in ({'sort': 'best'}, {'page': 0}, {'page': 1001}, {'category': 'x'}, {'creator': 'x'}):
            self.refused(self.engine.search_skillsmp, {'q': 'x', **wrong}, error=InvalidParamsError)
        self.assertEqual(self.served.seen, [])


class FormTests(SearchCase):
    """Each form an answer is taken in."""

    def test_each_envelope(self):
        for wrap in (lambda found: {'success': True, 'data': {'skills': found}}, lambda found: {'skills': found},
                     lambda found: {'data': {'results': found}}, lambda found: {'results': found},
                     lambda found: {'data': {'items': found}}, lambda found: {'items': found}, lambda found: {'data': found},
                     lambda found: found):
            self.served.wrap = wrap
            with self.subTest(form=wrap(['…'])):
                made = self.search()
                self.assertEqual(made, {'page': 1, 'more': False, 'dropped': 0, 'results': [
                    {'name': 'sums', 'author': 'owner', 'description': 'What sums does.', 'stars': 7, 'updated': '2026-11-02',
                     'page': 'https://skillsmp.com/skills/sums',
                     'address': 'https://github.com/owner/several/tree/main/skills/sums'}]})
        self.served.results = []
        self.assertEqual(self.search()['results'], [])

    def test_a_form_that_is_not_known(self):
        for body in ({}, {'data': {'skills': {}}}, {'found': [result()]}, 'x', None, b'', b'<html>', b'\xff\xfe',
                     b'[' * 100000):
            self.served.reply(200, body)
            self.assertEqual(self.failure('skillsmp_form'), 'SkillsMP answered in a form Tureen does not know.')
        self.served.reply(200, {'about': 'x' * 300, 'hidden\u202e': 1})
        with self.assertLogs(skillsmp.log, 'WARNING') as logged:
            self.failure('skillsmp_form', q='lantern')
        said = logged.output[0].partition('know: ')[2]
        self.assertEqual((len(said), said[:11]), (200, '{"about": "'))

    def test_whether_there_is_more(self):
        one, full = [result()], [result(str(at)) for at in range(20)]
        for more, results, page, extra in (
                (True, one, 1, {'data': {'skills': one, 'pagination': {'hasNext': True, 'totalPages': 1}}}),
                (False, full, 1, {'data': {'skills': full, 'pagination': {'hasNext': False, 'total': 500}}}),
                (True, one, 1, {'pagination': {'hasMore': True}}), (False, full, 1, {'meta': {'has_more': False}}),
                (True, one, 1, {'hasNext': True}), (True, one, 2, {'pagination': {'totalPages': 3}}),
                (False, full, 3, {'meta': {'totalPages': 3}}), (True, one, 2, {'total': 41}), (False, full, 2, {'total': 40}),
                (True, full, 1, {'pagination': {'hasNext': 'yes', 'total': '9'}}), (True, full, 1, {}), (False, full[:19], 1, {}),
                (False, full, 1000, {}), (True, full, 1, None), (False, full[:19], 1, None)):
            self.served.reply(200, results if extra is None else {'skills': results, **extra})  # or a bare list
            with self.subTest(said=str(extra)[-60:], page=page):
                self.assertEqual(self.search(page=page)['more'], more)

    def test_a_result_s_fields(self):
        seconds = int(datetime(2026, 3, 4, 5, tzinfo=timezone.utc).timestamp())
        for given, expected in (('2026-03-04', '2026-03-04'), ('2026-03-04T05:06:07.123Z', '2026-03-04'), (seconds, '2026-03-04'),
                                (seconds * 1000, '2026-03-04'), (str(seconds), '2026-03-04'), (seconds + 0.5, '2026-03-04'),
                                ('yesterday', None), (None, None), (True, None), ([], None), (1e300, None), (-5, None)):
            self.served.results = [result(updatedAt=given)]
            self.assertEqual(self.search()['results'][0].get('updated'), expected, given)
        for given, expected in ((0, 0), (12, 12), (12.0, 12), (1.5, None), (-1, None), ('7', None), (True, None), (None, None),
                                (10 ** 30, None)):
            self.served.results = [result(stars=given)]
            self.assertEqual(self.search()['results'][0].get('stars'), expected, given)
        for given, taken in (('https://skillsmp.com/skills/a?b=c', True), ('http://skillsmp.com/x', False),
                             ('https://skillsmp.com.evil.example/', False), ('https://me@skillsmp.com/', False),
                             ('https://skillsmp.com', False), ('javascript:x', False), (f'https://skillsmp.com/{"x" * 300}', False),
                             ('https://skillsmp.com/a b', False), ('https://skillsmp.com/\u202e', False), (7, False)):
            self.served.results = [result(skillUrl=given)]
            self.assertEqual(self.search()['results'][0].get('page'), given if taken else None)
        for given, taken in (('https://github.com/owner/repo', True), ('owner/repo', True),
                             ('https://github.com/owner/repo/blob/main/x/SKILL.md', True), ('https://gitlab.com/owner/repo', False),
                             ('https://gist.github.com/owner/abc', False), ('github.com/owner/repo/tree/main/x', True), ('gitlab.com/a/b', False), ('', False),
                             (None, False), ({}, False)):
            self.served.results = [result(githubUrl=given)]
            self.assertEqual(self.search()['results'][0].get('address'), given if taken else None)

    def test_another_s_text_is_one_line_cut_and_made_visible_and_a_nameless_one_is_left_out(self):
        self.served.results = [result('n' * 150, author='a\u202eb', description='<b>one</b>\n\ttwo ' + 'd' * 400), result(''),
                               result('  '), 'text', None, {'title': 'x'}, {'name': 7}, {'name': 'bare', 'author': 7}]
        made = self.search()
        first, bare = made['results']
        self.assertEqual((len(first['name']), first['author'], len(first['description'])), (100, 'a⟨U+202E⟩b', 300))
        self.assertTrue(first['description'].startswith('<b>one</b> two ddd'))
        self.assertEqual((bare, made['dropped']), ({'name': 'bare'}, 6))
        self.served.results = [result(str(at)) for at in range(70)]
        made = self.search()
        self.assertEqual((len(made['results']), made['dropped']), (50, 20))

    def test_what_is_left_of_the_day(self):
        for headers, expected in (
                ({'X-RateLimit-Daily-Remaining': '49', 'x-ratelimit-remaining': '9', 'X-RateLimit-Daily-Limit': '50'},
                 {'remaining': 49, 'limit': 50}),
                ({'x-ratelimit-remaining-day': '3'}, {'remaining': 3}),
                ({'X-Ratelimit-Remaining': '0', 'x-ratelimit-limit': '500'}, {'remaining': 0, 'limit': 500}),
                ({'x-ratelimit-daily-remaining': 'many', 'x-ratelimit-remaining': '5'}, {'remaining': 5})):
            self.served.headers = headers
            self.assertEqual(self.search()['left'], expected)
            self.assertEqual(self.status()['left'], expected)
        self.served.reply(500, b'', x_ratelimit_remaining='4')
        self.failure('skillsmp_down')
        self.assertEqual(self.status()['left'], {'remaining': 4})
        self.assertEqual((words.left_words({'remaining': 1}), words.left_words({'remaining': 49}), words.left_words(None)),
                         ('1 search left today', '49 searches left today', ''))


class FailureTests(SearchCase):
    def test_each_status_in_words_with_skillsmp_s_own_after_them(self):
        for status, code, said in ((400, 'words', 'SkillsMP did not take these words.'),
                                   (401, 'asks', 'SkillsMP asks for a token for this.'),
                                   (403, 'asks', 'SkillsMP asks for a token for this.'),
                                   (404, 'moved', 'SkillsMP’s search has moved; this version of Tureen does not know its new '
                                                  'place.'),
                                   (500, 'down', 'SkillsMP is not answering now (code 500).'),
                                   (503, 'down', 'SkillsMP is not answering now (code 503).'),
                                   (418, 'answered', 'SkillsMP refused the search, with the code 418.')):
            for body, own_words in ((b'', None), (b'<b>no</b>', None), ({'error': {'code': 'BAD', 'message': '<b>No</b>'}},
                                                                        'BAD: <b>No</b>'),
                                    ({'code': 7, 'message': 'No\n\u202eno'}, '7: No ⟨U+202E⟩no'), ({'error': 'No.'}, 'No.'),
                                    ({'message': 'x' * 900}, 'x' * 199 + '…'), ({'error': {}, 'message': 'No'}, 'No')):
                self.served.reply(status, body)
                self.assertEqual(self.failure('skillsmp_' + code), said if own_words is None else f'{said} SkillsMP says: {own_words}')
        self.keys.skillsmp = TOKEN
        for status in (401, 403):
            self.served.reply(status, {'error': {'code': 'INVALID_API_KEY'}})
            self.assertEqual(self.failure('skillsmp_token'), 'SkillsMP refused the token. SkillsMP says: INVALID_API_KEY')

    def test_the_limit_with_when_it_ends_in_each_form(self):
        now = time.time()
        soon, later = int(now) + 600, int(now) + 3 * 86400

        def http(seconds):
            return format_datetime(datetime.fromtimestamp(seconds, timezone.utc), usegmt=True)
        for headers, end in (({'retry_after': '600', 'x_ratelimit_reset': str(later)}, soon), ({'retry_after': http(later)}, later),
                             ({'x_ratelimit_daily_reset': str(later), 'x_ratelimit_reset': str(soon)}, later),
                             ({'x_ratelimit_reset': str(later * 1000)}, later), ({'x_ratelimit_reset': '600'}, soon),
                             ({'x_ratelimit_reset': datetime.fromtimestamp(later, timezone.utc).isoformat()}, later),
                             ({}, None), ({'retry_after': 'soon'}, None), ({'x_ratelimit_reset': str(int(now) - 90)}, None),
                             ({'x_ratelimit_reset': '9' * 15}, None)):
            self.served.reply(429, b'', **headers)
            exc = self.refused(self.search)
            with self.subTest(headers=headers):
                self.assertEqual(exc.data['code'], 'skillsmp_limit')
                found = exc.data['facts']['ends']
                if end is None:
                    self.assertIsNone(found)
                    self.assertEqual(str(exc), 'SkillsMP takes no more searches for now: its limit is reached. SkillsMP does not '
                                               'say when it ends.')
                else:
                    self.assertAlmostEqual(found, end, delta=WAIT)
                    self.assertEqual(str(exc), 'SkillsMP takes no more searches for now: its limit is reached. It ends at '
                                               f'{words.moment_words(found)}.')
        self.assertEqual(words.moment_words(later), time.strftime('%Y-%m-%d %H:%M', time.localtime(later)))

    def test_what_cannot_be_reached_is_said_and_nothing_is_sent(self):
        reach = self.served.reach
        for found, code in (((), 'unreached'), (('127.0.0.1',), 'local'), (('93.184.216.34', '10.0.0.1'), 'local')):
            with patch.object(reach, 'found', found):
                self.failure('skillsmp_' + code)
        with patch.object(reach, 'trust', None):
            self.failure('skillsmp_certificate')
        with patch.object(reach, 'port', 1):
            self.failure('skillsmp_unreached')
        self.assertEqual(self.served.seen, [])

    def test_one_that_is_slow_or_long_is_ended(self):
        with patch.object(skillsmp, 'ANSWER_MOST', 1000):
            self.served.reply(200, {'skills': [], 'x': 'x' * 1000})
            self.assertEqual(self.failure('skillsmp_large'), 'SkillsMP sent more than Tureen takes for one page of results.')
            self.served.reply(400, {'message': 'x' * 1000})
            self.assertEqual(self.failure('skillsmp_words'), 'SkillsMP did not take these words.')
        self.assertEqual((skillsmp.ANSWER_MOST, skillsmp.REQUEST_SECONDS), (1024 * 1024, 30))
        self.served.hold = threading.Event()
        with patch.object(skillsmp, 'REQUEST_SECONDS', 1.0):
            self.assertEqual(self.failure('skillsmp_slow'), 'SkillsMP was too slow: skillsmp.com did not answer in time.')

    def test_the_engine_s_end_stops_a_search(self):
        self.served.hold = threading.Event()
        found: list = []

        def search():
            try:
                self.engine.search_skillsmp({'q': 'x'})
            except Exception as exc:
                found.append(exc)
        thread = threading.Thread(target=search, daemon=True)
        thread.start()
        self.assertTrue(self.served.reached.wait(WAIT))
        self.runtime.engine._stop_skillsmp()
        thread.join(WAIT)
        self.assertEqual([each.data for each in found], [{'reason': 'stopped'}])
        self.assertEqual(self.refused(self.search).data, {'reason': 'stopped'})


class InstallTests(SearchCase):
    """A result is installed as any skill of GitHub's is, and what is kept says who listed it."""

    def setUp(self):
        super().setUp()
        self.github = GitHub(self, several=several())
        self.keys.skillsmp = TOKEN  # which goes to GitHub in no header: `github_kit` holds each

    def source(self, address, name='sums', **via):
        job = self.call('fetch_skills', {'address': address, 'via': {'kind': 'skillsmp', **via}})['jobId']
        until(lambda: self.engine.get_job({'id': job})['state'] in ENDED, WAIT)
        made = self.call('preview_skill', self.engine.get_job({'id': job})['result'])
        installed = self.install(made, name, replace=True)
        self.assertEqual(installed['failed'], [])
        self.call('discard_skills', {'id': made['id']})
        return installed['installed'][0]['skill']['source']

    def test_a_result_of_each_form_of_address(self):
        page = 'https://skillsmp.com/skills/sums'
        for address in ('https://github.com/owner/several/tree/main/skills/sums',
                        'https://github.com/owner/several/blob/main/skills/sums/SKILL.md', 'https://github.com/owner/several',
                        'owner/several', 'github.com/owner/several/tree/main/skills/sums',
                        f'https://github.com/owner/several/tree/{COMMIT}/skills/sums'):
            self.served.results = [result(githubUrl=address, skillUrl=page)]
            found, = self.search()['results']
            source = self.source(found['address'], page=found['page'])
            self.assertEqual((source['kind'], source['commit'], source['path'], source['via']),
                             ('github', COMMIT, 'skills/sums', {'kind': 'skillsmp', 'page': page}))
            self.assertTrue(words.source_words(source).endswith(f'. Listed by SkillsMP: {page}'))
        skill, = [each for each in self.call('list_skills')['skills'] if each['place'] == 'library']
        self.assertEqual(skill['source'], source)
        self.assertEqual(words.kept_marks(skill), ['from github.com/owner/several', f'pinned at {COMMIT[:7]}'])

    def test_a_page_that_is_not_skillsmp_s_is_not_kept(self):
        for page in ('https://evil.example/', 'http://skillsmp.com/x', 'https://skillsmp.com/' + 'x' * 300):
            source = self.source('owner/several', page=page)
            self.assertEqual(source['via'], {'kind': 'skillsmp'})
        self.assertTrue(words.source_words(source).endswith('. Listed by SkillsMP.'))
        for wrong in ({'kind': 'other'}, {}, 'skillsmp', {'kind': 'skillsmp', 'x': 1}):
            self.refused(self.engine.fetch_skills, {'address': 'owner/several', 'via': wrong}, error=InvalidParamsError)
        self.assertEqual(self.served.seen, [])


engine_modes.over_socket(globals(), SkillCase, {})


class AccessTests(SearchCase):
    """Over the socket alone: who may search, and who may keep a token."""
    connect = SkillAccessTests.connect

    def test_a_marked_connection_only_looks_and_a_command_searches_but_keeps_no_token(self):
        marked, watched = self.connect(True, 'command')
        self.assertEqual(marked.skillsmp_status(), {'hasToken': False, 'keyring': 'available'})
        for call in (lambda: marked.search_skillsmp({'q': 'x'}), lambda: marked.set_skillsmp_token({'token': TOKEN}),
                     lambda: marked.set_skillsmp_token({'clear': True})):
            self.assertRaises(ClientNotPermittedError, call)
        self.assertEqual(self.served.seen, [])
        command, checker = self.connect(False, 'command')
        self.assertEqual(len(command.search_skillsmp({'q': 'x'})['results']), 1)
        self.assertRaises(ClientNotPermittedError, command.set_skillsmp_token, {'token': TOKEN})
        self.assertIsNone(self.keys.skillsmp)
        watched.assertClean(self)
        checker.assertClean(self)


@unittest.skipUnless(OPENSSL, 'openssl makes the certificates of this test')
class DaemonTests(DaemonCase):
    """A daemon in a process of its own."""

    def test_without_the_option_it_connects_to_nothing(self):
        served = SkillsMP(self, result())
        with patch.dict(os.environ):
            os.environ.pop(reaching.TESTS)  # it says so itself, whatever it was given
            client = self.attach(kind='window')
        with self.assertRaises(Exception) as raised:
            client.call('skillsmp/search', {'q': 'x'}, WAIT)
        self.assertEqual(str(raised.exception), 'Internal error')
        self.assertEqual(served.seen, [])

    def test_the_token_is_in_no_file_of_a_daemon_s_and_no_message_it_sends(self):
        served = SkillsMP(self, result())
        self.state(self.attach(extra=('--skillsmp', served.option)))
        received: list = []

        def tap(direction, message, *_rest):
            if direction == 'in':
                received.append(repr(message))
        connection = Connection.open(self.path, hello('test', '0.0-test', 'window'), tap=tap)
        client = EngineClient(connection)
        self.addCleanup(client.close)
        self.assertEqual(client.set_skillsmp_token({'token': TOKEN}), {'hasToken': True, 'keyring': 'available'})
        self.assertTrue(connection.call('test/keyring', {}, WAIT)['skillsmp'])
        for status, body, headers in echoes():
            served.reply(status, body, **headers)
            try:
                client.search_skillsmp({'q': 'lantern'})
            except SkillRefusedError:
                pass
        client.search_skillsmp({'q': 'lantern'})
        received.append(read_whole(client, client.export_settings()['artifactId'])[0].decode())
        client.skillsmp_status()
        self.assertEqual([made[3] for made in served.queries()], [True] * (len(echoes()) + 1))
        self.assertGreater(len(received), len(echoes()))
        for form in (TOKEN, quote(TOKEN), 'lantern'):
            self.assertNotIn(form, '\n'.join(received))
        files = [path for path in Path(self.base).rglob('*') if path.is_file()]
        self.assertTrue(any(path.name == 'tureen.db' for path in files) and any('.log' in path.name for path in files), files)
        self.assertTrue(any(b'a form Tureen does not know' in path.read_bytes() for path in files))
        for path in files:
            for text in (TOKEN.encode(), b'lantern'):
                self.assertNotIn(text, path.read_bytes(), path)
        base, = [path for path in files if path.name == 'tureen.db']
        with sqlite3.connect(f'file:{base}?mode=ro', uri=True) as db:
            for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
                try:
                    rows = db.execute(f'SELECT * FROM "{name}"').fetchall()
                except sqlite3.OperationalError:
                    continue  # a virtual table whose module is not loaded here; its rows are in tables beside it
                self.assertNotIn(TOKEN, repr(rows), name)


if __name__ == '__main__':
    unittest.main()
