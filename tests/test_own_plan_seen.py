"""What an agent has seen of its own plan, and that it replaces nothing of it unknowingly (step 25, WP-477): the session's document and the list of steps, each way they are given or are
given no more; the refusal, how it is read then, and the word that begins a new plan; steps marked by their number; the sections `read_result` gives of any stored text; an answer under Plan
first that would take the place of a document its agent saw a part of; and what each of it says in the run's log. Scripted models only. No host and no display."""
import io
import json
import re
import unittest
import uuid
from unittest.mock import patch

from src import run_words
from src.agent import loop, own_note, own_plan, plan_first
from src.agent import plan as plans
from src.agent import plan_document as documents
from src.cli import runner
from src.cli.approver import plan_question_lines
from src.cli.output import Output
from src.engine import events as ev
from src.engine import records as rec
from src.settings_policy import PLAN_FIRST
from src.settings_registry import MAX_OUTPUT, MAX_RESULT
from src.tools import plan_rewrite, tureen
from src.tools.plan_looks import SESSION, STEPS
from src.tools.types import PLAN_GIVEN, PROJECT_PLANS, READ_RESULT, SKILL_MEDIA, ToolContext
from test_agent_plan import FIRST, SECOND, SessionCase, planning, steps
from test_agent_subagents import ON_PLAN, SubagentCase, spawn, wait
from test_agent_summary import TOO_LONG, SummaryCase, reading, summary
from test_chat_run import LoopCase, answering, bare, broken, call, done, piece
from test_mcp_server import McpCase, words
from test_plan_approval import LISTED, ApprovalCase
from test_plan_document import SECOND as CHANGED
from test_plan_document import WHOLE, DocumentCase, passage, writing
from test_project_note_sent import NoteCase
from test_project_plan_changes import END, see

TOOLS = ['kit_read', READ_RESULT, plans.NAME]
# A document of some 9 KB with three sections, the second with a smaller one in it.
LONG = '# Long\n\nWhat it is for.\n\n' + ''.join(f'## Part {part}\n\n' + ''.join(
    f'Line {number:03d} of part {part}, and what it says.\n' for number in range(60)) + ('\n### Tests\n\nOf part 2.\n\n' if part == 2 else '\n') for part in (1, 2, 3))
NEW = '# Another\n\nA new plan.\n'
UNSEEN = 'you have not been given all of it'


def reads(ref='text#1', **more):
    return call(READ_RESULT, result={'ref': ref}, **more)


def marks(*pairs, **more):
    return call(plans.NAME, marks=[{'step': number, 'status': status} for number, status in pairs], **more)


class Pages:
    """A reading that goes on from each page to the next, to the end."""

    def __init__(self, ref='text#1', **more):
        self.ref, self.more = ref, more


class Seen:
    """Runs whose model does what it is told one act after another: each a list of calls, or `Pages`."""

    def acting(self, *acts, end='Done.'):
        """What stands in the script for a model that does `acts`, then says `end`."""
        left, paging = list(acts), []

        def act(kwargs):
            if paging:
                found = re.search(r'again with .*offset ([0-9]+) to go on|"offset": ([0-9]+)', kwargs['messages'][-1]['content'])
                if found:
                    return iter([piece(calls=[reads(paging[0].ref, offset=int(found[1] or found[2]), **paging[0].more)]), done()])
                paging.clear()
            if not left:
                return iter([piece(end), done()])
            do = left.pop(0)
            if isinstance(do, Pages):
                paging.append(do)
                do = [reads(do.ref, **do.more)]
            return iter([piece(calls=do), done()])
        return [act] * 60

    def does(self, *acts, context_id=None, **fields):
        """A run that does `acts`; its task, once it ended."""
        self.script += self.acting(*acts)
        task = self.run_agent(context_id=context_id, **{'tools': TOOLS, 'prompt': 'Again.' if context_id else 'Do it.', **fields})
        self.script.clear()
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.closing(task['id']))
        return task

    def kept_by_the_store(self, text, session=None, **fields):
        """A session whose document is `text`, which nothing in its conversation gives."""
        task = self.does(context_id=session, **fields)
        self.db.runs.write_plan_document(task['contextId'], task['id'], lambda _newest: text)
        return task['contextId']

    def said(self, task, name=documents.NAME):
        """What each call of `name` was answered."""
        names = {event['toolCallId']: event['toolCallName'] for event in self.stored_of(task['id'], ev.TOOL_CALL_START)}
        return [event['content'] for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT) if names[event['toolCallId']] == name]

    def activities(self, task, kind=documents.TYPE):
        return [event['content'] for event in self.stored_of(task['id'], ev.ACTIVITY_SNAPSHOT) if event['activityType'] == kind]

    def text_of(self, session):
        return (self.db.runs.plan_document(session) or {}).get('text')

    def assertRefused(self, said, version=1, ref='text#1'):
        self.assertIn(f'Nothing was written: version {version} of the plan document is ~', said)
        self.assertIn(UNSEEN, said)
        self.assertIn(f'{READ_RESULT} {{"result": {{"ref": "{ref}"}}}}', said)
        self.assertIn('new: true', said)


