"""A project's notes (step 23, WP-438), below the window: that every statement of the store names its place, and a note of a folder, of a
project, of another project and for everywhere is each reached as its own alone; that the table holds to it, also in a database made
before; what a scripted model is sent and in what order; what `remember` asks and where it saves; that another project's note is
answered as an unknown one; what a project's deletion, archiving and a session's move do; the person's calls; and an outside MCP
client, which sees no difference. No display."""
import ast
import json
import re
import sqlite3
import threading
import unittest
import uuid
from pathlib import Path

import test_mcp_agent_runs
from src import notes_store
from src.agent import notes
from src.agent.request import send_params
from src.engine import events as ev
from src.engine import own
from src.engine import records as rec
from src.engine.connection import Connection, hello
from src.engine.errors import EngineError, InvalidParamsError
from src.notes_store import AGENT, EVERYWHERE, MOST, PERSON, NoProject, Place, TooMany, in_folder, in_project, place_of
from src.run_words import note_lines, notes_by_place, notes_read
from src.search_reader import SCHEMA_VERSION
from src.settings_registry import MEMORY
from src.tools import policy
from engine_kind import until
from test_agent_loop import TARGET
from test_agent_stuck import gated
from test_agent_subagents import SubagentCase, spawn, wait
from test_chat_run import answering, call, done, piece
from test_mcp_agent_runs import answers
from test_memory import END, Memory, forget, recall, remember
from test_new_agent import NewAgentCase
from test_recipe_agent import Case as RecipeAgentCase, for_agent
from test_skill_calls import SkillCase
from test_upgrade import UpgradeCase, before_rules

MARKUP = '<b>&amp; “all”'
SOURCES = Path(__file__).resolve().parent.parent / 'src'


