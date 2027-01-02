"""The plan document in later runs, sub-agents and summaries (step 14, WP-334), without widgets: what a later run's first
agent is given of the checklist and the document, by what the session has of each, approved or changed since, in words
written out here (but the line on what to do, held by its facts) and the same in every request of the run; cleared with
empty content, and what that means to a run that plans first; a document too long for one result given by its beginning, with a handle that
`read_result` reads in parts, and in a small context
no larger a first request; handed to a sub-agent whole or by its beginning, with its own first plan and without, and refused in
words; kept by a summary of the run's first agent and of a sub-agent's. The model is scripted; nothing is sent."""
import json
import re
import unittest

from src.agent import loop, own_note, own_plan
from src.agent import plan as plans
from src.agent import plan_document as documents
from src.agent import plan_first, subagents
from src.agent import summary as summaries
from src.engine import events as ev
from src.engine import records as rec
from src.settings_registry import MAX_OUTPUT, MAX_RESULT
from src.tools.types import PLAN_GIVEN, READ_RESULT
from test_agent_plan import FIRST, SECOND, THIRD, given_of, given_words, planning, times
from test_agent_subagents import ON_PLAN, SubagentCase, pending, spawn, spawn_recipe, wait
from test_agent_summary import SAID, TOO_LONG, SummaryCase, reading, summary
from test_chat_run import answering, broken, call, done, piece
from test_plan_document import SECOND as CHANGED
from test_plan_document import WHOLE, DocumentCase, passage, writing
from test_plan_approval import ApprovalCase

NOT_THIS = documents.NOT_THIS
READS = 'read_result {"result": {"ref": "text#1"}} reads it a page at a time, and {{text#1}} puts it into a later call\'s text.'
# 200 lines told apart by their numbers, about 8 KB.
LONG = '# Long\n\n' + ''.join(f'Line {number:03d} of the plan, and what it says.\n' for number in range(200))
TOOLS = ['kit_read', READ_RESULT, plans.NAME]
STANDS = 'The plan document, version {0}{1}, stands above as you wrote it.'


def given_document(version, text, approved=''):
    """A later run's words of the document, written out."""
    return f'The session\'s plan document, version {version}, written in an earlier run{approved}:\n{text}\n\n{NOT_THIS}'


def given_part(name, text, most):
    """The words of a document of which a note gives the beginning and the list of its sections, by how it is called and the bytes of one result."""
    return own_note.document(own_note.Document(1, text, '', '', name, lambda: {'handle': 'text#1'}), own_note.Room(most, lambda _text: True)).words


def last_words(request):
    return [message['content'] for message in request['messages'] if message['role'] == 'user'][-1]


