"""What a request, a session, a saved agent and a recipe say of skills (step 13, WP-303): the member `skills`
(`skill_choice`) as it reads, and runs of a scripted model (none is called) through a real engine with skills in folders
of the test's own. A session with one skill off and one always loaded, over its runs, a summary and a new engine; a run
with skills off, byte for byte one with none; a sub-agent that begins with the skills its spawn names, once, and shares
no load; a recipe offered the skills it names and no other; and an import that says which skills are not on and switches
none on."""
import json
import unittest
from unittest.mock import patch

import test_agent_subagents as children
import test_skill_summary as summary_tests
from skill_kit import write_skill
from src import skill_choice
from src.agent import loop, skill_list, subagents
from src.agent.request import send_params
from src.agent.skill_tools import LOAD, RESOURCE
from src.engine import events as ev
from src.engine import records as rec
from src.skills import offered, places
from src.settings_registry import RESULT_SHARE
from test_chat_run import answering, call, done, piece
from test_recipe_agent import for_agent
from test_skill_list import RunCase, Skills
from test_skill_tools import loading

DONE = [piece('Done.'), done()]
CHOSEN = {'choices': {'tidy': 'off', 'sums': 'always'}}


class PureTests(unittest.TestCase):
    def test_the_last_layer_that_names_a_skill_says(self):
        wide, near = {'a': 'off', 'b': 'always'}, {'a': 'choose'}
        self.assertEqual([skill_choice.choice(name, wide, near) for name in 'abc'], ['choose', 'always', 'choose'])
        self.assertEqual(skill_choice.choice('a', wide, None, {}), 'off')
        self.assertEqual(skill_choice.choice('a'), 'choose')

    def test_what_a_member_says(self):
        rows = ((None, True, [], []), ({}, True, [], []), ({'on': False, 'choices': {'a': 'always'}}, False, [], []),
                ({'choices': {'b': 'always', 'c': 'off', 'a': 'always', 'd': 'choose'}}, True, ['b', 'a'], ['b', 'a', 'd']))
        for value, on, always, wanted in rows:
            with self.subTest(value=value):
                self.assertEqual((skill_choice.is_on(value), skill_choice.always(value), skill_choice.wanted(value)),
                                 (on, always, wanted))


class ChoiceCase(RunCase):
    def add(self, name, description=None, on=True):
        write_skill(self.db.skills.library, name, {'name': name, 'description': description or f'What {name} does.'},
                    f'BODY-OF-{name}\n')
        self.db.skills.say(places.LIBRARY, name, on=on, files='0' * 64)

    def setUp(self):
        super().setUp()
        for name in ('sums', 'tidy', 'more'):
            self.add(name)

    def given_of(self, task_id):
        return [event['value'] for event in self.stored_of(task_id, ev.CUSTOM) if event['name'] == ev.SKILLS_GIVEN]

    def rows(self):
        return {one['name']: one['on'] for one in self.engine.list_skills()['skills']}


