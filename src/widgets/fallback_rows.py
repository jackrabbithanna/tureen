"""The fallback models on a model's page in the model manager (step 16, WP-353, `fallbacks`): a row for each, in the order
they are asked, a list of the host's other chat models with a search; the next row is shown once the one before it holds
one. Every choice writes the whole list at once: None takes one out, and one that stands in another row changes places
with it. Under the rows, what may be unexpected of those chosen, as `fallbacks.warnings` has it."""
from gettext import gettext as _

from gi.repository import Adw, Gtk

from ..agent import context as contexts
from ..fallbacks import warnings
from .search import searchable


def placed(chosen, place, name):
    """`chosen` with `name` in `place` (its length for one more), None for none there: one that stands elsewhere changes
    places with what was there."""
    made = list(chosen)
    if name is None:
        return made[:place] + made[place + 1:]
    if place >= len(made):
        return [each for each in made if each != name] + [name]
    if name in made:
        made[made.index(name)] = made[place]
    made[place] = name
    return made


class FallbackRows(Adw.PreferencesGroup):
    """`most` rows; `write(names)` is given every new list, and answers with `show` or `refused`."""

    def __init__(self, most, write, **kwargs):
        super().__init__(title=_('Fallback Models'), description=_(
            'Where this model cannot answer, the gateway asks these in order. The reply says which model gave it, and '
            'costs what that one costs.'), visible=False, **kwargs)
        self._write = write
        self._chosen: list = []
        self._offered: list = [None]
        self._choices: list = [None]
        self._showing = False
        self.rows = []
        for place in range(most):
            # Translators: {0} is the place of a fallback model in the order they are asked: 1, 2 or 3.
            row = searchable(Adw.ComboRow(title=_('Fallback {0}').format(place + 1)))
            row.connect('notify::selected', self._choose, place)
            self.rows.append(row)
            self.add(row)
        self.notes = Gtk.Label(wrap=True, xalign=0, visible=False, margin_top=6, margin_start=12, margin_end=12)
        self.notes.add_css_class('caption')
        self.error = Gtk.Label(wrap=True, xalign=0, visible=False, margin_top=6, margin_start=12, margin_end=12)
        self.error.add_css_class('caption')
        self.error.add_css_class('error')
        for label in (self.error, self.notes):
            self.add(label)
        for row in self.rows:
            row.update_relation([Gtk.AccessibleRelation.DESCRIBED_BY],
                                [Gtk.AccessibleList.new_from_list([self.error, self.notes])])
        self.show([])

    @property
    def chosen(self):
        return list(self._chosen)

    def offer(self, names):
        """The host's other chat models, as its list has them."""
        self._offered = [None, *names]
        self.show(self._chosen)

    def show(self, chosen):
        """The fallbacks as they are kept; one the host no longer lists is shown all the same."""
        self._chosen = list(chosen)
        self._showing = True
        try:
            choices = self._offered + [name for name in chosen if name not in self._offered]
            for place, row in enumerate(self.rows):
                row.set_model(Gtk.StringList.new([_('None') if name is None else name for name in choices]))
                row.set_selected(choices.index(chosen[place]) if place < len(chosen) else 0)
                row.set_visible(place <= len(chosen))
            self._choices = choices
        finally:
            self._showing = False
        self.error.set_visible(False)

    def refused(self, words):
        """Say why the last choice was not kept, and show what is."""
        self.show(self._chosen)
        self.error.set_text(words)
        self.error.set_visible(True)

    def judge(self, details, own, others, listed):
        """Say under the rows what `fallbacks.warnings` finds, and the context a request to this model is held to where one
        of them lowers it. Each choice is read for by itself, on a worker: what was read for an older one, and comes after
        another was made, says nothing of that."""
        if [each.model for each in others] != self._chosen:
            return
        lines = warnings(details, own, others, listed)
        asked = [each for each in others if listed is None or each.model in listed]
        held = contexts.window(details, None, False, given=own.limit if own.source == contexts.PERSON else None,
                               fallbacks=asked).limit
        if held and own.limit and held < own.limit:
            lines.append(_('A request to this model is held to {0} tokens, the smallest context among it and its '
                           'fallbacks.').format(held))
        self.notes.set_text('\n'.join(lines))
        self.notes.set_visible(bool(lines))

    def _choose(self, row, _property, place):
        selected = row.get_selected()
        if self._showing or selected >= len(self._choices):
            return
        made = placed(self._chosen, place, self._choices[selected])
        if made != self._chosen:
            self._write(made)
