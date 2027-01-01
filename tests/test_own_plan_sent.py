"""What is sent of an agent's own plan (step 25, WP-477), without widgets: the session's plan document once in all its runs, and a line while it stands in the conversation, whatever became of
it: passages changed, a rewrite, a version restored, a clearing, a restart, a summary by hand, by itself, before a run's first request and in its middle; no line that speaks of a text that
is not there; the note of a project's plan beside it; one section for a sub-agent; and what does not fit the model's context, of which the agent and the person are told. The model is
scripted; nothing is sent."""
import io
import re
import unittest
from unittest.mock import patch

from src import run_words
from src.agent import context as contexts
from src.agent import loop, own_note, own_plan, plan_first, subagents
from src.agent import plan as plans
from src.agent import plan_document as documents
from src.agent import summary as summaries
from src.cli import runner
from src.cli.output import Output
from src.engine import events as ev
from src.engine import records as rec
from src.settings_policy import PLAN_FIRST
from src.settings_registry import AUTOCOMPACT, MAX_OUTPUT
from src.tools.plan_looks import SESSION
from src.tools.types import PLAN_GIVEN, READ_RESULT
from test_agent_cost import CAPABLE, MOST
from test_agent_plan import FIRST, given_of, given_words, planning, steps
from test_agent_subagents import ON_PLAN, SubagentCase, pending, spawn, wait
from test_agent_summary import SAID, TOO_LONG, reading, summary
from test_chat_run import answering, broken, call, done, piece
from test_compact_run import CompactCase
from test_own_plan_seen import TOOLS, Seen
from test_plan_document import WHOLE, passage, writing
from test_project_note_sent import BEGINS, ON, NoteCase

NOT_THIS = documents.NOT_THIS
LINE = re.compile(r'The plan document, version (\d+)(?:(?! tokens long)[^\n])*? stands above(?: as you wrote it)?(?:, with the (?:passage|(\d) passages) you changed since)?\.')
PART_LINE = re.compile(r'The plan document, version (\d+)[^\n]*? tokens long, and you were not given all of it: its beginning[^\n]*? above(?:, with the (?:passage|(\d) passages) you changed since)?\.')
BEGINS_HERE = r'plan document, version {}\b[^\n]*? tokens long, so you are given its beginning'
SMALL = rec.target('a41d', 'small')
PART_SAID = 'The plan is too long to be given to this model whole. The agent was given a part of it.'


def plan(tokens, name='Move the store'):
    """A plan of about so many tokens, in parts of about 200."""
    made, number = f'# {name}\n\nGoal: one store for both.\n\n', 0
    while len(made) < tokens * 4:
        number += 1
        made += f'## Part {number}\n\n' + f'What part {number} does, said in a line of its own.\n' * 16 + '\n'
    return made[:tokens * 4].rstrip() + '\n'


def flat(request):
    """What a request says, in its order: each message's words, and the text each of its calls writes."""
    said = []
    for message in request['messages']:
        said.append(str(message.get('content') or ''))
        said += [str(each['function']['arguments'].get('content') or '') for each in message.get('tool_calls') or ()]
    return said


def held(request, text):
    return sum(each.count(text) for each in flat(request))


class SentCase(Seen, CompactCase):
    """A session whose model has a context of 131,072 tokens; each run does what it is told (`Seen.does`), and every request is looked at."""
    context_length = 131072

    def setUp(self):
        super().setUp()
        self.kept(self.context_length)
        self.texts = {}

    def worked_on(self, session, *acts, **fields):
        """The next run of a session: (its task, its requests)."""
        start = len(self.calls)
        task = self.does(*acts, context_id=session, target=SMALL, **fields)
        sent = self.calls[start:]
        session = task['contextId']
        for row in self.db.runs.plan_document_versions(session):
            self.texts.setdefault(row['version'], (self.db.runs.plan_document(session, row['version']) or {}).get('text') or '')
        for request in sent:
            self.assertLinesHold(request)
        return task, sent

    def assertLinesHold(self, request):
        """No line says that a text stands above which does not, or its beginning: that version's, or the one before so many passages."""
        above = ''
        for each in flat(request):
            for form, stands in ((LINE, lambda number, before: self.texts[number] in before), (PART_LINE, lambda number, before: re.search(BEGINS_HERE.format(number), before))):
                for found in form.finditer(each):
                    version, passages = int(found[1]), int(found[2] or (1 if 'the passage' in found[0] else 0))
                    self.assertTrue(any(stands(number, above + each[:found.start()]) for number in (version, version - passages)), found[0])
            above += f'\n{each}'

    def note(self, task):
        """The one note of its own plan that a run was given."""
        value, = given_of(self, task['id'])
        return value

    @staticmethod
    def count(form, request):
        return sum(len(form.findall(each)) for each in flat(request))

    def lines(self, request):
        return [found[0] for each in flat(request) for found in LINE.finditer(each)]


