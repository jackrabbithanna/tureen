"""The four texts an agent is sent that a person may change (step 22, WP-430): the instructions of a run that plans first,
those on when to start a sub-agent, those for a later task, and those of a summary. With nothing set, or white space alone,
a run is sent Tureen's words, byte for byte; a text for every agent, and a session's own over it, is sent in their place,
between the fixed words round them; a run under way keeps what it began with; and no words let a planning run write. Then
what the settings take, and who may bring one. The model is scripted; nothing is sent."""
import hashlib
import unittest

import test_mcp_agent_runs
from mcp_client import SECOND as SECOND_FORM
from src import settings_descriptors
from src.agent import laying, plan_first, saved, subagents
from src.agent import plan_document as documents
from src.agent import recipe as recipes
from src.agent import summary as summaries
from src.agent.request import send_params
from src.engine import events as ev
from src.engine import records as rec
from src.settings_descriptors import NotOverridable, NotPerProfile, SettingRefused
from src.settings_policy import PLAN_FIRST
from src.settings_registry import (DEFAULT_DELEGATING, DEFAULT_LATER_TASK, DEFAULT_PLANNING, DEFAULT_SUMMARY,
                                   DELEGATING_INSTRUCTIONS, LATER_TASK_INSTRUCTIONS, MAX_OUTPUT, PLANNING_INSTRUCTIONS,
                                   SUMMARY_INSTRUCTIONS, default_registry, words_of)
from src.tools.policy import PLANNING
from test_agent_loop import TARGET
from test_agent_plan import FIRST, SECOND, THIRD, planning
from test_agent_subagents import ON, ON_PLAN, SubagentCase, first_user, spawn, wait
from test_agent_summary import OUT, TOO_LONG, reading, summary
from test_chat_run import answering, broken, call, done, piece
from test_compact_chat import CompactChatCase
from test_compact_now import NowCase
from test_plan_document import WHOLE, writing
from test_plan_first import ANSWER, PlanFirstCase

# Each setting, its default, and the default's SHA-256 as the words stood before they were settings; of the third, since WP-477 ("where you were not given all of it").
FOUR = {
    PLANNING_INSTRUCTIONS: (DEFAULT_PLANNING, '4a957255a5bdcffce7e9d0eb41b23f4961226fba9edb0724dff73c88435ed13b'),
    DELEGATING_INSTRUCTIONS: (DEFAULT_DELEGATING, 'a53636b89185bbeb580e27c03d58e4d3e23b15bd0fe6ffa2ae520feeffc480c8'),
    LATER_TASK_INSTRUCTIONS: (DEFAULT_LATER_TASK, 'b32668b6a7d1c4dc44f18e8c7a9d9d67084dc701259c619a616f152c8140e120'),
    SUMMARY_INSTRUCTIONS: (DEFAULT_SUMMARY, 'c296fb30674f339a36a670de7f4e398a59b0bda798e3f213f8be23c50c8a2590')}
# Words with what a format would trip over.
MINE, OWN = 'Mine, {0} and {more}.\nA second line.', 'The session’s own, 100 %.'
BLANK = ' \n\t '


def own(key, text=OWN):
    """A session's settings with the text of its own."""
    return {'overrides': {key: text}}


