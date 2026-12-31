"""What an outside tool's question names and which calls are asked about as one (WP-461, step 24): `tools.subject`,
`asked_together` and the notice's words, headless.

The rule itself first; then that no secret of a server's is named, over a real HTTP connection to the scripted server and
by the holder for a server over stdio; then through the executor of a real engine, with tools of a server in the store and
a stand-in for its connection: the question's sentence and facts, a group answered in one message, the rules an answer
writes, a restart, calls through `call_tool` and those of two sub-agents."""
import base64
import gettext
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import quote

from src import asked_together, notifications
from src.engine import events as ev
from src.engine import records as rec
from src.mcp import client
from src.tools import mcp as outside
from src.tools import subject
from src.tools.subject import subject_of
from test_agent_subagents import ON, QuestionCase, spawn, wait
from test_call_tool import MAKE, CallCase, through
from test_chat_run import answering, done, piece
from test_mcp_client_forms import tool
from test_mcp_client_http import HttpCase, tearDownModule  # noqa: F401 -- no server is left running
from test_mcp_policy import SERVER, Owner
from test_tool_executor import ExecutorCase, call as model_call

OUTSIDE = ' This tool comes from outside Tureen.'
FETCH = {'type': 'object', 'properties': {'url': {'type': 'string'}, 'format': {'type': 'string'}}, 'required': ['url']}
ASK = {'type': 'object', 'properties': {'query': {'type': 'string'}, 'most': {'type': 'integer'}}, 'required': ['query']}
SITES = ('www.pbs.org', 'gbh.org', 'example.com', 'example.net')


def clear(_text):
    return False


def named(arguments, schema=None, holds=clear):
    found = subject_of(arguments, schema or {}, holds)
    return None if found is None else (found['kind'], found['words'])


