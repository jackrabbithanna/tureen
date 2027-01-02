"""The folders the agent may work in, as the window shows them (step 7, WP-183): the agent tab's folder picker,
Preferences' Folders page, and the one way both grant a folder. Everything is read and written through the engine's
calls (`folders/...`, `rules/...`) on a worker; the window holds no store and builds no sentence the engine sends.

- **Granting** (`Granting`): one at a time (`busy` from the folder dialog's opening until the flow ends). A folder is
  chosen with the desktop's folder dialog (`select_folder`, a callable that a test replaces) and resolved; one granted
  already is used as it is, and in the picker so is one inside a granted folder, under the deepest grant that holds it
  (`holder`), which the engine accepts. Any other is granted (`folders/add`) only after a question that names the
  trust level it is granted at: `trusted` where Writing files (`approval.write`) allows without asking, else `ask`
  (WP-410). The engine says the level for the window's agents (`folders/list`'s `newTrust`); a session's own value
  stands before it (`FolderPicker.asking`), which the engine reads for itself as it grants; a value a tab has before it
  has a session can only make it `ask`. The home folder, or one that holds it, is always granted at `ask`. The question
  shows the folder resolved and says what that allows (on the page, a folder inside a grant is asked about with a
  line saying it gets a trust level of its own); the call sends the path shown as `shown`, and the engine refuses it
  where it now resolves elsewhere. The home folder, or a folder that holds it, is refused by the engine until a
  second, stronger question, in the engine's own words, is answered yes: then the very path the refusal named is sent
  with `homeConfirmed`. A folder granted meanwhile (`taken`) is read again and used; any other refusal is shown in the
  engine's words. Until the first `folders/list` answer nothing is offered to choose.
- **Every view reads the folders** as it is made, as it is shown, and for each `notifications/folders/list_changed`
  (`Directory`'s signal `folders`), from this window or any other client.
- **The picker** (`FolderPicker`, under the task in the Agents tab): the working folder, chosen among the granted folders
  or from the dialog, and the further allowed folders, a line each with its trust level and a remove button, added
  with Add Folder…, which offers the granted folders not chosen and, last, the dialog; with no folder granted it says
  what the agent can and cannot reach (`settings_descriptors.reach_words`). The tab says why Run is off (`set_note`;
  the line `note`, which a recipe's tab moves by Run, the picker scrolling with the form there) and keeps a session's
  folders read-only while one of its runs is under way (`set_read_only`). A working folder whose grant holds
  Tureen's own folders has a line that says commands do not run there. Under the working folder, and in the line of
  each further one, that is granted stand its trust level and Folder Settings… (WP-419), which opens Preferences at the
  page of the grant that holds it (`FOLDER_SETTINGS`, `window.show_folder`), a run at work or not: a folder is changed
  there alone, and the level shown follows by the notice of the folders. **In the Flatpak** (WP-185) the drop-down
  also offers "Workspace", the folder `folders/list` names (`workspace`), granted at the level a new folder gets, with
  no question, as it is first chosen (`folders/add`, which makes it); with it chosen, the picker says that
  commands there have the Flatpak runtime's tools alone, lists its files (`workspace/files`, bounded, read again with Refresh) and exports them with Export…
  into a folder chosen with the desktop's dialog (`exporter`, a callable a test replaces): the engine copies
  (`workspace/export`), and a file there already is replaced only after a question. Natively nothing of this is
  shown.
- **The page** (`FolderMode`, `AgentFolders`, `FolderEditor`): at its head where commands run and why (CF6), in the
  words of `folders/list`'s `containment` in every mode, read again when `agent.contain` or `agent.hide_home` changes;
  the list of granted folders, each opened as a subpage with its trust level (raised to Write Without Asking only after
  a question), its network switch (turned on only after a warning whose last sentence is the engine's,
  `networkSentence`, which says what the Landlock rules hold, read again when `agent.network_ports` changes, and only
  once the call succeeded), its switch that lets commands read the files that may hold
  secrets, which the sandbox otherwise covers (`showSecrets`, WP-191: turned on only after a question that says what
  they then read and where it goes, and off at once), whether an agent's run there reads its project's
  instructions file, `AGENTS.md` (`instructions`, WP-264: Ask, Read or Do Not Read, the run's question's answer kept
  here too), whether it is offered the project's skills (`skills`, WP-302, the same three), what the folder keeps of
  skills by name with a button that clears it (`skillChoices`, WP-305: a tab's Skills panel keeps them), its variables (a
  secret one typed into a password entry, kept in the keyring and never shown again, only said to be kept and
  replaceable), the bind-backs Tureen suggests and the user confirms (`suggestedBinds`, `binds`; C32), its repositories and what holds the git tool (`repositories`,
  `gitHeld`, with Look Again: `folders/update {repositories: "rescan"}`, asked first where something is held or a
  repository has remotes, whose question lists them as the engine's `remotes` gives them, WP-179), a line
  when it holds Tureen's own folders (`holdsOwn`), and Remove; and Add Folder, by the same grant. Turning
  `agent.contain` or `agent.hide_home` off is asked first too (`setting_question`).

Paths, variable names, repositories, prefixes and the engine's sentences come from outside the window: a value of one
line is shown through `timeline.visible_line` (newlines, tabs, direction marks and control characters as their code
points), what may hold lines through `timeline.visible`, and no label here uses markup.

**A path shown is the real one** (WP-186). In the Flatpak the folder dialog gives a folder chosen there at the
document portal's path: it is shown, matched against the granted folders and asked about by its real path, the
portal's attribute (`flatpak.host_path`, where it lies under the portal's mount; the path itself where that cannot be
read), and `folders/add` is sent the dialog's path with the real one as `shown`; the engine keeps both. Where the
working folder is one of the file dialog, the picker shows the engine's words on why commands do not run there and
what would let them (`placeSentence`).
"""
import logging
import os
from gettext import gettext as _
from typing import Any, Callable, Optional

from gi.repository import Adw, GLib, GObject, Gtk, Pango

from .. import flatpak
from ..engine.errors import EngineError
from ..hidden_text import visible_line as skill_line
# A trust level's words are the settings file's import's too (`import_words`).
from ..import_words import FOLDER_TRUST as TRUST, folder_trust_titles as trust_titles
from ..settings_descriptors import reach_words
from ..settings_policy import WRITE_ASKING
from ..settings_registry import CONTAIN, HIDE_HOME, NETWORK_PORTS
from ..skills.words import kept_words
from .role_picker import cut_paths
from .timeline import visible, visible_line
from .tool_switches import boxed

log = logging.getLogger(__name__)

# The least the working folder's drop-down shows of a path longer than its room, cut at its front, in characters: about what
# "No folder chosen" takes, so that a folder chosen asks for no more width than none.
PATH_LEAST = 14
# The window's action that opens Preferences at a granted folder's page, by its id (`window.show_folder`).
FOLDER_SETTINGS = 'win.folder_settings'
CONTAINED, ASK_BY_RULE, NO_SHELL = 'contained', 'ask_by_rule', 'no_shell'
SECRET = {'secret': True}
# After `agent.contain` changes, how often and how long the page reads the mode again: the daemon decides it anew,
# which may take some seconds (`tools.contain.CHECK_SECONDS`, and the check's own ending).
MODE_FOLLOW_MS, MODE_FOLLOW_TIMES = 1000, 12

Chooser = Callable[[Gtk.Widget, Callable[[Optional[str]], None]], None]


# Whether an agent's run in a folder reads its project's instructions file (WP-264, `agent_folders.INSTRUCTIONS`),
# in the order the choice offers them.
INSTRUCTIONS = ('ask', 'yes', 'no')
# Whether it is offered its project's skills (WP-302, `agent_folders.SKILLS`), in the same order and words.
SKILLS = ('ask', 'yes', 'no')


def instructions_titles() -> list:
    """The choice's words for `INSTRUCTIONS`, and for `SKILLS`, in order."""
    return [_('Ask'), _('Read'), _('Do Not Read')]


def trust_meaning(trust: str) -> str:
    """What a trust level lets the agent do in a folder."""
    if trust == 'read_only':
        return _('The agent may read files here but never change them.')
    if trust == 'trusted':
        return _('The agent changes files here without asking.')
    return _('The agent asks once in each run before it first changes files here.')


def trust_title(trust: str) -> str:
    return trust_titles()[TRUST.index(trust)] if trust in TRUST else trust


def granted_at_words(trust: str) -> str:
    """The trust level a folder is granted at, and what it means."""
    return _('It is granted at the trust level “{level}”. {meaning}').format(level=trust_title(trust),
                                                                           meaning=trust_meaning(trust))


