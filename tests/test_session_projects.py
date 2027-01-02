"""A tab's project and moving a session (step 23, WP-434, `widgets.project_button`, `widgets.session_moves`), from a real window
over a real engine, the host's answers scripted (no model is called): New on a project's page and New Session in Project, for each
kind, whose draft keeps the project, over another window too, and whose first message makes the session in it; Move to Project…
from a row's menu and from the tab, with the question where it changes an agent's next runs and with a toast and Undo where it
changes nothing, while a run works and while the first message is on its way; a move by another client, a project deleted and one
archived meanwhile; what has no button; and the button's width, its words and the keyboard. Needs a display."""
from gettext import gettext as _
import threading
import time
import unittest
from unittest.mock import patch

from gi.repository import Adw, Gdk, GLib, Gtk

import test_decision_view
import test_image_view
from provider_fixture import provider_patch
from src.engine import names
from src.engine import records as rec
from src.engine.errors import DraftConflictError
from src.providers import OllamaProvider
from src.widgets import other_sessions
from src.widgets.project_button import ProjectButton
from src.widgets.project_dialogs import ProjectDialog
from src.widgets.project_page import delete_words
from src.widgets.session_moves import MoveDialog, sentences
from test_agent_view import AgentCase, made, strings
from test_chat_view import answer, calls, find
from test_project_store import add_collection
from test_session_state_views import Held
from test_ui import pump_until, wait_for_model

WAIT = 15
MARKUP = '<b>&amp; “all”</b>'
KEEPS = 'This session keeps its folders, model, tools and instructions.'
USES = 'Its next runs use the collections of {}.'
NO_LONGER = 'Its next runs no longer use the collections of {}.'
SENT = 'Its next runs are sent the notes of {}.'
NOT_SENT = 'Its next runs are no longer sent the notes of {}.'
RULES = 'Its next runs go by the approval rules of {}.'
NO_RULES = 'Its next runs no longer go by the approval rules of {}.'
PLANS = 'Its next runs are told of the plans of {}.'
NO_PLANS = 'Its next runs are no longer told of the plans of {}.'
STAYS = 'What was said and read of it stays in the conversation. Start a new session to leave that behind.'
GOES_ON = 'The run under way goes on with what it began with.'
HORIZONTAL = Gtk.Orientation.HORIZONTAL


class SentenceTests(unittest.TestCase):
    def test_each_sentence_is_there_only_where_it_is_true(self):
        full, other, bare = ({'id': name, 'name': name, 'collections': count} for name, count in (('Full', 2), ('Other', 1), ('Bare', 0)))
        for old, new, unfinished, said in (
                (None, full, False, [KEEPS, USES.format('Full')]),
                (full, None, False, [KEEPS, NO_LONGER.format('Full')]),
                (full, other, True, [KEEPS, USES.format('Other'), NO_LONGER.format('Full'), GOES_ON]),
                (bare, full, True, [KEEPS, USES.format('Full'), GOES_ON]),
                (full, bare, False, [KEEPS, NO_LONGER.format('Full')]),
                (bare, None, True, []), (None, bare, False, [])):
            for kind, expected in (('agent', said), ('chat', []), ('decision', []), ('image', [])):
                with self.subTest(old=old, new=new, kind=kind):
                    effects = {'kind': kind, 'from': old, 'to': new, 'unfinished': unfinished}
                    found = sentences({**effects, 'searches': kind == 'agent'})
                    self.assertEqual(sentences({**effects, 'searches': False}), [])  # an agent that searches none is told of none
                    self.assertEqual(sorted(found), sorted(expected))
                    self.assertEqual(found[:1], expected[:1])
        # An agent with memory is told of the notes too, of a side that has some (WP-438); one without, and a chat, never.
        noted, none = ({'id': name, 'name': name, 'collections': 0, 'notes': count} for name, count in (('Noted', 3), ('None', 0)))
        for old, new, expected in ((None, noted, [KEEPS, SENT.format('Noted')]), (noted, none, [KEEPS, NOT_SENT.format('Noted')]),
                                   (none, None, []), ({**noted, 'name': 'Old'}, noted, [KEEPS, SENT.format('Noted'),
                                                                                        NOT_SENT.format('Old')])):
            with self.subTest(old=old, new=new):
                effects = {'kind': 'agent', 'from': old, 'to': new, 'unfinished': False, 'searches': False}
                self.assertEqual(sentences({**effects, 'remembers': True}), expected)
                self.assertEqual(sentences({**effects, 'remembers': False}), [])
                self.assertEqual(sentences({**effects, 'kind': 'chat', 'remembers': True}), [])
        # An agent's session, a recipe's too, and a chat are told of each side's approval rules, of whichever has some; no other kind is.
        ruled, bare = ({'id': name, 'name': name, 'collections': 0, 'notes': 0, 'rules': count} for name, count in (('Ruled', 2), ('Bare', 0)))
        for old, new, expected in ((None, ruled, [KEEPS, RULES.format('Ruled')]), (ruled, bare, [KEEPS, NO_RULES.format('Ruled')]),
                                   (ruled, {**ruled, 'name': 'New'}, [KEEPS, RULES.format('New'), NO_RULES.format('Ruled')]),
                                   (bare, None, []), (None, bare, [])):
            for kind in ('agent', 'chat', 'decision', 'image'):
                with self.subTest(old=old, new=new, kind=kind):
                    effects = {'kind': kind, 'from': old, 'to': new, 'unfinished': False, 'searches': False, 'remembers': False}
                    # A chat goes by the rules too, and is told of them alone.
                    self.assertEqual(sentences(effects), {'agent': expected, 'chat': expected[1:]}.get(kind, []))
                    self.assertEqual(sentences({**effects, 'unfinished': True})[-1:], [GOES_ON] if expected and kind in ('agent', 'chat') else [])
        # An agent that is told of plans is told of each side's that are not finished (WP-467), also one that works on none itself; no other is.
        planned, bare = ({'id': name, 'name': name, 'plans': count} for name, count in (('Planned', 2), ('Bare', 0)))
        for old, new, expected in ((None, planned, [KEEPS, PLANS.format('Planned')]), (planned, bare, [KEEPS, NO_PLANS.format('Planned')]),
                                   ({**planned, 'name': MARKUP}, planned, [KEEPS, PLANS.format('Planned'), NO_PLANS.format(MARKUP)]), (bare, None, []), (None, bare, [])):
            for kind in ('agent', 'chat', 'decision', 'image'):
                with self.subTest(old=old, new=new, kind=kind):
                    effects = {'kind': kind, 'from': old, 'to': new, 'unfinished': False}
                    self.assertEqual(sentences({**effects, 'toldOfPlans': True}), expected if kind == 'agent' else [])
                    self.assertEqual(sentences({**effects, 'toldOfPlans': False}), [])
        # A member that is not given says nothing.
        self.assertEqual(sentences({'kind': 'agent', 'from': {'id': 'a', 'name': 'A'}, 'to': {'id': 'b', 'name': 'B'}}), [])

    def test_a_session_that_works_on_a_plan_is_said_to_work_on_none_and_a_deletion_counts_the_plans(self):
        """WP-465."""
        said = 'It works on the project plan <b>A & b</b> now, and will work on none.'
        effects = {'from': {'id': 'a', 'name': 'A'}, 'to': None, 'plan': {'id': 'p', 'number': 1, 'name': '<b>A & b</b>'}}
        self.assertEqual(sentences({**effects, 'kind': 'agent'}), [KEEPS, said])
        self.assertEqual(sentences({**effects, 'kind': 'agent', 'unfinished': True}), [KEEPS, said, GOES_ON])
        self.assertEqual(sentences({**effects, 'kind': 'chat'}), [said])
        # Where its next run is told of plans and a run was given this one, what is sent no more and what stays (WP-467).
        told = {**effects, 'kind': 'agent', 'toldOfPlans': True, 'planWasGiven': True}
        self.assertEqual(sentences(told), [KEEPS, f'The plan “<b>A & b</b>” is no longer sent. {STAYS}'])
        self.assertEqual(sentences({**told, 'unfinished': True}), [KEEPS, f'From its next run on, the plan “<b>A & b</b>” is no longer sent. {STAYS}', GOES_ON])
        for missing in ('toldOfPlans', 'planWasGiven'):
            self.assertEqual(sentences({**told, missing: False}), [KEEPS, said])
            self.assertEqual(sentences({**told, missing: False, 'unfinished': True}), [KEEPS, said, GOES_ON])
        self.assertEqual(sentences({**told, 'kind': 'chat'}), [said])
        for count, words in ((0, []), (1, ['Its 1 plan is deleted with it.']), (2, ['Its 2 plans are deleted with it.'])):
            self.assertEqual(delete_words({'name': 'A', 'counts': {'plans': count}}).split('\n')[1:], words)
            self.assertEqual(delete_words({'name': 'A', 'counts': {'diagrams': count}}).split('\n')[1:], [each.replace('plan', 'diagram') for each in words])  # WP-468


