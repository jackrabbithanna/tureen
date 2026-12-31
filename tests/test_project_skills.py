"""A project's skills in an agent's run (step 13, WP-302, `agent.project_skills`): asked about once and kept on the
folder's grant, for a folder granted for the run alone each time and never where nobody can answer; asked in one stop with
the project's instructions file, whose question is as it was; offered in the run's list before any other of their name; the
tools of skills over them, and the switch turned off since; no script of theirs judged by what the person said of skills,
and those above the run's folders shown to a contained command, read-only; the home folder's own never taken for them;
the note's words and the terminal's; and a run in a folder with none, which sends and keeps what it did.

Every skill is one the test wrote under its temporary folder, and none of their files is run; the model is the chat's
scripted host. The walk's own rules are `test_skill_project`'s."""
import os
import shutil
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import test_agent_subagents as children
import test_engine
from script_kit import CONTAINED, ScriptCase, shell
from skill_kit import built_in, write_skill
from src.agent import instructions, project_skills, skill_list, skill_scripts, skill_tools
from src.agent_folders import FolderRefused
from src.cli import approver
from src.engine import events as ev
from src.engine import records as rec
from src.engine.errors import InvalidParamsError
from src.settings_registry import SKILL_FOLDERS
from src.skills import offered, places, project
from src.skills.offered import Offered
from src.tools import contain, portal, runner
from test_chat_run import answering, call, done, piece
from test_project_instructions import InstructionsCase
from test_recipe_agent import for_agent
from test_skill_list import RunCase as ListCase
from test_skill_offered import found

READ, SKIP = project_skills.READ, project_skills.SKIP
ASKED = '{0} has skills its project wrote for agents: {1}. An agent may follow what they say, and their scripts are files ' \
        'of the project, which run as its other commands do. Offer them to this run?'
# A call of `load_skill`, whose argument `call` cannot take.
LOAD = {'function': {'name': skill_tools.LOAD, 'arguments': {'name': 'sums'}}}
KEPT = ' The answer is kept for this folder, and can be changed in Preferences, on the Folders page.'


class SkillsCase(InstructionsCase, ListCase):
    """An agent's run in a granted folder whose project the test gave skills."""

    def project(self, *names, folder=None, kind='.agents', body='PROJECT-BODY\n'):
        for name in names:
            write_skill(Path(folder or self.work) / kind / 'skills', name,
                        {'name': name, 'description': f'The project’s {name}.'}, body)
        return Path(folder or self.work) / kind / 'skills'

    def switch(self, value=None):
        if value is not None:
            self.engine.update_folder({'id': str(self.folder_id), 'skills': value})
        return self.engine.list_folders()['folders'][0]['skills']

    def done_run(self, *replies, **fields):
        return self.new_agent(*(replies or ([piece('Done.'), done()],)), **fields)

    def questions(self, task):
        self.assertIn(task['status']['state'], rec.WAITING)
        return self.closing(task['id'])['outcome']['interrupts']

    def answers(self, task, *options):
        """The run's open questions answered in one message, in order; None for one cancelled."""
        entries = [ev.resume_entry(item['id'], ev.CANCELLED) if option is None
                   else ev.resume_entry(item['id'], payload={'optionId': option})
                   for item, option in zip(self.questions(task), options, strict=True)]
        self.engine.send(test_engine.answer(task['id'], entries, int(self.task(task['id'])['generation'])))
        return self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)

    def offered_names(self, task, place=None):
        """The names of the run's list, of one place; None for a run with no list."""
        lists = self.lists(task['id'])
        if not lists:
            return None
        value, = lists
        return [entry['name'] for entry in value['skills'] if place in (None, entry['place'])]


