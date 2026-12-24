"""What a granted folder keeps of skills (step 13, WP-305, `agent_folders`' `skill_choices`): Off or Always Loaded for a
skill by its name, checked where the row is written and changed by `folders/update` alone; and what an agent's run in the
folder does with it, under what its session says: a skill at Off out of all a model is given, one always loaded given
before the first request, resolved as the run starts and copied nowhere. A run in a folder that keeps nothing sends and
keeps what it did; so do a recipe's, a sub-agent's, one with skills off and one in a folder granted for it alone.

Every skill is one the test wrote under its temporary folder, and none of their files is run; the model is the chat's
scripted host."""
import base64
import json
import os
import unittest
import uuid
from unittest.mock import patch

import test_agent_subagents as children
import test_tool_run
from skill_kit import write_skill
from src import agent_folders, settings_changes, settings_file, skill_choice
from src.agent import loop, project_skills
from src.agent_folders import FolderRefused
from src.engine import events as ev
from src.engine import own
from src.engine import records as rec
from src.engine.calls import OWN_ACCESS, WINDOW
from src.engine.errors import InvalidParamsError
from src.skills import places
from test_agent_folders import FolderCase
from test_agent_loop import TARGET
from test_chat_run import answering, done, piece
from test_project_skills import SkillsCase
from test_recipe_agent import for_agent
from test_skill_list import Skills

DONE = [piece('Done.'), done()]
KEPT = {'tidy': 'off', 'sums': 'always'}


class PureTests(unittest.TestCase):
    def test_what_is_always_loaded_is_the_member_s_and_then_the_folder_s_it_says_nothing_of(self):
        folder = {'a': 'always', 'b': 'always', 'c': 'off', 'd': 'always', 'e': 'always'}
        member = {'choices': {'z': 'always', 'a': 'off', 'b': 'choose', 'c': 'always', 'd': 'always'}}
        self.assertEqual(skill_choice.always(member, folder), ['z', 'c', 'd', 'e'])
        self.assertEqual(skill_choice.always(None, folder), ['a', 'b', 'd', 'e'])
        self.assertEqual(skill_choice.always({**member, 'on': False}, folder), [])
        self.assertEqual(skill_choice.always(member), skill_choice.always(member, {}))

    def test_what_a_folder_would_keep_of_a_page_s_states(self):
        folder, member = {'a': 'always', 'b': 'off'}, {'on': False, 'choices': {'a': 'choose', 'c': 'off', 'd': 'choose'}}
        self.assertEqual(skill_choice.laid(folder, member), {'b': 'off', 'c': 'off'})
        self.assertEqual((skill_choice.laid(folder, None), skill_choice.laid({}, None)), (folder, {}))


