"""What a citation's mark in a reply opens (WP-351): the document and its pages, or the passage, and the words quoted of
it, as `citations` keeps them. The words are a file's or a site's, so they are drawn as plain text."""
from gettext import gettext as _

from gi.repository import Gtk

from ..citations import heading, quotes
from ..notifications import plain
from .knowledge_common import label

# How large the quoted words are drawn before they scroll.
WIDTH_CHARS = 46
MOST_HEIGHT = 280


class CitationPopover(Gtk.Popover):
    """`entries` are a mark's: of one document's pages, or one passage. Escape, or a press elsewhere, closes it."""
    __gtype_name__ = 'TureenCitationPopover'

    def __init__(self, entries):
        super().__init__(autohide=True, position=Gtk.PositionType.BOTTOM)
        self.words = []
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=6, margin_bottom=6, margin_start=6,
                      margin_end=6)
        said = plain(heading(entries[0]))
        self.heading = label(said, selectable=False, css_classes=['heading'], max_width_chars=WIDTH_CHARS)
        box.append(self.heading)
        self.link = None
        url = entries[0].get('url')
        if isinstance(url, str) and url.lower().startswith(('https://', 'http://')):
            self.link = Gtk.LinkButton(uri=url, label=plain(url), halign=Gtk.Align.START, tooltip_text=url)
            child = self.link.get_child()
            if isinstance(child, Gtk.Label):
                child.set_wrap(True)
                child.set_wrap_mode(self.heading.get_wrap_mode())
                child.set_max_width_chars(WIDTH_CHARS)
                child.set_xalign(0)
            box.append(self.link)
        quoted = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for text, cut in quotes(entries):
            # A file's or a page's own words: no control character or direction mark of theirs is drawn as one.
            self.words.append(label(plain(text.strip('\n')), max_width_chars=WIDTH_CHARS))
            quoted.append(self.words[-1])
            if cut:
                quoted.append(label(_('The quoted words are cut here.'), selectable=False,
                                    css_classes=['dim-label', 'caption'], max_width_chars=WIDTH_CHARS))
        box.append(Gtk.ScrolledWindow(child=quoted, hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True,
                                      propagate_natural_width=True, max_content_height=MOST_HEIGHT))
        self.set_child(box)
        self.update_property([Gtk.AccessibleProperty.LABEL], [said])
        self.connect('show', self._shown)

    def _shown(self, _popover):
        """The first words take the focus as it opens, which selects them all: they are only to be read."""
        for each in self.words:
            each.select_region(0, 0)