class SameTests(SkillsCase):
    """What was there before a project's skills were read, as it was."""

    def test_the_question_about_the_instructions_file_is_what_it_was(self):
        self.write('AGENTS.md', 'Use tabs.\n')
        task = self.new_agent([piece('Done.'), done()])
        item, = self.questions(task)
        self.assertEqual({key: value for key, value in item.items() if key not in ('id', 'expiresAt')}, {
            'reason': 'tureen:question',
            'message': f'{self.work} has a file AGENTS.md, instructions its project wrote for agents. Read it into this '
                       'run? The answer is kept for this folder, and can be changed in Preferences, on the Folders page.',
            'responseSchema': {'type': 'object', 'required': ['optionId'], 'additionalProperties': False,
                               'properties': {'optionId': {'enum': ['read_instructions', 'skip_instructions']}}},
            'metadata': {ev.TUREEN: {
                'instructions': {'folder': self.work, 'file': 'AGENTS.md'},
                'options': [{'optionId': 'read_instructions', 'name': 'Read It', 'kind': 'allow_always'},
                            {'optionId': 'skip_instructions', 'name': 'Do Not Read It', 'kind': 'reject_always'}]}}})
        self.assertEqual([event['type'] for _s, event in self.stored(task['id'])], ['RUN_STARTED', 'RUN_FINISHED'])
        task = self.respond(task['id'], 'read_instructions')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual([event.get('name') or event['type'] for _s, event in self.stored(task['id'])][:4],
                         ['RUN_STARTED', 'RUN_FINISHED', 'RUN_STARTED', ev.INSTRUCTIONS])

    def test_a_run_where_the_project_has_none_sends_and_keeps_what_it_did(self):
        """With this package's part of the loop and without it, whatever the switch says."""
        os.makedirs(os.path.join(self.work, '.git'))
        os.makedirs(os.path.join(self.work, '.agents', 'skills', 'empty'))
        self.add('sums')

        def ran():
            before = len(self.calls)
            task = self.done_run([piece(calls=[LOAD]), done()], [piece('Done.'), done()])
            self.assertEqual(task['status']['state'], rec.COMPLETED)
            sent = [{key: value for key, value in one.items() if key != 'cancellable'} for one in self.calls[before:]]
            kept = [(event['type'], event.get('name'), event.get('stepName'), event.get('value'), event.get('delta'),
                     event.get('content'), event.get('outcome')) for _s, event in self.stored(task['id'])]
            return sent, kept
        with patch.object(project_skills, 'decide', return_value=None), \
                patch.object(project_skills.Project, 'read', return_value=None):
            sent, kept = ran()
        self.assertEqual([value for _t, name, _s, value, *_ in kept if name == ev.SKILLS][0].get('project'), None)
        for value in ('ask', 'yes', 'no'):
            with self.subTest(switch=value):
                self.switch(value)
                now_sent, now_kept = ran()
                self.assertEqual(now_sent, sent)
                self.assertEqual(now_kept, kept)