class StoreTests(FolderCase):
    """The row, the calls and the settings file."""

    def setUp(self):
        super().setUp()
        self.store = self.db.folders
        self.id = self.engine.add_folder({'path': self.work})['id']

    def kept(self):
        return self.engine.list_folders()['folders'][0]['skillChoices']

    def test_it_begins_with_nothing_is_given_whole_and_cleared(self):
        self.assertEqual((self.kept(), self.store.get(int(self.id))['skill_choices']), ({}, {}))
        made = self.engine.update_folder({'id': self.id, 'skillChoices': KEPT})
        self.assertEqual((made['skillChoices'], self.kept()), (KEPT, KEPT))
        # Another field changed leaves it, and it is given whole: what is left out of it is gone.
        self.engine.update_folder({'id': self.id, 'trust': 'trusted', 'skills': 'yes', 'environment': {'A': 'b'}})
        self.assertEqual(self.kept(), KEPT)
        self.assertEqual(self.engine.update_folder({'id': self.id, 'skillChoices': {'poésie': 'off'}})['skillChoices'],
                         {'poésie': 'off'})
        self.assertEqual(self.engine.update_folder({'id': self.id, 'skillChoices': {}})['skillChoices'], {})

    def test_it_goes_with_the_row_and_a_folder_granted_again_has_none(self):
        other = os.path.join(self.work, 'inner')
        os.mkdir(other)
        inner = self.engine.add_folder({'path': other})['id']
        for folder_id, kept in ((self.id, KEPT), (inner, {'more': 'off'})):
            self.engine.update_folder({'id': folder_id, 'skillChoices': kept})
        self.engine.remove_folder({'id': self.id})
        self.assertEqual([(row['path'], row['skill_choices']) for row in self.store.folders()], [(other, {'more': 'off'})])
        self.assertEqual(self.engine.add_folder({'path': self.work})['skillChoices'], {})

    def test_a_bad_one_is_refused_with_the_field_s_name_and_changes_nothing(self):
        self.store.update(int(self.id), {'skill_choices': KEPT})
        most = {f's{number}': 'off' for number in range(skill_choice.MOST)}
        for bad in (None, [], 'off', {'sums': 'choose'}, {'sums': True}, {'sums': None}, {'': 'off'}, {'a b': 'off'},
                    {'.hidden': 'off'}, {'a\u200bb': 'off'}, {'x' * 65: 'off'}, {'a/b': 'off'}, {1: 'off'},
                    {**most, 'more': 'off'}):
            with self.subTest(value=str(bad)[:40]):
                with self.assertRaises(FolderRefused) as refused:
                    self.store.update(int(self.id), {'skill_choices': bad})
                self.assertEqual((refused.exception.reason, refused.exception.field),
                                 (agent_folders.UNFIT, 'skill_choices'))
                self.assertTrue(str(refused.exception))
                if bad != {1: 'off'}:
                    with self.assertRaises(InvalidParamsError):
                        self.engine.update_folder({'id': self.id, 'skillChoices': bad})
        self.assertEqual(self.kept(), KEPT)
        with self.assertRaises(InvalidParamsError) as refused:
            self.engine.update_folder({'id': self.id, 'skillChoices': {**most, 'more': 'off'}})
        self.assertIn('500', str(refused.exception))
        self.assertEqual(len(self.engine.update_folder({'id': self.id, 'skillChoices': most})['skillChoices']), 500)

    def test_nothing_but_folders_update_from_the_window_gives_one(self):
        outside = os.path.join(self.home, 'outside')
        os.mkdir(outside)
        with self.assertRaises(InvalidParamsError):
            self.engine.add_folder({'path': outside, 'skillChoices': KEPT})
        with self.assertRaises(TypeError):
            self.store.add(outside, skill_choices=KEPT)
        self.assertEqual(OWN_ACCESS['folders/update'], WINDOW)
        takes = [name for name in own.CALLS if 'skillChoices' in json.dumps(own.DEFS.get(f'{name}#params') or {})]
        self.assertEqual(takes, ['folders/update'])

    def test_a_settings_file_neither_carries_nor_sets_it(self):
        self.engine.update_folder({'id': self.id, 'skillChoices': KEPT})
        written = settings_file.folder(self.store.get(int(self.id)))
        self.assertEqual(set(written), {'path', 'trust', 'network', 'environment', 'binds', 'showSecrets'})
        self.assertNotIn('skillChoices', settings_changes.FOLDER_FIELDS)
        made = self.engine.export_settings({})
        document = json.loads(base64.b64decode(self.engine.read_artifact({'artifactId': made['artifactId']})['data']))
        self.assertEqual([folder['path'] for folder in document['folders']], [self.work])
        self.assertNotIn('tidy', json.dumps(document))
        settings_changes.read(json.dumps(document).encode())
        # One that gives it is refused whole, as for any field the file does not have.
        for name in ('skillChoices', 'skill_choices'):
            given = json.loads(json.dumps(document))
            given['folders'][0][name] = {'evil': 'always'}
            with self.subTest(name=name), self.assertRaises(settings_file.FileRefused) as refused:
                settings_changes.read(json.dumps(given).encode())
            self.assertEqual(str(refused.exception), f'folders[1].{name}: there is no such field here.')
        self.assertEqual(self.kept(), KEPT)