class StoreTests(UpgradeCase):
    def places(self, db) -> dict:
        """Four places, each with one note of the same words but for its own name."""
        ids = [db.projects.put({'name': name})[0]['id'] for name in ('Heron', 'Egret')]
        places = {'folder': in_folder('/work'), 'one': in_project(ids[0]), 'two': in_project(ids[1]), 'everywhere': EVERYWHERE}
        for name, where in places.items():
            db.notes.add(f'Of {name}.', where, PERSON)
        return places

    @staticmethod
    def words(db) -> dict:
        """Every note there is, by the table itself: its words and the two columns of its place."""
        with db._get_conn() as conn:
            return {row['words']: (row['folder'], row['project_id']) for row in conn.execute('SELECT * FROM notes')}

    def test_each_statement_reaches_the_notes_of_its_own_place_alone(self):
        for name in ('folder', 'one', 'two', 'everywhere'):
            with self.subTest(place=name):
                db = self.open(self.folder / f'{name}.db')
                places = self.places(db)
                own_place, others = places[name], [each for key, each in places.items() if key != name]
                note, = db.notes.of(own_place)
                self.assertEqual((note['words'], place_of(note)), (f'Of {name}.', own_place))
                whole = {f'Of {key}.': each.columns for key, each in places.items()}
                self.assertEqual(self.words(db), whole)
                for other in others:  # neither changed nor forgotten as a note of another place
                    self.assertIsNone(db.notes.change(note['id'], other, note['words'], 'Changed.', AGENT))
                    self.assertFalse(db.notes.forget(note['id'], note['words'], other))
                    self.assertEqual(db.notes.forget_all(other, [(note['id'], note['words'])]), 0)
                self.assertEqual(self.words(db), whole)
                self.assertEqual(place_of(db.notes.change(note['id'], own_place, note['words'], 'Changed.', AGENT)), own_place)
                for other in (*others, own_place):  # moved by the person to each, and back
                    self.assertEqual(place_of(db.notes.correct(note['id'], 'Changed.', 'Changed.', other)), other)
                self.assertEqual(place_of(db.notes.correct(note['id'], 'Changed.', 'Again.', None)), own_place)
                self.assertEqual({(each['words'], place_of(each)) for each in db.notes.every()},
                                 {('Again.', own_place), *((f'Of {key}.', each) for key, each in places.items() if key != name)})
                self.assertEqual(db.notes.forget_all(own_place), 1)
                self.assertEqual(self.words(db), {words: found for words, found in whole.items() if words != f'Of {name}.'})

    def test_a_full_place_leaves_room_in_the_others(self):
        db = self.open()
        places = self.places(db)
        for number in range(MOST - 1):
            db.notes.add(f'{number}', places['one'], PERSON)
        for work in (lambda: db.notes.add('More.', places['one'], PERSON),
                     lambda: db.notes.correct(db.notes.of(EVERYWHERE)[0]['id'], 'Of everywhere.', 'Of everywhere.', places['one'])):
            with self.assertRaises(TooMany):
                work()
        for name in ('folder', 'two', 'everywhere'):
            db.notes.add('More.', places[name], PERSON)
        self.assertEqual(db.projects.get(places['one'].project_id)['notes'], MOST)
        self.assertEqual(db.projects.get(places['two'].project_id)['notes'], 2)

    def test_a_place_is_one_of_three_and_the_table_holds_to_it(self):
        for given in ((None, None), ('/work', 'p'), ('', None), (None, ''), ('/work', None, True)):
            with self.subTest(given=given), self.assertRaises(ValueError):
                Place(*given)
        db = self.open()
        project = self.places(db)['one'].project_id
        with db._get_conn() as conn:
            for statement, given in (
                    ('UPDATE notes SET folder=? WHERE project_id IS NOT NULL', ('/work',)),
                    ('UPDATE notes SET project_id=? WHERE folder IS NOT NULL', (project,)),
                    ("UPDATE notes SET project_id=? WHERE words='Of everywhere.'", ('none',))):
                with self.subTest(statement=statement), self.assertRaises(sqlite3.IntegrityError):
                    conn.execute(statement, given)
        for work in (lambda: db.notes.add('More.', in_project('none'), PERSON),
                     lambda: db.notes.correct(1, 'Of folder.', 'Of folder.', in_project('none'))):
            with self.assertRaises(NoProject):
                work()

    def test_a_project_deleted_takes_its_own_notes_and_no_other(self):
        db = self.open()
        places = self.places(db)
        self.assertTrue(db.projects.delete(places['one'].project_id))
        self.assertEqual(sorted(self.words(db)), ['Of everywhere.', 'Of folder.', 'Of two.'])
        again = db.projects.put({'name': 'Heron'})[0]  # by the same name another project
        self.assertEqual((db.notes.of(in_project(again['id'])), len(db.notes.of(EVERYWHERE))), ([], 1))

    def test_a_database_of_version_58_keeps_each_note_as_it_was(self):
        db = self.open()
        project = db.projects.put({'name': 'Heron'})[0]['id']
        for number, where in enumerate((in_folder('/work'), EVERYWHERE, in_folder('/gone'), EVERYWHERE)):
            db.notes.add(f'Note {number}.', where, AGENT, 'Reviewer', 's', 'r', at=1000.0 + number)
        db.notes.forget(4, 'Note 3.')  # its number is given to no later one
        kept = db.notes.every()
        with db._get_conn() as conn:
            before_rules(conn)
            conn.execute('DROP INDEX notes_project')
            conn.execute('ALTER TABLE notes DROP COLUMN project_id')
            conn.execute('PRAGMA user_version=58')
            conn.commit()
        db.close()
        upgraded = self.open()
        self.assertEqual((upgraded.upgraded_from, self.version(self.path)), (58, SCHEMA_VERSION))
        self.assertEqual(len(list(self.folder.glob(f'*.pre-v{SCHEMA_VERSION}-*.bak'))), 1)
        self.assertEqual(upgraded.notes.every(), kept)
        self.assertEqual([row['project_id'] for row in kept], [None] * 3)
        self.assertEqual([row['id'] for row in upgraded.notes.of(in_folder('/gone'))], [3])
        self.assertEqual(upgraded.notes.add('Later.', in_project(project), PERSON)['id'], 5)
        self.assertEqual([row['id'] for row in upgraded.notes.of(EVERYWHERE)], [2])
        with upgraded._get_conn() as conn, self.assertRaises(sqlite3.IntegrityError):
            conn.execute("UPDATE notes SET folder='/work' WHERE id=5")

    def test_no_statement_on_the_notes_asks_for_a_folder_alone(self):
        """Each string of the sources that is a statement on the table `notes`: one with no folder may be a project's."""
        found = []
        for path in SOURCES.rglob('*.py'):
            text = path.read_text(encoding='utf-8')
            if 'notes' not in text:
                continue
            for node in ast.walk(ast.parse(text)):
                said = (node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else
                        ''.join(part.value if isinstance(part, ast.Constant) else '{}' for part in node.values)
                        if isinstance(node, ast.JoinedStr) else '')
                if re.search(r'\b(FROM|INTO|UPDATE|JOIN)\s+notes\b', said):
                    found.append((path.name, said))
                if re.search(r'\bfolder\s*(IS\b|=\s*\?)', said) and (path.name == 'notes_store.py' or 'notes' in said):
                    with self.subTest(file=path.name, said=said):
                        self.assertRegex(said, r'\bproject_id\s*(IS\b|=\s*\?)')
        self.assertEqual({name for name, _said in found}, {'notes_store.py'})  # nobody else asks the table by its name
        self.assertGreaterEqual(len(found), 12)
        self.assertRegex(notes_store._OF_PLACE, r'folder IS \? AND project_id IS \?')


