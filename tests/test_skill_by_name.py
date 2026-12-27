"""A skill loaded for one run by its name (step 13, WP-304): `/name` at the head of the message that starts an agent's
run, which the engine takes off, and the names a request brings (`loadSkills`, `tureen run --skill`). First what must
hold: a message that begins with no slash sends the bytes and keeps the events it did and nothing is looked for, and one
that begins with a slash and no skill's name is sent exactly as typed. Then the load: before the run's first request,
beside what the session always loads, said at the run's head, once in a session while its text is still sent; one the
session set to off; skills off as a whole; a model that calls no tool; a project's skill by its folder's switch; and what
is no run's start, and is sent as typed.

A scripted model (none is called) through a real engine, with skills in folders of the test's own; no file of one is
run."""
import json
import os
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from engine_kind import WAIT
from script_kit import SAY
from skill_kit import built_in, write_skill
from src import skill_choice
from src.agent import by_name, loop, skill_scripts, skill_tools, subagents
from src.agent.request import send_params, steer_params
from src.agent.skill_tools import Load, mine
from src.engine import events as ev
from src.engine import records as rec
from src.engine.run import RunKind
from src.skills import offered, places, project, state
from test_agent_loop import TARGET
from test_chat_run import answering, call, done, piece
from test_os_shell import BY_RULE
from test_project_skills import SkillsCase
from test_skill_tools import loading

DONE = [piece('Done.'), done()]


class NameCase(SkillsCase):
    def add(self, name, description=None, on=True, body=None):
        write_skill(self.db.skills.library, name, {'name': name, 'description': description or f'What {name} does.'},
                    body or f'BODY-OF-{name}\n')
        self.db.skills.say(places.LIBRARY, name, on=on, files='0' * 64)

    def setUp(self):
        super().setUp()
        self.add('sums')
        self.add('more')

    def ran(self, prompt, *replies, **fields):
        task = self.new_agent(*(replies or (DONE,)), prompt=prompt, **fields)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        return task

    def engine_kind(self):
        return self.runtime.engine.kind('agent')

    def sent_text(self, task):
        """The message as it is stored: what the person sent."""
        row, = [row for row in self.db.runs.context_details(task['contextId'])['messages']
                if row['run_id'] == task['id'] and row['role'] == 'user']
        return row['content']

    def loads(self, task):
        return [event['value'] for event in self.stored_of(task['id'], ev.CUSTOM) if event['name'] == ev.SKILLS_GIVEN]

    def said(self, task):
        return [value['text'] for value in self.loads(task)]

    def bytes_of(self, number):
        return json.dumps({key: value for key, value in self.calls[number].items() if key != 'cancellable'},
                          default=str)

    def events_of(self, task):
        return [(event['type'], event.get('name'), event.get('stepName'), event.get('value'), event.get('delta'),
                 event.get('content'), event.get('outcome')) for _s, event in self.stored(task['id'])]


class AsTypedTests(NameCase):
    """What must hold above all."""

    def test_a_message_with_no_slash_first_looks_for_nothing_and_sends_and_keeps_what_it_did(self):
        kind = self.engine_kind()
        for text in ('Do it.', 'sums', ' /sums x', '\n/sums x', 'Use /sums on it.', '//sums x', '/ sums', '/'):
            with self.subTest(text=text):
                record = {'kind': 'agent', 'folder': self.work}
                message = rec.message('m', rec.ROLE_USER, [rec.text_part(text)])
                with patch.object(offered, 'everything') as looked, patch.object(project, 'find') as walked:
                    begun = kind.begin(record, message, 'tab')
                looked.assert_not_called()
                walked.assert_not_called()
                self.assertIs(begun.record, record)
                self.assertIs(begun.message, message)
        with patch.object(loop.AgentKind, 'begin', RunKind.begin):
            before = self.ran('Do it.')
        now = self.ran('Do it.')
        self.assertEqual(self.bytes_of(1), self.bytes_of(0))
        self.assertEqual(self.events_of(now), self.events_of(before))
        self.assertEqual({key: value for key, value in self.db.runs.get_run(now['id'])['request'].items()},
                         {key: value for key, value in self.db.runs.get_run(before['id'])['request'].items()})

    def test_a_slash_and_no_skill_s_name_is_sent_exactly_as_typed(self):
        self.add('quiet', on=False)
        self.add('tureen-mine')
        for text in ('/nothing here', '/Sums x', '/sums, x', '/sums: x', '/sums/x y', '/usr/bin is full', '/quiet x',
                     '/tureen-mine x', '/more! ', ' /sums x', '/nothing', '/sums\u200b x'):
            with self.subTest(text=text):
                count = len(self.calls)
                with patch.object(loop.AgentKind, 'begin', RunKind.begin):
                    before = self.ran(text)
                now = self.ran(text)
                self.assertEqual(self.sent_text(now), text)
                self.assertEqual(self.bytes_of(count + 1), self.bytes_of(count))
                self.assertEqual(self.events_of(now), self.events_of(before))
                self.assertNotIn('loadSkills', self.db.runs.get_run(now['id'])['request'])


