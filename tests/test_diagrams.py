"""Diagrams drawn by the daemon (WP-395): the errors and Tureen's hints, the bounds of the process that draws, what a
diagram's text cannot change, no JavaScriptCore, the call over a socket and in process, and Mermaid's file. What Mermaid
draws, byte for byte, is `test_diagram_set`'s. The cases of a helper that hangs, dies or answers nonsense are played by a
scripted one; the others need JavaScriptCore and are not skipped without it.

Every helper ends with its input, by its renderer, or by its own bound; each is looked for by its own id."""
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

import test_client
from engine_kind import until
from src.diagrams import hints, renderer as renderer_module, settings
from src.diagrams.renderer import HELPER, Renderer
from src.engine import own
from src.engine.errors import InvalidParamsError

WAIT = 20.0
FLOW = 'flowchart TD\n  A[One] --> B[Two]'
# It does what the source says, and answers as the real one does; it ends with its input, and hangs for a bounded time.
SCRIPTED = r'''
import json, sys, time
print('{"ready": true}', flush=True)
for line in sys.stdin:
    word = json.loads(line)['source']
    if word == 'hang':
        time.sleep(30)
    if word == 'die':
        sys.exit(3)
    if word == 'nonsense':
        print('not JSON', flush=True)
        continue
    if word == 'other':
        print('["a list"]', flush=True)
        continue
    if word.startswith('grow'):
        held = b'x' * (48 << 20)
    if word == 'grow and hang':
        time.sleep(30)
    print(json.dumps({'type': 'made', 'width': 1, 'height': 2, 'svg': '<svg>' + word + '</svg>'}), flush=True)
'''
# Mermaid's file in its place, for a real helper that need not load it: a drawing that never returns.
ENDLESS = 'var mermaid = {render() { for (;;) {} }};'


def gone(pid):
    return not os.path.exists(f'/proc/{pid}')


class Case(unittest.TestCase):
    def renderer(self, *args, **options):
        made = Renderer(*args, **options)
        self.addCleanup(made.close)
        return made

    def scripted(self, **options):
        return self.renderer([sys.executable, '-c', SCRIPTED], **options)

    def assertReason(self, result, reason):
        self.assertEqual(result.get('error', {}).get('reason'), reason, result)
        self.assertTrue(result['error']['message'])


