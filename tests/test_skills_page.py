"""The Skills panel of the agent tab's side pane, the view of one skill, and `/NAME` completed as it is typed in the task (step
13, WP-304; in the side pane since WP-420). A real window over a real engine, the host's chat scripted; every skill is under a
temporary home folder or a temporary project of the test's own. Needs a display."""
from gettext import gettext as _
import json
import os
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from gi.repository import Gdk, Gtk

from skill_kit import built_in, write_skill
from src.engine import records as rec
from src.widgets import skills_page
from src.widgets.skill_view import SkillDialog
from src.window_state import PANE_LEAST
from test_agent_view import WAIT, AgentCase, strings
from test_chat_view import answer, script
from test_ui import pump_until

NONE = Gdk.ModifierType(0)
OFF, CHOOSE, ALWAYS = range(3)
# What stands over the skills Tureen loads for a run (`agent.skill_tools`).
LOADED = 'These skills were loaded for you'


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class SkillsCase(AgentCase):

    def setUp(self):
        super().setUp()
        temp = tempfile.TemporaryDirectory(prefix='tureen-skills-page-')
        self.addCleanup(temp.cleanup)
        root = os.path.realpath(temp.name)
        self.home, self.work, self.other = (os.path.join(root, name) for name in ('person', 'work', 'other'))
        for folder in (self.home, self.work, self.other):
            os.mkdir(folder)
        self.storage.db.skills.environ = {'HOME': self.home}
        self.storage.db.folders.environ = {'HOME': self.home}
        self.agents_place = os.path.join(self.home, '.agents', 'skills')
        self.claude = os.path.join(self.home, '.claude', 'skills')

    # Helpers.

    def skill(self, parent, name, description=None, body='Do it.\n', **header):
        return write_skill(parent, name, {'name': name, 'description': description or f'What {name} does.', **header},
                           body)

    def switched(self, place, *names, on=True):
        for name in names:
            self.runtime.engine.update_skill({'place': place, 'name': name, 'on': on})

    def granted(self, skills='ask'):
        """The folder `work` granted, its project's skills by the switch given."""
        self.folder_id = str(self.storage.db.folders.add(self.work, trust='ask')['id'])
        self.says(skills)

    def says(self, skills):
        self.runtime.engine.update_folder({'id': self.folder_id, 'skills': skills})

    def tab(self, window=None):
        window = window or self.window()[0]
        tab = self.opened(window.new_agent_tab())
        pump_until(lambda: tab.folders.loaded and self.context.services.idle, timeout=WAIT)
        return tab

    def listed(self, tab):
        """The page once it has read what there is and draws it."""
        self.show_panel(tab, 'skills')
        page = tab.skills_page
        pump_until(lambda: page.found is not None and not page.reading, timeout=WAIT)
        return page

    def in_work(self, tab):
        choice = tab.folders.working_choice
        pump_until(lambda: len(strings(choice)) == 2, timeout=WAIT)
        choice.set_selected(1)
        pump_until(lambda: tab.works_in_folders() and tab.folder_chosen(), timeout=WAIT)

    @staticmethod
    def drawn(page):
        """The groups: (heading, the lines under it, each row's title and subtitle and whether it can be used)."""
        found = []
        for group, listed in page._drawn:
            heading, *lines = [child.get_text() for child in group if isinstance(child, Gtk.Label)]
            found.append((heading, lines, [(row.get_title(), row.get_subtitle(), row.get_sensitive()) for row in listed]))
        return found

    @staticmethod
    def row(page, name):
        return next(row for row in page.rows.values() if row.name == name and row.choice is not None)

    def choose(self, page, name, choice):
        self.row(page, name).choice.set_selected(choice)

    def ran(self, tab, task, reply='Done.'):
        """A run of `task` ended; the messages of its first request."""
        self.chat.reset_mock()
        before = tab._newest()
        self.begin(tab, task, answer(reply))
        pump_until(lambda: tab._newest() is not None and tab._newest() is not before, timeout=WAIT)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        call = self.chat.call_args_list[0]
        return json.dumps(call.kwargs.get('messages') or call.args, ensure_ascii=False, default=str)

    def record(self, tab):
        return self.storage.db.runs.get_run(self.newest(tab))['request']

    def request(self, tab):
        session = self.runtime.engine.get_session({'contextId': tab.strategy.chat_id})
        return (session['settings'] or {}).get('request') or {}

    def listed_recipe(self, window, recipe_id):
        """The recipe's row of the sidebar, once it is there."""
        pump_until(lambda: recipe_id in window.recipes.items
                   and window.recipes.section.get_sidebar() is not None, timeout=WAIT)
        return window.recipes.items[recipe_id]

    def no_files(self, tab):
        tab.switches.files_switch.set_active(False)
        pump_until(lambda: tab.folder_chosen(), timeout=WAIT)