class DocumentTests(Seen, SessionCase, DocumentCase):
    """A small result, so that `LONG` is given by its handle."""

    def setUp(self):
        super().setUp()
        self.db.settings.set(MAX_RESULT, 512)

    def test_what_it_wrote_itself_is_seen_in_the_same_reply_too(self):
        task = self.does([writing(LONG)], [writing(WHOLE)], [writing(CHANGED), writing(LONG), passage('What it is for.', 'For this.'), writing(WHOLE)], [writing('')], [writing(NEW)])
        self.assertEqual(self.said(task), [*(documents.KEPT.format(number) for number in range(1, 7)), documents.CLEARED, documents.KEPT.format(8)])
        self.assertFalse([each for each in self.activities(task) if 'replaces' in each])
        # And in a later run, while the conversation holds the call that wrote it.
        self.does([writing(LONG)], context_id=task['contextId'])
        task = self.does([writing(WHOLE)], context_id=task['contextId'])
        self.assertEqual(self.said(task), [documents.KEPT.format(10)])

    def test_given_whole_by_the_note_it_is_replaced_changed_and_cleared_as_ever(self):
        session = self.kept_by_the_store(WHOLE)
        task = self.does([passage('one list', 'two lists')], [writing('')], [writing(NEW)], context_id=session)
        self.assertEqual(self.said(task), [documents.KEPT.format(2), documents.CLEARED, documents.KEPT.format(4)])
        self.assertEqual(set(self.activities(task)[0]), {'version', 'size', 'title', 'callId'})

    def test_by_a_handle_it_is_refused_until_every_page_is_read(self):
        session = self.kept_by_the_store(LONG)
        task = self.does([writing(NEW)], [writing('')], [reads()], [writing(NEW)], [reads(offset=900), writing(NEW)], context_id=session)
        said = self.said(task)
        for each in said:
            self.assertRefused(each)
        self.assertEqual((len(said), self.text_of(session)), (4, LONG))
        self.assertEqual(self.activities(task), [])
        # The handle the note named is the one each refusal names: nothing was stored again, and the next run's is the second.
        task = self.does(Pages('text#2'), [writing(NEW)], context_id=session)
        self.assertEqual((self.said(task), self.text_of(session)), ([documents.KEPT.format(2)], NEW))
        self.assertNotIn('replaces', self.activities(task)[0])
        # The words of a whole document's pages are the ones of any text.
        self.assertIn('[More follows: read_result again with offset ', self.said(task, READ_RESULT)[0])

    def test_sections_add_up_and_one_of_them_is_not_all(self):
        session = self.kept_by_the_store(LONG)
        task = self.does([reads(section='Part 1')], [writing(NEW)], [passage('Line 007 of part 1, and what it says.', 'Seven.')], [writing(NEW)], context_id=session)
        said = self.said(task)
        self.assertRefused(said[0])
        self.assertEqual(said[1], documents.KEPT.format(2))  # one passage needs nothing read
        self.assertRefused(said[2], 2, 'text#2')
        page = self.said(task, READ_RESULT)[0]
        self.assertIn('of the section asked for:\n\n## Part 1', page)
        self.assertRegex(page, r'That is not all of the section: ~[0-9,]+ tokens more follow\. Before you go on, read them: '
                               r'read_result \{"result": \{"ref": "text#1"\}, "section": "#part-1", "offset": [0-9]+\}\]$')
        # Every section and what stands before them, each to its end, is the whole.
        task = self.does([reads('text#3', section='#')], *(Pages('text#3', section=f'Part {part}') for part in (1, 2, 3)), [writing(NEW)], context_id=session)
        self.assertEqual(self.said(task), [documents.KEPT.format(3)])

    def test_new_begins_another_and_the_log_says_what_it_took_the_place_of(self):
        session = self.kept_by_the_store(LONG)
        task = self.does([call(documents.NAME, new=True, old_text='a', new_text='b')], [call(documents.NAME, content=NEW, new=True)], [call(documents.NAME, content=WHOLE, new=True)],
                         context_id=session)
        self.assertEqual(self.said(task), [documents.FORMS, documents.KEPT.format(2), documents.KEPT.format(3)])  # nothing is said of it
        first, second = self.activities(task)
        self.assertEqual((first['replaces'], 'replaces' in second), (1, False))
        # A command says the line it says of any version.
        self.assertEqual(run_words.plan_written_words({'activityType': documents.TYPE, 'content': first}), 'Plan written, version 2: Another')
        session = self.kept_by_the_store(LONG)
        task = self.does([call(documents.NAME, content='', new=True)], context_id=session)
        self.assertEqual((self.said(task), self.activities(task)[0]['replaces'], self.text_of(session)), ([documents.CLEARED], 1, None))

    def test_a_person_reads_which_version_a_new_plan_took_the_place_of(self):
        taken, away = 'A new plan took the place of version 3, which the agent had not read whole.', 'It took away version 3, which the agent had not read whole.'
        unread = {'version': 4, 'size': 9, 'title': '<b>Tidy</b> & go', 'callId': 'c', 'replaces': 3}
        later = {'version': 5, 'size': 9, 'title': 'Tidy', 'callId': 'd'}
        for content, more, said in ((unread, {}, taken), ({**unread, 'callId': None, 'from': documents.ANSWER}, {}, taken), ({**unread, 'size': 0}, {}, away), (later, {}, ''),
                                    # What the reader keeps of a version before it in its run.
                                    (later, {'replaces': 3}, taken), ({**later, 'size': 0}, {'replaces': 3}, taken), ({**later, 'replaces': True}, {}, '')):
            with self.subTest(content=content, more=more):
                self.assertEqual(run_words.plan_unread_words({'activityType': documents.TYPE, 'content': content, **more}), said)
        self.assertEqual([run_words.plan_unread_words(fields) for fields in ({'activityType': plans.TYPE, 'content': {'steps': [], 'replaces': 12}, 'replaces': 12}, {})], ['', ''])
        # A command says it under the line of the version, as it comes.
        err = io.StringIO()
        shown = runner.Steps(Output(io.StringIO(), err), {}, False)
        for content in (unread, later, {**unread, 'size': 0}):
            shown.take(ev.ACTIVITY_SNAPSHOT, ev.activity_snapshot(documents.TYPE, documents.TYPE, content), {})
        self.assertEqual(err.getvalue().splitlines(), [f'tureen: {line}' for line in (
            'Plan written, version 4: <b>Tidy</b> & go', taken, 'Plan written, version 5: Tidy', 'Plan document cleared', away)])

    def test_the_same_text_again_takes_nothing_s_place(self):
        session = self.kept_by_the_store(LONG)
        task = self.does([writing(LONG)], context_id=session)
        self.assertEqual((self.said(task), 'replaces' in self.activities(task)[0]), ([documents.KEPT.format(2)], False))

    def test_a_version_restored_is_another_though_it_reads_as_one_it_wrote(self):
        first = self.does([writing(LONG)], [writing(WHOLE)])
        session = first['contextId']
        self.engine.restore_plan_document({'contextId': session, 'version': 1})
        task = self.does([writing(NEW)], Pages(), [writing(NEW)], context_id=session)
        refused, kept = self.said(task)
        self.assertRefused(refused, 3)
        self.assertEqual(kept, documents.KEPT.format(4))

    def test_a_page_trimmed_is_seen_no_more(self):
        session = self.kept_by_the_store(LONG)
        real = loop.AgentKind._details

        def details(context, dropped, works=None):
            """As if the first page read had been trimmed."""
            found, latest = real(context, dropped, works)
            first = next((each for each in found['events'] if each['type'] == ev.TOOL_CALL_RESULT and PLAN_GIVEN in ((each.get('ours') or {}).get('facts') or {})), None)
            if first is not None:
                found = dict(found, events=[*found['events'], {**first, 'type': ev.CUSTOM, 'name': ev.TRIMMED, 'ours': {'results': [{'callId': first['call_id'], 'content': 'Left out.'}]}}])
            return found, latest
        with patch.object(loop.AgentKind, '_details', staticmethod(details)):
            task = self.does([reads(offset=at) for at in range(0, len(LONG), 1000)], [writing(NEW)], [reads()], [writing(NEW)], context_id=session)
        refused, kept = self.said(task)
        self.assertRefused(refused)
        self.assertEqual(kept, documents.KEPT.format(2))

    def test_what_was_read_is_known_after_a_wait_and_a_restart(self):
        session = self.kept_by_the_store(LONG)
        self.db.settings.set('approval.write', 'always')
        for restarts in (False, True):
            with self.subTest(restarts=restarts):
                self.script += self.acting(Pages(), [call('kit_write', key='k', lines=['x'])], [writing(f'{NEW}{restarts}\n')])
                script = self.script
                task = self.run_agent(context_id=session, prompt='Again.', tools=[*TOOLS, 'kit_write'])
                self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
                if restarts:
                    self.restart()
                task = self.respond(task['id'], 'allow_once')
                script.clear()
                self.assertEqual(self.said(task), [documents.KEPT.format(2)], self.closing(task['id']))
            self.db.runs.write_plan_document(session, task['id'], lambda _newest: LONG)
            session = self.kept_by_the_store(LONG)

    def test_a_run_that_cannot_read_it_is_not_sent_to(self):
        session = self.kept_by_the_store(LONG)
        task = self.does([writing(NEW)], [passage('What it is for.', 'For this.')], [call(documents.NAME, content=NEW, new=True)], context_id=session, tools=['kit_read', plans.NAME])
        said = self.said(task)
        self.assertIn('and this run cannot read it', said[0])
        self.assertNotIn(READ_RESULT, said[0])
        self.assertIn('new: true', said[0])
        self.assertEqual(said[1:], [documents.KEPT.format(2), documents.KEPT.format(3)])

    def test_a_log_of_an_older_build_is_refused_once_and_raises_nothing(self):
        with patch.object(own_plan, 'wrote', lambda *_given: {}), patch.object(own_plan, 'has', lambda *_given: True):
            session = self.does([writing(LONG), planning(*FIRST)], [writing(WHOLE)], [writing(LONG)], tools=TOOLS)['contextId']
        emit = loop.AgentKind._emit_given

        def older(context, value, held):  # the note, as an older build wrote one
            words = f'It is too long to give here, and is {held[own_plan.HELD]["words"][6:]}'
            return emit(context, {'document': {key: value['document'][key] for key in ('version', 'title', 'start')}, 'content': f'{documents.GIVEN.format(3, "")}\n{words}'},
                        {own_plan.HELD: {'digest': held[own_plan.HELD]['digest'], 'words': words}})
        with patch.object(loop.AgentKind, '_emit_given', staticmethod(older)):
            task = self.does(context_id=session)
        self.assertEqual(set(self.given(task)[own_plan.HELD]), {'digest', 'words'})
        task = self.does([writing(NEW)], Pages('text#2'), [writing(NEW)], context_id=session)
        self.assertRefused(self.said(task)[0], 3, 'text#2')
        self.assertEqual(self.said(task)[1:], [documents.KEPT.format(4)])

    def given(self, task):
        value, = [event['value'] for event in self.stored_of(task['id'], ev.CUSTOM) if event['name'] == ev.PLAN_GIVEN]
        return value

    def test_in_a_project_it_is_the_same_and_the_store_is_asked_of_no_task(self):
        project = self.engine.put_project({'name': 'Heron'})['project']['id']
        with patch.object(type(self.db.plan_work), 'behind', side_effect=AssertionError('read')):
            session = self.kept_by_the_store(LONG, project_id=project)
            task = self.does([writing(NEW)], Pages(), [writing(NEW)], context_id=session)
        self.assertRefused(self.said(task)[0])
        self.assertEqual(self.said(task)[1:], [documents.KEPT.format(2)])


