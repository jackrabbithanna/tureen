"""Characters a reader of a text does not see, and a text with each of them shown (step 13, WP-304). Pure, with nothing to
load: what reads a skill (`skills.reading`), what gives one to a model (`agent.skill_tools`), the window's view of one
(`widgets.skill_view`) and `tureen skills` go by this one test.

**Hidden** (`hidden_character`) is every control, invisible and direction-changing character: the control and format
characters of Unicode, the zero-width ones, the soft hyphen, the byte-order mark and the tag characters among them; the
line and paragraph separators; the variation selectors; and the few letters and marks that draw nothing. It is wider than
what a card or a command's other output shows by code point (`timeline.visible`, `cli.output.visible`), which is what
could change how the text round it reads.

**Shown** (`visible`) is its code point, `⟨U+200B⟩`, in its place: nothing is dropped, so that what is shown can be told
from what is there."""
import json
import unicodedata
from typing import Any, Tuple

# Characters that show nothing and are no control or format character: Hangul fillers, the combining grapheme joiner,
# Khmer's inherent vowels, Mongolian's variation selectors, the blank Braille pattern; and the variation selectors.
_INVISIBLE = frozenset('\u115f\u1160\u3164\uffa0\u034f\u17b4\u17b5\u180b\u180c\u180d\u180f\u2800')
# What `visible` leaves as it is: a text's lines and its tabs.
_LAID_OUT = '\n\t'


def hidden_character(character: str) -> bool:
    """A control, an invisible or a direction-changing character (and their kin: zero-width, tag, soft hyphen,
    variation selectors)."""
    return (unicodedata.category(character) in ('Cc', 'Cf', 'Zl', 'Zp') or character in _INVISIBLE
            or '\ufe00' <= character <= '\ufe0f' or '\U000e0100' <= character <= '\U000e01ef')


def _shown(text: str, kept: str) -> str:
    return text.translate({ord(character): f'⟨U+{ord(character):04X}⟩' for character in set(text)
                           if character not in kept and hidden_character(character)})


def visible(text: Any) -> str:
    """A text of lines with every hidden character but the newline and the tab shown as its code point; a carriage return
    before a newline is taken out with it."""
    return _shown(str(text if text is not None else '').replace('\r\n', '\n'), _LAID_OUT)


def visible_line(text: Any) -> str:
    """`visible` for what is one line (a name, a path): the newline, the carriage return and the tab shown too, so that
    one value cannot look like two."""
    return _shown(str(text if text is not None else ''), '')


def quoted(text: str, most: int) -> Tuple[str, bool]:
    """A text others wrote in quotes, on one line with nothing in it hidden, in at most `most` bytes, as a model is given one; and whether that is all of it."""
    piece = text[:most]
    while True:
        whole = len(piece) == len(text)
        said = visible_line(json.dumps(piece if whole else piece.rstrip() + '…', ensure_ascii=False))
        size = len(said.encode('utf-8', 'replace'))
        if size <= most or len(piece) <= 1:
            return said, whole
        piece = piece[:max(1, min(len(piece) - 1, len(piece) * most // size))]