class PageTests(SkillsCase):
    def test_the_skills_a_run_would_be_offered_in_groups_with_those_hidden_and_not_here(self):
        library = self.storage.db.skills.library
        self.skill(library, 'poems', 'Writes <b>verse</b> & rhyme.')
        self.skill(self.agents_place, 'sums')
        self.skill(self.agents_place, 'asleep')
        self.skill(self.agents_place, 'tureen-mine')
        self.skill(self.claude, 'sums')
        self.skill(self.claude, 'lint')
        self.switched('library', 'poems')
        self.switched('agents', 'sums')
        self.switched('claude', 'sums', 'lint')
        self.skill(os.path.join(self.work, '.agents', 'skills'), 'lint', 'The project’s own.')
        self.granted('yes')
        with built_in():
            tab = self.tab()
            tab._skill_choice = {'choices': {'gone': 'always', 'asleep': 'off'}}
            tab._show_tools()
            page = self.listed(tab)
            hidden = _('Hidden by the skill of the same name under “{0}”.')
            absent = _('Not installed, or switched off in the library')
            outside = [(_('Tureen’s library'), [], [('poems', 'Writes <b>verse</b> & rhyme.', True)]),
                       ('~/.agents/skills', [], [('sums', 'What sums does.', True)])]
            missing = (_('Chosen and Not Here'), [], [('gone', absent, True), ('asleep', absent, True)])
            found = self.drawn(page)
            self.assertEqual(found[:2] + found[-1:], [*outside, missing])
            self.assertEqual(found[2], ('~/.claude/skills', [], [('lint', 'What lint does.', True),
                                                                ('sums', hidden.format('~/.agents/skills'), False)]))
            self.assertEqual((found[3][0], [name for name, _words, _on in found[3][2]]),
                             (_('Built in'), ['tureen-diagrams', 'tureen-skill-author', 'tureen-sub-agents', 'tureen-tools']))
            self.assertEqual(strings(self.row(page, 'poems').choice),
                             [_('Off'), _('Model Chooses'), _('Always Loaded')])
            self.assertEqual([self.row(page, name).choice.get_selected() for name in ('poems', 'gone', 'asleep')],
                             [CHOOSE, ALWAYS, OFF])
            self.assertTrue(Gtk.test_accessible_has_property(self.row(page, 'poems').choice,
                                                             Gtk.AccessibleProperty.LABEL))
            # The working folder chosen: its project's first, and the other of its name hidden by it.
            self.in_work(tab)
            pump_until(lambda: self.drawn(page)[0][0] == _('The project'), timeout=WAIT)
            found = self.drawn(page)
            self.assertEqual(found[0], (_('The project'), [], [('lint', 'The project’s own.', True)]))
            self.assertEqual(found[1:3], outside)
            self.assertEqual(found[3][2][0], ('lint', hidden.format(_('The project')), False))
            # And none of it where the folder is taken away.
            tab.folders.working_choice.set_selected(0)
            pump_until(lambda: self.drawn(page)[0][0] == _('Tureen’s library'), timeout=WAIT)

    def test_the_last_row_opens_the_skill_manager_by_the_window_s_action(self):
        window = self.window()[0]
        page = self.listed(self.tab(window))
        self.assertEqual((page.manager_row.get_title(), page.manager_row.get_action_name()),
                         (_('Skill Manager'), 'win.skill_manager'))
        self.assertIs(page.manager_row.get_parent().get_parent().get_last_child(), page.manager_row.get_parent())
        page.manager_row.emit('activate')  # Enter, or a click
        pump_until(lambda: window.skill_manager is not None and window.skill_manager.found is not None, timeout=WAIT)
        window.skill_manager.close()
        pump_until(lambda: window.skill_manager is None, timeout=WAIT)

    def test_the_project_s_group_goes_by_its_folder_s_switch(self):
        self.skill(os.path.join(self.work, '.agents', 'skills'), 'lint')
        self.skill(os.path.join(self.work, '.claude', 'skills'), 'lint')
        self.granted('ask')
        tab = self.tab()
        self.in_work(tab)
        page = self.listed(tab)
        row = [('lint', 'What lint does.', True)]
        left = _('Hidden by a skill of the same name nearer the working folder: {0}.').format('lint')
        asks = _('The next run in this folder asks whether to read these.')
        self.assertEqual(self.drawn(page), [(_('The project'), [asks, left], row)])
        self.says('no')
        unread = _('This folder’s skills are not read. Preferences has the folder’s switch.')
        pump_until(lambda: self.drawn(page) == [(_('The project'), [unread], [])], timeout=WAIT)
        self.says('yes')
        pump_until(lambda: self.drawn(page) == [(_('The project'), [left], row)], timeout=WAIT)

    def test_the_field_finds_by_name_and_by_description_and_a_long_list_is_cut(self):
        for number in range(9):
            self.skill(self.agents_place, f'skill-{number}', f'About the {"Moon" if number % 2 else "sun"}.')
        self.switched('agents', *(f'skill-{number}' for number in range(9)))
        with patch.object(skills_page, 'MOST', 5):
            tab = self.tab()
            page = self.listed(tab)
            self.assertEqual(len(page.rows), 5)
            self.assertEqual((page.more.get_visible(), page.more.get_text()),
                             (True, _('{0} more. Find one by its name.').format(4)))
            shown = lambda: [row.name for row in page.rows.values()]  # noqa: E731
            page.search.set_text('SKILL-8')
            pump_until(lambda: shown() == ['skill-8'] and not page.more.get_visible(), timeout=WAIT)
            page.search.set_text('moon')
            pump_until(lambda: shown() == ['skill-1', 'skill-3', 'skill-5', 'skill-7'], timeout=WAIT)
            page.search.set_text('no such')
            pump_until(lambda: page.nothing.get_visible(), timeout=WAIT)
            self.assertEqual((page.nothing.get_text(), page._drawn), (_('No skill holds these words.'), []))
            page.search.set_text('')
            pump_until(lambda: len(page.rows) == 5 and not page.nothing.get_visible(), timeout=WAIT)

    def test_a_switch_in_the_library_is_seen_and_a_refused_read_is_said_and_tried_again(self):
        self.skill(self.agents_place, 'sums')
        tab = self.tab()
        page, engine = tab.skills_page, tab.engine
        with patch.object(page, 'engine', Mock(list_skills=Mock(side_effect=OSError('not now')))):
            self.show_panel(tab, 'skills')
            pump_until(lambda: page.failed.get_visible(), timeout=WAIT)
        self.assertEqual(page.failed_words.get_text(), 'not now')
        self.assertFalse(page.loading.get_visible())
        self.click(page.try_again)
        pump_until(lambda: page.found is not None and not page.failed.get_visible(), timeout=WAIT)
        self.assertEqual((page.nothing.get_visible(), page.nothing.get_text()), (True, _('No skill is switched on.')))
        self.switched('agents', 'sums')
        pump_until(lambda: [row.name for row in page.rows.values()] == ['sums'], timeout=WAIT)
        row = self.row(page, 'sums')
        # Shown again, it is read again, but not within a second; what did not change is not drawn again.
        asked = Mock(side_effect=engine.list_skills)
        with patch.object(page, 'engine', Mock(list_skills=asked)):
            self.show_panel(tab, 'plan')
            page.read_at = time.monotonic()
            self.show_panel(tab, 'skills')
            self.assertEqual(asked.call_count, 0)
            self.show_panel(tab, 'plan')
            page.read_at -= 2 * skills_page.SECONDS
            self.show_panel(tab, 'skills')
            pump_until(lambda: asked.call_count == 1 and not page.reading, timeout=WAIT)
        self.assertIs(self.row(page, 'sums'), row)

    def test_the_skills_are_the_fifth_panel_used_with_the_lower_half_folded_and_not_while_the_tab_is_read(self):
        self.skill(self.agents_place, 'sums', description='Adds up ' + 'a great many figures ' * 20)
        self.switched('agents', 'sums')
        tab = self.tab()
        tab.fold()
        self.click(tab.side.buttons['skills'])
        page = tab.skills_page
        pump_until(lambda: page.get_mapped() and page.found is not None and not page.reading and page.rows, timeout=WAIT)
        self.assertEqual((tab.folded, list(tab.side.buttons)[:5]), (True, ['plan', 'changes', 'memory', 'tools', 'skills']))
        self.assertEqual((tab.side.buttons['skills'].get_tooltip_text(), tab.side.counts['skills'].get_visible()),
                         (_('Skills'), False))
        self.assertNotIn('skills', tab.page_scrollers)
        self.choose(page, 'sums', OFF)
        self.assertEqual(tab._skill_choice, {'choices': {'sums': 'off'}})
        # As narrow as the pane may be, with a long description and the longest choice.
        self.choose(page, 'sums', ALWAYS)
        self.assertLessEqual(tab.side.pane.measure(Gtk.Orientation.HORIZONTAL, -1).minimum, PANE_LEAST)
        self.assertTrue(page.switch.is_sensitive())
        for loading in (True, False):
            tab.loading = loading
            tab._changed()
            self.assertEqual((page.switch.is_sensitive(), page.search.is_sensitive()), (not loading, not loading))

    def test_the_last_asked_is_what_is_drawn_and_nothing_once_the_tab_is_closed(self):
        self.skill(os.path.join(self.work, '.agents', 'skills'), 'lint')
        self.granted('yes')
        tab = self.tab()
        page, calls = tab.skills_page, []
        with patch.object(page, 'call', lambda work, then: calls.append((work, then))):
            page.read()
            page.set_folder(self.work)
            page.read()
            self.assertEqual(len(calls), 1)  # one at a time
            calls[0][1](calls[0][0](), None)
            self.assertEqual((len(calls), page.found), (2, None))
            calls[1][1](calls[1][0](), None)
            self.assertEqual([row.name for row in page.rows.values()], ['lint'])
            page.read()
            found = page.found
            page.close()
            calls[2][1]({'skills': [], 'unread': [], 'places': []}, None)
            self.assertIs(page.found, found)

    def test_a_recipe_s_tab_has_no_such_page_and_completes_nothing(self):
        recipe = self.runtime.engine.put_recipe({'document': {'format': 1, 'name': 'Sum', 'prompt': 'Sum it.'}})['recipe']
        window, _first = self.window()
        item = self.listed_recipe(window, recipe['id'])
        window._open_history_item(item)
        pump_until(lambda: any(getattr(tab, 'recipe', None) for tab in window.tabs()), timeout=WAIT)
        tab = next(tab for tab in window.tabs() if getattr(tab, 'recipe', None))
        self.agents.append(tab)
        self.assertNotIn('skills', tab.side.buttons)
        self.assertIsNone(tab.completion)
        self.assertIsNone(tab.chat_input.entry.keys_first)