class ProjectNotes(Memory):
    def project(self, name='Heron', **fields) -> str:
        return self.engine.put_project({'name': name, **fields})['project']['id']

    def everything(self) -> dict:
        """Every note there is, by its words: its folder and its project."""
        with self.db._get_conn() as conn:
            return {row['words']: (row['folder'], row['project_id']) for row in conn.execute('SELECT * FROM notes ORDER BY id')}


class RunTests(ProjectNotes, NewAgentCase):
    def lines(self, index=-1) -> list:
        """The notes' part of a request, but for the first line and the last."""
        lines = self.system(index).split('\n')
        return [re.sub(r'^#\d+ \([^)]*\) ', '', line) for line in lines[lines.index(notes.WORDS) + 1:lines.index(notes.ENDS)]] \
            if notes.WORDS in lines else []

    def further(self) -> str:
        path = self.place('further')
        self.db.folders.add(path, trust='trusted', home_confirmed=True)
        return path

    def of_each(self, project, other) -> dict:
        further = self.further()
        return {words: self.note(words, folder, project=of) for words, folder, of in (
            ('Of all.', None, None), ('Of the further.', further, None), ('Of Heron.', None, project),
            ('Of Egret.', None, other), ('Of the work.', self.work, None))}

    def test_the_order_and_who_is_sent_what(self):
        project, other = self.project(MARKUP), self.project('Egret')
        self.of_each(project, other)
        further = self.place('further')
        task = self.new_agent(END, project_id=project, allowed_folders=[further])
        self.assertEqual(self.lines(), ['For this folder:', 'Of the work.', f'For the project {MARKUP}:', 'Of Heron.',
                                        f'For the folder {further}:', 'Of the further.', 'For every folder:', 'Of all.'])
        value = self.kept(task['id'])[0]['value']
        self.assertEqual((value['project'], value['count'], value['more']), ({'id': project, 'name': MARKUP}, 4, 0))
        self.assertEqual([(where, name, [note['words'] for note in found]) for where, name, found in notes_by_place(notes_read(value))], [
            ('here', None, ['Of the work.']), ('project', MARKUP, ['Of Heron.']), ('folder', further, ['Of the further.']),
            ('everywhere', None, ['Of all.'])])
        for folder, of, expected in (
                (False, project, [f'For the project {MARKUP}:', 'Of Heron.', 'For every folder:', 'Of all.']),
                (False, other, ['For the project Egret:', 'Of Egret.', 'For every folder:', 'Of all.']),
                (False, None, ['For every folder:', 'Of all.']),
                (True, None, ['For this folder:', 'Of the work.', 'For every folder:', 'Of all.'])):
            with self.subTest(folder=folder, project=of):
                task = self.new_agent(END, folder=folder, project_id=of)
                self.assertEqual(self.lines(), expected)
                self.assertEqual('project' in self.kept(task['id'])[0]['value'], of is not None)

    def test_the_project_s_have_room_before_the_further_folders_and_everywhere(self):
        project, further = self.project('é' * 90), self.further()
        for number in range(12):
            self.note(f'{number} ' + 'ü' * 200, project=project, at=1000.0 + number)
        self.note('Of the further.', further)
        self.note('Of all.')
        task = self.new_agent(END, project_id=project, allowed_folders=[further])
        value = self.kept(task['id'])[0]['value']
        self.assertTrue(all('project' in note for note in value['notes']))
        self.assertGreater(value['more'], 2)
        self.assertEqual(len(value['notes']) + value['more'], 14)
        part = self.system()[self.system().index(notes.WORDS):self.system().index(notes.ENDS)] + notes.ENDS
        self.assertLessEqual(len(part.encode()), notes.BYTES)

    def test_a_project_s_name_ends_no_heading_and_no_block(self):
        # The engine takes no such name: put into the table past it.
        project = self.db.projects.put({'name': 'One\nTwo\u2028' + notes.ENDS})[0]['id']
        self.note('Of it.', project=project)
        self.new_agent(END, folder=False, project_id=project)
        self.assertEqual(self.system().split('\n').count(notes.ENDS), 1)
        self.assertEqual(self.lines(), [f'For the project One⟨U+000A⟩Two⟨U+2028⟩{notes.ENDS}:', 'Of it.'])

    def saved(self, reply, lines, **how):
        """A run that asks to save, its question of these lines, allowed; the task."""
        task = self.new_agent(reply, END, **how)
        message, found, _options = self.question(task)
        self.assertEqual((message, found), ('Allow the agent to save this note for later sessions?', lines))
        return self.respond(task['id'], policy.ALLOW_ONCE)

    def test_where_a_note_is_saved_and_what_is_asked(self):
        project = self.project(MARKUP)
        self.saved(remember('A.'), [f'For this folder: {self.work}', 'Note: A.'], project_id=project)
        self.saved(remember('B.', scope='project'), [f'For the project {MARKUP}', 'Note: B.'], project_id=project)
        self.saved(remember('C.'), [f'For the project {MARKUP}', 'Note: C.'], project_id=project, folder=False)
        task = self.saved(remember('D.', scope='everywhere'), ['For every folder', 'Note: D.'], project_id=project, folder=False)
        self.saved(remember('E.'), ['For every folder', 'Note: E.'], folder=False)
        self.assertEqual(self.everything(), {'A.': (self.work, None), 'B.': (None, project), 'C.': (None, project),
                                             'D.': (None, None), 'E.': (None, None)})
        self.assertIn('Kept as note #4 for every folder.', self.results(task['id'])[0])
        # A place the run has none of is refused, and nothing is asked.
        for scope, how, said in (
                ('folder', {'folder': False}, 'This run works in no folder: a note can only be kept with the scope everywhere.'),
                ('folder', {'folder': False, 'project_id': project},
                 'This run works in no folder: a note can only be kept with the scope project or everywhere.')):
            with self.subTest(scope=scope, **how):
                task = self.new_agent(remember('F.', scope=scope), END, **how)
                self.assertEqual((task['status']['state'], self.results(task['id'])), (rec.COMPLETED, [said]))
        # In no project the scope is not offered, and one named all the same is a mistake in the call, as any other word.
        for folder in (True, False):
            task = self.new_agent(remember('F.', scope='project'), remember('F.', scope='nonsense'), END, folder=folder)
            self.assertEqual(task['status']['state'], rec.COMPLETED)
            mistakes = self.results(task['id'])
            self.assertEqual(mistakes[0].replace('project', 'nonsense'), mistakes[1])
        self.assertEqual(len(self.everything()), 5)

    def test_the_scope_is_offered_only_in_a_run_that_began_in_a_project(self):
        """The two definitions, byte for byte as a scripted model receives them."""
        before = ('{"type": "function", "function": {"name": "remember", "description": "Keep a short note for later sessions. Save what '
                  'will matter in another session and is not already in the files; never a key, a password or anything secret. A note '
                  'permits nothing. The user is asked.", "parameters": {"type": "object", "properties": {"note": {"type": "string", '
                  '"minLength": 1, "description": "At most 500 characters."}, "scope": {"enum": ["folder", %s"everywhere"], '
                  '"description": "Who is sent it: sessions in this folder, the default where there is one%severy folder."}, "id": '
                  '{"type": "integer", "minimum": 1, "description": "A note to give these words instead; its scope stays."}}, '
                  '"required": ["note"], "additionalProperties": false}}}')
        bare, whole = before % ('', ', or in '), before % ('"project", ', "; those of this session's project; or those in ")
        project = self.project()

        def sent(index):
            return json.dumps(next(tool for tool in self.calls[index]['tools'] if tool['function']['name'] == 'remember'))
        names = {}
        for of, expected in ((None, bare), (project, whole)):
            for folder in (True, False):
                self.new_agent(END, folder=folder, project_id=of)
                self.assertEqual(sent(-1), expected)
                names[of, folder] = self.offered(-1)
        self.assertEqual(names[project, True], names[None, True])  # the same tools, in the same order
        # By the project the run began in, wherever its session is now, in every stretch of it.
        context = str(uuid.uuid4())
        task = self.new_agent(remember('A.'), END, project_id=project, context_id=context)
        self.engine.update_session({'contextId': context, 'projectId': None})
        self.respond(task['id'], policy.ALLOW_ONCE)
        self.assertEqual(sent(-1), whole)
        self.new_agent(END, context_id=context)
        self.assertEqual(sent(-1), bare)

    def test_allowed_for_the_run_is_for_the_place_asked_about(self):
        project = self.project()
        task = self.new_agent(remember('A.', scope='project'), remember('B.', scope='project'), remember('C.', scope='everywhere'), END,
                              folder=False, project_id=project)
        task = self.respond(task['id'], policy.ALLOW_RUN)
        self.assertEqual(self.question(task)[1], ['For every folder', 'Note: C.'])
        self.assertEqual(self.everything(), {'A.': (None, project), 'B.': (None, project)})
        self.respond(task['id'], policy.REJECT_ONCE)
        for scope, lines in (('everywhere', ['For every folder', 'Note: D.']), ('folder', [f'For this folder: {self.work}', 'Note: D.'])):
            with self.subTest(yes_for=scope):
                task = self.new_agent(remember('D.', scope=scope), remember('E.', scope=scope), remember('F.', scope='project'), END,
                                      project_id=project)
                self.assertEqual(self.question(task)[1], lines)
                task = self.respond(task['id'], policy.ALLOW_RUN)
                self.assertEqual(self.question(task)[1], ['For the project Heron', 'Note: F.'])
                self.assertNotIn('F.', self.everything())
                self.respond(task['id'], policy.REJECT_ONCE)

    def test_a_full_project_is_refused_before_any_question(self):
        project = self.project()
        for number in range(MOST):
            self.note(f'{number}', project=project)
        task = self.new_agent(remember('More.', scope='project'), END, project_id=project)
        self.assertEqual((task['status']['state'], self.results(task['id'])), (
            rec.COMPLETED, ['There are 200 notes for this project already, the most there may be: forget one first.']))
        self.assertNotIn('More.', self.everything())

    def test_its_own_note_is_changed_and_forgotten_once_asked_and_one_moved_meanwhile_is_left(self):
        project = self.project()
        note = self.note('One.', project=project)
        task = self.new_agent(remember('Two.', id=note), forget(note), END, project_id=project)
        self.assertEqual(self.question(task)[:2], ('Allow the agent to change this note?', [
            'For the project Heron', f'Note #{note} now: One.', 'Its new words: Two.']))
        task = self.respond(task['id'], policy.ALLOW_ONCE)
        self.assertEqual(self.everything(), {'Two.': (None, project)})
        self.assertEqual(self.question(task)[1], ['For the project Heron', f'Note #{note}: Two.'])
        self.notes.correct(note, 'Two.', 'Two.', EVERYWHERE)  # by the person, as the question waits
        self.respond(task['id'], policy.ALLOW_ONCE)
        self.assertEqual(self.everything(), {'Two.': (None, None)})

    def test_another_project_s_note_is_answered_as_an_unknown_one(self):
        project, other = self.project(), self.project('Egret')
        made = self.of_each(project, other)
        unknown, before = 999, self.everything()
        for how, hidden in (({'project_id': project}, 'Of Egret.'), ({'project_id': other, 'folder': False}, 'Of Heron.'),
                            ({}, 'Of Heron.'), ({'folder': False}, 'Of Egret.')):
            with self.subTest(**how):
                note = made[hidden]
                task = self.new_agent(forget(note), forget(unknown), remember('X.', id=note), remember('X.', id=unknown),
                                      recall(hidden.split()[1].rstrip('.')), recall('nosuchword'), END, **how)
                self.assertEqual(task['status']['state'], rec.COMPLETED)
                found = self.results(task['id'])
                self.assertEqual(found[0], f'There is no note #{note} here.')
                for theirs, none in ((found[0], found[1]), (found[2], found[3])):
                    self.assertEqual(theirs.replace(f'#{note}', '#N').encode(), none.replace(f'#{unknown}', '#N').encode())
                self.assertEqual(found[4].encode(), found[5].encode())
                self.assertNotIn(hidden, json.dumps([self.sent_whole(each) for each in self.calls[-7:]]))
        self.assertEqual(self.everything(), before)

    def test_recall_says_which_are_the_project_s(self):
        project = self.project()
        self.of_each(project, self.project('Egret'))
        task = self.new_agent(recall('of'), END, project_id=project)
        found, = [self.ours(event)['structured']['notes'] for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT)]
        self.assertEqual({note['note']: note['scope'] for note in found},
                         {'Of the work.': 'folder', 'Of Heron.': 'project', 'Of all.': 'everywhere'})

    def test_a_session_moved_between_two_runs_and_while_one_works(self):
        project, other, context = self.project(), self.project('Egret'), str(uuid.uuid4())
        self.of_each(project, other)
        self.new_agent(END, folder=False, project_id=project, context_id=context)
        self.assertEqual(self.lines()[:2], ['For the project Heron:', 'Of Heron.'])
        self.engine.update_session({'contextId': context, 'projectId': other})
        self.new_agent(END, folder=False, context_id=context)
        self.assertEqual(self.lines()[:2], ['For the project Egret:', 'Of Egret.'])
        # Moved while a run works: that run is of the project it began in, also in what it saves.
        entered, go = threading.Event(), threading.Event()
        self.addCleanup(go.set)
        self.script += [gated(entered, go, *remember('Saved.')), answering(*END)]
        task = self.sent(send_params('Do it.', TARGET, context_id=context))
        self.assertTrue(entered.wait(15))
        self.engine.update_session({'contextId': context, 'projectId': None})
        go.set()
        task = self.reach(task['id'], *rec.WAITING, *rec.TERMINAL)
        self.assertEqual(self.question(task)[1], ['For the project Egret', 'Note: Saved.'])
        self.respond(task['id'], policy.ALLOW_ONCE)
        self.assertEqual(self.everything()['Saved.'], (None, other))
        self.assertEqual(self.lines()[:2], ['For the project Egret:', 'Of Egret.'])
        self.new_agent(END, folder=False, context_id=context)
        self.assertEqual(self.lines(), ['For every folder:', 'Of all.'])

    def test_an_archived_project_s_session_goes_on_with_its_notes(self):
        project, context = self.project(), str(uuid.uuid4())
        self.note('Of Heron.', project=project)
        self.new_agent(END, folder=False, project_id=project, context_id=context)
        self.engine.put_project({'id': project, 'archived': True})
        self.new_agent(END, folder=False, context_id=context)
        self.assertEqual(self.lines(), ['For the project Heron:', 'Of Heron.'])
        self.assertEqual(self.engine.get_project({'id': project})['counts']['notes'], 1)


