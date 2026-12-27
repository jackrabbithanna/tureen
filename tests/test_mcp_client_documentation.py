"""The outside MCP servers' page for users (`documentation/mcp-client.md`, WP-162), read back against Tureen.

The page's example server is added as the page says, through the calls the MCP Servers page makes in a daemon of the
tests' own (`daemon_child.py --app`, its keys in memory): its file read as **Import Servers** reads it
(`mcp_import.read`), **Test** (`servers/test`, a job) with the scripted server (`mcp_server_script.py`) in place of
the page's program, **Save** (`servers/add`, then `servers/accept` with the test's job). Its tool is then listed under
the name the page gives, and the page's typed call, run as `tureen tools call` in this process with no terminal,
prints what the page shows and reaches the server with the page's arguments, unasked though the server is at "Ask
Every Time" and the tool is not marked read-only. The page's server over HTTP is imported as the page says (off, its
token offered as secret) and exported as the page shows. Nothing is reached on the network: the server over HTTP is
never started, and the scripted server ends by itself at its script's `life`."""
import io
import json
import os
import re
import shlex
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from src import mcp_import
from src.cli import statuses
from src.mcp import client, oauth, oauth_listener, sign_in
from test_cli_commands import ROOT, WAIT, Case, setUpModule, tearDownModule  # noqa: F401
from test_mcp_client_stdio import SCRIPT

PAGE = ROOT / 'documentation' / 'mcp-client.md'
# A fenced block: its language, a word after it, and its text.
BLOCK = re.compile(r'^```(\w+)(?: (\w+))?\n(.*?)^```$', re.M | re.S)
LIFE = 60.0


def blocks(language: str, role=None) -> list:
    """The text of each fenced block of the page in `language`, with `role` after it or none."""
    return [text for found, said, text in BLOCK.findall(PAGE.read_text(encoding='utf-8'))
            if found == language and (said or None) == role]


def imported(role: str) -> list:
    """The servers of the page's file marked `role`, as Import Servers reads them: each `mcp_import.Entry`."""
    texts = blocks('json', role)
    assert len(texts) == 1, f'the page has {len(texts)} files marked {role}'
    entries, unread = mcp_import.read(texts[0].encode('utf-8'))
    assert not unread, unread
    return entries


class PageTests(Case):
    """The page's example server, added as the page says, and its example call read back."""

    def job(self, params) -> dict:
        """A test of a server (`servers/test`), once it has ended."""
        client = self.client()
        job_id = client.test_server(params)['jobId']
        end = time.monotonic() + WAIT
        while True:
            job = client.get_job({'id': job_id})
            if job['state'] not in ('queued', 'working'):
                return job
            self.assertLess(time.monotonic(), end, 'The test did not end')
            time.sleep(0.1)

    def tureen(self, *argv, out=None):
        """`tureen ARGV` in this process, its standard input empty: no terminal to ask on."""
        with patch.object(sys, 'stdin', io.TextIOWrapper(io.BytesIO(b''), encoding='utf-8')):
            return super().tureen(*argv, out=out)

    def test_the_example_server_is_added_tested_and_saved_and_its_call_prints_what_the_page_shows(self):
        entry, = imported('example')
        self.assertEqual((entry.name, entry.fields['transport']), (entry.source, 'stdio'))
        calls = [shlex.split(text) for text in blocks('sh') if text.startswith('tureen tools call')]
        self.assertEqual(len(calls), 1)
        argv = calls[0][1:]
        self.assertEqual(argv[:2], ['tools', 'call'])
        name = argv[2]
        server, tool = name.split('__')
        self.assertEqual(server, entry.name)
        given = json.loads(argv[argv.index('--args') + 1])
        shown, = blocks('text', 'output')

        # The scripted server in place of the page's program, offering the page's tool, not marked read-only, and
        # answering its call with the page's text.
        record = os.path.join(self.base, 'record')
        said = shown.splitlines()[0]
        script = {'life': LIFE, 'record': record,
                  'tools': [{'name': tool, 'description': 'Gives back the text it is sent.',
                             'inputSchema': {'type': 'object', 'properties': {'text': {'type': 'string'}},
                                             'required': ['text']}}],
                  'calls': {tool: {'result': {'content': [{'type': 'text', 'text': said}]}}}}
        fields = dict(entry.fields, name=entry.name, command=sys.executable,
                      arguments=[str(SCRIPT), json.dumps(script)], isEnabled=True)

        # Test: its one tool found. Save: kept as it was tested, at "Ask Every Time", its tool accepted.
        job = self.job(fields)
        self.assertEqual(job['state'], 'completed', job)
        self.assertEqual([item['name'] for item in job['result']['tools']], [tool])
        client = self.client()
        added = client.add_server(fields)
        self.assertEqual(added['trust'], 'ask')
        self.assertEqual(client.accept_server_tools({'id': added['id'], 'jobId': job['id']}), {'accepted': 1})

        status, out, err = self.tureen('tools', 'list', '--json')
        self.assertEqual(status, statuses.OK, err)
        listed = {item['name']: item for item in json.loads(out)['tools']}
        self.assertIn(name, listed)
        self.assertEqual(listed[name]['outside']['server'], entry.name)

        # The page's call, typed: not asked about, with no terminal to ask on, and printed as the page shows.
        status, out, err = self.tureen(*argv)
        self.assertEqual(status, statuses.OK, err)
        self.assertEqual(out, shown)
        sent = [json.loads(line) for line in Path(record).read_text(encoding='utf-8').splitlines() if line.strip()]
        called = [line['params'] for line in sent if line.get('method') == 'tools/call']
        self.assertEqual([(item['name'], item['arguments']) for item in called], [(tool, given)])

    def test_the_server_over_http_is_imported_off_its_token_secret_and_exported_as_the_page_shows(self):
        entry, = imported('web')
        self.assertEqual(entry.fields['transport'], 'http')
        self.assertEqual(entry.secrets, [('headers', 'Authorization')])
        client = self.client()
        added = client.add_server(mcp_import.params(entry, entry.name, entry.secrets, 'servers.json'))
        self.assertFalse(added['isEnabled'])
        self.assertEqual(added['headers'], {'Authorization': {'secret': True}})
        exported, = blocks('json', 'exported')
        self.assertEqual(json.loads(mcp_import.export(client.list_servers()['servers'])), json.loads(exported))


class SignInTests(unittest.TestCase):
    """What the page says of signing in, held to the source: the ports and addresses of the way back, how long it waits,
    how long the finding takes, and the words a run fails with."""

    def test_the_figures_addresses_and_words_are_the_sources(self):
        text = PAGE.read_text(encoding='utf-8')
        part = text[text.index('\n## Signing in to a server\n'):text.index('\n## New and changed tools\n')]
        self.assertEqual(re.findall(r'`(http://127\.0\.0\.1:\d+/\S+)`', part),
                         [oauth_listener.way_back(port) for port in oauth.PORTS])
        self.assertIn(' or '.join(', '.join(map(str, oauth.PORTS)).rsplit(', ', 1)), part)
        self.assertIn(f'waits {sign_in.WAIT_SECONDS / 60:g} minutes', part)
        self.assertIn(f'up to {sign_in.FIND_SECONDS:g} seconds', part)
        self.assertIn(f'**{client.asks_you("example")}**', part)


if __name__ == '__main__':
    unittest.main()
