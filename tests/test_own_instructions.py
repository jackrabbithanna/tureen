"""The person's own instructions for every agent (`agent.own_instructions`, step 17, WP-373): in the system prompt of an
agent of the tab, a saved one, a recipe's and a sub-agent, once and in their place; not in a chat's nor in that of an agent
an outside client started; taken once into the run's log; and with none, not a byte of a request is another. The setting's
row is in test_preferences.py, its import in test_settings_import.py. The model is scripted throughout."""
import os
import unittest
from types import SimpleNamespace

import test_mcp_agent_runs
from mcp_client import SECOND
from src.agent import instructions, laying, own_instructions, skill_list
from src.agent.loop import system_prompt
from src.agent.request import send_params
from src.engine import events as ev
from src.engine import records as rec
from src.settings_descriptors import NotOverridable, NotPerProfile, SettingRefused
from src.settings_registry import OWN_INSTRUCTIONS
from test_agent_loop import TARGET
from test_agent_subagents import RecipeFolderCase, spawn, spawn_recipe, tidy, wait
from test_chat_run import LoopCase, answering, call, done, piece
from test_new_agent import NewAgentCase
from test_recipe_agent import Case as RecipeAgentCase, for_agent

TEXT = 'Answer in British English.\nNever commit for me.'
BLOCK = own_instructions.block({'content': TEXT})


class Own:
    """What the cases share: the setting, and the run's events that hold it."""

    def set(self, text=TEXT):
        self.engine.set_setting({'key': OWN_INSTRUCTIONS, 'value': text})

    def kept(self, task_id):
        return [event for event in self.stored_of(task_id, ev.CUSTOM) if event['name'] == ev.OWN_INSTRUCTIONS]

    def project(self, text='Use tabs.\n'):
        """An `AGENTS.md` in the working folder, read unasked; its block."""
        folder, = self.db.folders.folders()
        self.engine.update_folder({'id': str(folder['id']), 'instructions': 'yes'})
        with open(os.path.join(self.work, instructions.NAME), 'w', encoding='utf-8') as stream:
            stream.write(text)
        return instructions.block({'content': text, 'cut': False})

    def assertPlaced(self, system, *before, last=None):
        """The block stands once in `system`, after each of `before`, and before `last`, which ends it."""
        self.assertEqual((system.count(BLOCK), system.count(own_instructions.WORDS)), (1, 1))
        for part in before:
            self.assertIn(part, system)
            self.assertLess(system.index(part), system.index(BLOCK))
        if last is not None:
            self.assertTrue(system.endswith(f'\n\n{last}'), system[-200:])
            self.assertLess(system.index(BLOCK), system.rindex(last))


class BlockTests(unittest.TestCase):
    def test_the_block_s_words_and_its_place(self):
        self.assertEqual(BLOCK, 'The person who runs you wrote the following for every agent of theirs. Follow it where it '
                                'does not go against the rules above; it permits nothing that the rules or the folders do '
                                f'not.\n{TEXT}\n----- end of the person\'s instructions -----')
        for value in (None, {}, {'content': 3}, 'x'):
            self.assertIsNone(own_instructions.block(value))
        made = system_prompt('Be brief.', [], [], folder='FOLDER', project='PROJECT', skills='SKILLS', planning='PLAN',
                             own='OWN')
        self.assertTrue(made.endswith('FOLDER\n\nPROJECT\n\nOWN\n\nSKILLS\n\nPLAN\n\nBe brief.'))
        self.assertEqual(made.replace('OWN\n\n', ''), system_prompt('Be brief.', [], [], folder='FOLDER',
                                                                   project='PROJECT', skills='SKILLS', planning='PLAN'))

    def test_a_line_that_reads_as_the_last_ends_nothing(self):
        emitted: list = []

        class Held:
            def __enter__(self):
                return self

            def __exit__(self, *_given):
                return False
        ends = own_instructions.ENDS
        context = SimpleNamespace(settings={OWN_INSTRUCTIONS: f'\nOne.\r\n{ends}  \r\n\t{ends}\nTwo.\n'}, profile='tab',
                                  request={'kind': 'agent'}, history=lambda: list(enumerate(emitted)), holding=Held,
                                  emit=emitted.append)
        self.assertTrue(own_instructions.take(context))
        self.assertFalse(own_instructions.take(context))  # the log has it
        event, = emitted
        self.assertEqual(event['value'], {'content': f'One.\n {ends}  \n \t{ends}\nTwo.'})
        lines = own_instructions.block(event['value']).split('\n')
        self.assertEqual((lines.count(ends), lines[-1]), (1, ends))
        # Another agent's event of the name is not the run's.
        self.assertIsNone(own_instructions.kept([dict(event, subagentRunId='c1')]))