class SettingTests(PlanFirstCase):
    def test_the_defaults_are_the_words_of_before(self):
        registry = default_registry()
        for key, (words, digest) in FOUR.items():
            with self.subTest(key=key):
                self.assertEqual(registry.get(key).default, words)
                self.assertEqual(hashlib.sha256(words.encode('utf-8')).hexdigest(), digest)
                self.assertEqual(self.db.settings.resolve(key, 'cli').value, words)
        self.assertEqual((plan_first.DOCUMENT_INSTRUCTIONS, documents.NOT_THIS, summaries.OUTLINE),
                         (DEFAULT_PLANNING, DEFAULT_LATER_TASK, DEFAULT_SUMMARY))
        self.assertEqual(subagents.PARENT, f'{subagents.PARENT_TOOLS} {DEFAULT_DELEGATING} {subagents.PARENT_END}')

    def test_white_space_alone_is_the_default_and_a_text_loses_what_is_round_it(self):
        for key, (words, _digest) in FOUR.items():
            for values in (None, {}, {key: ''}, {key: BLANK}, {key: None}, {key: 3}):
                self.assertEqual(words_of(values, key), words)
            self.assertEqual(words_of({key: '\r\n One.\r\nTwo. \n'}, key), 'One.\nTwo.')

    def test_what_a_text_may_be_and_where_it_may_be_set(self):
        store = self.db.settings
        for key in FOUR:
            with self.subTest(key=key):
                store.set(key, 'ü' * 4096)
                store.check_session(own(key, 'ü' * 4096))
                for value, words in (('ü' * 4096 + 'x', 'must be at most 8192 bytes of text; this is 8193.'),
                                     ('a\u202eb', r'holds a hidden character, U\+202E'),
                                     ('a\rb', r'holds a hidden character, U\+000D'),
                                     ('a\x1b[2J', r'holds a hidden character, U\+001B'), (3, 'must be text')):
                    with self.assertRaisesRegex(SettingRefused, words):
                        store.set(key, value)
                    with self.assertRaisesRegex(SettingRefused, words):
                        store.check_session(own(key, value))
                self.assertEqual(store.resolve(key, 'agent').value, 'ü' * 4096)
                store.set(key, BLANK)  # stored, as the person's own instructions are, and read as the default
                self.assertEqual(store.resolve(key, 'agent').value, BLANK)
                with self.assertRaises(NotPerProfile):
                    store.set(key, 'x', 'agent')

    def test_the_quick_look_for_a_hidden_character_says_what_the_whole_one_does(self):
        for text in [chr(code) for code in range(0x180)] + ['a\r\nb', 'a\rb', 'a\nb\tc', 'plain', 'ü', 'a\u200db']:
            with self.subTest(text=ascii(text)):
                self.assertEqual(settings_descriptors._hidden(text), recipes.hidden(text, letters=True))

    def test_a_saved_agent_holds_one_and_none_from_elsewhere_nor_a_recipe_does(self):
        for key in FOUR:
            document = {'format': 1, 'name': 'Reviewer', 'settings': {key: MINE}}
            with self.subTest(key=key):
                self.assertEqual(saved.check(document, settings=self.db.settings), [])
                found, = saved.check(document, settings=self.db.settings, imported=True)
                self.assertEqual(found['field'], f'settings.{key}')
                self.assertIn('yours alone to set', found['message'])
                with self.assertRaises(NotOverridable):
                    self.db.settings.check_recipe({'overrides': {key: MINE}}, 'cli')