class AskedTests(SkillsCase):
    def test_the_first_run_asks_naming_them_and_yes_offers_both_and_is_kept(self):
        top = self.project('sums', 'lint')
        self.add('other')
        task = self.done_run()
        self.assertEqual((self.calls, self.lists(task['id'])), ([], []))  # asked before the host, and before any list
        item, = self.questions(task)
        self.assertEqual({key: value for key, value in item.items() if key not in ('id', 'expiresAt')}, {
            'reason': ev.QUESTION, 'message': ASKED.format(self.work, 'lint, sums') + KEPT,
            'responseSchema': {'type': 'object', 'required': ['optionId'], 'additionalProperties': False,
                               'properties': {'optionId': {'enum': [READ, SKIP]}}},
            'metadata': {ev.TUREEN: {
                'skills': {'folder': self.work, 'names': ['lint', 'sums'], 'more': 0},
                'options': [{'optionId': READ, 'name': 'Read Them', 'kind': ev.ALLOW_ALWAYS},
                            {'optionId': SKIP, 'name': 'Do Not Read Them', 'kind': ev.REJECT_ALWAYS}]}}})
        self.assertEqual(self.switch(), 'ask')
        task = self.answers(task, READ)
        self.assertEqual((task['status']['state'], self.switch()), (rec.COMPLETED, 'yes'))
        value, = self.lists(task['id'])
        self.assertEqual(value['skills'], [
            {'name': 'lint', 'description': 'The project’s lint.', 'place': 'project', 'folder': str(top / 'lint')},
            {'name': 'other', 'description': 'What other does.', 'place': 'library',
             'folder': os.path.join(self.db.skills.library, 'other')},
            {'name': 'sums', 'description': 'The project’s sums.', 'place': 'project', 'folder': str(top / 'sums')}])
        self.assertEqual(value['project'], {'count': 2, 'hidden': [], 'reserved': [], 'above': 0, 'cut': False})
        self.assertEqual(value['text'], 'Offered 3 skills. 2 are the project’s.')
        self.assertIn('\n- lint: The project’s lint.\n- other: What other does.\n- sums: The project’s sums.\n', self.system())
        self.assertIn('load_skill', self.offered())
        # The next run does not ask; no row of the skills' table was made.
        self.assertEqual(self.offered_names(self.done_run()), ['lint', 'other', 'sums'])
        self.assertEqual([row['name'] for row in self.db.skills.rows()], ['other'])

    def test_do_not_read_offers_none_and_is_kept(self):
        self.project('sums')
        self.add('other')
        task = self.answers(self.done_run(), SKIP)
        self.assertEqual((task['status']['state'], self.switch(), self.offered_names(task)), (rec.COMPLETED, 'no', ['other']))
        self.assertNotIn('project', self.lists(task['id'])[0])
        self.assertEqual(self.offered_names(self.done_run()), ['other'])

    def test_a_question_walked_away_from_reads_none_and_keeps_nothing(self):
        self.project('sums')
        task = self.answers(self.done_run(), None)
        self.assertEqual((task['status']['state'], self.switch(), self.offered_names(task)), (rec.COMPLETED, 'ask', None))
        self.assertEqual(len(self.questions(self.done_run())), 1)

    def test_an_answer_not_to_read_holds_for_its_run_whatever_the_switch_says_by_then(self):
        self.project('sums')
        history = [{'type': ev.RUN_FINISHED, 'outcome': {'type': 'interrupt', 'interrupts': [
            {'id': 'q', 'metadata': {ev.TUREEN: {'skills': {}}}}]}}]
        self.switch('yes')
        of = project_skills.Project({'folder': self.work}, self.db.folders, tuple)
        self.assertEqual(project_skills.answer_of(history), '')
        for option, answer, read in ((READ, READ, True), (SKIP, SKIP, False), ('other', '', False)):
            given = [*history, {'type': ev.RUN_STARTED, 'input': {'resume': [ev.resume_entry('q', payload={'optionId': option})]}}]
            self.assertEqual((project_skills.answer_of(given), of.read(given) is not None), (answer, read))
        self.assertIsNone(project_skills.answer_of([{'type': ev.RUN_STARTED, 'input': {}}]))

    def test_the_switch_through_folders_update_and_what_it_refuses(self):
        self.project('sums')
        self.assertEqual(self.switch('yes'), 'yes')
        self.assertEqual(self.offered_names(self.done_run()), ['sums'])
        self.switch('no')
        self.assertIsNone(self.offered_names(self.done_run()))
        for bad in ('maybe', True, None, 1):
            with self.subTest(value=bad), self.assertRaises(InvalidParamsError):
                self.engine.update_folder({'id': str(self.folder_id), 'skills': bad})
        with self.assertRaises(InvalidParamsError):  # a folder starts at `ask`
            self.engine.add_folder({'path': self.elsewhere, 'skills': 'yes'})

    def test_the_store_keeps_an_answer_and_refuses_another_value(self):
        store, told = self.db.folders, []
        with patch.object(store, 'changed', lambda: told.append(True)):
            self.assertEqual(store.keep_skills(self.folder_id, 'yes')['skills'], 'yes')
            self.assertIsNone(store.keep_skills(self.folder_id + 100, 'yes'))
            with self.assertRaises(FolderRefused):
                store.keep_skills(self.folder_id, 'maybe')
        self.assertEqual((told, self.switch(), self.setting()), ([True], 'yes', 'ask'))

    def test_both_are_asked_in_one_stop_and_the_run_goes_on_after_both_answers(self):
        self.write('AGENTS.md', 'Use tabs.\n')
        self.project('sums')
        for options, settings, read in (((instructions.READ, READ), ('yes', 'yes'), (1, ['sums'])),
                                        ((instructions.SKIP, READ), ('no', 'yes'), (0, ['sums'])),
                                        ((instructions.READ, None), ('yes', 'ask'), (1, None)),
                                        ((None, SKIP), ('ask', 'no'), (0, None))):
            with self.subTest(options=options):
                self.engine.update_folder({'id': str(self.folder_id), 'instructions': 'ask', 'skills': 'ask'})
                task = self.done_run()
                first, second = self.questions(task)
                self.assertEqual(self.ours(first)['instructions'], {'folder': self.work, 'file': 'AGENTS.md'})
                self.assertEqual(first['message'], instructions.question_words(self.work, self.work))
                self.assertEqual(second['message'], ASKED.format(self.work, 'sums') + KEPT)
                task = self.answers(task, *options)
                self.assertEqual(task['status']['state'], rec.COMPLETED)
                self.assertEqual((self.setting(), self.switch()), settings)
                self.assertEqual((len(self.kept(task['id'])), self.offered_names(task)), read)
        # One decided already: the other is asked alone.
        self.engine.update_folder({'id': str(self.folder_id), 'instructions': 'yes', 'skills': 'ask'})
        item, = self.questions(self.done_run())
        self.assertIn('skills', self.ours(item))

    def test_nobody_to_ask_reads_none_and_keeps_nothing(self):
        self.project('sums')
        with patch.object(instructions, 'asks', return_value=False):
            task = self.done_run()
        self.assertEqual((task['status']['state'], self.switch(), self.lists(task['id'])), (rec.COMPLETED, 'ask', []))
        self.project('sums', folder=self.elsewhere)
        task = self.command_run([piece('Done.'), done()])
        self.assertEqual((task['status']['state'], self.lists(task['id'])), (rec.COMPLETED, []))

    def test_a_folder_granted_for_the_run_alone_is_asked_about_each_time(self):
        self.project('sums', folder=self.elsewhere)
        for _time in range(2):
            task = self.command_run([piece(calls=[LOAD]), done()], [piece('Done.'), done()],
                                    answers=True)
            item, = self.questions(task)
            self.assertEqual(item['message'], ASKED.format(self.elsewhere, 'sums'))
            self.assertEqual([option['kind'] for option in self.ours(item)['options']], [ev.ALLOW_ONCE, ev.REJECT_ONCE])
            task = self.answers(task, READ)
            self.assertEqual((task['status']['state'], self.offered_names(task)), (rec.COMPLETED, ['sums']))
            self.assertIn('PROJECT-BODY', self.results(task['id'])[0])
        self.assertEqual(([row['path'] for row in self.db.folders.folders()], self.switch()), ([self.work], 'ask'))

    def test_a_model_that_calls_no_tool_is_not_asked_about_and_only_reserved_names_are_no_question(self):
        self.project('tureen-tools')
        self.assertEqual(self.done_run()['status']['state'], rec.COMPLETED)
        self.project('sums')
        with patch('src.agent.loop._calls_tools', return_value=False):
            task = self.done_run()
        self.assertEqual((task['status']['state'], self.lists(task['id'])), (rec.COMPLETED, []))

    def test_the_first_twenty_are_named_and_how_many_more(self):
        self.project(*(f's{number:02}' for number in range(23)))
        item, = self.questions(self.done_run())
        names = [f's{number:02}' for number in range(20)]
        self.assertEqual(self.ours(item)['skills'], {'folder': self.work, 'names': names, 'more': 3})
        self.assertIn(f'agents: {", ".join(names)} and 3 more. An agent', item['message'])