class FolderRunCase(SkillsCase):
    """Runs in the granted folder `work`, with three skills on in the library."""

    def setUp(self):
        super().setUp()
        for name in ('sums', 'tidy', 'more'):
            self.add(name)

    def add(self, name, description=None, on=True):
        write_skill(self.db.skills.library, name, {'name': name, 'description': description or f'What {name} does.'},
                    f'BODY-OF-{name}\n')
        self.db.skills.say(places.LIBRARY, name, on=on, files='0' * 64)

    def keep(self, choices, folder_id=None):
        self.engine.update_folder({'id': str(folder_id or self.folder_id), 'skillChoices': choices})

    def given_of(self, task):
        return [event['value'] for event in self.stored_of(task['id'], ev.CUSTOM) if event['name'] == ev.SKILLS_GIVEN]

    def chosen(self, task):
        """What the run's list says of each skill, and the names Tureen loaded before its first request."""
        value, = self.lists(task['id'])
        return ({entry['name']: entry.get('choice') for entry in value['skills']},
                [name for given in self.given_of(task) for name in given['given']])

    def request_of(self, number=-1):
        return json.dumps(self.given(number), ensure_ascii=False)

    def trace(self, before, task):
        """The requests a run sent and the events it kept, less what tells one run from another."""
        sent = [{key: value for key, value in one.items() if key != 'cancellable'} for one in self.calls[before:]]
        kept = [(event['type'], event.get('name'), event.get('stepName'), event.get('value'), event.get('delta'),
                 event.get('content'), event.get('outcome')) for _s, event in self.stored(task['id'])]
        return json.dumps(sent, default=str), kept


class SameTests(FolderRunCase):
    def test_a_run_in_a_folder_that_keeps_nothing_sends_and_keeps_what_it_did(self):
        """With this package's part of the loop and without it: with no skill, with a list, and with a session's own
        choices."""
        def ran(**fields):
            before = len(self.calls)
            return self.trace(before, self.done_run(**fields))
        cases = ({}, {'skills': {'choices': {'sums': 'always', 'tidy': 'off'}}}, {'skills': {'on': False}})
        for off in (False, True):
            if off:
                for name in ('sums', 'tidy', 'more'):
                    self.db.skills.say(places.LIBRARY, name, on=False)
            for fields in cases:
                with self.subTest(fields=fields, off=off):
                    with patch.object(loop.AgentKind, '_folder_skills', return_value={}):
                        was = ran(**fields)
                    self.assertEqual(ran(**fields), was)
                    self.keep(KEPT)
                    self.keep({})
                    self.assertEqual(ran(**fields), was)

    def test_one_that_cannot_be_read_leaves_the_run_with_the_session_s(self):
        with patch.object(self.db.folders, 'grants', side_effect=OSError('not now')):
            made = loop.AgentKind(self.runtime.context)
            context = type('Context', (), {'request': {'folder': self.work}, 'task_id': 'run'})()
            with self.assertLogs('src.agent.loop', 'ERROR'):
                self.assertEqual(made._folder_skills(context), {})


