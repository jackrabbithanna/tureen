"""The block form of edits (step 7, WP-181, C8): search/replace blocks in a model's text, for a model whose edit format
is `block` (`model_settings.edit_format`, chosen per model by the user; `tool`, the `edit` tool, by default). Pure and
headless: the parser, the words of the prompt's edit part and of a block's result, and the count of failed edits after
which Tureen suggests the other form.

**The syntax** is the one D1 measured best with its fuller instructions (v2): the file's path on a line of its own,
then `<<<<<<< SEARCH`, the lines copied from the file, `=======`, the same lines changed, `>>>>>>> REPLACE`. The
prompt's words (`prompt`) are D1's v2 rules, with the run's working folder in the example where D1 had the file's own
path.

**What the parser forgives**, where D1 saw models slip or wrap: a fence line (```` ``` ````, ```` ```lang ````, `~~~`)
between the path and `<<<<<<< SEARCH`; backticks, asterisks and a colon around the path; spaces and tabs after a
marker, and one space or none between the marker's signs and its word; CRLF line ends. **What it does not:** an
indented marker or one of another length than seven signs; a blank line between the path and the block; a block with
no path line (a path is never guessed, nor carried over from the block before); a path that begins with `-` or holds
a control character; a missing marker; more than one `=======` in a block, since where its SEARCH part ends could not
then be told; an empty SEARCH part (a new file is `write`'s, as D1 kept it). Each of those is a block that fails, in
words that say what was wrong and show the expected form, and changes nothing.

**A block is an edit** (`call`): the `edit` tool's call with the block's path, `old_text` its SEARCH lines and
`new_text` its REPLACE lines, each line ended; the executor runs it as the tool form's, its exact rung matching whole
lines (D1 matched blocks by whole lines, and the edit tool's text anywhere in a line)."""
from dataclasses import dataclass
from gettext import gettext as _
import re
from typing import Any, Iterable, Optional

from ..engine import events as ev
from ..settings_descriptors import Descriptor
from ..tools.policy import EDIT_NO_MATCH, EDIT_TOOL
from . import owner as owners

# The per-model setting (`settings_store.model_setting`) and its two values.
KEY = 'edit_format'
TOOL, BLOCK = 'tool', 'block'
FORMS = (TOOL, BLOCK)
# The model setting as the window's row shows it (`widgets.setting_rows`): a choice of the two forms.
FORMAT = Descriptor(KEY, 'choice', default=TOOL, choices=FORMS, label=lambda: _('Edit Format'),
                    help=lambda: _('How this model states a change to a file in a New Agent run: by calling the edit '
                                   'tool, or by writing search/replace blocks in its reply. Some small models do better '
                                   'with blocks.'),
                    choice_labels=lambda: (_('Edit tool'), _('Search/replace blocks')),
                    # A model's own setting, which the settings file does not carry; were it carried, it would wait.
                    imports='confirm')
# After this many edits in a run that did not match in the form the run uses, Tureen suggests the other form, once.
SUGGEST_AFTER = 3

SEARCH, DIVIDER, REPLACE = '<<<<<<< SEARCH', '=======', '>>>>>>> REPLACE'
_START = re.compile(r'<{7} ?SEARCH[ \t]*')
_DIVIDE = re.compile(r'={7}[ \t]*')
_END = re.compile(r'>{7} ?REPLACE[ \t]*')
_FENCE = re.compile(r'[ \t]*(```|~~~)[^`~]*')
_CONTROL = re.compile(r'[\x00-\x1f\x7f]')

# Why a block is no edit.
NO_PATH, OPTION, BAD_PATH = 'no_path', 'option', 'bad_path'
NO_DIVIDER, NO_END, NO_START, DIVIDERS, EMPTY = 'no_divider', 'no_end', 'no_start', 'dividers', 'empty'
FAULTS = {
    NO_PATH: 'it has no path: the line just before <<<<<<< SEARCH (or before the fence that opens the block) must be '
             'the path of the file to change, written in full',
    OPTION: 'its path {path} begins with "-", which is no path of a file',
    BAD_PATH: 'its path line holds characters that no file name has',
    NO_DIVIDER: 'it has no ======= line between its SEARCH part and its REPLACE part',
    NO_END: 'it has no >>>>>>> REPLACE line at its end',
    NO_START: 'it has a >>>>>>> REPLACE line with no <<<<<<< SEARCH line before it',
    DIVIDERS: 'it has more than one ======= line, so where its SEARCH part ends cannot be told: choose SEARCH lines '
              'that hold no line of =======, or replace the file whole with write',
    EMPTY: 'its SEARCH part is empty: copy the lines to change from the file. To create a file, or to replace one '
           'whole, use write',
}
EXPECTED = ("A block is exactly: the file's path on a line of its own, then\n" + SEARCH +
            '\nlines copied exactly from the file\n' + DIVIDER + '\nthe same lines with your change made\n' + REPLACE)
