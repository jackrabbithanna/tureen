"""The Skills panel of the agent tab's side pane (step 13, WP-304; in the pane since step 22, WP-420): the skills a run in
this tab would be offered and what the session chooses of each, with one switch at its head for skills as a whole.

**What it lists** is `skills/list` with the tab's working folder, read on a worker (`read`): once the page is shown, again
each time it is shown and on the engine's notices of skills and of folders (`again`), on another working folder
(`set_folder`), and where the message's completion asks before it was ever shown (`need`). One read at a time, another
after it where one was asked meanwhile, so the last asked is what is drawn.

**The groups** (`groups`) are the places in the order a name is taken from, each under its words: the project's first, with
what its folder's switch says and what was left out of it; the library's, the other programs', the system's, each further
folder's, Tureen's own; then the names chosen that no skill here has, whose choice can be taken back. A row is a skill:
its name, its description on one line, and a drop-down of what the session chooses of it, Off, Model Chooses or Always
Loaded; the row opens the skill (`skill_view`). A skill hidden by another of its name is a row that says by which and
can be used for nothing. One that is off in the library, or whose name is kept for Tureen's own, is none.

At most `MOST` rows are drawn, the field finding among all of them by name and by description, case aside.

**What it keeps** (`value`) is the request's member `skills` (`skill_choice`): `on` false for the switch off, and an entry
for a skill whose state is not what it would be without one; None where nothing is chosen. `set_value` shows one, which is
no choice of the person's; `changed()` is called for theirs.

**The folder's layer** (WP-305): the granted folder that holds the working folder, the deepest (`set_grant`, its record of
`folders/list`), may keep Off or Always Loaded for a skill by its name, which a run there goes by where the session says
nothing of it. So a row shows the session's entry, else the folder's, which "This folder" beside it says, else Model
Chooses; and a choice made of a row is an entry unless it is what the folder gives, Model Chooses among them. No other
row's entry is touched, nor any by a folder chosen or by what one keeps. **Keep for This Folder**, at the foot, gives the
folder every state as it is shown but Model Chooses (`skill_choice.laid`; `folders/update`), never the switch, and leaves
the session's entries as they are. The last row opens the Skill Manager, by the window's action.

A name, a description and a path are another's text: no markup,
every hidden character shown by its code point."""
import time
from gettext import gettext as _
from typing import Any, Callable, Dict, List, Optional

from gi.repository import Adw, Gtk, Pango

from .. import skill_choice
from ..hidden_text import visible, visible_line
from ..skills.words import left_out_words, place_words
from .feedback import toast
from .skill_view import PROJECT, SkillDialog, SkillView, naming
from .tool_switches import boxed

# The most rows drawn, and how long after a read a page shown again is not read again, in seconds.
MOST = 200
SECONDS = 1.0
# The names the message's completion offers.
OFFERS = 8


def offered(skill: dict) -> bool:
    """Whether a skill of the list, the project's aside, is one a run is offered."""
    return skill['on'] and not skill['reserved'] and skill['hiddenBy'] is None


def _words(text: str) -> Gtk.Label:
    return Gtk.Label(label=text, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, css_classes=['dim-label'])