class SessionTests(ChoiceCase):
    def test_one_off_and_one_always_over_a_session_s_runs_and_a_new_engine(self):
        task = self.done_run(session_settings={'request': {'kind': 'agent', 'skills': CHOSEN}})
        self.assertEqual(self.db.runs.get_run(task['id'])['request']['skills'], CHOSEN)
        value, = self.lists(task['id'])
        self.assertEqual({one['name']: one.get('choice') for one in value['skills']},
                         {'sums': 'always', 'tidy': 'off', 'more': None})
        self.assertEqual((value['count'], value['text']), (2, 'Offered 2 skills.'))
        self.assertNotIn('tidy', json.dumps(self.given(0)))
        self.assertIn('- sums: What sums does.', self.system())
        # Its text is given after the person's message, before the model says a word; the head of the run says so.
        roles = [message['role'] for message in self.given(0)]
        self.assertEqual(roles, ['system', 'user'])
        self.assertTrue(self.given(0)[1]['content'].startswith('Do it.\n\n'))
        self.assertIn('BODY-OF-sums', self.given(0)[1]['content'])
        given, = self.given_of(task['id'])
        self.assertEqual((given['given'], given['text']), (['sums'], 'Loaded the skill sums.'))
        self.restart()
        later = self.done_run(context_id=task['contextId'])
        self.assertEqual(json.dumps(self.given(1)).count('BODY-OF-sums'), 1)
        self.assertEqual(self.given(1)[:2], self.given(0))
        self.assertEqual(self.db.runs.get_run(later['id'])['request']['skills'], CHOSEN)
        self.assertEqual([one['given'] for one in self.given_of(later['id'])], [])

    def test_a_request_s_own_member_stands_in_place_of_the_session_s_whole(self):
        task = self.done_run(session_settings={'request': {'kind': 'agent', 'skills': CHOSEN}}, skills={})
        self.assertNotIn('BODY-OF', json.dumps(self.given(0)))
        self.assertIn('- tidy:', self.system())
        self.assertEqual(self.given_of(task['id']), [])

    def test_switched_off_the_run_sends_the_bytes_of_one_with_no_skill(self):
        with patch.object(loop.AgentKind, 'offers_skills', lambda kind, record: False):
            self.done_run()
        with patch.object(offered, 'everything') as looked:
            task = self.done_run(skills={'on': False, 'choices': {'sums': 'always'}})
        looked.assert_not_called()
        self.assertEqual(self.bytes_of(0), self.bytes_of(1))
        self.assertEqual((self.lists(task['id']), self.given_of(task['id'])), ([], []))
        # So does one whose every skill is off, though its list is kept.
        task = self.done_run(skills={'choices': dict.fromkeys(('sums', 'tidy', 'more'), 'off')})
        self.assertEqual(self.bytes_of(0), self.bytes_of(2))
        value, = self.lists(task['id'])
        self.assertEqual((value['content'], value['count'], len(value['skills'])), ('', 0, 3))

    def bytes_of(self, number):
        return json.dumps({key: value for key, value in self.calls[number].items() if key != 'cancellable'},
                          default=str)

    def test_nothing_chosen_is_a_run_as_before(self):
        self.done_run()
        self.done_run(skills={})
        self.done_run(skills={'on': True, 'choices': {'sums': 'choose'}})
        self.assertEqual([self.bytes_of(1), self.bytes_of(2)], [self.bytes_of(0)] * 2)

    def test_a_load_of_one_that_is_off_is_answered_as_for_one_not_in_the_list(self):
        task = self.new_agent([piece(calls=[loading('tidy'), loading('nowhere')]), done()], DONE, skills=CHOSEN)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        off, unknown = self.results(task['id'])
        self.assertEqual(off.replace('tidy', 'nowhere'), unknown)
        self.assertNotIn('BODY-OF-tidy', json.dumps(self.given(-1)))

    def test_a_name_that_is_not_on_refuses_no_run_and_is_switched_on_by_nothing(self):
        self.db.skills.say(places.LIBRARY, 'more', on=False)
        before = self.db.skills.rows()
        task = self.done_run(skills={'choices': {'sums': 'always', 'more': 'always', 'gone': 'always'}})
        given, = self.given_of(task['id'])
        self.assertEqual((given['given'], [one['name'] for one in given['left']]), (['sums'], ['more', 'gone']))
        self.assertIn('Not loaded: more (', given['text'])
        self.assertNotIn('BODY-OF-more', json.dumps(self.given(0)))
        self.assertNotIn('more', [one['name'] for one in self.lists(task['id'])[0]['skills']])
        self.assertEqual(self.db.skills.rows(), before)

    def test_a_malformed_member_is_refused_as_any_field_of_the_record(self):
        with self.assertRaises(Exception) as raised:
            self.new_agent(DONE, skills={'choices': {'sums': 'on'}})
        self.assertIn('skills: ', str(raised.exception))
        self.assertEqual(self.calls, [])


class SummaryTests(summary_tests.RunCase):
    def test_what_is_always_loaded_is_given_again_after_a_summary(self):
        self.add('alpha')
        self.db.settings.set(RESULT_SHARE, 50)
        chosen = {'choices': {'alpha': 'always'}}
        self.kept(self.fixed() + 2000)
        task, sent = self.play(*[summary_tests.reading(n) for n in (1, 2, 3, 4)], summary_tests.END, skills=chosen)
        value = self.summaries(task['id'])[0]
        self.assertEqual(value['skills']['given'], ['alpha'])
        for messages in sent:
            self.assertEqual(json.dumps(messages).count('BODY-OF-alpha'), 1)


