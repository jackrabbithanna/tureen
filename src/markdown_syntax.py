"""How the Markdown of a reply is read, by what draws it (`markdown_view`, `math_render`) and by what finds the places a
citation's mark may stand in it (`citations`): fences, the diagrams in them, tables and equations. Headless; it loads nothing of Tureen's."""
import re
from typing import Callable, List, Mapping, NamedTuple, Optional

TABLE_DELIMITER = re.compile(r'^ {0,3}\|?(\s*:?-+:?\s*\|)+(\s*:?-+:?\s*)?$')
FENCE = re.compile(r'^\s*(`{3,}|~{3,})')
FENCE_OPEN = re.compile(r'^(\s*)(`{3,}|~{3,})(.*)$')
FENCE_CLOSE = re.compile(r'^(\s*)(`{3,}|~{3,})\s*$')
DISPLAY_MATH = re.compile(
    r'\\\[(.+?)\\\]|\$\$(.+?)\$\$'
    r'|^[ \t]*(\\begin\{([A-Za-z]+\*?)\}.+?\\end\{\4\})[ \t]*$',  # An environment with no delimiters around it
    re.S | re.M)
# Signs that a line with no delimiters at all is an equation.
BARE_COMMAND = re.compile(r'\\(?:d?frac|int|sum|prod|sqrt|lim|partial|nabla)(?![A-Za-z])')
NOT_BARE = re.compile(r'[`$|&]|\\[()\[\]]|\\(?:begin|end)(?![A-Za-z])|^\s*(?:[-*+>#]|\d+[.)])\s')
WORDS_IN_TEX = re.compile(r'\\(?:text|textrm|textbf|mathrm|mathbf|operatorname)\s*\{[^{}]*\}|\\[A-Za-z]+')
INLINE_MATH = re.compile(
    r'(?P<code>(`+).+?\2)'  # Code spans are left alone.
    r'|\\\((?P<paren>(?:[^\n]|\n(?!\s*\n))+?)\\\)'
    r'|(?<![\\$\w=/&?#])\$(?P<dollar>[^\s$](?:[^$\n]*?[^\s$\\])?)\$(?![\w$])'
    r'|(?P<open>\\\[.*\Z)',  # A display equation that is still streaming in.
    re.S)


def is_diagram(language: str) -> bool:
    """Whether a fenced block of the language `language`, the words after its fence, is a Mermaid diagram."""
    return language.lower().split()[:1] == ['mermaid']


def named_diagram(language: str, content: str) -> Optional[str]:
    """The name in a fenced block that stands for one of a session's named diagrams (step 20, WP-401): its language is `diagram`
    and its one line is the name; None for any other block."""
    lines = [line.strip() for line in content.split('\n') if line.strip()]
    return lines[0] if language.lower().split()[:1] == ['diagram'] and len(lines) == 1 else None


class DiagramText(NamedTuple):
    """A Mermaid diagram of a text: its source (or of one a block names, the name), the lines it takes with its fences (from 0, `end` the first after it), and
    how far its fence stands in."""
    source: str
    start: int
    end: int
    lead: str


def diagram_blocks(text: str) -> List[DiagramText]:
    """A text's Mermaid diagrams, in order, as `markdown_view` reads them; one whose fence is not closed goes on to the
    end."""
    return _fenced(text, lambda language, content: content if is_diagram(language) else None)


def named_blocks(text: str) -> List[DiagramText]:
    """The blocks of a text that stand for a named diagram (`named_diagram`), in order, each with the name as its source."""
    return _fenced(text, named_diagram)


def named_anew(text: str, names: Mapping[str, str]) -> str:
    """The text with another name in each block that stands for a named diagram of `names`, which gives the new one by the old, and every other
    character as it was."""
    lines = text.split('\n')
    for block in named_blocks(text):
        if block.source in names:
            at = next(number for number in range(block.start + 1, block.end) if lines[number].strip() == block.source)
            lines[at] = lines[at].replace(block.source, names[block.source])
    return '\n'.join(lines)


def _fenced(text: str, read: Callable[[str, str], Optional[str]]) -> List[DiagramText]:
    """The fenced blocks of which `read(language, content)` gives something."""
    found: List[DiagramText] = []
    language = ''
    fence = lead = ''  # what opened the block a line is in
    start = 0
    source: List[str] = []  # its lines

    def ended(end: int) -> None:
        given = read(language, '\n'.join(source))
        if given is not None:
            found.append(DiagramText(given, start, end, lead))
    lines = text.split('\n')
    for number, line in enumerate(lines):
        if fence:
            close = FENCE_CLOSE.match(line)
            if close is not None and close[2][0] == fence[0] and len(close[2]) >= len(fence):
                ended(number + 1)
                fence = ''
            else:
                source.append(line)
            continue
        opening = FENCE_OPEN.match(line)
        if opening is not None:
            lead, fence, language, source = opening[1], opening[2], opening[3], []
            start = number
    if fence:
        ended(len(lines))
    return found


def diagrams(text: str) -> List[str]:
    """The sources of a text's Mermaid diagrams, in order (`diagram_blocks`)."""
    return [block.source for block in diagram_blocks(text)]


def diagram_type(source: str) -> Optional[str]:
    """The word that names a Mermaid diagram's type, in small letters, past its front matter, directives and comments; None
    for a source with none. The two names of a flowchart are one, and so are a type's versions."""
    lines = [line.strip() for line in source.split('\n')]
    first = next((index for index, line in enumerate(lines) if line), len(lines))
    if lines[first:first + 1] == ['---'] and '---' in lines[first + 1:]:
        lines = lines[lines.index('---', first + 1) + 1:]
    words = next((line.split() for line in lines if line and not line.startswith('%%')), None)
    if words is None:
        return None
    name = re.sub(r'-v\d+$', '', words[0].lower())
    return 'flowchart' if name == 'graph' else name


def is_bare_equation(line: str) -> bool:
    """True for a line that is only TeX, such as a reply that is just an integral."""
    if not BARE_COMMAND.search(line) or NOT_BARE.search(line) or not re.search(r'[=^_{]', line):
        return False
    return not re.search(r'[A-Za-z]{4,}', WORDS_IN_TEX.sub(' ', line))


def is_money(tex: str) -> bool:
    """Whether what stands between two dollar signs is no equation: "$5 and $10" is money, "$5x^2$" is math."""
    return tex[0].isdigit() and not re.search(r'[\\^_{}=]', tex)


def table_start(lines: List[str], index: int) -> bool:
    """True when a top-level pipe table starts at lines[index]."""
    if index + 1 >= len(lines):
        return False
    header = lines[index]
    return ('|' in header and bool(header.strip()) and not re.match(r'^(\t| {4})', header)
            and not FENCE.match(header) and bool(TABLE_DELIMITER.match(lines[index + 1].rstrip())))