def grant_words(page: bool = False, trust: str = 'ask') -> str:
    """What granting a folder at `trust` allows, said before it is granted: on the page, under the mode's row; in the
    tab, pointing to it."""
    words = _('The agent may then list, search and read every file in it without asking. Its commands may run there as '
              'the head of Commands above says.') if page else \
        _('The agent may then list, search and read every file in it without asking. Its commands may run there as '
          'Preferences says under Folders, at the head of Commands.')
    return f'{words}\n\n{granted_at_words(trust)}'


def holds_home(path: str) -> bool:
    """Whether `path` (resolved) is the home folder or holds it."""
    home = os.path.realpath(os.path.expanduser('~'))
    return home == path or home.startswith(path.rstrip('/') + '/')


def workspace_words(containment: Optional[dict] = None) -> str:
    """Said where the Flatpak's workspace is the working folder (WP-185), as `folders/list`'s `containment` says
    where commands run: this computer's sandbox with host access (WP-187), else the Flatpak's."""
    if (containment or {}).get('kind') == 'host' and (containment or {}).get('mode') == CONTAINED:
        return _('Commands here run in a sandbox on this computer, with this computer’s own programs. Export the files '
                 'to keep them elsewhere.')
    return _('Commands here run in the Flatpak’s sandbox, with the Flatpak runtime’s tools alone: a shell, the usual '
             'text tools and Python, but no git and no compiler. Export the files to keep them elsewhere.')


def inside_words(grant: str) -> str:
    """Said before a folder inside a granted one is granted on its own, on the page."""
    return _('It lies inside {grant}, which is granted already. Granted on its own, it has a trust level of its '
             'own.').format(grant=visible_line(grant))


def holds_own_words(path: str) -> str:
    """Said of a folder that holds Tureen's own folders and is not read only."""
    return _('The sandbox runs no command in {path} while it is not read only, because it holds Tureen’s own '
             'folders.').format(path=visible_line(path))


def failed_words() -> str:
    """What the picker, and the tab where Run waits for a folder, say when the granted folders could not be read."""
    return _('The granted folders could not be read.')


def network_words(folder: Optional[dict]) -> str:
    """The warning of a folder's network switch, and of the question before it is turned on: the window's sentence
    and the engine's (`networkSentence`)."""
    words = [_('With the network on, each command in this folder asks before it runs, and a command allowed can '
               'download and send out whatever it can read.')]
    if folder is not None and folder.get('networkSentence'):
        words.append(visible(folder['networkSentence']))
    return '\n'.join(words)


def secrets_words(folder: Optional[dict]) -> str:
    """The question before commands in a folder are let read its files that may hold secrets: what they then read,
    where it goes, and, with the folder's network on, that it can be sent out."""
    words = [_('Commands in this folder will then read files that may hold secrets, such as .env and key files, and '
               'what they print goes to the model.')]
    if folder is not None and folder.get('network'):
        words.append(_('With the network on, they can also send them out.'))
    return ' '.join(words)


def mode_title(containment: Optional[dict]) -> str:
    """Where the agent's commands run, in a word or two."""
    mode = (containment or {}).get('mode')
    if mode == CONTAINED:
        return _('Contained')
    if mode == ASK_BY_RULE:
        return _('Ask by Rule')
    if mode == NO_SHELL:
        return _('No Shell')
    return _('Not Known Yet')


def mode_words(containment: Optional[dict]) -> str:
    """Why commands run where they do: the engine's sentence, as sent, in every mode."""
    if containment is None:
        return _('Tureen has not yet found out whether it can contain commands here.')
    return visible(containment.get('sentence') or '')


def setting_question(key: str, value: Any) -> Optional[tuple]:
    """(heading, body, answer) asked before a setting of the Folders page is given `value`, or None to write it at
    once: turning containment off, or showing the home folder to commands."""
    if key == CONTAIN and value is False and not flatpak.in_flatpak():  # in the Flatpak, nothing changes (WP-187)
        return (_('Stop Containing Commands?'),
                _('Commands then run on this computer, not in a sandbox: each asks before it runs, by your rules, and a '
                  'command allowed can reach whatever you can, the network included.'),
                _('Stop Containing'))
    if key == HIDE_HOME and value is False:
        return (_('Show Your Home Folder to Commands?'),
                _('Commands in the sandbox can then read your whole home folder but Tureen’s own folders, the keys and '
                  'passwords kept there included, and in a folder with the network on they can send them out.'),
                _('Show Home Folder'))
    return None


def holder(folders, path: Optional[str]) -> Optional[dict]:
    """The granted folder that holds `path` (resolved), the deepest where grants nest; None for none."""
    if not path:
        return None
    found = None
    for folder in folders or ():
        granted = folder['path']
        if path == granted or path.startswith(granted.rstrip('/') + '/'):
            if found is None or len(granted) > len(found['path']):
                found = folder
    return found


def _label(*classes: str) -> Gtk.Label:
    return Gtk.Label(wrap=True, xalign=0, visible=False, css_classes=list(classes))


def _settings_button() -> Gtk.Button:
    """Folder Settings…, of no folder yet (`_lead`)."""
    # Translators: a button beside a folder an agent works in; it opens that folder's own settings.
    return Gtk.Button(label=_('Folder Settings…'), can_shrink=True, valign=Gtk.Align.CENTER,
                      css_classes=['flat', 'caption'])


def _lead(button: Gtk.Button, folder: dict) -> None:
    """Have a `_settings_button` open the settings of the granted folder `folder`, and name it."""
    # Translators: what the button "Folder Settings…" is called where the folder has to be named, as by a screen reader.
    words = _('Folder Settings: {path}').format(path=visible_line(folder['path']))
    button.set_tooltip_text(words)
    button.update_property([Gtk.AccessibleProperty.LABEL], [words])
    button.set_action_target_value(GLib.Variant('s', folder['id']))
    button.set_action_name(FOLDER_SETTINGS)


def _clear(listbox: Gtk.ListBox) -> None:
    child = listbox.get_first_child()
    while child is not None:
        following = child.get_next_sibling()
        listbox.remove(child)
        child = following


def _error_words(error: Any) -> str:
    return visible(str(error) or _('Error occurred.'))


def _refusal_words(error: Any) -> str:
    """An engine's refusal of a folder: one sentence naming a path, shown as one line."""
    return visible_line(str(error) or _('Error occurred.'))


def located(path: str) -> tuple:
    """(the path shown, the path opened) of a folder the dialog gave, resolved (see the module): in the Flatpak, one
    under the document portal's mount is shown by its real path, where that can be read."""
    opened = os.path.realpath(path)
    if not flatpak.in_flatpak() or not flatpak.under_doc(opened, flatpak.doc_mounts()):
        return opened, opened
    return flatpak.host_path(opened) or opened, opened


def select_folder(widget: Gtk.Widget, chosen: Callable[[Optional[str]], None]) -> None:
    """Ask for a folder with the desktop's folder dialog; `chosen(path)`, or `chosen(None)` when none was chosen or
    the one chosen has no path on this computer."""
    dialog = Gtk.FileDialog(title=_('Choose Folder'))
    root = widget.get_root()

    def finished(dialog, result):
        try:
            found = dialog.select_folder_finish(result)
        except GLib.Error:
            chosen(None)
            return
        chosen(found.get_path() if found is not None else None)
    dialog.select_folder(root if isinstance(root, Gtk.Window) else None, None, finished)


def ask(widget: Gtk.Widget, heading: str, body: str, action: str, label: str, chosen: Callable[[], None],
        destructive: bool = False, closed: Optional[Callable[[], None]] = None,
        cancelled: Optional[Callable[[], None]] = None) -> Adw.AlertDialog:
    """A question with Cancel, the default, and one answer; `closed()` either way, then `chosen()` when that answer is
    given and `cancelled()` when it is not."""
    dialog = Adw.AlertDialog(heading=heading, body=body)
    dialog.add_response('cancel', _('Cancel'))
    dialog.add_response(action, label)
    dialog.set_response_appearance(action, Adw.ResponseAppearance.DESTRUCTIVE if destructive
                                   else Adw.ResponseAppearance.SUGGESTED)
    dialog.set_default_response('cancel')
    dialog.set_close_response('cancel')

    def answered(_dialog, response):
        if closed is not None:
            closed()
        if response == action:
            chosen()
        elif cancelled is not None:
            cancelled()
    dialog.connect('response', answered)
    dialog.present(widget)
    return dialog