class ChildTests(Skills, children.SubagentCase):
    def setUp(self):
        super().setUp()
        self.db.skills.environ = {'HOME': self.folder}
        # What a child is given loaded follows its task in one message: a request is known by the task alone.
        first_user = children.first_user
        known = patch.object(children, 'first_user', lambda messages: (first_user(messages) or '').split('\n\n')[0])
        known.start()
        self.addCleanup(known.stop)
        for name in ('sums', 'tidy', 'more'):
            write_skill(self.db.skills.library, name, {'name': name, 'description': f'What {name} does.'},
                        f'BODY-OF-{name}\n')
            self.db.skills.say(places.LIBRARY, name, on=True, files='0' * 64)

    def given_to(self, task_id, owner=None):
        return [event['value']['given'] for event in self.stored_of(task_id, ev.CUSTOM)
                if event['name'] == ev.SKILLS_GIVEN and event.get('subagentRunId') == owner]

    def texts(self, request):
        return [name for name in ('sums', 'tidy', 'more') if f'BODY-OF-{name}' in json.dumps(request['messages'])]

    def test_a_child_begins_with_the_two_its_spawn_names_loads_a_third_and_a_second_child_shares_none(self):
        self.child('Task A.', answering(piece(calls=[loading('more')]), done()), answering(piece('A.'), done()))
        self.child('Task B.', answering(piece('B.'), done()))
        task = self.go([piece(calls=[children.spawn('Task A.', name='a', skills=['tidy', 'sums'], tools=['kit_read'])]), done()],
                       [piece(calls=[children.wait('a', seconds=30)]), done()],
                       [piece(calls=[children.spawn('Task B.', name='b')]), done()],
                       [piece(calls=[children.wait('b', seconds=30)]), done()], DONE)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        first, second = self.asked['Task A.']
        self.assertEqual([message['role'] for message in first['messages']], ['system', 'user'])
        given = first['messages'][1]['content']
        self.assertTrue(given.startswith('Task A.\n\n'))
        self.assertLess(given.index('BODY-OF-tidy'), given.index('BODY-OF-sums'))
        self.assertEqual([self.texts(first), self.texts(second)], [['sums', 'tidy'], ['sums', 'tidy', 'more']])
        # The three tools beside what it was narrowed to (the search only where a list is not described).
        self.assertEqual([tool['function']['name'] for tool in first['tools']][-2:], [LOAD, RESOURCE])
        self.assertIn('kit_read', self.offered(first))
        self.assertNotIn('kit_write', self.offered(first))
        other, = self.asked['Task B.']
        self.assertEqual(self.texts(other), [])
        self.assertIn(skill_list.BEGINS, other['messages'][0]['content'])
        self.assertNotIn('BODY-OF', json.dumps(self.calls[-1]['messages']))
        a, b = (self.child_id(task['id'], name) for name in 'ab')
        self.assertEqual([self.given_to(task['id'], owner) for owner in (a, b, None)], [[['tidy', 'sums']], [], []])
        self.assertEqual([event['metadata'][ev.TUREEN][subagents.KEY].get('skills')
                          for event in self.started(task['id'])], [['tidy', 'sums'], None])

    def test_what_the_session_always_loads_is_not_a_child_s(self):
        self.child('Task A.', answering(piece('A.'), done()))
        self.script += [answering(*chunks) for chunks in (
            [piece(calls=[children.spawn('Task A.', name='a')]), done()],
            [piece(calls=[children.wait('a', seconds=30)]), done()], DONE)]
        task = self.sent(loop_params(skills=CHOSEN))
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        request, = self.asked['Task A.']
        self.assertEqual((self.texts(request), self.texts(self.calls[0])), ([], ['sums']))
        # One the session has off is off for the child too: it has the run's list.
        self.assertNotIn('- tidy:', request['messages'][0]['content'])

    def test_a_spawn_s_skills_refused_in_words_before_anything_is_asked(self):
        self.db.settings.set('approval.read', 'always')
        cases = ((['sums', 'nowhere'], subagents.SKILLS_UNKNOWN.format(name='nowhere')
                  + ' Its skills are: more, sums, tidy.'),
                 (['sums', 'sums'], subagents.SKILLS_TWICE.format(name='sums')))
        task = self.go(*[[piece(calls=[children.spawn('Task A.', skills=names)]), done()] for names, _words in cases],
                       DONE)
        self.assertEqual(task['status']['state'], rec.COMPLETED, 'a question was asked')
        self.assertEqual(self.results_of(task['id'], subagents.SPAWN), [words for _names, words in cases])
        self.assertEqual(self.started(task['id']), [])

    def test_in_a_run_with_no_skill_the_argument_is_not_there_and_naming_one_is_refused(self):
        for name in ('sums', 'tidy', 'more'):
            self.db.skills.say(places.LIBRARY, name, on=False)
        task = self.go([piece(calls=[children.spawn('Task A.', skills=['sums'])]), done()], DONE)
        self.assertEqual(self.results_of(task['id'], subagents.SPAWN), [subagents.SKILLS_NONE])
        self.assertNotIn('skills', self.spawn_properties())
        self.db.skills.say(places.LIBRARY, 'sums', on=True)
        self.go(DONE)
        self.assertEqual(self.spawn_properties()['skills']['maxItems'], 8)

    def spawn_properties(self):
        return next(tool['function']['parameters']['properties'] for tool in self.calls[-1]['tools']
                    if tool['function']['name'] == subagents.SPAWN)

    def test_a_child_that_goes_on_after_a_new_engine_is_given_its_skills_once(self):
        self.child('Task A.', answering(piece(calls=[call('kit_network', url='https://example.org')]), done()),
                   answering(piece('A.'), done()))
        task = self.go([piece(calls=[children.spawn('Task A.', name='a', skills=['sums'],
                                                    tools=['kit_network'])]), done()],
                       [piece(calls=[children.wait('a', seconds=30)]), done()], DONE,
                       tools=[*children.ON, 'kit_network'])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.restart()
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        first, second = self.asked['Task A.']
        self.assertEqual([json.dumps(request).count('BODY-OF-sums') for request in (first, second)], [1, 1])
        self.assertEqual(second['messages'][:2], first['messages'])
        self.assertEqual(self.given_to(task['id'], self.child_id(task['id'], 'a')), [['sums']])


