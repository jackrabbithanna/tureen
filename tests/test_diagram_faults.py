"""What `write_plan` tells its model of the diagrams it wrote (step 20, WP-398), without widgets: which of a text's diagrams
are checked, how each fault is said, how many are checked and for how long, and the tool in an agent's run with the real
renderer, with one whose helper is scripted, and with no JavaScriptCore."""
import sys
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from src.agent import diagram_faults as faults
from src.agent import plan_document as documents
from src.diagrams import hints
from src.diagrams.renderer import Renderer
from src.engine import records as rec
from src.markdown_syntax import diagram_type, diagrams
from src.tools import ToolContext
from test_chat_run import done, piece
from test_diagrams import SCRIPTED
from test_plan_document import DocumentCase, passage, writing

FLOW = 'flowchart TD\n  A --> B'
TALK = 'sequenceDiagram\n  A->>B: Status; result'
SAID = {'reason': 'syntax', 'message': 'Expected an\n arrow.', 'line': 2, 'column': 5, 'hint': 'Write a comma.'}
WAIT = 15


def fenced(source, language='mermaid'):
    return f'```{language}\n{source}\n```'


def document(*sources):
    return '# Plan\n\n' + '\n\nThen:\n\n'.join(fenced(source) for source in sources) + '\n'


class TextTests(unittest.TestCase):
    def test_the_diagrams_of_a_text_are_those_the_window_draws(self):
        text = ('Words.\n```Mermaid title\none\n\n  more\n```\n~~~mermaid\ntwo\n```\n~~~~\n````\n```mermaid\nno\n```\n````\n'
                '- item\n  ```mermaid\n  three\n  ```\n```mermaidx\nno\n```\n```mermaid\n```\n``` mermaid\nopen\n')
        self.assertEqual(diagrams(text), ['one\n\n  more', 'two\n```', '  three', '', 'open\n'])
        self.assertEqual(diagrams('No diagram.'), [])

    def test_the_word_of_a_type(self):
        for source, name in ((FLOW, 'flowchart'), ('graph LR\nA', 'flowchart'), ('stateDiagram-v2\n', 'statediagram'),
                             ('\n---\ntitle: x\n---\n%%{init: {}}%%\n%% said\n  erDiagram', 'erdiagram'),
                             ('---\npie', '---'), ('\n%% only', None), ('', None)):
            with self.subTest(source=source):
                self.assertEqual(diagram_type(source), name)


class WordsTests(unittest.TestCase):
    """`words` alone, each diagram's answer scripted by its source."""

    def said(self, text, before='', cancel=None, **answers):
        self.checked = []

        def check(source):
            self.checked.append(source)
            answer = answers.get(source, {'type': 'made'})
            return answer() if callable(answer) else {'error': answer} if 'reason' in answer else answer
        return faults.words(text, before, check, 'Mend.', cancel)

    def test_a_faulty_diagram_is_named_with_its_place_its_line_the_message_and_the_hint(self):
        self.assertEqual(self.said(document('one', 'two', 'three'), two=SAID, three={'reason': 'unsupported', 'message': 'No.'}),
                         f'{faults.FAULTY}\n'
                         '- Diagram 2 of 3, which begins "two": line 2 of the diagram: Expected an arrow. Write a comma.\n'
                         '- Diagram 3 of 3, which begins "three": No.\n'
                         'Mend.')
        self.assertEqual(self.said('No diagram.'), '')
        self.assertEqual(self.said(document('one')), '')

    def test_only_what_the_text_before_did_not_have_is_checked_once_each(self):
        said = self.said(document('new', 'old', 'new'), document('old', 'gone'), new=SAID, old=SAID)
        self.assertEqual(self.checked, ['new'])
        self.assertEqual([line[:16] for line in said.splitlines()[1:-1]], ['- Diagram 1 of 3', '- Diagram 3 of 3'])
        self.assertEqual((self.said(document('old'), document('old'), old=SAID), self.checked), ('', []))

    def test_a_limit_and_a_deadline_are_the_diagram_s_fault_and_a_dead_helper_is_not(self):
        said = self.said(document('a', 'b', 'c'), a={'reason': 'limit', 'message': 'Too long.'},
                         b={'reason': 'timeout', 'message': 'Too slow.'}, c={'reason': 'failed', 'message': 'It died.'})
        self.assertIn('begins "a": Too long.\n', said)
        self.assertIn('begins "b": Too slow.\n', said)
        self.assertTrue(said.endswith('\nMend.\n\n' + faults.ONE_UNCHECKED.format(3)), said)
        self.assertNotIn('It died', said)

    def test_where_none_is_drawn_that_is_said_once_and_nothing_is_called_faulty(self):
        away = {'reason': 'unavailable', 'message': 'Diagrams cannot be drawn here: none.'}
        self.assertEqual(self.said(document('a', 'b', 'c'), a=SAID, b=away, c=away), faults.UNDRAWN)
        self.assertEqual(self.checked, ['a', 'b'])

    def test_no_more_are_checked_than_the_bound_and_the_rest_is_said(self):
        with patch.object(faults, 'MOST', 2):
            self.assertEqual(self.said(document('a', 'b', 'c', 'd')), faults.UNCHECKED.format('3 and 4'))
            self.assertEqual(self.checked, ['a', 'b'])
            many = self.said(document(*(f's{number}' for number in range(1, 31))))
        self.assertEqual(many, faults.UNCHECKED.format('3, 4, 5, 6, 7, 8, 9, 10, 11 and 19 more'))

    def test_no_longer_is_waited_than_the_bound_and_a_check_that_breaks_is_no_fault(self):
        go = threading.Event()
        self.addCleanup(go.set)

        def stuck():
            go.wait(WAIT)
            return {}
        began = time.monotonic()
        with patch.object(faults, 'SECONDS', 0.3):
            said = self.said(document('a', 'b', 'c'), a=SAID, b=stuck)
        self.assertLess(time.monotonic() - began, WAIT / 2)
        self.assertIn('Diagram 1 of 3', said)
        self.assertTrue(said.endswith(faults.UNCHECKED.format('2 and 3')))
        # A run that was stopped waits no longer.
        stopped = SimpleNamespace(is_cancelled=lambda: True)
        began = time.monotonic()
        self.assertEqual(self.said(document('b'), cancel=stopped, b=stuck), faults.ONE_UNCHECKED.format(1))
        self.assertLess(time.monotonic() - began, WAIT / 2)

        def breaks():
            raise RuntimeError('no')
        with self.assertLogs(faults.log, 'WARNING'):
            self.assertEqual(self.said(document('a'), a=breaks), faults.ONE_UNCHECKED.format(1))

    def test_what_is_quoted_is_cut(self):
        source = 'x' * 500
        line = self.said(document(source), **{source: {'reason': 'syntax', 'message': 'm' * 5000}}).splitlines()[1]
        self.assertLess(len(line), faults.LINE_MOST + faults.MESSAGE_MOST + 60)
        self.assertIn('x…"', line)


