"""An outside MCP server's prompts, as Tureen's client asks for them (step 17, WP-368), against the scripted server
(`mcp_server_script.py`) in both forms of the protocol, over stdio and over HTTP: the list read page by page, cut, an entry
left out, read again; one got with its arguments, too large, too slow and stopped; what an argument may be, asked of a server
that declared so alone; and a server that declared nothing, or whose switch is off, never asked. How a list is kept is
`test_mcp_client_resources`'."""
import base64
import threading
import unittest
from unittest.mock import patch

from engine_kind import until
from src.mcp import client
from test_mcp_client_resources import FORMS, HttpServers, StdioServers, resource
from test_mcp_client_resources import tearDownModule  # noqa: F401 - the processes the cases started are looked for
from test_mcp_client_stdio import WAIT

ASKS = ('prompts/list', 'prompts/get', 'completion/complete')


def prompt(name: str, *arguments, **more) -> dict:
    return dict({'name': name}, **({'arguments': [dict(each) for each in arguments]} if arguments else {}), **more)


def said(text: str, role: str = 'user') -> dict:
    return {'role': role, 'content': {'type': 'text', 'text': text}}


def many(count: int) -> list:
    return [prompt(f'prompt-{number}') for number in range(count)]


def names(listed: client.Listed) -> list:
    return [entry['name'] for entry in listed.entries]


