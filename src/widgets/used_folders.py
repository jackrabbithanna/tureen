"""Projects made of the folders used already (step 23, WP-433), by **From Folders You Used…** alone and never unasked: the working
folders of the agents' sessions that are in no project (`projects/usedFolders`), each a line with a tick box, how many sessions
it has and a name that can be changed. None is ticked to begin with. **Make Projects** makes one of each folder ticked and moves
its sessions into it (`projects/fromFolders`), each by itself: a line made leaves the list, one refused stays as it was typed,
with why, and with none left ticked the dialog closes. Where the call itself fails some may be made all the same: the list is
read again, and those no longer in it leave it. It grants no folder.

A path and a name are shown as plain text, every mark in them visible; a path too long for its line is cut at its front."""
import unicodedata
from gettext import gettext as _
from gettext import ngettext
from typing import Any, Callable, List, Optional

from gi.repository import Adw, GLib, Gtk, Pango

from ..agent.recipe import MOST_NAME
from ..engine import own
from ..engine.errors import EngineError, from_error
from ..notifications import plain
from .project_dialogs import ask_home, error_label, folder_words, home_words, refusal, taken_words
from .timeline import visible_line
from .tool_switches import boxed


class UsedFolder(Gtk.ListBoxRow):
    """One folder (`found`, as `projects/usedFolders` gives it); `changed()` as it is ticked or its name changed."""

    def __init__(self, found: dict, changed: Callable[[], None]) -> None:
        super().__init__(activatable=False, focusable=False)
        self.folder: str = found['folder']
        self.home = False  # whether the home folder was confirmed
        path = visible_line(self.folder)
        self.label = Gtk.Label(label=path, xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.START)
        self.label.set_tooltip_text(path)
        self.check = Gtk.CheckButton(child=self.label)
        self.check.connect('toggled', lambda *_args: changed())
        self.count = Gtk.Label(label=ngettext('{n} agent session', '{n} agent sessions', found['sessions']).format(
            n=found['sessions']), css_classes=['dim-label'])
        self.gone = Gtk.Label(label=_('Not there any more'), css_classes=['dim-label'], visible=found['gone'])
        facts = Adw.WrapBox(child_spacing=12, line_spacing=4)
        facts.append(self.count)
        facts.append(self.gone)
        self.entry = Gtk.Entry(text=found['name'], max_length=MOST_NAME, truncate_multiline=True, activates_default=True,
                               hexpand=True)
        self.entry.update_property([Gtk.AccessibleProperty.DESCRIPTION], [path])
        named = Gtk.Box(spacing=12)
        named.append(Gtk.Label(label=_('Name'), mnemonic_widget=self.entry))
        named.append(self.entry)
        self.error = error_label()
        self.entry.connect('changed', lambda *_args: self.say(''))
        self.entry.connect('changed', lambda *_args: changed())
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=12, margin_bottom=12, margin_start=12,
                      margin_end=12)
        for part in (self.check, facts, named, self.error):
            box.append(part)
        self.set_child(box)

    def ticked(self) -> bool:
        return self.check.get_active()

    def name(self) -> str:
        return unicodedata.normalize('NFC', self.entry.get_text().strip())

    def fit(self) -> bool:
        return len(self.name().splitlines()) == 1 and len(self.name()) <= MOST_NAME

    def say(self, words: str) -> None:
        self.error.set_text(plain(words))
        self.error.set_visible(bool(words))