class StepTests(Seen, SessionCase):
    def steps_of(self, task):
        return [each['steps'] for each in self.activities(task, plans.TYPE)]

    def test_steps_are_marked_by_their_number_and_nothing_else_changes(self):
        first = self.does([planning(*FIRST, explanation='Two steps.')], [marks((1, 'completed'), (2, 'in_progress'))], [marks((2, 'completed'), explanation='All done.')])
        self.assertEqual(self.said(first, plans.NAME), [plans.UPDATED] * 3)
        self.assertEqual(self.steps_of(first)[1:], [steps(*SECOND), steps((FIRST[0][0], 'completed'), (FIRST[1][0], 'completed'))])
        self.assertEqual([each['explanation'] for each in self.activities(first, plans.TYPE)], ['Two steps.', 'Two steps.', 'All done.'])
        # The list it was given, or, where that was finished and so is not given, the session's.
        later = self.does([marks((1, 'pending'))], context_id=first['contextId'])
        self.assertEqual(self.steps_of(later), [steps((FIRST[0][0], 'pending'), (FIRST[1][0], 'completed'))])
        again = self.does([marks((1, 'in_progress'))], [planning(('Other work', 'pending'))], context_id=first['contextId'])
        self.assertEqual(self.steps_of(again), [steps((FIRST[0][0], 'in_progress'), (FIRST[1][0], 'completed')), steps(('Other work', 'pending'))])
        self.assertFalse([each for each in self.activities(again, plans.TYPE) if 'replaces' in each])

    def test_marks_that_fit_no_list_are_refused_in_words(self):
        task = self.does([marks((1, 'completed'))], [planning(*FIRST)], [marks((3, 'completed'))], [marks((0, 'completed'))], [marks()], [bare(plans.NAME)],
                         [marks((1, 'completed'), plan=steps(*SECOND))], [call(plans.NAME, plan=[])], [marks((1, 'completed'))])
        none = plans.NO_LIST
        self.assertEqual(self.said(task, plans.NAME), [none, plans.UPDATED, plans.NO_STEP.format(3, '2 steps'), plans.NO_STEP.format(0, '2 steps'), plans.ONE_OF, plans.ONE_OF, plans.ONE_OF,
                                                       plans.CLEARED, none])
        self.assertEqual(self.steps_of(task), [steps(*FIRST), []])

    def unseen(self):
        """A session with a list of steps that its later run's note does not give (nothing today leaves it out): the patch that keeps it so."""
        with patch.object(own_plan, 'wrote', lambda *_given: {}):
            session = self.does([planning(*FIRST)])['contextId']
        return session, patch.object(own_plan, 'whole_steps', lambda _steps: {'plan': STEPS})

    def test_a_list_that_was_not_given_is_not_replaced_unknowingly(self):
        session, left_out = self.unseen()
        with left_out:
            task = self.does([planning(('Other work', 'pending'))], [call(plans.NAME, plan=[])], [marks((1, 'completed'))], [planning(('Other work', 'pending'))],
                             Pages('text#1'), [planning(('Other work', 'pending'))], Pages('text#2'), [planning(('Other work', 'pending'))], context_id=session)
        said = self.said(task, plans.NAME)
        for each, ref in ((said[0], 'text#1'), (said[1], 'text#1'), (said[3], 'text#2'), (said[4], 'text#2')):
            self.assertIn('Nothing was changed: your plan has 2 steps, and you have not been given all of them.', each)
            self.assertIn(f'{{"result": {{"ref": "{ref}"}}}}', each)
            self.assertIn('new: true', each)
        self.assertEqual((said[2], said[5]), (plans.UPDATED, plans.UPDATED))
        self.assertEqual(self.steps_of(task), [steps((FIRST[0][0], 'completed'), FIRST[1]), steps(('Other work', 'pending'))])
        self.assertIn(FIRST[1][0], self.said(task, READ_RESULT)[0])

    def test_new_begins_another_list_and_the_log_says_how_long_the_old_one_was(self):
        session, left_out = self.unseen()
        with left_out:
            task = self.does([planning(('Other work', 'pending'))], [call(plans.NAME, plan=steps(('Other work', 'pending')), new=True)], context_id=session, tools=[plans.NAME])
        said = self.said(task, plans.NAME)
        self.assertIn('and this run cannot read them', said[0])
        self.assertEqual(said[1], plans.UPDATED)
        self.assertEqual([each.get('replaces') for each in self.activities(task, plans.TYPE)], [2])