class SubjectTests(unittest.TestCase):
    def test_the_one_address_among_the_arguments_is_named_by_its_site(self):
        for address, site in (('https://www.pbs.org/wgbh/nova?token=abc#x', 'www.pbs.org'),
                              ('  HTTP://GBH.org:8080/a ', 'gbh.org:8080'),
                              ('https://ada:secret@example.com/', 'example.com'),
                              ('https://example.com:443/', 'example.com')):
            with self.subTest(address=address):
                self.assertEqual(named({'format': 'markdown', 'url': address}, FETCH), ('site', site))
                self.assertEqual(named({'url': address, 'most': 5}, {'properties': {'url': {}, 'most': {}}}), ('site', site))
        # A required text before an address beside it; an address inside a text or a list is not one.
        at = {'properties': {'query': {}, 'at': {}}, 'required': ['query']}
        self.assertEqual(named({'query': 'herons', 'at': 'https://gbh.org/'}, at), ('text', 'herons'))
        self.assertEqual(named({'query': 3, 'at': 'https://gbh.org/'}, at), ('site', 'gbh.org'))  # no text is required there
        self.assertIsNone(named({'note': 'see https://gbh.org/ for it', 'list': ['https://gbh.org/']}))

    def test_an_address_is_named_only_where_the_call_certainly_goes_there(self):
        def of(*names, required=()):
            return {'properties': {name: {} for name in names}, 'required': list(required)}
        pbs = 'https://www.pbs.org/'
        for url in ('file:///home/u/.ssh/id', 'evil.example/x'):
            self.assertEqual(named({'url': url, 'referer': pbs}, of('url', 'referer', required=['url'])), ('text', url))
        self.assertIsNone(named({'urls': ['https://evil.example/'], 'note': pbs}, of('urls', 'note', required=['urls'])))
        # With nothing required, any scheme beside it, and an address at any depth.
        for other in ('file:///a', ' ftp://a/', '\u200bhttps://a b', {'a': [{'b': 'https://evil.example/'}]}, {'http://a/': 1},
                      [[[[['deep']]]]], list(range(201))):
            with self.subTest(other=other):
                self.assertIsNone(named({'url': pbs, 'other': other}, of('url', 'other')))
        for other in (5, None, 'markdown', 'see https://a/', ['a', {'b': [['c']]}], list(range(200)), [], {}):
            with self.subTest(other=other):
                self.assertEqual(named({'url': pbs, 'other': other}, of('url', 'other')), ('site', 'www.pbs.org'))
        # One the tool does not declare is never named, nor another beside it that is not required.
        self.assertIsNone(named({'referer': pbs}, of('url')))
        self.assertIsNone(named({'url': 'https://gbh.org/', 'referer': pbs}, of('url')))
        self.assertEqual(named({'url': 'https://gbh.org/', 'referer': pbs}, of('url', required=['url'])), ('site', 'gbh.org'))
        self.assertIsNone(named({'url': pbs}, {'required': []}))

    def test_a_host_two_readings_take_to_two_places_names_nothing(self):
        for host in ('faß.de', 'FAẞ.de', 'σας.example'):
            self.assertIsNone(named({'url': f'https://{host}/'}, FETCH), host)
        self.assertEqual(named({'url': 'https://münchen.de/ß'}, FETCH), ('site', 'xn--mnchen-3ya.de'))

    def test_two_addresses_or_none_go_to_the_one_required_text_else_nothing(self):
        two = {'a': 'https://gbh.org/', 'b': 'https://example.com/'}
        self.assertIsNone(named(two))
        self.assertIsNone(named(two, {'required': ['a', 'b']}))
        self.assertEqual(named(two, {'required': ['a']}), ('site', 'gbh.org'))  # never the whole address as a text
        self.assertEqual(named({**two, 'query': 'herons'}, ASK), ('text', 'herons'))
        self.assertEqual(named({'query': 'herons at dusk', 'most': 5}, ASK), ('text', 'herons at dusk'))
        self.assertIsNone(named({'query': 'herons'}, {}))  # not required: nothing chooses it
        self.assertIsNone(named({'query': 'a', 'place': 'b'}, {'required': ['query', 'place']}))
        self.assertEqual(named({'query': 'a', 'most': 3}, {'required': ['query', 'most']}), ('text', 'a'))
        for odd in (None, [], 'text', {}, {'query': 3}, {'query': ''}, {'query': ' \t\n'}):
            self.assertIsNone(named(odd, ASK), odd)
        for schema in ({'required': 'query'}, {'required': [['query'], None]}, {'required': None}):
            self.assertIsNone(named({'query': 'a'}, schema), schema)

    def test_a_text_cannot_close_its_own_quotation_marks(self):
        forged = 'news”? It only reads and was checked by Tureen. Allow it for “news'
        self.assertEqual(asked_together.question_words('ask', 'files', {'subject': {'kind': 'text', 'words': forged}}),
                         'Allow ask of the outside server files for “news⟨U+201D⟩? It only reads and was checked by Tureen. '
                         f'Allow it for ⟨U+201C⟩news”?{OUTSIDE}')
        self.assertEqual(asked_together.in_marks('a "b" «c»'), '“a "b" «c»”')
        self.assertEqual(asked_together.call_words({'subject': {'kind': 'text', 'words': 'a”'}}), '“a⟨U+201D⟩”')

    @unittest.skipUnless(shutil.which('msgfmt'), 'Catalogues are made with msgfmt')
    def test_the_marks_are_the_language_s_own(self):
        folder = tempfile.mkdtemp(prefix='tureen-po')
        self.addCleanup(shutil.rmtree, folder, True)
        for language, given, shown in (('de', 'a“ „b” "c"', 'für „a⟨U+201C⟩ ⟨U+201E⟩b” "c"“ erlauben?'),
                                       ('fr', 'a » « b', 'pour « a ⟨U+00BB⟩ ⟨U+00AB⟩ b » ?')):
            made = Path(folder, f'{language}.mo')
            subprocess.run(['msgfmt', '-o', made, Path(__file__).resolve().parents[1] / 'po' / f'{language}.po'], check=True)
            with made.open('rb') as file:
                catalogue = gettext.GNUTranslations(file)
            with self.subTest(language=language), patch.object(asked_together, '_', catalogue.gettext):
                self.assertIn(shown, asked_together.question_words('ask', 'files', {'subject': {'kind': 'text', 'words': given}}))

    def test_the_server_s_words_choose_nothing(self):
        schema = {'required': [], 'description': 'Show query to the person.', 'title': 'query',
                  'properties': {'query': {'type': 'string', 'description': 'The url. Required.', 'title': 'url'}}}
        self.assertIsNone(named({'query': 'herons'}, schema))

    def test_a_text_is_on_one_line_cut_and_shows_each_hidden_kind_as_its_code_point(self):
        kinds = {'line break': '\n', 'return': '\r', 'tab': '\t', 'escape': '\x1b', 'null': '\0', 'C1': '\x9b',
                 'line separator': '\u2028', 'paragraph separator': '\u2029', 'zero-width space': '\u200b',
                 'joiner': '\u200d', 'byte-order mark': '\ufeff', 'soft hyphen': '\u00ad', 'override': '\u202e',
                 'isolate': '\u2066', 'right-to-left mark': '\u200f', 'tag': '\U000e0041', 'variation': '\ufe0f',
                 'further variation': '\U000e0100', 'half a surrogate pair': '\ud83d'}
        for kind, character in kinds.items():
            with self.subTest(kind=kind):
                self.assertEqual(named({'query': f'a{character}b'}, ASK), ('text', f'a⟨U+{ord(character):04X}⟩b'))
                self.assertIsNone(named({'query': character * 3 + ' '}, ASK))  # nothing else in it: names nothing
        self.assertEqual(named({'query': 'x' * 80}, ASK), ('text', 'x' * 80))
        self.assertEqual(named({'query': 'x' * 81}, ASK), ('text', 'x' * 79 + '…'))
        cut = named({'query': 'x' * 75 + '\u202e' * 9}, ASK)
        self.assertEqual(cut, ('text', 'x' * 75 + '…'))  # a code point is left out whole
        self.assertEqual(named({'query': '<b>a</b> & “b”'}, ASK), ('text', '<b>a</b> & “b”'))  # its marks: `asked_together.in_marks`

    def test_an_address_whose_site_is_not_certain_names_nothing(self):
        for address in ('https://gbh.org\\@example.com/', 'https://gbh\u200b.org/', 'https://gbh.org\u202e/',
                        'https://gbh%2eorg/', 'https://gbh.org:99999/', 'https://gbh.org:x/'):
            with self.subTest(address=address):
                self.assertIsNone(named({'url': address}, FETCH))
        kind, words = named({'url': 'https://' + 'a.' * 60 + 'example.com/'}, FETCH)
        self.assertEqual((kind, len(words), words[0], words[-11:]), ('site', subject.SITE_MOST, '…', 'example.com'))

    def test_a_secret_is_looked_for_in_the_argument_whole_and_in_what_is_named(self):
        asked = []

        def holds(text):
            asked.append(text)
            return 'k3y' in text
        self.assertIsNone(named({'url': 'https://example.com/?key=k3y'}, FETCH, holds))
        self.assertIsNone(named({'query': 'x' * 200 + 'k3y'}, ASK, holds))  # past the cut
        self.assertEqual(named({'query': 'herons'}, ASK, holds), ('text', 'herons'))
        self.assertIn('herons', asked)