class OfferedTests(SkillsCase):
    def test_two_folders_down_in_a_repository_the_root_s_and_the_folder_s_own(self):
        os.makedirs(os.path.join(self.work, '.git'))
        deep = os.path.join(self.work, 'a', 'b')
        self.project('own', 'sums', folder=deep)
        self.project('root', 'sums')
        self.project('above', folder=self.root)  # above the granted folder
        task = self.done_run(folder=deep)
        item, = self.questions(task)
        self.assertEqual(item['message'], ASKED.format(deep, 'own, root, sums') + f' The answer is kept for the granted '
                         f'folder {self.work} and every folder in it, and can be changed in Preferences, on the Folders page.')
        task = self.answers(task, READ)
        value, = self.lists(task['id'])
        self.assertEqual([(entry['name'], entry['folder']) for entry in value['skills']], [
            ('own', f'{deep}/.agents/skills/own'), ('root', f'{self.work}/.agents/skills/root'),
            ('sums', f'{deep}/.agents/skills/sums')])
        self.assertEqual(value['project']['hidden'], ['sums'])
        self.assertEqual(value['text'], 'Offered 3 skills. 3 are the project’s. Hidden by a skill of the same name nearer '
                                        'the working folder: sums.')
        self.assertEqual(self.switch(), 'yes')

    def test_a_reserved_name_is_not_offered_and_tureen_s_own_is(self):
        self.project('tureen-tools', 'sums')
        self.switch('yes')
        with built_in():
            task = self.done_run()
        value, = self.lists(task['id'])
        own, = [entry for entry in value['skills'] if entry['name'] == 'tureen-tools']
        self.assertEqual((own['place'], value['project']['reserved']), ('builtin', ['tureen-tools']))
        self.assertTrue(value['text'].endswith(' Left out of the project’s, as the names are kept for Tureen’s built-in '
                                               'skills: tureen-tools.'))

    def test_the_project_s_is_the_one_offered_of_a_name_the_library_has(self):
        self.project('sums', 'off')
        self.add('sums')
        self.add('off', on=False)
        self.switch('yes')
        task = self.done_run([piece(calls=[LOAD]), done()], [piece('Done.'), done()])
        self.assertEqual(self.offered_names(task, 'project'), ['off', 'sums'])
        self.assertEqual(self.offered_names(task), ['off', 'sums'])
        self.assertIn('PROJECT-BODY', self.results(task['id'])[0])

    def test_first_of_the_most_and_before_a_name_is_looked_at_elsewhere(self):
        ours = project.Project(tuple(found(places.Place(places.PROJECT, '/w/.agents/skills'), name) for name in ('z', 'b')))
        library = places.Place(places.LIBRARY, '/data/skills')
        there = [found(library, name) for name in ('a', 'b', 'c')]
        rows = [{'place': 'library', 'path': '', 'name': name, 'is_on': True, 'switched_at': 1.0, 'scripts': False, 'hash': 'h'}
                for name in ('a', 'b', 'c')]
        made = offered.offered(there, rows, ours)
        self.assertEqual([(one.skill.name, one.place.code) for one in made.skills],
                         [('a', 'library'), ('b', 'project'), ('c', 'library'), ('z', 'project')])
        with patch.object(offered, 'MOST', 3):
            made = offered.offered(there, rows, ours)
        self.assertEqual(([one.skill.name for one in made.skills], made.left), (['a', 'b', 'z'], 1))

    def test_a_recipe_s_run_is_neither_asked_nor_offered(self):
        self.project('sums')
        for value in ('ask', 'yes'):
            self.switch(value)
            self.script.append(answering(piece('Tidied.'), done()))
            with patch.object(project, 'find') as looked:
                task = self.play(for_agent(), folder=self.work)
            looked.assert_not_called()
            self.assertEqual((task['status']['state'], self.lists(task['id'])), (rec.COMPLETED, []))

    def test_the_note_s_words(self):
        rows = ((dict(count=1), 'Offered 1 skill. 1 is the project’s.'),
                (dict(above=1), 'Offered 1 skill. 1 folder farther up was not looked in for skills.'),
                (dict(above=4), 'Offered 1 skill. 4 folders farther up were not looked in for skills.'),
                (dict(cut=True), 'Offered 1 skill. Some of the project’s skills were not read: there are more than 500, or '
                                 'reading them took too long.'))
        for given, words in rows:
            value = {'count': 0, 'hidden': [], 'reserved': [], 'above': 0, 'cut': False, **given}
            self.assertEqual(skill_list.note_words(skill_list.WHOLE, 1, 0, value), words)
        one = found(places.Place(places.LIBRARY, '/data/skills'), 'a')
        self.assertNotIn('project', skill_list.made(Offered((one,), 0, project.Project()), 2, None))

    def test_a_bound_passed_is_said_at_the_run_s_head(self):
        self.project('sums')
        self.switch('yes')
        with patch.object(project, 'SKILLS_MOST', 1):
            self.project('two')
            value, = self.lists(self.done_run()['id'])
        self.assertEqual((value['count'], value['project']['cut']), (1, True))
        self.assertIn('Some of the project’s skills were not read', value['text'])