class Granting:
    """A folder chosen in the window and granted when it is not yet (see the module), shared by the picker and the
    page. `granted()` gives the folders as last read (None until read); `done(folder, path)` is told the folder chosen,
    `path`, and the grant that holds it, granted now or before; `said(words)` the engine's refusal, or '' as a choice
    begins; `moved()` when it starts or ends being `busy`. `nested`: a folder inside a grant is used under it, not
    granted anew. `level()` gives (the trust level a new folder gets, the session it is granted for or None).
    `chooser` asks for the folder."""

    def __init__(self, context, widget: Gtk.Widget, granted: Callable[[], Optional[list]],
                 done: Callable[[dict, str], None], said: Callable[[str], None], nested: bool,
                 moved: Callable[[], None], level: Callable[[], tuple]) -> None:
        self.engine, self.directory = context.engine, context.directory
        self.widget, self.granted, self.done, self.said = widget, granted, done, said
        self.nested, self.moved, self.level = nested, moved, level
        self.chooser: Chooser = select_folder
        self.question: Optional[Adw.AlertDialog] = None  # the question shown now, for tests
        self.busy = False
        self.closed = False

    def choose(self) -> None:
        if self.busy or self.closed or self.granted() is None:
            return
        self.said('')
        self._busy(True)
        self.chooser(self.widget, self._chosen)

    def _busy(self, busy: bool) -> None:
        if busy != self.busy:
            self.busy = busy
            if not self.closed:
                self.moved()

    def _end(self) -> None:
        self._busy(False)

    def _chosen(self, path: Optional[str]) -> None:
        if self.closed:
            return
        if path is None:
            self._end()
            return
        real, opened = located(path)
        folders = self.granted() or []
        found = next((folder for folder in folders if folder['path'] == real
                      or opened != real and folder.get('seen') == opened), None)
        held = holder(folders, real)
        if found is not None or (held is not None and self.nested):
            self._end()
            self.done(found or held, real)  # type: ignore[arg-type]
            return
        trust, session = self.level()
        if holds_home(real):
            trust = 'ask'
        body = f'{visible_line(real)}\n\n{grant_words(not self.nested, trust)}'
        if held is not None:
            body += f'\n\n{inside_words(held["path"])}'
        self.question = ask(self.widget, _('Grant This Folder?'), body, 'grant', _('Grant Folder'),
                            lambda: self._add(opened, False, real, trust, session), closed=self._answered,
                            cancelled=self._end)

    def _answered(self) -> None:
        self.question = None

    def _add(self, path: str, home: bool, shown: Optional[str] = None, trust: str = 'ask',
             session: Optional[str] = None) -> None:
        """`folders/add` of `path`, as the dialog gave it resolved, shown as `shown` (the path itself where None), at the
        level `trust` the question named, for `session` where one is given."""
        if self.closed:
            return
        shown = path if shown is None else shown
        params = {'path': path, 'shown': shown, 'trust': trust, **({'homeConfirmed': True} if home else {}),
                  **({'contextId': session} if session else {})}
        self.directory.call(self.engine.add_folder,
                            lambda found, error: self._added(path, shown, home, found, error), params)

    def _added(self, given: str, path: str, home: bool, found: Optional[dict], error: Any) -> None:
        """What `folders/add` of `given`, shown as `path`, answered."""
        if self.closed:
            return
        if found is not None:
            self._end()
            self.done(found, found['path'])
            return
        data = error.data if isinstance(error, EngineError) else None
        reason = data.get('reason') if isinstance(data, dict) else None
        if not home and reason == 'home' and isinstance(data.get('path'), str):  # type: ignore[union-attr]
            named = data['path']  # type: ignore[index]
            self.question = ask(self.widget, _('Grant Your Whole Home Folder?'),
                                f'{_refusal_words(error)}\n\n{granted_at_words("ask")}', 'grant',
                                _('Grant All the Same'), lambda: self._add(given, True, named), destructive=True,
                                closed=self._answered, cancelled=self._end)
            return
        if reason == 'taken':  # granted meanwhile: read again, and used
            self.directory.call(self.engine.list_folders, lambda listed, _error: self._taken(path, listed, error))
            return
        self._end()
        self.said(_refusal_words(error))

    def _taken(self, path: str, listed: Optional[dict], error: Any) -> None:
        if self.closed:
            return
        self._end()
        found = next((folder for folder in (listed or {}).get('folders', ()) if folder['path'] == path), None)
        if found is not None:
            self.done(found, path)
        else:
            self.said(_refusal_words(error))

    def close(self) -> None:
        self.closed = True
        if self.question is not None:
            self.question.force_close()


