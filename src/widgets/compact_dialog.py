"""Compact, asked for in an agent's session (step 15, WP-337) or in a chat (WP-338, `chat`): the dialog that says what the session's next request would
hold and takes the person's words on what to keep.

It is made with what `sessions/compact` answered to a look (`dryRun`): `figures` and whether the session is `ready`, has
`nothing` to win, which leaves Compact insensitive and says so, or has a run under way that is asked (`waits`), of which
nothing is said to be too little: the run goes on working until it takes the asking. A chat's says, where the part to be
summarised holds pictures or PDFs (`attached`), that they are no longer sent. Where the settings name another model than the
session's own to write the summary (`writer`, WP-340), it is named, and that the conversation is sent to its host. Nothing here calls the engine:
`compact(words)` is told the words, '' for none, once Compact is pressed."""
from gettext import gettext as _
from typing import Callable, Optional

from gi.repository import Adw, Gtk, Pango

from ..engine.records import KEEP_WORDS
from ..run_words import model_words

ACTION = 'compact'


class CompactDialog(Adw.AlertDialog):
    """See the module. `field` holds the words, `size` says the next request's size, `line` what else there is to say,
    `files` that pictures and PDFs are no longer sent, `writer` which other model writes the summary."""

    def __init__(self, state: str, figures: dict, compact: Callable[[str], None], chat: bool = False,
                 attached: bool = False, writer: Optional[dict] = None) -> None:
        super().__init__(
            heading=_('Compact This Chat?') if chat else _('Compact This Session?'),
            body=_('The older part of the chat is replaced, in what the model is sent, by a summary the model writes. '
                   'Nothing is removed from the chat.') if chat else
            _('The older part of the session is replaced, in what the model is sent, by a summary the model writes. '
              'Nothing is removed from the timeline.'))
        self.compact, self.nothing = compact, state == 'nothing'
        self.add_response('cancel', _('Cancel'))
        self.add_response(ACTION, _('Compact'))
        self.set_response_appearance(ACTION, Adw.ResponseAppearance.SUGGESTED)
        self.set_default_response('cancel')
        self.set_close_response('cancel')
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.size = self._label(size_words(figures))
        nothing = nothing_words(chat)
        said = (nothing if self.nothing else
                _('A run is under way: the compact is made before its next request.') if state == 'waits' else '')
        self.line = self._label(said)
        self.line.set_visible(bool(said))
        self.files = self._label(_('Pictures and PDFs in the older part are no longer sent to the model.'))
        self.files.set_visible(attached and not self.nothing)
        self.writer = self._label(_('{0} writes the summary: the conversation is sent to that model’s host.').format(
            model_words(writer)) if writer else '')
        self.writer.set_visible(bool(writer) and not self.nothing)
        # Its words are plain text; the outline the model is told to write stays as it is.
        self.field = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False, top_margin=6, bottom_margin=6,
                                  left_margin=6, right_margin=6)
        label = Gtk.Label(label=_('What to keep (optional)'), xalign=0, margin_top=6, mnemonic_widget=self.field)
        self.field.update_property([Gtk.AccessibleProperty.LABEL], [_('What to keep (optional)')])
        self.count = Gtk.Label(xalign=1, css_classes=['dim-label', 'caption'])
        self.field.get_buffer().connect('changed', lambda *_args: self._changed())
        for child in (self.size, self.line, self.files, self.writer, label,
                      Gtk.ScrolledWindow(child=self.field, height_request=96, css_classes=['card'],
                                         hscrollbar_policy=Gtk.PolicyType.NEVER), self.count):
            box.append(child)
        self.set_extra_child(box)
        self.connect('response', self._answered)
        self._changed()

    @staticmethod
    def _label(text: str) -> Gtk.Label:
        return Gtk.Label(label=text, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)

    def words(self) -> str:
        buffer = self.field.get_buffer()
        return buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False)

    def _changed(self) -> None:
        """The count under the field, and Compact, which more than the bound leaves insensitive."""
        written = len(self.words())
        self.count.set_text(_('{0} of {1} characters').format(f'{written:,}', f'{KEEP_WORDS:,}'))
        over = written > KEEP_WORDS
        self.count.set_css_classes(['error', 'caption'] if over else ['dim-label', 'caption'])
        self.set_response_enabled(ACTION, not over and not self.nothing)

    def _answered(self, _dialog, response: str) -> None:
        if response == ACTION:
            self.compact(self.words().strip())


def nothing_words(chat: bool) -> str:
    """That a chat, or an agent's session, has too little to compact."""
    return (_('There is too little in the earlier messages to compact.') if chat else
            _('There is too little earlier work to compact.'))


def size_words(figures: dict) -> str:
    """What the session's next request would hold, by `sessions/compact`'s figures, and its share of the model's context
    where that is known."""
    used, limit = figures.get('tokens') or 0, figures.get('limit')
    if limit:
        return _('The next request would hold about {0} tokens, {1}% of the model’s context.').format(
            f'{used:,}', round(100 * used / limit))
    return _('The next request would hold about {0} tokens.').format(f'{used:,}')