class OnceTests(SentCase):
    def test_ten_runs_of_a_session_whose_plan_does_not_change_hold_its_text_once(self):
        text = plan(4000)
        first, _sent = self.worked_on(None, [writing(text)])
        session, before = first['contextId'], None
        for number in range(2, 11):
            task, sent = self.worked_on(session, [call('kit_read', key='a')])
            for request in sent:
                self.assertEqual(held(request, text), 1)
                self.assertEqual(held(request, NOT_THIS), number - 1)  # each run's task has beside it what to do with the plan
                if before is not None:
                    self.assertEqual(request['messages'][:len(before)], before)
                before = request['messages']
            value = self.note(task)
            self.assertEqual(value['document']['sent'], own_note.LINE)
            self.assertEqual(value['content'], f'The plan document, version 1, stands above as you wrote it.\n\n{NOT_THIS}')
            self.assertNotIn(PLAN_GIVEN, value)
        self.assertEqual(len(self.lines(sent[-1])), 9)
        rests, = value['document']['restsOn']
        self.assertEqual(rests, self.stored_of(first['id'], ev.TOOL_CALL_RESULT)[0]['toolCallId'])
        self.assertWellFormed(task['id'])
        # It stands all the while as seen: a whole new one is written at once.
        task, _sent = self.worked_on(session, [writing(WHOLE)])
        self.assertEqual(self.said(task), [documents.KEPT.format(2)])

    def test_passages_are_named_up_to_a_number_and_the_next_has_the_newest_text_given_once_more(self):
        text, stores = plan(1200), ['one store', *(f'{number} stores' for number in range(2, own_note.PASSAGES + 2))]
        session = self.worked_on(None, [writing(text)])[0]['contextId']
        changes = [[passage(before, after)] for before, after in zip(stores, stores[1:])]
        said = []
        for acts in (*changes[:2], [], *changes[2:], [], [writing(plan(1000, 'Another'))], []):
            task, sent = self.worked_on(session, *([acts] if acts else []))
            value = self.note(task)
            said.append((value['document']['version'], value['document'].get('sent'), self.lines(sent[0])[-1] if value['document'].get('sent') else ''))
        line, last = 'The plan document, version {0}, stands above{1}.', own_note.PASSAGES + 1
        since = ' as you wrote it, with the {0} passages you changed since'.format
        self.assertEqual(said, [(1, 'line', line.format(1, ' as you wrote it')), (2, 'line', line.format(2, ' as you wrote it, with the passage you changed since')),
                                *((number, 'line', line.format(number, since(number - 1))) for number in (3, *range(3, last))),
                                (last, None, ''), (last, 'line', line.format(last, '')), (last + 1, 'line', line.format(last + 1, ' as you wrote it'))])
        for version in (1, last, last + 1):
            self.assertEqual(held(sent[0], self.texts[version]), 1, version)

    def test_restored_it_is_given_once_cleared_it_is_not_and_a_restart_changes_nothing(self):
        text = plan(1000)
        session = self.worked_on(None, [writing(text)])[0]['contextId']
        self.worked_on(session, [writing(WHOLE)])
        self.assertEqual(self.engine.restore_plan_document({'contextId': session, 'version': 1}), {'version': 3})
        task, sent = self.worked_on(session)
        self.assertEqual(self.note(task)['content'], f'The session\'s plan document, version 3, written in an earlier run:\n{text}\n\n{NOT_THIS}')
        self.assertEqual(self.note(task)[PLAN_GIVEN], [own_plan.whole(SESSION, 3, text)])
        self.restart()
        task, sent = self.worked_on(session)
        self.assertEqual(self.note(task)['content'], f'The plan document, version 3, stands above.\n\n{NOT_THIS}')
        self.assertEqual(held(sent[0], text), 2)  # as it was written, and as it was restored
        self.engine.clear_plan_document({'contextId': session})
        task, sent = self.worked_on(session)
        self.assertEqual(given_of(self, task['id']), [])
        self.assertEqual(len(self.lines(sent[0])), 2)  # of the earlier runs, which still hold

    def test_the_first_run_that_is_given_the_plan_reads_word_for_word_what_it_did(self):
        session = self.kept_by_the_store(WHOLE, target=SMALL)
        self.does([planning(*FIRST)], context_id=session, target=SMALL, tools=[plans.NAME, 'kit_read'])
        self.db.runs.write_plan_document(session, self.engine.list_tasks({'contextId': session})['tasks'][0]['id'], lambda _newest: f'{WHOLE}More.\n')
        self.texts[2] = f'{WHOLE}More.\n'
        task, (request,) = self.worked_on(session)
        words = f'{given_words(FIRST)}\n\nThe session\'s plan document, version 2, written in an earlier run:\n{WHOLE}More.\n\n\n{NOT_THIS}'
        self.assertEqual(request['messages'][-1]['content'], f'Again.\n\n{words}')
        self.assertEqual(set(self.note(task)), {'plan', 'taskId', 'done', 'count', 'content', 'document', PLAN_GIVEN})
        self.assertEqual(self.note(task)['document'], {'version': 2, 'title': 'Tidy the notes', 'start': len(given_words(FIRST)) + 2})
        # The steps are given whole in each run, as ever.
        self.assertIn(given_words(FIRST), self.note(self.worked_on(session)[0])['content'])

    def test_a_session_of_an_older_build_is_given_it_once_more_and_then_no_more(self):
        text = plan(1000)
        with patch.object(own_plan, 'wrote', lambda *_given: {}):
            session = self.does([writing(text)], target=SMALL)['contextId']
        old = {'document': {'version': 1, 'title': 'Move the store', 'start': 0}, 'content': f'{documents.GIVEN.format(1, "")}\n{text}\n\n{NOT_THIS}'}
        emit = loop.AgentKind._emit_given
        with patch.object(loop.AgentKind, '_emit_given', staticmethod(lambda context, _value, _held: emit(context, dict(old), {}))):
            for _time in range(2):
                self.does(context_id=session, target=SMALL)
        for number, sent_as in ((4, None), (4, own_note.LINE), (4, own_note.LINE)):
            task, sent = self.worked_on(session)
            self.assertEqual((held(sent[0], text), self.note(task)['document'].get('sent')), (number, sent_as))

    def test_an_answer_that_was_approved_as_the_plan_stands_as_it_was_written(self):
        self.db.settings.set(PLAN_FIRST, True)
        text = plan(1000)
        self.script += [answering(piece(text), done()), answering(piece('Done.'), done())]
        task = self.reach(self.sent(loop.send_params('Do it.', SMALL, tools=TOOLS))['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.reach(self.respond(task['id'], plan_first.APPROVE)['id'], *rec.TERMINAL)
        later, sent = self.worked_on(task['contextId'])
        self.assertTrue(self.note(later)['content'].startswith('The plan document, version 1, approved by the person, stands above as you wrote it.'))
        self.assertEqual(held(sent[0], text.strip()), 1)

    def test_one_too_long_is_given_by_its_beginning_once_and_read_by_a_section(self):
        text = plan(20000)  # a result has 16,384 here
        session = self.kept_by_the_store(text, target=SMALL)
        task, sent = self.worked_on(session, [call(READ_RESULT, result={'ref': 'text#1'}, section='Part 7')])
        value = self.note(task)
        self.assertEqual((value['document']['sent'], value[PLAN_GIVEN][0]['document']['from']), (own_note.PART, 0))
        self.assertIn('  - "Part 7": ~', value['content'])
        self.assertIn('What part 7 does', self.said(task, READ_RESULT)[0])
        self.assertEqual(run_words.plan_short_words({'name': ev.PLAN_GIVEN, 'value': value}),
                         PART_SAID)
        later, sent = self.worked_on(session, [writing(WHOLE)])
        self.assertIn('you were not given all of it: its beginning and the list of its sections stand above. To read a section: read_result', self.note(later)['content'])
        self.assertEqual(held(sent[0], '  - "Part 7": ~'), 1)
        self.assertEqual(run_words.plan_short_words({'name': ev.PLAN_GIVEN, 'value': self.note(later)}), PART_SAID)
        self.assertIn(f'Nothing was written: version 1 of the plan document is ~{len(text) // 4 + 1:,} tokens long'[:60], self.said(later)[0])


class SummaryTests(SentCase):
    def test_a_compact_by_hand_keeps_the_text_once_and_the_lines_after_it_hold(self):
        text = plan(1000)
        session = self.worked_on(None, [writing(text)], reading_acts(1))[0]['contextId']
        for share, runs in ((0, 1), (30, 2)):
            self.worked_on(session, reading_acts(2))
            self.worked_on(session, [call('kit_read', key='a')])
            made = self.summary_of(self.compact(session, summary(), share=share))
            with self.subTest(share=share, runs=len(made['runs'])):
                self.assertTrue(made['document']['content'].endswith(text))
                task, sent = self.worked_on(session, [call('kit_read', key='b')])
                for request in sent:
                    self.assertEqual(held(request, text), 1)
                self.assertEqual(self.note(task)['content'].split('\n\n')[0], 'The plan document, version 1, stands above.')
                self.assertEqual(self.note(task)['document']['restsOn'], [f'{ev.SUMMARY}:1'])
        self.assertGreater(len(self.lines(sent[0])), 1)

    def test_a_compact_that_leaves_the_text_where_it_is_does_not_keep_it_beside(self):
        session = self.worked_on(None, reading_acts(1), reading_acts(2))[0]['contextId']
        text = plan(600)
        self.worked_on(session, [writing(text)])
        made = self.summary_of(self.compact(session, summary(), share=60))
        self.assertNotIn('document', made)
        task, sent = self.worked_on(session)
        self.assertEqual((held(sent[0], text), held(sent[0], SAID)), (1, 1))
        self.assertIn('as you wrote it', self.note(task)['content'])

    def test_a_line_of_an_older_run_goes_with_the_text_it_spoke_of(self):
        """Version 1 is taken in, and version 2, which stands in its run, is not kept beside it: the line on version 1 is sent no more."""
        session = self.worked_on(None, [writing(plan(1000))], reading_acts(1))[0]['contextId']
        self.worked_on(session, [planning(*FIRST)])
        self.worked_on(session, [writing(WHOLE)])
        self.assertEqual(len(self.lines(self.calls[-1])), 2)
        made = self.summary_of(self.compact(session, summary(), share=25))
        self.assertNotIn('document', made)
        task, sent = self.worked_on(session)
        self.assertEqual([int(LINE.match(each)[1]) for each in self.lines(sent[0])], [2])
        self.assertNotIn(self.texts[1], str(flat(sent[0])))
        self.assertEqual(held(sent[0], NOT_THIS), 1)  # its own: what the two before were told went with their lines
        # The steps of a note that loses its line stay.
        self.assertEqual(held(sent[0], given_words(FIRST)), 2 - (given_words(FIRST) not in self.note(task)['content']))

    def test_a_line_that_rests_on_a_summary_with_the_text_goes_where_the_next_has_its_beginning_alone(self):
        text = plan(4000)
        session = self.worked_on(None, [writing(text)], reading_acts(1))[0]['contextId']
        self.assertNotIn('sent', self.summary_of(self.compact(session, summary()))['document'])
        self.worked_on(session, reading_acts(2))
        self.kept(16384)  # a result has 2,048 here
        before, sent = self.worked_on(session)
        self.assertEqual([self.count(each, sent[0]) for each in (LINE, PART_LINE)], [2, 0])
        made = self.summary_of(self.compact(session, summary(), share=10))
        self.assertEqual((made['document']['sent'], before['id'] in made['runs'], made['taskId'] == before['id']), (own_note.PART, False, False))
        task, sent = self.worked_on(session)
        # What the run before said of it is sent no more, and this one's own goes by what there is.
        self.assertEqual([self.count(each, sent[0]) for each in (LINE, PART_LINE)], [0, 1])
        self.assertEqual((held(sent[0], text), self.note(task)['document']['restsOn']), (0, [f'{ev.SUMMARY}:1:part']))

    def test_in_the_middle_of_a_run_the_summary_has_the_text_its_line_spoke_of(self):
        text = plan(1000)
        session = self.worked_on(None, [writing(text)])[0]['contextId']
        self.script += [*(answering(*reading(number)) for number in range(1, 7)), broken(message=TOO_LONG), answering(*summary()),
                        answering(piece('Next.', calls=[passage('one store', 'two stores')]), done()), answering(piece('Done.'), done())]
        start = len(self.calls)
        task = self.run_agent(context_id=session, prompt='Again.', tools=TOOLS, target=SMALL)
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.closing(task['id']))
        value, = self.summaries(task['id'])
        self.assertTrue(value['document']['content'].endswith(text))
        self.assertEqual(value[PLAN_GIVEN], [own_plan.whole(SESSION, 1, text)])
        self.assertEqual(self.note(task)['document']['sent'], own_note.LINE)
        for request in (self.calls[start], *self.calls[-2:]):
            self.assertEqual(held(request, text), 1)
            self.assertLinesHold(request)
        later, sent = self.worked_on(session)
        self.assertEqual(self.note(later)['content'].split('\n\n')[0], 'The plan document, version 2, stands above, with the passage you changed since.')

    def test_cleared_after_a_summary_no_line_speaks_of_it(self):
        text = plan(1000)
        session = self.worked_on(None, [writing(text)])[0]['contextId']
        self.compact(session, summary())
        task, sent = self.worked_on(session, [writing('')], [call('kit_read', key='a')])
        self.assertEqual([len(self.lines(request)) for request in sent], [1, 0, 0])
        self.assertEqual([held(request, text) for request in sent], [1, 0, 0])
        self.assertEqual([message['content'] for message in sent[1]['messages'] if message['role'] == 'user'][-1], 'Again.')

    def test_by_itself_before_the_first_request_the_note_is_made_after_it(self):
        text = plan(1000)
        self.kept(8192)
        session = self.worked_on(None, [writing(text)], *(reading_acts(number, 8000) for number in range(1, 4)), tools=['kit_read', plans.NAME])[0]['contextId']
        self.db.settings.set(AUTOCOMPACT, True)
        self.script += [answering(*summary()), answering(piece('Done.'), done())]
        start = len(self.calls)
        task = self.run_agent(context_id=session, prompt='Again. ' + 'x' * 3200, tools=['kit_read', plans.NAME], target=SMALL)
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.closing(task['id']))
        names = [event['name'] for event in self.stored_of(task['id'], ev.CUSTOM) if event['name'] in (ev.SUMMARY, ev.PLAN_GIVEN)]
        self.assertEqual(names, [ev.SUMMARY, ev.PLAN_GIVEN])
        self.assertEqual(self.calls[start]['messages'][0]['content'], summaries.OUTLINE)
        self.assertEqual(held(self.calls[-1], text), 1)
        self.assertEqual(self.note(task)['content'].split('\n\n')[0], 'The plan document, version 1, stands above.')


