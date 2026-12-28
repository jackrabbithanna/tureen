"""`tureen diagram` (step 20, WP-400) in words and in JSON, against `daemon_child.py --app`, whose daemon draws with the real
renderer: the text form, an SVG file, `--check` and its statuses, how a fault is said, and what is wrong with a source before
the daemon is asked. Where a test needs an answer this computer does not give, the client's call is patched; no JavaScriptCore
is the real renderer over a helper that says so. A PNG, which needs librsvg, is `test_render_diagram`'s. Needs
JavaScriptCore."""
import io
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from src.cli import diagram, statuses
from src.diagrams import files, raster, settings
from src.diagrams.renderer import Renderer
from src.engine.client import CallTimedOut, EngineClient
from test_cli import run as run_main
from test_cli_commands import VERSION, WAIT, Case, setUpModule, tearDownModule  # noqa: F401  (the module's folders)

DRAWN = Path(__file__).resolve().parent / 'fixtures' / 'diagrams'
FLOW = (DRAWN / 'flowchart.mmd').read_text()
FAULTY = 'flowchart TD\n  A --> B\n  B --> end\n'
NO_SCRIPT = 'print(\'{"unavailable": "no JavaScriptCore"}\', flush=True)'


class TypedIn(io.StringIO):
    """Standard input as a terminal: reading it would wait for a person."""

    def isatty(self):
        return True

    def read(self, *_size):
        raise AssertionError('a terminal was read')


class DiagramCase(Case):
    def file(self, text, name='a.mmd') -> str:
        path = os.path.join(self.base, name)
        with open(path, 'wb') as out:
            out.write(text if isinstance(text, bytes) else text.encode())
        return path

    def diagram(self, *argv, stdin=None):
        """`tureen diagram ARGV` with `stdin` (text, bytes, or a stream) on standard input."""
        if stdin is None or isinstance(stdin, (str, bytes)):
            data = stdin.encode() if isinstance(stdin, str) else stdin or b''
            stdin = io.TextIOWrapper(io.BytesIO(data), encoding='utf-8')
        with patch.object(sys, 'stdin', stdin):
            return self.tureen('diagram', *argv)

    def answered(self, answer):
        """From here on the daemon's answer to `diagrams/draw` is `answer`."""
        effect = {'side_effect': answer} if isinstance(answer, BaseException) or callable(answer) else {'return_value': answer}
        self.enterContext(patch.object(EngineClient, 'draw_diagram', **effect))


