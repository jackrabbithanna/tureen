"""The prompts of outside MCP servers where a message is written (step 17, WP-368), without the window: the engine's three
calls, `servers/prompts`, `servers/getPrompt` and `servers/completePrompt` (`engine.servers`), and what a prompt puts into a
message (`tools.prompts`). Against the scripted server, with no model. The list and the form are
`test_server_prompts_window`'s."""
import base64
import json
import threading
import unittest

import pdf_kit
import test_mcp_servers
import test_mcp_sign_in_calls
import test_read_resource
from engine_kind import WAIT, until
from src.engine import own
from src.engine.artifacts import read_whole
from src.engine.errors import ClientNotPermittedError, ServerNotFoundError, ServerReadError
from src.mcp import addresses
from src.tools.prompts import taken
from test_mcp_client_prompts import prompt, said
from test_mcp_tools import PNG

REVIEW = prompt('review', {'name': 'what', 'description': 'Of what', 'required': True}, {'name': 'tone'},
                title='Review', description='d' * 300)
PROMPTS = [REVIEW, prompt('plain'), prompt('slow'), prompt('refused')]
ASKS = ('prompts/list', 'prompts/get', 'completion/complete')


def content(role='user', **fields) -> dict:
    return {'role': role, 'content': fields}


PICTURE = content(type='image', mimeType='image/png', data=base64.b64encode(PNG).decode('ascii'))
PAGE = content(type='resource', resource={'uri': 'https://you:hunter22@example.org/page', 'mimeType': 'text/plain',
                                          'text': 'The page.'})
FILE = content(type='resource', resource={'uri': 'doc://file', 'mimeType': 'application/pdf',
                                          'blob': base64.b64encode(pdf_kit.TWO_PAGES).decode('ascii')})
SOUND = content(type='audio', mimeType='audio/wav', data='UklGRg==')
LINK = content(type='resource_link', uri='https://you:hunter22@example.org/page', name='A page')


def tearDownModule():
    test_read_resource.tearDownModule()


class PromptCase(test_read_resource.RunCase):
    def offers(self, *messages, name='scripted', prompts=PROMPTS, **more) -> str:
        """A server that offers `PROMPTS`, `plain` of them made of `messages`; its id."""
        gets = {'review': [said('Review {what}, {tone}.')], 'plain': list(messages), 'slow': {'hang': True},
                'refused': {'error': {'code': -32602, 'message': 'Not that one.'}}}
        return self.offering(**dict({'name': name, 'prompts': prompts, 'gets': gets,
                                     'suggests': {'what': ['the code', 'the text']}, 'trust': 'ask'}, **more))

    def ask(self, name, /, **params) -> dict:
        method = {value: key for key, value in own.CALLS.items()}[name]
        made = getattr(self.engine, name)(params)
        own.result(method, made)
        return made

    def got(self, server_id, name='plain', **params) -> dict:
        return self.ask('get_server_prompt', id=server_id, name=name, **params)

    def asked(self) -> list:
        with open(self.recorded_at, encoding='utf-8') as file:
            lines = [json.loads(line) for line in file if line.strip()]
        return [line for line in lines if line.get('method') in ASKS]

    def refusal(self, *args, **params) -> tuple:
        with self.assertRaises(ServerReadError) as raised:
            self.got(*args, **params)
        return raised.exception.data['code'], str(raised.exception)


class CallTests(PromptCase):
    def test_the_prompts_of_every_server_whose_switch_is_on(self):
        self.assertEqual(self.ask('list_server_prompts'), {'prompts': [], 'cut': False})
        birds = self.offers(name='birds')
        trees = self.offers(name='trees', prompts=[prompt('oak')])
        self.offers(name='closed', on=False)
        self.add('plain-server', resources=True)  # offers none, and is passed over
        found = self.ask('list_server_prompts')
        self.assertEqual([(each['serverId'], each['serverName'], each['name']) for each in found['prompts']],
                         [*((birds, 'birds', each['name']) for each in PROMPTS), (trees, 'trees', 'oak')])
        self.assertEqual(found['prompts'][0], {
            'serverId': birds, 'serverName': 'birds', 'name': 'review', 'title': 'Review', 'description': 'd' * 199 + '…',
            'arguments': [{'name': 'what', 'description': 'Of what', 'isRequired': True},
                          {'name': 'tone', 'description': '', 'isRequired': False}]})
        self.assertEqual([each['name'] for each in self.ask('list_server_prompts', id=trees)['prompts']], ['oak'])

    def test_one_is_got_with_its_arguments_and_starts_and_asks_nothing(self):
        server_id = self.offers()
        self.assertEqual(self.got(server_id, 'review', arguments={'what': 'the code', 'tone': 'kindly'}),
                         {'text': 'Review the code, kindly.', 'attachments': [], 'leftOut': []})
        self.assertEqual([line['method'] for line in self.asked()], ['prompts/list', 'prompts/get'])
        self.assertEqual((self.engine.list_tasks({})['tasks'], self.calls), ([], []))

    def test_why_one_was_not_taken_is_said(self):
        server_id = self.offers(said('a\u202eb'))
        self.assertEqual(self.refusal(server_id, 'refused'), ('refused', 'Not that one.'))
        self.assertEqual(self.refusal(server_id, 'other'), ('notListed', 'The server scripted offers no prompt other.'))
        self.assertEqual(self.refusal(server_id), (
            'failed', 'The prompt plain of the server scripted holds a hidden character, U+202E; it was not taken.'))
        asked = len(self.asked())
        self.engine.update_server({'id': server_id, 'resources': False})
        self.assertEqual(self.refusal(server_id),
                         ('off', 'The switch Resources and Prompts of the server scripted is off.'))
        self.assertEqual(self.ask('complete_server_prompt', id=server_id, name='review', argument='what', value=''),
                         {'values': []})
        self.assertEqual(len(self.asked()), asked)

    def test_what_an_argument_may_be(self):
        server_id = self.offers()

        def values(**params):
            return self.ask('complete_server_prompt', **dict({'id': server_id, 'name': 'review', 'argument': 'what',
                                                              'value': 'the c'}, **params))['values']
        self.assertEqual(values(), ['the code'])
        self.assertEqual((values(argument='other'), values(name='other'), values(id='nowhere')), ([], [], []))
        self.assertEqual(sum(line['method'] == 'completion/complete' for line in self.asked()), 1)

    def test_a_slow_one_is_given_up_at_the_server_too(self):
        server_id = self.offers()
        ended: list = []

        def get():
            try:
                self.got(server_id, 'slow', searchId='s')
            except ServerReadError as error:
                ended.append(error.data['code'])
        waiting = threading.Thread(target=get, daemon=True)
        waiting.start()
        until(lambda: any(line['method'] == 'prompts/get' for line in self.asked()), WAIT, 'It was not asked for')
        self.engine.cancel_search({'searchId': 's'})
        waiting.join(WAIT)
        self.assertEqual(ended, ['stopped'])