class DrawingTests(Case):
    @classmethod
    def setUpClass(cls):
        cls.shared = Renderer()
        cls.addClassCleanup(cls.shared.close)

    def test_the_same_source_again_comes_from_memory_with_the_same_bytes(self):
        made = self.renderer()
        first = made.draw(FLOW, 'light')
        with patch.object(made, '_ask', side_effect=AssertionError('asked')):
            again = made.draw(FLOW, 'light')
        self.assertEqual(first, again)
        again['svg'] = ''
        self.assertEqual(made.draw(FLOW, 'light'), first, 'what a caller does to a result changes the one kept')
        with patch.object(renderer_module, 'KEPT_COUNT', 1):
            made.draw(FLOW, 'dark')
        self.assertEqual(len(made._kept), 1)
        self.assertEqual(made.draw(FLOW, 'light'), first, 'drawn anew, the same bytes')
        self.assertEqual(made.started, 1)

    def test_the_title_and_description_of_the_source(self):
        drawn = self.shared.draw('pie\n  accTitle: Bread & <butter>\n  accDescr: Two "parts"\n  "a" : 1', 'light')
        self.assertEqual((drawn['title'], drawn['description']), ('Bread & <butter>', 'Two "parts"'))
        self.assertNotIn('title', self.shared.draw(FLOW, 'light'))

    def test_a_check_gives_neither_picture_nor_text_form(self):
        whole = self.shared.draw(FLOW, 'light')
        self.assertEqual(set(whole), {'type', 'width', 'height', 'svg', 'text'})
        self.assertEqual(self.shared.draw(FLOW, 'light', check=True),
                         {name: whole[name] for name in ('type', 'width', 'height')})

    def test_a_faulty_source_is_an_error_with_its_place(self):
        for source, message, line, column in (
                ('flowchart TD\n  A[One --> B', 'Unclosed node label', 2, 4),
                ('sequenceDiagram\n  A->>B: One\n  A->>', 'Expected a participant id', 3, 7),
                ('erDiagram\n  A ||--o{ B', 'Expected `:` and a label', 2, 13)):
            with self.subTest(source=source):
                found = self.shared.draw(source, 'light')['error']
                self.assertEqual({**found, 'message': None},
                                 {'reason': 'syntax', 'message': None, 'line': line, 'column': column})
                self.assertIn(message, found['message'])
        for source in ('no such type\n  A --> B', ''):
            self.assertReason(self.shared.draw(source, 'light'), 'unsupported')

    def test_a_semicolon_in_a_sequence_diagram_has_a_hint(self):
        self.assertEqual(self.shared.draw('sequenceDiagram\n  A->>B: Status; result if ok', 'light')['error']['hint'],
                         hints.SEMICOLON.format(line=2))
        # An entity's own semicolon ends nothing, and one after the fault is not its cause.
        self.assertIn('svg', self.shared.draw('sequenceDiagram\n  A->>B: Status#59; result', 'light'))
        self.assertNotIn('hint', self.shared.draw('sequenceDiagram\n  A->>\n  A->>B: One', 'light')['error'])

    def test_a_keyword_used_as_an_id_has_a_hint(self):
        for source, word in (('flowchart TD\n  A --> end', 'end'),
                             ('agentflow TB\n  style["Style"]@{ shape: task }', 'style'),
                             ('sequenceDiagram\n  A->>Note: Hello', 'Note'),
                             ('classDiagram\n  A <|-- note', 'note'),
                             ('stateDiagram-v2\n  A --> note', 'note'),
                             ('erDiagram\n  A ||--o{ end : has', 'end')):
            with self.subTest(source=source):
                self.assertEqual(self.shared.draw(source, 'light')['error'].get('hint'), hints.KEYWORD.format(word=word))
        # As a label or an edge's text it is no id, and the fault is another.
        for source in ('flowchart TD\n  A[end] --> B[', 'flowchart TD\n  A -- end --> B['):
            with self.subTest(source=source):
                self.assertNotIn('hint', self.shared.draw(source, 'light')['error'])

    def test_every_word_of_the_hints_is_one_mermaid_refuses_there(self):
        """One place of each type, every word listed for it: a word Mermaid takes as an id in a later version is found."""
        lines = {'flowchart-v2': ('flowchart TD\n  A --> B\n  A --> {}', 1),
                 'agentflow': ('agentflow TB\n  A --> B\n  A --> {}', 1),
                 'sequence': ('sequenceDiagram\n  A->>B: One\n  A->>{}: Two', 1),
                 'classDiagram': ('classDiagram\n  A --> B\n  A --> {}', 1),
                 'stateDiagram': ('stateDiagram-v2\n  A --> B\n  A --> {}', 1),
                 'er': ('erDiagram\n  A ||--o{{ B : has\n  A ||--o{{ {} : lends', 1)}
        self.assertEqual(set(lines), set(hints.PLACES))
        for kind, (source, place) in lines.items():
            for word in hints.PLACES[kind][place].words.split():
                with self.subTest(kind=kind, word=word):
                    found = self.shared.draw(source.format(word), 'light', check=True)
                    self.assertEqual(found.get('error', {}).get('hint'), hints.KEYWORD.format(word=word))

    def test_the_text_of_a_diagram_changes_no_setting(self):
        plain = self.shared.draw(FLOW, 'light')['svg']
        init = ('%%{init: {"securityLevel": "loose", "theme": "forest", "themeCSS": "* {fill: red}", "htmlLabels": true, '
                '"output": {"cssVariables": true}, "themeVariables": {"primaryColor": "#ff0000"}}}%%\n')
        front = '---\nconfig:\n  theme: dark\n  securityLevel: loose\n  flowchart:\n    curve: step\n---\n'
        for before in (init, front):
            with self.subTest(before=before):
                self.assertEqual(self.shared.draw(before + FLOW, 'light').get('svg'), plain)

    def test_a_link_to_a_file_a_function_and_html_do_nothing(self):
        for line, never in (('click A href "file:///etc/passwd"', ('file:', 'href')),
                            ('click A href "javascript:alert(1)"', ('javascript:', 'href')),
                            ('click A call openIt("x")', ('openIt', 'onclick')),
                            ('A["<script>alert(1)</script><img src=x onerror=y>"]', ('<script', '<img')),
                            ('A["<b onclick=x>bold</b>"]', ('<b', '<foreignObject'))):
            with self.subTest(line=line):
                drawn = self.shared.draw(f'{FLOW}\n  {line}', 'light')
                self.assertIn('svg', drawn)
                for part in never:
                    self.assertNotIn(part, drawn['svg'])