# What a model reads before the results of its reply's blocks, and with each one that was applied (D1's v2 words).
RESULTS = ("The search/replace blocks of your last reply were applied in order. In their results, old_text is a "
           "block's SEARCH part and new_text its REPLACE part.")
APPLIED = 'Applied. The file now has your change; do not make it again.'


@dataclass(frozen=True)
class Block:
    """One block of a reply, numbered from 1 in the reply's order: its path, its SEARCH and REPLACE parts as the
    edit's `old_text` and `new_text`, or why it is no edit (`fault`, one of `FAULTS`; the path may then be None)."""
    number: int
    path: Optional[str]
    search: str = ''
    replace: str = ''
    fault: Optional[str] = None

    def arguments(self) -> dict:
        """The `edit` call's arguments: those the block holds, all three when it is an edit."""
        if self.fault is not None:
            return {'path': self.path} if self.path else {}
        return {'path': self.path, 'old_text': self.search, 'new_text': self.replace}

    def call(self) -> dict:
        """The block as a call of `edit` in the wire shape, with no id: Tureen makes it, not the model."""
        return {'function': {'name': EDIT_TOOL, 'arguments': self.arguments()}}

    def words(self) -> Optional[str]:
        """What the model reads of a block that is no edit; None for an edit."""
        if self.fault is None:
            return None
        why = FAULTS[self.fault].format(path=self.path)
        return f'This block was not applied: {why}. Nothing was changed by it.\n{EXPECTED}'


def _lines(text: str) -> list:
    return [line[:-1] if line.endswith('\r') else line for line in text.split('\n')]


def _marker(line: str) -> bool:
    return bool(_START.fullmatch(line) or _DIVIDE.fullmatch(line) or _END.fullmatch(line))


def _path(lines: list, start: int) -> tuple:
    """(the path, or None; a fault, or None) of the block whose SEARCH marker is line `start`: the line before it, or
    before the fence line that opens it, with backticks, asterisks and a colon around it taken off."""
    at = start - 1
    if at >= 0 and _FENCE.fullmatch(lines[at]):
        at -= 1
    if at < 0 or _marker(lines[at]) or _FENCE.fullmatch(lines[at]):
        return None, NO_PATH
    path = lines[at].strip().strip('`*').strip().rstrip(':').strip().strip('`*').strip()
    if not path:
        return None, NO_PATH
    if _CONTROL.search(path):
        return None, BAD_PATH
    if path.startswith('-'):
        return path, OPTION
    return path, None


def _ended(lines: list) -> str:
    return ''.join(line + '\n' for line in lines)


def parse(text: Any) -> list:
    """The blocks of a model's text, in order (`Block`): each `<<<<<<< SEARCH` opens one, and so does a stray
    `>>>>>>> REPLACE` (a block missing its start). A block that meets the next `<<<<<<< SEARCH` or the end of the text
    before its end marker is one with no divider or no end; the next begins there."""
    if not isinstance(text, str) or not text:
        return []
    lines = _lines(text)
    found: list = []
    index = 0
    while index < len(lines):
        line = lines[index]
        if _END.fullmatch(line):
            found.append(Block(len(found) + 1, None, fault=NO_START))
            index += 1
            continue
        if not _START.fullmatch(line):
            index += 1
            continue
        start = index
        path, fault = _path(lines, start)
        dividers: list = []
        end = None
        at = start + 1
        while at < len(lines):
            if _END.fullmatch(lines[at]):
                end = at
                break
            if _START.fullmatch(lines[at]):
                break
            if _DIVIDE.fullmatch(lines[at]):
                dividers.append(at)
            at += 1
        number = len(found) + 1
        if end is None:
            found.append(Block(number, path, fault=NO_END if dividers else NO_DIVIDER))
            index = at
            continue
        index = end + 1
        if not dividers:
            found.append(Block(number, path, fault=NO_DIVIDER))
        elif len(dividers) > 1:
            found.append(Block(number, path, fault=DIVIDERS))
        elif dividers[0] == start + 1:
            found.append(Block(number, path, fault=EMPTY))
        elif fault is not None:
            found.append(Block(number, path, fault=fault))
        else:
            found.append(Block(number, path, _ended(lines[start + 1:dividers[0]]),
                               _ended(lines[dividers[0] + 1:end])))
    return found