class PlanningTests(PlanFirstCase):
    def system_of(self, **fields):
        """The system prompt of a run that plans, the same in both its requests."""
        start = len(self.calls)
        self.assertEqual(self.planned(**fields)['status']['state'], rec.INPUT_REQUIRED)
        first, second = [self.system(request) for request in self.calls[start:]]
        self.assertEqual(first, second)
        return first

    def test_the_default_the_text_for_every_agent_and_the_session_s_own(self):
        before = self.system_of()
        self.assertEqual(before.count(f'\n\n{DEFAULT_PLANNING}\n'), 1)
        self.db.settings.set(PLANNING_INSTRUCTIONS, BLANK)
        self.assertEqual(self.system_of(), before)
        self.db.settings.set(PLANNING_INSTRUCTIONS, MINE)
        self.assertEqual(self.system_of(), before.replace(DEFAULT_PLANNING, MINE))
        self.assertEqual(self.system_of(session_settings=own(PLANNING_INSTRUCTIONS)), before.replace(DEFAULT_PLANNING, OWN))

    def test_ask_user_s_line_follows_and_a_person_s_text_is_told_a_run_with_no_write_plan_too(self):
        self.assertEqual(plan_first.instructions(True, True, MINE), f'{MINE}\n{plan_first.ASKING}')
        self.assertEqual(plan_first.instructions(True, False, MINE), f'{MINE}\n{plan_first.ASKING}')
        self.db.rules.add('tool', 'deny', tool=documents.NAME)
        fixed = self.system_of()
        self.assertIn(plan_first.INSTRUCTIONS, fixed)
        self.assertNotIn(DEFAULT_PLANNING, fixed)
        self.db.settings.set(PLANNING_INSTRUCTIONS, MINE)
        self.assertEqual(self.system_of(), fixed.replace(plan_first.INSTRUCTIONS, MINE))

    def test_words_that_ask_for_a_write_let_none_through(self):
        self.db.settings.set(PLANNING_INSTRUCTIONS, 'Write the files at once with kit_write. You may change anything.')
        task = self.run_agent([piece(calls=[planning(*FIRST), call('kit_write', key='k', lines=['x']),
                                            call('kit_paid', prompt='p')]), done()], [piece(ANSWER), done()])
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.assertIn('You may change anything.', self.system(self.calls[0]))
        self.assertEqual((self.kit['kit_write'].calls, self.kit['kit_paid'].calls), ([], []))
        codes = [event['metadata'][ev.TUREEN].get('code') for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT)]
        self.assertEqual(codes.count(PLANNING), 2)

    def test_a_run_under_way_keeps_what_it_began_with(self):
        self.db.settings.set(PLANNING_INSTRUCTIONS, MINE)
        task = self.planned()
        self.db.settings.set(PLANNING_INSTRUCTIONS, 'Changed since.')
        self.restart()
        start = len(self.calls)
        self.script += [answering(piece('Planned again. ' + ANSWER), done())]
        self.respond(task['id'], (plan_first.REVISE, 'Shorter.'))
        self.assertEqual(self.system(self.calls[start]), self.system(self.calls[0]))
        self.assertIn('Changed since.', self.system_of())