class RecipeChildTests(Skills, children.RecipeChildCase):
    def test_a_recipe_as_a_sub_agent_is_offered_none_and_the_spawn_says_so(self):
        self.db.skills.environ = {'HOME': self.folder}
        self.add('sums')
        self.chosen = [self.keep(children.recipe_doc(skills=['sums']))['id'],
                       self.keep(children.recipe_doc(name='Bare'))['id']]
        self.tasks['Sum up tides.'] = [answering(piece('Up.'), done()), answering(piece('Down.'), done())]
        task = self.go([piece(calls=[children.spawn_recipe('Summarise', {'topic': 'tides'}, name='s', skills=['sums'])]),
                        done()],
                       [piece(calls=[children.spawn_recipe('Summarise', {'topic': 'tides'}, name='s')]), done()],
                       [piece(calls=[children.wait('s', seconds=30)]), done()],
                       [piece(calls=[children.spawn_recipe('Bare', {'topic': 'tides'}, name='b')]), done()],
                       [piece(calls=[children.wait('b', seconds=30)]), done()], DONE)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        refused, one, bare = self.spawned(task['id'])
        self.assertEqual(refused, subagents.SKILLS_RECIPE)
        self.assertEqual((one['note'], 'note' in bare), (subagents.SKILLS_NOTE, False))
        for request in self.asked['Sum up tides.']:
            self.assertNotIn(skill_list.BEGINS, json.dumps(request))
            self.assertNotIn(LOAD, self.offered(request))


def loop_params(**fields):
    return send_params('Do it.', children.TARGET, tools=children.ON, **fields)


