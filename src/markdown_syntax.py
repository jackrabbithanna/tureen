"""How the Markdown of a reply is read, by what draws it (`markdown_view`, `math_render`) and by what finds the places a
citation's mark may stand in it (`citations`): fences, tables and equations. Headless; it loads nothing of Tureen's."""
import re
from typing import List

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