class ChoiceTests(SkillsCase):
    def setUp(self):
        super().setUp()
        for name in ('sums', 'poems', 'lint'):
            self.skill(self.agents_place, name, body=f'The words of {name}.\n')
        self.switched('agents', 'sums', 'poems', 'lint')

    def test_what_is_chosen_is_the_member_and_the_next_run_goes_by_it(self):
        tab = self.tab()
        self.no_files(tab)
        page = self.listed(tab)
        self.assertIsNone(tab._skill_choice)
        self.choose(page, 'sums', OFF)
        self.assertEqual(tab._skill_choice, {'choices': {'sums': 'off'}})
        self.choose(page, 'poems', ALWAYS)
        self.assertEqual(tab.read_draft()['settings']['skills'], {'choices': {'sums': 'off', 'poems': 'always'}})
        # A new session is made with it: the one is not in the block, the other loaded before the first request.
        said = self.ran(tab, 'Begin.')
        self.assertIn('- lint: What lint does.', said)
        self.assertNotIn('- sums:', said)
        self.assertIn(LOADED, said)
        self.assertIn('The words of poems.', said)
        self.assertEqual(self.record(tab)['skills'], {'choices': {'sums': 'off', 'poems': 'always'}})
        # Model Chooses is no entry, and the session keeps what is left.
        self.show_panel(tab, 'skills')
        self.choose(page, 'sums', CHOOSE)
        self.choose(page, 'poems', CHOOSE)
        self.assertIsNone(tab._skill_choice)
        pump_until(lambda: 'skills' not in self.request(tab), timeout=WAIT)
        said = self.ran(tab, 'Go on.')
        self.assertIn('- sums: What sums does.', said)
        # The switch off: the rows shown and not to be used, and a run with no list; the choices are kept.
        self.show_panel(tab, 'skills')
        self.choose(page, 'lint', OFF)
        page.switch.set_active(False)
        self.assertEqual(tab._skill_choice, {'on': False, 'choices': {'lint': 'off'}})
        self.assertFalse(page.groups.get_sensitive())
        self.assertEqual(len(page.rows), 3)
        pump_until(lambda: self.request(tab).get('skills') == tab._skill_choice, timeout=WAIT)
        said = self.ran(tab, 'And on.')
        self.assertNotIn('What sums does.', said)
        self.show_panel(tab, 'skills')
        page.switch.set_active(True)
        self.assertEqual(tab._skill_choice, {'choices': {'lint': 'off'}})
        self.assertTrue(page.groups.get_sensitive())

    def test_a_run_sent_before_the_session_s_write_is_made_goes_by_the_page(self):
        tab = self.tab()
        self.no_files(tab)
        page = self.listed(tab)
        self.choose(page, 'sums', OFF)
        self.ran(tab, 'Begin.')
        with patch.object(tab.guards, 'change_parts'):  # the write never made
            self.show_panel(tab, 'skills')
            self.choose(page, 'sums', CHOOSE)
            self.assertIn('- sums: What sums does.', self.ran(tab, 'Go on.'))
        self.assertEqual(self.request(tab)['skills'], {'choices': {'sums': 'off'}})

    def test_a_session_opened_again_shows_what_it_keeps(self):
        window, _first = self.window()
        tab = self.tab(window)
        self.no_files(tab)
        self.choose(self.listed(tab), 'sums', ALWAYS)
        self.ran(tab, 'Begin.')
        session = tab.strategy.chat_id
        self.close_agent(tab)
        page = self.listed(self.reopen(window, session))
        pump_until(lambda: page.value == {'choices': {'sums': 'always'}}, timeout=WAIT)
        self.assertEqual([self.row(page, name).choice.get_selected() for name in ('sums', 'poems')], [ALWAYS, CHOOSE])
        self.assertTrue(page.switch.get_active())

    def test_a_saved_agent_keeps_its_skills_and_a_change_marks_it(self):
        engine = self.runtime.engine
        engine.set_role({'name': 'orchestrator', 'hostId': self.storage.get_all_hosts()[0]['id'], 'model': 'test'})
        stored = engine.put_agent({'document': {'format': 1, 'name': 'Skilled', 'skills': {
            'on': True, 'choices': {'sums': 'always', 'absent': 'off'}}}})['agent']
        window, _first = self.window()
        tab = self.opened(window.new_agent_tab(stored['id']))
        pump_until(lambda: tab._agent is not None and not tab._agents_reading and tab._agent_now is not None,
                   timeout=WAIT)
        page = self.listed(tab)
        self.assertEqual([self.row(page, name).choice.get_selected() for name in ('sums', 'poems', 'absent')],
                         [ALWAYS, CHOOSE, OFF])
        pump_until(lambda: not tab.picker.input.pending_model_selection and not tab.tools_unread()
                   and not tab.agent_mark.get_visible(), timeout=WAIT)
        # A name not here is taken back, and marks the agent; chosen again, it is as the agent has it.
        self.choose(page, 'absent', CHOOSE)
        pump_until(lambda: tab.agent_mark.get_visible(), timeout=WAIT)
        self.assertEqual(tab._skill_choice, {'choices': {'sums': 'always'}})
        self.choose(page, 'absent', OFF)
        pump_until(lambda: not tab.agent_mark.get_visible(), timeout=WAIT)
        self.choose(page, 'absent', CHOOSE)
        self.choose(page, 'poems', OFF)
        self.click(tab.save_changes_button)
        kept = {'choices': {'sums': 'always', 'poems': 'off'}}
        pump_until(lambda: engine.get_agent({'id': stored['id']})['document']['skills'] == kept
                   and not tab.agent_mark.get_visible(), timeout=WAIT)
        # The built-in agent chosen: nothing chosen of any.
        pump_until(lambda: tab.agent_choice.get_sensitive() and not tab._agents_reading, timeout=WAIT)
        tab.agent_choice.set_selected(0)
        pump_until(lambda: tab._agent is None and page.value is None, timeout=WAIT)
        self.assertEqual(self.row(page, 'sums').choice.get_selected(), CHOOSE)


