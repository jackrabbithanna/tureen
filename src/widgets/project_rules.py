"""A project's approval rules in the window, without a card (step 23, WP-439): the dialog of **Add Never…** (`AddNeverDialog`), which
Preferences and the project's page open; and how a rule's tool, host and server are named (`rule_title`), for Preferences' lists too.

**Nothing here allows anything.** The dialog makes one call, `rules/addNever`, which names no effect and writes a refusal for the
project alone. What it offers to refuse are the allowances for everywhere of the person's own work, which stay as they are.

Names and words are plain text, every mark in them visible."""
from gettext import gettext as _
from typing import Any, Callable, Optional

from gi.repository import Adw, Gtk

from ..agent.presets import AGENT
from ..notifications import plain
from ..rule_words import one_command_words, rule_words
from ..tools.commands import first_words, unoffered
from .timeline import visible_line
from .tool_switches import boxed


def tool_title(directory: Any, name: str) -> str:
    found = directory.tool(name)
    return found['title'] if found else name


def host_name(directory: Any, host_id: str) -> str:
    found = directory.host(host_id)
    return found['name'] if found else _('a host that was removed')


def rule_title(directory: Any, rule: dict, servers: dict) -> str:
    """What a rule says, its tool by its title, its host and its outside server (`servers`, names by id) by their names."""
    return rule_words(rule, lambda name: tool_title(directory, name), lambda host_id: host_name(directory, host_id), plain,
                      servers.get)


def read_rules(engine: Any, *asked: dict) -> tuple:
    """The rules of each `rules/list` in `asked`, then the names of the outside servers by id, read only where a rule names one. On
    a worker."""
    found = [(engine.list_rules(params) if params else engine.list_rules())['rules'] for params in asked]
    named = any(rule['kind'] == 'mcp_tool' for rules in found for rule in rules)
    return *found, {each['id']: each['name'] for each in engine.list_servers()['servers']} if named else {}


def let_go(widget: Gtk.Widget) -> None:
    """Take the keyboard's focus from what is in `widget`, which is about to go."""
    root = widget.get_root()
    focus = root.get_focus() if isinstance(root, Gtk.Root) else None
    if focus is not None and focus.is_ancestor(widget):
        root.set_focus(None)


def never_button() -> Gtk.Button:
    return Gtk.Button(label=_('Add Never…'), valign=Gtk.Align.CENTER, css_classes=['flat'])


def replaced_words(project: str) -> str:
    return _('{project} allowed this until now. It is refused there from the next call.').format(project=visible_line(project))