class ContextTests(unittest.TestCase):
    """The tool with a stand-in for the run's context."""

    def result(self, **more):
        def write(make):
            return {'version': 1, 'size': len(make(None))}, True
        context = SimpleNamespace(write_plan_document=write, emit=lambda _event: None, **more)
        with patch.object(documents.owners, 'of', return_value=None):
            tool = documents.WritePlan(context)
            return tool.run({'content': document(TALK)}, ToolContext(), None)

    def test_with_no_way_to_check_nothing_is_checked(self):
        self.assertEqual(self.result().summary, documents.KEPT.format(1))

    def test_with_one_the_faults_follow_the_version(self):
        said = self.result(check_diagram=lambda source: {'error': SAID}).summary
        self.assertTrue(said.startswith(documents.KEPT.format(1) + '\n\n' + faults.FAULTY), said)
        self.assertTrue(said.endswith('\n' + documents.MEND), said)


class RunTests(DocumentCase):
    def written_by(self, *calls):
        """The results of a run that makes `calls`, one in each turn, and its session's document."""
        task = self.run_agent(*([piece(calls=[each]), done()] for each in calls), [piece('Planned.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        return self.results_of(task['id']), self.document(task['contextId'])['document']

    def renderer(self, command, **options):
        self.runtime.engine._diagrams.close()
        self.runtime.engine._diagrams = Renderer(command, **options)

    def test_a_faulty_diagram_is_named_the_version_kept_and_named_once(self):
        first = document(TALK, FLOW)
        second = first.replace('# Plan', '# The plan')
        results, found = self.written_by(writing(first), writing(second), writing(second + '\n' + fenced(FLOW + ' --> C')))
        self.assertTrue(results[0].startswith(documents.KEPT.format(1) + '\n\n' + faults.FAULTY), results[0])
        named = next(line for line in results[0].splitlines() if line.startswith('- '))
        self.assertTrue(named.startswith('- Diagram 1 of 2, which begins "sequenceDiagram": line 2 of the diagram: '), named)
        self.assertIn('Expected an arrow', named)
        self.assertTrue(named.endswith(hints.SEMICOLON.format(line=2)), named)
        self.assertNotIn('Diagram 2', results[0])
        self.assertEqual(results[1:], [documents.KEPT.format(2), documents.KEPT.format(3)])
        self.assertIn(TALK, found['text'])

    def test_a_passage_that_breaks_a_diagram_and_one_that_mends_it(self):
        results, found = self.written_by(writing(document(FLOW)), passage('--> B', '--> end'), passage('--> end', '--> done'))
        self.assertEqual((results[0], results[2]), (documents.KEPT.format(1), documents.KEPT.format(3)))
        self.assertTrue(results[1].startswith(documents.KEPT.format(2)))
        self.assertIn(hints.KEYWORD.format(word='end'), results[1])
        self.assertTrue(results[1].endswith(documents.MEND))
        self.assertEqual(diagrams(found['text']), [FLOW.replace('B', 'done')])

    def test_a_helper_that_hangs_and_one_that_dies(self):
        self.renderer([sys.executable, '-c', SCRIPTED], seconds=1.0)
        results, _found = self.written_by(writing(document('hang', 'fine', 'die')))
        self.assertIn('- Diagram 1 of 3, which begins "hang": The diagram was not drawn within 1 seconds.\n', results[0])
        self.assertTrue(results[0].endswith(faults.ONE_UNCHECKED.format(3)), results[0])

    def test_with_no_javascriptcore_the_version_is_kept_and_that_is_said(self):
        without = 'print(\'{"unavailable": "no JavaScriptCore"}\', flush=True)'
        self.renderer([sys.executable, '-c', without])
        with self.assertLogs('src.diagrams.renderer', 'WARNING'):
            results, found = self.written_by(writing(document(TALK, FLOW)))
        self.assertEqual(results, [f'{documents.KEPT.format(1)}\n\n{faults.UNDRAWN}'])
        self.assertEqual(found['text'], document(TALK, FLOW))


if __name__ == '__main__':
    unittest.main()
