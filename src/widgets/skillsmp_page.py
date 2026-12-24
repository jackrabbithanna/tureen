"""Searching SkillsMP from the Skill Manager (step 13, WP-309): a page over the manager's list, opened by Add.

**Nothing is sent but by the person's act:** one request for Enter in the words' field, one for Search, one for Load More. None
as the page opens, as they type, as the order is changed, or by the clock. The engine makes it (`skillsmp/search`), and waits for
it on a thread of the page's own (`skill_import.ImportLane`), so that a slow answer keeps none of the window's workers. Load More
asks for the next page of the words and the order that were searched, whatever the fields say by then; where that fails, what is
shown stays and it may be pressed again. A search that fails leaves no results.

**The token** is typed here and handed to the engine (`skillsmp/setToken`), which keeps it in the keyring; the field is emptied
once it is kept, and nothing here can show it again. Where the keyring is locked Save is tried all the same, as it may ask the
person to unlock it. Where SkillsMP refused it, Clear is offered beside the words that say so.

**A result** is another's text: no markup, every hidden character shown, and its addresses are text to select, never links. No
word of the page says that a skill is safe or that SkillsMP looked at it. Install begins the import from GitHub there is
(`skill_import.GitHubImport`), with the result's address; a result with none that Tureen fetches from has no Install. The page
stays under the import, which goes back to it."""
from gettext import gettext as _
from typing import Any, Callable, List, Optional

from gi.repository import Adw, Gtk, Pango

from ..hidden_text import visible_line
from ..skills.words import dropped_words, left_words, result_words, sent_words
from .skill_import import ImportLane, label, said
from .tool_switches import boxed

WORDS_MOST = 200
SORTS = ('stars', 'recent')


class ResultRow(Adw.PreferencesRow):
    """A result: its name, who made it, its description on one line, its addresses, and Install."""

    def __init__(self, result: dict, install: Callable[[dict], Any]) -> None:
        super().__init__(activatable=False, use_markup=False)
        self.result = result
        name = visible_line(result['name'])
        self.set_title(name)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3, hexpand=True)
        text.append(label(name, 'heading'))
        facts = visible_line(result_words(result))
        if facts:
            text.append(label(facts, 'caption', 'dim-label'))
        if 'description' in result:
            text.append(Gtk.Label(label=visible_line(result['description']), xalign=0, ellipsize=Pango.EllipsizeMode.END))
        for address in (result.get('address'), result.get('page')):
            if address is not None:
                text.append(label(visible_line(address), 'caption', selectable=True))
        whole = Gtk.Box(spacing=12, margin_top=9, margin_bottom=9, margin_start=12, margin_end=12)
        whole.append(text)
        self.install_button: Optional[Gtk.Button] = None
        if 'address' in result:
            self.install_button = Gtk.Button(label=_('Install'), valign=Gtk.Align.CENTER)
            # Translators: {0} is the name of a skill.
            self.install_button.update_property([Gtk.AccessibleProperty.LABEL], [_('Install {0}').format(name)])
            self.install_button.connect('clicked', lambda *_args: install(result))
            whole.append(self.install_button)
        else:
            text.append(label(_('It has no address on GitHub that Tureen can fetch from.'), 'caption', 'dim-label'))
        self.set_child(whole)