class LoadTests(NameCase):
    def test_the_name_is_taken_off_and_the_skill_loaded_before_the_first_request(self):
        with built_in():
            task = self.ran('/tureen-tools List the files.')
        self.assertEqual(self.sent_text(task), 'List the files.')
        self.assertEqual(self.engine.get_session({'contextId': task['contextId']})['title'], 'List the files.')
        self.assertEqual(self.said(task), ['Loaded the skill tureen-tools.'])
        first = self.given(0)[1]['content']
        self.assertTrue(first.startswith('List the files.\n\n'))
        self.assertEqual(first.count(skill_tools.begins('tureen-tools')), 1)
        self.assertEqual(self.db.runs.get_run(task['id'])['request']['loadSkills'], ['tureen-tools'])

    def test_a_name_alone_and_white_space_of_any_kind_after_it(self):
        for text, sent in (('/sums', 'Use the sums skill.'), ('/sums  \n', 'Use the sums skill.'),
                           ('/sums\n\nAdd it\nup.', 'Add it\nup.'), ('/sums /more x', '/more x')):
            with self.subTest(text=text):
                task = self.ran(text)
                self.assertEqual((self.sent_text(task), self.said(task)), (sent, ['Loaded the skill sums.']))

    def test_a_second_run_of_the_session_gives_it_once_and_a_changed_one_again(self):
        first = self.ran('/sums One.')
        second = self.ran('/sums Two.', context_id=first['contextId'])
        self.assertEqual((self.sent_text(second), self.loads(second)), ('Two.', []))
        self.assertEqual(json.dumps(self.given(-1)).count('BODY-OF-sums'), 1)
        self.add('sums', body='NEW-BODY\n')
        third = self.ran('/sums Three.', context_id=first['contextId'])
        self.assertEqual(self.said(third), ['Loaded the skill sums.'])
        self.assertIn('NEW-BODY', json.dumps(self.given(-1)))

    def test_before_what_the_session_always_loads_each_once(self):
        chosen = {'request': {'kind': 'agent', 'skills': {'choices': {'more': 'always', 'sums': 'always'}},
                              'loadSkills': ['more']}}
        task = self.ran('/sums Do it.', session_settings=chosen)
        self.assertEqual([value['given'] for value in self.loads(task)], [['sums', 'more']])
        later = self.ran('Again.', context_id=task['contextId'])
        self.assertNotIn('loadSkills', self.db.runs.get_run(later['id'])['request'])  # no session keeps them

    def test_the_names_a_request_brings_with_the_message_s_first(self):
        self.add('third')
        task = self.ran('/sums Do it.', load_skills=['more', 'sums', 'gone', 'third'])
        value, = self.loads(task)
        self.assertEqual(value['given'], ['sums', 'more', 'third'])
        self.assertEqual(value['text'], 'Loaded the skills sums, more, third. Not loaded: gone (not offered to this run).')
        self.assertEqual(self.db.runs.get_run(task['id'])['request']['loadSkills'], ['sums', 'more', 'gone', 'third'])

    def test_a_member_that_is_no_list_of_names_is_refused(self):
        many = [f'a{n}' for n in range(skill_choice.MOST_LOADS + 1)]
        for names in (['a', 'a'], ['a b'], ['../a'], [1], 'sums', many, [*many, 'b']):
            with self.subTest(names=names), self.assertRaises(Exception) as raised:
                self.sent(self.with_loads(send_params('Do it.', folder=self.work), names))
            self.assertIn('loadSkills', str(raised.exception))
        self.assertEqual(self.calls, [])
        # Eight of a client's, and the message's own beside them.
        task = self.ran('/sums x', load_skills=many[:-1])
        self.assertEqual(self.db.runs.get_run(task['id'])['request']['loadSkills'], ['sums', *many[:-1]])

    @staticmethod
    def with_loads(params, names):
        request = json.loads(json.dumps(params))
        record = next(value for value in request['metadata'].values() if isinstance(value, dict) and 'kind' in value)
        record['loadSkills'] = names
        return request

    def test_a_look_that_takes_too_long_or_fails_sends_the_message_as_typed(self):
        find = places.find

        def slow(given, end=None):
            found = find(given, end)
            return found if end is None else (time.sleep(max(end - time.monotonic(), 0) + 0.01), found)[1]
        with patch.object(places, 'find', slow), patch.object(by_name, 'SECONDS', 0.05):
            task = self.ran('/sums x')
        self.assertEqual((self.sent_text(task), self.loads(task)), ('/sums x', []))
        with patch.object(by_name, 'named', side_effect=OSError('no')), \
                self.assertLogs('src.agent.by_name', 'ERROR'):
            self.assertEqual(self.sent_text(self.ran('/sums x')), '/sums x')

    def test_the_deadline_bounds_every_part_of_the_look(self):
        end = time.monotonic() - 1
        found = offered.everything(self.db.settings, self.db.skills, end)
        self.assertEqual((found.skills, any(each.cut for each in found.places)), ((), True))
        self.project('ours')
        held = self.engine_kind().app.executor.project_of({'folder': self.work}).held()
        self.assertEqual((project.find(held.working, held.reach, end).skills,
                          project.find(held.working, held.reach, end).cut), ((), True))
        twice = [places.Found(places.Place('agents', '/a'), each.skill) for each in
                 offered.everything(self.db.settings, self.db.skills).skills if each.skill.name == 'sums'] * 2
        rows = [{'place': 'agents', 'path': '', 'name': 'sums', 'is_on': True, 'scripts': False, 'hash': '1' * 64}]
        self.assertEqual(state.settled(twice, rows, end)[1], {twice[0].key})