class DrawTests(DiagramCase):
    def test_the_text_form_of_a_file_and_of_standard_input(self):
        expected = (statuses.OK, (DRAWN / 'flowchart.txt').read_text().rstrip('\n') + '\n', '')
        self.assertEqual(self.diagram(self.file(FLOW)), expected)
        self.assertEqual(self.diagram(self.file(FLOW), '--dark'), expected)
        self.assertEqual(self.diagram('-', stdin=FLOW), expected)
        self.assertEqual(self.diagram(stdin=b'\xef\xbb\xbf' + FLOW.replace('\n', '\r\n').encode()), expected)

    def test_a_picture_is_written_and_its_path_printed_and_none_is_replaced(self):
        source, path = self.file(FLOW), os.path.join(self.base, 'flow.SVG')
        self.assertEqual(self.diagram(source, '-o', path), (statuses.OK, path + '\n', ''))
        drawn = {scheme: self.client().draw_diagram({'source': FLOW, 'scheme': scheme}) for scheme in settings.SCHEMES}
        self.assertEqual(Path(path).read_bytes(), files.made(drawn['light'], 'svg', 'light').data)
        status, out, err = self.diagram(source, '--output', path, '--dark')
        second = out.rstrip('\n')
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertNotEqual(second, path)
        self.assertEqual(Path(second).read_bytes(), files.made(drawn['dark'], 'svg', 'dark').data)
        self.assertEqual(Path(path).read_bytes(), files.made(drawn['light'], 'svg', 'light').data)

    def test_json_has_the_answer_without_the_picture(self):
        path = os.path.join(self.base, 'a.svg')
        status, out, err = self.diagram(self.file(FLOW), '--json', '-o', path)
        found = json.loads(out)
        self.assertEqual((status, err), (statuses.OK, f'tureen: Written: {path}\n'))
        self.assertEqual(set(found), {'type', 'title', 'description', 'width', 'height', 'text'})
        self.assertTrue(os.path.isfile(path))
        status, out, err = self.diagram(self.file(FAULTY), '--json', '--check')
        self.assertEqual((status, json.loads(out)['error']['line']), (statuses.FAILED, 3))
        self.assertIn(':3:', err)

    def test_a_command_tureen_s_agent_started_may_draw(self):
        path = os.path.join(self.base, 'a.svg')
        found = self.client().connection.call('test/command', {
            'version': VERSION, 'argv': ['diagram', self.file(FLOW), '-o', path]}, WAIT)
        self.assertEqual(found, {'status': statuses.OK, 'out': path + '\n', 'err': ''})
        self.assertTrue(os.path.isfile(path))

    def test_a_type_with_no_text_form_is_said(self):
        self.answered({'type': 'made', 'width': 1.0, 'height': 2.0, 'svg': '<svg/>'})
        self.assertEqual(self.diagram(self.file(FLOW)), (statuses.OK, '', 'tureen: This diagram has no text form.\n'))


class CheckTests(DiagramCase):
    def test_a_sound_diagram_prints_nothing_and_is_not_drawn(self):
        self.assertEqual(self.diagram('--check', self.file(FLOW)), (statuses.OK, '', ''))
        asked = []
        self.answered(lambda params: asked.append(params) or {'type': 'made'})
        self.diagram('--check', stdin=FLOW)
        self.assertEqual(asked, [{'source': FLOW, 'scheme': 'light', 'check': True}])

    def test_a_fault_is_said_as_a_compiler_says_it(self):
        path = self.file(FAULTY, 'with\x1b[31m.mmd')
        error = self.client().draw_diagram({'source': FAULTY, 'scheme': 'light'})['error']
        said = f'3:{error["column"]}: {error["message"]}\n  {error["hint"]}\n'
        for argv in (('--check',), (), ('-o', os.path.join(self.base, 'a.svg'))):
            status, out, err = self.diagram(path, *argv)
            self.assertEqual((status, out), (statuses.FAILED, ''))
            self.assertTrue(err.endswith(':' + said), err)
            self.assertNotIn('\x1b', err)
        self.assertFalse(os.path.exists(os.path.join(self.base, 'a.svg')))
        self.assertEqual(self.diagram('--check', '-', stdin=FAULTY), (statuses.FAILED, '', '<stdin>:' + said))
        status, _out, err = self.diagram('--check', stdin='A page of prose.\n')
        self.assertEqual(status, statuses.FAILED)
        self.assertTrue(err.startswith('<stdin>:1:1: '), err)

    def test_what_is_known_of_a_fault_is_said(self):
        self.assertEqual(diagram.fault_lines('a.mmd', {'message': 'Two\nlines.'}), 'a.mmd: Two lines.\n')
        self.assertEqual(diagram.fault_lines('a.mmd', {'message': 'No.', 'line': 4}), 'a.mmd:4: No.\n')

    def test_what_else_goes_wrong_has_another_status(self):
        path = self.file(FLOW)
        for reason, status in (('limit', statuses.LIMIT), ('timeout', statuses.LIMIT), ('failed', statuses.NO_SERVICE)):
            with self.subTest(reason=reason):
                self.answered({'error': {'reason': reason, 'message': 'Why.'}})
                self.assertEqual(self.diagram(path, '--check'),
                                 (status, '', 'tureen: The diagram could not be drawn. Why.\n'))
        self.answered(CallTimedOut('diagrams/draw', 60.0))
        self.assertEqual(self.diagram(path, '--check')[0], statuses.NO_SERVICE)

    def test_no_javascriptcore_is_not_a_fault(self):
        renderer = Renderer([sys.executable, '-c', NO_SCRIPT])
        self.addCleanup(renderer.close)
        self.answered(lambda params: renderer.draw(params['source'], params['scheme'], params.get('check', False)))
        with self.assertLogs('src.diagrams.renderer', 'WARNING'):
            status, out, err = self.diagram(self.file(FLOW), '--check')
        self.assertEqual((status, out), (statuses.NO_SERVICE, ''))
        self.assertTrue(err.startswith('tureen: The diagram could not be drawn. '), err)

    def test_no_daemon(self):
        options = {'runtime': os.path.join(self.base, 'r2'), 'data': os.path.join(self.base, 'd2'),
                   'command': [*self.command(), '--fail-open']}
        status, out, err = run_main(['diagram', '--check', self.file(FLOW)], **options)
        self.assertEqual((status, out), (statuses.NO_SERVICE, ''))
        self.assertTrue(err.startswith('tureen: '), err)

    def test_no_librsvg_is_said_and_no_file_is_left(self):
        path = os.path.join(self.base, 'a.png')
        with patch.object(raster, 'png', side_effect=raster.Unavailable('No librsvg.')):
            status, out, err = self.diagram(self.file(FLOW), '-o', path)
        self.assertEqual((status, out, err), (statuses.NO_SERVICE, '', 'tureen: The diagram could not be drawn. No librsvg.\n'))
        self.assertFalse(os.path.exists(path))