class LaterRunTests(DocumentCase):
    def first(self, *calls, **fields):
        return self.run_agent([piece('Planning.', calls=list(calls)), done()], [piece('Later.'), done()], **fields)

    def later(self, session, *replies, prompt='Again.', **fields):
        start = len(self.calls)
        task = self.run_agent(*replies or ([piece('Fine.'), done()],), prompt=prompt, context_id=session, **fields)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        return task, self.calls[start:]

    def test_no_document_is_word_for_word_as_before_and_neither_is_nothing(self):
        first = self.first(planning(*FIRST))
        task, (request,) = self.later(first['contextId'])
        self.assertEqual(last_words(request), 'Again.\n\n' + (
            'Your plan as you last wrote it with update_plan, in an earlier run of this session:\n'
            '{"plan":[{"step":"Read the notes","status":"in_progress"},{"step":"' + FIRST[1][0] + '","status":"pending"}]}\n'
            'Steps not completed: 2 of 2.'))
        self.assertEqual(set(given_of(self, task['id'])[0]), {'plan', 'taskId', 'done', 'count', 'content', PLAN_GIVEN})
        first = self.first(call('kit_read', key='a'))
        task, (request,) = self.later(first['contextId'])
        self.assertEqual((last_words(request), given_of(self, task['id'])), ('Again.', []))

    def test_a_document_alone_stands_above_and_the_next_run_goes_on_from_it_the_same_in_every_request(self):
        first = self.first(writing(WHOLE))
        # Written in this run only: its own requests hold no note.
        self.assertEqual(given_of(self, first['id']), [])
        task, sent = self.later(first['contextId'], [piece(calls=[call('kit_read', key='a')]), done()],
                                [piece(calls=[passage('one list', 'two lists')]), done()], [piece('Done.'), done()])
        words = f'{STANDS.format(1, "")}\n\n{NOT_THIS}'
        self.assertEqual([last_words(request) for request in sent], [f'Again.\n\n{words}'] * 3)
        for one, other in zip(sent, sent[1:]):
            self.assertEqual(other['messages'][:len(one['messages'])], one['messages'])
        value, = given_of(self, task['id'])
        wrote = self.stored_of(first['id'], ev.TOOL_CALL_RESULT)[0]['toolCallId']
        self.assertEqual(value, {'document': {'version': 1, 'title': 'Tidy the notes', 'start': 0, 'sent': own_note.LINE, 'restsOn': [wrote]}, 'content': words})
        self.assertEqual(self.document(first['contextId'])['document']['text'], CHANGED)
        # The run after it is told what it left, and what to do with it.
        _task, (request,) = self.later(first['contextId'], prompt='Once more.')
        self.assertEqual(last_words(request), f'Once more.\n\nThe plan document, version 2, stands above as you wrote it, with the passage you changed since.\n\n{NOT_THIS}')
        self.assertWellFormed(task['id'])

    def test_a_document_follows_a_checklist_with_a_step_left(self):
        first = self.first(planning(*SECOND), writing(WHOLE))
        task, (request,) = self.later(first['contextId'])
        checklist = given_words(SECOND)
        self.assertEqual(last_words(request), f'Again.\n\n{checklist}\n\n{STANDS.format(1, "")}\n\n{NOT_THIS}')
        value, = given_of(self, task['id'])
        self.assertEqual((value['document']['start'], value['taskId'], value['done']), (len(checklist) + 2, first['id'], 1))

    def test_a_checklist_completed_names_the_document_in_one_line_with_its_handle(self):
        first = self.first(planning(*THIRD), writing(WHOLE))
        task, (request,) = self.later(first['contextId'])
        line = ('The session\'s plan document, version 1, written in an earlier run, is "Tidy the notes"; the steps of its '
                f'checklist are all completed. It is kept as text#1. {READS} {NOT_THIS}')
        self.assertEqual(last_words(request), f'Again.\n\n{line}')
        self.assertNotIn('\n', line)
        value, = given_of(self, task['id'])
        self.assertNotIn('plan', value)
        self.assertIs(value['document']['finished'], True)

    def test_both_forms_end_with_what_to_do_where_the_run_may_write_and_neither_where_it_may_not(self):
        document = {'version': 1, 'text': WHOLE}
        for finished, made in ((False, lambda last: documents.noted(None, document, own_note.Given('Its words.'), last)),
                               (True, lambda last: documents.finished(None, document, 'Its words.', None, last))):
            with self.subTest(finished=finished):
                may, may_not = (made(last)['content'] for last in (NOT_THIS, ''))
                self.assertTrue(may.endswith(NOT_THIS))
                self.assertNotIn(NOT_THIS, may_not)
                self.assertEqual(may[:-len(NOT_THIS)].rstrip(), may_not)
        # It keeps the steps and adds to the document, read first where not all of it was given; it asks for no clearing.
        for named in (plans.NAME, documents.NAME, 'old_text', 'new_text', 'not given all of it'):
            self.assertIn(named, NOT_THIS)
        self.assertNotIn('empty content', NOT_THIS)
        self.assertIn('Do not clear', NOT_THIS)

    def test_a_document_written_in_a_run_after_the_checklist_was_completed_is_no_line_of_a_finished_one(self):
        first = self.first(planning(*THIRD))
        self.later(first['contextId'], [piece(calls=[writing(WHOLE)]), done()], [piece('Written.'), done()])
        _task, (request,) = self.later(first['contextId'], prompt='Go.')
        self.assertEqual(last_words(request), f'Go.\n\n{STANDS.format(1, "")}\n\n{NOT_THIS}')
        # Its checklist completed in a later run than it was written in: the line.
        self.later(first['contextId'], [piece(calls=[planning(*THIRD)]), done()], [piece('Worked.'), done()])
        _task, (request,) = self.later(first['contextId'], prompt='Go.')
        self.assertIn('are all completed. It is kept as text#', last_words(request))
        self.assertNotIn(WHOLE, last_words(request))

    def test_a_checklist_cleared_leaves_the_document_alone(self):
        first = self.first(planning(*FIRST), writing(WHOLE), call(plans.NAME, plan=[]))
        _task, (request,) = self.later(first['contextId'])
        self.assertEqual(last_words(request), f'Again.\n\n{STANDS.format(1, "")}\n\n{NOT_THIS}')

    def test_nothing_with_the_plan_off_and_no_word_of_a_tool_a_deny_rule_refuses(self):
        first = self.first(writing(WHOLE))
        task, _sent = self.later(first['contextId'], tools=['kit_read'])
        self.assertEqual(given_of(self, task['id']), [])
        self.db.rules.add('tool', 'deny', tool=documents.NAME)
        _task, (request,) = self.later(first['contextId'])
        self.assertEqual(last_words(request), f'Again.\n\n{STANDS.format(1, "")}')
        self.db.rules.add('tool', 'deny', tool=plans.NAME)
        task, _sent = self.later(first['contextId'])
        self.assertEqual(given_of(self, task['id']), [])

    def test_a_superseded_run_s_version_is_not_given(self):
        first = self.first(writing(WHOLE))
        session = first['contextId']
        self.made_again(session, [piece('No plan.'), done()])
        task, _sent = self.later(session)
        self.assertEqual(given_of(self, task['id']), [])

    def test_cleared_a_third_run_is_given_nothing_and_the_versions_are_listed(self):
        first = self.first(writing(WHOLE))
        session = first['contextId']
        task, sent = self.later(session, [piece(calls=[writing(' \n')]), done()], [piece(calls=[writing('')]), done()],
                                [piece(calls=[passage('a', 'b')]), done()], [piece('Other work.'), done()])
        results = self.results_of(task['id'])
        self.assertEqual(results[0], 'The plan document is cleared.')
        self.assertIn(documents.NONE_TO_CLEAR, results[1])
        self.assertIn(documents.NONE_YET, results[2])
        content, = [event['content'] for event in self.written(task['id'])]
        self.assertEqual((content['version'], content['size'], content['title']), (2, 0, ''))
        self.restart()
        found = self.document(session)
        self.assertIsNone(found['document'])
        self.assertEqual([(row['version'], row['size']) for row in found['versions']], [(2, 0), (1, len(WHOLE))])
        self.assertEqual(self.document(session, version=1)['document']['text'], WHOLE)
        self.assertNotIn('planDocument', json.loads(self.exported(session, 'json'))['conversation'])
        self.assertNotIn('Plan document', self.exported(session, 'markdown'))
        third, sent = self.later(session)
        self.assertEqual(given_of(self, third['id']), [])
        self.assertEqual(last_words(sent[0]), 'Again.')
        # Written again, the numbers go on.
        fourth, _sent = self.later(session, [piece(calls=[writing(WHOLE)]), done()], [piece('Written.'), done()])
        self.assertEqual(self.results_of(fourth['id']), [documents.KEPT.format(3)])

    def test_cleared_by_the_person_the_next_run_is_given_nothing(self):
        session = self.first(writing(WHOLE))['contextId']
        self.assertEqual(self.engine.clear_plan_document({'contextId': session}), {'cleared': True})
        task, (request,) = self.later(session)
        self.assertEqual(given_of(self, task['id']), [])
        self.assertEqual(last_words(request), 'Again.')

    def test_restored_by_the_person_the_next_run_is_given_it_as_the_newest_version(self):
        session = self.first(writing(WHOLE))['contextId']
        self.engine.clear_plan_document({'contextId': session})
        self.assertEqual(self.engine.restore_plan_document({'contextId': session, 'version': 1}), {'version': 3})
        _task, (request,) = self.later(session)
        self.assertEqual(last_words(request), 'Again.\n\n' + given_document(3, WHOLE))

    def test_too_long_for_a_result_it_is_given_by_its_beginning_and_read_in_parts(self):
        self.db.settings.set(MAX_RESULT, 512)
        first = self.run_agent([piece('Hello.'), done()], tools=TOOLS)
        self.db.runs.write_plan_document(first['contextId'], first['id'], lambda _newest: LONG)  # by the store: nothing in the conversation gives it
        read = {'function': {'name': READ_RESULT, 'arguments': {'result': {'ref': 'text#1'}}}}
        start = len(self.calls)

        def onward(kwargs):
            offset = int(re.search(r'read_result again with offset ([0-9]+)', kwargs['messages'][-1]['content']).group(1))
            return iter([piece(calls=[{'function': {'name': READ_RESULT,
                                                    'arguments': {'result': {'ref': 'text#1'}, 'offset': offset}}}]), done()])
        self.script += [answering(piece(calls=[read]), done()), onward, answering(piece('Read.'), done())]
        task = self.run_agent(prompt='Again.', tools=TOOLS, context_id=first['contextId'])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        sent = self.calls[start:]
        words = given_part(documents.NAMED.format(1, ''), LONG, 2048)
        self.assertIn('Line 000 of', words)
        self.assertNotIn('Line 199 of', words)
        self.assertEqual({last_words(request) for request in sent}, {f'Again.\n\n{words}\n\n{NOT_THIS}'})
        one, two = [event['content'] for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT)]
        self.assertIn('Line 000 of', one)
        self.assertNotIn('Line 199 of', one)
        self.assertNotIn('Line 000 of', two)
        self.assertIn(re.findall(r'Line \d+ of', two)[1], LONG)


