"""One skill, shown whole and changed in nothing (step 13, WP-304): `SkillView`, a plain widget any page or dialog holds,
and `SkillDialog`, the dialog an agent tab's Skills panel opens it in.

It asks the engine for the skill (`skills/get`) on a worker and says what `tureen skills show` says, a row each: its
name, place, folder and description, whether it is on and its marks, its version, licence and compatibility where it has
them, where else a skill of its name is, the fields Tureen acts on none of, its files, its warnings in words; then
`SKILL.md` as the raw text it is, never rendered, in a fixed-width font. A skill under review (`skill_import`) is handed
to it instead.

All of it is another's text: none is markup, and every hidden character of it is shown as its code point
(`hidden_text`), the newline and the tab of `SKILL.md` aside."""
import json
import os
from gettext import gettext as _
from types import SimpleNamespace
from typing import Any, Callable, Iterable, Optional

from gi.repository import Adw, Gtk, Pango

from ..hidden_text import visible, visible_line
from ..skills.words import marks, note_words, place_words, size_words, source_words, state_words
from .json_view import code_view
from .tool_switches import boxed

PROJECT = 'project'
BETWEEN = ' · '
# The height `SKILL.md` takes at most before it scrolls by itself, in pixels.
TEXT_MOST = 420


def naming(skill: dict, folder: Optional[str] = None) -> dict:
    """What `skills/get` finds a skill of a list by; `folder`, the one a project's was looked for in."""
    return {'place': skill['place'], 'name': skill['name'], **({'path': skill['path']} if 'path' in skill else {}),
            **({'folder': folder} if skill['place'] == PROJECT else {})}


def standing(skill: dict, asked: bool) -> str:
    """Whether a skill is on, and its marks; `asked`, that a run asks first about its project's."""
    return BETWEEN.join([state_words(skill, asked and skill['place'] == PROJECT), *marks(skill)])


def facts(skill: dict, others: Iterable[dict] = (), asked: bool = False, waiting: bool = False) -> list:
    """What there is to say of a skill (`skills/get`), but its `SKILL.md`: (what it is, its value), a line each value or
    several; `others` are the rows of its name elsewhere. One `waiting` for review (`skills/preview`) is in no place yet, and
    neither on nor off."""
    if waiting:
        made = [(_('Name'), visible_line(skill['name'])), (_('Comes from'), visible_line(source_words(skill['source']))),
                *([(_('Folder'), visible_line(skill['folder']))] if skill['folder'] else []),
                (_('Description'), visible_line(skill['description']))]
    else:
        made = [(_('Name'), visible_line(skill['name'])), (_('Place'), visible_line(place_words(skill))),
                (_('Folder'), visible_line(skill['folder'])), (_('Description'), visible_line(skill['description'])),
                (_('State'), visible_line(standing(skill, asked)))]
    made += [(title, visible_line(value)) for title, value in (
        (_('Version'), skill['version']), (_('License'), skill['license']),
        (_('Compatibility'), skill['compatibility'])) if value]
    same, elsewhere = [], []
    for other in others:
        if (other['place'], other.get('path')) == (skill['place'], skill.get('path')):
            same.append(visible_line(other['folder']))
        else:
            elsewhere.append(visible_line(_('{0} ({1})').format(place_words(other), standing(other, asked))))
    made += [(title, '\n'.join(lines)) for title, lines in (
        (_('Another folder of this name in the same place'), same), (_('Also in'), elsewhere)) if lines]
    if skill['unused']:
        made.append((_('Other fields'), '\n'.join([_('Tureen acts on none of these.'), *(
            visible_line(_('{0}: {1}').format(name, value if isinstance(value, str) else
                                              json.dumps(value, ensure_ascii=False)))
            for name, value in skill['unused'].items())])))
    files = [_('{0} ({1})').format(visible_line(file['name']), size_words(file['size'])) for file in skill['files']]
    more = skill['fileCount'] - len(skill['files'])
    if skill['moreFiles']:
        files.append(_('The skill has more files than these.'))
    elif more > 0:
        # Translators: ends a list of a skill’s files; {0} is how many files are not named.
        files.append(_('and {0} more').format(more))
    made.append((_('Files'), '\n'.join(files)))
    if skill['warnings']:
        made.append((_('Warnings'), '\n'.join(visible_line(note_words(SimpleNamespace(**note)))
                                              for note in skill['warnings'])))
    return made