class Prompted:
    """The tests, once for each transport, with `server`, `asked`, `lines`, `checked` and `logged` of the resources' cases."""

    def asks(self) -> list:
        return [method for method in self.asked() if method in ASKS]

    def test_a_list_is_read_page_by_page_and_kept_while_fresh(self):
        for form in FORMS:
            with self.subTest(form=form):
                made = self.server(form, prompts=many(5), offered=2)
                listed = made.prompts(WAIT)
                self.assertEqual((names(listed), listed.cut), ([f'prompt-{number}' for number in range(5)], False))
                self.assertIs(made.prompts(WAIT), listed)
                self.assertEqual(self.asks(), ['prompts/list'] * 3)
                self.checked()

    def test_a_list_past_a_most_is_cut_and_says_so(self):
        made = self.server('second', prompts=many(9))
        made._prompts.most = 8
        listed = made.prompts(WAIT)
        self.assertEqual((len(listed.entries), listed.cut), (8, True))
        self.assertIn('the answer to prompts/list was cut at 8 entries', self.logged(made))
        with patch.object(client, 'OFFERED_BYTES', 60):
            listed = self.server('first', prompts=many(9)).prompts(WAIT)
        self.assertEqual((len(listed.entries), listed.cut), (3, True))
        self.assertEqual((client.PROMPTS_MOST, client.PROMPT_NAME_MOST, client.PROMPT_BYTES), (500, 200, 256 * 1024))

    def test_an_entry_that_cannot_be_read_is_left_out_and_noted(self):
        made = self.server('first', prompts=[
            'text', {'title': 'No name'}, prompt('x' * 201), prompt('odd', arguments='who'), prompt('nameless', {'title': 'A'}),
            prompt('a'), prompt('a', title='Again'), prompt('x' * 200)])
        self.assertEqual(names(made.prompts(WAIT)), ['a', 'x' * 200])
        logged = self.logged(made)
        for why in ('it is no object', 'it has no name', 'its name is longer than 200 characters',
                    'its arguments are no list', 'an argument of it has no name', 'its name was given before'):
            self.assertIn(f'an entry of prompts/list was left out: {why}', logged)

    def test_a_list_is_read_again_once_it_is_stale_or_the_server_says_so(self):
        made = self.server('second', prompts=[many(1), many(2)], ttl=0)
        self.assertEqual([len(made.prompts(WAIT).entries) for _read in range(3)], [1, 2, 2])
        notice = {key.replace('resources', 'prompts'): value for key, value in self.NOTICE.items()}
        made = self.server('first', prompts=[many(1), many(2)], **notice)
        self.assertEqual(len(made.prompts(WAIT).entries), 1)
        until(lambda: self.asks().count('prompts/list') == 2, WAIT, 'The list was not read again')
        self.assertEqual(len(made.prompts(WAIT).entries), 2)

    def test_one_is_got_with_its_arguments(self):
        for form in FORMS:
            with self.subTest(form=form):
                made = self.server(form, prompts=[], gets={'greet': [said('Say hello to {who}.'), said('Hello.', 'assistant')],
                                                           'odd': [{'role': 'system', 'content': {}}],
                                                           'none': {'result': {}}})
                self.assertEqual(made.get_prompt('greet', {'who': 'Ann'}, WAIT),
                                 [said('Say hello to Ann.'), said('Hello.', 'assistant')])
                made.get_prompt('greet', {}, WAIT)
                given = [line['params'].get('arguments') for line in self.lines() if line.get('method') == 'prompts/get']
                self.assertEqual(given, [{'who': 'Ann'}, None])
                for name in ('odd', 'none'):
                    with self.assertRaises(client.ClientError):
                        made.get_prompt(name, {}, WAIT)
                with self.assertRaisesRegex(client.RemoteError, 'No such prompt: other'):
                    made.get_prompt('other', {}, WAIT)
                self.checked()

    def test_one_with_too_much_text_is_refused_and_an_image_is_not_counted(self):
        image = {'role': 'user', 'content': {'type': 'image', 'mimeType': 'image/png',
                                             'data': base64.b64encode(b'x' * 300).decode()}}
        held = {'role': 'user', 'content': {'type': 'resource', 'resource': {'uri': 'doc://a', 'text': 'é' * 40}}}
        with patch.object(client, 'PROMPT_BYTES', 100):
            made = self.server('first', prompts=[], gets={'whole': [said('x' * 13), held, image],
                                                          'large': [said('x' * 14), held, image]})
            self.assertEqual(len(made.get_prompt('whole', {}, WAIT)), 3)
            with self.assertRaisesRegex(client.ClientError, 'The prompt large of the server .* gives more than 0 KiB of text'):
                made.get_prompt('large', {}, WAIT)

    def test_one_too_slow_ends_in_time_and_one_stopped_at_once(self):
        for form in FORMS:
            with self.subTest(form=form):
                made = self.server(form, prompts=[], gets={'slow': {'hang': True}})
                with self.assertRaises(client.RequestTimedOut):
                    made.get_prompt('slow', {}, 1.0)
                stop = threading.Event()
                threading.Timer(0.5, stop.set).start()
                with self.assertRaises(client.RequestCancelled):
                    made.get_prompt('slow', {}, WAIT, stop=stop)

    def test_what_an_argument_may_be_is_asked_of_a_server_that_declared_so(self):
        for form in FORMS:
            with self.subTest(form=form):
                made = self.server(form, prompts=[], suggests={'who': [f'Ann {number}' for number in range(30)] + ['Bob', 7],
                                                               'slow': {'hang': True}, 'odd': {'result': {}}})
                self.assertEqual(made.complete('greet', 'who', 'Ann', WAIT), [f'Ann {number}' for number in range(20)])
                self.assertEqual(made.complete('greet', 'odd', '', WAIT), [])
                with self.assertRaises(client.RequestTimedOut):
                    made.complete('greet', 'slow', '', 1.0)
                first = next(line['params'] for line in self.lines() if line.get('method') == 'completion/complete')
                self.assertEqual((first['ref'], first['argument']), ({'type': 'ref/prompt', 'name': 'greet'},
                                                                     {'name': 'who', 'value': 'Ann'}))
                self.checked()
                self.assertEqual(self.server(form, prompts=[]).complete('greet', 'who', 'Ann', WAIT), [])
                self.assertEqual(self.asks().count('completion/complete'), 0)
        self.assertEqual(client.COMPLETE_SECONDS, 5.0)

    def test_a_server_that_declared_none_or_whose_switch_is_off_is_never_asked(self):
        for form in FORMS:
            for on, script, words in ((True, {'resources': [resource('doc://a')]}, 'offers no prompts.'),
                                      (False, {'prompts': many(1), 'suggests': {}}, 'Resources and Prompts of the server')):
                with self.subTest(form=form, on=on):
                    made = self.server(form, on=on, **script)
                    for ask in (made.prompts, lambda: made.get_prompt('prompt-0', {})):
                        with self.assertRaisesRegex(client.NotOffered, words):
                            ask()
                    self.assertEqual(made.complete('prompt-0', 'who', ''), [])
                    self.assertEqual(self.asks(), [])


class StdioPromptTests(Prompted, StdioServers):
    pass


class HttpPromptTests(Prompted, HttpServers):
    pass


if __name__ == '__main__':
    unittest.main()