class FolderPicker(Gtk.Box):
    """The agent tab's folders (see the module): `working`, a path or None, and `further`, paths; `changed` is
    emitted when the person changes either, `listed` when the granted folders have been read or their read failed
    (`failed`, until a read succeeds). Reads them while `active`."""
    __gsignals__ = {'changed': (GObject.SignalFlags.RUN_FIRST, None, ()),
                    'listed': (GObject.SignalFlags.RUN_FIRST, None, ())}

    def __init__(self, context) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.engine, self.directory = context.engine, context.directory
        self.granted: Optional[list] = None  # as `folders/list` gave them; None until read
        self.failed = False  # the last read failed
        self.working: Optional[str] = None
        self.further: list = []
        self.workspace: Optional[str] = None  # the Flatpak's, as `folders/list` names it; None natively
        self.containment: Optional[dict] = None  # where commands run, as it says; None until it is read
        self.new_trust = 'ask'  # the level the engine grants a new folder at (`folders/list`'s `newTrust`)
        # The owner's: (the tab's session or None, the tab's own `approval.write` or None).
        self.asking: Callable[[], tuple] = lambda: (None, None)
        self.exporter: Chooser = select_folder
        self.export_question: Optional[Adw.AlertDialog] = None  # the question shown now, for tests
        self.exporting = False
        self.read_only = False
        self.active = False
        self.closed = False
        self._reading = self._again = False
        self._choices: list = [None]  # the working folder's choices, by index, as shown
        self.removers: dict = {}  # a further folder's path -> its remove button
        self.settings: dict = {}  # a further folder's path, where it is granted -> its Folder Settings… button
        self.grants: dict = {}  # a further folder's path, where it is not granted and may be from here -> its Grant… button
        self.offers: dict = {}  # a granted folder Add Folder… offers: its path -> its button there
        self.granting = Granting(context, self, lambda: self.granted, self._chose_working, self._say, True,
                                 self._show_buttons, self.level)
        self.adding = Granting(context, self, lambda: self.granted, self._chose_further, self._say, True,
                               self._show_buttons, self.level)
        working = Gtk.Box(spacing=12)
        working.append(Gtk.Label(label=_('Working Folder'), xalign=0, css_classes=['heading']))
        self.working_choice = Gtk.DropDown(model=Gtk.StringList.new([_('No folder chosen')]), hexpand=True)
        self.working_choice.update_property([Gtk.AccessibleProperty.LABEL], [_('Working Folder')])
        cut_paths(self.working_choice, PATH_LEAST)
        self._handler = self.working_choice.connect('notify::selected', self._picked)
        working.append(self.working_choice)
        self.choose_button = Gtk.Button(label=_('Loading…'), sensitive=False)
        self.choose_button.connect('clicked', lambda _button: self.granting.choose())
        working.append(self.choose_button)
        self.append(working)
        # The working folder's trust level and settings, where it is granted.
        self.working_line = Gtk.Box(spacing=12, visible=False)
        self.working_level = Gtk.Label(xalign=0, hexpand=True, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                                       css_classes=['dim-label', 'caption'])
        self.working_settings = _settings_button()
        self.working_line.append(self.working_level)
        self.working_line.append(self.working_settings)
        self.append(self.working_line)
        further = Gtk.Box(spacing=12)
        further.append(Gtk.Label(label=_('Further Folders'), xalign=0, hexpand=True, css_classes=['heading']))
        # Add Folder… offers the granted folders not chosen, then the dialog.
        self.offered = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add_popover = Gtk.Popover(child=self.offered)
        self.add_button = Gtk.MenuButton(label=_('Loading…'), sensitive=False, popover=self.add_popover)
        self.dialog_button = Gtk.Button(child=Gtk.Label(label=_('Choose Folder…'), xalign=0), css_classes=['flat'])
        self.dialog_button.connect('clicked', lambda _button: self._offer_chosen(None))
        further.append(self.add_button)
        self.append(further)
        self.further_list = boxed(_('Further Folders'))
        self.further_empty = Gtk.Label(label=_('No other folder is chosen.'), wrap=True, margin_top=6,
                                       margin_bottom=6, margin_start=12, margin_end=12, css_classes=['dim-label'])
        self.further_list.set_placeholder(self.further_empty)
        self.append(self.further_list)
        self.notice = _label('error')
        self.warning = _label('warning')
        self.note = _label('dim-label')
        self.reach = _label('dim-label')
        self.reach.set_text(reach_words())
        for widget in (self.notice, self.warning, self.note, self.reach):
            self.append(widget)
        self.workspace_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, visible=False)
        heading = Gtk.Box(spacing=12)
        heading.append(Gtk.Label(label=_('Workspace Files'), xalign=0, hexpand=True, css_classes=['heading']))
        self.files_button = Gtk.Button(icon_name='view-refresh-symbolic', tooltip_text=_('Refresh'))
        self.files_button.update_property([Gtk.AccessibleProperty.LABEL], [_('Refresh')])
        self.files_button.connect('clicked', lambda _button: self.read_files())
        heading.append(self.files_button)
        self.export_button = Gtk.Button(label=_('Export…'))
        self.export_button.connect('clicked', lambda _button: self.export())
        heading.append(self.export_button)
        self.workspace_box.append(heading)
        self.tools_note = _label('dim-label')
        self.tools_note.set_text(workspace_words())
        self.tools_note.set_visible(True)
        self.workspace_box.append(self.tools_note)
        self.files_list = boxed(_('Workspace Files'))
        self.files_list.set_placeholder(Gtk.Label(label=_('The workspace is empty.'), wrap=True, margin_top=6,
                                                  margin_bottom=6, css_classes=['dim-label']))
        self.workspace_box.append(self.files_list)
        self.files_note = _label('dim-label')
        self.workspace_box.append(self.files_note)
        self.append(self.workspace_box)
        # The owner's: whether a folder chosen that is not granted may be granted from here, as a project's may.
        self.grantable: Callable[[Optional[str]], bool] = lambda _path: False
        self.missing: Callable[[str], bool] = lambda _path: False  # whether one is known not to be there any more
        self.given = Granting(context, self, lambda: self.granted, lambda *_args: self.refresh(), self._say, True,
                              self._show_buttons, self.level)
        self._disconnect = [self.directory.connect('folders', self.refresh),
                            self.directory.connect('settings', lambda keys: self.refresh()
                                                   if WRITE_ASKING in (keys or ()) else None)]
        self.connect('map', lambda *_args: self.refresh())

    def level(self) -> tuple:
        """(the trust level a folder chosen here is granted at, the tab's session or None): the session's own value of
        Writing files where it has one, else the engine's word; a value of a tab with no session can only make it `ask`,
        as the engine cannot read it."""
        session, own = self.asking()
        allows = own == 'never' if own is not None and (session or own != 'never') else self.new_trust == 'trusted'
        return ('trusted' if allows else 'ask'), session

    @property
    def loaded(self) -> bool:
        return self.granted is not None

    @property
    def busy(self) -> bool:
        return self.granting.busy or self.adding.busy or self.given.busy

    def show_missing(self) -> None:
        """What `missing` says is another now."""
        self._show_further()

    def grant(self, path: Optional[str]) -> None:
        """Ask about granting a folder chosen, by the question one chosen in the dialog is asked about with. The Flatpak reaches
        a folder only once it is chosen in the desktop's dialog, which is then shown first."""
        self.given.chooser = select_folder if flatpak.in_flatpak() else lambda _widget, chosen: chosen(path)
        self.given.choose()

    def paths(self) -> Optional[list]:
        """The granted folders' paths; None until read."""
        return None if self.granted is None else [folder['path'] for folder in self.granted]

    def holder(self, path: Optional[str]) -> Optional[dict]:
        """The granted folder `path` is in, itself or the deepest that holds it; None for none, or until read."""
        return holder(self.granted, path)

    def refresh(self) -> None:
        """Read the granted folders again on a worker, while the picker is in use; one read at a time."""
        if self.closed or not self.active:
            return
        if self._reading:
            self._again = True
            return
        self._reading, self._again = True, False
        self.directory.call(self.engine.list_folders, self._read)

    def _read(self, found, error) -> None:
        self._reading = False
        if self.closed:
            return
        if self._again:
            self.refresh()
        if found is None:
            self.failed = True
            self._say(failed_words())
            self.emit('listed')
            return
        self.failed = False
        if self.notice.get_text() == failed_words():
            self._say('')
        self.granted = found['folders']
        self.new_trust = found.get('newTrust', 'ask')
        self.workspace = found.get('workspace')
        self.containment = found.get('containment')
        self.tools_note.set_text(workspace_words(self.containment))
        self._show()
        self.emit('listed')

    def set_values(self, working: Optional[str], further) -> None:
        """Show these folders chosen (a draft's, a session's); no `changed`."""
        self.working = working if isinstance(working, str) and working else None
        self.further = [path for path in further or () if isinstance(path, str) and path != self.working]
        self._show()

    def set_read_only(self, read_only: bool) -> None:
        if read_only != self.read_only:
            self.read_only = read_only
            self._show()

    def set_note(self, words: str) -> None:
        self.note.set_text(words)
        self.note.set_visible(bool(words))

    def _say(self, words: str) -> None:
        self.notice.set_text(words)
        self.notice.set_visible(bool(words))

    def _label(self, path: str) -> str:
        folder = self.holder(path)
        if path == self.workspace:
            return _('Workspace ({trust})').format(trust=trust_title(folder['trust'])) if folder else _('Workspace')
        if folder is None:
            return _('{path} (not granted)').format(path=visible_line(path))
        if folder['path'] != path:
            return _('{path} (in {grant}, {trust})').format(path=visible_line(path),
                                                            grant=visible_line(folder['path']),
                                                            trust=trust_title(folder['trust']))
        return _('{path} ({trust})').format(path=visible_line(path), trust=trust_title(folder['trust']))

    @staticmethod
    def _level(path: str, folder: dict) -> str:
        """The trust level of `path`, held by the grant `folder`, which is named where it is another folder."""
        if folder['path'] == path:
            return trust_title(folder['trust'])
        return _('In {grant}: {trust}').format(grant=visible_line(folder['path']), trust=trust_title(folder['trust']))

    def _show_working(self) -> None:
        """The working folder's whole path, as the drop-down's tooltip; its trust level and its settings' button, nothing for
        none, or one not granted."""
        self.working_choice.set_tooltip_text(visible_line(self.working) if self.working is not None else None)
        folder = self.holder(self.working)
        self.working_line.set_visible(folder is not None)
        if folder is not None and self.working is not None:
            self.working_level.set_text(self._level(self.working, folder))
            _lead(self.working_settings, folder)

    def _show_buttons(self) -> None:
        for button in (self.choose_button, self.add_button):
            button.set_visible(not self.read_only)
            button.set_sensitive(self.loaded and not self.busy and not self.read_only)
        self.choose_button.set_label(_('Choose Folder…') if self.loaded else _('Loading…'))
        self.add_button.set_label(_('Add Folder…') if self.loaded else _('Loading…'))

    def _show(self) -> None:
        granted = self.paths() or []
        self._choices = [None, *granted]
        if self.workspace is not None and self.workspace not in granted:
            self._choices.append(self.workspace)
        if self.working is not None and self.working not in self._choices:
            self._choices.append(self.working)
        self.working_choice.handler_block(self._handler)
        try:
            self.working_choice.set_model(Gtk.StringList.new(
                [_('No folder chosen'), *(self._label(path) for path in self._choices[1:])]))
            self.working_choice.set_selected(self._choices.index(self.working))
        finally:
            self.working_choice.handler_unblock(self._handler)
        self.working_choice.set_sensitive(not self.read_only and len(self._choices) > 1)
        self._show_buttons()
        self._show_working()
        self._show_further()
        self._show_warning()
        self.reach.set_visible(self.granted is not None and not self.granted and not self.read_only)
        self._show_workspace()

    def _show_workspace(self) -> None:
        """The workspace's files and Export…, where it is the working folder (see the module)."""
        shown = self.workspace is not None and self.working == self.workspace
        was = self.workspace_box.get_visible()
        self.workspace_box.set_visible(shown)
        self.export_button.set_sensitive(shown and not self.exporting)
        if shown and not was:
            self.read_files()

    def read_files(self) -> None:
        """Read the workspace's files again, on a worker."""
        if self.closed or self.workspace is None:
            return
        self.directory.call(self.engine.workspace_files, self._files_read)

    def _files_read(self, found, error) -> None:
        if self.closed:
            return
        _clear(self.files_list)
        if found is None:
            self.files_note.set_text(_error_words(error))
            self.files_note.set_visible(True)
            return
        for item in found['files']:
            self.files_list.append(Adw.ActionRow(title=visible_line(item['path']), use_markup=False,
                                                 subtitle=GLib.format_size(item['size'])))
        self.files_note.set_text(_('More files are there than are listed here.') if found.get('more') else '')
        self.files_note.set_visible(bool(found.get('more')))

    def export(self) -> None:
        """Export the workspace's files into a folder chosen with the dialog (see the module)."""
        if self.closed or self.exporting or self.workspace is None:
            return
        self._exporting(True)
        self.exporter(self, self._export_chosen)

    def _exporting(self, busy: bool) -> None:
        self.exporting = busy
        self.export_button.set_sensitive(not busy and self.working == self.workspace)

    def _export_chosen(self, path: Optional[str], overwrite: bool = False) -> None:
        if self.closed:
            return
        if path is None:
            self._exporting(False)
            return
        self.directory.call(self.engine.export_workspace,
                            lambda found, error: self._exported(path, overwrite, found, error),
                            {'folder': path, **({'overwrite': True} if overwrite else {})})

    def _exported(self, path: str, overwrite: bool, found: Optional[dict], error: Any) -> None:
        if self.closed:
            return
        data = error.data if isinstance(error, EngineError) else None
        if found is None and not overwrite and isinstance(data, dict) and data.get('reason') == 'exists':
            self.export_question = ask(self, _('Replace Files?'), _refusal_words(error), 'replace', _('Replace'),
                                       lambda: self._export_chosen(path, True), destructive=True,
                                       closed=self._export_answered, cancelled=lambda: self._exporting(False))
            return
        self._exporting(False)
        self.files_note.set_text(visible(found['words']) if found is not None else _refusal_words(error))
        self.files_note.set_visible(True)

    def _export_answered(self) -> None:
        self.export_question = None

    def _show_warning(self) -> None:
        """A line where commands do not run in the working folder: its grant holds Tureen's own folders, or, in the
        Flatpak, it was chosen in the file dialog (the engine's words)."""
        grant = self.holder(self.working)
        held = grant is not None and grant.get('holdsOwn') and grant['trust'] != 'read_only'
        dialog = grant is not None and grant.get('place') == flatpak.DIALOG and bool(grant.get('placeSentence'))
        words = (holds_own_words(grant['path']) if held  # type: ignore[index]
                 else visible(grant['placeSentence']) if dialog else '')  # type: ignore[index]
        self.warning.set_text(words)
        self.warning.set_visible(bool(words))

    def _show_further(self) -> None:
        """A line for each further folder chosen, with its trust level, its settings' button where it is granted and a
        remove button; and what Add Folder… offers: each granted folder neither chosen nor the working one, then the
        dialog."""
        _clear(self.further_list)
        self.removers, self.settings, self.grants = {}, {}, {}
        for path in self.further:
            folder = self.holder(path)
            row = Adw.ActionRow(title=visible_line(path), use_markup=False,
                                subtitle=_('Not there any more') if self.missing(path) else
                                _('Not granted') if folder is None else self._level(path, folder))
            if folder is not None:
                settings = self.settings[path] = _settings_button()
                _lead(settings, folder)
                row.add_suffix(settings)
            elif self.loaded and self.grantable(path) and not self.missing(path) and not self.read_only:
                grant = self.grants[path] = Gtk.Button(label=_('Grant…'), valign=Gtk.Align.CENTER)
                grant.update_property([Gtk.AccessibleProperty.DESCRIPTION], [visible_line(path)])
                grant.connect('clicked', lambda _button, path=path: self.grant(path))
                row.add_suffix(grant)
            remove = Gtk.Button(icon_name='list-remove-symbolic', tooltip_text=_('Remove'), valign=Gtk.Align.CENTER,
                                css_classes=['flat'], visible=not self.read_only)
            remove.update_property([Gtk.AccessibleProperty.LABEL],
                                   [_('Remove {name}').format(name=visible_line(path))])
            remove.connect('clicked', lambda _button, path=path: self._remove(path))
            row.add_suffix(remove)
            self.removers[path] = remove
            self.further_list.append(row)
        self.add_popover.popdown()
        _clear(self.offered)
        self.offers = {}
        for path in self.paths() or ():
            if path == self.working or path in self.further:
                continue
            button = Gtk.Button(child=Gtk.Label(label=self._label(path), xalign=0), css_classes=['flat'])
            button.connect('clicked', lambda _button, path=path: self._offer_chosen(path))
            self.offers[path] = button
            self.offered.append(button)
        self.offered.append(self.dialog_button)

    def _picked(self, *_args) -> None:
        index = self.working_choice.get_selected()
        path = self._choices[index] if 0 <= index < len(self._choices) else None
        if path == self.working or self.read_only:
            return
        if path is not None and path == self.workspace and self.holder(path) is None:
            trust, session = self.level()
            self.directory.call(self.engine.add_folder, self._workspace_granted,
                                {'path': path, 'shown': path, 'trust': trust,
                                 **({'contextId': session} if session else {})})
            return
        self.working = path
        self.further = [found for found in self.further if found != path]
        self._show_working()
        self._show_further()  # the list chosen from is left as it is while it tells of the choice
        self._show_warning()
        self._show_workspace()
        self.emit('changed')

    def _workspace_granted(self, found: Optional[dict], error: Any) -> None:
        """The workspace, granted as it was first chosen: chosen; refused, said, and nothing chosen."""
        if self.closed:
            return
        if found is None:
            self._say(_refusal_words(error))
            self._show()
            return
        self._chose_working(found, found['path'])

    def _offer_chosen(self, path: Optional[str]) -> None:
        """One of Add Folder…'s offers taken: a granted folder added, or the dialog opened (None)."""
        self.add_popover.popdown()
        if path is None:
            self.adding.choose()
        else:
            self.add_further(path)

    def add_further(self, path: str) -> None:
        """Choose the granted folder `path` as a further folder."""
        if self.read_only or path == self.working or path in self.further:
            return
        self.further = [*self.further, path]
        self._show_further()
        self.emit('changed')

    def _remove(self, path: str) -> None:
        if self.read_only or path not in self.further:
            return
        self.further = [found for found in self.further if found != path]
        self._show_further()
        self.emit('changed')

    def _held(self, folder: dict) -> None:
        """A folder granted in the dialog: kept in the list until it is read again."""
        if self.granted is not None and folder['path'] not in (self.paths() or []):
            self.granted = sorted([*self.granted, folder], key=lambda found: found['path'])

    def _chose_working(self, folder: dict, path: str) -> None:
        if self.closed or self.read_only:
            return
        self._held(folder)
        self.working = path
        self.further = [found for found in self.further if found != path]
        self._show()
        self.emit('changed')

    def _chose_further(self, folder: dict, path: str) -> None:
        if self.closed or self.read_only:
            return
        self._held(folder)
        if path != self.working and path not in self.further:
            self.further = [*self.further, path]
        self._show()
        self.emit('changed')

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        for disconnect in self._disconnect:
            disconnect()
        self.granting.close()
        self.adding.close()
        self.given.close()
        if self.export_question is not None:
            self.export_question.force_close()