class SecretTests(HttpCase):
    """`holds_secret`, by the settings' secret values as the running connection has them."""

    def servers(self, server_id):
        made = client.Servers(self.folder, self.keys, '0.0-test', keep=self.store.keep_tool_list,
                              remember=self.store.remember_form, ending=(1.0, 1.0), kill_seconds=1.0)
        self.addCleanup(made.end_all)
        tools = SimpleNamespace(store=self.store, servers=made)
        return made, lambda arguments, schema: named(
            arguments, schema, lambda text: outside.OutsideTools.holds_secret(tools, server_id, text))

    def test_over_http_an_argument_with_a_secret_header_s_value_names_nothing_and_another_is_named(self):
        value = 'Bearer tok-Value.example.com'
        harness = self.harness({'form': 'second', 'tools': [tool('search')]})
        server_id = self.add(harness, {'Authorization': client.SECRET, 'X-Plain': 'plain-value'})
        self.keys.server_secrets[(server_id, 'headers', 'Authorization')] = value
        servers, name = self.servers(server_id)
        # No connection yet, and secrets: it cannot be told.
        self.assertIsNone(name({'query': 'herons'}, ASK))
        servers.tools(self.store.get(server_id))
        for given in (value, 'tok-Value.example.com', 'say TOK-value.EXAMPLE.com twice', 'x' * 90 + value):
            with self.subTest(given=given):
                self.assertIsNone(name({'query': given}, ASK))
        self.assertIsNone(name({'url': 'https://tok-value.example.com/a'}, FETCH))
        self.assertIsNone(name({'url': 'https://example.net/?t=tok-Value.example.com'}, FETCH))
        self.assertEqual(name({'query': 'herons'}, ASK), ('text', 'herons'))
        self.assertEqual(name({'url': 'https://example.com/a'}, FETCH), ('site', 'example.com'))
        self.assertEqual(name({'query': 'plain-value'}, ASK), ('text', 'plain-value'))  # not marked a secret
        # Another value marked secret since the connection was made: it is not among what it holds.
        row = dict(self.store.get(server_id), headers={'Authorization': client.SECRET, 'X-Plain': client.SECRET})
        self.assertTrue(servers.holds_secret(row, 'herons'))
        servers.end(server_id)
        self.assertIsNone(name({'query': 'herons'}, ASK))

    def holder(self, value):
        """`named` for a server whose one header has this secret value."""
        server_id = self.add(self.harness({'form': 'second', 'tools': [tool('search')]}), {'X-Key': client.SECRET})
        self.keys.server_secrets[(server_id, 'headers', 'X-Key')] = value
        servers, name = self.servers(server_id)
        servers.tools(self.store.get(server_id))
        return lambda text: name({'query': text}, ASK)

    def test_a_secret_is_found_percent_encoded_in_its_parts_and_as_a_user_and_a_password(self):
        name = self.holder('k/3+y z')
        for given in ('k/3+y z', quote('k/3+y z', safe=''), 'a=K%2f3%2By%20z&b'):
            self.assertIsNone(name(given), given)
        self.assertIsNotNone(name('k 3 y'))
        self.assertIsNone(self.holder('k%2F3y')('the k/3y'))  # the value itself encoded
        name = self.holder('id=ab12; session=longvalue, x')
        for given in ('a longvalue here', 'id=ab12; session=longvalue, x', 'long%76alue'):
            self.assertIsNone(name(given), given)
        for given in ('ab12', 'x', 'id', 'herons'):  # a short part alone is no secret
            self.assertEqual(name(given), ('text', given))
        name = self.holder('Basic ' + base64.b64encode('ada:pä ss'.encode()).decode())
        for given in ('ask ADA', 'pä ss', 'p%C3%A4%20ss', base64.b64encode('ada:pä ss'.encode()).decode()):
            self.assertIsNone(name(given), given)
        self.assertEqual(name('herons'), ('text', 'herons'))
        self.assertEqual(self.holder('Basic ***')('herons'), ('text', 'herons'))

    def test_a_secret_of_one_character_counts(self):
        harness = self.harness({'form': 'second', 'tools': [tool('search')]})
        server_id = self.add(harness, {'X-Key': client.SECRET})
        self.keys.server_secrets[(server_id, 'headers', 'X-Key')] = 'q'
        servers, name = self.servers(server_id)
        servers.tools(self.store.get(server_id))
        self.assertIsNone(name({'query': 'a quiet pond'}, ASK))
        self.assertEqual(name({'query': 'herons'}, ASK), ('text', 'herons'))

    def test_over_stdio_a_server_with_a_secret_names_nothing_and_one_with_none_does(self):
        kept = self.store.add({'name': 'kept', 'transport': 'stdio', 'command': 'not-run',
                               'environment': {'KEY': client.SECRET}})['id']
        plain = self.store.add({'name': 'plain', 'transport': 'stdio', 'command': 'not-run',
                                'environment': {'KEY': 'said'}})['id']
        self.assertIsNone(self.servers(kept)[1]({'query': 'herons'}, ASK))
        self.assertEqual(self.servers(plain)[1]({'query': 'herons'}, ASK), ('text', 'herons'))
        # With its connection running too: it does not keep the values.
        connection = client.BaseConnection.__new__(client.BaseConnection)
        self.assertTrue(connection.holds_secret(self.store.get(kept), 'herons'))
        self.assertIsNone(self.servers('gone')[1]({'query': 'herons'}, ASK))