class SmallTests(Seen, SummaryCase, DocumentCase):
    """After a summary, and where the context is small. The list of steps goes the same way in each."""

    def run_on(self, *acts, session=None, prompt='Go on.'):
        self.script += self.acting(*acts)
        task = self.reach(self.sent(loop.send_params(prompt, rec.target('a41d', 'small'), tools=TOOLS, context_id=session))['id'], *rec.TERMINAL)
        self.script.clear()
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.closing(task['id']))
        return task

    def summarised(self, text, *acts):
        """A run that writes `text` and its steps, whose summary takes that in, and then does `acts`."""
        self.unknown()
        self.script += [answering(piece(calls=[writing(text), planning(*FIRST)]), done()), *(answering(*reading(number)) for number in (1, 2)), broken(message=TOO_LONG), answering(*summary())]
        task = self.run_on(*acts)
        self.assertEqual(len(self.summaries(task['id'])), 1)
        return task

    def test_after_a_summary_what_it_keeps_whole_is_seen_and_a_beginning_is_not(self):
        task = self.summarised(WHOLE, [planning(('Other work', 'pending'))], [writing(NEW)])
        self.assertEqual((self.said(task), self.said(task, plans.NAME)), ([documents.KEPT.format(1), documents.KEPT.format(2)], [plans.UPDATED] * 2))
        gave = self.summaries(task['id'])[0][PLAN_GIVEN]
        self.assertEqual([each['plan'] for each in gave], [STEPS, SESSION])
        self.db.settings.set(MAX_RESULT, 512)
        self.db.settings.set(MAX_OUTPUT, 1200)  # it could write that much again
        task = self.summarised(LONG[:2800], [writing(NEW)], Pages(), [writing(NEW)])
        first, refused, kept = self.said(task)
        self.assertRefused(refused)
        self.assertEqual((first, kept), (documents.KEPT.format(1), documents.KEPT.format(2)))
        self.assertNotIn('planLeft', self.summaries(task['id'])[0])  # the room for its reply is not counted in what was refused

    def test_after_a_compact_the_person_asked_for(self):
        self.kept(20000)
        for text, taken in ((WHOLE, True), (LONG, False)):
            with self.subTest(text=text[:10]):
                if not taken:
                    self.db.settings.set(MAX_RESULT, 512)
                session = self.run_on([writing(text), planning(*FIRST)], [call('kit_read', key='a' * 3000)], [call('kit_read', key='b' * 3000)])['contextId']
                self.script += [answering(*summary())]
                made = self.reach(self.engine.compact(session, {'hostId': 'a41d', 'model': 'small'}, share=0)['task']['id'], *rec.TERMINAL)
                value, = self.summaries(made['id'])
                self.assertEqual([(each['plan'], own_note.LISTED in each) for each in value[PLAN_GIVEN]], [(STEPS, False), (SESSION, not taken)])
                # The next run is given the document by its note beside that.
                task = self.run_on([planning(('Other work', 'pending'))], [writing(NEW)], session=session)
                self.assertEqual(self.said(task, plans.NAME), [plans.UPDATED])
                (self.assertEqual if taken else self.assertNotEqual)(self.said(task), [documents.KEPT.format(2)])

    def test_one_too_long_for_its_model_to_write_is_not_sent_to_be_read(self):
        self.kept(8192)
        session = self.run_on()['contextId']
        text = '# Large\n\n' + 'One line of a long plan.\n' * 1600
        self.db.runs.write_plan_document(session, self.db.runs.newest_activity(session, plans.TYPE)['newest'], lambda _newest: text)
        task = self.run_on([writing(NEW)], [call(documents.NAME, content=NEW, new=True)], session=session)
        refused, kept = self.said(task)
        self.assertIn('too long for you to write it whole again', refused)
        self.assertNotIn(READ_RESULT, refused)
        self.assertEqual(kept, documents.KEPT.format(2))