def reading_acts(number, size=4000):
    """A call whose result is long."""
    return [call('kit_read', key=f'k{number}' + 'x' * size)]


class TwoPlansTests(NoteCase):
    LONG = plan(4000)

    def long_plans(self, context):
        self.db.runs.write_plan_document(context, self.run_on(context, [piece('Hello.'), done()], tools=('kit_read', plans.NAME))['id'], lambda _newest: self.LONG)

    def test_a_session_s_plan_and_a_project_s_share_the_room(self):
        self.kept(32768)
        self.put_text(self.one, plan(12000, 'The project'))
        context = self.on()
        self.long_plans(context)
        task = self.is_done(self.run_on(context, [piece('Done.'), done()], tools=(*ON, plans.NAME, READ_RESULT)))
        own, = given_of(self, task['id'])
        self.assertIn(self.LONG, own['content'])
        value = self.noted(task)
        self.assertAlmostEqual(value['room']['ownPlan'], contexts.estimate([{'role': 'user', 'content': own['content']}]), delta=16)
        self.assertLessEqual(value['room']['ownPlan'] + value['tokens'], 32768 * 3 // 16 + 64)
        said = next(message['content'] for message in self.calls[-1]['messages'] if message['content'].startswith('Do it.\n\nThe session'))
        self.assertLess(said.index(self.LONG), said.index(BEGINS))
        self.assertNotIn(6, value['rows'])  # the whole of it

    def test_a_planner_s_model_and_the_one_that_goes_on_have_it_by_the_smaller_context(self):
        self.extra['plans'] = {'capabilities': CAPABLE, 'context_length': MOST, 'parameters': 'num_ctx                        131072'}
        self.db.settings.bind_role('planner', 'a41d', 'plans')
        self.kept(16384)
        context = self.on()
        self.long_plans(context)
        self.db.settings.set(PLAN_FIRST, True)
        task = self.run_on(context, [piece(calls=[planning(*FIRST)]), done()], [piece('The plan.'), done()], tools=('kit_read', plans.NAME, READ_RESULT))
        self.assertEqual((task['status']['state'], self.calls[0]['model']), (rec.INPUT_REQUIRED, 'plans'))
        self.assertEqual(given_of(self, task['id'])[0]['document']['sent'], own_note.PART)


class ChildTests(SubagentCase):
    TEXT = '# Plan\n\nGoal: one list.\n\n## Look\n\nRead <b>all</b> & more.\n\n## Write\n\nWrite it.\n'

    def setUp(self):
        self.read: list = []  # what each child was asked
        super().setUp()

    def answer(self, host=None, **kwargs):
        messages = kwargs.get('messages') or []
        if messages and subagents.CHILD in str(messages[0].get('content')):
            self.read.append(messages[1]['content'])
            return iter([piece('Looked.'), done()])
        return super().answer(host, **kwargs)

    def go(self, *calls, **fields):
        self.script += [answering(piece(calls=[writing(self.TEXT)]), done()), answering(piece(calls=list(calls)), done())]
        self.script += [answering(piece(calls=[wait(seconds=30)]), done()), answering(piece('Done.'), done())] if fields.pop('waits', True) else [answering(piece('Done.'), done())]
        return self.run_agent(tools=[*ON_PLAN, READ_RESULT], **fields)

    def test_one_section_is_handed_with_the_list_and_its_record_keeps_the_heading(self):
        task = self.go(spawn('Task A.', name='a', plan=['Look'], plan_section='look'))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        words = self.read[0].split('\n\n', 1)[1]
        self.assertTrue(words.startswith(f'{plans.STARTED}\n{plans.compact(pending("Look"))}\n\nThe section "Look" of the session\'s plan document, version 1, follows. The document is the plan of '
                                         'the agent that started you: you cannot change it.\n## Look\n\nRead <b>all</b> & more.\n\nIts sections, each'))
        self.assertIn('  - "Write": ~', words)
        self.assertNotIn('Write it.', words)
        child_id = self.child_id(task['id'], 'a')
        value, = [event['value'] for _s, event in self.stored(task['id']) if plans.is_given(event, child_id)]
        self.assertEqual((value['document']['sent'], run_words.plan_short_words({'name': ev.PLAN_GIVEN, 'value': value})), (own_note.SECTION, None))
        ours = self.ours(self.started(task['id'])[0])
        self.assertEqual((ours[subagents.KEY]['planDocument'], ours[subagents.KEY]['planSection']), (1, 'look'))

    def test_a_heading_that_is_not_there_is_refused_before_anything_starts(self):
        task = self.go(spawn('Task A.', plan_document=True, plan_section='Test it'), waits=False)
        said, = self.results_of(task['id'], subagents.SPAWN)
        self.assertIn('The plan document has no section "Test it". What follows lists its sections.\n- "Plan"', said)
        self.assertIn('  - "Write"', said)
        self.assertEqual(self.started(task['id']), [])


class NoRoomTests(SentCase):
    context_length = 4096

    def test_tureen_run_says_it_of_a_sub_agent_after_its_name(self):
        err = io.StringIO()
        shown = runner.Steps(Output(io.StringIO(), err), {}, False)
        given = ev.custom(ev.PLAN_GIVEN, {'document': {'version': 1, 'title': '<b>T</b>', 'start': 0, 'sent': own_note.PART}, 'content': 'Words.'})
        whole = ev.custom(ev.PLAN_GIVEN, {'document': {'version': 1, 'title': 'T', 'start': 0}, 'content': 'Words.'})
        for event in (whole, given, ev.subagent_started('t-a', 'a', parent_tool_call_id='c1', metadata=ev.tureen_metadata(agent={'name': 'a', 'number': 1})),
                      {**whole, 'subagentRunId': 't-a'}, {**given, 'subagentRunId': 't-a'}):
            shown.take(event['type'], event, {})
        self.assertEqual(err.getvalue().splitlines(), [f'tureen: {PART_SAID}', f'tureen: a: {PART_SAID}'])

    def test_steps_left_out_of_one_summary_are_left_out_of_the_next(self):
        """What the second takes in is measured as the first is sent, with the one sentence, and not as if the steps were in it."""
        self.db.settings.set(MAX_OUTPUT, 600)
        many, tools = [(f'Step {number}: ' + 'do a part of it ' * 29 + 'now', 'pending') for number in range(50)], ['kit_read', plans.NAME, READ_RESULT]
        self.kept(131072)
        session = self.does([planning(*many)], target=SMALL, tools=tools)['contextId']
        self.kept(4096)
        self.script.append(answering(*summary()))
        first = self.summaries(self.worked_on(session, [call('kit_read', key='a')], tools=tools)[0]['id'])[0]
        self.worked_on(session, reading_acts(1, 2000), reading_acts(2, 2000), tools=tools)
        second = self.summary_of(self.compact(session, summary()))
        name = plans.SUMMARISED_NAMED.format(50)
        for made in (first, second):
            self.assertTrue(made['planLeft'].startswith(f'{name}, is ~'), made['planLeft'])
            self.assertEqual(len(made['plan']['plan']), 50)
        task, (request,) = self.worked_on(session, tools=tools)
        words = '\n'.join(flat(request))
        self.assertEqual((words.count(name), words.count('Step 1: do a part of it')), (1, 0))
        size, own = contexts.estimate(request['messages'], request['tools']), contexts.estimate([{'role': 'user', 'content': f'Again.\n\n{self.note(task)["content"]}'}])
        self.assertAlmostEqual(second['tokens']['after'], size - own, delta=16)
        self.assertLess(size, 4096 - 600)

    def test_at_4096_tokens_what_does_not_fit_is_said_to_the_agent_and_to_the_person_and_nothing_is_lost(self):
        self.db.settings.set(MAX_OUTPUT, 600)
        text, many = plan(16384), [(f'Step {number}: ' + 'do a part of it ' * 29 + 'now', 'pending') for number in range(50)]
        for reads in (True, False):
            with self.subTest(reads=reads):
                tools = TOOLS if reads else [plans.NAME]
                self.kept(131072)
                session = self.does([planning(*many)], target=SMALL, tools=tools)['contextId']
                self.db.runs.write_plan_document(session, self.engine.list_tasks({'contextId': session})['tasks'][0]['id'], lambda _newest: text)
                self.kept(4096)
                self.script += [answering(*summary()), *self.acting([writing(WHOLE)], [planning(*FIRST)])]
                task = self.run_agent(context_id=session, prompt='Again. ' + 'word ' * 500, tools=tools, target=SMALL)
                self.script.clear()
                self.assertEqual(task['status']['state'], rec.COMPLETED, self.closing(task['id']))
                value = self.note(task)
                how = 'read what you need of it with read_result {"result": {"ref": "text#' if reads else 'this run cannot read it, so if you need it, say so to the user.'
                self.assertEqual(value['content'].count(f'does not fit this model\'s context: {how}'), 1, value['content'])
                self.assertEqual((value['stepsSent'], value['document']['sent'], len(value['plan']['plan'])), (own_note.NONE, own_note.PART_LINE, 50))
                self.assertNotIn('{{', value['content'].replace(NOT_THIS, ''))
                self.assertIn('Nothing was written: version 1', self.said(task)[0])
                self.assertIn('Nothing was changed: your plan has 50 steps', self.said(task, plans.NAME)[0])
                self.assertEqual(self.text_of(session), text)
                said = f'{PART_SAID} The steps of the plan did not fit this model’s context. The agent was given none of them.'
                self.assertEqual(self.engine.session_plan({'contextId': session})['plan']['steps'], steps(*many))
                self.assertIn(said, run_words.summary_words(self.summaries(task['id'])[0]).replace('\n', ' '))
                self.assertEqual(runner.note_text({'type': ev.CUSTOM, 'name': ev.PLAN_GIVEN, 'value': value}), said)


if __name__ == '__main__':
    unittest.main()
