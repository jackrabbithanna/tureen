"""What a project gives a tab (step 23, WP-436, `widgets.project_defaults`), from a real window over a real engine, the hosts' answers
scripted: each default in a new session of each kind, and what its first message is sent; the project changed afterwards and the tab
as it was; a tab moved before its first run, with a setting changed and without, its task and attachment untouched; the folders
of a project, granted, not granted, gone and none, with nothing granted by it; Save as Project Defaults; the page's part Defaults and
the dialog of the instructions; and a default that is not there any more. Needs a display."""
from gettext import gettext as _, ngettext
import os
import tempfile
import threading
import unittest
from unittest.mock import patch

from gi.repository import Adw, Gdk, Gtk

from provider_fixture import provider_patch
from src import project_words
from src.agent import presets, saved
from src.engine import records as rec
from src.widgets import agent_folders
from src.widgets.project_defaults import MOST_SHOWN, Giving, InstructionsDialog
from test_chat_view import GIF, answer, find
from test_session_projects import MARKUP, USES, WAIT, ProjectWindowCase
from test_ui import pump_until

BUILT_IN = {'agentId': None, 'preset': saved.BUILT_IN}


class GivingCase(ProjectWindowCase):
    """A window whose one host has two models, with what a test of a project's defaults does in it."""

    def setUp(self):
        super().setUp()
        self.stack.enter_context(provider_patch('list_models', return_value=['test', 'zeta']))
        self.host = self.storage.get_all_hosts()[0]['id']
        self.engine.set_role({'name': 'orchestrator', 'hostId': self.host, 'model': 'test'})
        temp = tempfile.TemporaryDirectory(prefix='tureen-giving-')
        self.addCleanup(temp.cleanup)
        self.root = os.path.realpath(temp.name)
        self.work, self.other = (os.path.join(self.root, name) for name in ('work', 'other'))
        for path in (self.work, self.other):
            os.makedirs(path)

    # Helpers.

    def model(self, name='zeta'):
        return {'hostId': self.host, 'model': name}

    def agent(self, **fields):
        return {**BUILT_IN, 'document': {'format': saved.FORMAT, 'name': saved.BUILT_IN, **fields}}

    def new(self, window, mode, project):
        """A new session of the project, once it has taken what that gives."""
        window.new_in_project(mode, project)
        return self.settles(self.taken_tab(window, mode))

    def taken_tab(self, window, mode):
        def tab():
            page = window.visible_section() and window.visible_section().tab_view.get_selected_page()
            return page.get_child() if page else None
        pump_until(lambda: getattr(tab(), 'mode', None) == mode and tab() not in (*self.tabs, *self.agents), timeout=WAIT)
        (self.agents if mode == 'agent' else self.tabs).append(tab())
        return tab()

    def settles(self, tab):
        def ready():
            picker = tab.chat_input if tab.mode == 'chat' else tab.picker.input
            return (not tab.project.giving.taking and picker.get_selected_model() and not picker._models_loading
                    and not picker.pending_model_selection and not picker.capabilities_loading and not tab.loading
                    and (tab.mode != 'agent' or not tab.tools_unread() and tab.folders.loaded and tab.agent_fields() is not None)
                    and self.context.services.idle)
        pump_until(ready, timeout=WAIT)
        return tab

    @staticmethod
    def chosen(tab):
        return (tab.chat_input if tab.mode == 'chat' else tab.picker.input).get_selected_model()

    def grants(self):
        return [(row['path'], row['trust']) for row in self.storage.db.folders.folders()]

    def move(self, window, tab, project):
        window.moves.move(window.moves.of_tab(tab), project)

    def asks(self, tab, response):
        """The question whether the project's settings are used, answered; its heading and its body."""
        pump_until(lambda: tab.project.giving.question is not None and tab.project.giving.question.get_mapped(), timeout=WAIT)
        question = tab.project.giving.question
        self.assertEqual((question.get_default_response(), question.get_close_response()), ('keep', 'keep'))
        return self.ended(question, response)

    def ended(self, question, response):
        found = question.get_heading(), question.get_body()
        self.assertFalse(question.get_heading_use_markup() or question.get_body_use_markup())
        question.set_close_response(response)
        question.force_close()
        return found

    def defaults(self, project):
        return self.engine.get_project({'id': project})['defaults']

    def said(self, window, words):
        """The toast that says `words`, then gone, so that the next is not one still waiting its turn."""
        self.toast(window, words, button=False)
        window.toast_overlay.dismiss_all()
        pump_until(lambda: not [each for each in find(window.toast_overlay, Gtk.Widget)
                                if type(each).__gtype__.name == 'AdwToastWidget'], timeout=WAIT)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class GivingTests(GivingCase):
    # A new session.

    def test_an_agent_takes_the_folders_the_agent_what_differs_and_the_instructions(self):
        for path in (self.work, self.other):
            self.storage.db.folders.add(path, trust='ask')
        kept = self.engine.put_agent({'document': {'format': 1, 'name': 'Den', 'system': 'Be brief.'}})['agent']
        fields = {'format': 1, 'name': 'Den', 'target': self.model(), 'tools': ['read', 'kit_read'], 'memory': {'on': False},
                  'skills': {'on': True, 'choices': {'sums': 'off'}},
                  'settings': {'limits.max_turns': 7}}
        project = self.put(MARKUP, folder=self.work, folders=[self.other], defaults={
            'agent': {'agentId': kept['id'], 'preset': None, 'document': fields}, 'instructions': 'Use metric units.'})
        window, _tab = self.opens()
        tab = self.new(window, 'agent', project)
        self.assertEqual((tab._folder, tab._allowed, tab._agent['id']), (self.work, [self.other], kept['id']))
        self.assertEqual((self.chosen(tab), sorted(tab._offered()), tab._memory), ('zeta', ['kit_read', 'read'], {'on': False}))
        self.assertEqual((tab.agent_fields()['settings'], tab._skill_choice), ({'limits.max_turns': 7}, fields['skills']))
        words = tab.project_words
        self.assertTrue(words.get_visible())
        self.assertEqual((words.words.get_text(), words.words.get_use_markup(), words.project.get_use_markup()),
                         ('Use metric units.', False, False))
        self.assertIn(MARKUP, words.project.get_text())
        self.assertFalse(tab.draft.chosen)
        self.engine.put_project({'id': project, 'defaults': {'instructions': 'Changed.', 'agent': None}, 'folder': None,
                                 'folders': []})  # copied, not linked
        self.begin(tab, 'Look.', answer('Looked.'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        system = self.chat.call_args.args[1][0]['content'] if len(self.chat.call_args.args) > 1 else \
            self.chat.call_args.kwargs['messages'][0]['content']
        # A second run, the project changed since: the session's own copy again.
        self.engine.put_project({'id': project, 'defaults': {'instructions': 'Changed again.'}})
        self.begin(tab, 'Look again.', answer('Looked.'))
        pump_until(lambda: self.chat.call_count >= 2 and self.engine.idle and tab.sending is None, timeout=WAIT)
        self.settled(tab)
        self.assertIn('Use metric units.', str(self.chat.call_args))
        self.assertNotIn('Changed', str(self.chat.call_args))
        block = project_words.block({'project': MARKUP, 'text': 'Use metric units.'})
        self.assertEqual((system.count(block), system.endswith('Be brief.')), (1, True))
        request = self.engine.get_session({'contextId': tab.strategy.chat_id})['settings']['request']
        self.assertEqual((request[project_words.FIELD]['text'], request['folder']), ('Use metric units.', self.work))
        self.assertEqual(self.engine.get_agent({'id': kept['id']})['document']['system'], 'Be brief.')

    def test_a_chat_a_decision_and_an_image_take_their_model_and_a_chat_the_instructions(self):
        project = self.put('Garden', defaults={'instructions': 'Name each source.', 'models': {
            'chat': self.model(), 'decision': self.model('blind'), 'image': self.model('painter')}})
        window, _tab = self.opens()
        for mode, model in (('chat', 'zeta'), ('decision', 'blind'), ('image', 'painter')):
            with self.subTest(mode=mode):
                tab = self.new(window, mode, project)
                self.assertEqual((self.chosen(tab), tab.project.giving.note.get_visible(), tab.draft.chosen), (model, False, False))
                if mode == 'chat':
                    self.assertEqual(tab.options_panel.system_prompt_entry.get_text(), 'Name each source.')
        plain = window.new_chat_tab()
        self.tabs.append(plain)
        self.settles(plain)
        self.assertEqual((self.chosen(plain), plain.options_panel.system_prompt_entry.get_text()), ('test', ''))

    def test_what_is_not_there_any_more_is_said_and_the_tab_has_what_any_other_would(self):
        kept = self.engine.put_agent({'document': {'format': 1, 'name': MARKUP[:20]}})['agent']
        project = self.put('Garden', defaults={'models': {'chat': self.model('gone')}, 'agent': {
            'agentId': kept['id'], 'preset': None, 'document': {'format': 1, 'name': MARKUP[:20]}}})
        self.engine.delete_agent({'id': kept['id']})
        window, _tab = self.opens()
        host = self.storage.get_all_hosts()[0]['name']
        for mode, words in (('chat', _('The project’s model {model} on {host} is gone. {model2} on {host2} is used.').format(
                                model='gone', host=host, model2='test', host2=host)),
                            ('agent', _('The project’s agent “{agent}” is gone. The built-in agent “{builtin}” is used.').format(
                                agent=MARKUP[:20], builtin=saved.BUILT_IN))):
            with self.subTest(mode=mode):
                tab = self.new(window, mode, project)
                note = tab.project.giving.note
                self.assertEqual((note.get_text(), note.get_visible(), note.get_use_markup()), (words, True, False))
                self.assertEqual(self.chosen(tab), 'test')
        self.assertIsNone(tab._agent)

    # Its folders.

    def test_a_folder_not_granted_is_chosen_and_said_and_one_gone_too_and_nothing_is_granted(self):
        gone = os.path.join(self.root, 'gone')
        os.makedirs(gone)
        project, lost = self.put('Garden', folder=self.work, folders=[self.other]), self.put('Lost', folder=gone)
        os.rmdir(gone)
        window, _tab = self.opens()
        tab = self.new(window, 'agent', project)
        self.assertEqual((tab._folder, tab._allowed, self.grants()), (self.work, [self.other], []))
        self.assertIn(self.work, tab.folder_words())
        tab.chat_input.entry.restore_draft('Look.')
        tab.draft.changed()
        self.unfold(tab)
        pump_until(lambda: tab.grant_button.get_visible() and not tab.run_button.get_sensitive(), timeout=WAIT)
        self.assertEqual(list(tab.folders.grants), [self.other])
        # Granted only by the person's answer to the question, and then a run can start.
        self.stack.enter_context(patch.object(agent_folders.flatpak, 'in_flatpak', return_value=False))
        for response, granted in (('cancel', []), ('grant', [self.work])):
            pump_until(lambda: not tab.folders.busy, timeout=WAIT)
            self.click(tab.grant_button)
            pump_until(lambda: tab.folders.given.question is not None and tab.folders.given.question.get_mapped(), timeout=WAIT)
            question = tab.folders.given.question
            self.assertIn(self.work, question.get_body())
            self.assertEqual(self.grants(), [])
            self.ended(question, response)
            pump_until(lambda: not tab.folders.busy, timeout=WAIT)
            self.assertEqual([path for path, _trust in self.grants()], granted)
        pump_until(tab.run_button.get_sensitive, timeout=WAIT)
        os.rmdir(self.other)  # a further one that goes: said, with nothing to grant
        tab._look_at_folders()
        pump_until(lambda: tab.folders.grants == {} and _('Not there any more') in [
            row.get_subtitle() for row in find(tab.folders.further_list, Adw.ActionRow)], timeout=WAIT)
        other = self.new(window, 'agent', lost)
        pump_until(lambda: other.folder_words() == _('The project’s folder {path} is not there any more. Choose another under the '
                                                     'task.').format(path=gone), timeout=WAIT)
        self.assertFalse(other.grant_button.get_visible())
        self.assertEqual([path for path, _trust in self.grants()], [self.work])

    def test_with_no_folder_files_and_commands_are_off_until_the_person_switches_them_on(self):
        self.storage.db.folders.add(self.work, trust='ask')
        window, _tab = self.opens()
        tab = self.new(window, 'agent', self.put('Garden'))
        self.assertFalse(set(presets.FILE_TOOLS) & set(tab._offered()))
        self.assertTrue(set(tab._offered()))
        tab.chat_input.entry.restore_draft('Look.')
        tab.draft.changed()
        pump_until(tab.run_button.get_sensitive, timeout=WAIT)
        offered = tab._offered()
        self.show_folders(tab)
        tab.folders.working_choice.set_selected(1)
        pump_until(lambda: tab._folder == self.work, timeout=WAIT)
        self.assertEqual(tab._offered(), offered)
        self.assertIn(_('Files and Commands'), tab.folder_words())
        pump_until(tab.show_tools_button.get_visible, timeout=WAIT)
        self.assertTrue(tab.run_button.get_sensitive())
        self.show_panel(tab, 'tools')
        tab.switches.files_switch.set_active(True)
        pump_until(lambda: tab.folder_words() == '', timeout=WAIT)
        plain = self.opened(window.new_agent_tab())
        self.assertTrue(set(presets.FILE_TOOLS) & set(plain._offered()))

    def test_a_save_where_the_project_left_the_file_tools_off_saves_them_on(self):
        self.storage.db.folders.add(self.work, trust='ask')
        project = self.put('Garden')
        window, _tab = self.opens()
        tab = self.new(window, 'agent', project)
        tab.picker.input.select_model('zeta')
        self.settles(tab)
        self.save(tab)
        pump_until(lambda: bool(self.defaults(project)), timeout=WAIT)
        self.assertNotIn('tools', self.defaults(project)['agent']['document'])
        self.engine.put_project({'id': project, 'folder': self.work})
        tab = self.new(window, 'agent', project)
        self.assertLessEqual({'read', 'write', 'edit'}, set(tab._offered()))

    def test_the_roles_read_after_the_defaults_still_give_the_orchestrator_s_model(self):
        self.storage.db.folders.add(self.work, trust='ask')
        self.engine.set_role({'name': 'orchestrator', 'hostId': self.host, 'model': 'zeta'})  # not the first the host lists
        project = self.put('Garden', folder=self.work)
        window, first = self.opens()
        go, list_roles = threading.Event(), first.engine.list_roles
        self.addCleanup(go.set)

        def held(*args, **kwargs):
            go.wait(WAIT)
            return list_roles(*args, **kwargs)
        with patch.object(first.engine.current, 'list_roles', held):
            window.new_in_project('agent', project)
            tab = self.taken_tab(window, 'agent')
            pump_until(lambda: tab._folder == self.work and tab.draft.dirty, timeout=WAIT)
            go.set()
            pump_until(lambda: self.chosen(tab) == 'zeta', timeout=WAIT)
        self.assertFalse(self.settles(tab).draft.chosen)

    # What is asked first.

    def run_settings(self, tab):
        """The settings the engine receives with the tab's first run, for the session it makes."""
        received, send = [], tab.engine.send

        def taken(params, *args, **kwargs):
            received.append(params)
            return send(params, *args, **kwargs)
        with patch.object(tab.engine.current, 'send', taken):
            self.begin(tab, 'Look.', answer('Looked.'))
            self.reach(tab, rec.COMPLETED)
            self.settled(tab)
        settings, = [value for value in self.held(received[0]) if value is not None]
        return settings

    def held(self, value):
        """Every `sessionSettings` in what was sent, wherever it stands."""
        if isinstance(value, dict):
            return [value['sessionSettings']] if 'sessionSettings' in value else [
                found for each in value.values() for found in self.held(each)]
        return [found for each in value for found in self.held(each)] if isinstance(value, list) else []

    def test_a_new_session_asks_no_less_than_the_person_s_own_settings_and_a_save_keeps_none_of_it(self):
        self.engine.set_setting({'key': 'approval.write', 'value': 'always'})
        self.engine.set_setting({'key': 'approval.plan_first', 'value': True})
        kept = self.engine.put_agent({'document': {'format': 1, 'name': 'Den', 'tools': ['kit_read'], 'settings': {
            'approval.write': 'never', 'approval.execute': 'always', 'approval.plan_first': False, 'limits.max_turns': 9}}})['agent']
        project = self.put('Garden', defaults={'agent': {'agentId': kept['id'], 'preset': None, 'document': {
            'format': 1, 'name': 'Den', 'settings': {'limits.max_turns': 7}}}})
        window, _tab = self.opens()
        tab = self.new(window, 'agent', project)
        note = tab.project.giving.note
        self.assertEqual((note.get_text(), note.get_visible(), note.get_use_markup()), (_(
            'Not taken from the project’s default, because you would be asked less than your own settings say: {names}.').format(
                names=_('{first}, {second}').format(first=_('Writing files'), second=_('Plan first'))), True, False))
        self.assertEqual(self.run_settings(tab)['overrides'], {'approval.execute': 'always', 'limits.max_turns': 7})
        # Asking switched off in a tab by hand is that tab's alone.
        tab = self.new(window, 'agent', project)
        tab.guards._override('approval.write', 'never')
        pump_until(lambda: tab.agent_fields()['settings'].get('approval.write') == 'never', timeout=WAIT)
        self.save(tab)
        pump_until(lambda: tab.project.giving.question is not None and tab.project.giving.question.get_mapped(), timeout=WAIT)
        self.ended(tab.project.giving.question, 'replace')
        self.toast(window, _('Saved as the default of “{project}”').format(project='Garden'), button=False)
        self.assertEqual(self.defaults(project)['agent']['document']['settings'], {'limits.max_turns': 7})

    def test_small_model_as_the_default_leaves_the_person_s_plan_first_on(self):
        self.engine.set_setting({'key': 'approval.plan_first', 'value': True})
        project = self.put('Garden', defaults={'agent': {'agentId': None, 'preset': saved.SMALL_MODEL, 'document': {
            'format': 1, 'name': saved.SMALL_MODEL, 'settings': {'limits.max_turns': 5}, 'tools': ['kit_read']}}})
        window, _tab = self.opens()
        tab = self.new(window, 'agent', project)
        self.assertTrue(tab._is_small())
        self.assertIn(_('Plan first'), tab.project.giving.note.get_text())
        overrides = self.guard_values(tab)
        self.assertNotIn('approval.plan_first', overrides)
        self.assertEqual((overrides['limits.max_turns'], overrides['limits.max_tool_calls']), (5, 40))

    @staticmethod
    def guard_values(tab):
        return tab.guards.values()['overrides']

    def test_a_role_whose_model_is_gone_is_left_out_so_the_run_asks_the_model_shown(self):
        project = self.put('Garden', defaults={'agent': self.agent(roles={'orchestrator': self.model('gone')}, tools=['kit_read'])})
        window, _tab = self.opens()
        tab = self.new(window, 'agent', project)
        self.assertEqual((self.chosen(tab), tab.project.giving.note.get_text()), ('test', _(
            'The project’s model for the role {role}, {model}, is not here, so the role has the one set in Preferences.').format(
                role='orchestrator', model='gone')))
        self.assertNotIn('roles', self.run_settings(tab))
        self.assertEqual({call.kwargs.get('model') or call.args[0] for call in self.chat.call_args_list}, {'test'})

    # A tab moved.

    def test_a_tab_moved_while_its_first_message_is_on_its_way_takes_nothing(self):
        project = self.put('Garden', defaults={'models': {'chat': self.model()}, 'instructions': 'Name each source.'})
        window, _tab = self.opens()
        tab = window.new_chat_tab()
        self.tabs.append(tab)
        self.settles(tab)
        go, send = threading.Event(), tab.engine.send
        self.addCleanup(go.set)

        def held(*args, **kwargs):
            go.wait(WAIT * 2)
            return send(*args, **kwargs)
        with patch.object(tab.engine.current, 'send', held):
            self.type(tab, 'Go')
            self.click(tab.chat_input.send_button)
            self.move(window, tab, project)
            self.says(tab, 'Garden')
            self.toast(window, 'Moved to Garden')
            self.assertFalse(tab.project.giving.taking)
            go.set()
            pump_until(lambda: tab.strategy.chat_id is not None and tab.request is None and self.engine.idle, timeout=WAIT)
        self.in_project(tab.strategy.chat_id, project)
        self.assertEqual((self.chosen(tab), tab.options_panel.system_prompt_entry.get_text(), tab.project.giving.question),
                         ('test', '', None))

    def test_the_instructions_go_with_the_project_a_tab_leaves_and_come_back_with_undo(self):
        one = self.put('One', defaults={'instructions': 'Name each source.'})
        two = self.put('Two', defaults={'models': {'image': self.model('painter')}})
        window, _tab = self.opens()

        def given(tab):
            return tab.options_panel.system_prompt_entry.get_text() if tab.mode == 'chat' else \
                tab.project_words.words.get_text() if tab.project_words.get_visible() else ''
        for mode in ('chat', 'agent'):
            with self.subTest(mode=mode):
                tab = self.new(window, mode, one)
                self.assertEqual(given(tab), 'Name each source.')
                self.move(window, tab, None)
                undo = self.toast(window, _('Removed from {project}. Its instructions are no longer in this tab.').format(project='One'))
                self.assertEqual((given(tab), tab.draft.project_id, tab.draft.chosen), ('', None, False))
                self.click(undo)
                pump_until(lambda: given(tab) == 'Name each source.' and tab.draft.project_id == one, timeout=WAIT)
                self.move(window, tab, two)
                self.toast(window, _('Moved to {project}. The instructions of {old} are no longer in this tab.').format(
                    project='Two', old='One'))
                self.assertEqual((given(tab), tab.draft.project_id), ('', two))
        tab = self.new(window, 'chat', one)  # changed by the person: theirs, and they stay
        tab.options_panel.system_prompt_entry.set_text('Name each source. Twice.')
        self.move(window, tab, None)
        self.toast(window, 'Removed from One')
        self.assertEqual(given(tab), 'Name each source. Twice.')

    def test_what_is_open_as_the_project_goes_is_closed_and_nothing_is_taken(self):
        project = self.put('Garden', defaults={'models': {'chat': self.model()}})
        window, _tab = self.opens()
        tab = window.new_chat_tab()
        self.tabs.append(tab)
        self.settles(tab)
        tab.options_panel.system_prompt_entry.set_text('Mine.')
        self.move(window, tab, project)
        giving = tab.project.giving
        pump_until(lambda: giving.question is not None and giving.question.get_mapped(), timeout=WAIT)
        self.engine.delete_project({'id': project})
        self.toast(window, _('This tab is not in “{project}” any more, so its settings were not used.').format(project='Garden'),
                   button=False)
        self.assertEqual((giving.question, giving.taking, self.chosen(tab), tab.draft.project_id), (None, False, 'test', None))

    def test_the_first_question_cancelled_moves_nothing_and_takes_nothing(self):
        project = self.put('Full', ['Manuals'], defaults={'agent': self.agent(target=self.model(), tools=['kit_read'])})
        window, _tab = self.opens()
        tab = self.settles(self.opened(window.new_agent_tab()))
        tab.chat_input.entry.restore_draft('My task.')
        tab.draft.changed()
        offered = tab._offered()
        self.move(window, tab, project)
        self.answer(window, 'cancel')
        pump_until(lambda: not window.moves.dialogs and self.context.services.idle, timeout=WAIT)
        self.assertEqual((tab.draft.project_id, tab._offered(), self.chosen(tab), tab.project.giving.question, tab.project.giving.taking),
                         (None, offered, 'test', None, False))

    def test_a_changed_tab_keeps_its_switches_and_is_told_of_an_agent_that_is_gone(self):
        window, _tab = self.opens()
        kept = self.engine.put_agent({'document': {'format': 1, 'name': 'Den'}})['agent']
        gone = self.put('Gone', defaults={'agent': {'agentId': kept['id'], 'preset': None, 'document': {'format': 1, 'name': 'Den'}}})
        self.engine.delete_agent({'id': kept['id']})
        told = self.put('Told', defaults={'instructions': 'Name each source.'})
        self.named(window)
        tab = self.settles(self.opened(window.new_agent_tab()))
        self.show_panel(tab, 'tools')
        tab.agent_switches.switch.set_active(False)
        offered = tab._offered()
        self.assertTrue(set(presets.FILE_TOOLS) & set(offered))
        self.move(window, tab, gone)
        words = _('The project’s agent “{agent}” is gone. This tab keeps its own agent.').format(agent='Den')
        pump_until(lambda: tab.project.giving.note.get_text() == words, timeout=WAIT)
        self.assertIsNone(tab.project.giving.question)
        self.move(window, tab, told)
        self.asks(tab, 'use')
        pump_until(lambda: tab.project_words.get_visible(), timeout=WAIT)
        self.assertEqual(tab._offered(), offered)

    def test_a_chat_with_an_attachment_keeps_it_as_it_is_moved(self):
        project = self.put('Garden', defaults={'models': {'chat': self.model()}})
        window, _tab = self.opens()
        tab = window.new_chat_tab()
        self.tabs.append(tab)
        self.settles(tab)
        tab.chat_input.entry.restore_draft('My words.')
        tab.chat_input.restore_images([GIF])
        tab.draft.changed()
        self.move(window, tab, project)
        self.toast(window, _('Moved to {project}. Its settings are in this tab now.').format(project='Garden'), button=False)
        self.settles(tab)
        found = tab.draft.read()
        self.assertEqual((self.chosen(tab), found['text'], found['images']), ('zeta', 'My words.', [GIF]))

    def test_a_tab_with_no_setting_changed_takes_them_and_keeps_its_task_and_attachment(self):
        self.storage.db.folders.add(self.work, trust='ask')
        project = self.put(MARKUP, folder=self.work, defaults={'agent': self.agent(target=self.model())})
        window, _tab = self.opens()
        tab = self.settles(self.opened(window.new_agent_tab()))
        tab.chat_input.entry.restore_draft('My task.')
        tab.draft.changed()
        self.assertFalse(tab.draft.chosen)
        tab.chat_input.restore_images([GIF])
        kept = list(tab.chat_input.restored_images)
        self.assertEqual(kept, [GIF])
        self.move(window, tab, project)
        self.toast(window, _('Moved to {project}. Its settings are in this tab now.').format(project=MARKUP), button=False)
        self.settles(tab)
        found = tab.draft.read()['text'], tab.chat_input.restored_images
        self.assertEqual((tab._folder, self.chosen(tab), *found), (self.work, 'zeta', 'My task.', kept))

    def test_a_tab_with_a_setting_changed_is_asked_and_either_answer_moves_it(self):
        project = self.put(MARKUP, defaults={'models': {'chat': self.model()}, 'instructions': 'Name each source.'})
        window, _tab = self.opens()
        for response, after in (('keep', ('test', 'Mine.')), ('use', ('zeta', 'Name each source.'))):
            with self.subTest(response=response):
                tab = window.new_chat_tab()
                self.tabs.append(tab)
                self.settles(tab)
                tab.options_panel.system_prompt_entry.set_text('Mine.')
                self.assertTrue(tab.draft.chosen)
                tab.chat_input.entry.restore_draft('My words.')
                tab.draft.changed()
                self.move(window, tab, project)
                heading, body = self.asks(tab, response)
                self.assertEqual(heading, _('Use the settings of “{project}”?').format(project=MARKUP))
                self.assertEqual(body.split('\n'), [_('This would replace:'), _('The model'), _('The instructions'), '',
                                                    _('The message and what is attached stay as they are.')])
                self.settles(tab)
                self.assertEqual((self.chosen(tab), tab.options_panel.system_prompt_entry.get_text(), tab.draft.read()['text'],
                                  tab.draft.project_id), (*after, 'My words.', project))

    def test_a_written_agent_s_tab_is_asked_of_the_move_first_and_of_the_settings_after(self):
        project = self.put('Full', ['Manuals'], defaults={'agent': self.agent(target=self.model(), tools=['kit_read'])})
        other = self.put('Other', defaults={'agent': self.agent(tools=['kit_write'])})
        window, _tab = self.opens()
        tab = self.settles(self.opened(window.new_agent_tab()))
        self.show_panel(tab, 'tools')
        tab.agent_switches.switch.set_active(False)
        tab.chat_input.entry.restore_draft('My task.')
        tab.draft.changed()
        self.move(window, tab, project)
        self.assertEqual(self.answer(window, 'move')[1], [USES.format('Full')])  # not that its settings stay
        body = self.asks(tab, 'use')[1]
        self.assertIn('\n'.join((_('The agent with its settings'), _('The model'))), body)
        self.settles(tab)
        self.assertEqual((self.chosen(tab), tab._offered(), tab.draft.chosen), ('zeta', ['kit_read'], False))
        self.move(window, tab, other)  # to a second: its own are put in unasked, as nothing was changed since
        pump_until(lambda: tab._offered() == ['kit_write'], timeout=WAIT)
        self.assertEqual(window.moves.dialogs, [])  # with neither tool may it search collections: a move changes nothing of its runs
        self.settles(tab)
        self.move(window, tab, None)  # and leaving puts nothing back
        pump_until(lambda: tab.draft.project_id is None, timeout=WAIT)
        self.assertEqual(tab._offered(), ['kit_write'])

    def test_a_session_that_has_run_takes_nothing(self):
        project = self.put('Garden', defaults={'models': {'chat': self.model()}, 'instructions': 'Name each source.'})
        window, _tab = self.opens()
        tab = window.new_chat_tab()
        self.tabs.append(tab)
        self.settles(tab)
        self.write(tab, 'Hello')
        session = self.begins(tab)
        self.move(window, tab, project)
        self.in_project(session, project)
        self.toast(window, 'Moved to Garden')
        self.assertEqual((self.chosen(tab), tab.options_panel.system_prompt_entry.get_text()), ('test', ''))

    def test_a_project_with_nothing_to_give_asks_and_changes_nothing(self):
        project = self.put('Bare')
        window, _tab = self.opens()
        tab = self.settles(self.opened(window.new_agent_tab()))
        self.show_panel(tab, 'tools')
        tab.agent_switches.switch.set_active(False)
        offered = tab._offered()
        self.move(window, tab, project)
        self.toast(window, 'Moved to Bare')
        self.assertEqual((tab._offered(), tab.project.giving.question, tab.project.giving.taking), (offered, None, False))

    def test_a_draft_is_kept_with_whether_a_setting_was_changed(self):
        window, _tab = self.opens()
        for changed in (False, True):
            tab = window.new_chat_tab()
            self.tabs.append(tab)
            self.settles(tab)
            if changed:
                tab.options_panel.system_prompt_entry.set_text('Mine.')
            tab.chat_input.entry.restore_draft('Words')
            tab.draft.changed()
            self.kept(tab, None, 'Words')
            draft, section = tab.draft.id, window.section_of(tab)
            section.tab_view.close_page(section.tab_view.get_page(tab))
            pump_until(lambda: window.section_of(tab) is None and self.context.services.idle, timeout=WAIT)
            pump_until(lambda: draft in window.draft_rows, timeout=WAIT)
            window.open_draft(draft)
            again = self.settles(self.taken_tab(window, 'chat'))
            self.assertEqual((again.draft.id, again.draft.chosen), (draft, changed))
            again.chat_input.entry.restore_draft('Words since')
            again.draft.changed()
            self.kept(again, None, 'Words since')
            self.assertEqual(self.engine.get_draft({'id': draft})['settings'].get('asOpened'), None if changed else True)
            self.assertEqual(again.options_panel.system_prompt_entry.get_text(), 'Mine.' if changed else '')

    # Saving, and the page.

    def test_each_kind_saves_its_own_part_and_asks_where_there_is_one(self):
        project = self.put(MARKUP)
        window, _tab = self.opens()
        saves = _('Saved as the default of “{project}”').format(project=MARKUP)
        for mode, model in (('decision', 'blind'), ('image', 'painter'), ('chat', 'zeta'), ('agent', 'zeta')):
            with self.subTest(mode=mode):
                tab = self.new(window, mode, project)
                if mode == 'chat':
                    tab.chat_input.select_model(model)
                else:
                    tab.picker.input.select_model(model)
                self.settles(tab)
                self.save(tab)
                self.said(window, saves)
                found = self.defaults(project)
                kept = found['agent']['document']['target'] if mode == 'agent' else found['models'][mode]
                self.assertEqual((kept['hostId'], kept['model'], kept['hostType']), (self.host, model, 'ollama'))
                self.save(tab)
                pump_until(lambda: tab.project.giving.question is not None and tab.project.giving.question.get_mapped(), timeout=WAIT)
                question = tab.project.giving.question
                self.assertIn(MARKUP, question.get_heading())
                if mode != 'agent':
                    self.assertIn(model, question.get_body())
                self.ended(question, 'cancel')
                self.assertEqual(self.defaults(project), found)
        # Replace, pressed; and then where another window changed it as the question was open.
        tab.picker.input.select_model('test')
        self.settles(tab)
        for changed in (False, True):
            self.save(tab)
            pump_until(lambda: tab.project.giving.question is not None and tab.project.giving.question.get_mapped(), timeout=WAIT)
            if changed:
                self.engine.put_project({'id': project, 'defaults': {'agent': self.agent(target=self.model('theirs'))}})
            self.ended(tab.project.giving.question, 'replace')
            self.said(window, _('This default was changed in another window meanwhile. Save again to replace it.') if changed else saves)
            # The model shown is the role's, which an agent that names none has.
            target = self.defaults(project)['agent']['document'].get('target') or {}
            self.assertEqual(target.get('model'), 'theirs' if changed else None)
        with patch.object(Giving, 'savable', return_value=True):  # archived as the menu was open
            self.engine.put_project({'id': project, 'archived': True})
            tab.project.giving.save()
            self.said(window, _('The project {name} is archived. Make it active again first.').format(name=MARKUP))
        self.assertEqual(sorted(found), ['agent', 'models'])

    def save(self, tab):
        words = _('Save as Project Defaults')
        if tab.mode in ('decision', 'image'):
            self.press(tab.project.button, words)
            return
        button = tab.project.giving.entry
        pump_until(lambda: button.get_visible() and button.get_sensitive(), timeout=WAIT)
        self.click(button)

    def test_a_tab_in_no_project_or_in_an_archived_one_has_no_such_entry(self):
        project = self.put('Garden')
        window, tab = self.opens()
        self.assertFalse(tab.project.giving.entry.get_visible())
        tab = self.new(window, 'chat', project)
        self.assertTrue(tab.project.giving.entry.get_visible())
        self.engine.put_project({'id': project, 'archived': True})
        pump_until(lambda: not tab.project.giving.entry.get_visible(), timeout=WAIT)

    def rows(self, page):
        return {row.get_title(): row for row in find(page.defaults, Adw.ActionRow)}

    def test_the_page_says_each_default_clears_one_and_edits_the_instructions(self):
        project = self.put('Garden', defaults={'agent': self.agent(target=self.model(), tools=['read']),
                                               'models': {'chat': self.model(MARKUP)}})
        window, _tab = self.opens()
        page = window.projects_view.page
        window.open_project(project)
        host = window.context.directory.host(self.host)['name']
        agent = ngettext('Agent: {name}, with {n} change', 'Agent: {name}, with {n} changes', 2).format(name=_('Agent'), n=2)
        chat = _('Model for chats: {model} on {host}').format(model=MARKUP, host=host)
        none = _('Instructions: none')
        pump_until(lambda: set(self.rows(page)) == {agent, chat, none}, timeout=WAIT)
        self.assertFalse(any(row.get_use_markup() for row in self.rows(page).values()))
        self.button_of(self.rows(page)[agent]).emit('clicked')
        pump_until(lambda: set(self.rows(page)) == {chat, none}, timeout=WAIT)
        self.assertEqual(sorted(self.defaults(project)), ['models'])
        self.button_of(self.rows(page)[none]).emit('clicked')
        pump_until(lambda: any(isinstance(each, InstructionsDialog) and each.get_mapped() for each in self.dialogs(window)),
                   timeout=WAIT)
        dialog = next(each for each in self.dialogs(window) if isinstance(each, InstructionsDialog))
        dialog.field.get_buffer().set_text('é' * 4097)
        self.assertIn('8,194', dialog.count.get_text())
        dialog.save_button.emit('clicked')
        pump_until(lambda: dialog.notice.get_visible() and not dialog.busy, timeout=WAIT)
        self.assertNotIn('instructions', self.defaults(project))
        self.engine.put_project({'id': project, 'defaults': {'models': {'image': self.model('painter')}}})  # another window's
        self.engine.put_project({'id': project, 'defaults': {'instructions': 'Theirs.'}})
        dialog.field.get_buffer().set_text('Name each source.')
        dialog.save_button.emit('clicked')
        pump_until(lambda: not dialog.busy and dialog.notice.get_text() == _(
            'This default was changed in another window meanwhile. Save again to replace it.'), timeout=WAIT)
        self.assertEqual(self.defaults(project)['instructions'], 'Theirs.')
        dialog.save_button.emit('clicked')
        pump_until(lambda: dialog.closed, timeout=WAIT)
        found = self.defaults(project)
        self.assertEqual((found['instructions'], sorted(found['models'])), ('Name each source.', ['chat', 'image']))
        pump_until(lambda: _('Instructions: {text}').format(text='Name each source.') in self.rows(page), timeout=WAIT)

        long = 'word ' * 1600
        self.engine.put_project({'id': project, 'defaults': {'instructions': long}})
        cut = _('Instructions: {text}').format(text=long[:MOST_SHOWN].rstrip() + '…')
        pump_until(lambda: cut in self.rows(page), timeout=WAIT)
        self.assertEqual(self.rows(page)[cut].get_title_lines(), 1)

    @staticmethod
    def button_of(row):
        button, = find(row, Gtk.Button)
        return button

    @staticmethod
    def dialogs(window):
        return [window.get_visible_dialog()] if window.get_visible_dialog() is not None else []


if __name__ == '__main__':
    unittest.main()