class AddNeverDialog(Adw.Dialog):
    """What `project` (its `id` and `name`) is to refuse from now on: one of the rules that allow something everywhere, or the first
    words of a command. **Add** is the call; a refusal of it is said here, and what was chosen and typed stays. `added(result)`
    once it is done. The rules offered are read again as they change, and the one chosen stays chosen while it is there."""

    def __init__(self, context: Any, project: dict, added: Callable[[dict], Any]) -> None:
        super().__init__(title=_('Add Never'), content_width=520)
        self.engine, self.directory = context.engine, context.directory
        self.project_id, self.added = project['id'], added
        self.closed = self.busy = self._drawing = self._reading = self._again = False
        self.rules: Optional[list] = None  # the allowances for everywhere; None until read
        self.servers: dict = {}
        self.agent_tools: dict = {}  # an agent's tools' titles, by name: the directory's list has none of the OS tools
        self.rows: dict = {}  # a rule's id -> its row
        self.checks: dict = {}  # and its check
        cancel = Gtk.Button(label=_('Cancel'))
        cancel.connect('clicked', lambda *_args: self.close())
        self.add_button = Gtk.Button(label=_('Add'), css_classes=['suggested-action'], sensitive=False)
        self.add_button.connect('clicked', lambda *_args: self.act())
        bar = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
        bar.pack_start(cancel)
        bar.pack_end(self.add_button)

        def label(words: str, *classes: str) -> Gtk.Label:
            made = Gtk.Label(xalign=0, wrap=True, css_classes=list(classes))
            made.set_text(words)
            return made
        self.about = label(_('Refused in {project}, in any folder and without asking. Everywhere else nothing changes.').format(
            project=visible_line(project['name'])))
        self.list = boxed(_('Allowed Everywhere'))
        self.placeholder = label('', 'dim-label')
        for side in ('top', 'bottom', 'start', 'end'):
            getattr(self.placeholder, f'set_margin_{side}')(12)
        self.list.set_placeholder(self.placeholder)
        self.command_check = Gtk.CheckButton(valign=Gtk.Align.CENTER, active=True)
        self.command = Adw.EntryRow(title=_('First words of a command'), use_markup=False, activates_default=True)
        self.command.add_prefix(self.command_check)
        self.command_check.update_property([Gtk.AccessibleProperty.LABEL], [_('First words of a command')])
        self.command.connect('changed', lambda *_args: self._typed())
        self.command_check.connect('toggled', lambda *_args: self._changed())
        typed = boxed(_('A Command'))
        typed.append(self.command)
        self.error = label('', 'error')
        self.error.set_visible(False)
        self.beside = label('')  # that the program has a tool of Tureen's, which this does not refuse
        self.beside.set_visible(False)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=12, margin_bottom=12, margin_start=12,
                       margin_end=12)
        for part in (self.about, label(_('A Command'), 'heading'), typed,
                     label(_('Refuses each command the agent runs that begins with these words, each a whole word.'), 'dim-label'),
                     self.beside,
                     label(_('Allowed Everywhere'), 'heading'), self.list, self.error):
            body.append(part)
        view = Adw.ToolbarView(content=Gtk.ScrolledWindow(child=body, propagate_natural_height=True,
                                                          hscrollbar_policy=Gtk.PolicyType.NEVER))
        view.add_top_bar(bar)
        self.set_child(view)
        self.set_default_widget(self.add_button)
        self.set_focus(self.command)
        self._disconnect = [self.directory.connect('rules', lambda _ids: self._read()),
                            self.directory.connect('tools', self._show),
                            self.directory.connect('hosts', self._read)]
        self.connect('closed', self._closed)
        if self.directory.tools is None:
            self.directory.reload_tools()
        self._read()

    def _closed(self, *_args: Any) -> None:
        self.closed = True
        for disconnect in self._disconnect:
            disconnect()

    def _say(self, words: str) -> None:
        self.error.set_text(plain(words))
        self.error.set_visible(bool(words))

    # What is offered.

    def _read(self) -> None:
        """One read at a time; asked during one, another follows it, so that the last to land is the newest."""
        if self._reading:
            self._again = True
            return
        self._reading, self._again = True, False

        def done(found: Optional[tuple], error: Any) -> None:
            self._reading = False
            if self.closed:
                return
            if self._again:
                self._read()
            if found is None:
                self.placeholder.set_text(plain(str(error) or _('Error occurred.')))
                return
            (rules, self.servers), self.agent_tools = found
            self._say_beside()
            self.rules = [rule for rule in rules if rule['effect'] == 'allow']
            self._show()
        engine = self.engine

        def work() -> tuple:
            return (read_rules(engine, {'profile': ''}),
                    {tool['name']: tool['title'] for tool in engine.list_tools({'preset': AGENT})['tools']})
        self.directory.call(work, done)

    def _show(self) -> None:
        if self.closed or self.rules is None:
            return
        chosen, self._drawing = self._chosen(), True
        let_go(self.list)
        self.list.remove_all()
        self.rows, self.checks = {}, {}
        self.placeholder.set_text(_('No rule allows anything everywhere.'))
        for rule in self.rules:
            check = self.checks[rule['id']] = Gtk.CheckButton(group=self.command_check, valign=Gtk.Align.CENTER)
            row = self.rows[rule['id']] = Adw.ActionRow(title=rule_title(self.directory, rule, self.servers), use_markup=False,
                                                        activatable_widget=check)
            row.add_prefix(check)
            check.connect('toggled', lambda *_args: self._changed())
            self.list.append(row)
        # One that is gone leaves nothing chosen, so that Add does not turn to the words of the command by itself.
        if chosen is not None and chosen in self.checks:
            self.checks[chosen].set_active(True)
        self._drawing = False
        self._update()

    def _chosen(self) -> Optional[str]:
        return next((rule_id for rule_id, check in self.checks.items() if check.get_active()), None)

    # What the person does.

    def _typed(self) -> None:
        self.command_check.set_active(True)
        self._say_beside()
        self._changed()

    def _say_beside(self) -> None:
        """Where the words begin with a program that Tureen has a tool of the same name for: what the Never does not reach."""
        words = first_words(self.command.get_text().strip())
        program = unoffered(words) if words is not None else None
        title = self.agent_tools.get(program)
        self.beside.set_text('' if title is None else _(
            'This refuses {program} run as a command. What the {tool} tool does is not a command: it asks as its own settings '
            'say.').format(program=program, tool=visible_line(title)))
        self.beside.set_visible(title is not None)

    def _changed(self) -> None:
        if not self._drawing:
            self._say('')
            self._update()

    def _update(self) -> None:
        self.add_button.set_sensitive(not self.busy and (
            self._chosen() is not None or self.command_check.get_active() and bool(self.command.get_text().strip())))

    def act(self) -> None:
        if self.closed or not self.add_button.get_sensitive():
            return
        chosen = self._chosen()
        if chosen is not None:
            named: dict = {'rule': chosen}
        else:
            words = first_words(self.command.get_text().strip())
            if words is None:
                self._say(one_command_words())
                self.command.grab_focus()
                return
            named = {'command': list(words)}
        self.busy = True
        self._changed()

        def done(result: Optional[dict], error: Any) -> None:
            self.busy = False
            if self.closed:
                return  # nothing is drawn any more; a rule that was written comes with its notice
            if result is not None:
                self.close()
                self.added(result)
            else:
                self._update()
                self._say(str(error) or _('Error occurred.'))
        self.directory.call(self.engine.add_never, done, {'project': self.project_id, 'from': named})


__all__ = ['AddNeverDialog', 'let_go', 'never_button', 'read_rules', 'replaced_words', 'rule_title']