class TooLongTests(NoteCase):
    """A document too long for its model to write again: that a plan of the project is, only an agent that may write one is told, by its note and by what reads it; any other is to read
    it. That the session's own is, one that may write that is told."""
    TEXT = '# Large\n\n' + 'One line of a long plan.\n' * 1600

    def setUp(self):
        super().setUp()
        self.kept(8192)
        self.fresh(self.TEXT)

    def results(self, task):
        return [event['content'] for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT)]

    def test_only_a_run_that_may_write_the_project_s_plan_is_told_it_of_that_and_each_of_its_own(self):
        real = loop.AgentKind._reviews
        for purpose, number, lacks in (('plan', None, False), ('review', 1, False), ('plan', None, True)):
            # The third works on the plan, and its run has no tool that writes one.
            with self.subTest(purpose=purpose, lacks=lacks), patch.object(loop.AgentKind, '_reviews', (lambda *_given: True) if lacks else real):
                context = self.on(purpose, number)
                task = self.is_done(self.run_on(context, see(), END, tools=(PROJECT_PLANS, *TOOLS)))
                told = [plan_rewrite.TOO_LONG in said for said in (self.noted(task)['content'], self.results(task)[0])]
                self.assertEqual(told, [number is None and not lacks] * 2)
                self.assertEqual('write_project_plan' in self.offered(self.calls[-1]), told[0])
                self.db.runs.write_plan_document(context, task['id'], lambda _newest: self.TEXT)
                task = self.is_done(self.run_on(context, [piece(calls=[writing(NEW)]), done()], END, tools=(PROJECT_PLANS, *TOOLS)))
                self.assertIn('too long for you to write it whole again', self.results(task)[0])

    def test_a_sub_agent_is_not(self):
        self.child('Look.', answering(*see()), answering(*END))
        self.is_done(self.run_on(self.on(), [piece(calls=[spawn('Look.', name='a')]), done()], [piece(calls=[wait('a', seconds=30)]), done()], END, tools=(*ON_PLAN, PROJECT_PLANS)))
        said, = [message['content'] for message in self.asked['Look.'][-1]['messages'] if message['role'] == 'tool']
        self.assertIn('- "Large": ~10,0', said)
        self.assertNotIn(plan_rewrite.TOO_LONG, said)