class FolderTests(SkillsCase):
    """What a granted folder keeps of skills by name (WP-305), on the tab's page and in the runs of its tabs."""

    def setUp(self):
        super().setUp()
        for name in ('sums', 'poems', 'lint'):
            self.skill(self.agents_place, name, body=f'The words of {name}.\n')
        self.switched('agents', 'sums', 'poems', 'lint')
        self.granted('yes')

    def keeps(self, choices):
        self.runtime.engine.update_folder({'id': self.folder_id, 'skillChoices': choices})

    def kept(self, folder_id=None):
        return self.storage.db.folders.get(int(folder_id or self.folder_id))['skill_choices']

    def states(self, page, *names):
        """Each skill's state, and whether "This folder" is said of it."""
        found = [self.row(page, name) for name in names or ('sums', 'poems', 'lint')]
        return [(row.choice.get_selected(), row.source.get_visible()) for row in found]

    def shows(self, page, *states, names=()):
        pump_until(lambda: self.states(page, *names) == list(states), timeout=WAIT)

    def in_folder(self, tab, path):
        """The tab's working folder, one of those granted."""
        pump_until(lambda: path in tab.folders._choices, timeout=WAIT)
        tab.folders.working_choice.set_selected(tab.folders._choices.index(path))
        pump_until(lambda: tab._folder == path and tab.folder_chosen(), timeout=WAIT)

    def test_a_folder_s_states_are_shown_with_their_caption_and_a_row_s_change_is_its_own_entry(self):
        self.keeps({'sums': 'always', 'poems': 'off', 'absent': 'off'})
        tab = self.tab()
        page = self.listed(tab)
        self.shows(page, (CHOOSE, False), (CHOOSE, False), (CHOOSE, False))
        self.assertNotIn('absent', [row.name for row in page.rows.values()])
        self.in_folder(tab, self.work)
        self.shows(page, (ALWAYS, True), (OFF, True), (CHOOSE, False))
        self.assertIsNone(tab._skill_choice)  # the folder's is no entry of the session's
        self.assertEqual(self.row(page, 'sums').source.get_text(), _('This folder'))
        self.assertTrue(Gtk.test_accessible_has_property(self.row(page, 'sums').choice,
                                                         Gtk.AccessibleProperty.DESCRIPTION))
        self.assertFalse(Gtk.test_accessible_has_property(self.row(page, 'lint').choice,
                                                          Gtk.AccessibleProperty.DESCRIPTION))
        absent = self.row(page, 'absent')
        self.assertEqual((absent.get_subtitle(), self.states(page, 'absent')),
                         (_('Not installed, or switched off in the library'), [(OFF, True)]))
        # What each choice of a row writes: nothing where it is what the folder gives, or Model Chooses where it says none.
        for name, choice, entry in (('sums', OFF, 'off'), ('sums', CHOOSE, 'choose'), ('sums', ALWAYS, None),
                                    ('poems', ALWAYS, 'always'), ('poems', CHOOSE, 'choose'), ('poems', OFF, None),
                                    ('lint', OFF, 'off'), ('lint', ALWAYS, 'always'), ('lint', CHOOSE, None),
                                    ('absent', CHOOSE, 'choose'), ('absent', OFF, None)):
            with self.subTest(name=name, choice=choice):
                self.choose(page, name, choice)
                self.assertEqual(tab._skill_choice, {'choices': {name: entry}} if entry else None)
                self.assertEqual(self.states(page, name), [(choice, entry is None and name != 'lint')])
        self.assertEqual(self.kept(), {'sums': 'always', 'poems': 'off', 'absent': 'off'})
        # The session's entry stands whatever the folder says by then, and in another folder.
        self.choose(page, 'poems', ALWAYS)
        self.keeps({'poems': 'off', 'lint': 'off'})
        self.shows(page, (CHOOSE, False), (ALWAYS, False), (OFF, True))
        tab.folders.working_choice.set_selected(0)
        self.shows(page, (CHOOSE, False), (ALWAYS, False), (CHOOSE, False))
        self.assertEqual(tab._skill_choice, {'choices': {'poems': 'always'}})

    def test_kept_for_the_folder_a_new_tab_there_begins_with_it_and_its_run_goes_by_it(self):
        window, _first = self.window()
        tab = self.tab(window)
        self.in_folder(tab, self.work)
        page = self.listed(tab)
        self.assertEqual(page.keep_row.get_subtitle(),
                         _('Runs in {0} and the folders in it start with these choices.').format(self.work))
        self.assertEqual((page.keep_row.get_sensitive(), page.keep_button.get_sensitive()), (True, False))
        self.choose(page, 'sums', ALWAYS)
        self.choose(page, 'poems', OFF)
        self.assertTrue(page.keep_button.get_sensitive())
        with patch.object(skills_page, 'toast') as said:
            self.click(page.keep_button)
            pump_until(lambda: said.called and not page.keeping, timeout=WAIT)
        said.assert_called_once_with(page, _('Kept for {0}.').format(self.work))
        self.assertEqual(self.kept(), {'sums': 'always', 'poems': 'off'})
        # The session's own entries stay, and what would be kept is what is.
        self.assertEqual(tab._skill_choice, {'choices': {'sums': 'always', 'poems': 'off'}})
        self.assertEqual(self.states(page), [(ALWAYS, False), (OFF, False), (CHOOSE, False)])
        self.assertFalse(page.keep_button.get_sensitive())
        # A second tab: nothing of it before its folder is chosen, all of it after; its run goes by it.
        second = self.tab(window)
        other = self.listed(second)
        self.shows(other, (CHOOSE, False), (CHOOSE, False), (CHOOSE, False))
        self.in_folder(second, self.work)
        self.shows(other, (ALWAYS, True), (OFF, True), (CHOOSE, False))
        said = self.ran(second, 'Begin.')
        self.assertIn('The words of sums.', said)
        self.assertNotIn('- poems:', said)
        self.assertNotIn('skills', self.record(second))
        # The session's change wins, and leaves the folder's as it was.
        self.show_panel(second, 'skills')
        self.choose(other, 'poems', CHOOSE)
        self.assertIn('- poems: What poems does.', self.ran(second, 'Go on.'))
        self.assertEqual(self.record(second)['skills'], {'choices': {'poems': 'choose'}})
        self.assertEqual(self.kept(), {'sums': 'always', 'poems': 'off'})
        # Kept again from this tab: Model Chooses is no entry, and the first tab's page is told, its own entries standing.
        self.show_panel(second, 'skills')
        pump_until(lambda: other.keep_button.get_sensitive(), timeout=WAIT)
        self.click(other.keep_button)
        pump_until(lambda: self.kept() == {'sums': 'always'} and page.kept() == {'sums': 'always'}
                   and not other.keeping, timeout=WAIT)
        self.assertEqual(self.states(page), [(ALWAYS, False), (OFF, False), (CHOOSE, False)])
        self.shows(other, (ALWAYS, True), (CHOOSE, False), (CHOOSE, False))
        # Cleared elsewhere, as Preferences does.
        self.keeps({})
        self.shows(other, (CHOOSE, False), (CHOOSE, False), (CHOOSE, False))
        self.assertNotIn('The words of sums.', json.dumps(self.ran(self.fresh(window), 'Begin.')))

    def fresh(self, window):
        tab = self.tab(window)
        self.in_folder(tab, self.work)
        return tab

    def test_the_row_at_the_foot_where_no_folder_can_keep_and_where_the_engine_refuses(self):
        inner = os.path.join(self.work, 'inner')
        os.mkdir(inner)
        tab = self.tab()
        page = self.listed(tab)
        self.assertEqual((page.keep_row.get_sensitive(), page.keep_row.get_subtitle()), (False, _(
            'Choices are kept for a granted folder. Choose a working folder on the Folders page first.')))
        self.choose(page, 'sums', OFF)
        self.assertFalse(page.keep_button.get_sensitive())
        # A folder inside the granted one: the granted one is named, and keeps it.
        tab._folder = inner
        tab._show_folders()
        self.assertEqual(page.keep_row.get_subtitle(),
                         _('Runs in {0} and the folders in it start with these choices.').format(self.work))
        engine = Mock(update_folder=Mock(side_effect=ValueError('no \u202emore')), list_skills=tab.engine.list_skills)
        with patch.object(skills_page, 'toast') as said, patch.object(page, 'engine', engine):
            self.click(page.keep_button)
            self.assertFalse(page.keep_button.get_sensitive())  # one at a time
            pump_until(lambda: said.called, timeout=WAIT)
        said.assert_called_once_with(page, 'no ⟨U+202E⟩more')
        engine.update_folder.assert_called_once_with({'id': self.folder_id, 'skillChoices': {'sums': 'off'}})
        self.assertEqual((self.kept(), page.keep_button.get_sensitive()), ({}, True))
        # Skills off for the session: the switch is no part of what is kept.
        page.switch.set_active(False)
        self.click(page.keep_button)
        pump_until(lambda: self.kept() == {'sums': 'off'} and not page.keeping, timeout=WAIT)
        page.switch.set_active(True)
        # The deepest grant's alone, once the inner folder has one of its own; and none once neither is granted.
        own = str(self.storage.submit(lambda: self.storage.db.folders.add(inner)).result(5)['id'])
        self.runtime.engine.update_folder({'id': own, 'skillChoices': {'lint': 'always'}})
        self.shows(page, (OFF, False), (CHOOSE, False), (ALWAYS, True))
        self.assertIn(inner, page.keep_row.get_subtitle())
        for folder_id in (own, self.folder_id):
            self.runtime.engine.remove_folder({'id': folder_id})
        pump_until(lambda: not page.keep_row.get_sensitive(), timeout=WAIT)
        self.assertEqual(page.keep_row.get_subtitle(),
                         _('No granted folder holds the working folder, so no choice can be kept for it.'))
        self.shows(page, (OFF, False), (CHOOSE, False), (CHOOSE, False))

    def test_a_folder_chosen_marks_no_saved_agent_and_the_agent_s_choice_wins_over_it(self):
        engine = self.runtime.engine
        engine.set_role({'name': 'orchestrator', 'hostId': self.storage.get_all_hosts()[0]['id'], 'model': 'test'})
        stored = engine.put_agent({'document': {'format': 1, 'name': 'Skilled', 'skills': {
            'choices': {'sums': 'off'}}}})['agent']
        self.keeps({'sums': 'always', 'lint': 'off'})
        window, _first = self.window()
        tab = self.opened(window.new_agent_tab(stored['id']))
        pump_until(lambda: tab._agent is not None and not tab._agents_reading and tab._agent_now is not None,
                   timeout=WAIT)
        page = self.listed(tab)
        self.in_folder(tab, self.work)
        self.shows(page, (OFF, False), (CHOOSE, False), (OFF, True))
        pump_until(lambda: not tab.picker.input.pending_model_selection and not tab.tools_unread()
                   and not tab.agent_mark.get_visible(), timeout=WAIT)
        self.keeps({'sums': 'always', 'poems': 'always'})
        self.shows(page, (OFF, False), (ALWAYS, True), (CHOOSE, False))
        self.assertEqual((tab.agent_differs(), tab._skill_choice), (False, {'choices': {'sums': 'off'}}))
        self.choose(page, 'poems', CHOOSE)
        pump_until(lambda: tab.agent_mark.get_visible(), timeout=WAIT)


