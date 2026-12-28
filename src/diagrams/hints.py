"""Tureen's own hint beside Mermaid's error (`hint`), in the two cases where Mermaid's words do not name the cause, as
measured in WP-394: a semicolon in a sequence diagram, and one of Mermaid's words used as an id.

The words were found by trial with Mermaid 13.0.0: each was put in the place of an id that draws, and those that made
the diagram faulty on that very line are listed, by the type of diagram and the place. In flowcharts, AgentFlow and class
diagrams only the small letters are the keyword; in the others any are. A hint is English and not translated: a model
reads it."""
import re
from typing import NamedTuple, Optional

SEMICOLON = ('In a sequence diagram a semicolon ends the statement: what follows it on line {line} is read as a new one. '
             'Write a comma in its place, or #59; for a semicolon that is shown.')
KEYWORD = ('`{word}` is a keyword of Mermaid\'s in this type of diagram and cannot be an id. Use another id, such as '
           '`{word}_1`, and give the name as its label.')


class Place(NamedTuple):
    """Where an id stands in a line, WORD in its pattern, and the words that cannot stand there."""
    pattern: str
    words: str


_LINK = r'(?:-->|---+|--[ox]|==>|===+|==[ox]|-\.+->?|~~~+|&)\s*(?:\|[^|]*\|\s*)?'
_FLOW_FIRST = r'(?:^|;|&)\s*WORD\s*(?:[\[({>@&]|<?--|<?==|<?-\.|~~~)'
_FLOW_TARGET = _LINK + r'WORD(?!\w|-\w)'
_ARROW = r'(?:<<)?--?(?:>>?|x|\))'
_SEQUENCE = ('activate actor alt and autonumber box break create critical deactivate destroy else end loop note opt over '
             'par participant rect')
_RELATION = r'(?:<\|?|\*|o)?(?:--|\.\.)(?:\|?>|\*|o)?'
_CLASS = 'call callback class classDef click cssClass href link namespace note style'
_ENTITY = 'class classDef end many one style subgraph to'
_FLOW = (Place(_FLOW_FIRST, 'class classDef end flowchart graph linkStyle style subgraph'),
         Place(_FLOW_TARGET, 'call class classDef click end flowchart graph href linkStyle style subgraph'))
# By Mermaid's name of the type; and those whose keywords are read in small letters alone.
PLACES = {
    'flowchart-v2': _FLOW,
    'agentflow': (Place(_FLOW_FIRST, 'class classDef connector end flow global linkStyle style'),
                  Place(_FLOW_TARGET, 'call class classDef click connector end flow global href linkStyle style')),
    'sequence': (Place(r'^\s*WORD\s*' + _ARROW, _SEQUENCE), Place(_ARROW + r'\s*[+-]?\s*WORD\s*$', _SEQUENCE + ' title')),
    'classDiagram': (Place(r'^\s*WORD\s*(?:"[^"]*"\s*)?' + _RELATION, _CLASS),
                     Place(_RELATION + r'\s*(?:"[^"]*"\s*)?WORD\s*$', _CLASS),
                     Place(r'^\s*class\s+WORD\b', 'callback click cssClass href link note')),
    'stateDiagram': (Place(r'^\s*WORD\s*-->', 'class classDef click default href note style'),
                     Place(r'-->\s*WORD\s*$', 'class classDef click default href note state style')),
    'er': (Place(r'^\s*WORD\s*[\[{|}]', _ENTITY), Place(r'(?:--|\.\.)\s*[|o][|{]\s*WORD\s*$', _ENTITY)),
}
SMALL_LETTERS = ('flowchart-v2', 'agentflow', 'classDiagram')
# What a line shows and does not name: in quotes or inside a shape, for every type; after the colon, for these.
_SHOWN = re.compile(r'"[^"]*"|\[[^\[\]]*\]|\([^()]*\)|\{[^{}]*\}')
_AFTER_COLON = ('sequence', 'classDiagram', 'stateDiagram', 'er')


def _named(kind: str, text: str) -> str:
    """The line with what it only shows blanked, every column where it was."""
    text = _SHOWN.sub(lambda found: found[0][0] + ' ' * (len(found[0]) - 2) + found[0][-1], text)
    return text.split(':', 1)[0] if kind in _AFTER_COLON else text


def hint(kind: Optional[str], source: str, line: Optional[int], column: Optional[int]) -> Optional[str]:
    """The hint for a fault at `line` and `column` (from 1) of a source of type `kind`, or None where neither case is it:
    the cause stands on that line, no further than where Mermaid stopped."""
    lines = source.split('\n')
    if kind is None or line is None or column is None or not 1 <= line <= len(lines):
        return None
    text = lines[line - 1].rstrip('\r')
    if kind == 'sequence':
        ends = re.sub(r'#\w+;', lambda found: '#' * len(found[0]), text).find(';')  # an entity's own is no end
        if 0 <= ends < column - 1 and text[ends + 1:].strip():
            return SEMICOLON.format(line=line)
    named = _named(kind, text)
    for place in PLACES.get(kind, ()):
        words = '(?P<word>' + '|'.join(place.words.split()) + ')'
        flags = 0 if kind in SMALL_LETTERS else re.IGNORECASE
        for found in re.finditer(place.pattern.replace('WORD', words), named, flags):
            if found.start('word') < column:
                return KEYWORD.format(word=found['word'])
    return None
