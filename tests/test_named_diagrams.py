"""Named diagrams and `draw_diagram` (step 20, WP-401), without widgets: the store's versions, numbered for each name, their
bounds, superseded with their run and gone with the session; the tool's three forms, a removal, and each refusal's words; a
fault said and the version kept; a sub-agent's version in its parent's session; a chat without the tool; a later run, and one
after a compact, told which diagrams there are; and `sessions/diagrams` and `sessions/diagram`."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import engine_modes
from src import diagram_store, named_diagrams, run_words
from src.agent import diagram_faults as faults
from src.agent import own_note
from src.agent import draw_diagram as drawing
from src.agent import plan as plans
from src.agent import plan_document as documents
from src.agent import presets, subagents
from src.agent import summary as summaries
from src.database import DatabaseManager
from src.diagrams.renderer import Renderer
from src.directory import Directory
from src.engine import events as ev
from src.engine import records as rec
from src.engine.errors import EngineError
from src.settings_policy import PLAN_FIRST
from src.tools import READ, ToolContext, ToolError
from src.tools.policy import BY_OWN, DENY, Allow, Refuse, check
from test_agent_plan import FIRST, planning
from test_agent_subagents import SubagentCase, spawn, wait
from test_agent_summary import SAID, reading, summary
from test_chat_run import LoopCase, answering, done, piece
from test_compact_run import CompactCase
from test_compact_run import TOOLS as COMPACT_TOOLS
from test_plan_document import DocumentCase, writing
from test_plan_given import last_words
from test_tool_policy import call as policy_call, rule, settings

FLOW = 'flowchart LR\n  A --> B'
SECOND = 'flowchart LR\n  A --> C'
NAMED = ('The session has these named diagrams. To revise one, read it first with draw_diagram and its name alone:')
FAULTY = 'sequenceDiagram\n  A->>B: Status; result'


def draw(name='flow', **fields):
    return {'function': {'name': drawing.NAME, 'arguments': {'name': name, **fields}}}


def new(name='flow', source=FLOW, title='The flow'):
    return draw(name, source=source, title=title)


def whole(source, title='The flow'):
    return lambda _newest: (title, source)


class StoreTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = str(Path(temp.name) / 'tureen.db')
        self.db = self.open()
        self.store = self.db.diagrams
        self.session('s', 'r1')

    def open(self):
        db = DatabaseManager(self.path)
        self.addCleanup(db.close)
        return db

    def change(self, statement, *values):
        with self.db._get_conn() as conn:
            conn.execute(statement, values)
            conn.commit()

    def session(self, name, *runs):
        self.change("INSERT INTO sessions(id,kind,title,created_at,updated_at) VALUES (?,'agent','T',1,1)", name)
        for ordinal, run in enumerate(runs):
            self.run_row(name, run, ordinal)

    def run_row(self, session, run, ordinal, current=1):
        self.change("INSERT INTO runs(id,session_id,ordinal,kind,state,request,created_at,updated_at) "
                    "VALUES (?,?,?,'agent',?,'{}',1,1)", run, session, ordinal, rec.COMPLETED)
        self.change("INSERT INTO messages(uid,session_id,run_id,position,is_current,role) VALUES (?,?,?,?,?,'user')",
                    f'm-{run}', session, run, ordinal, current)

    def numbers(self, name='flow', session='s'):
        return [row['version'] for row in self.store.versions(session, name)]

    def test_versions_are_numbered_from_one_for_each_name_of_each_session_and_kept_over_a_reopening(self):
        self.assertEqual((self.store.listed('s'), self.store.get('s', 'flow'), self.numbers()), ([], None, []))
        row, written = self.store.write('s', 'r1', 'flow', whole('é', 'Flow'), 'c1', 'reader', at=5.0)
        first = {'name': 'flow', 'version': 1, 'run_id': 'r1', 'agent_id': 'c1', 'agent_name': 'reader', 'at': 5.0,
                 'title': 'Flow', 'size': 2, 'superseded': False}
        self.assertEqual((row, written), (first, True))
        self.store.write('s', 'r1', 'flow', lambda newest: (newest['title'], newest['source'] + 'x'), at=7.0)
        self.store.write('s', 'r1', 'parts', whole('p', 'Parts'), at=6.0)
        self.session('other', 'r9')
        self.assertEqual(self.store.write('other', 'r9', 'flow', whole('o'))[0]['version'], 1)
        self.db.close()
        self.db = self.open()
        self.store = self.db.diagrams
        second = {**first, 'version': 2, 'agent_id': None, 'agent_name': None, 'at': 7.0, 'size': 3}
        flow, parts = self.store.listed('s')  # the one written last first
        self.assertEqual(flow, {**second, 'versions': [second, first]})
        self.assertEqual((parts['name'], parts['title'], parts['version']), ('parts', 'Parts', 1))
        self.assertEqual(self.store.get('s', 'flow'), {**second, 'source': 'éx'})
        self.assertEqual(self.store.get('s', 'flow', 1), {**first, 'source': 'é'})
        self.assertIsNone(self.store.get('s', 'flow', 3))

    def test_past_fifty_versions_the_oldest_goes_but_one_to_keep_and_no_number_comes_back(self):
        self.assertEqual(diagram_store.MOST_VERSIONS, 50)
        self.store.write('s', 'r1', 'other', whole('x'))
        for number in range(1, 52):
            self.store.write('s', 'r1', 'flow', whole(f'Text {number}'))
        self.assertEqual(self.numbers(), list(range(51, 1, -1)))
        self.store.write('s', 'r1', 'flow', whole('Text 52'), keep=(2,))
        self.assertEqual(self.numbers(), [*range(52, 3, -1), 2])
        self.assertEqual(self.numbers('other'), [1])

    def test_a_fifty_first_diagram_is_refused_until_one_is_removed_and_one_there_is_still_revised(self):
        self.assertEqual(diagram_store.MOST_DIAGRAMS, 50)
        for number in range(50):
            self.store.write('s', 'r1', f'd{number}', whole('x'))
        with self.assertRaises(diagram_store.TooManyDiagrams):
            self.store.write('s', 'r1', 'flow', whole('x'))
        self.assertEqual(self.numbers(), [])
        self.store.write('s', 'r1', 'd3', whole('y'))
        self.store.write('s', 'r1', 'd4', whole(''))
        self.store.write('s', 'r1', 'flow', whole('x'))
        self.assertEqual(len(self.store.listed('s')), 50)

    def test_a_source_over_either_bound_or_what_make_raises_writes_nothing(self):
        self.assertEqual((diagram_store.MOST_CHARACTERS, diagram_store.MOST_BYTES), (50_000, 65_536))
        for source, bounds in (('x' * 50_001, (50_001, 50_001)), ('é' * 32_769, (32_769, 65_538))):
            with self.assertRaises(diagram_store.SourceTooLong) as raised:
                self.store.write('s', 'r1', 'flow', whole(source))
            self.assertEqual((raised.exception.characters, raised.exception.size), bounds)

        def fail(_newest):
            raise ValueError('no')
        with self.assertRaisesRegex(ValueError, '^no$'):
            self.store.write('s', 'r1', 'flow', fail)
        self.assertEqual(self.numbers(), [])
        self.assertEqual(self.store.write('s', 'r1', 'flow', whole('x' * 50_000))[0]['version'], 1)

    def test_the_same_again_in_one_run_is_the_same_version_and_another_title_or_run_is_not(self):
        self.store.write('s', 'r1', 'flow', whole('x'))
        row, written = self.store.write('s', 'r1', 'flow', whole('x'))
        self.assertEqual((row['version'], written, 'source' in row), (1, False, False))
        self.assertEqual(self.store.write('s', 'r1', 'flow', whole('x', 'Another'))[0]['version'], 2)
        self.run_row('s', 'r2', 1)
        self.assertEqual(self.store.write('s', 'r2', 'flow', whole('x', 'Another'))[0]['version'], 3)

    def test_a_replaced_run_s_versions_are_kept_marked_and_its_removal_goes_with_it(self):
        self.store.write('s', 'r1', 'flow', whole('one'))
        self.run_row('s', 'r2', 1, current=0)
        self.store.write('s', 'r2', 'flow', whole('two'))
        self.store.write('s', 'r2', 'flow', whole(''))
        self.store.write('s', 'r2', 'theirs', whole('x'))
        found, = self.store.listed('s')
        self.assertEqual([(row['version'], row['size'], row['superseded']) for row in found['versions']],
                         [(3, 0, True), (2, 3, True), (1, 3, False)])
        self.assertEqual((found['version'], self.store.get('s', 'flow')['source']), (1, 'one'))
        self.assertTrue(self.store.get('s', 'flow', 2)['superseded'])
        self.assertIsNone(self.store.get('s', 'theirs'))

    def test_a_removed_one_is_in_no_list_and_its_name_goes_on_from_its_number(self):
        self.store.write('s', 'r1', 'flow', whole('one'))
        self.assertEqual(self.store.write('s', 'r1', 'flow', whole(''))[0]['size'], 0)
        self.assertEqual((self.store.listed('s'), self.store.get('s', 'flow'), self.numbers()), ([], None, [2, 1]))
        seen = []
        self.store.write('s', 'r1', 'flow', lambda newest: seen.append(newest) or ('New', 'one'))
        self.assertEqual((seen, self.numbers()), ([None], [3, 2, 1]))

    def test_a_run_or_a_session_removed_takes_its_versions(self):
        self.store.write('s', 'r1', 'flow', whole('one'))
        self.run_row('s', 'r2', 1)
        self.store.write('s', 'r2', 'flow', whole('two'))
        self.change('DELETE FROM runs WHERE id=?', 'r2')
        self.assertEqual(self.numbers(), [1])
        self.change('DELETE FROM sessions WHERE id=?', 's')
        self.assertEqual(self.numbers(), [])


class WordsTests(unittest.TestCase):
    def make(self, args, newest=None):
        return drawing.asked(args, lambda: 'NONE')(newest)

    def refused(self, words, args, newest=None):
        with self.assertRaises(ToolError) as raised:
            self.make(args, newest)
        self.assertIn(words, str(raised.exception))

    NEWEST = {'title': 'Old', 'source': 'a\nb\na'}

    def test_the_forms_and_what_fits_none(self):
        self.assertIsNone(drawing.asked({'name': 'flow'}, str))
        self.assertEqual(self.make({'name': 'flow', 'source': 'x', 'title': ' A\n title '}), ('A title', 'x'))
        self.assertEqual(self.make({'name': 'flow', 'source': 'x'}, self.NEWEST), ('Old', 'x'))
        self.assertEqual(self.make({'name': 'flow', 'source': 'x', 'title': 'New'}, self.NEWEST), ('New', 'x'))
        self.assertEqual(self.make({'name': 'flow', 'old_text': 'b', 'new_text': 'c'}, self.NEWEST), ('Old', 'a\nc\na'))
        self.assertEqual(self.make({'name': 'flow', 'source': ' \n'}, self.NEWEST), ('Old', ''))
        for args in ({'title': 'T'}, {'old_text': 'a'}, {'new_text': 'a'}, {'source': 'x', 'old_text': 'a', 'new_text': 'b'},
                     {'title': 'T', 'old_text': 'b', 'new_text': 'c'}):
            with self.subTest(args=args):
                self.refused(drawing.FORMS, {'name': 'flow', **args}, self.NEWEST)
        self.refused('Diagram flow is new, so give its title too', {'name': 'flow', 'source': 'x'})
        self.refused('Diagram flow is new', {'name': 'flow', 'source': 'x', 'title': ' \n'})
        self.refused('NONE', {'name': 'flow', 'source': ''})
        self.refused('NONE', {'name': 'flow', 'old_text': 'a', 'new_text': 'b'})
        self.refused('old_text is empty', {'name': 'flow', 'old_text': '', 'new_text': 'b'}, self.NEWEST)
        self.refused('are the same', {'name': 'flow', 'old_text': 'b', 'new_text': 'b'}, self.NEWEST)
        self.refused(drawing.MISSING, {'name': 'flow', 'old_text': 'z', 'new_text': 'b'}, self.NEWEST)
        self.refused(drawing.TWICE.format(2, '1, 3'), {'name': 'flow', 'old_text': 'a', 'new_text': 'z'}, self.NEWEST)
        self.refused(drawing.EMPTY, {'name': 'flow', 'old_text': 'x', 'new_text': ' '}, {'title': 'T', 'source': 'x'})

    def test_a_name_s_form(self):
        for name in ('a', 'request-flow', 'a1-', 'a' * 64):
            self.assertTrue(drawing.is_name(name), name)
        for name in ('', 'A', 'Flow', '1a', '-a', 'a b', 'a_b', 'é', 'a\n', 'a' * 65, None):
            self.assertFalse(drawing.is_name(name), name)
            self.refused(drawing.NAME_FORM, {'name': name, 'source': 'x', 'title': 'T'})

    def test_a_long_title_is_cut_and_never_refused(self):
        title, _source = self.make({'name': 'flow', 'source': 'x', 'title': 'word ' * 100})
        self.assertEqual((len(title) <= 120, title[-1]), (True, '…'))

    def test_the_placeholder_the_policy_and_the_titles(self):
        placeholder = drawing.DrawDiagram()
        with self.assertRaisesRegex(ToolError, 'a tool of an agent\'s run alone'):
            placeholder.risk({'name': 'flow'}, ToolContext())
        self.assertEqual(check(policy_call(READ, tool=placeholder, kind='agent', can_ask=False, values=settings(),
                                           tool_calls=1000)), Allow(BY_OWN))
        refused = check(policy_call(READ, tool=placeholder, kind='agent', values=settings(), rules=[rule('r1', 'deny')]))
        self.assertEqual((type(refused), refused.code), (Refuse, DENY))
        self.assertEqual(Directory.tool(SimpleNamespace(tools=[]), drawing.NAME),
                         {'name': drawing.NAME, 'title': 'Draw a Diagram'})
        self.assertNotIn(drawing.NAME, presets.OWN_TOOLS)

    def test_the_line_a_person_reads(self):
        fields = {'activityType': drawing.TYPE, 'content': {'name': 'flow', 'version': 2, 'size': 9, 'title': 'The flow'}}
        self.assertEqual(run_words.diagram_written_words(fields), 'Diagram drawn, version 2: The flow')
        self.assertEqual(run_words.diagram_version_written(fields), ('flow', 2))
        fields['content']['size'] = 0
        self.assertEqual(run_words.diagram_written_words(fields), 'Diagram removed: The flow')
        self.assertIsNone(run_words.diagram_version_written(fields))
        self.assertIsNone(run_words.diagram_written_words({'activityType': documents.TYPE, 'content': {}}))

    def test_one_diagram_s_fault_is_said_in_the_words_of_many(self):
        error = {'reason': 'syntax', 'message': 'Expected an arrow.', 'line': 2, 'hint': 'Write a comma.'}
        for answer, said in (({'type': 'flowchart'}, ''), ({'error': {'reason': 'unavailable', 'message': ''}}, faults.UNDRAWN),
                             ({'error': {'reason': 'failed', 'message': ''}}, faults.THIS_UNCHECKED),
                             ({'error': error}, 'The diagram is faulty, and the person sees its source in place of a picture: '
                                                'line 2 of the diagram: Expected an arrow. Write a comma.\nMend it.')):
            self.assertEqual(faults.of_one('x', lambda _source, answer=answer: answer, 'Mend it.'), said)

    def test_the_words_given_after_a_plan_s_leave_the_document_s_own_as_they_were(self):
        rows = [{'name': 'flow', 'title': 'The flow', 'version': 2}]
        self.assertIsNone(drawing.noted(None, []))
        self.assertIsNone(drawing.kept([]))
        value = documents.noted(None, {'version': 1, 'text': 'Plan'}, own_note.Given('The document.'))
        made = drawing.noted(value, rows)
        self.assertEqual(made['content'], f'The document.\n\n{NAMED}\n- flow, version 2: The flow')
        self.assertEqual(made['diagrams'], rows)
        self.assertEqual(documents.words_in(made), documents.words_in(value))
        self.assertNotIn('end', value['document'])


class DiagramCase(DocumentCase):
    def drawn(self, task_id):
        return [event for event in self.stored_of(task_id, ev.ACTIVITY_SNAPSHOT) if event['activityType'] == drawing.TYPE]

    def said(self, task_id):
        starts = {event['toolCallId']: event['toolCallName'] for event in self.stored_of(task_id, ev.TOOL_CALL_START)}
        return [event['content'] for event in self.stored_of(task_id, ev.TOOL_CALL_RESULT)
                if starts[event['toolCallId']] == drawing.NAME]

    def each(self, *calls, **fields):
        """A run that makes `calls`, one in each turn: (its task, their results)."""
        task = self.run_agent(*([piece(calls=[one]), done()] for one in calls), [piece('Drawn.'), done()], **fields)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        return task, self.said(task['id'])

    def diagrams(self, session):
        return self.engine.session_diagrams({'contextId': session})['diagrams']

    def diagram(self, session, name='flow', **params):
        return self.engine.session_diagram({'contextId': session, 'name': name, **params})


class RunTests(DiagramCase):
    def test_drawn_revised_read_removed_and_drawn_again_over_a_restart(self):
        task, said = self.each(new(), draw(old_text='--> B', new_text='--> C'), draw(), draw(source='', title='No'), draw(),
                               draw(source=FLOW), new(title='Again'))
        session = task['contextId']
        none = 'There is no diagram named flow. The session has no named diagram.'
        self.assertEqual(said[:3], ['Diagram flow is kept as version 1.', 'Diagram flow is kept as version 2.',
                                    f'Diagram flow, version 2, "The flow":\n\n{SECOND}'])
        self.assertEqual(said[3], 'Diagram flow is removed.')
        self.assertIn(none, said[4])
        self.assertIn('Diagram flow is new, so give its title too', said[5])
        self.assertEqual(said[6], 'Diagram flow is kept as version 4.')
        names = self.offered(self.calls[0])
        self.assertEqual((names.count(drawing.NAME), plans.NAME in names), (1, True))
        starts = [event['toolCallId'] for event in self.stored_of(task['id'], ev.TOOL_CALL_START)]
        self.assertEqual([(event['messageId'], event['content']) for event in self.drawn(task['id'])], [
            ('diagram-flow', {'name': 'flow', 'title': title, 'version': version, 'size': size, 'callId': starts[at]})
            for version, title, size, at in ((1, 'The flow', len(FLOW), 0), (2, 'The flow', len(SECOND), 1),
                                             (3, 'The flow', 0, 3), (4, 'Again', len(FLOW), 6))])
        self.assertWellFormed(task['id'])
        self.restart()
        found, = self.diagrams(session)
        self.assertEqual((found['name'], found['title'], found['version']), ('flow', 'Again', 4))
        self.assertEqual([(row['version'], row['size'], row['title'], row['superseded'], row['taskId'], 'by' in row,
                           'source' in row) for row in found['versions']],
                         [(version, size, title, False, task['id'], False, False) for version, size, title in
                          ((4, len(FLOW), 'Again'), (3, 0, 'The flow'), (2, len(SECOND), 'The flow'), (1, len(FLOW), 'The flow'))])
        self.assertEqual(self.diagram(session)['diagram']['source'], FLOW)
        self.assertEqual(self.diagram(session, version=2)['diagram']['source'], SECOND)
        self.assertEqual(self.diagram(session)['versions'], found['versions'])

    def test_what_is_refused_writes_nothing_and_names_those_there_are(self):
        task, said = self.each(new(), new('parts'), draw('other'), draw('Flow', source=FLOW, title='T'),
                               draw('long', source='x' * 50_001, title='T'), draw(title='T'), draw(old_text='A', new_text='A'))
        for result, words in zip(said[2:], (
                'There is no diagram named other. The session\'s diagrams are: flow, parts.', drawing.NAME_FORM,
                'The source would be 50001 characters and 50001 bytes long; it may have at most 50000 characters and 65536 '
                'bytes. Nothing was written: make it shorter.', drawing.FORMS, 'are the same')):
            self.assertIn(words, result)
        self.assertEqual(len(self.drawn(task['id'])), 2)

    def test_a_source_is_bounded_by_its_bytes_too(self):
        most = 'é' * 32_768  # of two bytes each: as many as may be, and far fewer characters than may be
        task, said = self.each(new('most', source=most), new('over', source=most + 'x'), new('most', source=most[1:] + 'xyz'))
        self.assertNotIn('may have at most', said[0])
        for result, characters in ((said[1], 32_769), (said[2], 32_770)):
            self.assertIn(f'The source would be {characters} characters and 65537 bytes long; it may have at most 50000 characters and 65536 bytes.',
                          result)
        session = task['contextId']
        self.assertEqual([(each['name'], each['version']) for each in self.diagrams(session)], [('most', 1)])
        self.assertEqual(self.diagram(session, 'most')['diagram']['source'], most)

    def test_the_fifty_first_is_refused_in_words(self):
        calls = [new(f'd{number}', 'pie') for number in range(51)]
        self.renderer_gone()
        task = self.run_agent([piece(calls=calls), done()], [piece('Drawn.'), done()])
        self.assertIn(drawing.TOO_MANY, self.said(task['id'])[50])
        self.assertEqual(len(self.diagrams(task['contextId'])), 50)

    def renderer_gone(self):
        self.runtime.engine._diagrams.close()
        self.runtime.engine._diagrams = Renderer(['/bin/false'])
        self.addCleanup(lambda: self.runtime.engine._diagrams.close())

    def test_a_faulty_one_is_named_and_kept_and_the_same_again_makes_no_version_and_reads_the_same(self):
        task, said = self.each(new(source=FAULTY), new(source=FAULTY), draw(old_text=';', new_text=','))
        self.assertTrue(said[0].startswith('Diagram flow is kept as version 1.\n\nThe diagram is faulty, and the person sees its '
                                           'source in place of a picture: line 2 of the diagram: '), said[0])
        self.assertTrue(said[0].endswith('\nMend it with old_text and new_text.'))
        self.assertEqual(said[1:], [said[0], 'Diagram flow is kept as version 2.'])
        self.assertEqual(len(self.drawn(task['id'])), 2)

    def test_two_calls_of_one_reply_run_in_their_order(self):
        task = self.run_agent([piece(calls=[new(), draw(old_text='B', new_text='C'), draw(old_text='C', new_text='D')]), done()],
                              [piece('Drawn.'), done()])
        self.assertEqual(self.diagram(task['contextId'])['diagram']['source'], FLOW.replace('B', 'D'))

    def test_drawn_while_the_run_plans_and_refused_by_a_deny_rule(self):
        self.db.settings.set(PLAN_FIRST, True)
        task = self.run_agent([piece(calls=[planning(*FIRST), new()]), done()], [piece('The plan.'), done()])
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual(self.said(task['id']), ['Diagram flow is kept as version 1.'])
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], *rec.TERMINAL)
        self.db.settings.set(PLAN_FIRST, False)
        self.db.rules.add('tool', 'deny', tool=drawing.NAME)
        task, _said = self.each(new('other'), context_id=task['contextId'])
        self.assertEqual(self.drawn(task['id']), [])
        # Nor is a run told of what it may not read.
        self.assertNotIn(NAMED, json.dumps(self.calls[-1]['messages']))

    def test_a_turn_made_again_supersedes_its_versions(self):
        task, _said = self.each(new())
        session = task['contextId']
        self.made_again(session, [piece(calls=[draw()]), done()], [piece('None.'), done()])
        self.assertEqual(self.diagrams(session), [])
        found = self.diagram(session)
        self.assertEqual((found['diagram'], [row['superseded'] for row in found['versions']]), (None, [True]))
        self.assertTrue(self.diagram(session, version=1)['diagram']['superseded'])

    def test_the_calls_of_no_session_or_no_name_and_what_they_refuse(self):
        self.assertEqual(self.diagrams('no-such-session'), [])
        self.assertEqual(self.diagram('no-such-session'), {'diagram': None, 'versions': []})
        for bad in ({'contextId': 'x'}, {'contextId': 'x', 'name': 'flow', 'version': 0}):
            with self.assertRaises(EngineError):
                self.engine.session_diagram(bad)


class RunTestsOverSocket(engine_modes.OverSocket, RunTests):
    pass


class PlanTests(DiagramCase):
    BLOCK = '# Plan\n\n```diagram\nflow\n```\n\n- then\n  ```diagram\n  gone\n  ```\n'

    def test_write_plan_names_a_diagram_there_is_none_of_once(self):
        there = self.BLOCK.replace('gone', 'flow')
        task = self.run_agent([piece(calls=[new()]), done()], [piece(calls=[writing(self.BLOCK)]), done()],
                              [piece(calls=[writing(self.BLOCK + 'More.')]), done()], [piece(calls=[writing(there)]), done()],
                              [piece('Done.'), done()])
        said = [event['content'] for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT)][1:]
        self.assertTrue(said[0].endswith(f'\n\n{faults.FAULTY}\n{faults.NOT_NAMED.format("gone", "draw_diagram")}\n{documents.MEND}'), said[0])
        self.assertNotIn('gone', said[1] + said[2])
        # A document with neither blocks nor names asks nothing.
        self.assertEqual(faults.words('No block.', '', None, 'Mend.', named=lambda: 1 / 0), '')

    def test_a_document_that_names_them_stands_alone_and_an_unknown_name_stays(self):
        task, _said = self.each(new(), new(source=SECOND))
        names = named_diagrams.read(self.engine, task['contextId'], self.BLOCK)
        self.assertEqual(names, {'flow': named_diagrams.Shown('flow', 2, SECOND, 'The flow'), 'gone': None})
        self.assertEqual(named_diagrams.read(self.engine, task['contextId'], self.BLOCK, {'flow': 1})['flow'],
                         named_diagrams.Shown('flow', 1, FLOW, 'The flow', 2))
        self.assertEqual(named_diagrams.read(self.engine, task['contextId'], '```diagram\nNot a name!\n```'),
                         {'Not a name!': None})
        self.assertEqual(named_diagrams.standing(self.BLOCK, names),
                         self.BLOCK.replace('```diagram\nflow\n```', f'```mermaid\n{SECOND}\n```'))
        text = '  ~~~diagram\r\n  flow\r\n  ~~~\r\nEnd'
        self.assertEqual(named_diagrams.standing(text, names),
                         '  ```mermaid\r\n  flowchart LR\r\n    A --> C\r\n  ```\r\nEnd')

    def test_a_version_an_approval_names_is_kept_past_the_bound(self):
        task, _said = self.each(new())
        session, engine = task['contextId'], self.runtime.engine
        for number in range(diagram_store.MOST_VERSIONS - 1):
            engine.diagram_store.write(session, task['id'], 'flow', whole(f'{FLOW}{number}'))
        engine.run_store.approve_plan(session, {'at': 1.0, 'taskId': task['id'], 'text': 'x', 'diagrams': {'flow': 1}})
        self.assertEqual(self.engine.session_plan({'contextId': session})['approval']['diagrams'], {'flow': 1})
        self.each(draw(source=SECOND), context_id=session)
        kept = [row['version'] for row in self.diagram(session)['versions']]
        self.assertEqual((kept[0], kept[-2:], len(kept)), (51, [3, 1], diagram_store.MOST_VERSIONS))


class LaterRunTests(DiagramCase):
    def later(self, session):
        task = self.run_agent([piece('Fine.'), done()], prompt='Again.', context_id=session)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        return last_words(self.calls[-1])

    def test_told_the_names_and_titles_of_those_not_removed_and_nothing_where_there_are_none(self):
        task, _said = self.each(new(), new('parts', title='The parts'), new('gone'), draw('gone', source=''),
                                draw(source=SECOND))
        self.assertEqual(self.later(task['contextId']),
                         f'Again.\n\n{NAMED}\n- flow, version 2: The flow\n- parts, version 1: The parts')
        self.assertNotIn(SECOND, json.dumps(self.calls[-1]['messages'][-1]))
        task, _said = self.each(new(), draw(source=''))
        self.assertEqual(self.later(task['contextId']), 'Again.')

    def test_after_the_plan_document_s_words(self):
        task = self.run_agent([piece(calls=[writing('# Plan'), new()]), done()], [piece('Planned.'), done()])
        self.assertEqual(self.later(task['contextId']),
                         f'Again.\n\nThe plan document, version 1, stands above as you wrote it.\n\n{documents.NOT_THIS}\n\n{NAMED}\n- flow, version 1: The flow')


class CompactTests(CompactCase):
    def test_a_compact_names_them_and_a_later_request_says_the_same(self):
        tools = [*COMPACT_TOOLS, plans.NAME]
        task = self.agent('small', reading(1), [piece('Drawing. ' * 40, calls=[new()]), done()], reading(3),
                          [piece('Done.'), done()], tools=tools)
        session = task['contextId']
        value = self.summary_of(self.compact(session, summary()))
        words = f'{NAMED}\n- flow, version 1: The flow'
        self.assertEqual(value['diagrams'], {'diagrams': [{'name': 'flow', 'title': 'The flow', 'version': 1}], 'content': words})
        self.agent('small', [piece('Next.'), done()], tools=tools, prompt='Go on.', context_id=session)
        self.assertEqual(self.given()[1], summaries.note(SAID, diagrams=value['diagrams']))
        self.assertTrue(self.given()[1]['content'].endswith(f'\n\n{words}'))


class ChildTests(SubagentCase):
    def test_a_child_draws_into_its_parent_s_session_under_its_own_name(self):
        self.child('Task A.', answering(piece(calls=[new()]), done()), answering(piece('A.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='reader')]), done()],
                       [piece(calls=[wait('reader', seconds=30)]), done()],
                       [piece(calls=[draw(old_text='B', new_text='C')]), done()], [piece('Done.'), done()],
                       tools=['kit_read', plans.NAME, *subagents.NAMES])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertIn(drawing.NAME, [tool['function']['name'] for tool in self.asked['Task A.'][0]['tools']])
        found, = self.engine.session_diagrams({'contextId': task['contextId']})['diagrams']
        second, first = found['versions']
        self.assertEqual((first['by']['name'], first['taskId'], 'by' in second), ('reader', task['id'], False))
        written = [event for event in self.stored_of(task['id'], ev.ACTIVITY_SNAPSHOT) if event['activityType'] == drawing.TYPE]
        self.assertEqual([event['content'].get('by') for event in written], [first['by'], None])
        self.assertEqual(written[0]['subagentRunId'], first['by']['id'])


class ChatTests(LoopCase):
    def test_a_chat_is_not_offered_it(self):
        task = self.turn([piece(calls=[new()]), done()], [piece('Fine.'), done()])
        self.assertNotIn(drawing.NAME, [tool['function']['name'] for tool in self.calls[0]['tools']])
        self.assertEqual(self.engine.session_diagrams({'contextId': task['contextId']}), {'diagrams': []})


if __name__ == '__main__':
    unittest.main()