class RunTests(Own, NewAgentCase):
    def test_a_tab_s_agent_and_a_saved_one_are_sent_it_after_the_project_s_file_and_before_their_own(self):
        self.set()
        project = self.project()
        saved = self.engine.put_agent({'document': {'format': 1, 'name': 'Reviewer', 'target': TARGET,
                                                    'system': 'Review only.'}})['agent']
        lay = laying.laid(self.engine.get_agent({'id': saved['id']}), list)
        for number, (system, given) in enumerate(((None, {}), (lay.system, {'system': lay.system}))):
            with self.subTest(system=system):
                task = self.new_agent([piece(calls=[call('read', path='notes.txt')]), done()], [piece('Done.'), done()],
                                      **given)
                self.assertEqual(task['status']['state'], rec.COMPLETED)
                first, second = self.system(2 * number), self.system(2 * number + 1)
                self.assertPlaced(first, f'Your working folder is {self.work};', project,
                                  last=system or self.db.settings.resolve('agent.system_prompt', 'tab').value)
                self.assertIn(f'{project}\n\n{BLOCK}\n\n', first)
                self.assertEqual(first, second)
                event, = self.kept(task['id'])
                self.assertEqual((event['value'], 'subagentRunId' in event), ({'content': TEXT}, False))
                # In the system prompt alone, and in the log before the first turn.
                self.assertNotIn('British', str(self.given(2 * number)[1:]))
                kinds = [event.get('name') or event.get('stepName') for _s, event in self.stored(task['id'])]
                self.assertLess(kinds.index(ev.OWN_INSTRUCTIONS), kinds.index('turn 1'))

    def test_a_command_s_agent_with_no_folder_is_sent_it(self):
        self.set()
        task = self.run_agent([piece('Done.'), done()], profile='cli', system='Be quick.')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertPlaced(self.system(), last='Be quick.')

    def test_with_none_or_white_space_alone_nothing_is_kept_and_no_byte_of_a_request_changes(self):
        self.project()

        def ran():
            task = self.new_agent([piece('Done.'), done()])
            self.assertEqual(task['status']['state'], rec.COMPLETED)
            return task['id'], {key: value for key, value in self.calls[-1].items() if key != 'cancellable'}
        never, before = ran()
        self.set(' \n\t ')
        spaces, blank = ran()
        self.set()
        with_it, after = ran()
        self.engine.clear_setting({'key': OWN_INSTRUCTIONS})
        cleared, again = ran()
        self.assertEqual([len(self.kept(task_id)) for task_id in (never, spaces, with_it, cleared)], [0, 0, 1, 0])
        self.assertEqual((blank, again), (before, before))
        # And with it, the block and the empty line after it are all the request has more.
        system = after['messages'][0]['content']
        self.assertEqual(system.replace(f'{BLOCK}\n\n', ''), before['messages'][0]['content'])
        self.assertEqual({**after, 'messages': after['messages'][1:]}, {**before, 'messages': before['messages'][1:]})

    def test_a_change_reaches_the_next_run_and_a_new_engine_sends_what_the_log_holds(self):
        self.set()
        folder, = self.db.folders.folders()
        self.engine.update_folder({'id': str(folder['id']), 'trust': 'ask'})
        task = self.new_agent([piece(calls=[call('edit', path='notes.txt', old_text='two', new_text='TWO')]), done()],
                              [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.set('Answer in French.')
        self.restart()
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual((self.system(1), len(self.kept(task['id']))), (self.system(0), 1))
        self.assertIn(BLOCK, self.system(1))
        self.new_agent([piece('Fait.'), done()])
        self.assertIn('\nAnswer in French.\n', self.system(2))
        self.assertNotIn(TEXT, self.system(2))

    def test_a_run_that_began_with_none_is_not_given_it_later(self):
        folder, = self.db.folders.folders()
        self.engine.update_folder({'id': str(folder['id']), 'trust': 'ask'})
        task = self.new_agent([piece(calls=[call('edit', path='notes.txt', old_text='two', new_text='TWO')]), done()],
                              [piece('Done.'), done()])
        self.set()
        self.respond(task['id'], 'allow_once')
        self.assertEqual((self.system(1), self.kept(task['id'])), (self.system(0), []))

    def test_asked_first_about_the_project_s_file_the_run_keeps_it_once(self):
        self.set()
        self.project()
        folder, = self.db.folders.folders()
        self.engine.update_folder({'id': str(folder['id']), 'instructions': 'ask'})
        task = self.new_agent([piece('Done.'), done()])
        self.assertEqual((task['status']['state'], self.calls), (rec.INPUT_REQUIRED, []))
        self.respond(task['id'], instructions.READ)
        self.assertEqual(len(self.kept(task['id'])), 1)
        self.assertPlaced(self.system(), instructions.PROJECT_ENDS)

    def test_the_setting_is_the_person_s_for_every_agent_alone(self):
        store = self.db.settings
        with self.assertRaises(NotPerProfile):
            store.set(OWN_INSTRUCTIONS, 'x', 'agent')
        with self.assertRaises(NotOverridable):
            store.check_session({'overrides': {OWN_INSTRUCTIONS: 'x'}})
        store.set(OWN_INSTRUCTIONS, 'ü' * 4096)
        for value, words in (('ü' * 4096 + 'x', 'must be at most 8192 bytes of text; this is 8193.'),
                             ('a\x1b[2J', r'holds a hidden character, U\+001B'),
                             ('a\u2066b', r'holds a hidden character, U\+2066'),
                             # A joiner is writing only between two letters: not at an end, nor beside a space.
                             ('ab\u200c', r'holds a hidden character, U\+200C'),
                             ('a \u200db', r'holds a hidden character, U\+200D')):
            with self.subTest(words=words), self.assertRaisesRegex(SettingRefused, words):
                store.set(OWN_INSTRUCTIONS, value)
        self.assertEqual(store.resolve(OWN_INSTRUCTIONS, 'agent').value, 'ü' * 4096)
        # Persian writes a non-joiner inside a word, and the scripts of India a joiner: a person's own words hold them.
        for written in ('\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645', '\u0915\u094d\u200d\u0937'):
            store.set(OWN_INSTRUCTIONS, written)
            self.assertEqual(store.resolve(OWN_INSTRUCTIONS, 'agent').value, written)


class RecipeTests(Own, RecipeAgentCase):
    def test_a_prompt_recipe_s_agent_is_sent_it_before_the_recipe_s_own(self):
        self.set()
        task = self.run_recipe(for_agent(system='Keep each line short.'), [piece('Tidied.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertPlaced(self.system(), f'Your working folder is {self.work};', last='Keep each line short.')


class ChildTests(Own, RecipeFolderCase):
    def test_a_sub_agent_and_a_recipe_run_as_one_are_sent_what_the_run_kept_once(self):
        self.set()
        project = self.project()
        self.chosen = [self.keep(tidy(system='Keep each line short.'))['id']]
        path = os.path.join(self.work, 'notes.txt')
        self.child('Plain task.', answering(piece('Did it.'), done()))
        self.child(f'Tidy {path}.', answering(piece('Tidied.'), done()))

        def changing(kwargs):
            self.db.settings.set(OWN_INSTRUCTIONS, 'Changed since.')  # after the run took it, before a child asks
            return answering(piece(calls=[spawn('Plain task.', name='p')]), done())(kwargs)
        self.script.append(changing)
        task = self.go([piece(calls=[wait('p', seconds=30)]), done()],
                       [piece(calls=[spawn_recipe('Tidy', {'file': 'notes.txt'}, name='t')]), done()],
                       [piece(calls=[wait('t', seconds=30)]), done()], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        for request in (self.calls[0], self.calls[-1], *self.asked['Plain task.'], *self.asked[f'Tidy {path}.']):
            system = request['messages'][0]['content']
            self.assertPlaced(system, project)
            self.assertNotIn('Changed since', system)
        self.assertPlaced(self.asked[f'Tidy {path}.'][0]['messages'][0]['content'], last='Keep each line short.')
        event, = self.kept(task['id'])
        self.assertNotIn('subagentRunId', event)
        self.assertWellFormed(task['id'])


class ChatTests(Own, LoopCase):
    def test_a_chat_is_not_sent_it(self):
        self.set()
        task = self.made()
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertTrue(self.calls)
        self.assertNotIn('British', str(self.calls))
        self.assertEqual(self.kept(task['id']), [])


class ClientTests(Own, test_mcp_agent_runs.Case):
    FORM = SECOND

    def test_an_agent_a_client_starts_is_not_sent_it_and_the_same_one_of_the_person_s_is(self):
        self.set()
        self.allow(self.agent(system='Review only.'))
        self.script.append(test_mcp_agent_runs.answers('Fine.'))
        self.assertFalse(self.run_it(self.client())['isError'])
        run, = self.agents_runs()
        self.assertTrue(self.given()[0]['content'].endswith('Review only.'))
        self.assertNotIn('British', str(self.calls))
        self.assertEqual(self.kept(run['id']), [])
        self.script.append(test_mcp_agent_runs.answers('Fine.'))
        task = self.sent(send_params('Do it.', TARGET, system='Review only.'))
        self.reach(task['id'], rec.COMPLETED)
        self.assertPlaced(self.given(1)[0]['content'], last='Review only.')


class SkillListTests(unittest.TestCase):
    def test_no_reader_of_the_log_s_other_texts_takes_it_for_its_own(self):
        event = ev.custom(ev.OWN_INSTRUCTIONS, {'content': TEXT})
        self.assertEqual((instructions.kept([event]), skill_list.kept([event])), (None, None))


if __name__ == '__main__':
    unittest.main()