class AddressTests(Case):
    """No drawing asks a viewer for anything: no address of the web, no file, whatever the source says (WP-399)."""

    @classmethod
    def setUpClass(cls):
        cls.shared = Renderer()
        cls.addClassCleanup(cls.shared.close)

    def addresses(self, source):
        """What the elements of a drawing point to, in every attribute that a viewer reads an address from."""
        svg = self.shared.draw(source, 'light')['svg']
        found = []
        for element in ElementTree.fromstring(svg).iter():
            for name, value in element.attrib.items():
                if name.rpartition('}')[2] in ('href', 'src') or re.search(r'url\(\s*[^#\s]', value):
                    found.append(value)
            self.assertNotIn(element.tag.rpartition('}')[2], ('script', 'foreignObject', 'use', 'iframe'))
            self.assertNotRegex(element.text or '' if element.tag.endswith('}style') else '', r'@import|url\(')
        return found

    def test_a_picture_from_an_address_or_a_file_is_not_named_and_one_in_the_source_stays(self):
        dot = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=='
        for place in ('https://example.invalid/x.png', 'http://example.invalid/x.svg', '../x.png', '/etc/x.png',
                      '//example.invalid/x.png', 'file:///etc/x.png'):
            with self.subTest(place=place):
                self.assertEqual(self.addresses(f'flowchart TD\n  A@{{ img: "{place}", label: "One", w: 60, h: 60 }}'), [])
        self.assertEqual(self.addresses(f'flowchart TD\n  A@{{ img: "{dot}", label: "One", w: 60, h: 60 }}'), [dot])

    def test_a_link_leaves_its_words_and_no_address(self):
        place = 'https://example.invalid/x'
        for source in (f'flowchart TD\n  A[Words] --> B\n  click A href "{place}" "Tip" _blank',
                       f'flowchart TD\n  A["`[Words]({place})`"]',
                       f'classDiagram\n  class Words\n  click Words href "{place}"',
                       f'stateDiagram-v2\n  Words --> B\n  click Words href "{place}"',
                       f'gantt\n  dateFormat YYYY-MM-DD\n  section S\n  Words : a1, 2024-01-01, 3d\n  click a1 href "{place}"'):
            with self.subTest(source=source):
                self.assertEqual(self.addresses(source), [])
                self.assertIn('Words', self.shared.draw(source, 'light')['svg'])

    def test_a_style_that_names_an_address_is_refused_or_leaves_nothing(self):
        for line in ('style A fill:url(https://example.invalid/x)', 'classDef c fill:url(https://example.invalid/x)',
                     'style A background-image:url(https://example.invalid/x)', 'linkStyle 0 stroke:url(//example.invalid/x)'):
            with self.subTest(line=line):
                found = self.shared.draw(f'{FLOW}\n  {line}', 'light')
                self.assertEqual([] if 'error' in found else self.addresses(f'{FLOW}\n  {line}'), [])
        css = '%%{init: {"themeCSS": "@import url(https://example.invalid/x.css);", "fontFamily": "url(https://example.invalid/f)"}}%%\n'
        self.assertEqual(self.addresses(css + FLOW), [])
        self.assertNotIn('example.invalid', self.shared.draw(css + FLOW, 'light')['svg'])

    def test_what_is_taken_out_whatever_the_engine_writes(self):
        said = ('<svg xmlns:xlink="x"><a href="https://example.invalid/" class="k" xlink:href="x.svg"><text>href="a"</text></a>'
                '<image src="x" href="#here"/><image href="data:image/png;base64,AA"/><a href="data:text/html,x"/></svg>')
        self.assertEqual(renderer_module._own_only(said), '<svg xmlns:xlink="x"><a class="k"><text>href="a"</text></a>'
                         '<image href="#here"/><image href="data:image/png;base64,AA"/><a/></svg>')