def _decided(containment: Optional[dict]) -> tuple:
    """What the daemon decided of where commands run, of a `containment` record: its mode and why."""
    return ((containment or {}).get('mode'), (containment or {}).get('cause'))


class FolderMode:
    """The head of the Folders page: where the agent's commands run, and why (CF6), from `folders/list`'s
    `containment`; read as it is made, as the page is shown and when `agent.hide_home` changes, and, after
    `agent.contain` changes, again each second for a while until the daemon's new decision is seen. A read that fails
    says so, never the mode last read. Placed only where `agent.contain` is declared."""
    setting = CONTAIN

    def __init__(self, context) -> None:
        self.engine, self.directory = context.engine, context.directory
        self.containment: Optional[dict] = None
        self.loaded = False
        self.closed = False
        self._reading = self._again = False
        self._follow = 0
        self._following = 0
        self.row = Adw.ActionRow(title=mode_title(None), subtitle=mode_words(None), use_markup=False,
                                 subtitle_lines=0, css_classes=['property'])
        self.row.add_prefix(Gtk.Image(icon_name='utilities-terminal-symbolic'))
        self.row.connect('map', lambda *_args: self.refresh())
        self._disconnect = self.directory.connect('settings', self._settings)
        self.refresh()

    def refresh(self) -> None:
        if self.closed:
            return
        if self._reading:
            self._again = True
            return
        self._reading, self._again = True, False
        self.directory.call(self.engine.list_folders, self._read)

    def _read(self, found, error) -> None:
        self._reading = False
        if self.closed:
            return
        if self._again:
            self.refresh()
        if found is None:
            self.containment = None
            self.row.set_title(_('Not Known'))
            self.row.set_subtitle(_error_words(error))
            return
        before, self.containment = self.containment, found.get('containment')
        self.loaded = True
        self.row.set_title(mode_title(self.containment))
        self.row.set_subtitle(mode_words(self.containment))
        if self._follow and _decided(self.containment) != _decided(before):
            self._stop_following()  # the daemon's new decision; a record that differs otherwise is not it

    def _settings(self, keys) -> None:
        if CONTAIN in (keys or ()):
            self._stop_following()
            self._following = MODE_FOLLOW_TIMES
            self._follow = GLib.timeout_add(MODE_FOLLOW_MS, self._again_later)
            self.refresh()
        elif HIDE_HOME in (keys or ()):
            self.refresh()

    def _again_later(self) -> bool:
        self._following -= 1
        self.refresh()
        if self._following <= 0:
            self._follow = 0
            return False
        return True

    def _stop_following(self) -> None:
        if self._follow:
            GLib.source_remove(self._follow)
            self._follow = 0

    def close(self) -> None:
        self.closed = True
        self._stop_following()
        self._disconnect()


