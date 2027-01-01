"""What a tool that writes Markdown tells its model of the Mermaid diagrams in it (step 20, WP-398): which cannot be drawn,
at which line, and how each is mended (`words`, and `of_one` for a diagram drawn under a name, WP-401); and of the one it would have drawn into a file, the same words (`drawn`,
`fault`; WP-399). Everything here is read by a model: English, and not translated. No widgets.

**Which are checked:** those of the new text that the text before did not have, source for source, faulty or not: at most
`MOST`, in `SECONDS` in all, on a thread of their own, so that a diagram that is stuck, or a run that is stopped, holds the
call up no longer than that. What was not checked is said.

**What a check gives** is `diagrams/draw`'s answer to `check`: `syntax`, `unsupported`, `limit` and `timeout` are the diagram's
own fault, and it is named, by its place among the text's diagrams and its first line. `failed` is not: it was not checked.
With `unavailable` no diagram is drawn on this computer: that is said once, where it matters to the person (`undrawn`), and
nothing is called faulty.

**A diagram a text shows by its name** (WP-401) is not drawn from it: of a name that is new in the text and that is of none where the text's names are looked for, the same
list says so (`named`): of a session's document among the session's diagrams and then its project's, of a project's plan among the project's alone (WP-468)."""
import logging
import threading
import time
from typing import Any, Callable, Iterable, List, Optional

from ..markdown_syntax import diagrams, named_blocks

log = logging.getLogger(__name__)

# How many diagrams one call checks, and how long it waits for them all: two that are stuck, at the renderer's ten seconds.
MOST = 20
SECONDS = 20.0
# How often the wait looks at whether the run was stopped.
LOOK_SECONDS = 0.1
# The most characters quoted of a diagram's first line and of Mermaid's message, and of the numbers of those not checked.
LINE_MOST, MESSAGE_MOST, NUMBERS_MOST = 60, 500, 10

FAULTY = 'These diagrams are faulty, and the person sees their source in place of a picture:'
NOT_NAMED = ('- No diagram is named "{0}": the person sees the name in place of a picture. Draw it with {1}, or '
             'write the name of one there is.')
FAULT = '- Diagram {0} of {1}, which begins "{2}": {3}'
AT_LINE = 'line {0} of the diagram: {1}'
# The same of a diagram that is a call's only one (`draw_diagram`, WP-401).
ONE_FAULTY = 'The diagram is faulty, and the person sees its source in place of a picture: {0}'
THIS_UNCHECKED = 'The diagram could not be checked.'
ONE_UNCHECKED = 'Diagram {0} could not be checked.'
UNCHECKED = 'Diagrams {0} could not be checked.'
UNDRAWN = 'Diagrams are not drawn on this computer: the person sees their source.'

_FAULTS = ('syntax', 'unsupported', 'limit', 'timeout')
_UNAVAILABLE = 'unavailable'


def _cut(text: str, most: int) -> str:
    text = ' '.join(text.split())
    return text if len(text) <= most else text[:most - 1].rstrip() + '…'


def _answers(sources: List[str], check: Callable[[str], dict], cancel: Any) -> dict:
    """What `check` gave for each source, as far as it came in time."""
    found: dict = {}
    over, done = threading.Event(), threading.Event()

    def work() -> None:
        try:
            for source in sources:
                if over.is_set():
                    return
                found[source] = check(source)
                if found[source].get('error', {}).get('reason') == _UNAVAILABLE:
                    return
        except Exception:
            log.warning('The diagrams of a text could not be checked', exc_info=True)
        finally:
            done.set()
    until = time.monotonic() + SECONDS
    threading.Thread(target=work, name='TureenDiagramCheck', daemon=True).start()
    while not done.wait(LOOK_SECONDS) and time.monotonic() < until:
        if cancel is not None and cancel.is_cancelled():
            break
    over.set()
    return dict(found)