class ProjectWindowCase(Held, AgentCase):
    """A window over an engine with projects, each section's provider scripted."""
    def setUp(self):
        super().setUp()
        self.stack.enter_context(patch.object(OllamaProvider, 'capabilities', test_image_view.IMAGING))
        self.stack.enter_context(provider_patch('list_image_models', return_value=test_image_view.MODELS))
        self.stack.enter_context(provider_patch('generate_image', return_value=test_image_view.ANSWER))
        self.stack.enter_context(provider_patch('list_decision_models', return_value=test_decision_view.MODELS))
        self.stack.enter_context(provider_patch('decide', return_value=test_decision_view.ANSWER))
        self.engine = self.runtime.engine

    # Helpers.

    def put(self, name, collections=(), **fields):
        for collection in collections:
            add_collection(self.storage.db, collection)
        return self.engine.put_project({'name': name, **({'collectionIds': list(collections)} if collections else {}),
                                        **fields})['project']['id']

    def opens(self):
        self.context.directory.load()
        window, tab = self.window()
        opening = patch.object(other_sessions, 'open_session', window.open_session)
        opening.start()
        self.addCleanup(opening.stop)
        self.named(window)
        return window, tab

    def named(self, window):
        """The window's directory has the projects as the engine does."""
        directory = window.context.directory
        rows = [(row['id'], row['name'], row['archivedAt'] is None) for row in self.engine.list_projects()['projects']]
        directory.reload_projects()
        pump_until(lambda: not directory.projects_due and [
            (row['id'], row['name'], row['archivedAt'] is None) for row in directory.projects] == rows, timeout=WAIT)

    def taken(self, window, mode):
        """The tab in view, once it is one of this mode and has its models."""
        def tab():
            page = window.visible_section() and window.visible_section().tab_view.get_selected_page()
            return page.get_child() if page else None
        pump_until(lambda: getattr(tab(), 'mode', None) == mode and tab() not in (*self.tabs, *self.agents), timeout=WAIT)
        found = tab()
        if mode == 'agent':
            self.agents.append(found)
            if found.recipe is None:
                self.agents.pop()
                self.opened(found)
        else:
            self.tabs.append(found)
            if mode == 'chat':
                wait_for_model(found)
            elif mode in ('decision', 'image'):
                pump_until(lambda: found.picker.input.get_selected_model() is not None, timeout=WAIT)
        return found

    def entries(self, button):
        """The buttons of a menu, by their words, once it is opened as the person opens it."""
        pump_until(lambda: button.get_mapped() and button.get_sensitive(), timeout=WAIT)
        button.popup()

        def found():
            return {each.get_property('text'): each for each in find(button.get_popover(), Gtk.Widget)
                    if type(each).__gtype__.name == 'GtkModelButton' and each.get_mapped()}
        pump_until(lambda: bool(found()), timeout=WAIT)
        return found()

    def press(self, button, words):
        entry = self.entries(button)[words]
        self.assertTrue(entry.get_sensitive())
        entry.emit('clicked')

    def says(self, tab, name, tooltip=None):
        button = tab.project
        pump_until(lambda: button.label.get_text() == name and button.label.get_visible() == bool(name)
                   and button.button.get_tooltip_text() == (tooltip or name or _('No project')), timeout=WAIT)
        self.assertFalse(button.label.get_use_markup())
        self.assertTrue(Gtk.test_accessible_has_property(button.inner, Gtk.AccessibleProperty.LABEL))

    def dialog(self, window, kind):
        pump_until(lambda: any(isinstance(each, kind) and each.get_mapped() for each in window.moves.dialogs), timeout=WAIT)
        return next(each for each in window.moves.dialogs if isinstance(each, kind))

    def choose(self, window, project_id):
        """The row of the project, or of none, pressed in the dialog."""
        dialog = self.dialog(window, MoveDialog)
        dialog.rows[project_id].activate()
        pump_until(lambda: dialog not in window.moves.dialogs, timeout=WAIT)

    def answer(self, window, response):
        question = self.dialog(window, Adw.AlertDialog)
        found = question.get_heading(), question.get_body().split('\n')
        self.assertFalse(question.get_heading_use_markup() or question.get_body_use_markup())
        question.set_close_response(response)
        question.force_close()
        return found

    def toast(self, window, words, button=True):
        """The toast that says `words`, in plain text; its Undo, where it has one."""
        def shown():  # one that goes stays drawn for a moment beside the next
            toasts = [each for each in find(window.toast_overlay, Gtk.Widget)
                      if type(each).__gtype__.name == 'AdwToastWidget' and each.get_mapped()]
            return toasts if len(toasts) == 1 and words in [label.get_text() for label in find(toasts[0], Gtk.Label)] else []
        pump_until(lambda: bool(shown()), timeout=WAIT)
        return next((each for each in find(shown()[0], Gtk.Button) if each.get_label() == _('Undo')), None) if button else None

    def project_of(self, session_id):
        return self.engine.get_session({'contextId': session_id})['projectId']

    def in_project(self, session_id, project_id):
        pump_until(lambda: self.project_of(session_id) == project_id, timeout=WAIT)

    def runs_in(self, session_id):
        with self.storage.db._get_conn() as conn:
            return [row[0] for row in conn.execute('SELECT project_id FROM runs WHERE session_id=? ORDER BY ordinal', (session_id,))]

    def write(self, tab, words):
        if tab.mode == 'agent':
            tab.switches.files_switch.set_active(False)
            tab.agent_switches.switch.set_active(False)
        if tab.mode == 'decision':
            tab.form.load(test_decision_view.QUESTIONS)
        tab.chat_input.entry.restore_draft(words)
        tab.draft.changed()

    def kept(self, tab, project_id, words):
        """The tab's draft is kept with these words, in the project."""
        def found():
            draft = self.engine.get_draft({'id': tab.draft.id})
            return draft is not None and (draft['text'], draft['projectId']) == (words, project_id)
        pump_until(found, timeout=WAIT)

    def begins(self, tab):
        """The tab's first message sent, and its run ended; its session."""
        self.click({'chat': lambda: tab.chat_input.send_button}.get(tab.mode, lambda: tab.run_button)())
        pump_until(lambda: tab.strategy.chat_id is not None and tab.request is None, timeout=WAIT)
        pump_until(lambda: self.engine.idle and self.context.services.idle, timeout=WAIT)
        return tab.strategy.chat_id

    def turn(self, tab, words, *replies):
        """The next turn of a chat's tab, the host answering with `replies`, once it ended or waits: (its session, its state, the
        events of the run as text)."""
        left = list(replies)
        self.chat.side_effect = lambda **kwargs: (left.pop(0) if left else answer('Done.'))(**kwargs)
        before = self.newest_run(tab)[0]
        self.write(tab, words)
        self.click(tab.chat_input.send_button)
        pump_until(lambda: self.newest_run(tab)[0] > before and self.newest_run(tab)[1] in (*rec.TERMINAL, *rec.WAITING)
                   and self.context.services.idle, timeout=WAIT)
        session, (ordinal, state) = tab.strategy.chat_id, self.newest_run(tab)
        with self.storage.db._get_conn() as conn:
            events = conn.execute('SELECT event FROM run_events WHERE session_id=? AND ordinal=?', (session, ordinal)).fetchall()
        return session, state, ' '.join(row[0] for row in events)

    def newest_run(self, tab):
        with self.storage.db._get_conn() as conn:
            row = conn.execute('SELECT ordinal, state FROM runs WHERE session_id=? ORDER BY ordinal DESC LIMIT 1',
                               (tab.strategy.chat_id,)).fetchone()
        return tuple(row) if row else (0, None)

    def sessions(self, *kinds, project=None):
        """Ended sessions of these kinds, in the project; their ids."""
        self.addCleanup(self.forget_rows)
        return [self.row(names.SESSION_FINISHED, kind, project) for kind in kinds]

    def forget_rows(self):
        with self.storage.db._get_conn() as conn:
            conn.execute("DELETE FROM runs WHERE request='{}'")
            conn.commit()

    def listed(self, window, session_id):
        pump_until(lambda: session_id in window.chat_rows, timeout=WAIT)
        return window.chat_rows[session_id]

    def act(self, window, action, value):
        """An entry of a row's menu, which has it, chosen."""
        rows = window.chat_rows if action.startswith('history') else window.draft_rows
        window._setup_sidebar_menu(None, rows[value])
        menu = window._sidebar_menu
        entries = {menu.get_item_attribute_value(at, 'label', None).get_string():
                   menu.get_item_attribute_value(at, 'action', None).get_string() for at in range(menu.get_n_items())}
        self.assertEqual(entries[_('Move to Project…')], 'win.' + action)
        window.lookup_action(action).activate(GLib.Variant('s', value))


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class SessionProjectTests(ProjectWindowCase):
    # A new session in a project.

    def test_new_on_the_page_and_in_a_tab_starts_each_kind_in_the_project(self):
        garden = self.put('Garden house')
        window, _tab = self.opens()
        page = window.projects_view.page
        for mode, words in (('chat', _('New Chat')), ('decision', _('New Decision')), ('image', _('New Image')),
                            ('agent', _('New Agent'))):
            with self.subTest(mode=mode):
                window.open_project(garden)
                pump_until(lambda: page.project_id == garden and page.new_button.get_mapped(), timeout=WAIT)
                self.assertEqual(set(self.entries(page.new_button)), {_('New Chat'), _('New Decision'), _('New Image'), _('New Agent')})
                self.press(page.new_button, words)
                first = self.taken(window, mode)
                self.says(first, 'Garden house')
                self.press(first.project.button, _('New Session in Project'))
                tab = self.taken(window, mode)
                self.says(tab, 'Garden house')
                self.assertIsNone(tab.strategy.chat_id)
                self.write(tab, 'Some words')
                self.kept(tab, garden, 'Some words')
                self.write(tab, 'Other words')
                self.kept(tab, garden, 'Other words')
                session = self.begins(tab)
                self.assertEqual((self.project_of(session), self.runs_in(session)), (garden, [garden]))
                self.says(tab, 'Garden house')
        self.press(tab.project.button, _('Open Project'))
        pump_until(lambda: window.section_stack.get_visible_child_name() == 'projects', timeout=WAIT)
        self.assertEqual(window.projects_view.selected, garden)

    def test_a_draft_opened_in_another_window_is_in_its_project_and_its_first_message_begins_there(self):
        garden = self.put('Garden house')
        window, _tab = self.opens()
        for mode in ('chat', 'decision', 'image', 'agent'):
            window.new_in_project(mode, garden)
            tab = self.taken(window, mode)
            self.write(tab, 'From before')
            self.kept(tab, garden, 'From before')
        window, _tab = self.opens()
        for mode in ('chat', 'decision', 'image', 'agent'):
            with self.subTest(mode=mode):
                draft, = [row['id'] for row in self.engine.list_drafts()['drafts'] if row['mode'] == mode]
                pump_until(lambda: draft in window.draft_rows, timeout=WAIT)
                window.open_draft(draft)
                tab = self.taken(window, mode)
                self.says(tab, 'Garden house')
                self.write(tab, 'And after')
                self.kept(tab, garden, 'And after')
                self.assertEqual(self.project_of(self.begins(tab)), garden)

    def two_models(self):
        window, _tab = self.opens()
        self.stack.enter_context(provider_patch('list_models', return_value=['test', 'other']))
        self.runtime.context.services.catalog.invalidate()
        window.context.directory.forget_models()
        return window

    def compared(self, window, mode, project):
        """A comparison or a conversation made in the project and run to its end."""
        window.new_in_project(mode, project)
        tab = self.taken(window, mode)
        self.says(tab, 'Garden house')
        targets = tab.targets
        pump_until(lambda: all('other' in strings(each.input.model_dropdown) for each in targets), timeout=WAIT)
        for target, model in zip(targets, ('test', 'other')):
            target.input.select_model(model)
        pump_until(lambda: all(each.input.get_selected_model() and not each.input.capabilities_loading for each in targets),
                   timeout=WAIT)
        tab.chat_input.entry.restore_draft('Go')
        self.click(tab.chat_input.send_button)
        pump_until(lambda: tab.strategy.chat_id is not None or tab.error, timeout=WAIT)
        self.assertEqual(tab.error, '')
        pump_until(lambda: tab.request is None and self.engine.idle, timeout=WAIT)
        return tab

    def again(self, mode):
        """Run Again carries the project, and no project where it is archived since."""
        garden = self.put('Garden house')
        window = self.two_models()
        tab = self.compared(window, mode, garden)
        self.click(tab.again_button)
        self.says(self.taken(window, mode), 'Garden house')
        self.engine.put_project({'id': garden, 'archived': True})
        self.named(window)
        window.select_tab(tab)
        self.click(tab.again_button)
        self.says(self.taken(window, mode), '')

    def test_a_comparison_run_again_is_in_the_project(self):
        self.again('comparison')

    def test_a_conversation_run_again_is_in_the_project(self):
        self.again('conversation')

    def test_a_step_opened_from_an_agent_s_tab_is_in_its_project(self):
        garden = self.put('Garden house')
        window, _tab = self.opens()
        window.new_in_project('agent', garden)
        agent = self.taken(window, 'agent')
        for mode, settings in (('chat', {}), ('decision', {}), ('image', {'options': {}})):
            with self.subTest(mode=mode):
                agent._open_draft(mode, dict(text='Sum it up', settings=settings))
                self.says(self.taken(window, mode), 'Garden house')
        self.assertEqual(self.engine.list_drafts()['drafts'], [])
        self.engine.put_project({'id': garden, 'archived': True})
        self.named(window)
        window.select_tab(agent)
        agent._open_draft('chat', dict(text='Sum it up', settings={}))
        self.says(self.taken(window, 'chat'), '')

    def test_a_comparison_a_conversation_and_a_recipe_have_the_button_and_begin_in_the_project(self):
        garden = self.put('Garden house')
        recipe = self.engine.put_recipe({'document': {'format': 1, 'name': 'Sum', 'prompt': 'Sum it up.'}})['recipe']['id']
        host = self.storage.get_all_hosts()[0]
        self.engine.set_role({'name': 'orchestrator', 'hostId': host['id'], 'model': 'test'})
        window = self.two_models()
        for mode in ('comparison', 'conversation'):
            tab = self.compared(window, mode, garden)
            session = tab.strategy.chat_id
            self.assertEqual((self.project_of(session), self.runs_in(session)), (garden, [garden]))
            self.assertTrue(tab.project.button.get_mapped())
        window.recipes.run(recipe, garden)
        first = self.taken(window, 'agent')
        self.says(first, 'Garden house')
        self.press(first.project.button, _('New Session in Project'))
        tab = self.taken(window, 'agent')
        self.assertEqual((tab.recipe['id'], tab.project.project_id), (recipe, garden))
        self.click(tab.run_button)
        pump_until(lambda: tab.strategy.chat_id is not None, timeout=WAIT)
        self.assertEqual(self.project_of(tab.strategy.chat_id), garden)

    # A session moved.

    def test_an_agent_s_session_is_moved_once_the_question_is_answered(self):
        full, garden = self.put(MARKUP, ['Manuals']), self.put('Garden house')
        session, = self.sessions('agent', project=garden)
        window, _tab = self.opens()
        tab = self.reopen(window, session)
        self.says(tab, 'Garden house')
        self.press(tab.project.button, _('Move to Project…'))
        self.choose(window, full)
        self.assertEqual(self.answer(window, 'cancel'), (f'Move to {MARKUP}?', [KEEPS, USES.format(MARKUP)]))
        pump_until(lambda: self.context.services.idle, timeout=WAIT)
        self.assertEqual(self.project_of(session), garden)
        self.press(tab.project.button, _('Move to Project…'))
        self.choose(window, full)
        self.answer(window, 'move')
        self.says(tab, MARKUP)
        self.in_project(session, full)
        self.press(tab.project.button, _('Remove from Project'))
        self.assertEqual(self.answer(window, 'move'), (f'Remove from {MARKUP}?', [KEEPS, NO_LONGER.format(MARKUP)]))
        self.says(tab, '')
        self.in_project(session, None)
        self.assertEqual(set(self.entries(tab.project.button)), {_('Move to Project…')})

    def test_a_chat_moved_from_its_row_is_moved_at_once_and_undo_puts_it_back(self):
        full, garden = self.put('Full', ['Manuals']), self.put(MARKUP)
        chat, decision, image, agent = self.sessions('chat', 'decision', 'image', 'agent', project=garden)
        window, _tab = self.opens()
        for session in (chat, decision, image):  # each in the sidebar of its own section; a project's collections change nothing
            with self.subTest(session=session):
                self.listed(window, session)
                self.act(window, 'history_move', session)
                self.choose(window, full)
                self.toast(window, 'Moved to Full')
                self.in_project(session, full)
                pump_until(lambda: window.chat_rows[session].project_id == full, timeout=WAIT)
                self.assertEqual([each for each in window.moves.dialogs], [])
                window.toast_overlay.dismiss_all()
                pump_until(lambda: not any(label.get_text() == 'Moved to Full' and label.get_mapped()
                                           for label in find(window.toast_overlay, Gtk.Label)), timeout=WAIT)
        self.act(window, 'history_move', chat)
        self.choose(window, None)
        undo = self.toast(window, 'Removed from Full')
        self.in_project(chat, None)
        self.click(undo)
        self.in_project(chat, full)
        self.listed(window, agent)
        self.act(window, 'history_move', agent)  # to one with none: nothing changes for an agent either
        self.choose(window, None)
        self.toast(window, f'Removed from {MARKUP}')
        self.in_project(agent, None)

    def test_a_move_by_another_client_and_a_deletion_show_in_the_open_tab(self):
        one, two = self.put('One'), self.put('Two')
        session, = self.sessions('chat', project=one)
        window, unsent = self.opens()
        unsent.project.put(two)
        self.type(unsent, 'Not sent')
        self.kept(unsent, two, 'Not sent')
        window.open_session(session)
        tab = self.taken(window, 'chat')
        self.says(tab, 'One')
        self.engine.update_session({'contextId': session, 'projectId': two})
        self.says(tab, 'Two')
        self.engine.put_project({'id': two, 'name': 'Second', 'archived': True})
        self.says(tab, 'Second', '{project} (archived)'.format(project='Second'))
        self.assertFalse(self.entries(tab.project.button)[_('New Session in Project')].get_sensitive())
        self.assertTrue(self.entries(tab.project.button)[_('Open Project')].get_sensitive())
        self.engine.delete_project({'id': two})
        self.says(tab, '')
        self.says(unsent, '')
        self.kept(unsent, None, 'Not sent')

    def test_a_session_moved_while_it_works_keeps_the_run_where_it_began(self):
        one, two = self.put('One'), self.put('Two', ['Manuals'])
        window, _tab = self.opens()
        window.new_in_project('agent', one)
        tab = self.taken(window, 'agent')
        go = self.holding()
        self.write(tab, 'Go')
        self.click(tab.run_button)
        self.status(tab, 'running')
        session = tab.strategy.chat_id
        self.press(tab.project.button, _('Move to Project…'))
        self.choose(window, two)
        self.assertEqual(self.answer(window, 'move'), ('Move to Two?', [KEEPS, USES.format('Two'), GOES_ON]))
        self.says(tab, 'Two')
        self.in_project(session, two)
        go.set()
        self.settled(tab)
        self.chat.side_effect = answer('Again.')
        tab.chat_input.entry.restore_draft('Again')
        tab.draft.changed()
        self.click(tab.run_button)
        pump_until(lambda: len(self.runs_in(session)) == 2, timeout=WAIT)
        self.settled(tab)
        self.assertEqual(self.runs_in(session), [one, two])

    def test_a_tab_moved_while_its_first_message_is_on_its_way_has_its_session_moved(self):
        one, two = self.put('One'), self.put('Two')
        window, _tab = self.opens()
        window.new_in_project('chat', one)
        tab = self.taken(window, 'chat')
        go, send = threading.Event(), tab.engine.send
        self.addCleanup(go.set)

        def held(*args, **kwargs):
            go.wait(WAIT * 2)
            return send(*args, **kwargs)
        with patch.object(tab.engine.current, 'send', held):
            self.type(tab, 'Go')
            self.click(tab.chat_input.send_button)
            window.moves.move(window.moves.of_tab(tab), two)
            self.says(tab, 'Two')
            self.assertIsNone(tab.strategy.chat_id)
            go.set()
            pump_until(lambda: tab.strategy.chat_id is not None, timeout=WAIT)
        self.in_project(tab.strategy.chat_id, two)
        pump_until(lambda: tab.request is None and self.engine.idle, timeout=WAIT)
        self.assertEqual(self.runs_in(tab.strategy.chat_id), [one])
        self.says(tab, 'Two')

    def test_the_first_message_in_a_project_archived_since_is_refused_and_stays_to_be_sent(self):
        garden = self.put('Garden house')
        window, _tab = self.opens()
        window.new_in_project('chat', garden)
        tab = self.taken(window, 'chat')
        self.engine.put_project({'id': garden, 'archived': True})
        self.says(tab, 'Garden house', '{project} (archived)'.format(project='Garden house'))
        self.type(tab, 'Not lost')
        self.click(tab.chat_input.send_button)
        pump_until(lambda: tab.request is None and tab.error == 'The project Garden house is archived. Make it active again first.',
                   timeout=WAIT)
        self.assertEqual((tab.strategy.chat_id, tab.chat_input.entry.read_draft()), (None, 'Not lost'))
        self.assertEqual(self.engine.list_sessions()['sessions'], [])
        self.press(tab.project.button, _('Remove from Project'))
        self.says(tab, '')
        self.assertIsNone(self.project_of(self.begins(tab)))

    # What is gone or archived as it is moved, and Undo.

    def test_what_is_gone_as_the_question_is_open_is_said_and_nothing_is_moved(self):
        one, full, other = self.put('One'), self.put('Full', ['Manuals']), self.put('Other', ['Papers'])
        session, gone = self.sessions('agent', 'agent', project=one)
        window, _tab = self.opens()
        tab = self.reopen(window, session)
        self.press(tab.project.button, _('Move to Project…'))
        self.choose(window, full)
        self.dialog(window, Adw.AlertDialog)
        self.engine.delete_project({'id': full})
        self.answer(window, 'move')
        self.toast(window, 'There is no such project.', button=False)
        self.says(tab, 'One')
        self.assertEqual(self.project_of(session), one)
        self.listed(window, gone)
        self.act(window, 'history_move', gone)
        self.choose(window, other)
        self.dialog(window, Adw.AlertDialog)
        self.engine.delete_session({'contextId': gone})
        self.answer(window, 'move')
        self.toast(window, 'Conversation no longer exists.', button=False)
        self.assertEqual(window.moves.dialogs, [])

    def test_a_closed_draft_is_not_put_in_a_project_archived_as_the_question_is_open_nor_put_back_in_one(self):
        one, two, full = self.put('One'), self.put('Two'), self.put('Full', ['Manuals'])
        self.engine.save_draft({'draft': {'id': 'closed', 'mode': 'agent', 'text': 'Words', 'revision': 1, 'projectId': one}})
        window, _tab = self.opens()
        pump_until(lambda: 'closed' in window.draft_rows, timeout=WAIT)
        self.act(window, 'draft_move', 'closed')
        self.choose(window, full)
        self.dialog(window, Adw.AlertDialog)
        self.engine.put_project({'id': full, 'archived': True})
        self.answer(window, 'move')
        self.toast(window, 'The project Full is archived. Make it active again first.', button=False)
        self.assertEqual(self.engine.get_draft({'id': 'closed'})['projectId'], one)
        window.toast_overlay.dismiss_all()
        self.act(window, 'draft_move', 'closed')
        self.choose(window, two)
        undo = self.toast(window, 'Moved to Two')
        self.engine.put_project({'id': one, 'archived': True})
        self.click(undo)
        self.toast(window, 'The project One is archived. Make it active again first.', button=False)
        self.assertEqual(self.engine.get_draft({'id': 'closed'})['projectId'], two)

    def test_undo_in_a_project_archived_since_is_refused_and_a_newer_move_takes_an_older_undo_away(self):
        one, two, three = self.put('One'), self.put('Two'), self.put('Three')
        session, = self.sessions('chat', project=one)
        window, _tab = self.opens()
        self.listed(window, session)
        for project, words in ((two, 'Moved to Two'), (three, 'Moved to Three')):
            self.act(window, 'history_move', session)
            self.choose(window, project)
            undo = self.toast(window, words)
        self.click(undo)
        self.in_project(session, two)
        self.act(window, 'history_move', session)
        self.choose(window, three)
        undo = self.toast(window, 'Moved to Three')
        self.engine.put_project({'id': two, 'archived': True})
        self.click(undo)
        self.toast(window, 'The project Two is archived. Make it active again first.', button=False)
        self.assertEqual(self.project_of(session), three)

    def test_undo_of_a_closed_draft_follows_it_to_its_session_or_says_what_became_of_it(self):
        one = self.put('One')
        for draft in ('sent', 'discarded', 'changed'):
            self.engine.save_draft({'draft': {'id': draft, 'mode': 'chat', 'text': 'Words', 'revision': 1}})
        window, _tab = self.opens()
        pump_until(lambda: {'sent', 'discarded', 'changed'} <= set(window.draft_rows), timeout=WAIT)

        def moved(draft):
            self.act(window, 'draft_move', draft)
            self.choose(window, one)
            return self.toast(window, 'Moved to One')
        undo = moved('sent')
        window.open_draft('sent')
        tab = self.taken(window, 'chat')
        session = self.begins(tab)
        self.assertEqual(self.project_of(session), one)
        self.click(undo)
        self.in_project(session, None)
        self.says(tab, '')
        undo = moved('discarded')
        self.engine.delete_draft({'id': 'discarded'})
        self.click(undo)
        self.toast(window, 'The draft was sent or discarded meanwhile and was not moved.', button=False)
        window.toast_overlay.dismiss_all()
        undo = moved('changed')
        with patch.object(window.context.engine.current, 'save_draft',
                          side_effect=DraftConflictError('The draft is kept at revision 9', {'revision': 9})):
            self.click(undo)
            self.toast(window, 'The draft changed meanwhile and was not moved.', button=False)
        self.assertEqual(self.engine.get_draft({'id': 'changed'})['projectId'], one)

    def test_a_draft_saved_in_a_project_deleted_since_says_so_in_its_tab(self):
        garden = self.put(MARKUP)
        window, _tab = self.opens()
        window.new_in_project('chat', garden)
        tab = self.taken(window, 'chat')
        self.says(tab, MARKUP)
        with patch.object(window.context.directory, 'reload_projects'):  # the save finds it before the window is told
            self.engine.delete_project({'id': garden})
            self.type(tab, 'Words')
            self.toast(window, f'“{MARKUP}” was deleted. This draft is in no project now.', button=False)
            self.says(tab, '')
        self.kept(tab, None, 'Words')

    # A draft moved.

    def test_a_draft_is_moved_from_its_row_open_or_not_and_to_a_new_project(self):
        full = self.put('Full', ['Manuals'])
        for draft, mode in (('closed', 'agent'), ('open', 'chat'), ('single', 'generate')):
            self.engine.save_draft({'draft': {'id': draft, 'mode': mode, 'text': 'Words', 'revision': 1}})
        window, _tab = self.opens()
        pump_until(lambda: {'closed', 'open', 'single'} <= set(window.draft_rows), timeout=WAIT)
        self.act(window, 'draft_move', 'closed')
        self.choose(window, full)
        self.assertEqual(self.answer(window, 'move'), ('Move to Full?', [KEEPS, USES.format('Full')]))
        pump_until(lambda: self.engine.get_draft({'id': 'closed'})['projectId'] == full, timeout=WAIT)
        self.assertEqual(self.engine.get_draft({'id': 'closed'})['text'], 'Words')
        window.open_draft('open')
        tab = self.taken(window, 'chat')
        self.act(window, 'draft_move', 'open')
        self.click_row(self.dialog(window, MoveDialog).new_row)
        dialog = self.dialog(window, ProjectDialog)
        dialog.name_row.set_text('Made here')
        self.click(dialog.save_button)
        self.says(tab, 'Made here')
        made = self.engine.get_project({'name': 'Made here'})['id']
        self.kept(tab, made, 'Words')
        self.click(self.toast(window, 'Moved to Made here'))
        self.says(tab, '')
        self.kept(tab, None, 'Words')
        # A single response is in no history, and so in no project.
        window._setup_sidebar_menu(None, window.draft_rows['single'])
        menu = window._sidebar_menu
        self.assertEqual([menu.get_item_attribute_value(at, 'label', None).get_string() for at in range(menu.get_n_items())],
                         [_('Continue'), _('Discard Draft')])

    def click_row(self, row):
        pump_until(lambda: row.get_mapped() and row.get_sensitive(), timeout=WAIT)
        row.activate()

    def test_a_chat_is_asked_about_where_either_project_has_rules_and_its_next_turn_goes_by_them(self):
        ruled, bare = self.put(MARKUP), self.put('Bare')
        site = str(self.storage.submit(self.storage.db.rules.add, 'site', tool='fetch_url', site='example.org').result(WAIT))
        self.engine.add_never({'project': ruled, 'from': {'rule': site}})
        self.engine.delete_rule({'id': site})  # so that out of the project it is asked about, and nothing is fetched in this test
        fetch = calls(made('fetch_url', url='https://example.org/'))
        window, tab = self.opens()
        chat, _state, _events = self.turn(tab, 'One')

        def moved(project_id, name, said):
            self.press(tab.project.button, _('Move to Project…'))
            self.choose(window, project_id)
            self.assertEqual(self.answer(window, 'move')[1], [said])
            self.says(tab, name)
            self.in_project(chat, project_id)
        moved(ruled, MARKUP, RULES.format(MARKUP))
        tab.options_panel._tool_switches['fetch_url'].set_active(True)
        _chat, state, events = self.turn(tab, 'Two', fetch)
        self.assertEqual(state, rec.COMPLETED)
        self.assertIn('"refused"', events)
        moved(bare, 'Bare', NO_RULES.format(MARKUP))
        self.assertEqual(self.turn(tab, 'Three', fetch)[1], rec.AUTH_REQUIRED)

    def test_a_chat_between_projects_without_rules_is_moved_with_no_question(self):
        one, two = self.put('One'), self.put('Two')
        self.engine.add_never({'project': self.put('Ruled'), 'from': {'command': ['make']}})
        chat, = self.sessions('chat', project=one)
        window, _tab = self.opens()
        self.listed(window, chat)
        self.act(window, 'history_move', chat)
        self.choose(window, two)
        self.toast(window, 'Moved to Two')
        self.in_project(chat, two)
        self.assertEqual(window.moves.dialogs, [])

    def test_a_decision_and_an_image_are_not_asked_about_for_rules(self):
        ruled = self.put('Ruled')
        self.engine.add_never({'project': ruled, 'from': {'command': ['make']}})
        kept = self.sessions('decision', 'image')
        window, _tab = self.opens()
        for session in kept:
            self.listed(window, session)
            self.act(window, 'history_move', session)
            self.choose(window, ruled)
            self.in_project(session, ruled)
            self.assertEqual(window.moves.dialogs, [])

    def test_a_tab_s_written_agent_is_asked_about_and_an_empty_one_is_not(self):
        full = self.put('Full', ['Manuals'])
        window, _tab = self.opens()
        window.new_agent_tab()
        tab = self.taken(window, 'agent')
        self.press(tab.project.button, _('Move to Project…'))
        self.choose(window, full)
        self.click(self.toast(window, 'Moved to Full'))
        self.says(tab, '')
        self.write(tab, 'Words')
        self.press(tab.project.button, _('Move to Project…'))
        self.choose(window, full)
        self.assertEqual(self.answer(window, 'move')[1], [KEEPS, USES.format('Full')])
        self.says(tab, 'Full')
        self.kept(tab, full, 'Words')

    # The dialog.

    def test_the_dialog_lists_the_active_ones_marks_where_it_is_and_searches_many(self):
        projects = [self.put(f'Project {number}') for number in range(10)]
        archived = self.put('Archived one')
        self.engine.put_project({'id': archived, 'archived': True})
        self.addCleanup(self.forget_rows)
        session = self.row(names.SESSION_FINISHED, project=projects[3], updated=time.time() + 60)
        window, _tab = self.opens()
        self.listed(window, session)
        self.act(window, 'history_move', session)
        dialog = self.dialog(window, MoveDialog)
        self.assertEqual(set(dialog.rows), {None, *projects})
        self.assertEqual(next(iter(dialog.rows)), projects[3])  # the one used last
        self.assertFalse(dialog.search.get_visible())
        self.assertEqual([key for key, row in dialog.rows.items() if not row.get_sensitive()], [projects[3]])
        self.assertEqual(dialog.rows[projects[3]].get_subtitle(), 'It is here now')
        dialog.force_close()
        marked = self.put(MARKUP)
        self.named(window)
        self.act(window, 'history_move', session)
        dialog = self.dialog(window, MoveDialog)
        self.assertEqual((dialog.rows[marked].get_title(), dialog.rows[marked].get_use_markup()), (MARKUP, False))
        pump_until(dialog.search.get_mapped, timeout=WAIT)
        dialog.search.set_text('all')
        pump_until(lambda: [key for key, row in dialog.rows.items() if row.get_child_visible() and row.get_visible()] == [marked, None],
                   timeout=WAIT)
        dialog.search.set_text('nowhere')
        pump_until(dialog.nothing.get_mapped, timeout=WAIT)
        dialog.search.set_text('')
        # Archived meanwhile, in another window: said, and nothing is changed.
        self.engine.put_project({'id': marked, 'archived': True})
        pump_until(dialog.rows[marked].get_mapped, timeout=WAIT)
        self.choose(window, marked)
        self.toast(window, f'The project {MARKUP} is archived. Make it active again first.', button=False)
        self.assertEqual(self.project_of(session), projects[3])

    def test_the_menu_and_the_dialog_by_the_keyboard(self):
        one = self.put('One')
        window, tab = self.opens()
        tab.project.button.grab_focus()
        self.assertIs(window.get_focus(), tab.project.inner)
        tab.project.inner.activate()
        popover = tab.project.button.get_popover()
        pump_until(lambda: popover.get_mapped() and window.get_focus() is not None and window.get_focus().is_ancestor(popover),
                   timeout=WAIT)
        window.get_focus().activate()  # Enter on the menu's one entry
        dialog = self.dialog(window, MoveDialog)
        row = dialog.rows[one]
        pump_until(lambda: row.get_mapped() and row.grab_focus(), timeout=WAIT)
        self.assertTrue(window.get_focus() is row)
        row.child_focus(Gtk.DirectionType.DOWN)
        window.get_focus().emit('move-focus', Gtk.DirectionType.TAB_FORWARD)
        pump_until(lambda: window.get_focus() is dialog.new_row, timeout=WAIT)  # No Project is where it is, and is passed over
        row.grab_focus()
        window.get_focus().activate()
        self.says(tab, 'One')

    # What has no button, and its width.

    def test_a_single_response_and_an_outside_client_s_session_have_none(self):
        self.storage.db.runs.create_session('outside', 'chat', 'MCP: Editor', origin='mcp')
        window, _tab = self.opens()
        response = window.new_tab()
        self.tabs.append(response)
        wait_for_model(response)
        self.assertFalse(response.project.get_visible())
        tabs = window.tabs()
        window.open_session('outside')
        pump_until(lambda: window.activity is not None and window.activity.get_mapped(), timeout=WAIT)
        self.addCleanup(lambda: pump_until(lambda: self.context.services.idle, timeout=WAIT))
        self.addCleanup(window.activity.close)
        self.assertEqual((window.tabs(), find(window.activity, ProjectButton)), (tabs, []))
        self.assertNotIn('outside', window.chat_rows)

    def test_the_button_makes_no_tab_wider_and_cuts_a_long_name(self):
        long = self.put('A project of a rather long name, about the garden house by the lake')
        window, _tab = self.opens()
        window.set_default_size(360, 800)
        pump_until(lambda: window.sections['chats'].split_view.get_collapsed(), timeout=WAIT)
        for mode in ('chat', 'comparison', 'conversation', 'decision', 'image', 'agent'):
            with self.subTest(mode=mode):
                window.new_in_project(mode, long)
                tab = self.taken(window, mode)
                self.says(tab, 'A project of a rather long name, about the garden house by the lake')
                least = tab.measure(HORIZONTAL, -1).minimum
                self.assertLess(tab.project.measure(HORIZONTAL, -1).natural, 300)
                tab.project.set_visible(False)
                self.assertEqual(tab.measure(HORIZONTAL, -1).minimum, least)
                tab.project.set_visible(True)
                # The name with a few characters at least, or the icon alone.
                face = tab.project.face
                pump_until(lambda: face.narrow and face.get_width() > 0 and face.get_mapped(), timeout=WAIT)
                self.assertEqual(face.label.get_child_visible(), face.get_width() >= face.least())
        self.assertFalse(face.label.get_child_visible())  # the agent's row has no room there
        self.assertIs(tab.agent_row.get_first_child(), tab.project)
        tab.fold()
        pump_until(lambda: tab.folded, timeout=WAIT)
        self.assertLessEqual(tab.measure(HORIZONTAL, -1).minimum, 360)