class AgentFolders:
    """The granted folders on the Folders page (see the module): a row for each, which opens its editor, and Add
    Folder. Read as it is made, as it is shown, for each notice of the folders, and when `agent.network_ports`
    changes, which changes what the engine says of a folder's network (`networkSentence`)."""

    def __init__(self, context) -> None:
        self.context, self.engine, self.directory = context, context.engine, context.directory
        self.folders: Optional[list] = None  # as `folders/list` gave them; None until read
        self.new_trust = 'ask'  # the level the engine grants a new folder at (its `newTrust`)
        self.rows: dict = {}  # id -> Adw.ActionRow
        self.editor: Optional['FolderEditor'] = None
        self.wanted: Optional[str] = None  # the folder whose editor opens once the list is read (`show_folder`)
        self.closed = False
        self._reading = self._again = False
        self.list = boxed(_('Granted Folders'))
        self.granting = Granting(context, self.list, lambda: self.folders, self._granted, self.say, False,
                                 self._show_adding, lambda: (self.new_trust, None))
        self.add_row = Adw.ActionRow(title=_('Add Folder…'), activatable=True, use_markup=False,
                                     subtitle=_('Loading…'), sensitive=False)
        self.add_row.add_prefix(Gtk.Image(icon_name='list-add-symbolic'))
        self.add_row.connect('activated', lambda _row: self.granting.choose())
        self.list.append(self.add_row)
        self.notice = _label('error')
        self.warning = _label('warning')
        self.row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.row.append(self.list)
        self.row.append(self.notice)
        self.row.append(self.warning)
        self.row.connect('map', lambda *_args: self.refresh())
        self._disconnect = self.directory.connect('folders', self.refresh)
        self._disconnect_settings = self.directory.connect(
            'settings', lambda keys: self.refresh()
            if {NETWORK_PORTS, WRITE_ASKING} & set(keys or ()) else None)
        self.refresh()

    @property
    def loaded(self) -> bool:
        return self.folders is not None

    def refresh(self) -> None:
        if self.closed:
            return
        if self._reading:
            self._again = True
            return
        self._reading, self._again = True, False
        self.directory.call(self.engine.list_folders, self._read)

    def _read(self, found, error) -> None:
        self._reading = False
        if self.closed:
            return
        if self._again:
            self.refresh()
        if found is None:
            self.wanted = None
            self.say(_error_words(error))
            return
        self.folders = found['folders']
        self.new_trust = found.get('newTrust', 'ask')
        self._show()
        if self.editor is not None:
            self.editor.listed(self.folders)
        wanted = self.wanted
        if wanted is not None and (self.folder(wanted) is not None or not self._reading):
            self.wanted = None
            if self.editor is None or self.editor.folder['id'] != wanted:
                if self.editor is not None:
                    self.editor._leave()
                self.open_editor(wanted)

    def say(self, words: str) -> None:
        self.notice.set_text(words)
        self.notice.set_visible(bool(words))
        if not words:
            self.warn('')

    def warn(self, words: str) -> None:
        self.warning.set_text(words)
        self.warning.set_visible(bool(words))

    @staticmethod
    def subtitle(folder: dict) -> str:
        lines = [trust_title(folder['trust'])]
        if folder['network']:
            lines.append(_('Network on'))
        if folder['gitHeld']:
            lines.append(_('The git tool waits for this folder to be looked at again.'))
        return '\n'.join(lines)

    def _show_adding(self) -> None:
        self.add_row.set_sensitive(self.loaded and not self.granting.busy and not self.closed)
        self.add_row.set_subtitle('' if self.loaded else _('Loading…'))

    def _show(self) -> None:
        _clear(self.list)
        self.rows = {}
        for folder in self.folders or ():
            row = Adw.ActionRow(title=visible_line(folder['path']), subtitle=self.subtitle(folder), use_markup=False,
                                activatable=True, subtitle_lines=3)
            row.connect('activated', lambda _row, folder_id=folder['id']: self.open_editor(folder_id))
            row.add_suffix(Gtk.Image(icon_name='go-next-symbolic'))
            self.rows[folder['id']] = row
            self.list.append(row)
        self.list.append(self.add_row)
        self._show_adding()

    def _granted(self, folder: dict, _path: str) -> None:
        """A folder granted here, or chosen when it was already: a line where commands do not run in it."""
        if folder.get('holdsOwn') and folder['trust'] != 'read_only':
            self.warn(holds_own_words(folder['path']))
        self.refresh()

    def folder(self, folder_id: str) -> Optional[dict]:
        return next((folder for folder in self.folders or () if folder['id'] == folder_id), None)

    def show_folder(self, folder_id: str) -> None:
        """Open a folder's editor once the list is read anew; nothing where the folder is no longer granted."""
        self.wanted = folder_id
        self.refresh()

    def open_editor(self, folder_id: str) -> Optional['FolderEditor']:
        """Open a folder's editor as a subpage of the dialog."""
        dialog = self.row.get_ancestor(Adw.PreferencesDialog)
        folder = self.folder(folder_id)
        if dialog is None or folder is None or self.closed:
            return None
        editor = FolderEditor(self, folder)
        self.editor = editor
        dialog.push_subpage(editor.page)
        return editor

    def editor_closed(self, editor: 'FolderEditor') -> None:
        if self.editor is editor:
            self.editor = None

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self._disconnect()
        self._disconnect_settings()
        self.granting.close()
        if self.editor is not None:
            self.editor.close()