class SkillView(Gtk.Box):
    """See the module. `asking`, what `skills/get` is asked (`naming`); `others` and `asked` as `facts` takes them;
    `call(work, then)` makes a call on a worker, `then(result, error)` on the main loop after it; `shown()` is told of
    each skill read. With `waiting`, a skill under review: nothing is asked, and `hand` shows it. `close`
    once it is shown no longer: what is read after that is drawn nowhere."""

    def __init__(self, engine: Any, call: Callable, asking: dict, others: Iterable[dict] = (), asked: bool = False,
                 shown: Callable[[], Any] = lambda: None, waiting: bool = False):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.engine, self.call = engine, call
        self.asking, self.others, self.asked = dict(asking), list(others), asked
        self.shown, self.waiting = shown, waiting
        self.closed = False
        self.skill: Optional[dict] = None
        self._drawn: Optional[tuple] = None  # the skill drawn, with the others said of it
        self._reads = 0
        self.status = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, css_classes=['dim-label'])
        self.again = Gtk.Button(label=_('Try Again'), halign=Gtk.Align.START, visible=False)
        self.again.connect('clicked', lambda *_args: self.load())
        self.list = boxed(visible_line(asking['name']))
        self.list.set_visible(False)
        self.heading = Gtk.Label(xalign=0, css_classes=['heading'], visible=False)
        self.text = code_view(language=None)
        self.text.set_direction(Gtk.TextDirection.LTR)
        self.text.set_monospace(True)
        self.text.update_property([Gtk.AccessibleProperty.LABEL], ['SKILL.md'])
        self.scroller = Gtk.ScrolledWindow(child=self.text, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                           propagate_natural_height=True, max_content_height=TEXT_MOST, visible=False,
                                           css_classes=['editor-frame'])
        for child in (self.status, self.again, self.list, self.heading, self.scroller):
            self.append(child)
        if waiting:
            self.status.set_visible(False)
        else:
            self.load()

    def hand(self, skill: dict) -> None:
        """Show a skill the caller has (`skills/preview`), with nothing asked of the engine."""
        if not self.closed and (skill, self.others) != self._drawn:
            self.show_skill(skill)

    def load(self, quietly: bool = False) -> None:
        """Read the skill again; the last asked wins. `quietly`, what is shown stays until the answer, and where that is
        what is shown."""
        self._reads += 1
        asked, engine, asking = self._reads, self.engine, self.asking
        if not quietly or self.skill is None:
            self._say(_('Loading…'))

        def read(skill, error):
            if self.closed or asked != self._reads:
                return
            if error is not None:
                self._say(visible(str(error)) or _('Error occurred.'), failed=True)
            elif skill is None:
                self._say(_('There is no such skill.'), failed=True)  # gone since it was listed
            elif (skill, self.others) == self._drawn:
                self._say('')
                self.shown()
            else:
                self.show_skill(skill)
                self.shown()
        self.call(lambda: engine.get_skill(asking), read)

    def _say(self, words: str, failed: bool = False) -> None:
        self.status.set_text(words)
        self.status.set_visible(bool(words))
        self.again.set_visible(failed)

    def show_skill(self, skill: dict) -> None:
        """Draw a skill as `skills/get` gives it."""
        self.skill, self._drawn = skill, (skill, list(self.others))
        self._say('')
        self.list.remove_all()
        for title, value in facts(skill, [other for other in self.others if other['folder'] != skill['folder']],
                                  self.asked, self.waiting):
            row = Adw.ActionRow(title=title, title_lines=0, subtitle_lines=0, subtitle_selectable=True,
                                css_classes=['property'])
            row.set_use_markup(False)  # before the value: it is another's words
            row.set_subtitle(value)
            self.list.append(row)
        self.list.set_visible(True)
        self.heading.set_text(visible_line(os.path.basename(skill['file'])))
        self.heading.set_visible(True)
        self.text.get_buffer().set_text(visible(skill['text']))
        self.scroller.set_visible(True)

    def close(self) -> None:
        self.closed = True


class SkillDialog(Adw.Dialog):
    """`SkillView` in a dialog of its own, titled by the skill's name."""

    def __init__(self, view: SkillView) -> None:
        super().__init__(title=visible_line(view.asking['name']), content_width=760, content_height=640)
        self.view = view
        for side in ('start', 'end', 'top', 'bottom'):
            view.set_property('margin-' + side, 12)
        page = Adw.ToolbarView()
        page.add_top_bar(Adw.HeaderBar())
        page.set_content(Gtk.ScrolledWindow(child=view, hscrollbar_policy=Gtk.PolicyType.NEVER))
        self.set_child(page)
        self.connect('closed', lambda *_args: view.close())
