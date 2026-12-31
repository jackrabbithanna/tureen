"""The run step 24 began with, again (WP-457): an agent copies a skill, its `SKILL.md` and two files, to an outside server
with more tools than a run is sent. The model's replies are scripted as a good run goes, and so is the server
(`mcp_server_script.py`), with made-up tools; no model is called and nothing is reached on the network.

It holds together what the step's packages hold one by one: the three texts reach the server byte for byte, with their
braces (WP-450, 455); each call says what was put in (WP-451) and what it is for, and the three are one question
(WP-461); the server's answer is read once (WP-452); the tool is found at the first search, by its name (WP-453), and the
tools sent stay the same bytes (WP-454). Then the two things such a run was not told before (WP-456): that the server has
more tools, switched off, and that it was left out.

Every server ends by itself at its script's `life`; the tests end their connections and look at the end that no process of
theirs is left."""
import json
import os
import unittest

import test_engine
from skill_kit import write_skill
from src import asked_together
from src.agent.skill_tools import LOAD, RESOURCE
from src.called import CALL
from src.engine import events as ev
from src.engine import records as rec
from src.settings_registry import default_registry, MCP_MAX_TOOLS
from src.skills import places
from src.tools import finding
from src.tools.types import SKILL_MEDIA
from test_call_tool import through
from test_chat_run import call, done, piece
from test_mcp_client_forms import tool
from test_mcp_client_stdio import LIFE, SCRIPT
from test_mcp_runs import RunsCase, tearDownModule  # noqa: F401 -- no server is left running
from test_skill_tools import loading

PAGE = 'notes-create-pages'
# The page tool requires its title alone, as its one text: so the rule of WP-461 names a call by its title.
PAGE_SCHEMA = {'type': 'object', 'required': ['title'], 'additionalProperties': False,
               'properties': {'title': {'type': 'string'}, 'text': {'type': 'string'}}}
VERBS, THINGS = ('list', 'move', 'copy', 'archive', 'update'), ('pages', 'folder', 'comment', 'view', 'team', 'label', 'form',
                                                               'chart', 'export')
TOOLS = [tool(f'notes-{verb}-{thing}', f'Can {verb} a {thing} of the workspace. ' + 'It takes what it is given. ' * 20)
         for verb in VERBS for thing in THINGS]
TOOLS.insert(30, tool(PAGE, 'Makes a page. ' + 'The text is Markdown, and is kept as it is. ' * 30, inputSchema=PAGE_SCHEMA))
# The scripted server, with one thing more: a call of the page tool gives back what it was sent, as a text and as data.
SERVER = f'''import json, sys
sys.path.insert(0, {str(SCRIPT.parent)!r})
import mcp_server_script as scripted
class Giving(scripted.Script):
    def take(self, message):
        if message.get('method') == 'tools/call' and message['params']['name'] == {PAGE!r}:
            given = message['params']['arguments']
            self.script['calls'] = {{{PAGE!r}: {{'result': {{'content': [{{'type': 'text', 'text': json.dumps(given, indent=2)}}],
                                                        'structuredContent': given}}}}}}
        return super().take(message)
scripted.Script = Giving
scripted.main(sys.argv[1])
'''
FILES = {
    'SKILL.md': ('---\nname: handing-on\ndescription: "Hands results on."\n---\n# Handing on\n\nWrite {{text#1}}, or '
                 '{{=text#1}} for the braces themselves. Marker-0 é — 鷺\n').encode(),
    'references/decisions.md': ('One answer is `{{decision#3.answers.x}}`.\r\n{{text#1.no such[path}} leads nowhere.\n'
                                'Marker-1 “ü”\n').encode(),
    'references/examples.md': '{"prompt": "{{text#1}}", "kept": "{{=text#2.title}}"}\n\nMarker-2 ☃\tend, no line break'.encode()}
TITLES = ['Handing on', 'Decisions', 'Examples']


def reply(*calls):
    """A reply of the model's with `calls`, each with an id of its own."""
    return [piece(calls=[dict(each, id=f'call_{number}') for number, each in enumerate(calls)]), done()]