class ChildTests(Seen, SubagentCase, DocumentCase):
    def test_a_child_reads_what_it_was_handed_writes_none_of_it_and_changes_its_own_steps(self):
        self.db.settings.set(MAX_RESULT, 512)
        mine = [answering(piece(calls=[reads('text#2', section='Part 1')]), done()), answering(piece(calls=[writing(NEW), marks((1, 'completed'))]), done()),
                answering(piece(calls=[planning(('Look again', 'pending'))]), done()), answering(piece('It says.'), done())]
        session = self.kept_by_the_store(LONG, tools=[*ON_PLAN, READ_RESULT])
        begun = own_note.document(own_note.Document(1, LONG, '', '', documents.STARTED_NAMED.format(1), lambda: {'handle': 'text#2'}), own_note.Room(2048, lambda _text: True)).words
        words_first = f'Task A.\n\n{plans.STARTED}\n{plans.compact({"plan": steps(("Look", "pending"))})}\n\n{begun}'
        self.child(words_first, *mine)
        self.script += [answering(piece(calls=[spawn('Task A.', name='a', plan=['Look'], plan_document=True)]), done()), answering(piece(calls=[wait('a', seconds=30)]), done()),
                        answering(piece('Done.'), done())]
        task = self.run_agent(prompt='Again.', context_id=session, tools=[*ON_PLAN, READ_RESULT])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        last = self.asked[words_first][-1]['messages']
        said = [message['content'] for message in last if message['role'] == 'tool']
        self.assertIn('## Part 1', said[0])
        self.assertEqual(said[1:], [documents.PARENTS, plans.UPDATED, plans.UPDATED])
        self.assertNotIn(documents.NAME, self.offered(self.asked[words_first][0]))


class PlanFirstTests(Seen, ApprovalCase):
    """Plan first that ends with an answer, over a document its agent was given the beginning of."""

    def setUp(self):
        super().setUp()
        self.db.settings.set(MAX_RESULT, 512)

    def session(self, text=LONG):
        self.db.settings.set(PLAN_FIRST, False)
        session = self.kept_by_the_store(text, tools=[*TOOLS, 'kit_write'])
        self.db.settings.set(PLAN_FIRST, True)
        return session

    def answers(self, session, *more, **fields):
        return self.run_agent([piece(LISTED), done()], *more, prompt='Again.', context_id=session, **{'tools': [*TOOLS, 'kit_write'], **fields})

    def test_the_question_says_what_it_would_take_the_place_of_and_it_does_once_approved(self):
        session = self.session()
        task = self.answers(session)
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        facts = self.facts(task['id'])
        self.assertEqual((facts['replaces'], 'version' in facts, self.text_of(session), self.written(task['id'])), (1, False, LONG, []))
        sentence = 'This takes the place of version 1, of which the agent saw a part.'
        lines = [line.strip() for line in plan_question_lines(self.asked(task['id']), width=200)]
        self.assertEqual(lines[1], sentence)
        self.assertIn('1. Read the notes.', lines)
        # What it then says of it in the run, and that the agent knows what it answered: it may write it whole again.
        ended = self.approved(task, [piece(calls=[writing(NEW)]), done()], [piece('Done.'), done()])
        self.assertEqual(ended['status']['state'], rec.COMPLETED)
        first, second = self.written(task['id'])
        self.assertEqual({key: first[key] for key in ('version', 'callId', 'from', 'replaces')}, {'version': 2, 'callId': None, 'from': documents.ANSWER, 'replaces': 1})
        self.assertEqual((second['version'], 'replaces' in second), (3, False))
        self.assertEqual((self.mark(session)['version'], self.mark(session)['text']), (2, LISTED))
        self.assertEqual(run_words.plan_written_words({'activityType': documents.TYPE, 'content': first}), f'Plan kept from the answer, version 2: {documents.title_of(LISTED)}')
        self.assertWellFormed(task['id'])

    def test_a_long_one_is_asked_about_whole_for_nothing_else_shows_it(self):
        lines = [f'{number}. Step {number} of a long answer, and what it does.' for number in range(1, 201)]
        answer = '\n'.join(lines)
        self.assertGreater(len(answer), 9000)
        task = self.run_agent([piece(answer), done()], prompt='Again.', context_id=self.session(), tools=[*TOOLS, 'kit_write'])
        facts = self.facts(task['id'])
        self.assertEqual((facts['replaces'], facts['answer']), (1, answer))
        shown = [line.strip() for line in plan_question_lines(self.asked(task['id']), width=200)]
        self.assertEqual([line for line in shown if 'of a long answer' in line], lines)
        # Over none, it is kept as a document, which shows all of it: the question holds its beginning.
        task = self.run_agent([piece(answer), done()], tools=[*TOOLS, 'kit_write'])
        facts = self.facts(task['id'])
        self.assertEqual((facts['version'], len(facts['answer'])), (1, plan_first.ANSWER_CHARS))

    def test_sent_back_it_stays_an_answer_and_the_next_asks_the_same(self):
        session = self.session()
        task = self.answers(session)
        for given in ((plan_first.REVISE, 'Shorter.'), (plan_first.REVISE, '')):
            self.script.append(answering(piece(f'{LISTED}\n3. Check it.'), done()))
            task = self.respond(task['id'], given)
            self.assertEqual((task['status']['state'], self.facts(task['id'])['replaces'], self.text_of(session)), (rec.INPUT_REQUIRED, 1, LONG))
        # Read whole meanwhile, it is replaced as any.
        self.script += self.acting(Pages(), end=LISTED)
        task = self.respond(task['id'], (plan_first.REVISE, 'Read it first.'))
        self.script.clear()
        facts = self.facts(task['id'])
        self.assertEqual((facts['version'], 'replaces' in facts, self.text_of(session)), (2, False, LISTED))

    def test_with_no_yes_the_document_stays(self):
        for given, state in ((None, rec.COMPLETED), (plan_first.STOP, rec.CANCELED)):
            with self.subTest(given=given):
                session = self.session()
                task = self.respond(self.answers(session)['id'], given)
                self.assertEqual((task['status']['state'], self.text_of(session), self.mark(session), self.written(task['id'])), (state, LONG, None, []))
        session = self.session()
        task = self.answers(session, profile='cli')
        self.assertEqual(self.closing(task['id'])['metadata'][ev.TUREEN][plan_first.NOT_APPROVED], plan_first.NOBODY)
        self.assertEqual((self.text_of(session), self.answer_text(task['id'])), (LONG, [rec.text_part(LISTED)]))
        # So a command does not print the older plan as the one that was not approved.
        self.assertEqual((self.closing(task['id'])['metadata'][ev.TUREEN][plan_first.REPLACES], runner.unapproved(self.closing(task['id']))), (1, False))
        self.db.settings.set('approval.wait_seconds', 1)
        session = self.session()
        task = self.reach(self.answers(session)['id'], *rec.TERMINAL)
        self.assertEqual(self.closing(task['id'])['metadata'][ev.TUREEN][plan_first.NOT_APPROVED], plan_first.LATE)
        self.assertEqual(self.text_of(session), LONG)

    def test_a_question_an_older_build_asked_names_the_version_it_kept_at_once(self):
        session = self.session()
        with patch.object(loop.AgentKind, '_replaces', staticmethod(lambda *_given: None)):
            task = self.answers(session)
        self.assertEqual((self.facts(task['id'])['version'], self.text_of(session)), (2, LISTED))
        ended = self.approved(task, [piece(calls=[writing(NEW)]), done()], [piece('Done.'), done()])
        self.assertEqual((ended['status']['state'], self.mark(session)['version'], self.text_of(session)), (rec.COMPLETED, 2, NEW))

    def test_over_one_it_was_given_whole_it_is_as_ever(self):
        session = self.session(WHOLE)
        task = self.answers(session)
        facts = self.facts(task['id'])
        self.assertEqual((facts['version'], 'replaces' in facts, self.text_of(session)), (2, False, LISTED))
        self.assertNotIn('takes the place of', '\n'.join(plan_question_lines(self.asked(task['id']), width=200)))
        # What was answered is seen after the yes: no reading is asked before it is written whole.
        ended = self.approved(task, [piece(calls=[writing(NEW)]), done()], [piece('Done.'), done()])
        self.assertEqual((ended['status']['state'], self.text_of(session)), (rec.COMPLETED, NEW))