class AccessTests(test_mcp_servers.ServerCase):
    connect = test_mcp_servers.ServerAccessTests.connect

    def test_only_a_window_nobody_marked_may_call_them(self):
        one = {'id': 'x', 'name': 'plain'}
        for marked, kind in ((False, 'command'), (True, 'command'), (True, 'window')):
            with self.subTest(marked=marked, kind=kind):
                asked, checker = self.connect(marked, kind)
                for call in (lambda: asked.list_server_prompts({}), lambda: asked.get_server_prompt(one),
                             lambda: asked.complete_server_prompt(dict(one, argument='who', value=''))):
                    with self.assertRaises(ClientNotPermittedError):
                        call()
                checker.assertClean(self)
        window, checker = self.connect(False, 'window')
        self.assertEqual(window.list_server_prompts({}), {'prompts': [], 'cut': False})
        with self.assertRaises(ServerNotFoundError):
            window.get_server_prompt(one)
        checker.assertClean(self)


class TakenTests(PromptCase):
    def test_an_image_a_text_and_a_file_are_attached_where_the_field_takes_them(self):
        server_id = self.offers(said('Look.'), PICTURE, PAGE, FILE, SOUND, said('Well?'))
        found = self.got(server_id, attach=True)
        self.assertEqual((found['text'], found['leftOut']), ('Look.\n\nWell?', ['audio']))
        self.assertEqual([(each['kind'], each['name'], each['address']) for each in found['attachments']],
                         [('image', 'an image', ''), ('text', self.shown(), self.shown()),
                          ('pdf', 'doc://file', 'doc://file')])
        self.assertEqual([read_whole(self.engine, each['artifactId'])[0] for each in found['attachments']],
                         [PNG, b'The page.', pdf_kit.TWO_PAGES])
        self.assertNotIn('hunter22', json.dumps(found))
        self.assertEqual(self.got(server_id), {'text': 'Look.\n\nWell?', 'attachments': [],
                                               'leftOut': ['audio', 'an image', self.shown(), 'doc://file']})

    def shown(self) -> str:
        return addresses.split(PAGE['content']['resource']['uri']).shown

    def test_no_more_are_attached_than_a_message_takes(self):
        server_id = self.offers(*[PICTURE] * 9)
        found = self.got(server_id, attach=True)
        self.assertEqual((len(found['attachments']), found['leftOut']), (8, ['an image']))

    def test_the_text_of_its_messages(self):
        for name, messages, text in (
                ('one', [said('Say hello.\n')], 'Say hello.\n'),
                ('several', [said('One.'), said('Two.'), said('Three.', 'assistant'), said('Four.', 'assistant'), said('Five.')],
                 'One.\n\nTwo.\n\nAssistant:\nThree.\n\nFour.\n\nFive.'),
                ('a link', [said('See:'), LINK],
                 f'See:\n\nResource "A page" of the server birds: {self.shown()}'),
                ('nothing', [said(' '), said('Words.')], 'Words.'),
                ('a terminal', [said('a\x1b[31mb\r\nc\td')], 'a\ufffd[31mb\nc\td')):
            with self.subTest(name):
                self.assertEqual(taken(messages, 'p', 'birds'), (text, [], []))


class SignedOutTests(test_mcp_sign_in_calls.CallCase):
    def test_a_server_signed_out_says_so_and_no_sign_in_is_begun(self):
        self.engine.update_server({'id': self.id, 'resources': True})
        for asked in (lambda: self.engine.list_server_prompts({'id': self.id}),
                      lambda: self.engine.get_server_prompt({'id': self.id, 'name': 'plain'})):
            with self.assertRaises(ServerReadError) as raised:
                asked()
            self.assertEqual(raised.exception.data, {'id': self.id, 'code': 'signIn'})
            self.assertIn('The server tracker asks you to sign in.', str(raised.exception))
        self.assertEqual((self.signing.seen, self.signs()['waiting']), ([], False))


if __name__ == '__main__':
    unittest.main()