class OffTests(NameCase):
    """What the session chooses, and a run that can have no skill."""

    def test_one_that_is_off_for_the_session_is_loaded_and_read_and_still_not_told_of(self):
        write_skill(self.db.skills.library, 'sums', {'name': 'sums', 'description': 'What sums does.'}, 'BODY-OF-sums\n')
        with open(os.path.join(self.db.skills.library, 'sums', 'table.md'), 'w', encoding='utf-8') as stream:
            stream.write('THE-TABLE\n')
        reading = {'function': {'name': skill_tools.RESOURCE, 'arguments': {'skill': 'sums', 'path': 'table.md'}}}
        chosen = {'choices': {'sums': 'off'}}
        task = self.ran('/sums x', [piece(calls=[reading, loading('sums')]), done()], DONE, skills=chosen)
        self.assertEqual(self.said(task), ['Loaded the skill sums.'])
        entry = next(one for one in self.lists(task['id'])[0]['skills'] if one['name'] == 'sums')
        self.assertEqual(entry['choice'], 'off')
        self.assertNotIn('- sums:', self.system())
        read, again = self.results(task['id'])
        self.assertIn('THE-TABLE', read)
        self.assertIn('is loaded already', again)
        self.assertEqual(self.names_of(0), ['more'])
        # In a later run it is loaded by its name again: its text stands, and its files are read all the same.
        later = self.ran('/sums y', [piece(calls=[reading, loading('sums')]), done()], DONE, skills=chosen,
                         context_id=task['contextId'])
        read, again = self.results(later['id'])
        self.assertEqual((self.loads(later), 'THE-TABLE' in read, 'is loaded already' in again), ([], True, True))
        # And in one that does not name it, it is none of the run's.
        last = self.ran('z', [piece(calls=[reading]), done()], DONE, skills=chosen, context_id=task['contextId'])
        self.assertIn('There is no skill named sums', self.results(last['id'])[0])

    def names_of(self, number):
        """The names `load_skill`'s definition enumerates in a request; None where the request has no such tool."""
        for tool in self.calls[number].get('tools') or ():
            if tool['function']['name'] == skill_tools.LOAD:
                return tool['function']['parameters']['properties']['name']['enum']
        return None

    def test_with_every_skill_off_the_run_has_the_tools_for_the_one_loaded_by_name_alone(self):
        chosen = {'choices': dict.fromkeys(('sums', 'more'), 'off')}
        plain = self.ran('x', skills=chosen)
        self.assertIsNone(self.names_of(0))
        task = self.ran('/sums x', [piece(calls=[loading('more')]), done()], DONE, skills=chosen)
        self.assertEqual((self.names_of(1), self.names_of(2)), (['sums'], ['sums']))
        self.assertIn('There is no skill named more', self.results(task['id'])[0])
        self.assertEqual(self.system(1), self.system(0))  # no list
        self.restart()
        later = self.ran('/sums y', skills=chosen, context_id=task['contextId'])
        self.assertEqual((self.loads(later), self.names_of(3)), ([], ['sums']))
        # One that could not be loaded brings no tools.
        self.ran('x', skills=chosen, load_skills=['gone'])
        self.assertIsNone(self.names_of(4))
        self.assertEqual(self.loads(plain), [])

    def test_one_that_is_off_with_no_room_is_not_said_to_be_loadable(self):
        self.add('sums', body='long line of it\n' * 20000)
        self.ran('/sums x', skills={'choices': {'sums': 'off'}})
        sent = json.dumps(self.given(0))
        self.assertIn('The skill sums is not given, for want of room. Go on without it.', sent)
        self.assertNotIn('load it with load_skill', sent)

    def test_with_skills_off_for_the_session_the_name_is_off_the_message_and_the_head_says_why(self):
        off = {'on': False, 'choices': {'more': 'always'}}
        plain = self.ran('Do it.', skills=off)
        task = self.ran('/sums Do it.', skills=off)
        self.assertEqual((self.sent_text(task), self.said(task)),
                         ('Do it.', ['Not loaded: sums (skills are off for this session).']))
        self.assertEqual(self.bytes_of(1), self.bytes_of(0))
        self.assertEqual((self.lists(task['id']), self.loads(plain)), ([], []))
        # The next run of the session sends no empty message for it.
        self.ran('More.', skills=off, context_id=task['contextId'])
        self.assertNotIn('', [message['content'] for message in self.given(-1)])

    def test_a_model_that_calls_no_tool_is_given_no_skill_and_the_head_says_why(self):
        with patch.object(loop, '_calls_tools', return_value=False):
            task = self.ran('/sums Do it.')
        self.assertEqual((self.sent_text(task), self.said(task)),
                         ('Do it.', ['Not loaded: sums (this model cannot call tools).']))
        self.assertEqual((self.lists(task['id']), 'BODY-OF' in json.dumps(self.given(0))), ([], False))