class BadTests(DiagramCase):
    """What is said before the daemon is asked."""

    def setUp(self):
        super().setUp()
        self.answered(AssertionError('the daemon was asked'))

    def test_a_source_too_large(self):
        most = settings.SOURCE_LIMIT
        for text in ('é' * (most + 1), 'x' * (8 * most)):
            for argv, stdin in (((self.file(text),), None), ((), text)):
                status, out, err = self.diagram(*argv, stdin=stdin)
                self.assertEqual((status, out), (statuses.LIMIT, ''))
                self.assertIn(f'more than {most} characters', err)

    def test_the_largest_source_is_sent(self):
        text = '\U0001f600' * settings.SOURCE_LIMIT
        self.answered({'type': 'made'})
        self.assertEqual(self.diagram('--check', self.file(b'\xef\xbb\xbf' + text.encode())), (statuses.OK, '', ''))

    def test_a_file_that_cannot_be_read(self):
        gone = os.path.join(self.base, 'gone.mmd')
        for given, words in ((gone, f'{gone} could not be read: '), (self.base, f'{self.base} is not a file.'),
                             (self.file(b'\xff\xfe'), 'is not UTF-8 text: ')):
            status, out, err = self.diagram(given)
            self.assertEqual((status, out), (statuses.USAGE, ''))
            self.assertIn(words, err)
        status, _out, err = self.diagram(stdin=b'\xff')
        self.assertEqual(status, statuses.USAGE)
        self.assertIn('Standard input is not UTF-8 text: ', err)

    def test_nothing_given_at_a_terminal(self):
        self.assertEqual(self.diagram(stdin=TypedIn()),
                         (statuses.USAGE, '', 'tureen: Give a diagram: a file, or its text on standard input.\n'))

    def test_a_name_that_is_no_picture_s(self):
        for name in ('a.pdf', 'a', ''):
            path = os.path.join(self.base, name)
            status, _out, err = self.diagram(self.file(FLOW), '-o', path)
            self.assertEqual(status, statuses.USAGE)
            self.assertIn('.svg', err)
        self.assertEqual(self.diagram(self.file(FLOW), '--check', '-o', 'a.svg')[0], statuses.USAGE)


if __name__ == '__main__':
    unittest.main()