class ViewTests(SkillsCase):
    def test_a_row_opens_the_skill_whole_with_every_hidden_character_shown(self):
        self.skill(self.agents_place, 'sums', license='MIT', compatibility='Needs <b>nothing</b> & more.',
                   metadata={'version': '1.2'}, model='big\u200bone', body='# Not a heading\nAdd\u200b up.\u2060\n')
        with open(os.path.join(self.agents_place, 'sums', 'run.sh'), 'w', encoding='utf-8') as file:
            file.write('echo 1\n')
        self.skill(self.claude, 'sums')
        self.switched('agents', 'sums')
        tab = self.tab()
        page = self.listed(tab)
        self.row(page, 'sums').activate()
        pump_until(lambda: isinstance(tab.save_dialog, SkillDialog) and tab.save_dialog.view.skill is not None,
                   timeout=WAIT)
        dialog = tab.save_dialog
        view = dialog.view
        self.assertEqual(dialog.get_title(), 'sums')
        said, row = {}, view.list.get_first_child()
        while row is not None:
            self.assertFalse(row.get_use_markup())
            said[row.get_title()] = row.get_subtitle()
            row = row.get_next_sibling()
        self.assertEqual(list(said), [_('Name'), _('Place'), _('Folder'), _('Description'), _('State'), _('Version'),
                                      _('License'), _('Compatibility'), _('Also in'), _('Other fields'), _('Files'),
                                      _('Warnings')])
        self.assertEqual((said[_('Place')], said[_('Version')], said[_('Compatibility')]),
                         ('~/.agents/skills', '1.2', 'Needs <b>nothing</b> & more.'))
        self.assertEqual(said[_('State')], _('On') + ' · ' + _('has scripts, which may not run'))
        self.assertEqual(said[_('Also in')], _('{0} ({1})').format('~/.claude/skills', _('Off')))
        self.assertIn('model: big⟨U+200B⟩one', said[_('Other fields')])
        self.assertIn('run.sh', said[_('Files')])
        buffer = view.text.get_buffer()
        text = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True)
        self.assertTrue(text.endswith('---\n# Not a heading\nAdd⟨U+200B⟩ up.⟨U+2060⟩\n'), text)
        self.assertFalse(view.text.get_editable())
        dialog.force_close()
        pump_until(lambda: tab.save_dialog is None and view.closed, timeout=WAIT)

    def test_a_project_s_skill_opens_by_its_folder_and_one_gone_is_said(self):
        folder = self.skill(os.path.join(self.work, '.agents', 'skills'), 'lint', body='Look.\n')
        self.granted('ask')
        tab = self.tab()
        self.in_work(tab)
        page = self.listed(tab)
        self.row(page, 'lint').activate()
        pump_until(lambda: tab.save_dialog is not None and tab.save_dialog.view.skill is not None, timeout=WAIT)
        view = tab.save_dialog.view
        self.assertEqual(view.asking, {'place': 'project', 'name': 'lint', 'folder': self.work})
        os.rename(folder / 'SKILL.md', folder / 'gone.md')
        view.load()
        pump_until(lambda: view.status.get_text() == _('There is no such skill.'), timeout=WAIT)
        os.rename(folder / 'gone.md', folder / 'SKILL.md')
        self.click(view.again)
        pump_until(lambda: not view.status.get_visible() and not view.again.get_visible(), timeout=WAIT)