class ProjectTests(NameCase):
    def test_a_project_s_skill_goes_by_the_folder_s_switch(self):
        self.project('ours')
        self.switch('yes')
        task = self.ran('/ours Do it.')
        self.assertEqual((self.sent_text(task), self.said(task)), ('Do it.', ['Loaded the skill ours.']))
        self.assertIn('PROJECT-BODY', json.dumps(self.given(0)))
        self.switch('no')
        with patch.object(project, 'find') as walked:
            task = self.ran('/ours Do it.')
        walked.assert_not_called()
        self.assertEqual((self.sent_text(task), self.loads(task)), ('/ours Do it.', []))
        # In no folder there is no project.
        self.switch('yes')
        task = self.ran('/ours Do it.', folder=False)
        self.assertEqual(self.sent_text(task), '/ours Do it.')

    def test_one_still_to_be_asked_about_is_loaded_where_the_answer_is_yes(self):
        self.project('ours')
        for answer, said in (('read_skills', 'Loaded the skill ours.'),
                             ('skip_skills', 'Not loaded: ours (not offered to this run).')):
            with self.subTest(answer=answer):
                self.switch('ask')
                task = self.new_agent(DONE, prompt='/ours Do it.')
                self.assertEqual(self.loads(task), [])
                task = self.answers(task, answer)
                self.assertEqual((task['status']['state'], self.sent_text(task), self.said(task)),
                                 (rec.COMPLETED, 'Do it.', [said]))