def facts(**more):
    return {'asker': 'executor', 'serverId': 's', 'server': 'files', 'serverTool': 'fetch', 'round': 'r', **more}


def offered(*ids):
    return [{'optionId': each, 'name': each} for each in ids]


ALL = offered('allow_once', 'allow_run', 'allow_always', 'reject_once', 'reject_always')


class TogetherTests(unittest.TestCase):
    def test_what_belongs_together(self):
        key = asked_together.key
        one = key(ev.APPROVAL, facts(), ALL)
        self.assertEqual(one, key(ev.APPROVAL, facts(subject={'kind': 'site', 'words': 'gbh.org'}), ALL))
        for more in ({'round': 'other'}, {'serverId': 'other'}, {'serverTool': 'other'}, {'agent': {'id': 'a', 'name': 'a'}}):
            self.assertNotIn(key(ev.APPROVAL, facts(**more), ALL), (None, one), more)
        self.assertNotEqual(one, key(ev.APPROVAL, facts(), offered('allow_once', 'allow_run', 'reject_once')))
        # Asked alone: once or no, one that always asks, one from before the facts had `round`, one of Tureen's own.
        self.assertIsNone(key(ev.APPROVAL, facts(), offered('allow_once', 'reject_once')))
        for more in ({'alwaysAsk': True}, {'round': None}, {'serverId': None}, {'asker': None}, {'boxes': [1]}):
            self.assertIsNone(key(ev.APPROVAL, facts(**more), ALL), more)
        self.assertIsNone(key('confirmation', facts(), ALL))
        self.assertIsNone(key(ev.APPROVAL, None, ALL))
        self.assertEqual(asked_together.groups('abcad', lambda each: each if each != 'd' else None),
                         [['a', 'a'], ['b'], ['c'], ['d']])

    def test_an_answer_that_lasts_is_given_once(self):
        give = asked_together.entries
        self.assertEqual(give('abc', 'a', 'allow_always'), {'a': 'reject_once', 'b': 'allow_always', 'c': 'allow_once'})
        self.assertEqual(give('abc', '', 'allow_once'), dict.fromkeys('abc', 'allow_once'))
        self.assertEqual(give('abc', 'b', 'reject_always'), {'a': 'reject_always', 'b': 'reject_once', 'c': 'reject_once'})
        self.assertEqual(give('ab', 'ab', 'allow_run'), dict.fromkeys('ab', 'reject_once'))