class BoundTests(Case):
    def test_a_diagram_past_its_deadline_is_given_up_and_the_next_is_drawn(self):
        made = self.scripted(seconds=1.0)
        made.draw('one', 'light')
        stuck, began = made.pid, time.monotonic()
        self.assertReason(made.draw('hang', 'light'), 'timeout')
        self.assertGreaterEqual(time.monotonic() - began, 1.0)
        self.assertLess(time.monotonic() - began, WAIT)
        self.assertTrue(gone(stuck))
        self.assertIsNone(made.pid)
        self.assertEqual(made.draw('two', 'light')['svg'], '<svg>two</svg>')
        self.assertEqual(made.started, 2)

    def test_a_caller_waits_for_those_before_it_no_longer_than_its_bound(self):
        made = self.scripted(seconds=3.0, turn=0.2)
        made.draw('one', 'light')
        first = threading.Thread(target=made.draw, args=('hang', 'light'))
        first.start()
        self.addCleanup(first.join, WAIT)
        until(made._turn.locked)
        self.assertReason(made.draw('two', 'light'), 'timeout')
        self.assertTrue(first.is_alive())
        self.assertEqual(made.draw('one', 'light')['svg'], '<svg>one</svg>', 'what is kept needs no turn')

    def test_a_helper_that_dies_or_answers_nonsense_is_replaced(self):
        made = self.scripted()
        for number, word in enumerate(('die', 'nonsense', 'other'), 1):
            with self.subTest(word=word):
                self.assertReason(made.draw(word, 'light'), 'failed')
                self.assertIsNone(made.pid)
                self.assertIn('svg', made.draw(f'after {word}', 'light'))
                self.assertEqual(made.started, number + 1)
        self.assertNotIn('error', [name for found in made._kept.values() for name in found], 'no such fault is kept')

    def test_a_source_too_long_starts_nothing(self):
        made = self.renderer()
        self.assertReason(made.draw('x' * (settings.SOURCE_LIMIT + 1), 'light'), 'limit')
        self.assertEqual(made.started, 0)

    def test_a_picture_too_large_is_an_error(self):
        self.assertReason(self.scripted(svg=20).draw('long enough to pass it', 'light'), 'limit')
        self.assertReason(self.renderer(svg=1000).draw(FLOW, 'light'), 'limit')

    def test_memory_over_its_limit_ends_the_helper(self):
        made = self.scripted(memory=40 << 20)
        self.assertIn('svg', made.draw('grow', 'light'), 'the diagram that was drawn is given')
        self.assertIsNone(made.pid)
        began = time.monotonic()
        self.assertReason(made.draw('grow and hang', 'light'), 'failed')
        self.assertLess(time.monotonic() - began, renderer_module.DRAW_SECONDS)
        self.assertIsNone(made.pid)
        self.assertIn('svg', made.draw('small', 'light'))
        self.assertEqual(made.started, 3)

    def test_no_javascriptcore_is_said_and_not_tried_again(self):
        without = ('import runpy, sys; sys.modules["gi"] = None; sys.argv = sys.argv[1:]; '
                   'runpy.run_path(sys.argv[0], run_name="__main__")')
        made = self.renderer([sys.executable, '-c', without, HELPER, settings.MERMAID, '15'])
        with self.assertLogs('src.diagrams.renderer', 'WARNING'):
            self.assertReason(made.draw(FLOW, 'light'), 'unavailable')
        self.assertReason(made.draw(FLOW, 'dark'), 'unavailable')
        self.assertEqual((made.started, made.pid), (1, None))

    def test_an_idle_helper_ends_and_the_next_diagram_starts_another(self):
        made = self.scripted(idle=0.3)
        made.draw('one', 'light')
        pid = made.pid
        until(lambda: made.pid is None, WAIT)
        until(lambda: gone(pid), WAIT)
        self.assertIn('svg', made.draw('two', 'light'))
        self.assertEqual(made.started, 2)

    def test_closing_ends_the_helper_and_a_diagram_being_drawn(self):
        made, answers = self.scripted(), []
        made.draw('one', 'light')
        pid = made.pid
        drawing = threading.Thread(target=lambda: answers.append(made.draw('hang', 'light')))
        drawing.start()
        until(made._turn.locked)
        began = time.monotonic()
        made.close()
        drawing.join(WAIT)
        self.assertLess(time.monotonic() - began, renderer_module.DRAW_SECONDS)
        self.assertTrue(gone(pid))
        self.assertReason(answers[0], 'unavailable')
        self.assertReason(made.draw('two', 'light'), 'unavailable')
        self.assertEqual(made.started, 1)