class SkillsMPPage(Adw.NavigationPage):
    """See the module. `manager` is the Skill Manager it is over."""

    def __init__(self, manager: Any) -> None:
        super().__init__(title=_('Search SkillsMP'))
        self.manager, self.engine = manager, manager.engine
        self.closed = False
        self.lane = ImportLane()
        self.keyring: Optional[str] = None  # as the engine found it; None until it said
        self.has_token = self.keeping = False
        self.asked: Optional[tuple] = None  # the words and the order whose results are shown
        self.number = 0  # the last page of them
        self.rows: List[ResultRow] = []
        self._shown = False
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=12, margin_bottom=12, margin_start=12,
                          margin_end=12)
        for child in (label(sent_words()), self._token_part(), self._search_part(), self._results_part()):
            content.append(child)
        whole = Adw.ToolbarView()
        whole.add_top_bar(Adw.HeaderBar())
        whole.set_content(Gtk.ScrolledWindow(child=content, hscrollbar_policy=Gtk.PolicyType.NEVER))
        self.set_child(whole)
        self.connect('shown', lambda *_args: self._first_shown())
        self._draw()
        self._read_status()

    def _first_shown(self) -> None:
        if not self._shown:
            self._shown = True
            self.field.grab_focus()

    def close(self) -> None:
        self.closed = True

    # The token.

    def _token_part(self) -> Gtk.Widget:
        self.token = Adw.PasswordEntryRow(title=_('SkillsMP token (optional)'))
        self.save_button = Gtk.Button(label=_('Save'), valign=Gtk.Align.CENTER)
        self.token.add_suffix(self.save_button)
        self.token.connect('changed', lambda *_args: self._draw())
        self.token.connect('entry-activated', lambda *_args: self.save())
        self.save_button.connect('clicked', lambda *_args: self.save())
        self.kept = Adw.ActionRow(title=_('A token is kept in the keyring. It is never shown again.'), title_lines=0)
        self.clear_button = Gtk.Button(label=_('Clear'), valign=Gtk.Align.CENTER)
        self.clear_button.connect('clicked', lambda *_args: self.clear())
        self.kept.add_suffix(self.clear_button)
        listed = boxed(_('SkillsMP token (optional)'))
        listed.append(self.token)
        listed.append(self.kept)
        self.keyring_words = label('', 'dim-label', visible=False)
        self.token_error = label('', 'error', visible=False)
        made = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for child in (listed, self.keyring_words, self.token_error):
            made.append(child)
        return made

    def _read_status(self) -> None:
        engine = self.engine
        self.manager.call(lambda: engine.skillsmp_status(), self._status)

    def _status(self, found: Optional[dict], error: Any) -> None:
        if self.closed:
            return
        if found is not None:
            self.has_token, self.keyring = found['hasToken'], found['keyring']
            if self.asked is not None:
                self._say_left(found.get('left'))
        self._say_token('' if error is None else said(error))
        self._draw()

    def _say_token(self, words: str) -> None:
        self.token_error.set_text(words)
        self.token_error.set_visible(bool(words))

    def save(self) -> None:
        if self.save_button.get_sensitive():
            self._keep({'token': self.token.get_text()})

    def clear(self) -> None:
        if not self.keeping:
            self._keep({'clear': True})

    def _keep(self, params: dict) -> None:
        self.keeping, engine = True, self.engine
        self._say_token('')
        self._draw()

        def done(found: Optional[dict], error: Any) -> None:
            self.keeping = False
            if self.closed:
                return
            if found is None:
                self._read_status_then_say(said(error))
                return
            self.token.set_text('')
            self.refused_button.set_visible(False)
            self._status(found, None)
        self.manager.call(lambda: engine.set_skillsmp_token(params), done)

    def _read_status_then_say(self, words: str) -> None:
        """How the keyring was found as it refused, and why it did."""
        engine = self.engine

        def done(found: Optional[dict], _error: Any) -> None:
            self._status(found, None)
            if not self.closed:
                self._say_token(words)
        self.manager.call(lambda: engine.skillsmp_status(), done)

    # The search.

    def _search_part(self) -> Gtk.Widget:
        self.field = Gtk.SearchEntry(placeholder_text=_('Words to search for'), hexpand=True)
        self.field.update_property([Gtk.AccessibleProperty.LABEL], [_('Words to search for')])
        self.field.get_delegate().set_max_length(WORDS_MOST)
        self.field.connect('changed', lambda *_args: self._draw())
        self.field.connect('activate', lambda *_args: self.search())
        self.sort = Gtk.DropDown.new_from_strings([_('Most Stars'), _('Most Recent')])
        self.sort.update_property([Gtk.AccessibleProperty.LABEL], [_('Order')])
        self.search_button = Gtk.Button(label=_('Search'), css_classes=['suggested-action'])
        self.search_button.connect('clicked', lambda *_args: self.search())
        fields = Gtk.Box(spacing=6)
        for child in (self.field, self.sort, self.search_button):
            fields.append(child)
        self.left = label('', 'dim-label', visible=False)
        made = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for child in (fields, label(_('The stars are the repository’s stars on GitHub.'), 'dim-label'), self.left):
            made.append(child)
        return made

    def _results_part(self) -> Gtk.Widget:
        self.waiting = Gtk.Box(spacing=12, visible=False)
        self.waiting.append(Adw.Spinner())
        self.waiting.append(label(_('Searching…')))
        self.error = label('', 'error', visible=False)
        self.refused_button = Gtk.Button(label=_('Clear the Token'), halign=Gtk.Align.START, visible=False)
        self.refused_button.connect('clicked', lambda *_args: self.clear())
        self.note = label('', 'dim-label', visible=False)
        self.list = boxed(_('Results'))
        self.list.set_visible(False)
        self.more_button = Gtk.Button(label=_('Load More'), halign=Gtk.Align.CENTER, visible=False)
        self.more_button.connect('clicked', lambda *_args: self.load_more())
        made = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for child in (self.note, self.list, self.error, self.refused_button, self.more_button, self.waiting):
            made.append(child)
        return made

    def _draw(self) -> None:
        """Which fields and buttons may be used now."""
        waits = self.lane.busy
        self.waiting.set_visible(waits)
        for widget in (self.field, self.sort, self.more_button):
            widget.set_sensitive(not waits)
        self.search_button.set_sensitive(not waits and bool(self.field.get_text().strip()))
        self.token.set_visible(not self.has_token)
        self.token.set_editable(not self.keeping)
        self.kept.set_visible(self.has_token)
        self.save_button.set_sensitive(self.keyring in ('available', 'locked') and not self.keeping and bool(self.token.get_text().strip()))
        self.clear_button.set_sensitive(not self.keeping)
        self.refused_button.set_sensitive(not self.keeping)
        words = {'locked': _('The keyring is locked: a search goes without the token until it is unlocked.'),
                 'absent': _('No keyring could be reached: a token cannot be saved. The search works without one.')}.get(
                     self.keyring or '', '')
        self.keyring_words.set_text(words)
        self.keyring_words.set_visible(bool(words))
        self.offer()

    def offer(self) -> None:
        """Install where no import is on its way, in this dialog or left by one before it."""
        free = self.manager.can_import()
        for row in self.rows:
            if row.install_button is not None:
                row.install_button.set_sensitive(free)

    def _say_left(self, left: Optional[dict]) -> None:
        words = left_words(left)
        self.left.set_text(words)
        self.left.set_visible(bool(words))

    def search(self) -> None:
        """One search, of what the fields say."""
        if self.search_button.get_sensitive():
            self._ask((self.field.get_text(), SORTS[self.sort.get_selected()]), 1)

    def load_more(self) -> None:
        if self.asked is not None and not self.lane.busy:
            self._ask(self.asked, self.number + 1)

    def _ask(self, asked: tuple, number: int) -> None:
        engine, typing = self.engine, self.field.has_focus() or self.field.get_delegate().has_focus()
        self.asked = asked
        self._say('')
        if number == 1:
            self._drop()

        def done(found: Optional[dict], error: Any) -> None:
            if self.closed or self.manager.requests.closed:
                return
            if found is None:
                self._say(said(error), (getattr(error, 'data', None) or {}).get('code') == 'skillsmp_token')
                self._read_status()  # what is left of the day, which a refusal may say too; SkillsMP is not asked
            else:
                self._take(found)
            self._draw()
            if typing:
                self.field.grab_focus()
        words, sort = asked
        self.lane.call(lambda: engine.search_skillsmp({'q': words, 'sort': sort, 'page': number}), done)
        self._draw()

    def _drop(self) -> None:
        """Take away the results there are."""
        self.list.remove_all()
        self.rows = []
        self.list.set_visible(False)
        self.more_button.set_visible(False)
        self._note('')

    def _say(self, words: str, refused: bool = False) -> None:
        self.error.set_text(words)
        self.error.set_visible(bool(words))
        self.refused_button.set_visible(refused)

    def _note(self, words: str) -> None:
        self.note.set_text(words)
        self.note.set_visible(bool(words))

    def _take(self, found: dict) -> None:
        self.number = found['page']
        there = {row.result.get('address') for row in self.rows} - {None}
        for result in found['results']:
            address = result.get('address')
            if address is None or address not in there:
                there.add(address)
                row = ResultRow(result, self.manager.install_found)
                self.rows.append(row)
                self.list.append(row)
        self.list.set_visible(bool(self.rows))
        self.more_button.set_visible(found['more'])
        self._say_left(found.get('left'))
        self._note(' '.join(filter(None, (
            _('The keyring is locked: this search went without the token.') if found.get('without') else '',
            _('SkillsMP found nothing for these words.') if not self.rows and not found['dropped'] else '',
            dropped_words(found['dropped'])))))
