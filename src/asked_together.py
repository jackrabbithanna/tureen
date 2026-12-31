"""Several calls of one outside tool, asked about in one reply, that are answered as one question (WP-461, step 24): which
belong together, and the words the window's card and the terminal say of them alike. Pure but for the translations.

The engine asks about each call by itself, and takes one answer for each in one message. A **group** is the approvals of one
stretch that have the same `key`: the same asking agent, the same reply (`round`), the same server and tool, and the same
answers offered, among them one that lasts longer than the call. A question that offers only once or no is asked alone,
whatever makes it so. All a key goes by is in the question's own facts, so a group is the same after a restart; a question
from before the facts had `round` is asked alone.

`entries(ids, refused, option)` is what answers a group: an option for each of its questions. An answer that lasts is given
to the first call that runs (or, for one that refuses, the first call) and the others are allowed (or refused) once: so one
rule is written, not one for each call, and what is refused by itself is refused once."""
from gettext import gettext as _, ngettext
from typing import Any, Callable, Iterable, Optional

from .engine.events import APPROVAL

ALLOW_ONCE, REJECT_ONCE = 'allow_once', 'reject_once'
ONCE = frozenset((ALLOW_ONCE, REJECT_ONCE))
SITE = 'site'


def key(reason: Any, facts: Any, options: Any) -> Optional[tuple]:
    """What the questions of one group share; None for a question that is asked alone. `facts` are Tureen's of the
    question, `options` the answers it offers."""
    if not isinstance(facts, dict) or facts.get('asker') != 'executor' or facts.get('boxes') or reason != APPROVAL:
        return None
    server, tool, reply = facts.get('serverId'), facts.get('serverTool'), facts.get('round')
    if not server or not tool or not reply or facts.get('alwaysAsk'):
        return None
    offered = tuple(option.get('optionId') for option in options or () if isinstance(option, dict))
    if not ONCE <= set(offered) or set(offered) == ONCE:
        return None
    agent = facts.get('agent')
    return (agent.get('id') if isinstance(agent, dict) else None, reply, server, tool, offered)


def groups(items: Iterable, key_of: Callable[[Any], Optional[tuple]]) -> list:
    """`items`, questions of one stretch in order, as lists of those answered together, each at its first one's place."""
    made: list = []
    by_key: dict = {}
    for item in items:
        found = key_of(item)
        if found is not None and found in by_key:
            by_key[found].append(item)
            continue
        made.append([item])
        if found is not None:
            by_key[found] = made[-1]
    return made


def entries(ids: Iterable, refused: Iterable, option: str) -> dict:
    """The option each question of a group is answered with (by its id, in order) where the person chose `option` for the
    group and refused the calls `refused` alone (see the module)."""
    ids, refused = list(ids), set(refused)
    if option.startswith('reject'):
        first, others = option, REJECT_ONCE
        refused = set()
    else:
        first, others = option, ALLOW_ONCE
    made: dict = {}
    given = False
    for each in ids:
        if each in refused:
            made[each] = REJECT_ONCE
        else:
            made[each] = others if given else first
            given = True
    return made


def option_words(option: str, name: str, count: int) -> str:
    """An answer of a group's as its button says it, where `count` of its calls are not refused by themselves; `name`, the
    answer's own name."""
    if option == ALLOW_ONCE:
        return ngettext('Allow {0} Call', 'Allow These {0}', count).format(count)
    return _('No to All') if option == REJECT_ONCE else name


def in_marks(text: str) -> str:
    """A text in the quotation marks of the person's language, which it cannot close: each of those marks in it is shown by its
    code point, as a hidden character is."""
    # Translators: a text a call is for, in quotation marks.
    form = _('“{0}”')
    marks = {character for part in form.split('{0}') for character in part if not character.isspace()}
    return form.format(text.translate({ord(mark): f'⟨U+{ord(mark):04X}⟩' for mark in marks}))


def subject_words(facts: Any) -> Optional[str]:
    """What a call is for, as a line of its own: a site as it is, a text in quotation marks; None where nothing is named."""
    found = facts.get('subject') if isinstance(facts, dict) else None
    if not isinstance(found, dict) or not isinstance(found.get('words'), str) or not found['words']:
        return None
    return found['words'] if found.get('kind') == SITE else in_marks(found['words'])


def question_words(tool: str, server: str, facts: Any) -> str:
    """The question of one call of an outside server's tool, with what it is for where its facts name it."""
    words = subject_words(facts)
    if words is None:
        return _('Allow {0} of the outside server {1} to run? This tool comes from outside Tureen.').format(tool, server)
    return _('Allow {0} of the outside server {1} for {2}? This tool comes from outside Tureen.').format(tool, server, words)


def call_words(facts: Any) -> str:
    """The line of one call in a group: what it is for, or that its arguments say it."""
    return subject_words(facts) or _('See its arguments')


def group_words(count: int, tool: str, server: str, agent: Optional[str] = None) -> str:
    """The question of a group of `count` calls; `agent`, the sub-agent that asks."""
    words = ngettext('Allow {0} call of {1} of the outside server {2}? This tool comes from outside Tureen.',
                     'Allow {0} calls of {1} of the outside server {2}? This tool comes from outside Tureen.',
                     count).format(count, tool, server)
    return words if agent is None else _('Sub-agent {0}: {1}').format(agent, words)
