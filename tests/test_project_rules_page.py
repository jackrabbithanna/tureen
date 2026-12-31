"""A project's approval rules in the window, without a card (step 23, WP-439), from a real window over a real engine, in folders the
test made and with no model called: Preferences' groups, a project each, as rules, names and folders change; **Add Never…** from
there and from the project's page, by its real buttons, with what the store holds after; the page's line; and what the dialog of
the project's folders says before a change, beside where the rules hold after. The calls are `test_project_never`'s. Needs a display."""
import threading
import unittest
from unittest.mock import patch

import test_projects_view
from src.preferences import CommandRulesList, McpRulesList, RulesList
from src.widgets.project_dialogs import ProjectDialog
from src.widgets.project_page import rules_words
from src.widgets.project_rules import AddNeverDialog
from test_ui import pump_until

WAIT = 15
MARKUP = '<b>&amp; “all”'
HEADING = f'Project: {MARKUP}'
NOWHERE = 'Holds nowhere: none of its folders is a folder of the project now.'


class Slow:
    """An engine whose calls `names` wait for `go` before they are made, each counted in `begun`; every other goes through."""

    def __init__(self, engine, *names):
        self.engine, self.names, self.go, self.begun = engine, names, threading.Event(), []

    def __getattr__(self, name):
        real = getattr(self.engine, name)
        if name not in self.names:
            return real

        def call(*args, **kwargs):
            self.begun.append(name)
            if not self.go.wait(WAIT):
                raise AssertionError(f'{name} was held for good')
            return real(*args, **kwargs)
        return call


class RulesCase(test_projects_view.ProjectsViewCase):
    def rule(self, *args, **named) -> str:
        """A rule written as an answer writes one, with its notice; its id."""
        made = self.storage.submit(self.storage.db.rules.add, *args, **named)
        pump_until(made.done, timeout=WAIT)
        return str(made.result())

    def every(self) -> list:
        rules = self.storage.db.rules
        return [*rules.rules(), *rules.of_projects()]

    def preferences(self, window):
        window.show_preferences()
        dialog = window.preferences
        pump_until(lambda: dialog.get_mapped() and dialog.loaded, timeout=WAIT)
        return dialog

    def column(self, dialog, kind):
        found = next(row for row in dialog.column_rows if type(row) is kind)
        pump_until(lambda: found.loaded, timeout=WAIT)
        return found

    def shown(self, rules) -> dict:
        """The groups in view: each heading, with its rules' titles."""
        found, box = {}, rules.projects.get_first_child()
        while box is not None:
            group = next(each for each in rules.groups.values() if each['box'] is box)
            found[group['heading'].get_text()] = [row.get_title() for row in group['rows'].values()]
            box = box.get_next_sibling()
        return found if rules.projects.get_visible() else {}

    def is_shown(self, rules, expected):
        try:
            pump_until(lambda: self.shown(rules) == expected, timeout=WAIT)
        except AssertionError:
            self.assertEqual(self.shown(rules), expected)

    def asks(self, view):
        """Add Never… pressed on the project's page: its dialog, the rules read."""
        self.click(view.page.never_button)
        return self.never_dialog(lambda: next((each for each in view.dialogs if isinstance(each, AddNeverDialog)), None))

    def quiet(self, view):
        self.settle(view)
        pump_until(lambda: self.context.services.idle and not self.storage.pending_callbacks, timeout=WAIT)

    def lines(self, rules, project, rule) -> list:
        """What a project's rule says under its title, but for when it was made and used."""
        return [line for line in rules.groups[project]['rows'][rule].get_subtitle().split('\n')
                if not line.startswith(('Added ', 'Never used'))]

    def never_dialog(self, get):
        pump_until(lambda: get() is not None and get().get_mapped() and get().rules is not None, timeout=WAIT)
        return get()


