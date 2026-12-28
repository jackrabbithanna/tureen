"""A person's comments on a session's plan document (step 14, WP-333), without widgets: what one is, whether a version's
drawn words still hold what it quotes, and the one message they are sent as. The plan's window (`widgets.plan_window`)
draws them and the session's draft keeps them (`widgets.plan_comment_list.PlanComments`).

**A comment** is `{quote, heading, version, text}`: the words of the document it is on, as they were drawn and selected,
cut to `LONGEST` characters ('' for one on the whole plan); the heading they stand under ('' for none); the version it was
written on; and the person's words. One on a diagram (WP-398) quotes the diagram's source and has `diagram`, true; on
one the document shows by its name (WP-401) it quotes the name, and has `named`, true, too, so that it holds however the diagram is
drawn again. No position is kept: the words are looked for (`find`), spaces and line breaks alike.

**The message** (`message`) is the person's and is read by the model: its frame is English and is not translated, the
person's words stand in it as they were written."""
import re
from typing import Any, List, Optional

LONGEST = 600
ELLIPSIS = '…'
REVISE = 'Revise the plan document with write_plan to answer these comments.'


def comment(quote: str, heading: str, version: int, text: str, diagram: bool = False, named: bool = False) -> dict:
    """A comment as it is kept, its quote cut; `diagram`: the quote is a diagram's source, and `named`: its name."""
    quote = quote.strip()
    if len(quote) > LONGEST:
        quote = quote[:LONGEST - len(ELLIPSIS)].rstrip() + ELLIPSIS
    return {'quote': quote, 'heading': folded(heading), 'version': version, 'text': text.strip(),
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


def message(comments: List[dict], version: int, drawn: str, writes: bool = True) -> str:
    """The comments as the person's one message on `version` of the document, whose drawn text is `drawn`; `writes`: the
    run may call `write_plan`, so it is asked to revise the document."""
    parts = [f'Comments on the plan document, version {version}:']
    for number, each in enumerate(comments, 1):
        where = [f'under "{each["heading"]}"'] if each['heading'] and each['quote'] else []
        if missing(each, version, drawn):
            where.append(f'written on version {each["version"]} and not in version {version}')
        on = f'"{folded(each["quote"])}"' if each['quote'] else 'the whole plan'
        if each.get('diagram'):
            on = f'the diagram {"named " if each.get("named") else ""}{on}'
        parts.append(f'{number}. On {on}{" (" + ", ".join(where) + ")" if where else ""}:\n{each["text"]}')
    if writes:
        parts.append(REVISE)
    return '\n\n'.join(parts)


__all__ = ['LONGEST', 'REVISE', 'comment', 'find', 'folded', 'kept', 'message', 'missing', 'named_text', 'sought']