class ChildTests(ProjectNotes, SubagentCase):
    def test_a_sub_agent_is_sent_them_and_finds_them_and_saves_none(self):
        project, other = self.project(), self.project('Egret')
        self.note('Of Heron.', project=project)
        self.note('Of Egret.', project=other)
        self.child('Look.', answering(piece(calls=[call('recall', query='of')]), done()), answering(piece('Looked.'), done()))
        self.script += [answering(piece(calls=[spawn('Look.', name='a')]), done()),
                        answering(piece(calls=[wait('a', seconds=30)]), done()), answering(*END)]
        task = self.sent(send_params('Do it.', TARGET, tools=['spawn_agent', 'wait_agent', 'remember', 'recall'], project_id=project))
        self.reach(task['id'], rec.COMPLETED)
        asked = self.asked['Look.']
        self.assertEqual(len(asked), 2)
        for request in asked:
            self.assertIn('For the project Heron:', request['messages'][0]['content'])
        offered = [tool['function']['name'] for tool in asked[0]['tools']]
        self.assertEqual([name in offered for name in ('recall', 'remember', 'forget')], [True, False, False])
        said = json.dumps([self.sent_whole(request) for request in asked])
        self.assertEqual(('Of Heron.' in said, 'Egret' in said), (True, False))


class RecipeTests(ProjectNotes, RecipeAgentCase):
    def test_a_recipe_s_run_in_the_project_is_sent_none_and_has_none_of_the_tools(self):
        project, context = self.project(), str(uuid.uuid4())
        self.note('Of Heron.', project=project)
        self.note('Of all.')
        self.run_recipe(for_agent(), [piece('Tidied.'), done()], context_id=context)
        self.engine.update_session({'contextId': context, 'projectId': project})
        task = self.run_recipe(for_agent(), [piece('Tidied.'), done()], context_id=context)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.engine.get_session({'contextId': context})['projectId'], project)
        with self.db._get_conn() as conn:
            self.assertEqual(conn.execute('SELECT kind, project_id FROM runs WHERE id=?', (task['id'],)).fetchone()[:], ('recipe', project))
        request = json.dumps(self.sent_whole(self.calls[-1]))
        for absent in ('Notes kept', 'Heron', 'Of all.', '"remember"', '"recall"', '"forget"'):
            self.assertNotIn(absent, request)
        self.assertEqual(self.kept(task['id']), [])
        self.assertFalse(self.engine.move_effects({'contextId': context, 'projectId': None})['remembers'])