class CopyTests(RunsCase):
    def server(self, **fields):
        record = os.path.join(self.folder, 'record-notes')
        script = json.dumps({'life': LIFE, 'record': record, 'tools': TOOLS})
        server_id = self.add('Notes', accept=[each['name'] for each in TOOLS], trust='ask_writes',
                             arguments=['-c', SERVER, script], **fields)
        self.recorded_at = record
        return server_id

    def skill(self):
        self.db.skills.environ = {'HOME': self.folder}
        folder = write_skill(self.db.skills.library, 'handing-on', {'name': 'handing-on', 'description': 'Hands results on.'})
        self.db.skills.say(places.LIBRARY, 'handing-on', on=True, files='0' * 64)
        for name, data in FILES.items():
            path = folder / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(data)
        return folder

    def sent_to_server(self):
        with open(self.recorded_at, encoding='utf-8') as file:
            lines = [json.loads(line) for line in file if line.strip()]
        return [line['params'] for line in lines if line.get('method') == 'tools/call']

    def names(self, *own):
        return ['kit_read', 'generate_text', *(f'Notes__{name}' for name in own or [each['name'] for each in TOOLS])]

    def told(self):
        """The lines on outside servers in the first request's system prompt."""
        first = self.calls[0]['messages'][0]
        self.assertEqual(first['role'], 'system')
        return [line for line in first['content'].split('\n') if line.startswith(('The server ', 'The MCP server '))]

    def test_a_skill_and_its_files_are_copied_whole_with_one_search_one_question_and_no_other_model(self):
        folder = self.skill()
        self.server()
        self.assertGreater(len(TOOLS), default_registry().get(MCP_MAX_TOOLS).default)
        paths = list(FILES)
        pages = [through(f'Notes__{PAGE}', {'title': title, 'text': '{{text#%d}}' % number})
                 for number, title in enumerate(TITLES, 1)]
        # One file read in each reply: two reads of one reply are stored in either order, and the handles' numbers with them
        # (CI, 2026-12-31).
        script = [reply(loading('handing-on')),
                  *(reply(call(RESOURCE, skill='handing-on', path=path)) for path in paths[1:]),
                  reply(call(finding.NAME, query=PAGE)), reply(*pages), [piece('All three are copied.'), done()]]
        task = self.go(*script, tools=self.names())
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED, self.closing(task['id']))

        # 5. The three calls are one question, since they are of one tool, in one reply and with the same answers offered.
        items = self.closing(task['id'])['outcome']['interrupts']
        group, = asked_together.groups(items, lambda item: asked_together.key(
            item['reason'], self.ours(item), self.ours(item).get('options')))
        self.assertEqual(len(group), 3)
        texts = [data.decode() for data in FILES.values()]
        for number, item in enumerate(group):
            facts = self.ours(item)
            self.assertEqual(facts['tool'], f'Notes__{PAGE}')
            self.assertEqual(facts['subject'], {'kind': 'text', 'words': TITLES[number]})
            put, = facts['putIn']
            self.assertEqual((put['handle'], put['characters'], put['count']), (f'text#{number + 1}', len(texts[number]), 1))
        self.assertEqual(self.sent_to_server(), [])
        ids = [item['id'] for item in group]
        answers = [ev.resume_entry(each, payload={'optionId': option})
                   for each, option in asked_together.entries(ids, (), asked_together.ALLOW_ONCE).items()]
        self.engine.send(test_engine.answer(task['id'], answers, int(self.task(task['id'])['generation'])))
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)

        # 1. Byte for byte what is on the disk: the braces in a file are neither read nor changed.
        got = {params['arguments']['title']: params for params in self.sent_to_server()}
        self.assertEqual((len(self.sent_to_server()), sorted(got)), (3, sorted(TITLES)))
        for title, (path, data) in zip(TITLES, FILES.items()):
            with self.subTest(path=path):
                self.assertEqual(got[title]['name'], PAGE)
                self.assertEqual(got[title]['arguments']['text'].encode(), (folder / path).read_bytes())
                self.assertEqual((folder / path).read_bytes(), data)
        for number in range(1, 4):
            self.assertEqual(self.db.artifacts.find(task['contextId'], f'text#{number}')['media_type'], SKILL_MEDIA)

        # 2 and 3. The calls made, whole: one search, and none that asks a model, though the run has one that does.
        made = [event['toolCallName'] for event in self.stored_of(task['id'], ev.TOOL_CALL_START)]
        self.assertEqual(made, [LOAD, RESOURCE, RESOURCE, finding.NAME, CALL, CALL, CALL])
        self.assertIn('generate_text', self.offered())
        self.assertEqual((len(self.calls), self.script), (len(script), []))
        results = self.stored_of(task['id'], ev.TOOL_CALL_RESULT)
        self.assertEqual([self.ours(event)['ending'] for event in results], [ev.ENDED_OK] * 7)
        found = self.ours(results[3])['structured']['tools']
        self.assertEqual((found[0]['name'], found[0]['inputSchema']), (f'Notes__{PAGE}', PAGE_SCHEMA))

        # 4. The tools sent, before and after the search and the question.
        self.assertEqual(len({json.dumps(request['tools']) for request in self.calls}), 1)
        self.assertEqual(self.offered()[-2:], [finding.NAME, CALL])
        self.assertFalse([name for name in self.offered() if name.startswith('Notes__')])

        # 6. What the model reads of each answer has the page once, and says what was put in.
        read = [message['content'] for message in self.calls[-1]['messages'] if message['role'] == 'tool'][-3:]
        for number, words in enumerate(read):
            with self.subTest(result=number):
                self.assertEqual(words, results[4 + number]['content'])
                self.assertEqual((words.count(f'Marker-{number}'), words.count(TITLES[number] + '"')), (1, 1))
                self.assertIn(f'text#{number + 1} ({len(texts[number])} characters) was put in for '
                              f'{{{{text#{number + 1}}}}}.', words)
        # Every tool of the server is on, and it started: nothing is said of it.
        self.assertEqual(self.told(), [])

    def test_with_four_tools_on_the_first_request_says_that_there_are_more_switched_off(self):
        self.server()
        on = [each['name'] for each in TOOLS if each['name'] != PAGE][:4]
        task = self.go([piece('Notes has more tools, switched off.'), done()], tools=self.names(*on))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.told(), [f'The server Notes has {len(TOOLS) - 4} more tools that are switched off. If the task needs '
                                       'one, say so: the user can switch it on in the Tools panel.'])
        self.assertNotIn(PAGE, json.dumps([self.calls[0]['messages'], self.calls[0]['tools']]))

    def test_with_the_server_left_out_the_first_request_says_so(self):
        self.holder.down.add(self.server())
        task = self.go([piece('Notes did not start.'), done()], tools=self.names())
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.told(), [f'The MCP server Notes did not start, so its {len(TOOLS)} tools are not available in this '
                                       'run. Say so in your answer if the task needed them.'])
        self.assertNotIn('Notes__', json.dumps([self.calls[0]['messages'], self.calls[0]['tools']]))


if __name__ == '__main__':
    unittest.main()