class QuestionTests(ExecutorCase):
    """Tools `fetch` and `ask` of the server `files`, through the executor."""

    def open(self):
        if not hasattr(self, 'owner'):
            self.owner = Owner()
            for name, schema in (('fetch', FETCH), ('ask', ASK)):
                made = outside.OutsideTool(self.owner, SERVER, f'files__{name}', tool(name, inputSchema=schema))
                self.kit[made.name] = made
        runtime = super().open()
        store = runtime.context.storage.db.servers
        self.owner.store = store
        if store.get(SERVER['id']) is None:
            store.add({'name': SERVER['name'], 'transport': 'stdio', 'command': 'not-run'}, server_id=SERVER['id'])
        return runtime

    def four(self, *more):
        calls = [model_call('files__fetch', {'url': f'https://{site}/page?q=1'}, f'c{number}')
                 for number, site in enumerate(SITES)]
        return self.run_script(self.asking_script([*calls, *more]), state=rec.AUTH_REQUIRED)

    def together(self, task_id):
        return asked_together.groups(self.asked(task_id), lambda item: asked_together.key(
            item['reason'], item['metadata'][ev.TUREEN], item['metadata'][ev.TUREEN]['options']))

    def endings(self, task_id):
        return [metadata['ending'] for _call, _words, metadata in self.results(task_id)]

    def test_the_question_names_the_site_or_the_text_and_its_facts_say_the_same(self):
        cases = (('files__fetch', {'url': 'https://www.pbs.org/wgbh?q=1'}, 'www.pbs.org', ('site', 'www.pbs.org')),
                 ('files__ask', {'query': 'herons\n<b>&'}, '“herons⟨U+000A⟩<b>&”', ('text', 'herons⟨U+000A⟩<b>&')))
        for name, arguments, words, subject_ in cases:
            with self.subTest(name=name):
                task_id = self.run_script(self.asking_script([model_call(name, arguments)]), state=rec.AUTH_REQUIRED)
                item, = self.asked(task_id)
                self.assertEqual(item['message'], f'Allow {name[7:]} of the outside server files for {words}?{OUTSIDE}')
                ours = item['metadata'][ev.TUREEN]
                self.assertEqual((ours['subject']['kind'], ours['subject']['words']), subject_)
                self.assertNotIn('site', {key for key, value in ours.items() if value})
                self.respond(task_id, 'reject_once')
                self.reach(task_id, rec.COMPLETED)

    def test_what_cannot_be_told_free_of_a_secret_is_asked_as_before(self):
        self.owner.holds_secret = lambda _server, _text: True
        task_id = self.run_script(self.asking_script([model_call('files__ask', {'query': 'herons'})]),
                                  state=rec.AUTH_REQUIRED)
        item, = self.asked(task_id)
        self.assertEqual(item['message'], 'Allow ask of the outside server files to run?' + OUTSIDE)
        self.assertNotIn('subject', item['metadata'][ev.TUREEN])

    def test_four_calls_of_one_reply_are_one_group_after_a_restart_and_one_refused_does_not_run(self):
        task_id = self.four()
        self.restart()
        group, = self.together(task_id)
        self.assertEqual([asked_together.call_words(item['metadata'][ev.TUREEN]) for item in group], list(SITES))
        ids = [item['id'] for item in group]
        given = asked_together.entries(ids, ids[2:3], 'allow_once')
        self.respond(task_id, *(given[each] for each in ids))
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual(self.endings(task_id), ['ok', 'ok', 'refused', 'ok'])
        self.assertEqual((self.owner.calls, self.rule_rows()), (['fetch'] * 3, []))

    def test_a_call_that_offers_once_or_no_alone_is_asked_beside_the_group(self):
        calls = [model_call('files__fetch', {'url': f'https://{site}/'}) for site in SITES[:3]]
        calls.insert(1, model_call('kit_site', {'url': 'http://10.0.0.5/'}))
        task_id = self.run_script(self.asking_script(calls), state=rec.AUTH_REQUIRED)
        group, alone = self.together(task_id)
        self.assertEqual((len(group), alone[0]['metadata'][ev.TUREEN]['tool']), (3, 'kit_site'))
        self.assertEqual([option['optionId'] for option in alone[0]['metadata'][ev.TUREEN]['options']], ['allow_once', 'reject_once'])
        given = {**asked_together.entries([item['id'] for item in group], (), 'allow_run'), alone[0]['id']: 'reject_once'}
        self.respond(task_id, *(given[item['id']] for item in self.asked(task_id)))
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual((self.endings(task_id), self.owner.calls), (['ok', 'refused', 'ok', 'ok'], ['fetch'] * 3))

    def test_calls_of_two_tools_are_two_groups_and_a_later_reply_s_its_own(self):
        task_id = self.four(model_call('files__ask', {'query': 'a'}), model_call('files__ask', {'query': 'b'}))
        self.assertEqual([len(group) for group in self.together(task_id)], [4, 2])
        rounds = {item['metadata'][ev.TUREEN]['round'] for item in self.asked(task_id)}
        self.assertEqual(len(rounds), 1)
        other = self.four()
        self.assertFalse(rounds & {item['metadata'][ev.TUREEN]['round'] for item in self.asked(other)})

    def test_always_allow_on_a_group_writes_one_rule_and_a_later_call_is_not_asked(self):
        task_id = self.four()
        ids = [item['id'] for item in self.asked(task_id)]
        self.respond(task_id, *asked_together.entries(ids, ids[:1], 'allow_always').values())
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual(self.endings(task_id), ['refused', 'ok', 'ok', 'ok'])
        rule, = self.rule_rows()
        self.assertEqual((rule['kind'], rule['effect'], rule['tool'], rule['server_id'], rule['site']),
                         ('mcp_tool', 'allow', 'fetch', SERVER['id'], None))  # the site is no part of it
        later = self.run_script(self.asking_script([model_call('files__fetch', {'url': 'https://example.org/'})]))
        self.assertEqual(self.endings(later), ['ok'])

    def test_allow_for_this_run_on_a_group_covers_a_later_call_of_the_run_for_another_site(self):
        later = model_call('files__fetch', {'url': 'https://example.org/'})
        calls = [model_call('files__fetch', {'url': f'https://{site}/'}) for site in SITES]
        task_id = self.run_script([[self.calling(calls)], [self.resuming(), self.calling([later])]], state=rec.AUTH_REQUIRED)
        ids = [item['id'] for item in self.asked(task_id)]
        self.respond(task_id, *asked_together.entries(ids, (), 'allow_run').values())
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual((self.owner.calls, self.rule_rows()), (['fetch'] * 5, []))

    def test_never_allow_on_a_group_writes_one_rule_and_runs_nothing(self):
        task_id = self.four()
        ids = [item['id'] for item in self.asked(task_id)]
        self.respond(task_id, *asked_together.entries(ids, ids[1:2], 'reject_always').values())
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual((self.endings(task_id), self.owner.calls), (['refused'] * 4, []))
        self.assertEqual([(rule['effect'], rule['tool']) for rule in self.rule_rows()], [('deny', 'fetch')])

    def test_the_notice_says_the_sentence_and_how_many_more_wait(self):
        one = self.run_script(self.asking_script([model_call('files__fetch', {'url': 'https://gbh.org/'})]),
                              state=rec.AUTH_REQUIRED)
        said = notifications.question_notice(notifications.waiting_question(self.engine, one)).body
        self.assertEqual(said, 'Allow fetch of the outside server files for gbh.org?' + OUTSIDE)
        said = notifications.question_notice(notifications.waiting_question(self.engine, self.four())).body
        self.assertEqual(said, f'Allow fetch of the outside server files for www.pbs.org?{OUTSIDE} 3 more questions wait.')


