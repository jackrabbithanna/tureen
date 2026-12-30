"""A project's collections in the window (step 23, WP-437), over a real engine, the hosts' answers scripted: the list of sources of a
chat in the project, with its two headings, what cannot be chosen said in each row, and followed as the project, its collections and
the chat's own project change; Use in Chat on the project's page; which projects a collection is in, on the Knowledge page; and the
question of a move, asked only of an agent that may search. Needs a display."""
from gettext import gettext as _
import time
import unittest

from gi.repository import Gdk, Gtk

from src.knowledge import new_config
from src.widgets.knowledge_view import projects_words
from test_chat_view import find
from test_collections import collection
from test_project_giving import GivingCase
from test_session_projects import MARKUP, WAIT
from test_tureen_tools import add_collection
from test_ui import pump_until

OURS, OTHERS = 'Project Collections', 'Other Collections'


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class ProjectCollectionTests(GivingCase):
    """`ready` and `second` can be searched, `empty` holds nothing, and of `part` nothing is indexed, by other embedding settings."""

    def setUp(self):
        super().setUp()
        self.ready, self.second = (add_collection(self.storage, name) for name in (MARKUP, 'Second'))
        self.empty = collection(self.storage.db, 'Empty', self.storage.db.knowledge.embedding_configs()[0])['id']
        document, other = self.storage.db.knowledge.collection_documents(self.ready)[0]['id'], new_config('other', 'f' * 64)
        self.storage.db.knowledge.add_embedding_config(other)
        self.part = 'part'
        self.storage.db.knowledge.create_knowledge_collection({
            'id': self.part, 'name': 'Part', 'config_id': other['id'], 'host': 'http://embed:11434', 'model': 'other',
            'chunk_size': 1600, 'overlap': 200, 'created_at': time.time(), 'updated_at': time.time()}, [document])

    def picker(self, tab):
        tab.knowledge_control.open_picker()
        dialog = tab.knowledge_control.dialog
        pump_until(lambda: dialog.get_mapped() and len(dialog.collection_checks) == 4, timeout=WAIT)
        return dialog

    @staticmethod
    def groups(dialog):
        """The ids under each heading, in order; under None where there is no heading."""
        at, found, child = None, {}, dialog.collection_box.get_first_child()
        checks = {check: id for id, (check, _collection) in dialog.collection_checks.items()}
        while child is not None:
            if child in checks:
                found.setdefault(at, []).append(checks[child])
            elif 'heading' in child.get_css_classes():
                at = child.get_text()
            child = child.get_next_sibling()
        return found

    def row(self, dialog, id):
        """A collection's words, plain, whether it can be chosen, and whether it is."""
        check = dialog.collection_checks[id][0]
        self.assertFalse(check.get_child().get_use_markup())
        return check.get_child().get_text().split('\n'), check.get_sensitive(), check.get_active()

    def test_the_sources_of_a_chat_have_two_headings_say_what_cannot_be_chosen_and_follow(self):
        heron, garden = self.put('Heron', collectionIds=[self.ready, self.empty]), self.put('Garden')
        window, plain = self.opens()
        self.assertEqual(set(self.groups(self.picker(plain))), {None})
        plain.knowledge_control.dialog.force_close()
        tab = self.new(window, 'chat', heron)
        self.assertFalse(tab.knowledge_control.options['enabled'] or tab.knowledge_control.options['collection_ids'])
        dialog = self.picker(tab)
        self.assertEqual({at: set(ids) for at, ids in self.groups(dialog).items()},
                         {OURS: {self.ready, self.empty}, OTHERS: {self.second, self.part}})
        self.assertEqual(self.row(dialog, self.ready), ([f'{MARKUP} · 1/1 documents ready'], True, False))
        empty, part = (_('Empty. A chat can search it once documents are added.'),
                       _('Not fully indexed. A chat can search it once every document is ready.'))
        misfit = _('Uses different embedding settings. Clear the current selection to choose this collection.')
        self.assertEqual(self.row(dialog, self.empty), (['Empty · 0/0 documents ready', empty], True, False))
        self.assertEqual(self.row(dialog, self.part), (['Part · 0/1 documents ready', part], True, False))
        dialog.collection_checks[self.ready][0].set_active(True)
        self.assertEqual(self.row(dialog, self.part), (['Part · 0/1 documents ready', part, misfit], False, False))
        # The project's collections change: what is on stays on, and what does not fit says so as before.
        self.engine.put_project({'id': heron, 'collectionIds': [self.part]})
        pump_until(lambda: self.groups(dialog).get(OURS) == [self.part], timeout=WAIT)
        self.assertEqual(self.row(dialog, self.part), (['Part · 0/1 documents ready', part, misfit], False, False))
        self.assertTrue(self.row(dialog, self.ready)[2])
        dialog.collection_checks[self.ready][0].set_active(False)
        self.assertEqual(self.row(dialog, self.part)[1:], (True, False))
        # The chat is moved to a project that has none, and one is renamed.
        dialog.collection_checks[self.second][0].set_active(True)
        self.move(window, tab, garden)
        pump_until(lambda: set(self.groups(dialog)) == {None}, timeout=WAIT)
        self.engine.update_collection({'id': self.second, 'name': 'Two\nlines'})
        pump_until(lambda: self.row(dialog, self.second)[0][0].startswith('Two⟨U+000A⟩lines'), timeout=WAIT)
        self.assertTrue(self.row(dialog, self.second)[2])
        self.engine.delete_collection({'id': self.second})
        pump_until(lambda: self.second not in dialog.collection_checks, timeout=WAIT)
        dialog.force_close()
        self.assertFalse(tab.knowledge_control.options['enabled'])

    def test_one_in_two_projects_is_under_each_s_heading_and_a_comparison_has_the_two(self):
        projects = [self.put(name, collectionIds=ids) for name, ids in (('Heron', [self.ready, self.empty]), ('Garden', [self.ready]))]
        window, _tab = self.opens()
        for project, ours in zip(projects, ({self.ready, self.empty}, {self.ready})):
            dialog = self.picker(self.new(window, 'chat', project))
            self.assertEqual({at: set(ids) for at, ids in self.groups(dialog).items()},
                             {OURS: ours, OTHERS: {self.ready, self.second, self.empty, self.part} - ours})
            dialog.force_close()
        window.new_in_project('comparison', projects[1])
        dialog = self.picker(self.taken_tab(window, 'comparison'))
        self.assertEqual({at: len(ids) for at, ids in self.groups(dialog).items()}, {OURS: 1, OTHERS: 3})
        dialog.force_close()

    def test_a_recipe_s_tab_searches_only_where_its_recipe_does(self):
        window, _tab = self.opens()
        for more, searches in (({'tools': ['search_collection']}, None), ({}, None), ({'tools': ['list_models']}, False)):
            document = {'format': 1, 'name': f'Sum {len(self.agents)}', 'prompt': 'Sum it up.', **more}
            window.recipes.run(self.engine.put_recipe({'document': document})['recipe']['id'], None)
            with self.subTest(**more):
                self.assertIs(self.taken(window, 'agent').searches_collections(), searches)

    def test_use_in_chat_begins_a_chat_of_the_project_with_that_collection_alone(self):
        project = self.put('Heron', collectionIds=[self.ready, self.empty, self.part], defaults={
            'models': {'chat': self.model()}, 'instructions': 'Name each source.'})
        window, _tab = self.opens()
        window.open_project(project)
        part = window.projects_view.page.knowledge  # its rows are looked up again each time
        pump_until(lambda: set(part.rows) == {self.ready, self.empty, self.part}, timeout=WAIT)

        def uses(id):
            return [each for each in find(part.rows[id], Gtk.Button) if each.get_label() == _('Use in Chat')]
        self.assertEqual([len(uses(id)) for id in (self.ready, self.empty, self.part)], [1, 0, 0])
        self.assertEqual([part.rows[id].get_subtitle() for id in (self.ready, self.empty, self.part)], [
            '', _('Empty. A chat can search it once documents are added.'),
            _('Not fully indexed. A chat can search it once every document is ready.')])
        self.click(uses(self.ready)[0])
        tab = self.settles(self.taken_tab(window, 'chat'))
        self.assertEqual(tab.project.project_id, project)
        options = tab.knowledge_control.options
        self.assertEqual((options['enabled'], options['collection_ids'], options['selection']), (True, [self.ready], {}))
        self.assertTrue(tab.knowledge_control.toggle.get_active())
        # What the project gives is taken all the same, with no question.
        self.assertEqual((self.chosen(tab), tab.options_panel.system_prompt_entry.get_text(), tab.draft.chosen),
                         ('zeta', 'Name each source.', False))
        self.assertIsNone(tab.project.giving.question)
        pump_until(lambda: (self.engine.get_draft({'id': tab.draft.id}) or {}).get('projectId') == project, timeout=WAIT)
        self.assertEqual(self.engine.get_draft({'id': tab.draft.id})['settings']['knowledge']['collection_ids'], [self.ready])
        self.engine.put_project({'id': project, 'archived': True})
        window.open_project(project)  # the page follows while it is in view
        pump_until(lambda: self.ready in part.rows and not uses(self.ready), timeout=WAIT)

    def test_the_knowledge_page_names_the_projects_a_collection_is_in(self):
        projects = [self.put(name, collectionIds=[self.ready]) for name in ('Garden', MARKUP)]
        window, _tab = self.opens()
        window.section_stack.set_visible_child_name('knowledge')
        view = window.knowledge_view

        def says(words):
            def found():
                row = view._document_rows.get(self.ready)
                return row is not None and row.get_subtitle() == '\n'.join(filter(None, ('1/1 documents ready', words)))
            pump_until(found, timeout=WAIT)
            self.assertFalse(view._document_rows[self.ready].get_use_markup())
        says(f'In {MARKUP} and Garden')
        self.assertEqual(view._document_rows[self.second].get_subtitle(), '1/1 documents ready')
        view.open_collection(self.ready)
        pump_until(lambda: f'In {MARKUP} and Garden' in [each.get_text() for each in find(view.detail, Gtk.Label)], timeout=WAIT)
        self.engine.put_project({'id': projects[0], 'archived': True})
        pump_until(lambda: f'In {MARKUP} and Garden (archived)' in [each.get_text() for each in find(view.detail, Gtk.Label)],
                   timeout=WAIT)
        view.open_collection(None)
        says(f'In {MARKUP} and Garden (archived)')
        self.engine.update_collection({'id': self.ready, 'name': 'Renamed'})
        pump_until(lambda: view._document_rows[self.ready].get_title() == 'Renamed', timeout=WAIT)
        for project in projects:
            self.engine.put_project({'id': project, 'collectionIds': []})
        says('')

    def test_an_agent_that_may_not_search_is_moved_with_no_question(self):
        heron = self.put('Heron', collectionIds=[self.ready])
        window, _tab = self.opens()
        tab = self.settles(self.opened(window.new_agent_tab()))
        self.write(tab, 'My task.')
        self.assertTrue(tab.searches_collections())
        self.show_panel(tab, 'tools')
        tab.switches.switches['search_collection'].set_active(False)
        self.assertFalse(tab.searches_collections())
        self.move(window, tab, heron)
        self.says(tab, 'Heron')
        self.assertEqual(window.moves.dialogs, [])


class WordsTests(unittest.TestCase):
    def test_past_three_projects_their_number_is_said(self):
        def words(*names, archived=()):
            return projects_words('c', [{'id': name, 'name': name, 'archivedAt': 1 if name in archived else None,
                                         'collectionIds': ['c']} for name in names] + [
                {'id': 'x', 'name': 'Other', 'archivedAt': None, 'collectionIds': ['d']}])
        self.assertEqual([words(), words('A'), words('A', 'B'), words('A', 'B', 'C', archived=('C',)), words('A', 'B', 'C', 'D'),
                          words(*'ABCDE')],
                         ['', 'In A', 'In A and B', 'In A, B and C (archived)', 'In A, B, C and 1 more', 'In A, B, C and 2 more'])


if __name__ == '__main__':
    unittest.main()