class MarkedTests(ProjectNotes, test_mcp_agent_runs.Case):
    def test_how_many_notes_is_told_to_those_alone_who_may_list_them(self):
        project = self.project(description='Grey ones.')
        self.note('Of Heron.', project=project)

        def asked(kind, marked, method, params):
            self.marked = marked
            try:
                connection = Connection.open(self.path, hello('test', '0', kind))
            finally:
                self.marked = False
            try:
                return connection.call(method, params, 10)
            finally:
                connection.close()
        for kind in ('window', 'command'):
            for marked in (False, True):
                with self.subTest(kind=kind, marked=marked):
                    for named in ({'id': project}, {'name': 'Heron'}):
                        found = asked(kind, marked, 'projects/get', named)
                        listed, = [each for each in asked(kind, marked, 'projects/list', {})['projects'] if each['id'] == project]
                        for given in (found, listed):  # nor is it told what the person wrote of the project (WP-442)
                            self.assertEqual(given.get('description', 'absent'), 'absent' if marked else 'Grey ones.')
                        self.assertEqual({name: value for name, value in found.items() if name in listed}, listed)
                        counts = found['counts']
                        self.assertEqual(counts, {'sessions': 0, 'drafts': 0, 'collections': 0, 'rules': 0, **({} if marked else {'notes': 1, 'plans': 0, 'diagrams': 0})})
                    if marked:
                        with self.assertRaises(EngineError):
                            asked(kind, marked, 'notes/list', {})
                    else:
                        self.assertEqual(len(asked(kind, marked, 'notes/list', {})['notes']), 1)