class NoStartTests(NameCase):
    """What is no run's start is sent as it was typed, and nothing is looked for."""

    def test_a_message_to_a_working_run_and_a_sub_agent_s_task(self):
        entered, gate = threading.Event(), threading.Event()

        def held(kwargs):
            entered.set()
            gate.wait(WAIT)
            yield from [piece(calls=[call('read', path='notes.txt')]), done()]
        self.script += [held, answering(*DONE)]
        task = self.sent(send_params('Do it.', TARGET, folder=self.work))
        self.addCleanup(gate.set)
        self.assertTrue(entered.wait(WAIT))
        with patch.object(by_name, 'named') as looked:
            self.engine.send(steer_params(task['id'], task['contextId'], '/sums x'))
            gate.set()
            task = self.reach(task['id'], *rec.TERMINAL)
        looked.assert_not_called()
        self.assertEqual((self.given(-1)[-1]['content'], self.loads(task)), ('/sums x', []))

    def test_a_sub_agent_s_record_has_none_of_the_run_s_names(self):
        parent = SimpleNamespace(context=SimpleNamespace(request={
            'kind': 'agent', 'target': TARGET, 'folder': self.work, 'loadSkills': ['sums'], 'skills': {'choices': {'sums': 'always'}}}))
        # Its thinking is what its spawn settled (WP-381), kept in what the record is made from.
        self.assertEqual(subagents.Agents._record(parent, {'target': TARGET, 'tools': ['read'], 'thinking': 'low'}),
                         {'kind': 'agent', 'folder': self.work, 'target': TARGET, 'tools': ['read'], 'thinking': 'low'})

    def test_only_an_agent_s_run_looks(self):
        kinds = self.runtime.engine._kinds
        self.assertEqual([name for name, kind in kinds.items() if type(kind).begin is loop.AgentKind.begin], ['agent'])


class ScriptTests(NameCase):
    """A skill off for the run and loaded by its name: its scripts go by the person's word on them, as any loaded one's."""

    def test_a_script_of_one_loaded_by_name_is_judged_by_its_own_switch_in_a_later_run_too(self):
        self.mode(BY_RULE)
        script = os.path.join(self.db.skills.library, 'sums', 'scripts', 'say.sh')
        os.mkdir(os.path.dirname(script))
        with open(script, 'w', encoding='utf-8') as stream:
            stream.write(SAY)
        chosen = {'choices': {'sums': 'off'}}
        asking = [piece(calls=[call('shell', command=f'sh {script}')]), done()]
        first = self.ran('/sums x', asking, DONE, skills=chosen)
        later = self.ran('/sums y', asking, DONE, skills=chosen, context_id=first['contextId'])
        self.assertEqual(self.loads(later), [])  # its text is still sent
        last = self.ran('z', asking, DONE, skills=chosen, context_id=first['contextId'])
        words = [skill_scripts.WORDS[why].format('sums') for why in (skill_scripts.NOT_ALLOWED, skill_scripts.NOT_OFFERED)]
        for task, said in ((first, words[0]), (later, words[0]), (last, words[1])):
            self.assertIn(said, self.results(task['id'])[0])
        self.assertEqual(self.started, [])

    def test_whose_a_load_is(self):
        load = Load('sums', 'earlier', 3, 'text')
        for record, ours in (({}, False), ({'loadSkills': ['sums']}, True), ({'loadSkills': ['more']}, False)):
            with self.subTest(record=record):
                context = SimpleNamespace(task_id='now', request=record)
                self.assertEqual(mine(load, context), ours)
        self.assertFalse(mine(None, SimpleNamespace(task_id='now', request={})))
        self.assertTrue(mine(load, SimpleNamespace(task_id='earlier', request={})))


if __name__ == '__main__':
    unittest.main()