class PreferencesTests(RulesCase):
    def test_each_project_with_rules_has_a_group_that_follows_what_changes(self):
        kept, gone = self.folder('kept', granted=True), self.folder('gone', granted=True)
        heron = self.put(name=MARKUP, folder=kept, folders=[gone])
        crane, bare = self.put(name='Crane', folder=kept), self.put(name='Bare')
        window, _view = self.section()
        dialog = self.preferences(window)
        rules, commands = self.column(dialog, RulesList), self.column(dialog, CommandRulesList)
        self.assertEqual((rules.placeholder.get_label(), self.shown(rules)), ('No remembered rules', {}))
        self.assertEqual(commands.placeholder.get_label(), 'No command rule: each command asks as the mode above says')
        self.assertFalse(self.column(dialog, McpRulesList).projects.get_visible())
        # From a card, while Preferences is open.
        make = self.rule('command', prefix=['make'], project_id=heron, folders=[kept, gone])
        self.is_shown(rules, {HEADING: ['Always allow commands starting with make']})
        self.is_shown(commands, {HEADING: ['make']})
        self.assertEqual((rules.placeholder.get_label(), rules.rows), ('No remembered rules for everywhere', {}))
        self.assertEqual(commands.placeholder.get_label(), 'No command rule for everywhere: each command asks as the mode above '
                                                           'says, but where a project below has a rule')
        self.assertFalse(rules.groups[heron]['heading'].get_use_markup() or rules.groups[heron]['rows'][make].get_use_markup())
        self.assertEqual(self.lines(rules, heron, make), [f'Holds in {kept}', f'Holds in {gone}'])
        everywhere = self.rule('tool', tool='kit_read')
        never = self.rule('tool', 'deny', tool='kit_network', project_id=crane)
        both = {HEADING: ['Always allow commands starting with make'], 'Project: Crane': ['Never allow kit_network']}
        pump_until(lambda: self.shown(rules) == both and list(rules.rows) == [everywhere], timeout=WAIT)
        self.assertEqual(self.lines(rules, crane, never), [])
        self.assertEqual(self.shown(commands), {HEADING: ['make']})  # the Folders page has commands alone
        # A folder taken out, then the last one.
        engine = self.runtime.engine
        engine.put_project({'id': heron, 'folders': []})
        no_more = '{}: No longer a folder of the project'
        for each in (rules, commands):
            pump_until(lambda: [line for line in self.lines(each, heron, make) if line.startswith('Holds in') or line.endswith('project')] ==
                       [f'Holds in {kept}', no_more.format(gone)], timeout=WAIT)
        engine.put_project({'id': heron, 'folder': None})
        pump_until(lambda: self.lines(rules, heron, make) == [NOWHERE, no_more.format(kept), no_more.format(gone)], timeout=WAIT)
        # Renamed, and one archived: its rules still hold in its sessions, and it takes no new one here.
        engine.put_project({'id': heron, 'name': 'Zebra <i>'})
        engine.put_project({'id': crane, 'archived': True})
        pump_until(lambda: list(self.shown(rules)) == ['Project: Zebra <i>', 'Project: Crane (archived)'], timeout=WAIT)
        self.assertEqual([rules.groups[each]['add'].get_visible() for each in (heron, crane)], [True, False])
        self.assertNotIn(bare, rules.groups)
        # Each is removable; a group goes with its last rule, or with its project.
        dialog.set_visible_page_name('tools')
        pump_until(lambda: self.context.services.idle and not self.storage.pending_callbacks
                   and rules.buttons[never].get_mapped(), timeout=WAIT)
        self.click(rules.buttons[never])
        pump_until(lambda: list(self.shown(rules)) == ['Project: Zebra <i>'], timeout=WAIT)
        engine.delete_project({'id': heron})
        pump_until(lambda: self.shown(rules) == {} and self.shown(commands) == {}, timeout=WAIT)
        self.assertEqual([str(rule['id']) for rule in self.every()], [everywhere])

    def test_a_never_of_an_allowance_for_everywhere_is_added_by_the_buttons(self):
        heron = self.put(name=MARKUP)
        tool, command = self.rule('tool', tool='kit_network'), self.rule('command', prefix=['make'])
        self.rule('tool', 'deny', tool='kit_paid')
        self.rule('tool', tool='kit_site', profile='mcp')
        self.rule('tool', 'deny', tool='kit_read', project_id=heron)
        window, _view = self.section()
        dialog = self.preferences(window)
        dialog.set_visible_page_name('tools')
        rules = self.column(dialog, RulesList)
        pump_until(lambda: heron in rules.groups, timeout=WAIT)
        self.click(rules.groups[heron]['add'])
        asked = self.never_dialog(lambda: rules.dialog)
        self.assertEqual([row.get_title() for row in asked.rows.values()], ['Always allow kit_network', 'Always allow commands starting with make'])
        self.assertIn(MARKUP, asked.about.get_text())
        self.assertFalse(asked.about.get_use_markup() or asked.add_button.get_sensitive())
        asked.checks[tool].set_active(True)
        # A rule for everywhere removed meanwhile: the list follows, and the one chosen stays chosen.
        self.runtime.engine.delete_rule({'id': command})
        pump_until(lambda: list(asked.rows) == [tool] and asked.checks[tool].get_active(), timeout=WAIT)
        kept = self.every()
        self.click(asked.add_button)
        pump_until(lambda: asked.closed and 'Never allow kit_network' in self.shown(rules)[HEADING], timeout=WAIT)
        made, = [rule for rule in self.every() if rule not in kept]
        self.assertEqual((made['effect'], made['project_id'], made['tool'], made['added_by']), ('deny', heron, 'kit_network', 'preferences'))
        self.assertEqual([rule for rule in self.every() if rule != made], kept)
        self.assertEqual(list(rules.rows)[0], tool)

    def test_the_rule_chosen_that_goes_leaves_nothing_chosen(self):
        heron = self.put(name='Heron')
        tool = self.rule('tool', tool='kit_network')
        _window, view = self.section()
        self.click(view.page.never_button)
        asked = self.never_dialog(lambda: next((each for each in view.dialogs if isinstance(each, AddNeverDialog)), None))
        asked.checks[tool].set_active(True)
        self.assertTrue(asked.add_button.get_sensitive())
        self.runtime.engine.delete_rule({'id': tool})
        pump_until(lambda: not asked.rows and not asked.add_button.get_sensitive(), timeout=WAIT)
        self.assertEqual(self.storage.db.rules.rules(project_id=heron), [])
        asked.force_close()


    def test_the_same_rule_for_everywhere_and_two_projects_is_under_each_heading_and_removed_alone(self):
        heron, crane = self.put(name='Heron'), self.put(name='Crane')
        ids = [self.rule('tool', 'deny', tool='kit_network', project_id=each) for each in (None, heron, crane)]
        window, _view = self.section()
        dialog = self.preferences(window)
        dialog.set_visible_page_name('tools')
        rules = self.column(dialog, RulesList)
        words = 'Never allow kit_network'

        def stand(everywhere, **groups):
            pump_until(lambda: (list(rules.rows), {name: list(rules.groups[each]['rows']) for name, each in
                                                   (('heron', heron), ('crane', crane)) if each in rules.groups}) ==
                       (everywhere, {name: [each] for name, each in groups.items()}), timeout=WAIT)

        def denied():
            found = self.storage.db.rules.matching
            return [bool(found('agent', tool='kit_network', project_id=each)) for each in (None, heron, crane)]
        stand([ids[0]], heron=ids[1], crane=ids[2])
        self.assertEqual(self.shown(rules), {'Project: Crane': [words], 'Project: Heron': [words]})
        self.assertEqual([row.get_title() for row in rules.rows.values()], [words])
        for gone, left, holds in ((1, dict(crane=ids[2]), [True] * 3), (0, dict(crane=ids[2]), [False, False, True])):
            pump_until(lambda: self.context.services.idle and not self.storage.pending_callbacks
                       and rules.buttons[ids[gone]].get_mapped(), timeout=WAIT)
            self.click(rules.buttons[ids[gone]])
            stand([ids[0]] if gone else [], **left)
            self.assertEqual(denied(), holds)

    def test_a_command_s_first_line_says_no_more_than_is_so(self):
        kept, gone = self.folder('kept', granted=True), self.folder('gone', granted=True)
        heron = self.put(name='Heron', folder=kept)
        some, none, never = (self.rule('command', *effect, prefix=[word], project_id=heron, folders=folders) for word, effect, folders in (
            ('make', (), [kept, gone]), ('true', (), [gone]), ('rm', ('deny',), None)))
        window, _view = self.section()
        rules = self.column(self.preferences(window), CommandRulesList)
        pump_until(lambda: heron in rules.groups and len(rules.groups[heron]['rows']) == 3, timeout=WAIT)
        first = {rule: row.get_subtitle().split('\n')[0] for rule, row in rules.groups[heron]['rows'].items()}
        self.assertEqual(first, {some: 'Allow in this project: runs without asking in the folders below', none: NOWHERE,
                                 never: 'Never: refused without asking'})

    def test_a_group_wanted_by_a_read_that_failed_is_not_brought_into_view_later(self):
        heron = self.put(name='Heron')
        self.rule('tool', 'deny', tool='kit_network', project_id=heron)
        window, _view = self.section()
        dialog = self.preferences(window)
        rules = self.column(dialog, RulesList)
        pump_until(lambda: heron in rules.groups and self.context.services.idle, timeout=WAIT)
        with patch('src.preferences.read_rules', side_effect=OSError('No.')) as read, self.assertLogs('src.preferences', 'ERROR'):
            dialog.show_project_rules(heron)
            pump_until(lambda: read.called and not rules._reading, timeout=WAIT)
        with patch.object(rules.groups[heron]['add'], 'grab_focus') as focused:
            self.rule('tool', tool='kit_read')
            pump_until(lambda: len(rules.rows) == 1 and self.context.services.idle, timeout=WAIT)
            self.assertIsNone(rules._wanted)
            focused.assert_not_called()