class ApprovedTests(ApprovalCase):
    def later(self, session, *replies, prompt='Again.', **fields):
        start = len(self.calls)
        task = self.run_agent(*replies or ([piece('Fine.'), done()],), prompt=prompt, context_id=session, **fields)
        return task, self.calls[start:]

    def test_the_note_says_whether_the_version_it_gives_is_the_one_approved(self):
        task = self.documented()
        session = task['contextId']
        self.approved(task)
        _task, (request,) = self.later(session)
        self.assertEqual(last_words(request), f'Again.\n\n{STANDS.format(1, ", approved by the person")}\n\n{NOT_THIS}')
        self.later(session, [piece(calls=[passage('one list', 'two lists')]), done()], [piece('Revised.'), done()])
        _task, (request,) = self.later(session, prompt='Go.')
        self.assertEqual(last_words(request), 'Go.\n\nThe plan document, version 2 (the person approved version 1, not this one), stands above as you wrote it, with the passage you changed since.'
                         f'\n\n{NOT_THIS}')

    def test_cleared_the_approval_stays_in_the_record_and_the_next_run_plans_first_again(self):
        task = self.documented()
        session = task['contextId']
        self.approved(task)
        mark = self.mark(session)
        second, sent = self.later(session, [piece(calls=[writing('')]), done()], [piece('Other work.'), done()])
        self.assertEqual(second['status']['state'], rec.COMPLETED)
        self.assertNotIn(plan_first.DOCUMENT_INSTRUCTIONS, self.system(sent[-1]))  # nothing of that run changes
        self.assertEqual(self.mark(session), mark)
        self.assertEqual(self.document(session, version=1)['text'], WHOLE)
        third, sent = self.later(session, [piece(calls=[writing(CHANGED)]), done()], [piece('The plan is ready.'), done()])
        self.assertIn(plan_first.DOCUMENT_INSTRUCTIONS, self.system(sent[0]))
        self.assertEqual(last_words(sent[0]), 'Again.')
        self.assertEqual(third['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual(self.facts(third['id'])['version'], 3)
        self.assertWorked(third, 3, CHANGED)
        fourth, sent = self.later(session)
        self.assertNotIn(plan_first.DOCUMENT_INSTRUCTIONS, self.system(sent[0]))
        self.assertEqual(fourth['status']['state'], rec.COMPLETED)

    def test_cleared_by_the_person_the_approval_stays_in_the_record_and_the_next_run_plans_first_again(self):
        task = self.documented()
        session = task['contextId']
        self.approved(task)
        mark = self.mark(session)
        self.assertEqual(self.engine.clear_plan_document({'contextId': session}), {'cleared': True})
        self.assertEqual(self.mark(session), mark)
        second, sent = self.later(session, [piece(calls=[writing(CHANGED)]), done()], [piece('The plan is ready.'), done()])
        self.assertIn(plan_first.DOCUMENT_INSTRUCTIONS, self.system(sent[0]))
        self.assertEqual((second['status']['state'], self.facts(second['id'])['version']), (rec.INPUT_REQUIRED, 3))

    def test_restored_by_the_person_the_approval_stands_again_and_the_next_run_does_not_plan_first(self):
        task = self.documented()
        session = task['contextId']
        self.approved(task)
        mark = self.mark(session)
        self.engine.clear_plan_document({'contextId': session})
        self.engine.restore_plan_document({'contextId': session, 'version': 1})
        self.assertEqual(self.mark(session), mark)
        second, (request,) = self.later(session)
        self.assertNotIn(plan_first.DOCUMENT_INSTRUCTIONS, self.system(request))
        self.assertEqual(second['status']['state'], rec.COMPLETED)
        self.assertEqual(last_words(request), 'Again.\n\n' + given_document(
            3, WHOLE, ' (the person approved version 1, not this one)'))

    def test_cleared_while_the_run_plans_it_ends_as_with_none(self):
        cleared = [piece(calls=[writing(WHOLE)]), done()], [piece(calls=[writing('')]), done()]
        task = self.run_agent(*cleared, [piece('Which notes?'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.closing(task['id'])['metadata'][ev.TUREEN]['note'], plan_first.still_planning_words())
        # An answer that reads as a plan is the next version, and asked about.
        task = self.run_agent(*cleared, [piece('1. Read.\n2. Write.'), done()])
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual(self.facts(task['id'])['version'], 3)
        self.assertWorked(task, 3, '1. Read.\n2. Write.')

    def test_an_approval_of_steps_with_no_document_stands(self):
        mark = {'at': 1.0, 'taskId': 't', 'text': ''}
        self.assertIs(plan_first.stands(mark, True), mark)
        self.assertIsNone(plan_first.stands({**mark, 'version': 1}, True))
        self.assertEqual(plan_first.stands({**mark, 'version': 1}, False)['version'], 1)
        self.assertIsNone(plan_first.stands(None, True))


class SmallContextTests(SummaryCase):
    def test_in_8192_tokens_a_document_of_20_kb_is_begun_and_the_first_request_grows_by_no_more_than_one_result(self):
        self.kept(8192)
        text = '# Large\n\n' + 'One line of a long plan.\n' * 820
        self.assertGreater(len(text), 20_000)
        sizes = []
        for written in (False, True):
            first = self.agent('small', [piece('Hello.'), done()], tools=TOOLS)
            if written:  # by the store: the call that writes one is in the session's history, which is not measured here
                self.db.runs.write_plan_document(first['contextId'], first['id'], lambda _newest: text)
            task = self.agent('small', [piece('Fine.'), done()], tools=TOOLS, context_id=first['contextId'], prompt='Again.')
            self.assertEqual(task['status']['state'], rec.COMPLETED, self.closing(task['id']))
            sizes.append(len(json.dumps(self.calls[-1]['messages'])))
        self.assertEqual(last_words(self.calls[-1]), f'Again.\n\n{given_part(documents.NAMED.format(1, ""), text, 4096)}\n\n{NOT_THIS}')
        self.assertLess(sizes[1] - sizes[0], len(NOT_THIS) + 4096 + 300)  # an eighth of the context, where the document has 20 KB


class ChildTests(SubagentCase):
    HEAD = ('The session\'s plan document, version 1, follows. It is the plan of the agent that started you: you cannot '
            'change it.\n')

    def go(self, *replies, tools=(*ON_PLAN, READ_RESULT), **fields):
        self.script += [answering(*chunks) for chunks in replies]
        return self.run_agent(tools=list(tools), **fields)

    def ends(self, *names):
        return [piece(calls=[wait(*names, seconds=30)]), done()], [piece('Done.'), done()]

    def test_a_child_reads_the_document_after_its_task_cannot_write_it_and_reads_the_same_when_sent_more(self):
        first = 'Task A.\n\n' + self.HEAD + WHOLE
        self.child(first, answering(piece('It says.', calls=[writing('Mine.')]), done()), answering(piece('One list.'), done()),
                   answering(piece('Still.'), done()))
        send = {'function': {'name': subagents.SEND, 'arguments': {'agent': 'a', 'message': 'Again.'}}}
        task = self.go([piece(calls=[writing(WHOLE)]), done()],
                       [piece(calls=[spawn('Task A.', name='a', plan_document=True)]), done()],
                       [piece(calls=[passage('one list', 'two lists')]), done()],
                       [piece(calls=[wait('a', seconds=30)]), done()], [piece(calls=[send]), done()], *self.ends('a'))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        asked = self.asked[first]
        self.assertEqual(len(asked), 3)
        self.assertEqual(asked[0]['messages'][1:], [{'role': 'user', 'content': first}])
        self.assertIn('Goal: one list.', asked[0]['messages'][1]['content'])
        self.assertIn(documents.PARENTS, asked[1]['messages'][-1]['content'])
        for one, other in zip(asked, asked[1:]):
            self.assertEqual(other['messages'][:len(one['messages'])], one['messages'])
        # The version as it stood when the child started, though the parent changed it since.
        self.assertEqual(self.engine.session_plan_document({'contextId': task['contextId']})['document']['version'], 2)
        child = self.child_id(task['id'], 'a')
        value, = [event['value'] for _s, event in self.stored(task['id']) if plans.is_given(event, child)]
        self.assertEqual(value, {'document': {'version': 1, 'title': 'Tidy the notes', 'start': 0},
                                 PLAN_GIVEN: [own_plan.whole(own_plan.SESSION, 1, WHOLE)], 'content': self.HEAD + WHOLE})
        self.assertEqual([event for _s, event in self.stored(task['id']) if plans.is_given(event)], [])
        self.assertWellFormed(task['id'])

    def test_after_its_own_first_plan_and_by_its_beginning_where_it_is_too_long(self):
        self.db.settings.set(MAX_RESULT, 512)
        words = given_part('The session\'s plan document, version 1, which is the plan of the agent that started you and which you cannot change', LONG, 2048)
        first = f'Task A.\n\n{plans.STARTED}\n{plans.compact(pending("Look"))}\n\n{words}'
        read = {'function': {'name': READ_RESULT, 'arguments': {'result': {'ref': 'text#1'}}}}
        self.child(first, answering(piece(calls=[read]), done()), answering(piece('Line 000.'), done()))
        task = self.go([piece(calls=[writing(LONG)]), done()],
                       [piece(calls=[spawn('Task A.', name='a', plan=['Look'], plan_document=True)]), done()], *self.ends('a'))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertIn('Line 000 of', self.asked[first][1]['messages'][-1]['content'])
        self.assertWellFormed(task['id'])

    def test_refused_in_words_with_no_child_started(self):
        none = 'This session has no plan document: write it with write_plan first, or leave plan_document and plan_section out.'
        cases = ((ON_PLAN, spawn('Task A.', plan_document=True), none), (ON_PLAN, spawn('Task A.', plan_section='Look'), none),
                 (ON_PLAN, spawn_recipe('Summarise', {'topic': 'x'}, plan_document=True),
                  'A recipe\'s run is given no plan document: leave plan_document and plan_section out.'),
                 ([name for name in ON_PLAN if name != plans.NAME], spawn('Task A.', plan_document=True),
                  'The plan is switched off for this run: leave plan_document and plan_section out.'))
        for tools, made, words in cases:
            with self.subTest(words=words):
                task = self.go([piece(calls=[made]), done()], [piece('Done.'), done()], tools=tools)
                self.assertEqual(self.results_of(task['id'], subagents.SPAWN), [words])
                self.assertEqual(self.started(task['id']), [])
        # Not asked for, it is as before; and the parent's plan tool denied refuses it as the plan off does.
        self.child('Task B.', answering(piece('B.'), done()))
        self.go([piece(calls=[writing(WHOLE), spawn('Task B.', name='b', plan_document=False)]), done()], *self.ends('b'))
        self.assertEqual(self.asked['Task B.'][0]['messages'][1:], [{'role': 'user', 'content': 'Task B.'}])
        self.db.rules.add('tool', 'deny', tool=plans.NAME)
        task = self.go([piece(calls=[spawn('Task A.', plan_document=True)]), done()], [piece('Done.'), done()])
        self.assertEqual(self.results_of(task['id'], subagents.SPAWN), [subagents.DOCUMENT_OFF])


class SummaryTests(SummaryCase):
    """Each summary here follows a request the host refused as too long, which needs no measuring."""

    def go(self, *scripted, prompt='Do it.', tools=TOOLS, **fields):
        start = len(self.calls)
        self.unknown()
        self.script += [item if callable(item) else answering(*item) for item in scripted]
        task = self.sent(loop.send_params(prompt, rec.target('a41d', 'small'), tools=tools, **fields))
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.closing(task['id']))
        return task, self.calls[start:]

    def summarised(self, *before, **fields):
        """A run of `before`, two readings, a refusal, its summary and one more turn: (its summary's value, the two
        requests after it, its task)."""
        script = [*before, reading(1), reading(2), broken(message=TOO_LONG), summary(),
                  [piece('Next.', calls=[call('kit_read', key='k9')]), done()], [piece('Done.'), done()]]
        task, sent = self.go(*script, **fields)
        value, = self.summaries(task['id'])
        after = sent[-2:]
        self.assertEqual(after[1]['messages'][:len(after[0]['messages'])], after[0]['messages'])
        self.assertWellFormed(task['id'])
        return value, after, task

    def assertNoted(self, after, words):
        """The summary's note in each request of `after` is the one of before with `words` after it."""
        note = summaries.note(SAID)['content'] + (f'\n\n{words}' if words else '')
        for request in after:
            self.assertEqual(request['messages'][1]['content'], note)

    def writes(self, text):
        return [piece('Planning.', calls=[writing(text)]), done()]

    def head(self, version):
        return f'The session\'s plan document, version {version}, as it stood before this summary:\n'

    def test_a_run_with_no_document_has_the_note_of_before(self):
        value, after, _task = self.summarised()
        self.assertNotIn('document', value)
        self.assertNoted(after, '')

    def test_the_run_s_own_newest_version_whole(self):
        value, after, _task = self.summarised(self.writes(WHOLE), [piece(calls=[passage('one list', 'two lists')]), done()])
        self.assertEqual(value['document'], {'version': 2, 'title': 'Tidy the notes', 'content': self.head(2) + CHANGED})
        self.assertNotIn('planText', value)
        self.assertNoted(after, self.head(2) + CHANGED)

    def test_by_its_beginning_where_it_is_too_long(self):
        self.db.settings.set(MAX_RESULT, 512)
        value, after, _task = self.summarised(self.writes(LONG))
        self.assertNoted(after, given_part(self.head(1).rstrip(':\n'), LONG, 2048))
        self.assertEqual((value['document']['sent'], value[loop.HELD]['handle']), (own_note.PART, 'text#1'))

    def test_the_one_the_run_was_given_in_an_earlier_run_and_none_once_cleared(self):
        first, _sent = self.go(self.writes(WHOLE), [piece('Later.'), done()])
        _value, after, _task = self.summarised(context_id=first['contextId'], prompt='Again.')
        self.assertNoted(after, self.head(1) + WHOLE)
        self.assertEqual(times(after[0]['messages'], NOT_THIS), 0)  # the note it was given is taken in
        # A run that clears it, summarised after: none, though an earlier summary kept it.
        value, after, _task = self.summarised(self.writes(''), context_id=first['contextId'], prompt='Other.')
        self.assertNotIn('document', value)
        self.assertNoted(after, '')

    def test_the_line_of_a_finished_plan_is_kept_as_it_was_given(self):
        first, _sent = self.go([piece(calls=[planning(*THIRD), writing(WHOLE)]), done()], [piece('Over.'), done()])
        value, after, task = self.summarised(context_id=first['contextId'], prompt='Again.')
        line = given_of(self, task['id'])[0]['content']
        self.assertIn('are all completed. It is kept as text#1.', line)
        self.assertEqual(value['document']['content'], line)
        self.assertTrue(after[0]['messages'][1]['content'].endswith('\n\n' + line))
        self.assertEqual(times(after[0]['messages'], line), 1)

    def test_a_record_of_before_is_sent_as_it_was_and_the_document_stands_before_the_skills(self):
        plan = {'plan': [{'step': 'Count', 'status': 'pending'}]}
        plain = summaries.note('S', plan=plan)['content']
        kept = {'version': 1, 'title': 'T', 'content': 'WORDS'}
        self.assertEqual(summaries.note('S', plan=plan, document=kept, skills={'content': 'SKILLS'})['content'],
                         f'{plain}\n\nWORDS\n\nSKILLS')
        self.assertIsNone(summaries.Summary('t', 1, {'text': 'S', 'plan': plan, 'planText': 'OLD'}).document)


class ChildSummaryTests(SubagentCase):
    """A sub-agent given the document, whose history is summarised: it keeps what it was given."""

    def setUp(self):
        super().setUp()
        self.db.settings.set(MAX_OUTPUT, 100)
        self.child_due: list = []
        self.child_asked: list = []

    def answer(self, host=None, **kwargs):
        messages = kwargs.get('messages') or []
        reply = None
        with self.lock:
            system = str(messages[0].get('content')) if messages else ''
            if system == summaries.OUTLINE:
                reply = answering(*summary())
            elif subagents.CHILD in system:
                self.child_asked.append(json.loads(json.dumps(messages)))
                reply = self.child_due.pop(0)
        return reply(kwargs) if reply is not None else super(SubagentCase, self).answer(host, **kwargs)

    def test_it_keeps_the_words_it_was_given_once(self):
        self.child_due += [answering(*reading(1)), answering(*reading(2)), broken(message=TOO_LONG),
                           answering(piece('Next.', calls=[call('kit_read', key='k3')]), done()),
                           answering(piece('A done.'), done())]
        task = self.start([piece(calls=[writing(WHOLE)]), done()],
                          [piece(calls=[spawn('Task A.', name='a', plan=['Look'], plan_document=True)]), done()],
                          [piece(calls=[wait('a', seconds=60)]), done()], [piece('Done.'), done()], tools=ON_PLAN)
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.closing(task['id']))
        words = ChildTests.HEAD + WHOLE
        for messages in self.child_asked:
            self.assertEqual(times(messages, words), 1)
        note = summaries.note(SAID, plan=pending('Look'),
                              document={'content': words})['content']
        for messages in self.child_asked[-2:]:
            self.assertEqual(messages[1]['content'][:len(note)], note)
        self.assertWellFormed(task['id'])


if __name__ == '__main__':
    unittest.main()
