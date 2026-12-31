"""Recipes in the window (WP-115): a finished run saved as a recipe's steps and a tab's task as a prompt recipe, the
list of recipes in the Agents section's sidebar with Run, Rename, Export and Delete, a recipe run from its form in an
Agents tab, and a recipe imported from a file, shown and checked before it is stored. A real window over a real
engine, the host's chat scripted and the kit's tools registered. Needs a display.

The kit's tools are not in any default set (their sources are not Tureen's), and a recipe never switches
a tool on: a recipe run here that needs them has its session's switches set first (`have`), as a session whose
person switched them on would have them."""
from gettext import gettext as _
import base64
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from skill_kit import write_skill
from src.agent import presets
from src.agent import recipe as recipes
from src.engine import records as rec
from src.export import NAME_BYTES, READ_TIMES, recipe_file_name
from src.import_words import not_on_words
from src.settings_registry import default_registry
from src.skills import places
from src.tools import READ, ToolResult, contain
from src.widgets import timeline as tl
from src.widgets.run_split import FORM_LEAST, RUN_AREA_LEAST, RunSplit
from test_agent_view import WAIT, AgentCase, made, pick
from test_chat_view import GIF, OTHER, answer, calls, script
from test_ui import pump_until
from tool_kit import KitTool, _object, handle_tools


class Named(KitTool):
    """Names an artifact of the session as its result, as `view_image` does, and stores nothing."""
    name, title, risk_class = 'kit_name', 'Name', READ
    description = 'Name an artifact.'
    input_schema = _object({'handle': {'type': 'string'}}, ['handle'])

    def run(self, args, ctx, cancel):
        self.calls.append(args)
        return ToolResult(artifact=args['handle'], summary=f"named {args['handle']}")


def steps(*pairs, **more):
    """A steps recipe's document: each step a (tool, args) pair."""
    return {'format': 1, 'name': more.pop('name', 'Steps'), **more,
            'steps': [{'tool': tool, 'args': args} for tool, args in pairs]}


def chosen_file(path):
    """The file dialog answered with `path`, as a person would choose it, without opening one."""
    return (patch.object(Gtk.FileDialog, 'open', lambda dialog, parent, cancel, done: done(dialog, None)),
            patch.object(Gtk.FileDialog, 'open_finish', lambda dialog, result: Gio.File.new_for_path(path)))


def saved_to(path):
    return (patch.object(Gtk.FileDialog, 'save', lambda dialog, parent, cancel, done: done(dialog, None)),
            patch.object(Gtk.FileDialog, 'save_finish', lambda dialog, result: Gio.File.new_for_path(path)))