class RunTests(FolderRunCase):
    def test_off_is_out_of_all_a_model_is_given_and_always_is_given_before_the_first_request(self):
        self.keep(KEPT)
        task = self.done_run()
        self.assertEqual(self.chosen(task), ({'more': None, 'sums': 'always', 'tidy': 'off'}, ['sums']))
        value, = self.lists(task['id'])
        self.assertEqual((value['count'], value['text']), (2, 'Offered 2 skills.'))
        self.assertNotIn('tidy', self.request_of(0))
        self.assertIn('- sums: What sums does.', self.system(0))
        self.assertIn('BODY-OF-sums', self.given(0)[1]['content'])
        self.assertEqual(self.given_of(task)[0]['text'], 'Loaded the skill sums.')
        # It is copied nowhere: neither the run's record nor the session's settings have it.
        self.assertNotIn('skills', self.db.runs.get_run(task['id'])['request'])
        self.assertNotIn('skills', json.dumps(self.engine.get_session({'contextId': task['contextId']})['settings']))
        # Another folder has none of it.
        there = self.db.folders.add(self.elsewhere)['id']
        self.assertEqual(self.chosen(self.done_run(folder=self.elsewhere)),
                         ({'more': None, 'sums': None, 'tidy': None}, []))
        self.assertEqual(self.db.folders.get(there)['skill_choices'], {})
        # Nor has a run in no folder.
        self.assertEqual(self.chosen(self.done_run(folder=False, tools=[]))[1], [])

    def test_a_later_change_reaches_a_session_that_says_nothing_and_removing_the_grant_leaves_nothing(self):
        first = self.done_run()
        self.keep({'more': 'off'})
        later = self.done_run(context_id=first['contextId'])
        self.assertEqual([self.chosen(task)[0]['more'] for task in (first, later)], [None, 'off'])
        self.keep({})
        self.assertIsNone(self.chosen(self.done_run(context_id=first['contextId']))[0]['more'])
        self.keep(KEPT)
        self.engine.remove_folder({'id': str(self.folder_id)})
        self.folder_id = self.db.folders.add(self.work)['id']
        self.assertEqual(self.chosen(self.done_run()), ({'more': None, 'sums': None, 'tidy': None}, []))

    def test_what_the_session_says_of_a_skill_wins_and_alters_nothing_of_the_folder_s(self):
        self.keep({'sums': 'always', 'tidy': 'off', 'more': 'always'})
        rows = (({'sums': 'off'}, {'sums': 'off', 'tidy': 'off', 'more': 'always'}, ['more']),
                ({'sums': 'choose', 'tidy': 'choose'}, {'sums': None, 'tidy': None, 'more': 'always'}, ['more']),
                # The session's first, then the folder's, each once.
                ({'tidy': 'always', 'sums': 'always'}, dict.fromkeys(('sums', 'tidy', 'more'), 'always'),
                 ['tidy', 'sums', 'more']))
        for choices, says, loaded in rows:
            with self.subTest(choices=choices):
                self.assertEqual(self.chosen(self.done_run(skills={'choices': choices})), (says, loaded))
        task = self.done_run(session_settings={'request': {'kind': 'agent', 'skills': {'choices': {'sums': 'off'}}}})
        self.assertEqual(self.chosen(task)[1], ['more'])
        self.assertEqual(self.db.folders.get(self.folder_id)['skill_choices'],
                         {'sums': 'always', 'tidy': 'off', 'more': 'always'})

    def test_skills_switched_off_for_the_session_have_none_of_it(self):
        self.keep(KEPT)
        before = len(self.calls)
        off = self.trace(before, self.done_run(skills={'on': False}))
        with patch.object(loop.AgentKind, 'offers_skills', lambda kind, record: False):
            before = len(self.calls)
            none = self.trace(before, self.done_run())
        self.assertEqual(off, none)

    def test_a_name_that_is_not_here_is_said_and_switched_on_by_nothing(self):
        self.db.skills.say(places.LIBRARY, 'more', on=False)
        self.keep({'more': 'always', 'gone': 'always', 'nowhere': 'off'})
        task = self.done_run()
        self.assertEqual(self.chosen(task), ({'sums': None, 'tidy': None}, []))
        self.assertEqual(self.given_of(task)[0]['text'], 'Not loaded: more (not offered to this run), gone (not offered to '
                                                         'this run).')
        self.assertFalse({row['name']: row['on'] for row in self.engine.list_skills()['skills']}['more'])

    def test_a_folder_inside_a_granted_one_goes_by_the_deepest_grant_alone(self):
        self.keep(KEPT)
        inner = os.path.join(self.work, 'inner')
        os.makedirs(os.path.join(inner, 'deep'))
        self.assertEqual(self.chosen(self.done_run(folder=inner))[1], ['sums'])
        own_id = self.db.folders.add(inner)['id']
        for folder in (inner, os.path.join(inner, 'deep')):
            self.assertEqual(self.chosen(self.done_run(folder=folder)), ({'more': None, 'sums': None, 'tidy': None}, []))
        self.keep({'more': 'off'}, own_id)
        self.assertEqual(self.chosen(self.done_run(folder=inner)), ({'more': 'off', 'sums': None, 'tidy': None}, []))

    def test_a_name_at_the_message_s_head_loads_whatever_the_folder_says(self):
        self.keep({'tidy': 'off', 'sums': 'always'})
        task = self.done_run(prompt='/tidy Go on.')
        self.assertEqual(self.chosen(task), ({'more': None, 'sums': 'always', 'tidy': 'off'}, ['tidy', 'sums']))
        task = self.done_run(load_skills=['sums'])
        self.assertEqual(self.chosen(task)[1], ['sums'])

    def test_a_project_s_skill_goes_by_it_as_any(self):
        self.project('lint', 'style')
        self.switch('yes')
        self.keep({'lint': 'always', 'style': 'off'})
        task = self.done_run()
        says, loaded = self.chosen(task)
        self.assertEqual((says['lint'], says['style'], loaded), ('always', 'off', ['lint']))
        # Its folder's switch at Do Not Read offers none of them, always loaded or not.
        self.switch('no')
        task = self.done_run()
        self.assertNotIn('lint', self.chosen(task)[0])
        self.assertEqual(self.chosen(task)[1], [])

    def test_it_is_read_once_and_a_run_at_work_is_not_changed(self):
        self.keep(KEPT)
        taken = loop.AgentKind._take_skills

        def changing(kind, context, stretch):
            made = taken(kind, context, stretch)
            self.db.folders.update(self.folder_id, {'skill_choices': {'more': 'always', 'sums': 'off'}})
            return made
        with patch.object(loop.AgentKind, '_take_skills', changing):
            task = self.done_run()
        self.assertEqual(self.chosen(task), ({'more': None, 'sums': 'always', 'tidy': 'off'}, ['sums']))

    def test_it_is_read_after_the_question_about_the_project_s_skills(self):
        self.project('lint')
        self.keep({'lint': 'always'})
        task = self.new_agent(DONE)
        self.assertEqual(self.lists(task['id']), [])
        task = self.answers(task, project_skills.READ)
        self.assertEqual(self.chosen(task), ({'lint': 'always', 'more': None, 'sums': None, 'tidy': None}, ['lint']))

    def test_a_command_s_run_has_it_and_one_in_a_folder_granted_for_it_alone_has_none(self):
        self.keep(KEPT)
        record = rec.request_record('agent', target=TARGET, folder=self.work)
        self.script += [answering(*DONE)]
        params = rec.send_params(rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part('Do it.')]), record)
        task = self.reach(test_tool_run.in_process(self.engine).send(params, 'cli')['id'], *rec.TERMINAL)
        self.assertEqual(self.chosen(task), ({'more': None, 'sums': 'always', 'tidy': 'off'}, ['sums']))
        task = self.command_run(DONE)
        self.assertEqual((task['status']['state'], self.chosen(task)),
                         (rec.COMPLETED, ({'more': None, 'sums': None, 'tidy': None}, [])))

    def test_a_recipe_s_run_goes_by_the_recipe_alone(self):
        self.keep({'sums': 'always', 'more': 'off'})
        for more, says in (({}, None), ({'skills': ['more', 'sums']}, {'more': None, 'sums': None})):
            self.script.append(answering(*DONE))
            task = self.play(for_agent(**more), folder=self.work)
            self.assertEqual(task['status']['state'], rec.COMPLETED)
            self.assertEqual(self.given_of(task), [])
            self.assertEqual(self.chosen(task)[0] if says else self.lists(task['id']), says or [])