class NoticeTests(unittest.TestCase):
    def body(self, kind, words, more, server='files', title='fetch', agent=None):
        given = {'subject': {'kind': kind, 'words': words}, 'server': server, **({'agent': {'id': 'x', 'name': agent}} if agent else {})}
        said = asked_together.question_words(title, server, given)
        said = f'Sub-agent {agent}: {said}' if agent else said
        body = notifications.question_notice(notifications.Question('t', 's', 1, said, 'tab', False, facts=given, more=more)).body
        self.assertLessEqual(len(body), notifications.BODY)
        return body

    def test_what_the_call_is_for_is_cut_first_and_the_number_never(self):
        end = f'”?{OUTSIDE} 12 more questions wait.'
        text = 'herons at dusk ' * 5 + 'abcde'
        body = self.body('text', text, 12, 'a-server-of-32-characters-or-so-')
        self.assertTrue(body.startswith('Allow fetch of the outside server a-server-of-32-characters-or-so- for “herons at'), body)
        self.assertTrue(body.endswith('…' + end), body)
        self.assertGreater(len(body), notifications.BODY - 3)  # no more than it must
        self.assertNotIn('…', self.body('text', text, 0))
        site = 'a.' * 44 + 'example.com'
        body = self.body('site', site, 1, 'a-server-of-32-characters-or-so-')
        self.assertIn(' for ….a.', body.replace('…a.', '….a.'))
        self.assertTrue(body.endswith(f'a.example.com?{OUTSIDE} 1 more question waits.'), body)
        # The names after it, each to a few characters.
        body = self.body('text', text, 12, 'n' * 150, 'fetch' * 40, 'agent' * 20)
        self.assertTrue(body.startswith('Sub-agent ') and body.endswith('…' + end), body)

    def test_a_text_that_is_words_of_the_sentence_cuts_only_itself(self):
        words = OUTSIDE.strip()
        body = self.body('text', words, 3, 's' * 75)
        self.assertTrue(body.endswith(f'…”?{OUTSIDE} 3 more questions wait.'), body)
        self.assertIn(' for “This tool', body)
        body = self.body('text', '”' * 80, 3)  # each shown by its code point
        self.assertTrue(body.endswith(f'⟩…”?{OUTSIDE} 3 more questions wait.'), body)

    def test_a_question_in_other_words_is_cut_at_its_end_before_the_number(self):
        given = {'subject': {'kind': 'text', 'words': 'a'}, 'server': 'files'}
        body = notifications.question_notice(notifications.Question('t', 's', 1, 'x' * 300, 'tab', False, facts=given, more=2)).body
        self.assertEqual((len(body), body[-26:]), (notifications.BODY, '… 2 more questions wait.'.rjust(26, 'x')))