class ChildTests(children.FolderCase):
    def test_a_sub_agent_has_the_run_s_list_with_the_project_s_and_may_be_given_one(self):
        write_skill(Path(self.work) / '.agents' / 'skills', 'sums', {'name': 'sums', 'description': 'The project’s sums.'}, 'BODY\n')
        self.db.folders.update(self.db.folders.folders()[0]['id'], {'skills': 'yes'})
        first_user = children.first_user  # what it is given loaded follows its task, in the same message
        known = patch.object(children, 'first_user', lambda messages: first_user(messages).split('\n\n')[0])
        known.start()
        self.addCleanup(known.stop)
        self.child('Count.', answering(piece('Three.'), done()))
        task = self.go([piece(calls=[children.spawn('Count.', skills=['sums'])]), done()], [piece(calls=[children.wait()]), done()],
                       [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertIn('- sums: The project’s sums.', self.given(0)[0]['content'])
        request, = self.asked['Count.']
        self.assertIn('- sums: The project’s sums.', request['messages'][0]['content'])
        self.assertIn('BODY', request['messages'][1]['content'])
        self.assertIn(skill_tools.LOAD, self.offered(request))


class ToolTests(SkillsCase):
    def test_a_load_reads_it_from_its_folder_and_is_refused_once_the_switch_says_no(self):
        top = self.project('sums')
        (top / 'sums' / 'run.sh').write_text('echo\n')
        (top / 'sums' / 'notes.md').write_text('RESOURCE\n')
        self.switch('yes')
        load = [piece(calls=[LOAD]), done()]
        look = [piece(calls=[call(skill_tools.RESOURCE, skill='sums', path='notes.md')]), done()]
        task = self.done_run(load, look, [piece('Done.'), done()])
        loaded, resource = self.results(task['id'])
        self.assertIn(str(top / 'sums'), loaded)
        self.assertIn(skill_tools.MAY_RUN, loaded)
        self.assertIn('RESOURCE', resource)

        turned = SimpleNamespace(done=False)
        real = skill_tools._Skills.off

        def off(skills):
            if not turned.done:
                turned.done = True
                self.db.folders.update(self.folder_id, {'skills': 'no'})
            return real(skills)
        with patch.object(skill_tools._Skills, 'off', off):
            task = self.done_run(load, [piece('Done.'), done()])
        self.assertEqual(self.ended(task['id'])[0][1], 'error')
        self.assertEqual(self.results(task['id'])[0], self.off_words())

    def off_words(self):
        """The words of a skill of the library that was switched off since its run began."""
        self.add('sums')
        skills = skill_tools._Skills({'form': skill_list.WHOLE, 'skills': [{'name': 'sums', 'place': 'library', 'folder': '/x'}]}, None, self.db.skills)
        self.db.skills.say(places.LIBRARY, 'sums', on=False, files='0' * 64)
        with self.assertRaises(skill_tools._Refused) as refused:
            skills.entry('sums')
        return str(refused.exception)

    def test_off_and_holds_follow_the_grant_as_it_is_now(self):
        self.project('sums')
        of = project_skills.Project({'folder': self.work}, self.db.folders, tuple)
        for value, off in (('ask', True), ('no', True), ('yes', False)):
            self.switch(value)
            self.assertEqual(of.off(), off, value)
        self.assertTrue(of.holds(os.path.join(self.work, '.agents')))
        for path in (self.elsewhere, os.path.join(self.work, '.git', 'x')):
            self.assertFalse(of.holds(path))
        own = project_skills.Project({'folder': self.elsewhere, 'runGrants': [{'path': self.elsewhere}]}, self.db.folders, tuple)
        self.assertEqual((own.off(), own.holds(self.elsewhere), own.holds(self.work)), (False, True, False))
        self.db.folders.remove(self.folder_id)
        self.assertEqual((of.off(), of.holds(self.work)), (True, False))

    def test_a_folder_that_ends_outside_since_is_not_read(self):
        top = self.project('sums')
        entry = {'name': 'sums', 'place': 'project', 'folder': str(top / 'sums')}
        of = project_skills.Project({'folder': self.work}, self.db.folders, tuple)
        self.assertIn('PROJECT-BODY', skill_tools._text(skill_tools._find(entry, list, of.holds), 100000)[0])
        shutil.move(top / 'sums', os.path.join(self.elsewhere, 'sums'))
        os.symlink(os.path.join(self.elsewhere, 'sums'), top / 'sums')
        with self.assertRaises(skill_tools._Refused) as refused:
            skill_tools._text(skill_tools._find(entry, list, of.holds), 100000)
        self.assertEqual(refused.exception.why, skill_tools.GONE)


class ScriptTests(ScriptCase):
    def test_a_command_that_names_its_script_is_as_with_no_list(self):
        folder = self.skill(where=os.path.join(self.work, '.agents', 'skills'), place=places.PROJECT)
        far = self.skill('far', where=os.path.join(self.elsewhere, '.agents', 'skills'), place=places.PROJECT)
        # A word on a skill of its name, elsewhere, says nothing of it.
        self.db.skills.say(places.AGENTS, 'sums', on=False, files='0' * 64)
        lines = [f'{folder}/scripts/say.sh', '.agents/skills/sums/scripts/say.sh', f'{far}/scripts/say.sh', './say.sh',
                 *(f'cat {folder}/scripts/say.sh{end}' for end in ('', ' | wc -l', ' > out')),
                 *(f'{runs} {folder}/scripts/say.sh' for runs in ('sh', 'env', 'nice', 'wc', 'env A=1 sh', 'sh -x'))]
        self.script()
        without = self._without(lines)
        self.assertEqual(self.passed(lines), without)
        self.db.folders.update(self.folder_id, {'skills': 'yes'})
        self.assertEqual(self.passed(lines, ('sums',)), without)
        self.assertEqual(skill_scripts.Scripts(self.value(), None, self.db.skills).entries, [])

    def _without(self, lines):
        with patch.object(ScriptCase, 'begin', lambda *_given: []):
            return self.passed(lines)


class ShownTests(ScriptCase):
    """What a contained command of a run two folders down is shown of its project's skills, the sandbox faked."""

    def setUp(self):
        super().setUp()
        patcher = patch.dict(os.environ, {'HOME': self.home})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.mode(CONTAINED)
        self.place('work/.git')
        self.deep = self.place('work/a/b')
        self.db.folders.update(self.folder_id, {'skills': 'yes'})

    def ours(self, name, folder=None):
        return self.skill(name, where=os.path.join(folder or self.work, '.agents', 'skills'), place=places.PROJECT)

    def ran(self, line='echo hi', loads=('root',), then=()):
        """The `contain.Call` a command was given, its result."""
        with self.faked():
            found, = self.after(shell(line), loads=loads, then=then, record={'kind': 'agent', 'folder': self.deep})
        self.assertEqual(found.ending, 'ok', found.content)
        return self.forms[-1], found

    def test_the_loaded_ones_above_the_run_s_folders_and_none_in_them_or_not_loaded(self):
        root, _idle = self.ours('root'), self.ours('idle')
        self.ours('own', self.deep)
        mine = self.skill('mine', allowed=True)  # one outside the project, by its row
        self.db.skills.say(places.AGENTS, 'root', on=False, files='0' * 64)  # a word on another skill of its name
        made, found = self.ran(f'{root}/scripts/say.sh', ('own', 'root', 'mine'))
        self.assertEqual(made.skills, (str(root), str(mine)))
        self.assertIn('ran', found.content)
        self.assertEqual([grant.path for grant in made.folders.granted], [self.deep])
        given = contain.arguments(made)
        self.assertIn(['--ro-bind', str(root), str(root)], [given[at:at + 3] for at in range(len(given))])
        self.assertNotIn(self.work, given)
        print('\nA run two folders down, its root\'s skill loaded:', ' '.join(given))
        self.assertEqual(self.ran(loads=('own',))[0].skills, ())
        # Its files changed since: no hash is asked for.
        (root / 'scripts' / 'say.sh').write_text('#!/bin/sh\necho ran\n# more\n')
        self.assertEqual(self.ran()[0].skills, (str(root),))

    def test_none_once_the_switch_says_no_or_its_folder_ends_elsewhere_or_holds_it_no_more(self):
        root = self.ours('root')
        away = os.path.join(self.elsewhere, 'root')
        inside = os.path.join(self.work, 'private')

        def switched(value):
            return lambda _context: self.db.folders.update(self.folder_id, {'skills': value}) and None

        def moved(to):
            def action(_context):
                shutil.move(root, to)
                os.symlink(to, root)
            return action

        def emptied(_context):
            os.remove(os.path.join(inside, 'SKILL.md'))
        for name, action, shown in (('no', switched('no'), ()), ('ask', switched('ask'), ()),
                                    ('moved inside', moved(inside), (inside,)), ('no skill there', emptied, ())):
            with self.subTest(name):
                self.db.folders.update(self.folder_id, {'skills': 'yes'})
                self.assertEqual(self.ran(then=[action])[0].skills, shown)
        os.remove(root)
        shutil.rmtree(inside)
        self.db.folders.update(self.folder_id, {'skills': 'yes'})
        self.ours('root')
        self.assertEqual(self.ran(then=[moved(away)])[0].skills, ())

    def test_past_the_bound_or_the_portal_s_room_it_is_not_shown_and_its_name_refuses_nothing(self):
        names = [f's{number:02}' for number in range(12)]
        folders = [str(self.ours(name)) for name in names]
        with patch.object(contain, 'MOST_SKILLS', 1):
            self.assertEqual(self.ran(f'cat {folders[1]}/SKILL.md', names[:2])[0].skills, (folders[0],))
        given: list = []

        def ported(command, folder, **more):
            given.append((more['writable'], more['read_only']))
            return runner.run(command, folder, cwd=more['cwd'], form=runner.Form(('/bin/sh', '-c'), more['where']),
                              seconds=more['seconds'], variables=more['variables'])
        self.mode(contain.Check(contain.CONTAINED, sentence='Flatpak.', kind=contain.FLATPAK_SANDBOX))
        with patch.object(portal, 'run', side_effect=ported):
            found, = self.after(shell(f'cat {folders[11]}/SKILL.md'), loads=names, record={'kind': 'agent', 'folder': self.deep})
        self.assertEqual(found.ending, 'ok', found.content)
        self.assertEqual(given, [([self.deep], folders[:9])])

    def test_a_sub_agent_which_loads_none_is_shown_none(self):
        self.ours('root')
        with patch('src.agent.skill_scripts.owners.of', return_value='child'):
            self.assertEqual(self.ran()[0].skills, ())


class HomeTests(SkillsCase):
    """The home folder granted, and worked in: its `.agents/skills` is a place outside a project."""

    def setUp(self):
        super().setUp()
        self.db.folders.add(self.home, home_confirmed=True)
        for name in ('off', 'on'):
            write_skill(Path(self.home) / '.agents' / 'skills', name, {'name': name, 'description': f'My {name}.'})
        self.db.skills.say(places.AGENTS, 'on', on=True, files='0' * 64)

    def home_switch(self, value):
        row, = [row for row in self.db.folders.folders() if row['path'] == self.home]
        self.db.folders.update(row['id'], {'skills': value})

    def test_nothing_is_asked_and_they_go_by_the_person_s_word_on_each(self):
        for value in ('ask', 'yes'):
            self.home_switch(value)
            task = self.done_run(folder=self.home)
            self.assertEqual(task['status']['state'], rec.COMPLETED)
            value, = self.lists(task['id'])
            self.assertEqual([(entry['name'], entry['place']) for entry in value['skills']], [('on', 'agents')])
            self.assertNotIn('project', value)

    def test_a_project_under_it_has_its_own(self):
        work = self.place('home/project')
        os.mkdir(os.path.join(work, '.git'))
        self.project('sums', folder=work)
        item, = self.questions(self.done_run(folder=work))
        self.assertEqual(self.ours(item)['skills']['names'], ['sums'])
        # But not where a further folder of the setting is that one.
        self.db.settings.set(SKILL_FOLDERS, ['~/project/.agents/skills'])
        self.assertEqual(self.done_run(folder=work)['status']['state'], rec.COMPLETED)


class TerminalTests(unittest.TestCase):
    def test_the_question_s_keys_words_and_whole_message(self):
        message = 'x' * 100 + ' ' + ' '.join(f'name-{number:03}' for number in range(100))
        interrupt = {'id': 'q', 'reason': ev.QUESTION, 'message': message, 'metadata': {ev.TUREEN: {
            'skills': {'folder': '/w', 'names': ['a'], 'more': 0},
            'options': [{'optionId': READ, 'name': 'Read Them', 'kind': ev.ALLOW_ALWAYS},
                        {'optionId': SKIP, 'name': 'Do Not Read Them', 'kind': ev.REJECT_ALWAYS}]}}}
        self.assertEqual((approver.KEYS[READ], approver.KEYS[SKIP]), ('y', 'n'))
        self.assertIn(SKIP, approver.SAYS_NO)
        lines = approver.question_lines(interrupt, None, 1, 1, 80, 200, False)
        self.assertIn('name-099', '\n'.join(lines))
        offered_ = approver.choices(interrupt)
        self.assertEqual([(key, option, words) for key, option, words in offered_],
                         [('y', READ, 'yes, read them'), ('n', SKIP, 'no, do not read them')])


if __name__ == '__main__':
    unittest.main()