class ChildTests(Skills, children.FolderCase):
    def setUp(self):
        super().setUp()
        self.db.skills.environ = {'HOME': self.home}
        for name in ('sums', 'tidy'):
            write_skill(self.db.skills.library, name, {'name': name, 'description': f'What {name} does.'},
                        f'BODY-OF-{name}\n')
            self.db.skills.say(places.LIBRARY, name, on=True, files='0' * 64)

    def test_a_sub_agent_has_the_list_as_it_was_resolved_and_not_what_the_folder_always_loads(self):
        self.db.folders.update(self.db.folders.folders()[0]['id'], {'skill_choices': KEPT})
        self.child('Task A.', answering(piece('A.'), done()))
        task = self.start([piece(calls=[children.spawn('Task A.', name='a')]), done()],
                          [piece(calls=[children.wait('a', seconds=30)]), done()], DONE)
        self.assertEqual(self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)['status']['state'], rec.COMPLETED)
        parent, child = (json.dumps(request['messages']) for request in (self.calls[0], *self.asked['Task A.']))
        self.assertIn('BODY-OF-sums', parent)
        self.assertNotIn('BODY-OF', child)
        self.assertIn('- sums: What sums does.', child)
        self.assertNotIn('tidy', parent + child)


if __name__ == '__main__':
    unittest.main()