class RecipeTests(ChoiceCase):
    def run_of(self, **more):
        self.script.append(answering(*DONE))
        task = self.play(for_agent(**more), folder=self.work)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        return task

    def test_one_that_names_none_is_offered_none_and_one_that_names_two_those_two(self):
        with patch.object(offered, 'everything') as looked:
            self.run_of()
        looked.assert_not_called()
        task = self.run_of(skills=['more', 'sums'])
        value, = self.lists(task['id'])
        self.assertEqual(([one['name'] for one in value['skills']], value['text']), (['more', 'sums'], 'Offered 2 skills.'))
        self.assertNotIn('tidy', self.system(1))
        self.assertEqual(self.offered(1), [*self.offered(0), LOAD, RESOURCE])

    def test_one_not_on_is_left_out_with_why_and_with_none_left_nothing_is_written(self):
        self.db.skills.say(places.LIBRARY, 'tidy', on=False)
        task = self.run_of(skills=['sums', 'tidy', 'gone'])
        value, = self.lists(task['id'])
        self.assertEqual(value['text'], 'Offered 1 skill. Not offered: tidy (switched off), gone (not installed).')
        self.assertNotIn('gone', self.system(0))
        task = self.run_of(skills=['tidy', 'gone'])
        self.assertEqual(self.lists(task['id']), [])
        self.assertNotIn(LOAD, self.offered(1))
        self.assertFalse(self.rows()['tidy'])

    def test_a_session_s_choice_is_not_a_recipe_s(self):
        first = self.done_run(session_settings={'request': {'kind': 'agent', 'skills': {'on': False}}})
        self.script.append(answering(*DONE))
        task = self.play(for_agent(skills=['sums']), folder=self.work, context_id=first['contextId'])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual([one['name'] for one in self.lists(task['id'])[0]['skills']], ['sums'])


class ImportTests(ChoiceCase):
    AGENT = {'format': 1, 'name': 'Reader', 'skills': {'choices': {'sums': 'always', 'tidy': 'choose', 'gone': 'always',
                                                                   'more': 'off'}}}

    def test_an_import_says_which_are_not_on_and_only_where_some_are_not(self):
        self.db.skills.say(places.LIBRARY, 'tidy', on=False)
        before = self.db.skills.rows()
        for run, document in ((self.engine.import_agent, self.AGENT),
                              (self.engine.import_recipe, for_agent(skills=['tidy', 'sums', 'gone']))):
            for dry in (True, False):
                with self.subTest(name=document['name'], dry=dry):
                    self.assertEqual(run({'document': document, 'dryRun': dry})['skillsNotOn'], ['tidy', 'gone'])
        self.assertEqual(self.db.skills.rows(), before)
        with patch.object(offered, 'everything') as looked:
            self.assertNotIn('skillsNotOn', self.engine.import_agent({'document': {'format': 1, 'name': 'Bare'}}))
            self.assertNotIn('skillsNotOn', self.engine.import_recipe({'document': for_agent(name='Bare')}))
        looked.assert_not_called()
        self.assertNotIn('skillsNotOn', self.engine.import_agent(
            {'document': dict(self.AGENT, name='Sums', skills={'choices': {'sums': 'always'}})}))

    def test_a_run_from_an_imported_agent_and_from_an_imported_recipe_is_not_offered_the_one_that_is_off(self):
        self.db.skills.say(places.LIBRARY, 'tidy', on=False)
        before = self.db.skills.rows()
        agent = self.engine.import_agent({'document': dict(self.AGENT, skills={'choices': {'tidy': 'always'}})})['agent']
        recipe = self.engine.import_recipe({'document': for_agent(skills=['tidy', 'sums'])})['recipe']
        self.done_run(skills=self.engine.get_agent({'id': agent['id']})['document']['skills'])
        self.script.append(answering(*DONE))
        task = self.play(recipe_id=recipe['id'], folder=self.work)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        for number in (0, 1):
            self.assertIn('- sums:', self.system(number))
            self.assertNotIn('- tidy:', self.system(number))
            self.assertNotIn('BODY-OF', json.dumps(self.given(number)))
        self.assertEqual(self.db.skills.rows(), before)


if __name__ == '__main__':
    unittest.main()