class FolderEditor:
    """One granted folder's settings, as a subpage of the dialog (`page`); each change is sent as it is made
    (`folders/update`), and the folder is shown again as the engine answers."""

    def __init__(self, owner: AgentFolders, folder: dict) -> None:
        self.owner, self.engine, self.directory = owner, owner.engine, owner.directory
        self.folder = folder
        self.closed = False
        self.busy = False
        self.question: Optional[Adw.AlertDialog] = None
        self.variable_rows: dict = {}  # name -> (row, edit button, remove button)
        self.bound_rows: dict = {}  # path -> (row, remove button)
        self.suggested_rows: dict = {}  # path -> (row, Bind Back button)
        self.repository_rows: list = []
        self.held_rows: list = []
        content = Adw.PreferencesPage()
        self._build(content)
        toolbar = Adw.ToolbarView(content=content)
        toolbar.add_top_bar(Adw.HeaderBar())
        self.page = Adw.NavigationPage(title=visible_line(os.path.basename(folder['path']) or folder['path']),
                                       child=toolbar)
        self.page.connect('hidden', lambda *_args: self.close())
        self._fill()

    # The form.

    def _build(self, content: Adw.PreferencesPage) -> None:
        head = Adw.PreferencesGroup()
        self.path_row = Adw.ActionRow(title=_('Folder'), use_markup=False, subtitle_selectable=True,
                                      css_classes=['property'])
        self.own_row = Adw.ActionRow(title=_('Holds Tureen’s Own Folders'), use_markup=False, subtitle_lines=0)
        self.own_row.add_prefix(Gtk.Image(icon_name='dialog-information-symbolic'))
        self.trust = Adw.ComboRow(title=_('Trust Level'), model=Gtk.StringList.new(trust_titles()),
                                  subtitle_lines=0)
        self._trust_handler = self.trust.connect('notify::selected', lambda *_args: self._trusted())
        self.network = Adw.SwitchRow(title=_('Network'), subtitle_lines=0)
        self._network_handler = self.network.connect('notify::active', lambda *_args: self._networked())
        self.secrets = Adw.SwitchRow(title=_('Let Commands Read Secret Files'), subtitle_lines=0)
        self._secrets_handler = self.secrets.connect('notify::active', lambda *_args: self._secrets_switched())
        self.instructions = Adw.ComboRow(title=_('Project Instructions'),
                                         model=Gtk.StringList.new(instructions_titles()), subtitle_lines=0,
                                         subtitle=_('Whether an agent’s run in this folder reads its AGENTS.md file.'))
        self._instructions_handler = self.instructions.connect('notify::selected', lambda *_args: self._instructed())
        self.skills = Adw.ComboRow(title=_('Skills'), model=Gtk.StringList.new(instructions_titles()), subtitle_lines=0,
                                   subtitle=_('Whether an agent’s run in this folder is offered the project’s skills.'))
        self._skills_handler = self.skills.connect('notify::selected', lambda *_args: self._skills_chosen())
        self.kept_skills = Adw.ActionRow(title=_('Skills Chosen for This Folder'), use_markup=False, subtitle_lines=0)
        self.clear_skills = Gtk.Button(label=_('Clear'), valign=Gtk.Align.CENTER)
        self.clear_skills.connect('clicked', lambda *_args: self._update({'skillChoices': {}}))
        self.kept_skills.add_suffix(self.clear_skills)
        for widget in (self.path_row, self.own_row, self.trust, self.network, self.secrets, self.instructions,
                       self.skills, self.kept_skills):
            head.add(widget)
        content.add(head)
        variables = Adw.PreferencesGroup(
            title=_('Variables'),
            description=_('Given to each command run in this folder, beside Tureen’s short fixed list. A secret '
                          'value is kept in the keyring and never shown again; enter a new one to replace it.'))
        self.variables = boxed(_('Variables'))
        self.variables.set_placeholder(Gtk.Label(label=_('No variables'), margin_top=12, margin_bottom=12,
                                                 css_classes=['dim-label']))
        variables.add(self.variables)
        self.form = boxed(_('Add or Change a Variable'))
        self.name_row = Adw.EntryRow(title=_('Name'))
        self.value_row = Adw.EntryRow(title=_('Value'))
        self.secret_row = Adw.PasswordEntryRow(title=_('Secret Value'), visible=False)
        self.secret_switch = Adw.SwitchRow(title=_('Secret'), subtitle=_('Kept in the keyring, and hidden once '
                                                                         'saved.'))
        self.secret_switch.connect('notify::active', lambda *_args: self._secret_switched())
        self.save_variable = Adw.ActionRow(title=_('Save Variable'), activatable=True, use_markup=False)
        self.save_variable.add_prefix(Gtk.Image(icon_name='document-save-symbolic'))
        self.save_variable.connect('activated', lambda _row: self._save_variable())
        for widget in (self.name_row, self.value_row, self.secret_row, self.secret_switch, self.save_variable):
            self.form.append(widget)
        variables.add(self.form)
        content.add(variables)
        binds = Adw.PreferencesGroup(
            title=_('Bound Back for Tools'),
            description=_('Folders in your home folder that the sandbox shows, read-only, so that a project’s tools '
                          'work there. Tureen suggests them from the project’s files; nothing is bound back until '
                          'you confirm it. They are used only while the home folder is hidden from commands.'))
        self.binds = boxed(_('Bound Back for Tools'))
        self.binds.set_placeholder(Gtk.Label(label=_('Nothing is bound back, and nothing is suggested.'), wrap=True,
                                             margin_top=12, margin_bottom=12, css_classes=['dim-label']))
        binds.add(self.binds)
        content.add(binds)
        repositories = Adw.PreferencesGroup(
            title=_('Repositories'),
            description=_('The git tool works only in the repositories recorded here, as the folder held them when '
                          'it was granted or last looked at.'))
        self.look_again = Gtk.Button(label=_('Look Again'), valign=Gtk.Align.CENTER)
        self.look_again.connect('clicked', lambda _button: self._rescan())
        repositories.set_header_suffix(self.look_again)
        self.repositories = boxed(_('Repositories'))
        self.repositories_empty = Gtk.Label(wrap=True, margin_top=12, margin_bottom=12, margin_start=12,
                                            margin_end=12, css_classes=['dim-label'])
        self.repositories.set_placeholder(self.repositories_empty)
        repositories.add(self.repositories)
        content.add(repositories)
        remove = Adw.PreferencesGroup()
        row = Adw.ActionRow(title=_('Remove Folder'), use_markup=False,
                            subtitle=_('The agent can no longer work in it. Its files stay as they are.'))
        self.remove_button = Gtk.Button(label=_('Remove'), valign=Gtk.Align.CENTER,
                                        css_classes=['destructive-action'])
        self.remove_button.connect('clicked', lambda _button: self._ask_remove())
        row.add_suffix(self.remove_button)
        remove.add(row)
        content.add(remove)
        self.notice = _label('error')
        notice = Adw.PreferencesGroup()
        notice.add(self.notice)
        content.add(notice)

    def _fill(self) -> None:
        folder = self.folder
        self.path_row.set_subtitle(visible_line(folder['path']))
        self.own_row.set_visible(folder['holdsOwn'])
        self.own_row.set_subtitle(
            _('The agent’s file tools ask every time before reading Tureen’s own data and settings inside it, and '
              'never change them. Commands in the sandbox do not see them, and while the folder is not read only, '
              'the sandbox runs no command in it.') if folder['trust'] != 'read_only'
            else _('The agent’s file tools ask every time before reading Tureen’s own data and settings inside it, '
                   'and never change them. Commands in the sandbox do not see them.'))
        self.trust.handler_block(self._trust_handler)
        self.trust.set_selected(TRUST.index(folder['trust']) if folder['trust'] in TRUST else 1)
        self.trust.handler_unblock(self._trust_handler)
        self.trust.set_subtitle(trust_meaning(folder['trust']))
        self.network.handler_block(self._network_handler)
        self.network.set_active(folder['network'])
        self.network.handler_unblock(self._network_handler)
        self.network.set_subtitle(network_words(folder) if folder['network']
                                  else _('Off: commands in this folder cannot reach the network.'))
        self.secrets.handler_block(self._secrets_handler)
        self.secrets.set_active(folder['showSecrets'])
        self.secrets.handler_unblock(self._secrets_handler)
        self.secrets.set_subtitle(
            _('On: commands in this folder can read files that may hold secrets, such as .env and key files.')
            if folder['showSecrets'] else _('Off: files that may hold secrets, such as .env and key files, are hidden '
                                            'from commands in this folder. The file tools ask before reading them.'))
        self.instructions.handler_block(self._instructions_handler)
        self.instructions.set_selected(INSTRUCTIONS.index(folder['instructions'])
                                       if folder.get('instructions') in INSTRUCTIONS else 0)
        self.instructions.handler_unblock(self._instructions_handler)
        self.skills.handler_block(self._skills_handler)
        self.skills.set_selected(SKILLS.index(folder['skills']) if folder.get('skills') in SKILLS else 0)
        self.skills.handler_unblock(self._skills_handler)
        kept = folder.get('skillChoices') or {}
        self.kept_skills.set_subtitle(skill_line(kept_words(kept)) if kept else
                                      _('Nothing chosen. A choice is kept for a folder under Skills in a tab’s side pane.'))
        self.clear_skills.set_sensitive(bool(kept))
        self._fill_variables()
        self._fill_binds()
        self._fill_repositories()

    def _fill_variables(self) -> None:
        _clear(self.variables)
        self.variable_rows = {}
        for name, value in self.folder['environment'].items():
            secret = value == SECRET
            row = Adw.ActionRow(title=visible_line(name), use_markup=False,
                                subtitle=_('Secret: kept in the keyring') if secret else visible(value))
            edit = Gtk.Button(icon_name='document-edit-symbolic', tooltip_text=_('Change'), valign=Gtk.Align.CENTER,
                              css_classes=['flat'])
            edit.update_property([Gtk.AccessibleProperty.LABEL], [_('Change {name}').format(name=visible_line(name))])
            edit.connect('clicked', lambda _button, name=name: self.edit_variable(name))
            remove = Gtk.Button(icon_name='user-trash-symbolic', tooltip_text=_('Remove'), valign=Gtk.Align.CENTER,
                                css_classes=['flat'])
            remove.update_property([Gtk.AccessibleProperty.LABEL],
                                   [_('Remove {name}').format(name=visible_line(name))])
            remove.connect('clicked', lambda _button, name=name: self._remove_variable(name))
            row.add_suffix(edit)
            row.add_suffix(remove)
            self.variable_rows[name] = (row, edit, remove)
            self.variables.append(row)

    def _fill_binds(self) -> None:
        _clear(self.binds)
        self.bound_rows, self.suggested_rows = {}, {}
        for path in self.folder['binds']:
            row = Adw.ActionRow(title=visible_line(path), subtitle=_('Bound back, read-only'), use_markup=False)
            remove = Gtk.Button(icon_name='user-trash-symbolic', tooltip_text=_('Stop Binding Back'),
                                valign=Gtk.Align.CENTER, css_classes=['flat'])
            remove.connect('clicked', lambda _button, path=path: self._bind(path, False))
            row.add_suffix(remove)
            self.bound_rows[path] = (row, remove)
            self.binds.append(row)
        for path in self.folder['suggestedBinds']:
            row = Adw.ActionRow(title=visible_line(path), use_markup=False, subtitle_lines=0,
                                subtitle=_('Suggested for this folder’s tools. Bind Back shows {path}, read-only, to '
                                           'every command in this folder.').format(path=visible_line(path)))
            confirm = Gtk.Button(label=_('Bind Back'), valign=Gtk.Align.CENTER)
            confirm.connect('clicked', lambda _button, path=path: self._bind(path, True))
            row.add_suffix(confirm)
            self.suggested_rows[path] = (row, confirm)
            self.binds.append(row)

    def _fill_repositories(self) -> None:
        _clear(self.repositories)
        self.repository_rows, self.held_rows = [], []
        found = self.folder['repositories']
        self.repositories_empty.set_text(
            _('None recorded: the git tool works here once the folder is looked at again.') if found is None
            else _('The folder held no repository when it was last looked at.'))
        for sentence in self.folder['gitHeld']:
            row = Adw.ActionRow(title=_('Found after a command'), subtitle=visible(sentence), use_markup=False,
                                subtitle_lines=0, css_classes=['error'])
            row.add_prefix(Gtk.Image(icon_name='dialog-warning-symbolic'))
            self.held_rows.append(row)
            self.repositories.append(row)
        for path in found or ():
            row = Adw.ActionRow(title=visible_line(path), use_markup=False)
            self.repository_rows.append(row)
            self.repositories.append(row)

    def listed(self, folders: list) -> None:
        """The list read again: this folder as it is now, or the editor left when it is no longer granted."""
        found = next((folder for folder in folders if folder['id'] == self.folder['id']), None)
        if found is None:
            if not self.closed:
                self.owner.say(_('{path} is no longer granted.').format(path=visible_line(self.folder['path'])))
            self._leave()
        elif found != self.folder and not self.busy:
            self.folder = found
            self._fill()

    def say(self, words: str) -> None:
        self.notice.set_text(words)
        self.notice.set_visible(bool(words))

    # Changes.

    def _update(self, changes: dict) -> None:
        if self.closed:
            return
        self.busy = True
        self.say('')
        self.directory.call(self.engine.update_folder, self._updated, {'id': self.folder['id'], **changes})

    def _updated(self, found: Optional[dict], error: Any) -> None:
        self.busy = False
        if self.closed:
            return
        if found is not None:
            self.folder = found
        else:
            self.say(_error_words(error))
        self._fill()  # what is stored, a change refused undone

    def _confirm(self, widget: Gtk.Widget, heading: str, body: str, action: str, label: str, changes: dict) -> None:
        """Ask before a change that lets the agent do more: meanwhile `widget` shows what is stored and cannot be
        changed; the change is sent only when answered yes, and shown once the engine has made it."""
        GLib.idle_add(self._fill_later)  # after this change has been told, not within it
        widget.set_sensitive(False)

        def closed():
            self.question = None
            widget.set_sensitive(True)
        self.question = ask(widget, heading, body, action, label, lambda: self._update(changes), destructive=True,
                            closed=closed)

    def _fill_later(self) -> bool:
        if not self.closed:
            self._fill()
        return False

    def _trusted(self) -> None:
        index = self.trust.get_selected()
        trust = TRUST[index] if index < len(TRUST) else None
        if trust is None or trust == self.folder['trust'] or self.question is not None:
            return
        if trust == 'trusted':
            self._confirm(self.trust, _('Write Without Asking?'),
                          _('The agent will then change files in {path} without asking, in every run.')
                          .format(path=visible_line(self.folder['path'])), 'raise', _('Write Without Asking'),
                          {'trust': trust})
            return
        self._update({'trust': trust})

    def _instructed(self) -> None:
        index = self.instructions.get_selected()
        chosen = INSTRUCTIONS[index] if index < len(INSTRUCTIONS) else None
        if chosen is None or chosen == self.folder.get('instructions') or self.question is not None:
            return
        self._update({'instructions': chosen})

    def _skills_chosen(self) -> None:
        index = self.skills.get_selected()
        chosen = SKILLS[index] if index < len(SKILLS) else None
        if chosen is None or chosen == self.folder.get('skills') or self.question is not None:
            return
        self._update({'skills': chosen})

    def _networked(self) -> None:
        on = self.network.get_active()
        if on == self.folder['network'] or self.question is not None:
            return
        if not on:
            self._update({'network': False})
            return
        self._confirm(self.network, _('Turn the Network On?'), network_words(self.folder), 'on', _('Turn On'),
                      {'network': True})

    def _secrets_switched(self) -> None:
        on = self.secrets.get_active()
        if on == self.folder['showSecrets'] or self.question is not None:
            return
        if not on:
            self._update({'showSecrets': False})
            return
        self._confirm(self.secrets, _('Let Commands Read Secret Files?'), secrets_words(self.folder), 'show',
                      _('Let Commands Read'), {'showSecrets': True})

    def _answered(self) -> None:
        self.question = None

    def _environment(self) -> dict:
        """The folder's variables as `folders/update` takes them: a secret kept as `{"secret": true}`."""
        return {name: SECRET if value == SECRET else value for name, value in self.folder['environment'].items()}

    def _secret_switched(self) -> None:
        secret = self.secret_switch.get_active()
        self.value_row.set_visible(not secret)
        self.secret_row.set_visible(secret)

    def edit_variable(self, name: str) -> None:
        """Fill the form with a variable to change: its value, unless it is secret, which is never read back."""
        value = self.folder['environment'].get(name)
        if value is None:
            return
        self.name_row.set_text(name)
        secret = value == SECRET
        self.secret_switch.set_active(secret)
        self.value_row.set_text('' if secret else value)
        self.secret_row.set_text('')

    def _save_variable(self) -> None:
        name = self.name_row.get_text().strip()
        if not name:
            self.say(_('Give the variable a name.'))
            return
        environment = self._environment()
        if self.secret_switch.get_active():
            typed = self.secret_row.get_text()
            if not typed and environment.get(name) != SECRET:
                self.say(_('Enter the secret value of {name}.').format(name=visible(name)))
                return
            environment[name] = {'secret': typed} if typed else SECRET
        else:
            environment[name] = self.value_row.get_text()
        for row in (self.name_row, self.value_row, self.secret_row):
            row.set_text('')
        self.secret_switch.set_active(False)
        self._update({'environment': environment})

    def _remove_variable(self, name: str) -> None:
        environment = self._environment()
        if environment.pop(name, None) is not None:
            self._update({'environment': environment})

    def _bind(self, path: str, on: bool) -> None:
        binds = [found for found in self.folder['binds'] if found != path]
        self._update({'binds': [*binds, path] if on else binds})

    def _rescan(self) -> None:
        """Look again: at once where nothing holds the git tool and no repository has remotes, else after a question
        that repeats what was found and lists each repository's remotes (as the engine's record gives them: as they
        are now where they changed since the last look), which looking again takes as the ones fetch, pull and push
        may use (WP-179)."""
        held = self.folder['gitHeld']
        # A repository with nothing to list (one only not looked at again, `notLooked`) is left out.
        remotes = [found for found in self.folder.get('remotes') or ()
                   if found.get('remotes') or found.get('unread') or found.get('now') is not None]
        if not held and not remotes:
            self._update({'repositories': 'rescan'})
            return
        if self.question is not None:
            return
        lines = [*(visible(sentence) for sentence in held)]
        for found in remotes:
            if lines:
                lines.append('')
            shown = visible_line(found['repository'])
            if found.get('now') is not None:
                lines.append(_('The remotes of {0}, changed since the last look:').format(shown))
            elif found.get('unread'):
                lines.append(_('The remotes of {0} could not be read at the last look.').format(shown))
            else:
                lines.append(_('The remotes of {0}:').format(shown))
            for remote in found['now'] if found.get('now') is not None else found['remotes']:
                lines.append('  ' + visible_line(remote['name']) + '  ' + visible_line(remote['address']))
        lines += ['', _('Looking again takes the repositories in this folder as they are now as the ones the git '
                        'tool works in.')]
        if remotes:
            lines.append(_('It also takes the remotes listed here, as they are now, as the ones fetch, pull and push '
                           'may use.'))
        body = '\n'.join(lines)
        self.question = ask(self.look_again, _('Look Again?'), body, 'look', _('Look Again'),
                            lambda: self._update({'repositories': 'rescan'}), closed=self._answered)

    # Removing.

    def _ask_remove(self) -> None:
        body = '\n\n'.join((_('The agent can no longer work in it, and its variables are removed with it. Its files '
                               'stay as they are.'),
                             _('A run working in this folder goes on; what it then does there is asked about every '
                               'time.')))
        self.question = ask(self.remove_button, _('Remove {path}?').format(path=visible_line(self.folder['path'])),
                            body, 'remove', _('Remove'), self._remove, destructive=True, closed=self._answered)

    def _remove(self) -> None:
        if self.closed:
            return
        self.directory.call(self.engine.remove_folder, self._removed, {'id': self.folder['id']})

    def _removed(self, found: Optional[dict], error: Any) -> None:
        if self.closed:
            return
        if found is None:
            self.say(_error_words(error))
            return
        self._leave()

    def _leave(self) -> None:
        dialog = self.page.get_ancestor(Adw.PreferencesDialog)
        if dialog is not None and not self.closed:
            dialog.pop_subpage()
        self.close()

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        if self.question is not None:
            self.question.force_close()
        self.owner.editor_closed(self)