class CompletionTests(SkillsCase):
    def setUp(self):
        super().setUp()
        self.stack.enter_context(built_in())
        self.skill(self.agents_place, 'my-tureen', 'Holds the word.')
        self.skill(self.agents_place, 'asleep')
        self.switched('agents', 'my-tureen')

    def typing(self, tab, text, at=None):
        """The task as if typed: its text, the cursor at its end or `at`, the field with the keyboard."""
        entry = tab.chat_input.entry
        pump_until(lambda: entry.view.get_mapped(), timeout=WAIT)
        entry.grab_focus()
        pump_until(lambda: entry.view.is_focus(), timeout=WAIT)
        entry.restore_draft(text)
        buffer = entry.view.get_buffer()
        buffer.place_cursor(buffer.get_end_iter() if at is None else buffer.get_iter_at_offset(at))

    def offers(self, tab, text, names, at=None):
        self.typing(tab, text, at)
        pump_until(lambda: tab.skills_page.found is not None and not tab.skills_page.reading, timeout=WAIT)
        self.assertEqual(tab.completion.offers, names)
        self.assertEqual(tab.completion.open, bool(names))

    def press(self, tab, key, state=NONE):
        return tab.chat_input.entry.keys.emit('key-pressed', key, 0, state)

    def test_a_name_begun_is_offered_tab_takes_it_enter_sends_and_the_run_loads_it(self):
        tab = self.tab()
        self.no_files(tab)
        entry, completion = tab.chat_input.entry, tab.completion
        self.assertIsNone(tab.skills_page.found)
        self.typing(tab, '/tu')
        # Read at the first slash, the page never shown; what begins so first, then what holds it.
        every = ['tureen-diagrams', 'tureen-skill-author', 'tureen-sub-agents', 'tureen-tools', 'my-tureen']
        pump_until(lambda: completion.open and completion.offers == every, timeout=WAIT)
        self.assertIs(completion.popover.get_parent(), entry)
        self.offers(tab, '/tureen-t', ['tureen-tools'])
        self.assertTrue(self.press(tab, Gdk.KEY_Tab))
        self.assertEqual((entry.read_draft(), entry.view.get_buffer().get_property('cursor-position')),
                         ('/tureen-tools ', len('/tureen-tools ')))
        self.assertFalse(completion.open)
        entry.insert_text('Say hello.')
        self.assertFalse(completion.open)
        pump_until(lambda: tab.run_button.get_sensitive(), timeout=WAIT)
        self.chat.side_effect = script(answer('Hello.'))
        self.assertTrue(self.press(tab, Gdk.KEY_Return))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        record = self.record(tab)
        self.assertEqual(record['loadSkills'], ['tureen-tools'])
        said = json.dumps(self.chat.call_args_list[0].kwargs['messages'], ensure_ascii=False)
        self.assertIn(LOADED, said)
        self.assertIn('"content": "Say hello.\\n', said)  # the name taken off it

    def test_the_list_s_keys_are_its_own_while_it_is_open_and_the_field_s_when_it_is_closed(self):
        tab = self.tab()
        entry, completion = tab.chat_input.entry, tab.completion
        self.offers(tab, '/tu', ['tureen-diagrams', 'tureen-skill-author', 'tureen-sub-agents', 'tureen-tools', 'my-tureen'])
        marked = lambda: completion.list.get_selected_row().get_index()  # noqa: E731
        self.assertEqual(marked(), 0)
        self.assertTrue(self.press(tab, Gdk.KEY_Up))
        self.assertEqual(marked(), 0)
        for expected in (1, 2, 3, 4, 4):
            self.assertTrue(self.press(tab, Gdk.KEY_Down))
            self.assertEqual(marked(), expected)
        # A key with a modifier, and any other key, is the field's.
        for key, state in ((Gdk.KEY_Tab, Gdk.ModifierType.CONTROL_MASK), (Gdk.KEY_Return, Gdk.ModifierType.SHIFT_MASK),
                           (Gdk.KEY_a, NONE), (Gdk.KEY_Left, NONE)):
            self.assertFalse(self.press(tab, key, state))
        # Escape closes it with the message as typed, until the word changes; Up and Tab are the field's then.
        self.assertTrue(self.press(tab, Gdk.KEY_Escape))
        self.assertEqual((completion.open, entry.read_draft()), (False, '/tu'))
        for key in (Gdk.KEY_Up, Gdk.KEY_Tab, Gdk.KEY_Escape):
            self.assertFalse(self.press(tab, key))
        with patch.object(tab, 'start'):
            self.assertTrue(self.press(tab, Gdk.KEY_Return))  # sends, as in every field
        self.assertEqual(entry.read_draft(), '/tu')
        entry.insert_text('r')
        self.assertTrue(completion.open)
        # Enter takes the one marked; a word after it stays, with one space.
        self.offers(tab, '/my do it', ['my-tureen'], at=3)
        self.assertTrue(self.press(tab, Gdk.KEY_Return))
        self.assertEqual(entry.read_draft(), '/my-tureen do it')
        self.assertEqual(entry.view.get_buffer().get_property('cursor-position'), len('/my-tureen '))
        # The field without the keyboard: closed.
        self.offers(tab, '/my', ['my-tureen'])
        tab.run_button.set_sensitive(True)
        tab.menu_button.grab_focus()
        pump_until(lambda: not completion.open, timeout=WAIT)

    def test_where_it_offers_and_what(self):
        self.skill(os.path.join(self.work, '.agents', 'skills'), 'my-lint', 'The project’s.')
        self.granted('ask')
        tab = self.tab()
        page = self.listed(tab)
        for text, at in ((' /my', None), ('my', None), ('/my it', None), ('/my', 0), ('/usr/bin', None), ('/no', None),
                         ('/asleep', None), ('/my,', None)):
            with self.subTest(text=text, at=at):
                self.offers(tab, text, [], at)
        self.offers(tab, '/MY', ['my-tureen'])
        # One set to Off on the page is offered; a project's once its folder is chosen, and not where it is not read.
        self.choose(page, 'my-tureen', OFF)
        self.offers(tab, '/my', ['my-tureen'])
        self.in_work(tab)
        pump_until(lambda: page.project() is not None, timeout=WAIT)
        self.offers(tab, '/my', ['my-lint', 'my-tureen'])
        self.says('no')
        pump_until(lambda: page.project()['state'] == 'no' and not page.reading, timeout=WAIT)
        self.offers(tab, '/my', ['my-tureen'])
        with patch.object(skills_page, 'OFFERS', 2):
            self.offers(tab, '/', ['my-tureen', 'tureen-diagrams'])
        # Skills off for the session: a name loads nothing.
        page.switch.set_active(False)
        self.offers(tab, '/tu', [])

    def test_a_chat_s_field_completes_nothing_with_no_server_that_has_prompts(self):
        _window, first = self.window()
        entry = first.chat_input.entry
        entry.grab_focus()
        entry.restore_draft('/tu')
        for key in (Gdk.KEY_Tab, Gdk.KEY_Up, Gdk.KEY_Down, Gdk.KEY_Escape):
            self.assertFalse(entry.keys.emit('key-pressed', key, 0, NONE))
        self.assertFalse([child for child in entry if isinstance(child, Gtk.Popover)])
        self.assertEqual((first.completion.offers, entry.read_draft()), ([], '/tu'))


if __name__ == '__main__':
    unittest.main()