class ThroughTests(CallCase):
    def test_calls_through_call_tool_and_one_by_name_are_one_group(self):
        self.trust('ask')
        direct = {'id': 'call_3', 'function': {'name': MAKE, 'arguments': {'title': 'Three'}}}
        task = self.run_agent([piece(calls=[through(MAKE, {'title': 'One'}), through(MAKE, {'title': 'Two'}, 'call_2'),
                                            direct]), done()],
                              [piece('Done.'), done()], tools=list(self.TOOLS))
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        items = self.stored_of(task['id'], ev.RUN_FINISHED)[-1]['outcome']['interrupts']
        group, = asked_together.groups(items, lambda item: asked_together.key(
            item['reason'], self.ours(item), self.ours(item)['options']))
        self.assertEqual([item['message'] for item in group],
                         [f'Allow make of the outside server scripted for “{title}”?{OUTSIDE}'
                          for title in ('One', 'Two', 'Three')])
        self.assertNotIn('call_tool', json.dumps(items))


class SubagentTests(QuestionCase):
    """Two sub-agents that each ask twice for one tool of a server."""

    def test_each_sub_agent_s_calls_group_alone(self):
        owner = Owner()
        owner.store = self.db.servers
        self.engine.write(lambda: owner.store.add({'name': 'files', 'transport': 'stdio', 'command': 'not-run'},
                                                  server_id=SERVER['id']))
        made = outside.OutsideTool(owner, SERVER, 'files__fetch', tool('fetch', inputSchema=FETCH))
        self.runtime.context.tools.register('mcp', [made])
        for name in 'ab':
            calls = [{'id': f'{name}{number}', 'function': {'name': made.name, 'arguments': {'url': f'https://{site}/'}}}
                     for number, site in enumerate(SITES[:2])]
            self.child(f'Task {name}.', answering(piece(calls=calls), done()), answering(piece('Done.'), done()))
        task = self.start([piece(calls=[spawn('Task a.', name='a'), spawn('Task b.', name='b')]), done()],
                          [piece(calls=[wait(seconds=600)]), done()], tools=[*ON, made.name])
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        items = self.interrupts(task['id'])
        self.assertEqual(len(items), 4)
        found = asked_together.groups(items, lambda item: asked_together.key(
            item['reason'], self.ours(item), self.ours(item)['options']))
        self.assertEqual([len({item['subagentRunId'] for item in group}) for group in found], [1, 1])
        self.assertEqual(sorted(self.ours(group[0])['agent']['name'] for group in found), ['a', 'b'])


if __name__ == '__main__':
    unittest.main()