class HelperTests(Case):
    """The real helper alone, with no renderer: it leaves nothing behind when the daemon is gone."""

    def start(self, seconds):
        folder = tempfile.mkdtemp(prefix='tureen-diagrams-')
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, 'endless.js')
        Path(path).write_text(ENDLESS)
        child = subprocess.Popen([sys.executable, '-P', HELPER, path, str(seconds)], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.addCleanup(child.stdout.close)
        self.addCleanup(child.wait, WAIT)
        self.addCleanup(child.kill)
        self.addCleanup(child.stdin.close)
        self.assertEqual(json.loads(child.stdout.readline()), {'ready': True})
        return child

    def test_it_ends_with_its_input(self):
        child = self.start(60)
        child.stdin.close()
        self.assertEqual(child.wait(WAIT), 0)
        self.assertEqual(child.stdout.read(), b'')

    def test_a_drawing_that_never_returns_ends_at_the_helper_s_own_bound(self):
        child = self.start(2)
        child.stdin.write(json.dumps({'source': FLOW, 'config': {}, 'now': 0, 'check': False}).encode() + b'\n')
        child.stdin.flush()
        self.assertEqual(child.wait(WAIT), -signal.SIGALRM)


class CallTests(test_client.ClientCase, Case):
    def test_both_forms_and_a_fault_over_the_socket_and_in_process(self):
        for engine in (self.client, self.engine):
            with self.subTest(engine=type(engine).__name__):
                drawn = engine.draw_diagram({'source': FLOW, 'scheme': 'dark'})
                own.result('diagrams/draw', drawn)
                self.assertEqual((drawn['type'], drawn['svg'][:4]), ('flowchart-v2', '<svg'))
                checked = engine.draw_diagram({'source': FLOW, 'scheme': 'dark', 'check': True})
                own.result('diagrams/draw', checked)
                self.assertEqual(set(checked), {'type', 'width', 'height'})
                fault = engine.draw_diagram({'source': 'flowchart TD\n  A --> end', 'scheme': 'light'})
                own.result('diagrams/draw', fault)
                self.assertEqual(set(fault['error']), {'reason', 'message', 'line', 'column', 'hint'})
                for wrong in ({'source': FLOW}, {'source': FLOW, 'scheme': 'blue'}, {'source': 1, 'scheme': 'dark'}):
                    with self.assertRaises(InvalidParamsError):
                        engine.draw_diagram(wrong)
        self.assertEqual(self.engine._diagrams.started, 1)

    def test_the_names_of_the_schemas_are_the_renderer_s(self):
        self.assertEqual((own.DIAGRAM_SCHEMES, own.DIAGRAM_REASONS), (settings.SCHEMES, renderer_module.REASONS))

    def test_a_diagram_that_never_ends_holds_up_no_other_call_and_ends_with_the_engine(self):
        self.engine._diagrams = self.scripted()
        self.client.draw_diagram({'source': 'one', 'scheme': 'light'})
        pid, answers = self.engine._diagrams.pid, []
        drawing = threading.Thread(
            target=lambda: answers.append(self.client.draw_diagram({'source': 'hang', 'scheme': 'light'})))
        drawing.start()
        self.addCleanup(drawing.join, WAIT)
        until(self.engine._diagrams._turn.locked)
        began = time.monotonic()
        self.client.list_tools()
        self.assertLess(time.monotonic() - began, 5.0)
        self.assertEqual(answers, [])
        self.engine.stop()
        self.assertTrue(gone(pid))


class FileTests(Case):
    def test_mermaid_s_file_is_the_one_source_names(self):
        source = Path(settings.FOLDER, 'SOURCE').read_text(encoding='utf-8')
        named = re.search(r'^SHA-256: +([0-9a-f]{64}) \(of mermaid\.min\.js\)$', source, re.M)
        self.assertEqual(hashlib.sha256(Path(settings.MERMAID).read_bytes()).hexdigest(), named[1])
        version = re.search(r'^Package: +mermaid ([0-9.]+),', source, re.M)[1]
        svg = self.renderer().draw(FLOW, 'light')['svg']
        self.assertIn(f'data-mermaid-version="{version}"', svg)


if __name__ == '__main__':
    unittest.main()