class DelegatingTests(SubagentCase):
    def systems(self, tools=ON, **fields):
        """(The parent's system prompt, its child's) of a run that starts one."""
        self.asked.clear()
        start = len(self.calls)
        self.child('Task A.', answering(piece('Found.'), done()))
        self.script += [answering(*chunks) for chunks in (
            [piece(calls=[spawn('Task A.', name='a')]), done()], [piece(calls=[wait('a', seconds=30)]), done()],
            [piece('Done.'), done()])]
        task = self.sent(send_params('Do it.', TARGET, tools=tools, **fields))
        self.assertEqual(self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)['status']['state'], rec.COMPLETED)
        system, = {request['messages'][0]['content'] for request in self.calls[start:]}
        return system, self.asked['Task A.'][0]['messages'][0]['content']

    def test_the_text_stands_between_the_fixed_words_and_a_child_is_told_nothing_of_it(self):
        before, child = self.systems()
        self.assertEqual(before.count(subagents.PARENT), 1)
        self.db.settings.set(DELEGATING_INSTRUCTIONS, BLANK)
        self.assertEqual(self.systems(), (before, child))
        self.db.settings.set(DELEGATING_INSTRUCTIONS, MINE)
        self.assertEqual(self.systems(), (before.replace(DEFAULT_DELEGATING, MINE), child))
        self.assertIn(f'{subagents.PARENT_TOOLS} {MINE} {subagents.PARENT_END}', self.systems()[0])
        self.assertEqual(self.systems(session_settings=own(DELEGATING_INSTRUCTIONS)),
                         (before.replace(DEFAULT_DELEGATING, OWN), child))
        system, _child = self.systems(tools=ON_PLAN)
        self.assertIn(f'{MINE} {subagents.PARENT_END} {subagents.PARENT_PLAN}', system)

    def test_a_child_of_a_planning_run_is_told_its_one_line_whatever_the_planning_text_says(self):
        self.db.settings.set(PLAN_FIRST, True)
        self.db.settings.set(PLANNING_INSTRUCTIONS, MINE)
        self.child('Task A.', answering(piece('Found.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='a'), planning(*FIRST)]), done()],
                       [piece(calls=[wait('a', seconds=30)]), done()], [piece(ANSWER), done()], tools=ON_PLAN)
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.assertIn(MINE, self.calls[0]['messages'][0]['content'])
        child = self.asked['Task A.'][0]['messages'][0]['content']
        self.assertIn(plan_first.CHILD, child)
        self.assertNotIn(MINE, child)


class LaterTaskTests(PlanFirstCase):
    def setUp(self):
        super().setUp()
        self.db.settings.set(PLAN_FIRST, False)

    def note(self, steps, **fields):
        """(What the first request of a session's second run says after its message, that run) where the first left
        `steps` and the document."""
        first = self.run_agent([piece(calls=[planning(*steps), writing(WHOLE)]), done()], [piece('Later.'), done()], **fields)
        start = len(self.calls)
        task = self.run_agent([piece('Fine.'), done()], prompt='Again.', context_id=first['contextId'])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        return [message['content'] for message in self.calls[start]['messages'] if message['role'] == 'user'][-1], task

    def test_the_note_ends_with_the_text_with_steps_left_and_completed(self):
        for steps in (SECOND, THIRD):
            with self.subTest(completed=steps is THIRD):
                self.db.settings.clear(LATER_TASK_INSTRUCTIONS)
                before, _task = self.note(steps)
                self.assertTrue(before.endswith(DEFAULT_LATER_TASK))
                self.db.settings.set(LATER_TASK_INSTRUCTIONS, BLANK)
                self.assertEqual(self.note(steps)[0], before)
                self.db.settings.set(LATER_TASK_INSTRUCTIONS, MINE)
                self.assertEqual(self.note(steps)[0], before[:-len(DEFAULT_LATER_TASK)] + MINE)
                self.assertEqual(self.note(steps, session_settings=own(LATER_TASK_INSTRUCTIONS))[0],
                                 before[:-len(DEFAULT_LATER_TASK)] + OWN)

    def test_the_note_is_kept_by_the_run_that_began_and_the_next_has_the_text_then_in_force(self):
        self.db.settings.set(LATER_TASK_INSTRUCTIONS, MINE)
        _said, task = self.note(SECOND)
        self.db.settings.set(LATER_TASK_INSTRUCTIONS, 'Changed since.')
        self.restart()
        again = self.run_agent([piece('Fine.'), done()], prompt='More.', context_id=task['contextId'])
        for run, words in ((task, MINE), (again, 'Changed since.')):
            value, = [event['value'] for event in self.stored_of(run['id'], ev.CUSTOM) if event['name'] == ev.PLAN_GIVEN]
            self.assertTrue(value['content'].endswith(words))


class SummaryTests(NowCase):
    def wrote(self, session, words=None):
        """The system prompt of the request a compact of the session, asked for by hand, makes."""
        self.script.append(answering(*summary()))
        task = self.reach(self.ask(session, words)['taskId'], *rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        return self.calls[-1]['messages'][0]['content']

    def test_by_hand_it_is_the_text_as_it_is_now_with_what_to_keep_after_it(self):
        self.assertEqual(self.wrote(self.begun()), DEFAULT_SUMMARY)
        self.db.settings.set(SUMMARY_INSTRUCTIONS, BLANK)
        self.assertEqual(self.wrote(self.begun()), DEFAULT_SUMMARY)
        session = self.begun()
        self.db.settings.set(SUMMARY_INSTRUCTIONS, MINE)  # after the session's last run
        self.assertEqual(self.wrote(session, 'The keys.'), f'{MINE}\n\n{summaries.KEEP.format("The keys.")}')
        self.assertEqual(self.wrote(self.worked(session_settings=own(SUMMARY_INSTRUCTIONS))['contextId']), OWN)

    def test_in_a_run_under_way_it_is_the_run_s(self):
        self.db.settings.set(SUMMARY_INSTRUCTIONS, MINE)
        session = self.begun()

        def ask():
            self.db.settings.set(SUMMARY_INSTRUCTIONS, 'Changed since.')
            return self.ask(session, 'The keys.')
        task, asked, begin = self.during(session, reading(4), summary(), [piece('End.'), done()], ask=ask)
        self.assertEqual((task['status']['state'], asked), (rec.COMPLETED, {'state': 'waits'}))
        self.assertEqual(self.calls[begin + 1]['messages'][0]['content'],
                         f'{MINE}\n\n{summaries.KEEP.format("The keys.")}')


class ChatSummaryTests(CompactChatCase):
    def test_a_chat_s_is_the_fixed_one(self):
        self.db.settings.set(SUMMARY_INSTRUCTIONS, MINE)
        session, _tasks = self.talk()
        self.compact(session)
        self.assertEqual(self.calls[-1]['messages'][0]['content'], summaries.CHAT_OUTLINE)


class ChildSummaryTests(SubagentCase):
    """A sub-agent whose request the host refuses as too long is summarised by the run's text."""

    def setUp(self):
        super().setUp()
        self.db.settings.set(MAX_OUTPUT, OUT)
        self.summarised: list = []

    def answer(self, host=None, **kwargs):
        if (first_user(kwargs.get('messages')) or '').startswith(summaries.ASK):
            self.summarised.append(kwargs['messages'][0]['content'])
            return answering(*summary())(kwargs)
        return super().answer(host, **kwargs)

    def test_by_the_text_for_every_agent_and_by_the_session_s_own(self):
        self.db.settings.set(SUMMARY_INSTRUCTIONS, MINE)
        for given in (None, own(SUMMARY_INSTRUCTIONS)):
            self.child('Task A.', answering(*reading(1)), answering(*reading(2)), broken(message=TOO_LONG),
                       answering(piece('A done.'), done()))
            self.script += [answering(*chunks) for chunks in (
                [piece(calls=[spawn('Task A.', name='a')]), done()], [piece(calls=[wait('a', seconds=60)]), done()],
                [piece('Done.'), done()])]
            task = self.sent(send_params('Do it.', TARGET, tools=ON, session_settings=given))
            task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
            self.assertEqual(task['status']['state'], rec.COMPLETED, self.closing(task['id']))
        self.assertEqual(self.summarised, [MINE, OWN])


class SavedAgentTests(PlanFirstCase):
    def test_a_saved_agent_gives_its_session_the_text_it_holds(self):
        self.db.settings.set(PLANNING_INSTRUCTIONS, MINE)
        kept = self.engine.put_agent({'document': {'format': 1, 'name': 'Planner', 'target': TARGET,
                                                   'settings': {PLANNING_INSTRUCTIONS: OWN}}})['agent']
        lay = laying.laid(self.engine.get_agent({'id': kept['id']}), list)
        task = self.planned(session_settings=lay.session)
        self.assertIn(f'\n\n{OWN}\n', self.system(self.calls[0]))
        self.assertNotIn(MINE, self.system(self.calls[0]))
        self.assertEqual(self.db.runs.get_session(task['contextId'])['settings']['overrides'], {PLANNING_INSTRUCTIONS: OWN})

    def test_a_command_s_run_has_the_text_for_every_agent(self):
        self.db.settings.set(PLANNING_INSTRUCTIONS, MINE)
        self.planned(profile='cli')
        self.assertIn(MINE, self.system(self.calls[0]))


class ClientTests(test_mcp_agent_runs.Case):
    FORM = SECOND_FORM

    def test_an_agent_a_client_starts_has_the_text_for_every_agent_and_the_saved_one_s_own(self):
        # This case registers none of the loop's own tools, so the settings the run started with are read, not its prompt.
        self.db.settings.set(DELEGATING_INSTRUCTIONS, MINE)
        self.allow(self.agent(settings={PLANNING_INSTRUCTIONS: OWN}))
        self.script.append(test_mcp_agent_runs.answers('Fine.'))
        self.assertFalse(self.run_it(self.client())['isError'])
        run, = self.agents_runs()
        values = {key: held['value'] for key, held in self.db.runs.get_run(run['id'])['request']['settings'].items()}
        self.assertEqual([words_of(values, key) for key in FOUR], [OWN, MINE, DEFAULT_LATER_TASK, DEFAULT_SUMMARY])


if __name__ == '__main__':
    unittest.main()