class SkillRow(Adw.ActionRow):
    """A row of the page: a skill with what is chosen of it (`choice`, None for one hidden, `hidden` the words that say
    by which), or a name chosen that no skill here has (`skill` None)."""

    def __init__(self, name: str, skill: Optional[dict], hidden: str, choices: Gtk.StringList,
                 chosen: Callable[[str, str], Any], opened: Callable[[dict], Any]) -> None:
        subtitle = hidden or (_('Not installed, or switched off in the library') if skill is None
                              else visible_line(skill['description']))
        super().__init__(title_lines=1, subtitle_lines=1)
        self.set_use_markup(False)  # before the words: they are another's
        self.set_title(visible_line(name))
        self.set_subtitle(subtitle)
        self.name, self.skill, self.hidden = name, skill, hidden
        self.choice: Optional[Gtk.DropDown] = None
        self.setting = False
        self.source = Gtk.Label(label=_('This folder'), visible=False, valign=Gtk.Align.CENTER,
                                ellipsize=Pango.EllipsizeMode.END, css_classes=['dim-label', 'caption'])
        if hidden:
            self.set_sensitive(False)
            return
        self.choice = Gtk.DropDown(model=choices, valign=Gtk.Align.CENTER)
        self.choice.update_property([Gtk.AccessibleProperty.LABEL], [self.get_title()])
        self.choice.connect('notify::selected', lambda *_args: None if self.setting else
                            chosen(name, skill_choice.CHOICES[self.choice.get_selected()]))
        self.add_suffix(self.source)
        self.add_suffix(self.choice)
        if skill is not None:
            self.set_activatable(True)
            self.connect('activated', lambda *_args: opened(skill))

    def show_choice(self, choice: str, of_folder: bool) -> None:
        """Show the state a run would have, `of_folder` where it is what the folder keeps."""
        if self.choice is None:
            return
        self.show_source(of_folder)
        self.setting = True
        try:
            self.choice.set_selected(skill_choice.CHOICES.index(choice))
        finally:
            self.setting = False

    def show_source(self, of_folder: bool) -> None:
        if of_folder == self.source.get_visible() or self.choice is None:
            return
        self.source.set_visible(of_folder)
        if of_folder:  # said of the drop-down, which has the keyboard
            self.choice.update_property([Gtk.AccessibleProperty.DESCRIPTION], [self.source.get_text()])
        else:
            self.choice.reset_property(Gtk.AccessibleProperty.DESCRIPTION)