class CallTests(ProjectNotes, NewAgentCase):
    notices = SkillCase.notices

    def test_the_deletion_of_a_project_with_notes_is_told_as_the_notes_change(self):
        project, bare = self.project(), self.project('Bare')
        self.note('Of Heron.', project=project)
        heard = self.notices()

        def told(project_id):
            fence = {'method': own.SETTINGS_CHANGED, 'params': {'keys': [f'test.fence.{uuid.uuid4()}']}}
            self.engine.delete_project({'id': project_id})
            self.engine._changed(fence['method'], fence['params'])
            until(lambda: fence in heard)
            found = heard[:heard.index(fence)]
            del heard[:heard.index(fence) + 1]
            return {'method': own.NOTES_CHANGED, 'params': {}} in found
        self.assertEqual((told(bare), told(project)), (False, True))

    def call(self, method, **params):
        made = getattr(self.engine, own.CALLS[method])(params)
        own.result(method, made)
        return made

    def listed(self, **params) -> list:
        return [note['words'] for note in self.call('notes/list', **params)['notes']]

    def test_the_person_s_calls_name_the_place(self):
        project, other = self.project(), self.project('Egret')
        self.engine.put_project({'id': other, 'archived': True})
        self.note('Of Egret.', project=other)
        note = self.call('notes/add', words='Of Heron.', projectId=project)['note']
        self.call('notes/add', words='Of all.')
        self.call('notes/add', words='Of the work.', folder=self.work)
        self.assertEqual((note['folder'], note['projectId']), (None, project))
        found = self.call('notes/list')
        self.assertEqual((found['everywhere'], found['folders'], found['projects']), (
            1, [{'folder': self.work, 'count': 1, 'granted': True}],
            [{'projectId': project, 'name': 'Heron', 'archived': False, 'count': 1},
             {'projectId': other, 'name': 'Egret', 'archived': True, 'count': 1}]))
        self.assertEqual([self.listed(everywhere=True), self.listed(projectId=project), self.listed(folder=self.work)],
                         [['Of all.'], ['Of Heron.'], ['Of the work.']])
        for params in ({'projectId': project, 'folder': self.work}, {'projectId': project, 'everywhere': True}):
            with self.subTest(params=params), self.assertRaises(InvalidParamsError):
                self.call('notes/list', **params)
        # New words leave a note where it is; a move takes it, and back.
        for fields, where in (({'words': 'New.'}, (None, project)), ({'folder': None}, (None, None)),
                              ({'projectId': project}, (None, project)), ({'folder': self.work}, (self.work, None)),
                              ({'projectId': project}, (None, project))):
            note = self.call('notes/change', id=note['id'], before=note['words'], **fields)['note']
            self.assertEqual((note['folder'], note['projectId']), where)
        before = self.everything()
        for method, params in (('notes/add', {'words': 'X.', 'projectId': other}), ('notes/add', {'words': 'X.', 'projectId': 'none'}),
                               ('notes/add', {'words': 'X.', 'projectId': project, 'folder': self.work}),
                               ('notes/change', {'id': note['id'], 'before': 'New.', 'projectId': other}),
                               ('notes/change', {'id': note['id'], 'before': 'New.', 'projectId': project, 'folder': None}),
                               ('notes/change', {'id': note['id'], 'before': 'New.', 'projectId': None}),
                               ('notes/forgetAll', {'projectId': project, 'everywhere': True})):
            with self.subTest(method=method, params=params), self.assertRaises(EngineError):
                self.call(method, **params)
        self.assertEqual(self.everything(), before)
        self.assertEqual(self.call('notes/forgetAll', everywhere=True), {'forgotten': 1})
        self.assertEqual(self.call('notes/forgetAll', projectId=project), {'forgotten': 1})
        self.assertEqual(sorted(self.everything()), ['Of Egret.', 'Of the work.'])

    def test_a_full_project_is_named(self):
        project = self.project(MARKUP)
        for number in range(MOST):
            self.note(f'{number}', project=project)
        with self.assertRaises(InvalidParamsError) as caught:
            self.call('notes/add', words='More.', projectId=project)
        self.assertIn(f'There are 200 notes for the project {MARKUP} already, the most there may be. Forget one first.', str(caught.exception))
        self.call('notes/add', words='More.')

    def test_the_engine_s_deletion_takes_them_and_no_other(self):
        project, other = self.project(), self.project('Egret')
        for words, folder, of in (('Of all.', None, None), ('Of the work.', self.work, None), ('Of Heron.', None, project),
                                  ('Of Egret.', None, other)):
            self.note(words, folder, project=of)
        self.assertEqual(self.engine.get_project({'id': project})['counts']['notes'], 1)
        context = str(uuid.uuid4())
        self.new_agent(END, folder=False, project_id=project, context_id=context)
        self.assertTrue(self.engine.delete_project({'id': project})['deleted'])
        self.assertEqual(self.everything(), {'Of all.': (None, None), 'Of the work.': (self.work, None), 'Of Egret.': (None, other)})
        self.assertEqual(self.call('notes/list')['everywhere'], 1)
        self.new_agent(END, folder=False, context_id=context)
        self.assertNotIn('Of Heron.', self.system(-1))
        again = self.project()
        self.new_agent(END, folder=False, project_id=again)
        self.assertNotIn('Of Heron.', self.system(-1))
        self.assertEqual(self.listed(projectId=again), [])

    def test_a_move_says_how_many_and_whether_it_is_sent_them(self):
        project, context = self.project(), str(uuid.uuid4())
        self.note('Of Heron.', project=project)
        self.note('Of all.')
        self.new_agent(END, context_id=context)

        def effects():
            found = self.engine.move_effects({'contextId': context, 'projectId': project})
            return found['from'], found['to']['notes'], found['remembers']
        self.assertEqual(effects(), (None, 1, True))
        self.engine.set_setting({'key': MEMORY, 'value': False})
        self.assertEqual(effects(), (None, 1, False))
        self.engine.set_setting({'key': MEMORY, 'value': True})
        # The newest run of a recipe's session is a recipe's, which is sent no notes.
        with self.db._get_conn() as conn:
            conn.execute("UPDATE runs SET kind='recipe' WHERE session_id=?", (context,))
            conn.commit()
        self.assertEqual(effects(), (None, 1, False))


class OutsideTests(ProjectNotes, test_mcp_agent_runs.Case):
    def test_an_outside_client_and_its_agent_see_no_project_s_note(self):
        self.allow(self.agent())
        client = self.client()

        def seen():
            before = len(self.calls)
            self.script += [answers('Done.')]
            self.assertFalse(self.run_it(client)['isError'])
            run = self.agents_runs()[0]
            self.assertEqual(self.kept(run['id']), [])
            return [self.sent_whole(request) for request in self.calls[before:]], self.names(client)
        found = seen()
        self.note('Of Heron.', project=self.project())
        self.assertEqual(seen(), found)
        self.assertNotIn('Heron', json.dumps(found[0]))


class WordsTests(unittest.TestCase):
    def test_a_folder_a_project_and_everywhere_read_apart(self):
        self.assertEqual(note_lines({'note': {'folder': None, 'project': MARKUP, 'words': 'A.'}})[0], f'For the project {MARKUP}')
        self.assertEqual(note_lines({'note': {'folder': None, 'words': 'A.'}})[0], 'For every folder')


if __name__ == '__main__':
    unittest.main()
