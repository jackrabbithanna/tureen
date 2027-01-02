"""A person's comments on a plan document (step 14, WP-333; step 25, WP-471b), without widgets: what one is, whether a version's
drawn words still hold what it quotes, and the one message they are sent as. The plan's window (`widgets.plan_window`)
draws them. Those on a session's own plan its draft keeps (`widgets.plan_comment_list.PlanComments`), those on a project's are
kept with the plan (`project_comment_store`).

**A comment** is `{quote, heading, version, text}`: the words of the document it is on, as they were drawn and selected,
cut to `LONGEST` characters ('' for one on the whole plan); the heading they stand under ('' for none); the version it was
written on; and the person's words. One on a diagram (WP-398) quotes the diagram's source and has `diagram`, true; on
one the document shows by its name (WP-401) it quotes the name, and has `named`, true, too, so that it holds however the diagram is
drawn again. No position is kept: the words are looked for (`find`), spaces and line breaks alike.

**The message** (`message`) is the person's and is read by the model: its frame is English and is not translated, the
person's words stand in it as they were written. Of a project's plan it says which plan (`project_message`), which an agent may
be at work on in another session than the plan is from, and the plan's name and what is quoted of it are data, in quotes that
nothing in them ends (`hidden_text.quoted`). Where a new agent's first message was made of them, and the person changed it before it
was sent, `standing` says which of them it still has."""
import re
from typing import Any, Callable, List, Optional, Sequence, Tuple

from .hidden_text import quoted

LONGEST = 600
ELLIPSIS = '…'
# What stands after a comment's words in the message: the next one, what ends the message, or nothing.
_AFTER = r'(?=\s*\Z|\n\n\d+\. On |\n\n{answer})'
_WRITTEN_ON = r'written on version \d+ and not in version \d+'
REVISE = 'Revise the plan document with write_plan to answer these comments.'
# What ends those on a project's plan: true of every agent at work on it, one that reviews and may change nothing among them.
ANSWER = 'If you can change the plan, answer these in its document with write_project_plan, else answer here.'
# The most bytes a name, and what a comment quotes, take in that message: more than `LONGEST` characters have.
NAME_BYTES, QUOTE_BYTES = 420, 4 * LONGEST + 400


def cut(text: str) -> str:
    return text if len(text) <= LONGEST else text[:LONGEST - len(ELLIPSIS)].rstrip() + ELLIPSIS


def comment(quote: str, heading: str, version: int, text: str, diagram: bool = False, named: bool = False) -> dict:
    """A comment as it is kept, its quote cut; `diagram`: the quote is a diagram's source, and `named`: its name."""
    return {'quote': cut(quote.strip()), 'heading': folded(heading), 'version': version, 'text': text.strip(),
            **({'diagram': True} if diagram else {}), **({'named': True} if diagram and named else {})}


def named_text(name: str) -> str:
    """How a document names a diagram: what a comment on one is looked for by, in place of its quote."""
    return f'```diagram\n{name}\n```'


def sought(each: dict) -> str:
    """The words a drawn text is searched for of a comment."""
    return named_text(each['quote']) if each.get('named') else each['quote']


def kept(value: Any) -> List[dict]:
    """The comments a draft holds, those that are comments."""
    return [{**{key: each[key] for key in ('quote', 'heading', 'version', 'text')},
             **({key: True for key in ('diagram', 'named') if each.get(key) is True})}
            for each in (value if isinstance(value, list) else ())
            if isinstance(each, dict) and all(isinstance(each.get(key), str) for key in ('quote', 'heading', 'text'))
            and type(each.get('version')) is int]


def folded(text: str) -> str:
    """A text on one line, its spaces and line breaks each one space."""
    return ' '.join(text.split())