class ResultCase(unittest.TestCase):
    """`read_result` alone."""

    def read(self, text, most=2048, media='text/plain', held=None, **args):
        data = text.encode('utf-8')
        self.ids = getattr(self, 'ids', {})
        ref = {'ref': 'text#3', 'artifactId': self.ids.setdefault((text, media), str(uuid.uuid4())), 'mediaType': media, 'size': len(data)}
        return tureen.ReadResult(held).run({'result': ref, **args}, ToolContext(read_artifact=lambda _id: (data, media), result_bytes=most), None)

    def given(self, *args, **more):
        made = self.read(*args, **more)
        self.assertIsNone(made.error)
        self.assertLessEqual(len(made.summary.encode('utf-8')), more.get('most', 2048))
        return made.summary


PAGE = '# The page\n\nIntro.\n\n' + ''.join(f'## Chapter {number}\n\n' + 'Some words of it. ' * 30 + '\n\n### Notes\n\nA note.\n\n' for number in range(1, 9))


class SectionTests(ResultCase):
    def test_a_page_s_first_page_says_that_it_has_sections_and_each_is_read_by_its_heading(self):
        first = self.given(PAGE)
        self.assertEqual(first.splitlines()[-1], '[It has 17 sections: read_result with sections true lists them, and with section reads one.]')
        self.assertIn('[More follows: read_result again with offset ', first)
        for name in ('Chapter 3', 'chapter 3', '#chapter-3', 'The page > Chapter 3'):
            with self.subTest(name=name):
                said = self.given(PAGE, section=name)
                start, end = PAGE.index('## Chapter 3'), PAGE.index('## Chapter 4')
                self.assertIn(f'of {len(PAGE)}, all of the section asked for:\n\n## Chapter 3', said)
                self.assertTrue(said.endswith(PAGE[start:end].strip()))
        # In pages, each offset a character of the whole text, and a name where the heading's words are not enough.
        said = self.given(PAGE, section='The page')
        self.assertIn(', of the section asked for:\n\n# The page', said)
        offset = int(re.search(r'\[More of the section follows: read_result again with section "#the-page" and offset ([0-9]+) to go on\.\]$', said)[1])
        self.assertIn(PAGE[offset:offset + 40], self.given(PAGE, section='#the-page', offset=offset))
        # A later page, one that holds all, and one of a text with one heading say nothing of sections.
        for said in (self.given(PAGE, offset=100), self.given(PAGE, most=65536), self.given('# One\n\n' + 'word ' * 2000)):
            self.assertNotIn(' sections: ', said)

    def test_two_headings_alike_are_told_apart(self):
        said = self.read(PAGE, section='Notes').error
        self.assertIn('text#3 has 8 sections "Notes". Name one of them by what stands after its headings:\n- line ', said)
        self.assertIn('"The page > Chapter 2 > Notes" #notes-1', said)
        self.assertIn('A note.', self.given(PAGE, section='#notes-1'))
        self.assertIn('"The page > Chapter 1 > Notes" #notes', said)
        missing = self.read(PAGE, section='Nowhere').error
        self.assertEqual(missing, 'text#3 has no section "Nowhere". read_result {"result": {"ref": "text#3"}, "sections": true} lists its sections.')

    def test_the_list_is_as_deep_as_it_fits_and_goes_on_in_pages(self):
        said = self.given(PAGE, most=8192, sections=True)
        self.assertEqual(said.splitlines()[0], 'text#3 — its sections, each with about how long it is with all that is in it. To read one: '
                                               'read_result {"result": {"ref": "text#3"}, "section": "…"}')
        self.assertEqual(said.count('- "Notes" #notes'), 8)
        many = ''.join(f'## Part {number}\n\nText {number}.\n\n' for number in range(200))
        found, at, pages = [], 0, 0
        while at is not None:
            said = self.given(many, most=1024, sections=True, offset=at)
            found += re.findall(r'- "(Part [0-9]+)"', said)
            after = re.search(r'\[More follow: read_result \{"result": \{"ref": "text#3"\}, "sections": true, "offset": ([0-9]+)\}\]$', said)
            at, pages = int(after[1]) if after else None, pages + 1
        self.assertEqual(found, [f'Part {number}' for number in range(200)])
        self.assertGreater(pages, 3)
        # Of one section, the smaller ones in it.
        self.assertIn('- "Notes" #notes-1: ~', self.given(PAGE, section='Chapter 2', sections=True))
        self.assertIn('no smaller section in that one', self.read(PAGE, section='#notes-1', sections=True).error)

    def test_what_has_none_or_is_too_long_says_so(self):
        plain = 'word ' * 2000
        for more in ({'sections': True}, {'section': 'Part'}):
            self.assertEqual(self.read(plain, **more).error, 'text#3 has no headings, so it has no sections: read it by offset.')
        with patch.object(tureen, 'SECTIONS_MOST', 1000):
            self.assertIn('is more than 1000 bytes long, so read_result does not look for its sections', self.read(PAGE, sections=True).error)
        # Nobody asked: a long one is not taken apart for its first page, and is as soon as one does.
        with patch.object(tureen, 'UNASKED_MOST', 1000), patch.object(tureen, '_last_sections', {}):
            self.assertNotIn(' sections: ', self.given(PAGE))
            self.assertEqual(tureen._last_sections, {})
            self.assertIn('"Chapter 2"', self.given(PAGE, sections=True))
            self.assertIn('Chapter 3', self.given(PAGE, section='Chapter 3'))
        self.assertIn('offset 5 is outside it', self.read(PAGE, section='Chapter 3', offset=5).error)
        self.assertIn('all of the section asked for', self.given(PAGE, section='Chapter 3', sections=False, offset=0))

    def test_the_comments_of_a_script_are_listed_and_it_is_read_as_ever(self):
        script = '#!/bin/sh\n# Build it.\nmake\n# Test it.\nmake test\n' + 'echo done\n' * 300
        first = self.given(script)
        self.assertTrue(first.startswith('text#3 — characters 0 to '))
        self.assertIn('make test', first)
        self.assertIn('[It has 2 sections: ', first)
        self.assertIn('"Test it."', self.given(script, sections=True))

    def test_a_path_reaches_a_text_with_headings_and_a_skill_s_keeps_its_fence(self):
        stored = json.dumps({'hits': [{'text': PAGE}]})
        said = self.given(stored, media='application/json', path='hits[0].text', section='Chapter 2')
        self.assertIn('text#3 hits[0].text — characters ', said)
        self.assertIn('## Chapter 2', said)
        listed = self.given(stored, media='application/json', path='hits[0].text', sections=True)
        self.assertIn('{"result": {"ref": "text#3"}, "path": "hits[0].text", "section": "…"}', listed)
        said = self.given(PAGE, media=SKILL_MEDIA, section='The page')
        self.assertIn('a file of a skill — characters 0 to ', said)
        self.assertIn('of the section asked for. Its text is between the two lines below', said)
        self.assertIn('----- skill file text#3 -----\n# The page', said)
        self.assertRegex(said, r'\n\[More of the section follows: read_result again with section "#the-page" and offset [0-9]+ to go on\.\]$')
        self.assertIn(' sections: read_result with sections true', self.given(PAGE, media=SKILL_MEDIA))

    def test_only_a_page_of_the_agent_s_own_plan_says_what_it_gave(self):
        self.assertIsNone(self.read(PAGE).facts)
        made = self.read(PAGE, held=lambda handle: {'plan': SESSION, 'version': 4} if handle == 'text#3' else None, section='Chapter 3')
        start, end = PAGE.index('## Chapter 3'), PAGE.index('\n\n## Chapter 4')
        self.assertEqual(made.facts, {PLAN_GIVEN: {'plan': SESSION, 'version': 4, 'document': {'from': start, 'to': end, 'of': len(PAGE)}}})


class ChatTests(LoopCase):
    def test_a_chat_reads_a_stored_text_by_its_headings(self):
        self.script += [answering(piece(calls=[call('kit_store', kind='text', text=PAGE)]), done()), answering(piece(calls=[reads(section='Chapter 5')]), done()),
                        answering(piece('Read.'), done())]
        task = self.turn(prompt='Read it.', names=('kit_store', READ_RESULT))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        said = self.stored_of(task['id'], ev.TOOL_CALL_RESULT)[-1]
        self.assertIn('all of the section asked for:\n\n## Chapter 5', said['content'])
        self.assertNotIn(PLAN_GIVEN, json.dumps(said))


class ClientTests(McpCase):
    def test_an_outside_client_reads_one_by_its_headings(self):
        one = self.client()
        one.tool('kit_store', {'kind': 'text', 'text': PAGE})
        self.assertIn('## Chapter 5', words(one.tool('read_result', {'result': {'ref': 'text#1'}, 'section': 'Chapter 5'})))
        self.assertIn('- "Chapter 5": ~', words(one.tool('read_result', {'result': {'ref': 'text#1'}, 'sections': True})))


if __name__ == '__main__':
    unittest.main()