def _numbers(places: List[int]) -> str:
    """Places as words: "4", "4 and 5", "4, 5 and 12 more"."""
    named = [str(place) for place in places]
    if len(named) > NUMBERS_MOST:
        named = [*named[:NUMBERS_MOST - 1], f'{len(named) - NUMBERS_MOST + 1} more']
    return ' and '.join(part for part in (', '.join(named[:-1]), named[-1]) if part)


def drawn(source: str, draw: Callable[[str], dict], cancel: Any = None) -> Optional[dict]:
    """What `draw` gives for one source, waited for no longer than `SECONDS`; None where it did not come."""
    return _answers([source], draw, cancel).get(source)


def fault(error: dict) -> str:
    """What is wrong with a diagram, on one line: its line, Mermaid's message, and Tureen's hint."""
    wrong = _cut(error['message'], MESSAGE_MOST)
    if error.get('line'):
        wrong = AT_LINE.format(error['line'], wrong)
    return f'{wrong} {error["hint"]}' if error.get('hint') else wrong


def of_one(source: str, check: Callable[[str], dict], mend: str, cancel: Any = None) -> str:
    """What is said of one diagram that is not among others, as `words` says it of many; '' for one that can be drawn."""
    answer = _answers([source], check, cancel).get(source)
    error = answer.get('error') if answer is not None else {'reason': ''}
    if error is None:
        return ''
    if error['reason'] == _UNAVAILABLE:
        return UNDRAWN
    return f'{ONE_FAULTY.format(fault(error))}\n{mend}' if error['reason'] in _FAULTS else THIS_UNCHECKED


def words(text: str, before: str, check: Callable[[str], dict], mend: str, cancel: Any = None,
          undrawn: str = UNDRAWN, named: Optional[Callable[[], Iterable[str]]] = None, draws: str = 'draw_diagram') -> str:
    """What is said of the diagrams in `text` that are not in `before`; '' where there is nothing to say. `check(source)`
    gives a diagram's answer, `mend` is the sentence that says how the faulty ones are mended, and `undrawn` what is said
    where no diagram is drawn on this computer. `named()` gives the names of the diagrams there are, for a text that may show
    one by its name, and `draws` is the tool that draws one under a name."""
    unnamed: List[str] = []
    if named is not None:
        before_named = {block.source for block in named_blocks(before)}
        names = [name for name in dict.fromkeys(block.source for block in named_blocks(text)) if name not in before_named]
        known_names = set(named()) if names else set()
        unnamed = [NOT_NAMED.format(_cut(name, LINE_MOST), draws) for name in names if name not in known_names][:MOST]
    listed, known = diagrams(text), set(diagrams(before))
    new = [(place, source) for place, source in enumerate(listed, 1) if source not in known]
    if not new:
        return '\n'.join([FAULTY, *unnamed, mend]) if unnamed else ''
    answers = _answers(list(dict.fromkeys(source for _place, source in new))[:MOST], check, cancel)
    found = {source: answer.get('error') for source, answer in answers.items()}
    if any(said is not None and said['reason'] == _UNAVAILABLE for said in found.values()):
        return '\n\n'.join(part for part in ('\n'.join([FAULTY, *unnamed, mend]) if unnamed else '', undrawn) if part)
    faults, unchecked = [], []
    for place, source in new:
        said: Optional[dict] = found.get(source)
        if source not in found or said is not None and said['reason'] not in _FAULTS:
            unchecked.append(place)
        elif said is not None:
            begins = next((line for line in source.split('\n') if line.strip()), '')
            faults.append(FAULT.format(place, len(listed), _cut(begins, LINE_MOST), fault(said)))
    faults += unnamed
    parts = ['\n'.join([FAULTY, *faults, mend])] if faults else []
    if unchecked:
        parts.append((ONE_UNCHECKED if len(unchecked) == 1 else UNCHECKED).format(_numbers(unchecked)))
    return '\n\n'.join(parts)


__all__ = ['AT_LINE', 'FAULT', 'FAULTY', 'MOST', 'NOT_NAMED', 'ONE_FAULTY', 'ONE_UNCHECKED', 'SECONDS', 'THIS_UNCHECKED', 'UNCHECKED', 'UNDRAWN', 'drawn',
           'fault', 'of_one', 'words']