def find(quote: str, drawn: str, start: int = 0) -> Optional[int]:
    """Where, from `start`, a drawn text holds the words quoted, however they are spaced; None where it does not. A quote
    that was cut is looked for without its ellipsis."""
    tries = [quote.split()]
    if quote.endswith(ELLIPSIS):
        tries.append(quote[:-len(ELLIPSIS)].split())
    for words in tries:
        found = re.compile(r'\s+'.join(re.escape(word) for word in words)).search(drawn, start) if words else None
        if found is not None:
            return found.start()
    return None


def missing(each: dict, version: int, drawn: str) -> bool:
    """Whether a comment quotes words that `version`, whose drawn text is `drawn`, no longer has. One written on that very
    version has them."""
    return bool(each['quote']) and each['version'] != version and find(sought(each), drawn) is None


def _on(each: dict, marked: Callable[[str], str]) -> str:
    """What a comment is on, as the message says it."""
    on = marked(folded(each['quote'])) if each['quote'] else 'the whole plan'
    return f'the diagram {"named " if each.get("named") else ""}{on}' if each.get('diagram') else on


def _under(each: dict, marked: Callable[[str], str]) -> str:
    return f'under {marked(each["heading"])}' if each['heading'] and each['quote'] else ''


def _quoted(text: str) -> str:
    return quoted(text, QUOTE_BYTES)[0]


def _listed(comments: List[dict], version: int, drawn: str, marked: Callable[[str], str]) -> List[str]:
    """Each comment with what it is on; `marked` puts a text of the document in quotes."""
    parts = []
    for number, each in enumerate(comments, 1):
        where = [_under(each, marked)] if _under(each, marked) else []
        if missing(each, version, drawn):
            where.append(f'written on version {each["version"]} and not in version {version}')
        parts.append(f'{number}. On {_on(each, marked)}{" (" + ", ".join(where) + ")" if where else ""}:\n{each["text"]}')
    return parts


def message(comments: List[dict], version: int, drawn: str, writes: bool = True) -> str:
    """The comments on a session's own plan as the person's one message on `version` of the document, whose drawn text is
    `drawn`; `writes`: the run may call `write_plan`, so it is asked to revise the document."""
    return '\n\n'.join([f'Comments on the plan document, version {version}:', *_listed(comments, version, drawn, lambda text: f'"{text}"'),
                        *([REVISE] if writes else [])])


def project_message(comments: List[dict], version: int, drawn: str, number: int, name: str) -> str:
    """The same of those on the plan of a project of this `number` and `name`, for whichever agent at work on it they are sent to."""
    return '\n\n'.join([f'Comments on version {version} of the document of plan {number}, {quoted(name, NAME_BYTES)[0]}:',
                        *_listed(comments, version, drawn, _quoted), ANSWER])


def standing(comments: Sequence[dict], text: str) -> List[dict]:
    """Those of these comments on a project's plan that stand in `text`, a message `project_message` wrote and the person may have changed since: what each is on and its words together, as they were written there.
    Each place of it counts for one comment, and the longer words are looked for first, so that a comment is not taken for the beginning of another's. Where the message was changed within or right
    after one, that one is not among them."""
    taken: List[Tuple[int, int]] = []
    found = []
    for each in sorted(comments, key=lambda each: -len(each['text'])):
        under = re.escape(_under(each, _quoted))
        where = rf' \({under}(?:, {_WRITTEN_ON})?\)' if under else rf'(?: \({_WRITTEN_ON}\))?'
        place = re.compile(rf'^\d+\. On {re.escape(_on(each, _quoted))}{where}:\n{re.escape(each["text"])}{_AFTER.format(answer=re.escape(ANSWER))}', re.MULTILINE)
        at = next((match.span() for match in place.finditer(text) if all(match.end() <= start or end <= match.start() for start, end in taken)), None)
        if at is not None:
            taken.append(at)
            found.append(each)
    return found


__all__ = ['ANSWER', 'LONGEST', 'REVISE', 'comment', 'cut', 'find', 'folded', 'kept', 'message', 'missing', 'named_text', 'project_message', 'sought', 'standing']