class SkillsPage(Gtk.Box):
    """See the module. `call(work, then)` makes a call on a worker, `then(result, error)` on the main loop after it;
    `changed()` is told of the person's choices, `listed()` of each list read; `present(dialog)` shows a dialog."""

    def __init__(self, engine: Any, call: Callable, changed: Callable[[], Any], listed: Callable[[], Any],
                 present: Callable[[Adw.Dialog], Any]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_start=12, margin_end=12)
        self.engine, self.call = engine, call
        self.changed, self.listed, self.present = changed, listed, present
        self.closed = False
        self.value: Optional[dict] = None
        self.folder: Optional[str] = None
        # The granted folder that holds it, as `folders/list` gives it; None for none, or where they are not read, which
        # `unread` says.
        self.grant: Optional[dict] = None
        self.unread = _('Loading…')
        self.keeping = False
        # `skills/list`'s last result, and the folder it was asked of; None until read.
        self.found: Optional[dict] = None
        self.found_folder: Optional[str] = None
        self.reading = self._again = self._setting = False
        self.read_at: Optional[float] = None  # when the last read began
        self.words = ''
        self.switch = Adw.SwitchRow(title=_('Skills'), title_lines=2, active=True,
                                    subtitle=_('Off, a run is offered no skills and loads none.'))
        self.switch.connect('notify::active', self._switched)
        self.list = boxed(_('Skills'))
        self.list.append(self.switch)
        self.search = Gtk.SearchEntry(placeholder_text=_('Search skills'), hexpand=True)
        self.search.update_property([Gtk.AccessibleProperty.LABEL], [_('Search skills')])
        self.search.connect('search-changed', lambda entry: self.filter(entry.get_text()))
        self.loading = Gtk.Label(label=_('Loading…'), visible=False, css_classes=['dim-label'])
        finding = Gtk.Box(spacing=12)
        finding.append(self.search)
        finding.append(self.loading)
        # A read refused, in the engine's words; and a list with nothing to show.
        self.failed = Gtk.Box(spacing=12, visible=False)
        self.failed_words = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, hexpand=True,
                                      css_classes=['error'])
        self.try_again = Gtk.Button(label=_('Try Again'), valign=Gtk.Align.CENTER)
        self.try_again.connect('clicked', lambda *_args: self.read())
        self.failed.append(self.failed_words)
        self.failed.append(self.try_again)
        self.nothing = _words('')
        self.nothing.set_visible(False)
        self.groups = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        self.more = _words('')
        self.more.set_visible(False)
        self.keep_row = Adw.ActionRow(title=_('Keep for This Folder'), title_lines=2, subtitle_lines=0, use_markup=False)
        self.keep_button = Gtk.Button(label=_('Keep'), valign=Gtk.Align.CENTER)
        self.keep_button.update_property([Gtk.AccessibleProperty.LABEL], [_('Keep for This Folder')])
        self.keep_button.connect('clicked', lambda *_args: self.keep())
        self.keep_row.add_suffix(self.keep_button)
        foot = boxed(_('Keep for This Folder'))
        foot.append(self.keep_row)
        self.manager_row = Adw.ActionRow(title=_('Skill Manager'), title_lines=2, subtitle_lines=0, use_markup=False,
                                         subtitle=_('Every skill outside a project: switch it, look at it, or remove it.'),
                                         activatable=True, action_name='win.skill_manager')
        self.manager_row.add_suffix(Gtk.Image(icon_name='go-next-symbolic'))
        manager = boxed(_('Skill Manager'))
        manager.append(self.manager_row)
        for child in (self.list, finding, self.failed, self.nothing, self.groups, self.more, foot, manager):
            self.append(child)
        self._choices = Gtk.StringList.new([_('Off'), _('Model Chooses'), _('Always Loaded')])
        self._drawn: List[tuple] = []  # the groups drawn, each with the list of its rows
        self.rows: Dict[tuple, SkillRow] = {}  # those drawn, by what they are (`_entries`)
        self._made: Dict[tuple, SkillRow] = {}  # and those drawn before, used again while they say the same
        self.connect('map', lambda *_args: self.shown())
        self._show_keep()

    # Reading.

    def shown(self) -> None:
        """The page came to be seen: read, unless a read began within the last second."""
        if self.read_at is None or time.monotonic() - self.read_at >= SECONDS:
            self.read()

    def need(self) -> None:
        """The list is wanted, whether or not the page was shown: read where it never was, and where that failed."""
        if self.found is None and not self.reading:
            self.shown()

    def again(self) -> None:
        """Something of the skills or the folders changed: what was read is read again."""
        if self.read_at is not None:
            self.read()

    def set_folder(self, folder: Optional[str]) -> None:
        """The tab's working folder (None for none), whose project's skills are listed."""
        if folder != self.folder:
            self.folder = folder
            self.again()
            self._show_keep()

    def set_grant(self, grant: Optional[dict], unread: str = '') -> None:
        """The granted folder that holds the working folder, the deepest, as it is now; None for none, or where the granted
        folders are not read, `unread` then the words that say so."""
        before, self.grant, self.unread = self.kept(), grant, unread
        if self.kept() != before:
            self.draw()
        self._show_keep()

    def read(self) -> None:
        if self.closed:
            return
        self.read_at = time.monotonic()
        if self.reading:
            self._again = True
            return
        self.reading, self._again = True, False
        self.loading.set_visible(True)
        engine, folder = self.engine, self.folder

        def done(found, error):
            self.reading = False
            if self.closed:
                return
            if self._again:
                self.read()
                return
            self.loading.set_visible(False)
            self.failed.set_visible(error is not None)
            if error is not None:
                self.failed_words.set_text(visible(str(error)) or _('Error occurred.'))
                return
            if (found, folder) != (self.found, self.found_folder):  # else the rows stay, and the keyboard where it is
                self.found, self.found_folder = found, folder
                self.draw()
            self.listed()
        self.call(lambda: engine.list_skills({'folder': folder} if folder is not None else {}), done)

    def close(self) -> None:
        self.closed = True

    # What is chosen.

    def on(self) -> bool:
        return skill_choice.is_on(self.value)

    def set_value(self, value: Optional[dict]) -> None:
        """Show what a session, a draft or a saved agent chooses of skills; None for nothing."""
        if value == self.value:
            return
        self.value = value
        self._setting = True
        try:
            self.switch.set_active(self.on())
        finally:
            self._setting = False
        self.draw()
        self._show_keep()

    def kept(self) -> dict:
        """What the granted folder keeps of skills by name."""
        return (self.grant or {}).get('skillChoices') or {}

    def _of_folder(self, name: str) -> bool:
        """Whether a skill's state is the folder's: it keeps one, and the session says nothing."""
        return name in self.kept() and name not in skill_choice.choices(self.value)

    def _keep(self, on: bool, choices: dict) -> None:
        self.value = {**({} if on else {'on': False}), **({'choices': choices} if choices else {})} or None
        self._show_keep()
        self.changed()

    def _switched(self, *_args) -> None:
        self.groups.set_sensitive(self.switch.get_active())
        if not self._setting:
            self._keep(self.switch.get_active(), dict(skill_choice.choices(self.value)))

    def _chosen(self, name: str, choice: str) -> None:
        """What the person chose of a skill: an entry, unless it is what the folder gives. The rows stay as they are drawn,
        one of a name no skill here has too, so that a choice taken back can be made again."""
        choices = {other: kept for other, kept in skill_choice.choices(self.value).items() if other != name}
        if choice != skill_choice.choice(name, self.kept()):
            choices[name] = choice
        self._keep(self.on(), choices)
        for row in self.rows.values():
            if row.name == name:
                row.show_source(self._of_folder(name))

    # What the folder keeps.

    def _show_keep(self) -> None:
        """The row at the foot: which folder it keeps the choices for, or why it can for none."""
        grant = self.grant
        if grant is not None:
            # Translators: {0} is a folder; “these choices” are those of the page, of each skill.
            said = _('Runs in {0} and the folders in it start with these choices.').format(visible_line(grant['path']))
        elif self.folder is None:
            said = _('Choices are kept for a granted folder. Choose a working folder on the Folders page first.')
        else:
            said = self.unread or _('No granted folder holds the working folder, so no choice can be kept for it.')
        self.keep_row.set_subtitle(said)
        self.keep_row.set_sensitive(grant is not None)
        self.keep_button.set_sensitive(grant is not None and not self.keeping
                                       and skill_choice.laid(self.kept(), self.value) != self.kept())

    def keep(self) -> None:
        """Give the granted folder the states the page shows; the session's own entries stay."""
        grant = self.grant
        if grant is None or self.keeping or self.closed:
            return
        engine, given = self.engine, {'id': grant['id'], 'skillChoices': skill_choice.laid(self.kept(), self.value)}
        self.keeping = True
        self._show_keep()

        def done(found, error):
            self.keeping = False
            if self.closed:
                return
            if found is None:
                toast(self, visible(str(error)) or _('Error occurred.'))
            else:
                # Translators: {0} is a folder, whose choice of skills was kept.
                toast(self, _('Kept for {0}.').format(visible_line(found['path'])))
                if self.grant is not None and self.grant['id'] == found['id']:
                    self.set_grant(found)
            self._show_keep()
        self.call(lambda: engine.update_folder(given), done)

    # Drawing.

    def filter(self, words: str) -> None:
        """Show the rows whose name or description holds `words`, case aside."""
        words = words.strip().casefold()
        if words != self.words:
            self.words = words
            self.draw()

    def project(self) -> Optional[dict]:
        """What was found of the project of the working folder; None where no granted folder holds it."""
        return (self.found or {}).get('project')

    def _project_skills(self) -> list:
        """The project's skills a run in the folder is offered, or asks about first."""
        project = self.project()
        return project['skills'] if project is not None and project['state'] != 'no' else []

    def _groups(self) -> List[tuple]:
        """The groups in order, each (its heading, the lines under it, its rows), a row (what tells it from another, the
        name, the skill or None, why it is hidden or '')."""
        made: List[tuple] = []
        project, ours = self.project(), self._project_skills()
        first = {skill['name'] for skill in ours}
        if project is not None:
            lines = []
            if project['state'] == 'no':
                lines = [_('This folder’s skills are not read. Preferences has the folder’s switch.')]
            elif ours and project['state'] == 'ask':
                lines = [_('The next run in this folder asks whether to read these.')]
            lines += [visible(words) for words in left_out_words(project)]
            if ours or lines:
                made.append((_('The project'), lines, [((PROJECT, '', skill['name']), skill['name'], skill, '')
                                                       for skill in ours]))
        by_place: Dict[tuple, list] = {}
        names = set(first)
        for skill in (self.found or {}).get('skills') or ():
            if not skill['on'] or skill['reserved']:
                continue
            place = (skill['place'], skill.get('path', ''))
            hider = {'place': PROJECT} if skill['name'] in first else skill['hiddenBy']
            # Translators: {0} is the heading of a group of skills: where they are kept.
            hidden = '' if hider is None else _('Hidden by the skill of the same name under “{0}”.').format(
                visible_line(place_words(hider)))
            names.add(skill['name'])
            by_place.setdefault(place, []).append(((*place, skill['name']), skill['name'], skill, hidden))
        made += [(visible_line(place_words(rows[0][2])), [], rows) for rows in by_place.values()]
        missing = [name for name in dict.fromkeys((*skill_choice.choices(self.value), *self.kept())) if name not in names]
        if missing:
            # Translators: the heading of the skills chosen by name, for this session or for its folder, that are not on
            # this computer, or are switched off.
            made.append((_('Chosen and Not Here'), [], [((None, '', name), name, None, '') for name in missing]))
        return made

    def _holds(self, row: tuple) -> bool:
        _key, name, skill, _hidden = row
        return self.words in name.casefold() or skill is not None and self.words in skill['description'].casefold()

    def draw(self) -> None:
        """Draw the groups again, of what was read, what is chosen and what the field holds; a row that would say
        what one made before says is that one."""
        if self.found is None:
            return
        groups = [(heading, lines, [row for row in rows if self._holds(row)] if self.words else rows)
                  for heading, lines, rows in self._groups()]
        # A name chosen and not here is drawn whatever the number of the others: its row alone can take it back.
        room = MOST - sum(len(rows) for _heading, _lines, rows in groups if rows and rows[0][2] is None)
        chosen = skill_choice.choices(self.value)
        for group, listed in self._drawn:
            listed.remove_all()  # a row belongs to one list at a time
            self.groups.remove(group)
        self._drawn, self.rows, left = [], {}, 0
        for heading, lines, rows in groups:
            if rows and rows[0][2] is not None:
                kept = rows[:max(room, 0)]
                room, left = room - len(kept), left + len(rows) - len(kept)
            else:
                kept = rows[:MOST]
                left += len(rows) - len(kept)
            if not kept and (rows or self.words):
                continue
            group = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            group.append(Gtk.Label(label=heading, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                                   css_classes=['heading']))
            for line in lines:
                group.append(_words(line))
            listed = boxed(heading)
            for key, name, skill, hidden in kept:
                row = self._made.get(key)
                if row is None or (row.skill, row.hidden) != (skill, hidden):
                    row = self._made[key] = SkillRow(name, skill, hidden, self._choices, self._chosen, self._opened)
                row.show_choice(skill_choice.choice(name, self.kept(), chosen), self._of_folder(name))
                listed.append(row)
                self.rows[key] = row
            listed.set_visible(bool(kept))
            group.append(listed)
            self.groups.append(group)
            self._drawn.append((group, listed))
        if len(self._made) > 2 * MOST:
            self._made = dict(self.rows)
        self.groups.set_sensitive(self.on())
        self.nothing.set_text(_('No skill holds these words.') if self.words else _('No skill is switched on.'))
        self.nothing.set_visible(not self._drawn)
        # Translators: at the end of a list of skills too long to draw; {0} is how many are not drawn.
        self.more.set_text(_('{0} more. Find one by its name.').format(left))
        self.more.set_visible(left > 0)

    # One skill.

    def _opened(self, skill: dict) -> None:
        """A row pressed: the skill in a dialog, with where else its name is."""
        project, found = self.project(), self.found or {'skills': ()}
        others = [row for row in (*(project['skills'] if project is not None else ()), *found['skills'])
                  if row['name'] == skill['name'] and row['folder'] != skill['folder']]
        self.present(SkillDialog(SkillView(self.engine, self.call, naming(skill, self.found_folder), others,
                                           project is not None and project['state'] == 'ask')))

    # The message's completion.

    def names(self, typed: str) -> List[tuple]:
        """The skills `/NAME` would load whose names begin with `typed`, then those whose names hold it, case aside, each
        (its name, its description), `OFFERS` at most: the project's first, whatever the session chooses of one; none
        while skills are off for the session, when a name loads nothing."""
        if self.found is None or not self.on():
            return []
        found: Dict[str, str] = {}
        for skill in (*self._project_skills(), *filter(offered, self.found['skills'])):
            found.setdefault(skill['name'], skill['description'])
        typed = typed.casefold()
        begin = [name for name in found if name.casefold().startswith(typed)]
        hold = [name for name in found if typed in name.casefold() and not name.casefold().startswith(typed)]
        return [(name, found[name]) for name in (*begin, *hold)[:OFFERS]]