class UsedFoldersDialog(Adw.Dialog):
    """See the module. `view` is the section's, which is insensitive once the window quits: nothing is asked or drawn then.
    `made(project)` with the first project of each answer that made one."""

    def __init__(self, context: Any, view: Gtk.Widget, made: Callable[[dict], None]) -> None:
        super().__init__(title=_('From Folders You Used'), content_width=520)
        self.engine, self.directory = context.engine, context.directory
        self.view, self.made = view, made
        self.closed = self.busy = False
        self.lines: List[UsedFolder] = []
        self.question: Optional[Adw.AlertDialog] = None  # the home folder's, for tests
        self._homes: List[UsedFolder] = []  # those refused until the home folder is confirmed, not asked about yet

        header = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
        cancel = Gtk.Button(label=_('Cancel'))
        cancel.connect('clicked', lambda *_args: self.close())
        self.make_button = Gtk.Button(label=_('Make Projects'), css_classes=['suggested-action'], sensitive=False)
        self.make_button.connect('clicked', lambda *_args: self.act())
        header.pack_start(cancel)
        header.pack_end(self.make_button)

        self.about = Gtk.Label(label=_('Loading…'), xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
        self.list = boxed(_('Folders'))
        self.list.set_visible(False)
        self.more = Gtk.Label(xalign=0, wrap=True, visible=False, css_classes=['dim-label'])
        self.notice = error_label()
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=12, margin_bottom=12, margin_start=12,
                       margin_end=12)
        for part in (self.about, self.list, self.more, self.notice):
            body.append(part)
        self.scrolled = Gtk.ScrolledWindow(child=body, propagate_natural_height=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        view_box = Adw.ToolbarView(content=self.scrolled)
        view_box.add_top_bar(header)
        self.set_child(view_box)
        self.set_default_widget(self.make_button)
        self.connect('closed', self._closed)
        self.directory.call(self.engine.used_folders, self._read)

    def _closed(self, *_args: Any) -> None:
        self.closed = True
        if self.question is not None:
            self.question.force_close()

    def _over(self) -> bool:
        return self.closed or not self.view.is_sensitive()

    def _say(self, words: str) -> None:
        self.notice.set_text(plain(words))
        self.notice.set_visible(bool(words))

    def _read(self, found: Optional[dict], error: Any) -> None:
        if self._over():
            return
        if found is None:
            self.about.set_visible(False)
            self._say(str(error) or _('Error occurred.'))
            return
        for each in found['folders']:
            line = UsedFolder(each, self._update)
            self.lines.append(line)
            self.list.append(line)
        self._about()
        self.more.set_text(_('Only the {most} folders used last are listed.').format(most=own.PROJECT_USED_FOLDERS))
        self.more.set_visible(found['more'])
        if self.lines:
            self.lines[0].check.grab_focus()

    def _about(self) -> None:
        self.about.set_text(_('Each folder you tick becomes a project, and the agent sessions that work in it and are in no '
                              'project are moved into it. This grants no folder.') if self.lines else
                            _('There is no folder to offer: no agent session outside a project has a working folder.'))
        self.list.set_visible(bool(self.lines))

    def _drop(self, line: UsedFolder) -> None:
        self.lines.remove(line)
        self.list.remove(line)

    def ticked(self) -> List[UsedFolder]:
        return [line for line in self.lines if line.ticked()]

    def _update(self) -> None:
        ticked = self.ticked()
        names = {line.name().casefold() for line in ticked}
        self.make_button.set_sensitive(bool(ticked) and all(line.fit() for line in ticked) and len(names) == len(ticked)
                                       and not self.busy)
        self.list.set_sensitive(not self.busy)
        twice = len(names) < len(ticked) and all(line.fit() for line in ticked)
        self._say(_('Two of the folders ticked have the same name.') if twice else '')

    # Making them.

    def act(self) -> None:
        if not self._over() and not self.busy and self.make_button.get_sensitive():
            self._homes.clear()
            self._make(self.ticked())

    def _make(self, lines: List[UsedFolder]) -> None:
        for line in lines:
            line.say('')
        self.busy = True
        self._update()
        self.directory.call(self.engine.projects_from_folders, lambda found, error: self._answered(lines, found, error),
                            {'folders': [{'folder': line.folder, 'name': line.name(),
                                          **({'homeConfirmed': True} if line.home else {})} for line in lines]})

    def _answered(self, lines: List[UsedFolder], found: Optional[dict], error: Any) -> None:
        if found is None and not self._over():
            words = str(error) or _('Error occurred.')
            self.directory.call(self.engine.used_folders, lambda now, _error: self._read_again(now, words))
            return
        self.busy = False
        answers = found['folders'] if found is not None else []
        projects = [answer['project'] for answer in answers if 'project' in answer]
        if projects:
            self.made(projects[0])
        if self._over():
            return
        refused = []
        for line, answer in zip(lines, answers):
            if 'project' in answer:
                self._drop(line)
            else:
                refused.append(line)
                self._refused(line, from_error(answer['refused']))
        self._update()
        if not self.ticked():
            self.close()
        elif self._homes:
            self._ask_home()
        elif refused:
            self._into_view(refused[0])

    def _into_view(self, line: UsedFolder) -> None:
        """Give a line's name the keyboard's focus and bring it into view. The focus scrolls to it too, by an animation
        of GTK's; the place is set here as well, at once, so that it does not hang on that animation running to its end."""
        line.entry.grab_focus()

        def scroll() -> bool:
            if not self._over() and line in self.lines:
                known, bounds = line.entry.compute_bounds(self.scrolled)  # the name alone: a line can be higher than the list
                adjustment = self.scrolled.get_vadjustment()
                top, bottom = bounds.get_y(), bounds.get_y() + bounds.get_height()
                if known and top < 0:
                    adjustment.set_value(adjustment.get_value() + top)
                elif known and bottom > self.scrolled.get_height():
                    adjustment.set_value(adjustment.get_value() + bottom - self.scrolled.get_height())
            return GLib.SOURCE_REMOVE
        GLib.idle_add(scroll)

    def _read_again(self, found: Optional[dict], words: str) -> None:
        """After a call that failed, for the reason `words`: a line whose folder is not in the list as it is now was made, and
        goes; the others stay as they were typed."""
        self.busy = False
        if self._over():
            return
        if found is not None:
            still = {each['folder'] for each in found['folders']}
            for line in [line for line in self.lines if line.folder not in still]:
                self._drop(line)
            self._about()
        self._update()
        self._say(words)

    def _refused(self, line: UsedFolder, error: EngineError) -> None:
        data = refusal(error)
        if data.get('reason') == 'home':
            self._homes.append(line)
            line.say(home_words())
        elif data.get('reason') == 'taken':
            line.say(taken_words(data['name']))
        elif data.get('reason') == 'moved':
            line.say(_('{folder} leads to another folder now, so no project was made of it. Open the list again.').format(
                folder=visible_line(line.folder)))
        elif 'reason' in data:
            line.say(folder_words(error, line.folder))
        else:
            line.say(str(error) or _('Error occurred.'))

    def _ask_home(self) -> None:
        """The home folder's second confirmation, of one line after another; one confirmed is made at once."""
        if self._over() or not self._homes:
            return
        line = self._homes.pop(0)

        def use() -> None:
            if not self._over():
                line.home = True
                self._make([line])
        self.question = ask_home(self, line.folder, use, lambda: setattr(self, 'question', None), self._ask_home)


__all__ = ['UsedFolder', 'UsedFoldersDialog']