def prompt(working: Optional[str]) -> str:
    """The edit format's part of the folder's rules for a run in block form (`loop.folder_rules(edit=)`): D1's v2
    instructions, the working folder's path in the example where D1 gave the file's own. Words a model reads:
    English."""
    example = f'{working.rstrip("/") if working else ""}/example.py'
    return f"""To change part of a file, do not call a tool: write search/replace blocks as plain text in your reply, \
no whole file and no explanation inside them. A block is exactly:

the file's path, written in full
{SEARCH}
lines copied exactly from the file
{DIVIDER}
the same lines with your change made
{REPLACE}

Rules:
1. The line before the block is the file's path, written in full.
2. The three marker lines are required, each on a line of its own: {SEARCH} to start, {DIVIDER} between the old and \
the new lines, {REPLACE} to end.
3. The SEARCH part is copied exactly from the file as read gave it, with the same indentation and the same spaces at \
line ends. It must appear in the file exactly once: if the lines you change occur more than once, add neighbouring \
lines until they are unique.
4. The REPLACE part is the SEARCH part with only your change made. Unchanged lines in SEARCH must also be in REPLACE, \
or they are deleted.
5. Include only the lines that change and a few lines around them, never the whole file. To create a file, or replace \
one whole, use write.
6. Each block has its own path line. The blocks are applied in order when your reply ends, and their results come \
back to you: do not send a block again once it is applied.

For example (this line is not in your files), to change x = 1 to x = 2 in {example} you would write:

{example}
{SEARCH}
x = 1
{DIVIDER}
x = 2
{REPLACE}"""


def result_note(number: Any, path: Any, content: Any, applied: bool, first: bool) -> str:
    """What a model reads of one block's result, as the user's words after its reply (`chat_run.context_of`): its
    number and path, D1's "Applied" for one that was, then the edit's own result; the first of a reply's says what
    the results are (`RESULTS`)."""
    head = f'Block {number}' + (f' ({path})' if isinstance(path, str) and path else '') + ': '
    text = head + (APPLIED + ' ' if applied else '') + (content if isinstance(content, str) else '')
    return f'{RESULTS}\n\n{text}' if first else text


def _ours(event: dict) -> dict:
    return (event.get('metadata') or {}).get(ev.TUREEN) or {}


def failures(history: Iterable, form: str, owner: Optional[str] = None) -> int:
    """How many edits of the agent `owner` (`agent.owner`) did not match (`policy.EDIT_NO_MATCH`) in `form`: its
    blocks' (marked `block`) for `BLOCK`, the model's own calls of `edit` for `TOOL`. `history` is the run's log as
    `RunContext.history()` gives it."""
    calls: dict = {}
    count = 0
    for item in history:
        event = item[1] if isinstance(item, tuple) else item
        if not owners.mine(event, owner):
            continue
        if event['type'] == ev.TOOL_CALL_START and event.get('toolCallName') == EDIT_TOOL:
            calls[event['toolCallId']] = _ours(event).get('block') is not None
        elif event['type'] == ev.TOOL_CALL_RESULT and event.get('toolCallId') in calls:
            ours = _ours(event)
            if (ours.get('ending') == ev.ENDED_ERROR and ours.get('code') == EDIT_NO_MATCH
                    and calls[event['toolCallId']] == (form == BLOCK)):
                count += 1
    return count


def suggested(history: Iterable, owner: Optional[str] = None) -> bool:
    """Whether the agent `owner` has suggested the other form already (`ev.EDIT_FORMAT`): once an agent."""
    for item in history:
        event = item[1] if isinstance(item, tuple) else item
        if event['type'] == ev.CUSTOM and event.get('name') == ev.EDIT_FORMAT and owners.mine(event, owner):
            return True
    return False


def suggestion(host_id: str, model: str, form: str, count: int) -> dict:
    """The value of the `CUSTOM` event `ev.EDIT_FORMAT`: the model and its host, the form the run uses and the one
    suggested, how many edits failed, and the words a person reads."""
    other = TOOL if form == BLOCK else BLOCK
    if other == BLOCK:
        text = _('{0} failed to match several edits in this run. It may do better with search/replace blocks: choose '
                 'them as its edit format in its Model Details, in Manage Models.').format(model)
    else:
        text = _('{0} failed to match several search/replace blocks in this run. It may do better with the edit tool: '
                 'choose it as its edit format in its Model Details, in Manage Models.').format(model)
    return {'hostId': host_id, 'model': model, 'form': form, 'suggested': other, 'failures': count, 'text': text}


def form_of(value: Any) -> str:
    """A stored edit format, `TOOL` for anything that is not one."""
    return value if value in FORMS else TOOL


__all__ = ['APPLIED', 'BLOCK', 'Block', 'EXPECTED', 'FAULTS', 'FORMAT', 'FORMS', 'KEY', 'RESULTS',
           'SUGGEST_AFTER', 'TOOL', 'failures', 'form_of', 'parse', 'prompt', 'result_note', 'suggested',
           'suggestion']