class PageTests(RulesCase):
    def line(self, view) -> str:
        return next(iter(view.page.approvals.rows.values())).get_title()

    def test_the_page_counts_them_leads_to_them_and_adds_a_never(self):
        kept = self.folder('kept', granted=True)
        heron = self.put(name=MARKUP, folder=kept)
        self.rule('tool', tool='kit_read')
        window, view = self.section(size=(1000, 1100))
        pump_until(lambda: view.page.approvals.rows, timeout=WAIT)
        self.assertEqual(self.line(view), 'No approval rule of its own')
        self.assertFalse(next(iter(view.page.approvals.rows.values())).get_activatable())
        make = self.rule('command', prefix=['make', 'check'], project_id=heron, folders=[kept])
        pump_until(lambda: self.line(view) == '1 approval rule: 1 allow, 0 never', timeout=WAIT)

        def asked():
            self.click(view.page.never_button)
            return self.never_dialog(lambda: next((each for each in view.dialogs if isinstance(each, AddNeverDialog)), None))
        # No command: said here, and nothing is written.
        dialog = asked()
        kept_rules = self.every()
        for words in ('make && rm', '$HOME/x', 'make |', '"open'):
            dialog.command.set_text(words)
            self.click(dialog.add_button)
            self.assertTrue(dialog.error.get_visible() and dialog.error.get_text().startswith('Write how one command begins'))
        self.assertEqual(self.every(), kept_rules)
        # The words of the project's own allowance: it becomes the Never, and the page says so.
        dialog.command.set_text('make check')
        self.assertFalse(dialog.error.get_visible())
        with patch.object(view.page, 'say') as said:
            self.click(dialog.add_button)
            pump_until(lambda: self.line(view) == '1 approval rule: 0 allow, 1 never' and said.called, timeout=WAIT)
        said.assert_called_once_with(f'{MARKUP} allowed this until now. It is refused there from the next call.')
        rule, = self.storage.db.rules.rules(project_id=heron)
        self.assertEqual((str(rule['id']), rule['effect'], rule['folders']), (make, 'deny', None))
        pump_until(lambda: not view.dialogs, timeout=WAIT)
        self.settle(view)
        # The line leads to the project's group in Preferences.
        next(iter(view.page.approvals.rows.values())).emit('activated')
        pump_until(lambda: window.preferences is not None and window.preferences.get_mapped(), timeout=WAIT)
        rules = self.column(window.preferences, RulesList)
        pump_until(lambda: window.preferences.get_visible_page_name() == 'tools'
                   and window.preferences.get_root().get_focus() is rules.groups[heron]['add'], timeout=WAIT)
        window.preferences.get_root().set_focus(None)
        # An archived project takes no new one.
        self.runtime.engine.put_project({'id': heron, 'archived': True})
        pump_until(lambda: not view.page.never_button.get_visible() or view.page.project_id != heron, timeout=WAIT)

    def test_what_is_refused_by_the_engine_is_said_in_the_dialog(self):
        heron = self.put(name='Heron')
        _window, view = self.section()
        self.click(view.page.never_button)
        dialog = self.never_dialog(lambda: next((each for each in view.dialogs if isinstance(each, AddNeverDialog)), None))
        self.runtime.engine.put_project({'id': heron, 'archived': True})
        dialog.command.set_text('make')
        self.click(dialog.add_button)
        pump_until(dialog.error.get_visible, timeout=WAIT)
        self.assertEqual(dialog.error.get_text(), 'The project Heron is archived. Make it active again first.')
        self.assertEqual((self.every(), dialog.command.get_text()), ([], 'make'))
        dialog.force_close()

    def test_a_host_removed_takes_its_rules_from_the_page_s_count(self):
        heron = self.put(name='Heron')
        host = self.runtime.engine.add_host({'name': 'Far', 'url': 'http://localhost:9', 'provider': 'ollama'})
        host = (host.get('host') or host)['id']
        self.rule('tool', tool='kit_paid', host_id=host, model='m', project_id=heron)
        self.rule('tool', 'deny', tool='kit_network', project_id=heron)
        _window, view = self.section()
        pump_until(lambda: view.page.approvals.rows and self.line(view) == '2 approval rules: 1 allow, 1 never', timeout=WAIT)
        self.runtime.engine.delete_host({'id': host})
        pump_until(lambda: self.line(view) == '1 approval rule: 0 allow, 1 never', timeout=WAIT)

    def test_the_words_for_git_say_what_the_git_tool_does_is_no_command(self):
        self.put(name='Heron')
        _window, view = self.section()
        dialog = self.asks(view)
        title = next(tool['title'] for tool in self.runtime.engine.list_tools({'preset': 'agent'})['tools'] if tool['name'] == 'git')
        said = (f'This refuses git run as a command. What the {title} tool does is not a command: it asks as its own settings say.')
        for words, expected in (('git push', said), ('/usr/bin/git', said), ('make', ''), ('rm x', ''), ('git && x', ''), ('', '')):
            with self.subTest(words=words):
                dialog.command.set_text(words)
                self.assertEqual((dialog.beside.get_text(), dialog.beside.get_visible()), (expected, bool(expected)))
        dialog.command.set_text('git push')
        self.click(dialog.add_button)  # it is a rule a person may want
        pump_until(lambda: [rule['prefix'] for rule in self.storage.db.rules.of_projects()] == [['git', 'push']], timeout=WAIT)
        self.quiet(view)

    def test_a_refused_add_a_second_press_and_a_dialog_closed_while_the_call_is_out(self):
        heron = self.put(name='Heron')
        _window, view = self.section()
        dialog = self.asks(view)
        dialog.engine = slow = Slow(dialog.engine, 'add_never')
        dialog.command.set_text('make')
        self.click(dialog.add_button)
        self.assertFalse(dialog.add_button.get_sensitive())
        dialog.act()
        dialog.command.emit('entry-activated')
        self.runtime.engine.put_project({'id': heron, 'archived': True})
        slow.go.set()
        pump_until(dialog.error.get_visible, timeout=WAIT)
        self.assertEqual((slow.begun, dialog.error.get_text(), dialog.closed, dialog.add_button.get_sensitive()),
                         (['add_never'], 'The project Heron is archived. Make it active again first.', False, True))
        self.assertEqual(self.every(), [])
        self.runtime.engine.put_project({'id': heron, 'archived': False})
        # Closed with the call out: the rule is written, and the dialog and what opened it say nothing any more.
        slow.go.clear()
        self.click(dialog.add_button)
        pump_until(lambda: len(slow.begun) == 2, timeout=WAIT)
        with patch.object(dialog, 'added') as added, patch.object(dialog, '_say') as said:
            dialog.force_close()
            slow.go.set()
            pump_until(lambda: len(self.storage.db.rules.of_projects()) == 1 and self.context.services.idle, timeout=WAIT)
            self.quiet(view)
            self.assertEqual((added.called, said.called), (False, False))

    def test_a_burst_of_notices_is_read_once_more_and_the_newest_lands_last(self):
        kept = self.folder('kept', granted=True)
        heron = self.put(name='Heron', folder=kept)
        self.rule('command', prefix=['one'], project_id=heron, folders=[kept])
        _window, view = self.section()
        never = self.asks(view)
        self.quiet(view)
        never.engine = slow = Slow(never.engine, 'list_rules')
        never._read()
        for word in 'abc':
            self.rule('tool', tool=f'kit_{word}')
            never.directory._emit('rules', ['1'])
        slow.go.set()
        pump_until(lambda: len(never.rows) == 3 and not never._reading, timeout=WAIT)
        self.assertLessEqual(len(slow.begun), 4)  # that one, the one after it, and what a late notice asks for
        never.force_close()
        dialog = self.opened(view, lambda: self.click(view.page.edit_button))
        self.quiet(view)
        dialog.engine = slow = Slow(dialog.engine, 'list_rules')
        dialog._read_rules()
        for _time in range(5):
            dialog._read_rules()
        dialog._read_granted()
        self.assertEqual(slow.begun, slow.begun[:1])
        slow.go.set()
        pump_until(lambda: not dialog._reading and not dialog._stale, timeout=WAIT)
        self.assertEqual((len(slow.begun), len(dialog.rules)), (2, 1))
        dialog.force_close()

    def test_save_waits_for_the_rules_to_be_read_and_says_first_what_changed_meanwhile(self):
        first, second = self.folder('first', granted=True), self.folder('second', granted=True)
        heron = self.put(name='Heron', folders=[first, second])
        self.rule('command', prefix=['make'], project_id=heron, folders=[first, second])
        _window, view = self.section(size=(1000, 1100))
        engine = self.runtime.engine
        context = view.page.context
        slow = Slow(context.engine, 'list_rules')
        with patch.object(context, 'engine', slow):
            self.click(view.page.edit_button)
            dialog = self.dialog(view, ProjectDialog)
        pump_until(lambda: bool(slow.begun), timeout=WAIT)
        dialog._remove(second)
        self.assertFalse(dialog.save_button.get_sensitive())
        dialog.act()
        self.assertFalse(dialog.busy)
        slow.go.set()
        stops = '{}: 1 command this project allows stops there.'
        pump_until(lambda: dialog.save_button.get_sensitive() and dialog.rules_note.get_text() == stops.format(second), timeout=WAIT)
        self.assertEqual(engine.get_project({'id': heron})['folders'], [first, second])
        # Another window takes the first out, and this one has not heard of it as Save is pressed: said first, nothing written.
        self.quiet(view)
        with patch.object(dialog, '_projects_read'), patch.object(dialog.directory, 'reload_projects'):
            engine.put_project({'id': heron, 'folders': [second]})
            self.click(dialog.save_button)
            nowhere = '1 command this project allows holds nowhere until a folder is put back.'
            pump_until(lambda: dialog.rules_note.get_text() == nowhere and not dialog.busy, timeout=WAIT)
        self.assertTrue(dialog.notice.get_visible())
        self.assertEqual(engine.get_project({'id': heron})['folders'], [second])
        self.click(dialog.save_button)
        pump_until(lambda: dialog not in view.dialogs and engine.get_project({'id': heron})['folders'] == [], timeout=WAIT)
        self.quiet(view)

    def test_the_folders_dialog_says_what_stops_and_holds_again_as_the_rules_then_do(self):
        first, second, new = (self.folder(name, granted=True) for name in ('<b>first', 'second', 'new'))
        heron = self.put(name='Heron', folder=first, folders=[second])
        for prefix, folders in ((['make'], [first, second]), (['true'], [second])):
            self.rule('command', prefix=prefix, project_id=heron, folders=folders)
        self.rule('command', 'deny', prefix=['rm'], project_id=heron)
        _window, view = self.section(size=(1000, 1100))

        def holding(folder) -> int:
            return sum(bool(self.storage.db.rules.matching('agent', command=[word], project_id=heron, folder=folder))
                       for word in ('make', 'true'))

        def edited():
            dialog = self.opened(view, lambda: self.click(view.page.edit_button))
            pump_until(lambda: len(dialog.rules) == 3, timeout=WAIT)
            return dialog

        def taken_out(path):
            # The rows are made anew as the granted folders are read: the button is looked up once nothing is read any more.
            pump_until(lambda: self.context.services.idle and not self.storage.pending_callbacks
                       and dialog.removers[path].get_mapped(), timeout=WAIT)
            self.click(dialog.removers[path])
            pump_until(lambda: path not in dialog.removers, timeout=WAIT)
        dialog = edited()
        self.assertFalse(dialog.rules_note.get_visible())
        self.assertEqual((holding(first), holding(second)), (1, 2))
        self.choose(dialog, new)  # no rule was given for it
        pump_until(lambda: new in dialog.further and not dialog.granting.busy, timeout=WAIT)
        self.assertFalse(dialog.rules_note.get_visible())
        taken_out(second)
        pump_until(lambda: dialog.rules_note.get_text() == f'{second}: 2 commands this project allows stop there.', timeout=WAIT)
        # A rule removed meanwhile counts no more.
        gone = next(rule for rule in dialog.rules if rule.get('prefix') == ['true'])
        self.runtime.engine.delete_rule({'id': gone['id']})
        pump_until(lambda: dialog.rules_note.get_text() == f'{second}: 1 command this project allows stops there.', timeout=WAIT)
        self.save(view, dialog)
        self.assertEqual((holding(first), holding(second)), (1, 0))
        dialog = self.opened(view, lambda: self.click(view.page.edit_button))
        pump_until(lambda: dialog.rules, timeout=WAIT)
        self.choose(dialog, second)
        pump_until(lambda: second in dialog.further and not dialog.granting.busy, timeout=WAIT)
        pump_until(lambda: dialog.rules_note.get_text() == f'{second}: 1 command this project allows holds there again.', timeout=WAIT)
        self.assertFalse(dialog.rules_note.get_use_markup())
        for path in (second, new, first):
            taken_out(path)
        pump_until(lambda: dialog.rules_note.get_text() == '1 command this project allows holds nowhere until a folder is put back.',
                   timeout=WAIT)
        self.save(view, dialog)
        self.assertEqual((holding(first), holding(second)), (0, 0))

    def test_the_line_s_words(self):
        self.assertEqual([rules_words(*counts) for counts in ((0, 0), (1, 0), (2, 1))],
                         ['No approval rule of its own', '1 approval rule: 1 allow, 0 never', '3 approval rules: 2 allow, 1 never'])


if __name__ == '__main__':
    unittest.main()