def label(key):
    return default_registry().get(key).label()


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class RecipeViewTests(AgentCase):
    def setUp(self):
        super().setUp()
        handled = {tool.name: tool for tool in [*handle_tools(), Named()]}
        self.kit.update(handled)
        self.runtime.context.tools.register('handles', handled.values())
        self.context.directory.apply_tools(self.runtime.engine.list_tools())
        self.host = self.storage.get_all_hosts()[0]

    # Helpers.

    def stored(self):
        return self.runtime.engine.list_recipes()['recipes']

    def document(self, recipe_id):
        return self.runtime.engine.get_recipe({'id': recipe_id})['document']

    def put(self, document, recipe_id=None):
        """A recipe stored by another client: the engine itself, not the window's connection."""
        params = {'document': document, **({'id': recipe_id} if recipe_id else {})}
        return self.runtime.engine.put_recipe(params)['recipe']

    def listed(self, window, name):
        """The sidebar's row of the recipe `name`, once it is listed."""
        def found():
            return next((item for item in window.recipes.items.values() if item.get_title() == name
                         and item.get_section() is window.recipes.section), None)
        pump_until(lambda: found() is not None and window.recipes.section.get_sidebar() is not None, timeout=WAIT)
        return found()

    def run_recipe(self, window, name):
        """The recipe `name` run from its row: the Agents tab it opens in recipe mode, its session's tools read."""
        item = self.listed(window, name)
        before = set(window.tabs())
        window._open_history_item(item)
        pump_until(lambda: len(set(window.tabs()) - before) == 1, timeout=WAIT)
        tab, = set(window.tabs()) - before
        self.agents.append(tab)
        pump_until(lambda: tab.form is not None and not tab.loading and tab.form.session_tools is not None
                   and self.context.services.idle, timeout=WAIT)
        return tab

    def have(self, tab, *names):
        """The tab's session has the kit's tools `names` switched on beside the default (see the module)."""
        self.use(tab, *names)
        pump_until(lambda: all(name in tab.form.session_tools for name in names), timeout=WAIT)

    def row(self, tab, name):
        return next(row for row in tab.form.rows if row.name == name)

    def go(self, tab):
        self.click(tab.run_button)

    def titles(self, listed):
        return [(row.get_title(), row.get_subtitle()) for row in listed.rows]

    def headings(self, tab):
        return [self.widget(tab, row).name.get_text() for row in self.rows(tab, tl.STEP)]

    def import_file(self, window, path):
        window.recipes.dialog = None
        opening, finishing = chosen_file(path)
        with opening, finishing:
            window.activate_action('win.recipe_import', None)
            pump_until(lambda: window.recipes.dialog is not None, timeout=WAIT)
        return window.recipes.dialog

    def write(self, name, content):
        path = os.path.join(self.temp.name, name)
        with open(path, 'wb') as stream:
            stream.write(content if isinstance(content, bytes) else content.encode('utf-8'))
        return path

    def save_dialog(self, tab, button):
        self.click(button)
        pump_until(lambda: tab.save_dialog is not None and tab.save_dialog.get_mapped(), timeout=WAIT)
        return tab.save_dialog

    def check(self, button):
        pump_until(lambda: button.get_mapped() and button.get_sensitive(), timeout=WAIT)
        button.activate()

    def runs(self, tab, count):
        pump_until(lambda: tab.strategy.chat_id is not None and len(self.runtime.engine.list_tasks(
            {'contextId': tab.strategy.chat_id})['tasks']) == count, timeout=WAIT)

    # A run saved as steps, and run again.

    def test_a_run_saved_as_steps_is_listed_and_runs_with_other_values_without_a_model(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.assertFalse(tab.save_run_button.get_sensitive())  # nothing has run
        self.assertEqual(tab.save_run_button.get_tooltip_text(),
                         _('Only a finished run with a call that succeeded can be saved as steps.'))
        self.begin(tab, 'Keep and take.',
                   calls(made('kit_store', kind='text', text='Hello')),
                   calls(made('kit_raise')),
                   calls(made('kit_name', handle='text#1')),  # names text#1 and stores nothing
                   calls(made('kit_store', kind='text', text='Second')),
                   calls(made('kit_take', prompt='Use', image={'ref': 'text#2'})),
                   calls(made('kit_priced', cost=0.25)),
                   calls(made('kit_choose', prompt='Say', paid=False)),
                   answer('Done.'),
                   tools=('kit_store', 'kit_raise', 'kit_name', 'kit_take', 'kit_priced', 'kit_choose'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        dialog = self.save_dialog(tab, tab.save_run_button)
        # The calls that succeeded, in order: the failed one is no step.
        self.assertEqual([call.tool for call in dialog.steps],
                         ['kit_store', 'kit_name', 'kit_store', 'kit_take', 'kit_priced', 'kit_choose'])
        dialog.name_row.set_text('')
        pump_until(lambda: not dialog.action_button.get_sensitive(), timeout=WAIT)  # a recipe needs a name
        dialog.name_row.set_text('Keep and take')
        dialog.description_row.set_text('Keeps words and takes them.')
        dialog.mark(0, 'text', name='words', label='Words')
        dialog.mark(4, 'cost', name='cost')
        dialog.mark(5, 'paid', name='paid')
        self.click(dialog.action_button)
        pump_until(lambda: dialog.closed and tab.save_dialog is None, timeout=WAIT)
        stored, = self.stored()
        document = self.document(stored['id'])
        self.assertEqual(document['steps'], [
            {'tool': 'kit_store', 'args': {'kind': 'text', 'text': '{{words}}'}},
            {'tool': 'kit_name', 'args': {'handle': 'text#1'}},
            {'tool': 'kit_store', 'args': {'kind': 'text', 'text': 'Second'}},
            {'tool': 'kit_take', 'args': {'prompt': 'Use', 'image': {'ref': 'text#2'}}},  # naming stored nothing
            {'tool': 'kit_priced', 'args': {'cost': '{{cost}}'}},
            {'tool': 'kit_choose', 'args': {'prompt': 'Say', 'paid': '{{paid}}'}}])
        self.assertEqual(document['variables'], [
            {'name': 'words', 'type': 'text', 'label': 'Words', 'default': 'Hello'},
            {'name': 'cost', 'type': 'number', 'label': 'Cost', 'default': 0.25},
            {'name': 'paid', 'type': 'yes_no', 'label': 'Paid', 'default': False}])
        self.assertNotIn('preset', document)  # WP-270
        # Listed in the sidebar, by its name, its form and its description.
        item = self.listed(window, 'Keep and take')
        self.assertEqual(item.get_subtitle(), f"{_('Steps')} · Keeps words and takes them.")
        # Run with other values: each tool given them with its type, the handle between steps kept, no model asked.
        asked = self.chat.call_count
        ran = self.run_recipe(window, 'Keep and take')
        self.assertEqual(ran.title, 'Keep and take')
        self.have(ran, 'kit_store', 'kit_name', 'kit_take', 'kit_priced', 'kit_choose')
        self.row(ran, 'words').widget.set_text('Goodbye')
        self.row(ran, 'cost').widget.set_text('0.75')
        self.row(ran, 'paid').widget.set_active(True)
        self.go(ran)
        # A paid call is asked about, and answered from its card.
        self.reach(ran, *rec.WAITING)
        self.press(self.question(ran).large, _('Allow Once'))
        self.reach(ran, rec.COMPLETED)
        self.settled(ran)
        self.assertEqual(self.kit['kit_store'].calls[-2:], [{'kind': 'text', 'text': 'Goodbye'},
                                                            {'kind': 'text', 'text': 'Second'}])
        self.assertEqual(self.kit['kit_take'].read[-1][:2], ('text#2', b'Second'))
        cost = self.kit['kit_priced'].calls[-1]['cost']
        self.assertEqual((cost, type(cost)), (0.75, float))
        self.assertIs(self.kit['kit_choose'].calls[-1]['paid'], True)
        self.assertEqual(self.chat.call_count, asked)
        pump_until(lambda: self.headings(ran) == [_('Step {0}: {1}').format(number, title) for number, title in
                                                  enumerate(('Keep', 'Name', 'Keep', 'Take', 'Priced', 'Choose'), 1)],
                   timeout=WAIT)
        # A steps recipe takes no message as it runs, and its tab has no composer.
        self.assertFalse(ran.steer_box.get_visible())
        self.assertIsNone(ran.chat_input.get_root())
        # Its session, opened from history, is no run to save as steps again: its arguments were filled in.
        session = ran.strategy.chat_id
        self.runtime.engine.update_session({'contextId': session, 'title': '<b>Bold</b> & more'})
        pump_until(lambda: session in window.chat_rows and window.chat_rows[session].get_tooltip()
                   == GLib.markup_escape_text('<b>Bold</b> & more'), timeout=WAIT)
        self.close_agent(ran)
        again = self.reopen(window, session)
        pump_until(lambda: again._newest() is not None and again.save_run_button.get_tooltip_text() == _(
            'A recipe’s fixed steps ran here: their arguments were filled in, so this run cannot be saved as steps '
            'again.'), timeout=WAIT)
        self.assertFalse(again.save_run_button.get_sensitive())
        self.assertIsNone(again.save_run())

    def test_a_skill_the_run_loaded_is_no_step(self):
        """WP-299: the tools of skills are the run's own, and a recipe has none."""
        db = self.storage.db
        write_skill(db.skills.library, 'sums', {'name': 'sums', 'description': 'Adds.'}, 'Add.')
        db.skills.say('library', 'sums', on=True, files='0' * 64)
        window, _first = self.window()
        tab = self.conductor(window)
        load = {'function': {'name': 'load_skill', 'arguments': {'name': 'sums'}}}
        self.begin(tab, 'Keep it.', calls(load), calls(made('kit_store', kind='text', text='Kept')), answer('Kept.'),
                   tools=('kit_store',))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        dialog = self.save_dialog(tab, tab.save_run_button)
        self.assertEqual([call.tool for call in dialog.steps], ['kit_store'])

    def test_a_handle_no_kept_step_made_cannot_be_saved_unless_it_is_a_variable(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Take what came before.',
                   calls(made('kit_store', kind='text', text='Earlier')),
                   answer('Kept.'), tools=('kit_store', 'kit_take'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.begin(tab, 'Take it.', calls(made('kit_take', prompt='Use', image={'ref': 'text#1'})), answer('Taken.'))
        self.runs(tab, 2)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        dialog = self.save_dialog(tab, tab.save_run_button)
        dialog.name_row.set_text('Take')
        words = _('Step {0} ({1}) uses {2}, which no saved step made: the result of a call that is not kept, or of an '
                  'earlier run. These steps cannot be saved as a recipe.').format(1, 'Take', 'text#1')
        pump_until(lambda: dialog.notice.get_visible() and dialog.notice.get_text() == words, timeout=WAIT)
        self.assertFalse(dialog.action_button.get_sensitive())
        # Made a variable, the handle is a file to give.
        dialog.mark(0, 'image', name='picture', label='Picture')
        pump_until(lambda: not dialog.notice.get_visible() and dialog.action_button.get_sensitive(), timeout=WAIT)
        self.click(dialog.action_button)
        pump_until(lambda: dialog.closed, timeout=WAIT)
        stored, = self.stored()
        document = self.document(stored['id'])
        self.assertEqual(document['variables'], [{'name': 'picture', 'type': 'file', 'label': 'Picture'}])
        self.assertEqual(document['steps'][0]['args']['image'], '{{picture}}')

    def test_a_placeholder_a_model_wrote_is_said_as_the_dialog_opens(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Look.', calls(made('kit_read', key='{{name}}')), answer('Looked.'), tools=('kit_read',))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        dialog = self.save_dialog(tab, tab.save_run_button)
        words = _('Step {0} ({1}): the argument {2} holds {3} as it was written, which a recipe would read as a '
                  'variable. Make the argument a variable, or these steps cannot be saved as a recipe.').format(
            1, 'Look', 'key', '{{name}}')
        pump_until(lambda: dialog.notice.get_visible() and dialog.notice.get_text() == words, timeout=WAIT)
        self.assertFalse(dialog.action_button.get_sensitive())
        dialog.mark(0, 'key', name='key')
        pump_until(lambda: not dialog.notice.get_visible() and dialog.action_button.get_sensitive(), timeout=WAIT)

    def test_a_save_that_fails_without_findings_keeps_its_words(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Look.', calls(made('kit_read', key='a')), answer('Looked.'), tools=('kit_read',))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        dialog = self.save_dialog(tab, tab.save_run_button)
        dialog.name_row.set_text('Look')
        # The window's engine is a switch over its connection's client: the client's call fails.
        with patch.object(tab.engine.current, 'put_recipe', side_effect=ConnectionError('The connection was lost.')):
            self.click(dialog.action_button)
            pump_until(lambda: not dialog.busy and self.context.services.idle, timeout=WAIT)
        pump_until(lambda: dialog.notice.get_visible() and dialog.notice.get_text() == 'The connection was lost.'
                   and dialog.action_button.get_sensitive(), timeout=WAIT)
        self.assertFalse(dialog.closed)
        self.assertEqual(self.stored(), [])
        self.click(dialog.action_button)  # tried again, stored
        pump_until(lambda: dialog.closed, timeout=WAIT)
        self.assertEqual([recipe['name'] for recipe in self.stored()], ['Look'])

    # The form.

    def test_file_variables_take_their_files_in_order_and_a_missing_one_is_said(self):
        window, _first = self.window()
        self.put(steps(('kit_take', {'prompt': 'One', 'image': '{{first}}'}),
                       ('kit_take', {'prompt': 'Two', 'image': '{{second}}'}), name='Pictures',
                       variables=[{'name': 'first', 'type': 'file', 'label': 'First'},
                                  {'name': 'second', 'type': 'file', 'label': 'Second'}]))
        tab = self.run_recipe(window, 'Pictures')
        self.have(tab, 'kit_take')
        first, second = self.row(tab, 'first'), self.row(tab, 'second')
        self.assertEqual(first.widget.get_subtitle(), _('No file chosen'))
        paths = self.write('dot.png', base64.b64decode(GIF)), self.write('other.png', base64.b64decode(OTHER))
        for row, path in zip((first, second), paths):
            opening, finishing = chosen_file(path)
            with opening, finishing:
                self.click(row.button)
                pump_until(lambda: row.path == path and row.widget.get_subtitle() == os.path.basename(path),
                           timeout=WAIT)
        # The second is removed before Run: said by its variable, its row marked, nothing run.
        os.rename(paths[1], paths[1] + '.gone')
        self.go(tab)
        pump_until(lambda: tab.form.notice.get_visible() and tab.form.notice.get_text().startswith(
            'variables.second: ') and 'other.png' in tab.form.notice.get_text()
            and second.widget.has_css_class('error') and tab.sending is None, timeout=WAIT)
        self.assertEqual(self.runtime.engine.list_tasks({'pageSize': 10})['tasks'], [])
        os.rename(paths[1] + '.gone', paths[1])
        self.go(tab)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual([read[1:3] for read in self.kit['kit_take'].read],
                         [(base64.b64decode(GIF), 'image/png'), (base64.b64decode(OTHER), 'image/png')])

    def test_choice_lines_and_numbers_keep_their_types_and_an_emptied_field_takes_the_default(self):
        window, _first = self.window()
        self.put(steps(('kit_store', {'kind': '{{kind}}', 'text': '{{body}}'}), ('kit_priced', {'cost': '{{count}}'}),
                       name='Typed', variables=[
                           {'name': 'kind', 'type': 'choice', 'label': 'Kind', 'choices': ['decision', 'text'],
                            'default': 'decision'},
                           {'name': 'body', 'type': 'text', 'label': 'Body', 'default': 'line one\nline two'},
                           {'name': 'count', 'type': 'number', 'label': 'Count', 'default': 2}]))
        tab = self.run_recipe(window, 'Typed')
        self.have(tab, 'kit_store', 'kit_priced')
        kind, body, count = self.row(tab, 'kind'), self.row(tab, 'body'), self.row(tab, 'count')
        self.assertIsInstance(kind.widget, Adw.ComboRow)
        self.assertEqual(kind.widget.get_selected(), 0)
        self.assertIsNotNone(body.text_view)  # several lines: a text box
        self.assertEqual(count.widget.get_text(), '2')
        kind.widget.set_selected(1)
        body.text_view.get_buffer().set_text('')  # emptied: the default is used
        count.widget.set_text('3')
        self.go(tab)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual(self.kit['kit_store'].calls[-1], {'kind': 'text', 'text': 'line one\nline two'})
        cost = self.kit['kit_priced'].calls[-1]['cost']
        self.assertEqual((cost, type(cost)), (3, int))

    def test_a_refusal_at_start_is_said_at_the_form_the_values_kept_and_a_run_after_it_succeeds(self):
        window, _first = self.window()
        self.put(steps(('kit_priced', {'cost': '{{cost}}'}), name='Priced',
                       variables=[{'name': 'cost', 'type': 'number', 'label': 'Cost'}]))
        tab = self.run_recipe(window, 'Priced')
        self.have(tab, 'kit_priced')
        cost = self.row(tab, 'cost')
        cost.widget.set_text('1_000')  # no underscores
        self.go(tab)
        field = 'variables.cost'
        pump_until(lambda: tab.form.notice.get_visible()
                   and tab.form.notice.get_text() == _('{field}: write a number.').format(field=field)
                   and cost.widget.has_css_class('error'), timeout=WAIT)
        self.assertEqual(cost.widget.get_text(), '1_000')
        self.assertEqual(self.runtime.engine.list_tasks({'pageSize': 10})['tasks'], [])
        # Left empty, with no default: the engine refuses the run as it starts, naming the variable.
        cost.widget.set_text('')
        self.go(tab)
        self.reach(tab, rec.REJECTED)
        pump_until(lambda: tab.form.notice.get_visible() and tab.form.notice.get_text().startswith(field + ':')
                   and cost.widget.has_css_class('error') and tab.sending is None, timeout=WAIT)
        self.assertEqual(self.kit['kit_priced'].calls, [])
        # Given, it runs in the same tab.
        cost.widget.set_text('2')
        self.go(tab)
        self.runs(tab, 2)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual(self.kit['kit_priced'].calls, [{'cost': 2}])
        pump_until(lambda: not tab.form.notice.get_visible(), timeout=WAIT)

    def test_a_recipe_needing_a_tool_switched_off_cannot_run_and_says_which(self):
        window, _first = self.window()
        self.put(steps(('kit_read', {'key': 'a'}), name='Look'))
        tab = self.run_recipe(window, 'Look')
        words = _('This recipe needs tools that are switched off: {0}').format('Look')
        pump_until(lambda: tab.form.switched_off.get_visible() and tab.form.switched_off.get_text() == words,
                   timeout=WAIT)
        self.assertFalse(tab.run_button.get_sensitive())
        self.go_nowhere(tab)
        # Switched on in its session, it runs.
        self.have(tab, 'kit_read')
        pump_until(lambda: not tab.form.switched_off.get_visible() and tab.run_button.get_sensitive(), timeout=WAIT)
        self.go(tab)
        self.reach(tab, rec.COMPLETED)
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}])

    def go_nowhere(self, tab):
        """Run pressed while it may not run: nothing is sent."""
        tab.start()
        pump_until(lambda: self.context.services.idle, timeout=WAIT)
        self.assertIsNone(tab.strategy.chat_id)
        self.assertEqual(self.runtime.engine.list_tasks({'pageSize': 10})['tasks'], [])

    def test_a_recipe_changed_since_its_form_was_drawn_is_shown_again_not_run(self):
        window, _first = self.window()
        stored = self.put(steps(('kit_read', {'key': 'a'}), name='Look', description='Before.'))
        tab = self.run_recipe(window, 'Look')
        self.have(tab, 'kit_read')
        self.put(steps(('kit_read', {'key': 'b'}), name='Look', description='After.'), stored['id'])
        self.go(tab)
        pump_until(lambda: tab.form.notice.get_text() == _(
            'This recipe changed since it was shown. It is shown again as it is now: check it and run it again.')
            and 'After.' in tab.form.about.get_text() and tab.sending is None, timeout=WAIT)
        self.assertEqual(self.runtime.engine.list_tasks({'pageSize': 10})['tasks'], [])
        self.go(tab)
        self.reach(tab, rec.COMPLETED)
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'b'}])

    # A prompt.

    def test_a_task_saved_as_a_prompt_runs_under_its_limits_and_can_be_steered(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.use(tab, 'kit_wait')
        tab.chat_input.entry.restore_draft('Write about {{topic}}.')
        tab.draft.changed()
        dialog = self.save_dialog(tab, tab.save_task_button)
        dialog.name_row.set_text('Writer')
        pump_until(lambda: list(dialog.variables) == ['topic'] and dialog.variable_rows.get_visible(), timeout=WAIT)
        dialog.variables['topic']['label'].set_text('Topic')
        # A name written and then taken away no longer counts: its number that does not read blocks nothing.
        dialog.prompt_view.get_buffer().set_text('Write about {{topic}} {{gone}}.')
        pump_until(lambda: 'gone' in dialog.variables, timeout=WAIT)
        dialog.variables['gone']['type'].set_selected(1)
        dialog.variables['gone']['default'].set_text('many')
        pump_until(lambda: not dialog.action_button.get_sensitive(), timeout=WAIT)
        dialog.prompt_view.get_buffer().set_text('Write about {{topic}}.')
        pump_until(lambda: dialog.action_button.get_sensitive(), timeout=WAIT)
        turns = dialog.setting_rows['limits.max_turns']
        pump_until(lambda: turns.loaded and turns.row.get_sensitive(), timeout=WAIT)
        # Emptied, the field names no limit of the recipe's: what it runs under is shown again, never Unlimited.
        self.assertIsNone(turns.empty)
        turns.row.set_text('')
        turns.row.emit('apply')
        self.assertEqual((turns.row.get_text(), 'limits.max_turns' in dialog.settings), ('50', False))
        turns.row.set_text('1')
        turns.row.emit('apply')
        self.click(dialog.action_button)
        pump_until(lambda: dialog.closed, timeout=WAIT)
        stored, = self.stored()
        document = self.document(stored['id'])
        self.assertEqual((document['prompt'], document['variables'], document['settings']['limits.max_turns']),
                         ('Write about {{topic}}.', [{'name': 'topic', 'type': 'text', 'label': 'Topic'}], 1))
        self.assertIn('kit_wait', document['tools'])
        # Run: the prompt filled, the tools offered, and a message taken as it works; one turn, as its limit says.
        ran = self.run_recipe(window, 'Writer')
        # Saved from a tab whose tools were chosen, the recipe names the host's search, which was on there; a recipe's
        # session has it off until it is switched on (WP-379).
        self.assertIn(presets.SEARCH, document['tools'])
        self.have(ran, 'kit_wait', presets.SEARCH)
        self.row(ran, 'topic').widget.set_text('lanterns')
        # A prompt's run asks the orchestrator first, which no model is bound to here: Run waits for one.
        words = _('The role orchestrator has no model, and a prompt’s run asks it first: choose a model for it here '
                  'to run this recipe.')
        pump_until(lambda: 'orchestrator' in ran.form.pickers and ran.form.unbound.get_text() == words, timeout=WAIT)
        self.assertFalse(ran.run_button.get_sensitive())
        pick(ran.form.pickers['orchestrator'], self.host['name'], 'test')
        pump_until(lambda: not ran.form.unbound.get_visible(), timeout=WAIT)
        self.chat.side_effect = script(calls(made('kit_wait')), answer('A second turn.'))
        asked = self.chat.call_count
        waiting = self.kit['kit_wait']
        self.go(ran)
        self.assertTrue(waiting.reached.wait(WAIT))
        self.status(ran, 'running')
        pump_until(lambda: ran.steer_box.get_visible(), timeout=WAIT)
        # Stop in Run's place, by the form's line (WP-268).
        self.assertTrue(ran.stop_button.get_visible())
        self.assertFalse(ran.run_button.get_visible())
        self.assertIs(ran.stop_button.get_parent(), ran.run_button.get_parent())
        ran.steer_entry.set_text('Shorter, please.')
        self.click(ran.steer_button)
        pump_until(lambda: ran.steer_entry.get_text() == '' and self.context.services.idle and not ran.error,
                   timeout=WAIT)
        waiting.release()
        # The recipe's limit of one turn is reached, and asked about.
        self.reach(ran, *rec.WAITING)
        limit = self.question(ran).large
        pump_until(lambda: limit.message.get_text() == _('This run has reached its limit of turns: {0}. Allow {1} '
                                                         'more?').format(1, 1), timeout=WAIT)
        self.press(limit, _('Finish Here'))
        self.reach(ran, rec.COMPLETED)
        self.settled(ran)
        self.assertEqual(self.chat.call_count, asked + 1)
        sent = self.chat.call_args.kwargs['messages']
        self.assertIn('Write about lanterns.', [message['content'] for message in sent])
        self.assertIn('kit_wait', self.offered())
        users = [self.widget(ran, row).label.get_text() for row in self.rows(ran, tl.USER)]
        self.assertIn('Shorter, please.', users)

    def test_a_task_saved_after_a_run_names_the_skills_its_agent_loaded_and_an_import_says_which_are_not_on(self):
        """WP-303: those the run's first agent loaded, by its model or by Tureen, once each, shown and written; an import
        of the recipe where one is not on says so beside what it tightens, and switches nothing on."""
        skills = self.storage.db.skills
        for name in ('sums', 'tidy', 'more'):
            write_skill(skills.library, name, {'name': name, 'description': f'What {name} does.'}, 'BODY\n')
            skills.say(places.LIBRARY, name, on=True, files='0' * 64)
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Go.', calls(*({'function': {'name': 'load_skill', 'arguments': {'name': name}}}
                                       for name in ('sums', 'sums', 'nowhere'))), answer('Done.'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        tab.chat_input.entry.restore_draft('Do sums.')
        tab.draft.changed()
        dialog = self.save_dialog(tab, tab.save_task_button)
        self.assertEqual(self.titles(dialog.skills), [('sums', '')])
        dialog.name_row.set_text('Summer')
        pump_until(lambda: dialog.action_button.get_sensitive(), timeout=WAIT)
        self.click(dialog.action_button)
        pump_until(lambda: dialog.closed, timeout=WAIT)
        stored, = self.stored()
        document = self.document(stored['id'])
        self.assertEqual(document['skills'], ['sums'])
        self.runtime.engine.delete_recipe({'id': stored['id']})
        pump_until(lambda: not window.recipes.items, timeout=WAIT)
        skills.say(places.LIBRARY, 'sums', on=False)
        path = os.path.join(self.temp.name, 'summer.json')
        with open(path, 'w', encoding='utf-8') as stream:
            json.dump(document, stream)
        self.import_file(window, path)
        pump_until(lambda: window.recipes.dialog is not None and window.recipes.dialog.clean, timeout=WAIT)
        dialog = window.recipes.dialog
        self.assertIn((_('Skills'), 'sums'), self.titles(dialog.summary))
        self.assertIn((not_on_words(['sums']), ''), self.titles(dialog.changes))
        self.click(dialog.action_button)
        pump_until(lambda: dialog.closed and len(self.stored()) == 1, timeout=WAIT)
        self.assertFalse([row for row in skills.rows() if row['name'] == 'sums' and row.get('on')])

    # Roles.

    def test_an_unbound_role_is_said_asked_when_needed_and_a_sessions_binding_is_kept(self):
        window, _first = self.window()
        self.put(steps(('kit_roled', {}), name='Roled', roles={'writer': None}))
        tab = self.run_recipe(window, 'Roled')
        self.have(tab, 'kit_roled')
        words = _('The role {0} has no model. Choose one here, or the run asks for one when it needs it.').format(
            'writer')
        pump_until(lambda: tab.form.unbound.get_visible() and tab.form.unbound.get_text() == words
                   and 'writer' in tab.form.pickers, timeout=WAIT)
        # Run unbound: the run asks on its card, answered for the session.
        self.go(tab)
        self.reach(tab, *rec.WAITING)
        asked = self.question(tab).large
        pump_until(lambda: asked.role_picker is not None and asked.use_button is not None, timeout=WAIT)
        pick(asked.role_picker, self.host['name'], 'test')
        self.check(asked.for_session)
        self.click(asked.use_button)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        binding = {'writer': {'hostId': self.host['id'], 'model': 'test'}}
        session = tab.strategy.chat_id
        self.assertEqual(self.runtime.engine.get_session({'contextId': session})['settings'].get('roles'), binding)
        # Run again with the form's picker left empty: the session's binding is not cleared, nothing is asked.
        self.go(tab)
        self.runs(tab, 2)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual(self.runtime.engine.get_session({'contextId': session})['settings'].get('roles'), binding)
        # Bound on the form: written as the session's.
        pick(tab.form.pickers['writer'], self.host['name'], 'test')
        pump_until(lambda: not tab.form.unbound.get_visible(), timeout=WAIT)
        self.go(tab)
        self.runs(tab, 3)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual(self.shapes['kit_roled'].models, [(self.host['id'], 'test')] * 3)

    # The list.

    def test_rename_and_delete_cancelled_then_confirmed_and_another_clients_change(self):
        window, _first = self.window()
        stored = self.put(steps(('kit_read', {'key': 'a'}), name='First'))
        self.listed(window, 'First')
        # Another client stores one: listed at once, what it says plain, its tooltip escaped (it is markup).
        self.put(steps(('kit_read', {'key': 'b'}), name='Second', description='<b>Bold</b> & more'))
        second = self.listed(window, 'Second')
        said = f"{_('Steps')} · <b>Bold</b> & more"
        self.assertEqual((second.get_subtitle(), second.get_tooltip()), (said, GLib.markup_escape_text(said)))
        asked = window.recipes.rename(stored['id'])
        asked.get_extra_child().set_text('Renamed')
        asked.emit('response', 'save')
        self.listed(window, 'Renamed')
        self.assertEqual(sorted(recipe['name'] for recipe in self.stored()), ['Renamed', 'Second'])
        # A name another recipe has is said, and nothing changes.
        asked = window.recipes.rename(stored['id'])
        asked.get_extra_child().set_text('second')
        told = []
        with patch.object(window, 'say', told.append):
            asked.emit('response', 'save')
            pump_until(lambda: told and self.context.services.idle, timeout=WAIT)
        self.assertTrue(told[0].startswith('name: another recipe is named '), told)
        self.assertEqual(sorted(recipe['name'] for recipe in self.stored()), ['Renamed', 'Second'])
        # Delete, cancelled, then confirmed.
        asked = window.recipes.delete(stored['id'])
        asked.emit('response', 'cancel')
        pump_until(lambda: self.context.services.idle, timeout=WAIT)
        self.assertEqual(len(self.stored()), 2)
        asked = window.recipes.delete(stored['id'])
        asked.emit('response', 'delete')
        pump_until(lambda: stored['id'] not in window.recipes.items, timeout=WAIT)
        self.assertEqual([recipe['name'] for recipe in self.stored()], ['Second'])
        # Another client deletes the last: the section goes.
        self.runtime.engine.delete_recipe({'id': self.stored()[0]['id']})
        pump_until(lambda: not window.recipes.items and window.recipes.section.get_sidebar() is None, timeout=WAIT)

    def test_a_name_taken_is_said_by_field_before_anything_is_stored(self):
        window, _first = self.window()
        self.put(steps(('kit_read', {'key': 'a'}), name='Look'))
        tab = self.conductor(window)
        self.begin(tab, 'Look.', calls(made('kit_read', key='a')), answer('Looked.'), tools=('kit_read',))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        dialog = self.save_dialog(tab, tab.save_run_button)
        dialog.name_row.set_text('look')
        self.click(dialog.action_button)
        pump_until(lambda: dialog.findings.get_visible() and dialog.findings.rows
                   and dialog.action_button.get_sensitive(), timeout=WAIT)
        self.assertEqual(dialog.findings.rows[0].get_title(), 'name')
        self.assertFalse(dialog.closed)
        self.assertEqual(len(self.stored()), 1)

    # Export and import.

    def test_export_then_import_gives_the_same_document(self):
        window, _first = self.window()
        stored = self.put(steps(('kit_read', {'key': '{{key}}'}), name='Exported',
                                variables=[{'name': 'key', 'type': 'text', 'label': 'Key', 'default': 'é'}]))
        document = self.document(stored['id'])
        self.listed(window, 'Exported')
        path = os.path.join(self.temp.name, 'exported.json')
        saving, finishing = saved_to(path)
        with saving, finishing:
            window.activate_action('win.recipe_export', GLib.Variant('s', stored['id']))
            pump_until(lambda: os.path.exists(path) and os.path.getsize(path) > 0 and self.context.services.idle,
                       timeout=WAIT)
        with open(path, encoding='utf-8') as stream:
            text = stream.read()
        self.assertEqual(json.loads(text), document)
        self.assertIn('\n  "format": 1', text)  # pretty-printed
        self.runtime.engine.delete_recipe({'id': stored['id']})
        pump_until(lambda: not window.recipes.items, timeout=WAIT)
        dialog = self.import_file(window, path)
        pump_until(lambda: dialog.clean and dialog.action_button.get_visible() and dialog.summary.get_visible(),
                   timeout=WAIT)
        self.assertIn((_('Name'), 'Exported'), self.titles(dialog.summary))
        self.assertEqual(self.titles(dialog.variable_rows),
                         [('Key', _('{0}, by default {1}').format(_('Text'), 'é'))])
        self.click(dialog.action_button)
        pump_until(lambda: dialog.closed and window.recipes.dialog is None, timeout=WAIT)
        imported, = self.stored()
        self.assertEqual(self.document(imported['id']), document)
        self.listed(window, 'Exported')

    def test_an_export_that_fails_is_said_in_plain_words_and_a_files_name_is_cut(self):
        window, _first = self.window()
        stored = self.put(steps(('kit_read', {'key': 'a'}), name='A & B'))
        self.listed(window, 'A & B')
        path = os.path.join(self.temp.name, 'missing', 'A & B.json')
        told = []
        saving, finishing = saved_to(path)
        with saving, finishing, patch.object(window, 'say', told.append):
            window.activate_action('win.recipe_export', GLib.Variant('s', stored['id']))
            pump_until(lambda: told and self.context.services.idle, timeout=WAIT)
        self.assertIn('A & B.json', told[0])
        self.assertFalse(os.path.exists(path))
        self.assertEqual(recipe_file_name('A & B'), 'A & B.json')
        self.assertEqual(recipe_file_name('a/b\\c\n'), 'a_b_c_.json')
        self.assertEqual(recipe_file_name(' . '), 'recipe.json')
        cut = recipe_file_name('é' * 150)  # 300 bytes of UTF-8
        self.assertEqual((cut, len(cut[:-5].encode('utf-8'))), ('é' * (NAME_BYTES // 2) + '.json', NAME_BYTES))

    def test_an_import_shows_what_it_tightens_and_what_it_only_changes(self):
        window, _first = self.window()
        document = steps(('kit_read', {'key': 'a'}), name='Strict', tools=['kit_read'],
                         settings={'limits.max_turns': 5, 'approval.paid': 'always',
                                   'limits.parallel_tool_calls': 1})
        dialog = self.import_file(window, self.write('strict.json', json.dumps(document)))
        pump_until(lambda: dialog.clean and dialog.tightened.get_visible() and dialog.changes.get_visible(),
                   timeout=WAIT)
        # The tools it names leave out every tool a new session has: none of them is left.
        self.assertEqual(self.titles(dialog.tightened), [
            (label('limits.max_turns'), _('{0}, was {1}').format('5', '50')), (_('Tools'), _('None'))])
        # A setting it gives the value it would replace (Paid hosts, already Ask Every Time) is under neither.
        self.assertEqual(self.titles(dialog.changes), [
            (label('limits.parallel_tool_calls'), _('{0}, was {1}').format('1', '4'))])
        dialog.close()

    def test_a_recipe_s_empty_reply_length_is_automatic_under_changes_and_kept_as_null(self):
        # WP-240: null in a recipe is automatic, said so where it replaces the person's number; 0 replaces automatic.
        window, _first = self.window()
        key = 'agent.max_output_tokens'
        self.storage.db.settings.set(key, 2000)
        document = steps(('kit_read', {'key': 'a'}), name='Automatic', settings={key: None})
        dialog = self.import_file(window, self.write('automatic.json', json.dumps(document)))
        pump_until(lambda: dialog.clean and dialog.changes.get_visible(), timeout=WAIT)
        self.assertEqual(self.titles(dialog.changes), [(label(key), _('{0}, was {1}').format('Automatic', '2000'))])
        dialog.close()
        self.storage.db.settings.clear(key)
        document = steps(('kit_read', {'key': 'a'}), name='None sent', settings={key: 0})
        dialog = self.import_file(window, self.write('none.json', json.dumps(document)))
        pump_until(lambda: dialog.clean and dialog.changes.get_visible(), timeout=WAIT)
        self.assertEqual(self.titles(dialog.changes), [(label(key), _('{0}, was {1}').format('0', 'Automatic'))])
        dialog.close()
        stored = self.put(steps(('kit_read', {'key': 'a'}), name='Kept', settings={key: None}))
        self.assertEqual(self.document(stored['id'])['settings'], {key: None})

    def test_a_recipe_that_changes_nothing_but_to_the_same_value_lists_no_changes(self):
        window, _first = self.window()
        document = steps(('kit_read', {'key': 'a'}), name='Same', settings={'approval.paid': 'always'})
        dialog = self.import_file(window, self.write('same.json', json.dumps(document)))
        pump_until(lambda: dialog.clean, timeout=WAIT)
        self.assertEqual((self.titles(dialog.tightened), self.titles(dialog.changes)), ([], []))
        self.assertFalse(dialog.changes.get_visible())
        dialog.close()

    def test_files_that_cannot_be_recipes_are_refused_with_their_reason_and_nothing_is_stored(self):
        window, _first = self.window()
        looser = steps(('kit_read', {'key': 'a'}), name='Looser', settings={'approval.network': 'never'})
        undeclared = {'format': 1, 'name': 'Undeclared', 'prompt': 'Hello {{who}}.'}
        hidden = steps(('kit_read', {'key': 'a'}), name='Hid‮den')
        for document, field in ((looser, 'settings.approval.network'), (undeclared, 'prompt'), (hidden, 'name')):
            dialog = self.import_file(window, self.write('bad.json', json.dumps(document)))
            pump_until(lambda: dialog.findings.get_visible() and dialog.findings.rows, timeout=WAIT)
            self.assertIn(field, [row.get_title() for row in dialog.findings.rows], document['name'])
            self.assertFalse(dialog.action_button.get_visible())
            dialog.close()
        most = READ_TIMES * recipes.MOST_BYTES
        for content, words in (
                ('{"format": 1,', _('This file is not JSON: line {0}, column {1}.').format(1, 14)),
                (b'\xff{"format": 1}', _('This file is not text in UTF-8.')),
                ('[1, 2]', _('This file is not a recipe.')),
                (b' ' * (most + 1), _('This file is larger than {0} KiB: it cannot be a recipe.').format(most // 1024))):
            dialog = self.import_file(window, self.write('bad.json', content))
            pump_until(lambda: dialog.notice.get_visible(), timeout=WAIT)
            self.assertEqual(dialog.notice.get_text(), words)
            self.assertFalse(dialog.action_button.get_visible())
            dialog.close()
        self.assertEqual(self.stored(), [])
        # A file larger than a recipe, by its spaces, is the engine's to judge: the document fits, and is imported.
        padded = json.dumps(steps(('kit_read', {'key': 'a'}), name='Padded'), indent=2) + ' ' * recipes.MOST_BYTES
        dialog = self.import_file(window, self.write('padded.json', padded))
        pump_until(lambda: dialog.clean and dialog.action_button.get_visible(), timeout=WAIT)
        self.click(dialog.action_button)
        pump_until(lambda: dialog.closed, timeout=WAIT)
        self.assertEqual([recipe['name'] for recipe in self.stored()], ['Padded'])

    def test_what_a_file_says_is_shown_as_plain_text(self):
        window, _first = self.window()
        document = steps(('kit_read', {'key': '<i>a</i>'}), name='<b>Tags</b>', description='<u>under</u> & over')
        dialog = self.import_file(window, self.write('tags.json', json.dumps(document)))
        pump_until(lambda: dialog.clean and dialog.summary.get_visible() and dialog.steps.get_visible(), timeout=WAIT)
        self.assertIn((_('Name'), '<b>Tags</b>'), self.titles(dialog.summary))
        self.assertIn((_('Description'), '<u>under</u> & over'), self.titles(dialog.summary))
        for row in [*dialog.summary.rows, *dialog.steps.rows]:
            self.assertFalse(row.get_use_markup())
        self.assertIn('<i>a</i>', dialog.steps.rows[0].get_subtitle())
        # A finding echoing the file is plain too.
        dialog.close()
        dialog = self.import_file(window, self.write('tags.json', json.dumps({**document, '<b>odd</b>': 1})))
        pump_until(lambda: dialog.findings.get_visible() and dialog.findings.rows, timeout=WAIT)
        for row in dialog.findings.rows:
            self.assertFalse(row.get_use_markup())
        self.assertTrue(any('<b>odd</b>' in row.get_title() + (row.get_subtitle() or '')
                            for row in dialog.findings.rows))
        dialog.close()

    # A recipe that works in a folder (step 9, WP-230): its folder chosen on its form, never kept in it.

    def folders(self):
        """A home folder and a working folder made under a temporary folder, the store's home the test's own; the
        working folder holds notes.txt."""
        temp = tempfile.TemporaryDirectory(prefix='tureen-recipe-view-')
        self.addCleanup(temp.cleanup)
        root = os.path.realpath(temp.name)
        home, work = os.path.join(root, 'home'), os.path.join(root, 'work')
        for folder in (home, work):
            os.makedirs(folder)
        self.storage.db.folders.environ = {'HOME': home}
        with open(os.path.join(work, 'notes.txt'), 'w', encoding='utf-8') as stream:
            stream.write('one\ntwo\nthree\n')
        return work

    def test_a_recipe_that_works_in_a_folder_runs_only_in_a_folder_chosen_on_its_form(self):
        work = self.folders()
        self.storage.db.folders.add(work, trust='trusted')
        window, _first = self.window()
        self.put({'format': 1, 'name': 'Tidy', 'preset': 'agent', 'prompt': 'Tidy notes.txt.',
                  'roles': {'orchestrator': {'hostId': self.host['id'], 'model': 'test'}}})
        tab = self.run_recipe(window, 'Tidy')
        self.assertTrue(tab.works_in_folders())
        # The folder picker, on the form, and no folder chosen: Run does not start.
        picker = tab.folders
        pump_until(lambda: picker.loaded and picker.get_mapped() and self.context.services.idle, timeout=WAIT)
        self.assertIs(picker.get_parent(), tab.form_box)
        choose = _('Choose a working folder: this recipe works in one of the granted folders.')
        pump_until(lambda: picker.note.get_mapped() and picker.note.get_text() == choose, timeout=WAIT)
        self.assertFalse(tab.run_button.get_sensitive())
        tab.start()
        pump_until(lambda: self.context.services.idle, timeout=WAIT)
        self.assertEqual((self.runtime.engine.list_tasks({})['tasks'], self.chat.call_count), ([], 0))
        # A folder chosen through the stood-in dialog, granted already: used as it is, and Run runs there.
        picker.granting.chooser = lambda widget, chosen: chosen(work)
        picker.granting.choose()
        pump_until(lambda: tab._folder == work and tab.run_button.get_sensitive(), timeout=WAIT)
        self.chat.side_effect = script(calls(made('edit', path='notes.txt', old_text='two', new_text='TWO')),
                                       answer('Tidied.'))
        self.go(tab)
        task = self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        with open(os.path.join(work, 'notes.txt'), encoding='utf-8') as stream:
            self.assertEqual(stream.read(), 'one\nTWO\nthree\n')
        record = self.storage.db.runs.get_run(task['id'])['request']
        self.assertEqual(('preset' in record, record['folder']), (False, work))
        self.assertIn('edit', self.offered())
        # What it changed is in the side pane, whose one button that is (WP-414).
        self.assertEqual(list(tab.side.buttons), ['changes'])
        pump_until(lambda: tab.side.counts['changes'].get_text() == '1', timeout=WAIT)
        self.click(tab.side.buttons['changes'])
        pump_until(lambda: [row.words.name.get_text() for row in tab.changes_panel.entries.values()] == ['notes.txt'],
                   timeout=WAIT)
        # The folder is the run's: the recipe is as it was.
        self.assertNotIn('folder', json.dumps(self.document(self.stored()[0]['id'])))

    def test_the_form_of_a_recipe_in_no_folder_has_no_folder_picker(self):
        window, _first = self.window()
        self.put(steps(('kit_read', {'key': 'a'}), name='Plain'))
        tab = self.run_recipe(window, 'Plain')
        self.have(tab, 'kit_read')
        pump_until(lambda: tab.run_button.get_sensitive(), timeout=WAIT)
        self.assertFalse(tab.works_in_folders())
        self.assertFalse(tab.folders.get_visible())
        self.assertIs(tab.folders.get_parent(), tab.form_box)

    def test_the_form_of_a_recipe_that_names_file_tools_names_them_by_their_titles_and_has_the_picker(self):
        window, _first = self.window()
        self.put({'format': 1, 'name': 'Tidy', 'prompt': 'Tidy the notes.', 'tools': ['read', 'edit']})
        tab = self.run_recipe(window, 'Tidy')
        self.assertTrue(tab.works_in_folders())
        pump_until(lambda: tab.folders.get_visible(), timeout=WAIT)
        pump_until(lambda: [title for title, _sub in self.titles(tab.form.tools)] == ['Read File, Edit File'],
                   timeout=WAIT)
        # And a tool it names that the session has switched off, by its title too.
        switch = tab.switches.switches['edit']
        pump_until(lambda: switch.get_sensitive() and tab.tools_list.get_sensitive(), timeout=WAIT)
        switch.set_active(False)
        words = _('This recipe needs tools that are switched off: {0}').format('Edit File')
        pump_until(lambda: tab.form.switched_off.get_text() == words, timeout=WAIT)

    def test_a_recipe_changed_to_work_in_a_folder_and_back_under_an_open_tab(self):
        work = self.folders()
        self.storage.db.folders.add(work, trust='trusted')
        window, _first = self.window()
        conductor = {'format': 1, 'name': 'Switch', 'prompt': 'Say hi.',
                     'roles': {'orchestrator': {'hostId': self.host['id'], 'model': 'test'}}}
        stored = self.put(conductor)
        tab = self.run_recipe(window, 'Switch')
        pump_until(lambda: tab.run_button.get_sensitive(), timeout=WAIT)
        self.assertFalse(tab.folders.get_visible())
        # Made one that works in a folder: shown again with the picker, which Run needs.
        self.put(dict(conductor, preset='agent'), stored['id'])
        self.go(tab)
        pump_until(lambda: tab.works_in_folders() and tab.sending is None and tab.folders.get_visible()
                   and tab.folders.loaded and self.context.services.idle, timeout=WAIT)
        self.assertFalse(tab.run_button.get_sensitive())
        self.assertEqual(self.runtime.engine.list_tasks({'pageSize': 10})['tasks'], [])
        tab.folders.granting.chooser = lambda widget, chosen: chosen(work)
        tab.folders.granting.choose()
        pump_until(lambda: tab._folder == work and tab.run_button.get_sensitive(), timeout=WAIT)
        # In no folder again: no picker, and the folder chosen before is not sent.
        self.put(conductor, stored['id'])
        self.go(tab)
        pump_until(lambda: not tab.works_in_folders() and tab.sending is None and not tab.folders.get_visible()
                   and tab.run_button.get_sensitive(), timeout=WAIT)
        self.assertEqual(self.runtime.engine.list_tasks({'pageSize': 10})['tasks'], [])
        self.chat.side_effect = script(answer('Hi.'))
        self.go(tab)
        task = self.reach(tab, rec.COMPLETED)
        record = self.storage.db.runs.get_run(task['id'])['request']
        self.assertNotIn('folder', record)
        self.assertNotIn('preset', record)
        self.assertFalse({'read', 'edit'} & set(self.offered()))

    def test_an_import_says_it_works_in_a_folder_and_one_in_none_does_not(self):
        window, _first = self.window()
        document = {'format': 1, 'name': 'Tidy', 'prompt': 'Tidy the notes.', 'tools': ['read', 'edit']}
        dialog = self.import_file(window, self.write('tidy.json', json.dumps(document)))
        pump_until(lambda: dialog.clean and dialog.changes.get_visible(), timeout=WAIT)
        self.assertEqual(self.titles(dialog.changes)[0][0], recipes.folder_words())
        # Its tools by their titles, the OS tools' too, which Tureen's own list leaves out.
        self.assertIn((_('Tools'), 'Read File, Edit File'), self.titles(dialog.summary))
        self.assertEqual(recipes.folder_words(), _('Works in a folder you choose, with the agent’s file and command '
                                                   'tools'))
        dialog.close()
        dialog = self.import_file(window, self.write('ask.json', json.dumps(dict(document, preset='conductor',
                                                                                 tools=['kit_read']))))
        pump_until(lambda: dialog.clean, timeout=WAIT)
        self.assertNotIn(recipes.folder_words(), [title for title, _sub in self.titles(dialog.changes)])
        dialog.close()

    def test_a_check_is_shown_on_import_and_its_form_and_its_run_marks_its_step_and_card(self):
        """WP-231: the Changes rows, the command whole and plain on its row, on the import dialog and the run form,
        which shows it and edits nothing of it; the run's check in a step of its own, its card saying it is the
        recipe's, the command run once in the folder chosen, "ask by rule", a script the test wrote there."""
        work = self.folders()
        self.storage.db.folders.add(work, trust='trusted')
        self.runtime.engine.containment = contain.Check(contain.ASK_BY_RULE, contain.SWITCHED_OFF, 'Not contained.')
        for name, content in (('check.sh', 'echo checking\ntest -f done.txt\n'), ('done.txt', 'ok\n')):
            with open(os.path.join(work, name), 'w', encoding='utf-8') as stream:
                stream.write(content)
        command = "sh check.sh '<b>bold</b>'"
        document = {'format': 1, 'name': 'Checked', 'preset': 'agent', 'prompt': 'Finish it.',
                    'roles': {'orchestrator': {'hostId': self.host['id'], 'model': 'test'}},
                    'check': {'command': command, 'tries': 2}}
        expected = [recipes.folder_words(), *recipes.check_words({'command': command, 'tries': 2})]
        self.assertEqual(expected[1:], [
            f'When the run ends, runs this command in the folder: {command}',
            'If it fails, the model is told and may fix the work, up to 2 times, before the run fails.'])
        window, _first = self.window()
        dialog = self.import_file(window, self.write('checked.json', json.dumps(document)))
        pump_until(lambda: dialog.clean and dialog.changes.get_visible(), timeout=WAIT)
        self.assertEqual([title for title, _sub in self.titles(dialog.changes)], expected)
        self.assertFalse(any(row.get_use_markup() for row in dialog.changes.rows))
        self.click(dialog.action_button)
        pump_until(lambda: dialog.closed and window.recipes.dialog is None, timeout=WAIT)
        tab = self.run_recipe(window, 'Checked')
        pump_until(lambda: [title for title, _sub in self.titles(tab.form.changes)] == expected, timeout=WAIT)
        self.assertFalse(any(row.get_use_markup() for row in tab.form.changes.rows))
        self.assertFalse(any(isinstance(row, Adw.EntryRow) for row in tab.form.changes.rows))
        tab.folders.granting.chooser = lambda widget, chosen: chosen(work)
        tab.folders.granting.choose()
        pump_until(lambda: tab._folder == work and tab.run_button.get_sensitive(), timeout=WAIT)
        self.chat.side_effect = script(answer('Done.'))
        self.go(tab)
        self.reach(tab, *rec.WAITING)
        asked = self.question(tab).large
        pump_until(lambda: asked.facts.get_text().split('\n')[0] == _(
            'The recipe’s check: Tureen runs it in the working folder once the model has answered, and the run '
            'completes only when it passes.'), timeout=WAIT)
        self.press(asked, _('Allow Once'))
        task = self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual(self.chat.call_count, 1)
        pump_until(lambda: _('The recipe’s check, run {0}').format(1) in self.headings(tab), timeout=WAIT)
        card = self.card(tab, 'shell')
        pump_until(lambda: card.line.get_text().startswith(_('The recipe’s check'))
                   and card.state.get_text() == _('Done'), timeout=WAIT)
        self.assertEqual(self.storage.db.runs.get_run(task['id'])['request']['folder'], work)
        # The recipe kept is the file's: nothing on the form changed it.
        self.assertEqual(self.document(self.stored()[0]['id']), document)

    def test_a_task_in_a_folder_saved_works_in_one_with_no_folder_or_preset_and_its_run_is_not_saved_as_steps(self):
        work = self.folders()
        self.storage.db.folders.add(work, trust='trusted')
        window, _first = self.window()
        tab = window.new_agent_tab()
        self.agents.append(tab)
        pump_until(lambda: not tab.loading and not tab.tools_unread() and tab.folders.loaded
                   and self.context.services.idle, timeout=WAIT)
        tab.folders.working_choice.set_selected(1)
        pump_until(lambda: tab._folder == work, timeout=WAIT)
        self.assertFalse(tab.save_run_button.get_sensitive())
        self.assertEqual(tab.save_run_button.get_tooltip_text(), _(
            'A run that worked in a folder is not saved as steps: a recipe’s fixed steps write no file and run no '
            'command. Save Task as Recipe saves its task instead.'))
        tab.chat_input.entry.restore_draft('Tidy the notes.')
        tab.draft.changed()
        dialog = self.save_dialog(tab, tab.save_task_button)
        dialog.name_row.set_text('Tidy')
        pump_until(lambda: dialog.action_button.get_sensitive() and dialog.changes.get_visible(), timeout=WAIT)
        self.assertEqual(self.titles(dialog.changes)[0][0], recipes.folder_words())
        # Every tool by its title, the OS tools' as Tureen's.
        titles = {tool['name']: tool['title'] for tool in self.runtime.engine.list_tools({'preset': 'agent'})['tools']}
        (shown, _none), = self.titles(dialog.tools)
        # The loop's own tools, the plan (WP-265) and the tools of sub-agents (WP-262), on in the one default, are never
        # a recipe's.
        self.assertTrue(set(presets.OWN_TOOLS) <= set(tab._offered()))
        # Nor are the tools of an agent's notes (WP-374).
        self.assertTrue(set(presets.MEMORY_TOOLS) <= set(tab._offered()))
        # Nor is the host's search, on by the agent's default alone (WP-379).
        self.assertIn(presets.SEARCH, tab._offered())
        self.assertEqual(shown, ', '.join(titles[name] for name in tab._offered()
                                          if name not in (*presets.LOOP_TOOLS, presets.SEARCH)))
        self.assertNotIn(titles[presets.PLAN], shown)
        self.assertIn('Read File', shown)
        self.click(dialog.action_button)
        pump_until(lambda: dialog.closed, timeout=WAIT)
        stored, = self.stored()
        document = self.document(stored['id'])
        self.assertEqual(('preset' in document, document['prompt']), (False, 'Tidy the notes.'))
        self.assertIn('read', document['tools'])
        self.assertTrue(recipes.works_in_folder(document))
        self.assertNotIn(work, json.dumps(document))
        self.assertNotIn('check', document)  # Save Task as Recipe writes no check (WP-231)
        # Exported and imported, it is the same recipe.
        path = os.path.join(self.temp.name, 'tidy.json')
        saving, finishing = saved_to(path)
        with saving, finishing:
            window.activate_action('win.recipe_export', GLib.Variant('s', stored['id']))
            pump_until(lambda: os.path.exists(path) and os.path.getsize(path) > 0 and self.context.services.idle,
                       timeout=WAIT)
        with open(path, encoding='utf-8') as stream:
            self.assertNotIn('preset', json.load(stream))
        self.runtime.engine.delete_recipe({'id': stored['id']})
        pump_until(lambda: not window.recipes.items, timeout=WAIT)
        dialog = self.import_file(window, path)
        pump_until(lambda: dialog.clean and dialog.action_button.get_visible(), timeout=WAIT)
        self.click(dialog.action_button)
        pump_until(lambda: dialog.closed and window.recipes.dialog is None, timeout=WAIT)
        imported, = self.stored()
        self.assertEqual(self.document(imported['id']), document)

    # The tab's layout (WP-237): the run's area and the form split by a handle, the form scrolling by itself. Each
    # waits for the allocation it reads; nothing depends on the monitor's size, only on the tab's and the window's.
    # A recipe that works in a folder scrolls its folder picker with the form, so the half rule holds for it too.

    def grant(self, count):
        """`count` folders made and granted to the agent, the further folders' list as long."""
        temp = tempfile.TemporaryDirectory(prefix='tureen-recipe-view-')
        self.addCleanup(temp.cleanup)
        for number in range(count):
            path = os.path.join(os.path.realpath(temp.name), f'granted{number}')
            os.makedirs(path)
            self.runtime.engine.add_folder({'path': path})

    def recipe(self, name, count, preset='conductor'):
        """A prompt recipe `name` with `count` variables, its orchestrator bound; one whose preset is `agent` works
        in a folder and shows the folder picker."""
        names = [f'v{number}' for number in range(count)]
        prompt = 'Say ' + ' '.join('{{' + each + '}}' for each in names) + '.'
        document = {'format': 1, 'name': name, 'prompt': prompt,
                    'variables': [{'name': each, 'type': 'text', 'label': f'Value {each}', 'default': 'x'}
                                  for each in names],
                    'roles': {'orchestrator': {'hostId': self.host['id'], 'model': 'test'}}}
        if preset == 'agent':
            document['preset'] = 'agent'
        return self.put(document)

    def laid(self, name, height=720):
        """The recipe `name` run in a window of 900 by `height` pixels: its tab, once its handle is placed."""
        window, _first = self.window()
        window.set_default_size(900, height)
        tab = self.run_recipe(window, name)
        # Placed, and allocated as placed: the timeline, alone in the run's area here, has the handle's position.
        pump_until(lambda: tab.split is not None and tab.split.placed and tab.get_height() > 0
                   and tab.timeline.get_height() == tab.split.get_position(), timeout=WAIT)
        return window, tab

    def in_view(self, widget, window):
        """Whether `widget` is mapped and lies whole within the height of `window` (or of another widget)."""
        found, box = widget.compute_bounds(window)
        return widget.get_mapped() and found and box.get_y() >= 0 \
            and box.get_y() + box.get_height() <= window.get_height() + 1

    def until_laid(self, tab, window, condition):
        """`pump_until` the `condition`; when it times out, the heights it read, said."""
        try:
            pump_until(condition, timeout=WAIT)
        except AssertionError:
            def bounds(widget):
                found, box = widget.compute_bounds(window)
                return (round(box.get_y()), round(box.get_height())) if found else None
            adjustment = tab.form_scroller.get_vadjustment()
            raise AssertionError(
                f'window {window.get_width()}x{window.get_height()}, tab {tab.get_height()}, position '
                f'{tab.split.get_position()} of {tab.split.get_property("min-position")}..'
                f'{tab.split.get_property("max-position")}, timeline {tab.timeline.get_height()}, editor '
                f'{tab.editor.get_height()}, scroller {tab.form_scroller.get_height()} '
                f'(upper {adjustment.get_upper()}, page {adjustment.get_page_size()}), run {bounds(tab.run_button)}, '
                f'note {bounds(tab.folders.note)}, '
                f'editor sizes {tab.editor.measure(Gtk.Orientation.VERTICAL, tab.split.get_width())}') from None

    def half(self, tab):
        """Whether the run's timeline has at least half of the tab's height."""
        return tab.timeline.get_height() * 2 >= tab.get_height() - 1

    def least(self, tab):
        """Whether the editor has its least height (with its margins), the handle as far down as it goes."""
        editor = tab.editor
        given = editor.get_height() + editor.get_margin_top() + editor.get_margin_bottom()
        return given <= editor.measure(Gtk.Orientation.VERTICAL, tab.split.get_width())[0] + 1

    def scrolls(self, tab):
        adjustment = tab.form_scroller.get_vadjustment()
        return adjustment.get_upper() > adjustment.get_page_size() + 1

    def test_a_long_form_scrolls_by_itself_under_a_run_s_area_of_half_the_tab_run_in_view(self):
        self.recipe('Long', 40)
        window, tab = self.laid('Long')
        self.until_laid(tab, window, lambda: self.half(tab) and self.scrolls(tab)
                        and self.in_view(tab.run_button, window))
        self.assertGreaterEqual(tab.timeline.get_height() * 2, tab.get_height() - 1)
        self.assertLess(tab.form_scroller.get_height(), tab.form.get_height())
        self.assertEqual(tab.form_scroller.get_policy()[1], Gtk.PolicyType.AUTOMATIC)
        self.assertIs(tab.split.get_start_child().get_first_child(), tab.timeline)
        self.assertIs(tab.split.get_end_child(), tab.editor)
        self.assertIs(tab.form_scroller.get_parent(), tab.editor)
        self.assertIs(tab.form.get_parent(), tab.form_box)
        self.assertFalse(tab.folders.get_visible())

    def test_a_long_form_in_a_folder_scrolls_with_the_folder_picker_under_half_the_tab_run_in_view(self):
        self.grant(12)
        self.recipe('Long', 40, preset='agent')
        window, tab = self.laid('Long')
        picker = tab.folders
        self.until_laid(tab, window, lambda: picker.loaded and len(picker.paths()) == 12 and self.half(tab)
                        and self.scrolls(tab) and self.in_view(tab.run_button, window))
        self.assertGreaterEqual(tab.timeline.get_height() * 2, tab.get_height() - 1)
        self.assertGreaterEqual(tab.form_scroller.get_height(), FORM_LEAST)
        # The picker scrolls with the form; Run alone, with the line on why it is off, is pinned under them.
        self.assertIs(picker.get_parent(), tab.form_box)
        self.assertIs(tab.form_box.get_first_child(), tab.form)
        self.assertTrue(tab.form_box.is_ancestor(tab.form_scroller))
        self.assertIs(picker.note.get_parent(), tab.editor)
        self.assertIs(tab.run_button.get_parent().get_parent(), tab.editor)
        # The handle dragged as far down as it goes but folding (its lowest folds it, WP-269): a few lines of the form
        # and Run stay in view.
        lowest = tab.split.get_property('max-position') - 1
        tab.split.set_position(lowest)
        self.until_laid(tab, window, lambda: tab.split.get_position() == lowest and not tab.folded
                        and self.least(tab) and self.in_view(tab.run_button, window)
                        and tab.form_scroller.get_height() >= FORM_LEAST)

    def test_a_recipe_in_a_folder_keeps_half_in_a_window_as_low_as_it_goes(self):
        self.grant(12)
        self.recipe('Long', 40, preset='agent')
        window, tab = self.laid('Long', height=1)  # the window held at its least height
        # At its least height the window cuts off the foot of whatever its pages hold (its height request is less
        # than its header and its pages' own least height), a recipe's tab or not: Run is held within the tab here.
        self.until_laid(tab, window, lambda: tab.folders.loaded and len(tab.folders.paths()) == 12
                        and window.get_height() <= window.measure(Gtk.Orientation.VERTICAL, window.get_width())[0] + 1
                        and self.half(tab) and self.in_view(tab.run_button, tab))
        self.assertGreaterEqual(tab.form_scroller.get_height(), FORM_LEAST)

    def test_why_run_is_off_is_in_view_by_run_whatever_the_form_s_length(self):
        self.grant(1)
        self.recipe('Long', 40, preset='agent')
        window, tab = self.laid('Long')
        words = _('Choose a working folder: this recipe works in one of the granted folders.')
        note = tab.folders.note
        self.until_laid(tab, window, lambda: note.get_text() == words and note.get_visible()
                        and self.scrolls(tab) and self.in_view(note, window) and self.in_view(tab.run_button, window))
        self.assertFalse(tab.run_button.get_sensitive())
        self.assertFalse(note.is_ancestor(tab.form_scroller))
        found, line = note.compute_bounds(window)
        found_run, run = tab.run_button.compute_bounds(window)
        self.assertTrue(found and found_run)
        self.assertLessEqual(line.get_y() + line.get_height(), run.get_y() + 1)  # just above Run
        self.assertGreater(line.get_y(), tab.form_scroller.compute_bounds(window)[1].get_y())

    def test_a_short_form_has_its_natural_height_and_the_run_s_area_the_rest(self):
        self.recipe('Short', 0, preset='conductor')
        window, tab = self.laid('Short')
        editor = tab.editor

        def natural():
            return editor.measure(Gtk.Orientation.VERTICAL, tab.split.get_width())[1]

        def given():
            return editor.get_height() + editor.get_margin_top() + editor.get_margin_bottom()
        pump_until(lambda: editor.get_height() > 0 and abs(given() - natural()) <= 1 and self.half(tab), timeout=WAIT)
        self.assertLessEqual(abs(given() - natural()), 1)
        self.assertFalse(self.scrolls(tab))
        self.assertTrue(self.in_view(tab.run_button, window))

    def test_the_handle_moved_gives_the_run_s_area_more_and_run_stays_in_view(self):
        self.recipe('Long', 40)
        window, tab = self.laid('Long')
        self.until_laid(tab, window, lambda: self.half(tab) and self.in_view(tab.run_button, window))
        before = tab.timeline.get_height()
        step = min(120, tab.split.get_property('max-position') - 1 - tab.split.get_position())  # its lowest folds
        self.assertGreaterEqual(step, 40)
        tab.split.set_position(tab.split.get_position() + step)
        self.until_laid(tab, window, lambda: tab.timeline.get_height() >= before + step - 1
                        and self.in_view(tab.run_button, window))
        # Dragged as far as it goes either way, down short of folding (WP-269): neither side is made smaller than its
        # least height.
        lowest = tab.split.get_property('max-position') - 1
        tab.split.set_position(lowest)
        self.until_laid(tab, window, lambda: tab.split.get_position() == lowest and not tab.folded
                        and self.in_view(tab.run_button, window) and tab.form_scroller.get_height() >= FORM_LEAST)
        tab.split.set_position(tab.split.get_property('min-position'))
        pump_until(lambda: tab.split.get_position() == tab.split.get_property('min-position')
                   and tab.timeline.get_height() >= RUN_AREA_LEAST, timeout=WAIT)
        self.assertTrue(self.in_view(tab.run_button, window))

    def test_a_form_drawn_again_keeps_the_handle_where_it_is(self):
        stored = self.recipe('Long', 40)
        window, tab = self.laid('Long')
        self.until_laid(tab, window, lambda: self.half(tab) and self.in_view(tab.run_button, window))
        moved = tab.split.get_position() - 80  # the form given more of the height
        tab.split.set_position(moved)
        pump_until(lambda: tab.split.get_position() == moved, timeout=WAIT)
        old = tab.form
        tab._show_recipe(self.runtime.engine.get_recipe({'id': stored['id']}), None)
        pump_until(lambda: tab.form is not old and tab.form.get_mapped() and tab.form.get_height() > 0
                   and self.scrolls(tab) and self.in_view(tab.run_button, window), timeout=WAIT)
        self.assertEqual(tab.split.get_position(), moved)

    def test_the_new_agent_s_own_tab_begins_at_two_fifths_and_a_recipe_s_by_its_form(self):
        """A session's tab has the same handle, placed at two fifths (`share`); a recipe's places its form by its height."""
        window, _first = self.window()
        tab = self.opened(window.new_agent_tab())
        self.assertIsInstance(tab.split, RunSplit)
        self.assertEqual(tab.split.share, 2 / 5)
        self.assertIs(tab.editor.get_parent(), tab.split)
        self.recipe('Short', 1)
        recipe_tab = self.run_recipe(window, 'Short')
        self.assertIsNone(recipe_tab.split.share)

    def test_a_recipe_s_menu_sits_in_run_s_row_after_run_and_stop_and_offers_what_recipe_mode_leaves(self):
        """WP-269, mended in WP-272: in recipe mode the menu of the tab's actions is taken out of the agent's row,
        which is not shown, and put in Run's, after Run and Stop; shown while one of the actions recipe mode leaves
        is, Revert All…, and offering it alone."""
        self.grant(1)
        self.recipe('Short', 1, preset='agent')
        window, tab = self.laid('Short')
        self.assertIs(tab.menu_button.get_parent(), tab.line)
        self.assertIs(tab.menu_button.get_prev_sibling(), tab.stop_button)
        self.assertIsNone(tab.menu_button.get_next_sibling())
        self.assertIsNone(tab.agent_row.get_parent())
        self.assertFalse(tab.menu_button.get_visible())  # nothing to offer before a run
        actions = (tab.save_agent_button, tab.save_changes_button, tab.discard_button, tab.save_run_button,
                   tab.save_task_button, tab.revert_all_button)
        # A run that left changes to revert: the menu shows in Run's row, with Revert All… alone in it.
        with patch.object(tab.rows.reverting, 'run_state', return_value=(True, ['changed'])):
            tab._changed()
            pump_until(lambda: tab.menu_button.get_mapped() and tab.revert_all_button.get_visible(), timeout=WAIT)
            self.assertEqual([button for button in actions if button.get_visible()], [tab.revert_all_button])
            tab.menu_button.popup()
            pump_until(lambda: tab.revert_all_button.get_mapped(), timeout=WAIT)
            tab.menu_button.popdown()
            pump_until(lambda: not tab.revert_all_button.get_mapped(), timeout=WAIT)

    def test_a_recipe_s_tab_folds_to_run_s_row_which_says_the_recipe_and_its_folder_and_run_folds_it(self):
        """WP-269 in recipe mode: the fold's button is in the row that holds Run, after the project (WP-434); folded, that row alone shows, with
        the recipe's name and the working folder; Run folds it once the engine has the run, and its end leaves it
        so."""
        self.grant(1)
        self.recipe('Short', 1, preset='agent')
        window, tab = self.laid('Short')
        self.assertIs(tab.line.get_first_child(), tab.project)
        self.assertIs(tab.project.get_next_sibling(), tab.fold_button)
        self.assertIs(tab.run_button.get_parent(), tab.line)
        self.assertIs(tab.line.get_parent(), tab.editor)
        self.click(tab.fold_button)
        pump_until(lambda: tab.folded and tab.line_label.get_mapped() and not tab.form_scroller.get_mapped()
                   and not tab.folders.note.get_visible()
                   and tab.line_label.get_text() == ' · '.join(['Short', _('No folder chosen')]), timeout=WAIT)
        self.assertTrue(tab.run_button.get_mapped())
        self.assertFalse(tab.run_button.get_sensitive())
        self.assertFalse(tab.menu_button.get_visible())
        tab.folders.working_choice.set_selected(1)
        pump_until(lambda: tab.run_button.get_sensitive()
                   and tab.line_label.get_text() == ' · '.join(['Short', 'granted0']), timeout=WAIT)
        # Opened, the form is there again, and Run run from it folds it.
        self.click(tab.fold_button)
        pump_until(lambda: not tab.folded and tab.form_scroller.get_mapped(), timeout=WAIT)
        self.chat.side_effect = script(answer('Said.'))
        self.go(tab)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        pump_until(lambda: tab.folded and not tab.form_scroller.get_mapped() and tab.run_button.get_mapped(),
                   timeout=WAIT)

if __name__ == '__main__':
    Adw.init()
    unittest.main()
