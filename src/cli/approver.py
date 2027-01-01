"""The terminal's approver: a run's questions (an approval, the limit) asked on the terminal the command runs in, and
answered there. `run(service, record, parts, options, answer=…, result=…)` is how a command starts a run that may ask: it finds
the terminal, sends `canAnswer` only when there is one, runs the run (`runner.Runner`) with this approver, and, when
there is none, says what would have let a refused call run.

**Is there a terminal?** (`terminal`) Standard error is a terminal, the terminal device (`DEVICE`, the process's own
controlling terminal) opens for reading and writing, and the process is not in the background there (`foreground`):
reading a terminal from a background process group stops the process. Standard input may be a pipe carrying the
prompt or the arguments, so the answer is never read from it. With no terminal, the request carries no `canAnswer`
and the daemon refuses at once what it would ask (decision 8 of step 3): `explain` then says which `--yes` class
would have allowed it, or that a rule made in the window would, or that it needs a terminal to be asked on.

**The question** is written to the terminal device and the answer read from it, so that both are on one device,
under the output's lock, so that no line of standard error comes between. It is the daemon's own words (the
interrupt's `message`, translated there), then the facts: the tool, its class in words, an outside tool's server and
its name there, the address, the model and
host, that an always-ask call is asked every time, and the call's arguments as JSON, each string and the whole cut,
saying so (`--trace` shows the whole call). Everything that came from outside is cleaned (`output.clean`): no escape
sequence, carriage return, line separator or direction mark reaches the terminal; the message and each fact are kept
to one line and cut to a bounded length, and a cut shows the head and the tail, so that the end of an address or a
command is seen. Every line is broken to the terminal's width (TIOCGWINSZ, `WIDTH` when it does not say), a line
broken to fit going on indented by `MORE`, so that the terminal never wraps text from outside to the start of a line,
and nothing from outside starts a line where the program's own lines start (`tureen: `, the facts' indent); the
prompt's last line is always the program's own, at the start of a line. The keys are fixed
ASCII letters, never translated (a script's answers and a keyboard without the letter would not survive a translated
key), and only those of options the interrupt offers are shown: **y** `allow_once`, **a** `allow_run` (the rest of
this run), **n** `reject_once`; the limit's **c** `limit_raise` and **f** `limit_finish`; whether a run reads its
project's instructions file (WP-264), **y** read it and **n** not; whether it reads its project's skills (WP-302), the
same two, every name the question gives shown; whether it goes on with a task of its project's plan that was changed before it began
(WP-465), the same two, both texts shown; the plan's question of a run that plans first
(WP-285), **y** approve it, **e** send it back with words, a line of them read next, and **n** stop the run, where
Enter alone is asked again and the end of input leaves it unanswered (never Stop, nor Approve). The agent's questions
(`ask_user`, WP-290) are asked one after another, each with its options numbered and the recommended marked: the answer
is an option's number, or any other line as words of the person's own; Enter alone takes the recommended option (the
first where none is), and the end of input leaves the questions unanswered, as nobody answering does. Enter alone, or the end of
input (Ctrl+D) on an empty line, is no (the question's `reject_once` or `limit_finish`); a question offering no option
the terminal knows is answered by walking away (`cancelled`), which the daemon takes as no. Anything else, a line not
ended by Enter among it (keys and then Ctrl+D), is asked again, `TRIES` times at most, and is then no. A short line
then says what was answered.

**Typed-ahead input never answers:** the terminal's input queue is flushed (`TCIFLUSH`) just before each prompt line,
so keys typed or pasted before the question appeared are dropped. A line is read in canonical mode with echo: the
person sees what they type and confirms with Enter; a stray key alone answers nothing. Where the terminal is not in
that mode (another program left it raw), it is put so while asking and put back afterwards on every path, a signal's
included (`restore`, which the runner calls before ending the process at once); the mode is read back, and where it
is still not canonical nothing is asked: that is said, and the answer is no (walking away). When the answer is no
longer wanted, what was typed meanwhile is dropped too, so that a late **y** does not reach the shell.

**Waiting** is never a blocking read: the terminal and the runner's wake-up descriptor are watched together, briefly,
and the runner's loop is turned (`Asked.poll`) after each wait. When the answer is no longer wanted (`Asked.over`:
another client answered, the question expired, the run ended, the service went, a signal came), the prompt's line is
ended, why is said when it is the question's own (answered elsewhere, expired; a signal and an ending the runner
says), and None is returned. A process put in the background while asking waits, without reading, until it is in
the foreground again or the answer is no longer wanted; it is looked at before each question and each prompt, and
from the background the terminal's modes and its input are left alone (setting or flushing them there would stop the
process). A terminal that went (hung up, closed: `foreground` says `GONE`) is walked away from: the answer is no.

**A server's question** (`tureen:elicitation`, WP-159) is asked as the server's, never as Tureen's: the daemon's
words, the server's words shown as outside text, then **a** fill in the form, **d** decline, **c** cancel (Enter
alone, or the end of input, declines). With **a**, each field is asked for in turn, its title, description, kind and
choices said (`form`), and the line read as the field's kind says; what does not fit is asked for again, `TRIES`
times at most, and the form as filled in is checked against the server's schema before it is sent. A field not
required is left out with Enter alone. The answer is `{action, content}`.

**An OS tool's question** (step 7, WP-184: a file's change, a command, a git operation) is put as the window's card
puts it (`os_lines`), the call's arguments not shown: the daemon's words without the sentences after them, which
follow a line each by their kind (`notes_of`; a warning, and what is sent to which model, after `WARN`, so that it
stands out without colour); the file or the folder; a change's warnings, counts and diff, cut to what fits the
terminal's height with the rest of the question (and to the engine's own bound), how many more lines are not shown
said above it; for a file too large to diff, or an edit that would fail, the call's own text, bounded, and for a
file that may hold secrets neither; a command whole, its time limit, and the prefix a rule made in the window would
cover; a git operation and its fields. What the run sent is shown with each control character and direction mark as
its code point (`output.visible`), a path or a folder on one line (`visible_line`). A diff is coloured only where
the terminal takes colour and `NO_COLOR` is not set (`Terminal.colour`), its `+` and `-` kept either way.

**Several calls of one outside tool in one reply** (WP-461, `asked_together`) are one question: the tool and its server once,
then the calls, each numbered with what it is for, what is put into it and its arguments. **y** allows these calls once,
**a** for the rest of the run, **n** (or Enter alone) refuses them all, and numbers, with spaces or commas between them,
refuse those calls alone and allow the others once. A number the list does not have is asked again.

**Several questions in one stretch** (two calls of one reply) are asked in turn and answered in one message, as the
window answers. An answer of **a** on the first does not answer the second: the daemon's "for this run" covers later
calls, and a question already open is asked too.

**A skill the agent wrote** (`create_skill`, WP-312) is shown whole before it is asked about, in the order the window's card has
(`skill_imports.draw_written`), every line of every file after a margin and with its hidden characters shown; then
"Install it?", and after a yes, where it has scripts, "Let its scripts run?". Any other question that carries boxes asks about
each after a yes, in the box's own words. Yes is **y** or **yes**; Enter alone is no.

**`--ask-window`** (the request's `askWindow`, decision 4 of step 4): with no terminal, the run asks all the same, and
a window answers it (`Window`): the command says, on standard error, each question and until when it waits for an
answer in Tureen's window, then waits, asking nothing, until the run moves on (answered there, or closed unanswered
at its expiry) and says which. With nobody to tell (no window attached, no notification), the daemon closes the
question at once, and the runner says so (`runner.unattended_words`). With a terminal too, the terminal asks as
without it, and a window may answer first.
"""
import errno
import json
import locale
import os
import select
import shlex
import termios
import threading
import time
from datetime import datetime
from gettext import gettext as _
from gettext import ngettext
from typing import Optional

from .. import asked_together
from ..engine import events as ev
from ..engine import names
from ..rule_words import covers_folder, covers_folder_words, risk_words, skill_file_words
from ..run_words import SCRIPTS_BOX, boxes_of, diagram_change_lines, plan_change_lines, plan_task_lines, written_skill
from ..tools import questions
from . import form, statuses
from .output import INDENT, MARK, PROGRAM, clean, visible, visible_line, width_of, wrap

# The process's own controlling terminal. A test names a pseudo-terminal of its own.
DEVICE = '/dev/tty'
# The answers a terminal gives, by option id (the policy's and the executor's): fixed letters, in the order shown.
ALLOW_ONCE, ALLOW_RUN, REJECT_ONCE = 'allow_once', 'allow_run', 'reject_once'
LIMIT_RAISE, LIMIT_FINISH = 'limit_raise', 'limit_finish'
# Whether a run reads its project's instructions file (`agent.instructions.READ`, `SKIP`, WP-264), named here so that
# a command loads none of the agent: answered as any other question, never a rule.
READ_INSTRUCTIONS, SKIP_INSTRUCTIONS = 'read_instructions', 'skip_instructions'
# Whether a run goes on with a task of its project's plan that was changed before it began (`engine.plan_work`; a test holds the two together).
TASK_GO_ON, TASK_STOP = 'task_go_on', 'task_stop'
# Whether it is offered its project's skills (`agent.project_skills`, WP-302): that question's member and options, and how
# long its message is shown, whose names of skills the run has bounded.
SKILLS_KEY = 'skills'
READ_SKILLS, SKIP_SKILLS = 'read_skills', 'skip_skills'
SKILLS_WIDTH = 4000
# And of the question of a run whose task changed before it began: both texts, of up to 500 characters each, and its two sections.
TASK_WIDTH = 4000
# The plan's question of a run that plans first (`agent.plan_first`, WP-285), its member and its options.
PLAN_KEY = 'planApproval'
PLAN_APPROVE, PLAN_REVISE, PLAN_STOP = 'plan_approve', 'plan_revise', 'plan_stop'
# The most characters of an answer in words of the person's own (`agent.ask_user.WORDS_CHARS`).
WORDS_CHARS = 2000
KEYS = {ALLOW_ONCE: 'y', ALLOW_RUN: 'a', REJECT_ONCE: 'n', LIMIT_RAISE: 'c', LIMIT_FINISH: 'f', READ_INSTRUCTIONS: 'y',
        SKIP_INSTRUCTIONS: 'n', TASK_GO_ON: 'y', TASK_STOP: 'n', READ_SKILLS: 'y', SKIP_SKILLS: 'n', PLAN_APPROVE: 'y', PLAN_REVISE: 'e', PLAN_STOP: 'n'}
# The options that say no: the answer to Enter alone, to the end of input and to what is never understood.
SAYS_NO = (REJECT_ONCE, LIMIT_FINISH, SKIP_INSTRUCTIONS, SKIP_SKILLS, TASK_STOP)
# A server's question's keys (`tureen:elicitation`), by action, in the order shown.
FORM_KEYS = {questions.ACCEPT: 'a', questions.DECLINE: 'd', questions.CANCEL: 'c'}
# How many times an answer not understood is asked for again.
TRIES = 3
# The longest a string of the arguments is shown, and the whole of them, in characters: a longer one is shown as its
# head and its tail (`middle_cut`). How deep the arguments are shown, and how long a fact (the tool, the address, the
# model, the host) and the message are.
VALUE_WIDTH = 80
ARGUMENTS_WIDTH = 400
DEPTH = 32
FACT_WIDTH = 200
MESSAGE_WIDTH = 400
# A terminal's width when it does not say; the narrowest a question is fitted to; how a line broken to fit goes on.
WIDTH = 80
NARROWEST = 24
MORE = INDENT * 2
CUT = '…'
# The longest one wait for the terminal lasts before the runner's loop is turned.
POLL_SECONDS = 0.1
_LINE_FLAGS = termios.ICANON | termios.ECHO | termios.ECHOE | termios.ECHOK | termios.ISIG
_OVER, _GONE, _PART = object(), object(), object()
# Where this process is on a terminal (`foreground`).
FRONT, BACK, GONE = 'front', 'back', 'gone'
# An OS tool's question (step 7, WP-184): what leads a warning's line, so that it stands out without colour; what
# leads a line of a diff, a command or an edit's text, as a broken line goes on (`MORE`); the kinds of a note shown
# plainly (`tools.types.NOTE_KINDS`: `where`, `info`; every other kind is a warning); the most of an edit's own text
# shown, as the engine bounds a diff (`tools.os_write.DIFF_LINES`, `DIFF_BYTES`); the fewest rows a diff is given
# however short the terminal, and a terminal's height when it does not say.
WARN = '! '
BODY = MORE
PLAIN_NOTES = ('where', 'info')
SHOWN_LINES, SHOWN_BYTES = 120, 8 * 1024
FEWEST_ROWS = 6
HEIGHT = 24
# A diff's colours, where the terminal takes colour (`Terminal.colour`): its headings, a range, a line added, one
# removed; and the end of a colour. The `+` and `-` are kept whatever the colour.
HEADING_COLOUR, RANGE_COLOUR, ADDED_COLOUR, REMOVED_COLOUR, NO_COLOUR = (
    '\x1b[1m', '\x1b[36m', '\x1b[32m', '\x1b[31m', '\x1b[0m')


def foreground(fd: int) -> str:
    """Where this process is on the terminal `fd`: `FRONT` when it may read and set it without being stopped (in its
    foreground process group, or the terminal is not its controlling terminal, to which no job control applies),
    `BACK` in the background there, `GONE` when the terminal went (hung up, closed)."""
    try:
        return FRONT if os.tcgetpgrp(fd) == os.getpgrp() else BACK
    except OSError as error:
        return FRONT if error.errno == errno.ENOTTY else GONE


def terminal(output, device: Optional[str] = None) -> Optional['Terminal']:
    """The terminal to ask on, opened; None when there is none: standard error is not a terminal, the device does not
    open, is no terminal, or this process is in the background there."""
    if not output.person:
        return None
    try:
        fd = os.open(device or DEVICE, os.O_RDWR | os.O_NOCTTY | os.O_CLOEXEC)
    except OSError:
        return None
    if not os.isatty(fd) or foreground(fd) != FRONT:
        os.close(fd)
        return None
    return Terminal(fd, output)


def run(service, record: dict, parts: list, options, answer=None, context_id: Optional[str] = None,
        result=None, after=None, named: Optional[str] = None, titles: Optional[dict] = None,
        session_settings: Optional[dict] = None, project=None, model_named: bool = False) -> int:
    """Start a run of `record` and follow it to its end (`runner.Runner`), asking its questions on the terminal when
    there is one; the exit status. With no terminal, a call refused for want of one is explained (`explain`), after
    a run that completed too (a chat goes on past a refused call). `after(runner, status)`, when given, is called
    last, and gives the exit status in its place (a chat's reply checked against its schema). `named` and `titles`
    are an agent's run's (the runner's: its answer, and its steps shown with the tools' titles). Where the session is
    kept (`options.keep`, `--save` or `--no-log`) goes in the request here, for every command; `--no-log` is for a
    new session alone, and with `context_id` is bad arguments, said before anything is sent. `session_settings`, the
    settings the message gives the new session it makes (a saved agent's, `tureen run --agent`). `project`, what it says of the
    project that session is made in (`in_project.Taken`, `--project`). `model_named` is as `Runner.run` has it."""
    from . import options as given
    from .runner import Runner
    if options.keep == given.NOT_KEPT and context_id is not None:
        service.output.say(no_log_words())
        return statuses.USAGE
    if options.keep is not None:
        record = {**record, 'keep': options.keep}
    asking = terminal(service.output)
    if asking is not None:
        record = {**record, 'canAnswer': True}
    if options.ask_window:
        record = {**record, 'askWindow': True}
    made = Runner(service, options, asking if asking is not None or not options.ask_window else Window(service.output),
                  answer, result, named, titles)
    try:
        status = made.run(record, parts, context_id, session_settings, project, model_named)
    finally:
        if asking is not None:
            asking.close()
    if asking is None:
        explain(service.output, made.refusal)
        explain_plan(service.output, made)
    return after(made, status) if after is not None else status


def explain_plan(output, made) -> None:
    """Say, for a run that ended with its plan not approved because nobody could be asked (its closing's
    `planNotApproved`, WP-285), what lets it be approved."""
    closing = getattr(getattr(made, 'printer', None), 'closing', None) or {}
    if ((closing.get('metadata') or {}).get(ev.TUREEN) or {}).get('planNotApproved') == 'nobody':
        output.say(plan_needs_words())


def plan_needs_words() -> str:
    """What lets a plan be approved where a command has no terminal."""
    return _('--plan-first needs someone to approve the plan: run it on a terminal, or give --ask-window with Tureen '
             'open to approve it in the window.')


class Window:
    """The approver of a command with `--ask-window` and no terminal: nothing is asked here. Each question is said,
    and until when an answer is waited for in Tureen's window; then the runner's loop is turned until the answer is
    no longer wanted (`Asked.over`), and why is said when it is the question's own: answered there, or expired. It is
    said as the event that moved the run on is taken (`moved`, from the runner's printer), before the lines of the
    steps after it; else once the wait ends. It answers nothing (None): what moved the run on is the window's
    answer, or the expiry."""

    def __init__(self, output):
        self.output = output
        self._told: set = set()  # the questions (their `Asked.over`) whose end was said
        self._lock = threading.Lock()

    def moved(self, asked) -> Optional[str]:
        """Why the run moved on from `asked`, in words, when it is the question's own and not yet said; else None.
        Called on the follower's thread as the event is taken, and once the wait ends: said once."""
        from . import runner
        words = {runner.OVER_ANSWERED: _('The question was answered in Tureen’s window.'),
                 runner.OVER_EXPIRED: _('The question expired.')}.get(asked.why())
        with self._lock:
            if words is None or asked.over in self._told:
                return None
            self._told.add(asked.over)
        return words

    def answer(self, asked) -> Optional[list]:
        for interrupt in asked.interrupts:
            message = one_line(interrupt.get('message') or '', _message_width(interrupt))
            if message:
                self.output.say(message)
        self.wait(asked)
        return None

    def wait(self, asked) -> None:
        """Say until when the answer in Tureen's window is waited for, and wait for it. So does the runner by itself, with an answer given on a terminal
        that the engine refused until the person says yes in the window to a model whose host changed."""
        until = waits_until(asked.interrupts)
        self.output.say(_('Waiting for an answer in Tureen’s window until {0}.').format(until) if until else
                        _('Waiting for an answer in Tureen’s window.'))
        while not asked.over.is_set() and not asked.poll(POLL_SECONDS):
            pass
        said = self.moved(asked)
        if said:
            self.output.say(said)


def waits_until(interrupts) -> Optional[str]:
    """The time of day, here, at which the first of `interrupts` stops waiting (`expiresAt`); None when none says."""
    found = []
    for interrupt in interrupts:
        try:
            found.append(datetime.fromisoformat(str(interrupt['expiresAt']).replace('Z', '+00:00')))
        except (KeyError, ValueError, TypeError):
            continue
    found = [when for when in found if when.tzinfo is not None]
    return min(found).astimezone().strftime('%H:%M:%S') if found else None


def no_log_words() -> str:
    """Why `--no-log` is refused with `--continue`."""
    return _('--no-log cannot be given with --continue: it deletes only a session the command makes, and that '
             'session is there already.')


def explain(output, refusal):
    """Say, for a call refused because nobody could be asked (`refusal`, the runner's), what would have let it run:
    `--yes` of its class, or a rule made in the window; for a call asked about every time (an address on this
    computer or the local network) or of a class `--yes` does not take, that it needs a terminal or a rule."""
    if refusal is None or refusal.facts.get('code') != names.NOBODY:
        return
    from ..settings_policy import SKIPPABLE
    facts = refusal.facts
    named = one_line(refusal.tool)
    if isinstance(facts.get('site'), str) and facts['site']:
        named = _('{0} at {1}').format(named, one_line(facts['site']))
    said = _('{0} needs to be asked about, and there is no terminal here to ask on.').format(named)
    risk = facts.get('risk')
    if facts.get('alwaysAsk') and not (isinstance(facts.get('site'), str) and facts['site']):
        then = _('A call of this tool is asked about every time, whatever is allowed, so it needs a terminal to be asked on.')
    elif facts.get('alwaysAsk'):
        then = _('A call to an address on this computer or your local network is asked about every time, so it '
                 'needs a terminal to be asked on.')
    elif risk in SKIPPABLE:
        then = _('--yes {0} would allow it for this command, and so would a rule made in Tureen’s window (Always '
                 'Allow).').format(risk)
    else:
        then = _('--yes does not allow a call of this class: it needs a terminal to be asked on, or a rule made in '
                 'Tureen’s window (Always Allow).')
    output.say(f'{said} {then}')


def one_line(text, width: int = FACT_WIDTH) -> str:
    """Text from outside on one line: cleaned, its line breaks and tabs shown as marks and spaces, and cut to `width`
    characters (`middle_cut`)."""
    return middle_cut(clean(str(text)).replace('\n', MARK).replace('\t', ' '), width)


def middle_cut(text: str, width: int) -> str:
    """`text` in `width` characters at most: when longer, its head and its tail with `CUT` between, so that the end
    of an address or a command is seen as its start is."""
    if len(text) <= width:
        return text
    kept = max(1, width - len(CUT))
    head = (kept * 2 + 2) // 3
    return text[:head] + CUT + (text[-(kept - head):] if kept > head else '')


def _shortened(value, depth: int = 0):
    """`value` with each string longer than `VALUE_WIDTH` cut (`middle_cut`) and what is nested deeper than `DEPTH`
    shown as `CUT`, and whether anything was."""
    if depth >= DEPTH and isinstance(value, (list, dict)):
        return CUT, True
    if isinstance(value, str):
        return (middle_cut(value, VALUE_WIDTH), True) if len(value) > VALUE_WIDTH else (value, False)
    if isinstance(value, list):
        items = [_shortened(item, depth + 1) for item in value]
        return [item for item, _cut in items], any(cut for _item, cut in items)
    if isinstance(value, dict):
        pairs = {key: _shortened(item, depth + 1) for key, item in value.items()}
        return {middle_cut(str(key), VALUE_WIDTH): item for key, (item, _cut) in pairs.items()}, \
            any(cut for _item, cut in pairs.values()) or any(len(str(key)) > VALUE_WIDTH for key in value)
    return value, False


def arguments_shown(text) -> tuple:
    """A call's arguments (JSON text, as the run gave them) as one line to show, and whether they were cut: JSON,
    each string cut, what is too deep cut, the whole cut, cleaned. Text that is not JSON is shown as a JSON string;
    JSON too deep to read is shown as `CUT`."""
    deep = False
    try:
        value = json.loads(text) if text else {}
    except RecursionError:
        value, deep = CUT, True
    except ValueError:
        value = str(text)
    try:
        value, cut = _shortened(value)
        shown = json.dumps(value, ensure_ascii=False)  # escapes every control below U+0020; `clean` the rest
    except (RecursionError, ValueError):
        shown, cut = json.dumps(CUT, ensure_ascii=False), True
    cut = cut or deep
    shown = clean(shown)
    if len(shown) > ARGUMENTS_WIDTH:
        shown, cut = middle_cut(shown, ARGUMENTS_WIDTH), True
    return shown, cut


def class_words(risk) -> str:
    words = risk_words(risk)
    return words if words is not None else one_line(risk, VALUE_WIDTH)


def _facts(interrupt) -> dict:
    return (interrupt.get('metadata') or {}).get(ev.TUREEN) or {}


def _message_width(interrupt) -> int:
    """The characters a question's message is shown in: more for the one that names a project's skills, and all of a task's two texts."""
    if ev.asks_to_begin(interrupt):
        return TASK_WIDTH
    return SKILLS_WIDTH if isinstance(_facts(interrupt).get(SKILLS_KEY), dict) else MESSAGE_WIDTH


def choices(interrupt) -> list:
    """The answers the terminal offers for `interrupt`: (key, option id, words), for the options it offers that the
    terminal knows, in the order of `KEYS`."""
    facts = _facts(interrupt)
    offered = {option.get('optionId') for option in facts.get('options') or () if isinstance(option, dict)}
    made = []
    for option, key in KEYS.items():
        if option in offered:
            made.append((key, option, _option_words(option, facts)))
    return made


def _option_words(option: str, facts: dict) -> str:
    if option == ALLOW_ONCE:
        return _('yes, once')
    if option == ALLOW_RUN:
        return _('yes, for the rest of this run')
    if option == REJECT_ONCE:
        return _('no')
    if option == LIMIT_FINISH:
        return _('finish here')
    if option == READ_INSTRUCTIONS:
        return _('yes, read it')
    if option == SKIP_INSTRUCTIONS:
        return _('no, do not read it')
    if option == TASK_GO_ON:
        return _('yes, go on with the new words')
    if option == TASK_STOP:
        return _('stop the run')
    if option == READ_SKILLS:
        return _('yes, read them')
    if option == SKIP_SKILLS:
        return _('no, do not read them')
    if option == PLAN_APPROVE:
        return _('approve the plan')
    if option == PLAN_REVISE:
        return _('send it back with words')
    if option == PLAN_STOP:
        return _('stop the run')
    limit: dict = facts['limit'] if isinstance(facts.get('limit'), dict) else {}
    by = limit.get('raise')
    if limit.get('key') == 'limits.cost_budget' and isinstance(by, (int, float)):
        from .runner import amount
        return _('carry on, the budget raised by ${0}').format(amount(by))
    if limit.get('key') == 'limits.max_turns' and isinstance(by, (int, float)):
        return _('carry on, the limit of turns raised by {0}').format(int(by))
    minutes = limit.get('value')
    if limit.get('key') == 'limits.max_minutes' and isinstance(minutes, (int, float)):
        # The minutes of further work a raise gives: the setting's (its `raise` also covers what was worked past it).
        return ngettext('carry on, the time limit raised by {0} minute',
                        'carry on, the time limit raised by {0} minutes', int(minutes)).format(int(minutes))
    if limit.get('key') == 'edit_failures' and isinstance(by, (int, float)):
        return _('carry on, {0} more tries at the edit').format(int(by))
    if isinstance(by, (int, float)):
        return _('carry on, the limit of tool calls raised by {0}').format(int(by))
    return _('carry on')


def fitted(lead: str, text: str, width: int) -> list:
    """`lead` and `text` as lines of at most `width` cells (`NARROWEST` at least): broken at spaces, each line after
    the first starting with `MORE`, so that nothing broken to fit starts a line as the program's own lines do."""
    width = max(NARROWEST, width)
    rows = wrap(text, width - width_of(lead), width - width_of(MORE))
    return [lead + rows[0]] + [MORE + row for row in rows[1:]]


def notes_of(interrupt) -> tuple:
    """(the question's own words, the sentences after them as [{kind, text}]): the executor puts each sentence after
    its question in `notes` as well, with its kind; a message that does not end with them is the question whole, with
    none (the window's `approval_card.notes_of`)."""
    given = interrupt.get('message')
    message = given if isinstance(given, str) else ''
    notes = [note for note in _facts(interrupt).get('notes') or ()
             if isinstance(note, dict) and isinstance(note.get('text'), str) and note['text']]
    tail = ' ' + ' '.join(note['text'] for note in notes)
    if not notes or not message.endswith(tail):
        return message, []
    return message[:-len(tail)], notes


def _is_os(facts: dict) -> bool:
    """Whether a question is an OS tool's that shows its change, its command or its git operation, in place of
    the call's arguments; or one about a project's plan or a diagram of it, that shows what would change of it (WP-466, WP-468)."""
    return (isinstance(facts.get('change'), dict) or isinstance(facts.get('command'), str)
            or isinstance(facts.get('git'), dict) or isinstance(facts.get('planChange'), dict) or isinstance(facts.get('planTasks'), list)
            or isinstance(facts.get('diagramChange'), dict))


def counts_words(added: int, removed: int) -> str:
    """How many lines a change adds and removes, in words (the window's)."""
    return _('{added}, {removed}').format(
        added=ngettext('{0} line added', '{0} lines added', added).format(added),
        removed=ngettext('{0} line removed', '{0} lines removed', removed).format(removed))


def more_words(more: int) -> str:
    return ngettext('{0} more line is not shown.', '{0} more lines are not shown.', more).format(more)


def bounded(text: str) -> tuple:
    """(the lines of `text` within `SHOWN_LINES` and `SHOWN_BYTES`, how many more there are)."""
    lines = text.split('\n')
    shown: list = []
    size = 0
    for line in lines[:SHOWN_LINES]:
        cost = len(line.encode('utf-8')) + 1
        if shown and size + cost > SHOWN_BYTES:
            break
        shown.append(line)
        size += cost
    return shown, len(lines) - len(shown)


def _colour_of(line: str, index: int) -> str:
    """A diff line's colour, as the window tells its kinds (`json_view.diff_kind`): the first two lines are its
    headings, a line starting `@@` a range's, then `+` added and `-` removed; '' for context."""
    if index < 2 and line.startswith(('---', '+++')):
        return HEADING_COLOUR
    if line.startswith('@@'):
        return RANGE_COLOUR
    if line.startswith('+'):
        return ADDED_COLOUR
    if line.startswith('-'):
        return REMOVED_COLOUR
    return ''


def cells(text: str, width: int) -> list:
    """`text` in rows of at most `width` cells (`NARROWEST` less the body's lead at least), broken where a row is
    full, every space kept: a diff's, a command's or an edit's line, whose spaces mean something."""
    width = max(NARROWEST - width_of(BODY), width)
    rows, row, used = [], '', 0
    for character in text:
        step = width_of(character)
        if used + step > width and row:
            rows.append(row)
            row, used = '', 0
        row, used = row + character, used + step
    return [*rows, row] if row or not rows else rows


class _Block:
    """Lines from a run (a diff, a command, an edit's text) fitted under `BODY`, each line `visible`; at most `room`
    rows (None: no bound), and how many lines were left out; coloured as a diff when `colour`."""

    def __init__(self, lines: list, width: int, room: Optional[int], diff: bool = False, colour: bool = False):
        self.rows: list = []
        self.shown = 0
        for index, line in enumerate(lines):
            rows = [BODY + row for row in cells(visible(line).replace('\t', '    '), width - width_of(BODY))]
            if room is not None and self.shown and len(self.rows) + len(rows) > room:
                break
            paint = _colour_of(line, index) if diff and colour else ''
            self.rows += [BODY + paint + row[len(BODY):] + NO_COLOUR if paint else row for row in rows]
            self.shown += 1


def os_lines(facts: dict, call: Optional[dict], width: int = WIDTH, room: Optional[int] = None,
             colour: bool = False) -> tuple:
    """What an OS tool's question shows beyond the daemon's words, as the window's card shows it: (the lines before
    the long part, the long part's lines, the lines after it), each fitted to `width`. The file or the folder and a
    command's time limit; a change's warnings, whether it is new, its counts, then its diff, `room` rows at most (and
    the engine's bound), how many more lines are not shown said above it; where its diff is hidden for size, it is a
    picture or the edit would fail, the call's own text, bounded, for a file that may hold secrets neither; a command whole, with its
    line count when it has more than one, and the prefix a rule would cover; a git operation and its fields. Warnings
    start with `WARN`. What came from the run is `visible`: a path on one line, every mark and control as its code
    point."""
    head: list = []
    tail: list = []

    def item(lead, text):
        head.extend(fitted(lead, text, width))

    if isinstance(facts.get('path'), str) and facts['path']:
        item(INDENT, (_('Folder: {0}') if isinstance(facts.get('command'), str) or isinstance(facts.get('git'), dict)
                      else _('File: {0}')).format(visible_line(facts['path'])))
    seconds = facts.get('seconds')
    if isinstance(facts.get('command'), str) and isinstance(seconds, (int, float)) and not isinstance(seconds, bool):
        whole = int(seconds) if float(seconds).is_integer() else seconds
        item(INDENT, ngettext('Time limit: {0} second', 'Time limit: {0} seconds', int(seconds)).format(whole))
    body: list = []
    for line in (*plan_change_lines(facts), *plan_task_lines(facts), *diagram_change_lines(facts)):
        item(INDENT, visible_line(line))
    plan = facts.get('planChange') or facts.get('diagramChange')
    if isinstance(plan, dict):
        if isinstance(plan.get('added'), int) and isinstance(plan.get('removed'), int):
            item(INDENT, counts_words(plan['added'], plan['removed']))
        lines = (plan.get('diff') or plan.get('text') or '').split('\n')
        if lines != ['']:
            block = _Block(lines, width, room, diff=bool(plan.get('diff')), colour=colour)
            more = plan.get('lines', len(lines)) - block.shown
            if more > 0:
                item(WARN, more_words(more))
            body = block.rows
    change = facts.get('change')
    if isinstance(change, dict):
        if facts.get('outside'):
            item(WARN, _('It is outside the folders this run may use.'))
        if facts.get('protected'):
            item(WARN, _('It is in a protected place: a .git folder or one of Tureen’s own folders.'))
        if isinstance(change.get('failed'), str):
            item(WARN, _('The edit would fail: {0}').format(visible_line(change['failed'])))
            body = _edit_texts(facts, call, width, room, item)
        else:
            if change.get('created'):
                item(INDENT, _('A new file.'))
            if 'binary' in (change.get('warnings') or ()):
                item(WARN, _('What the file holds now is not text: it would be replaced whole.'))
            added, removed = change.get('added'), change.get('removed')
            if isinstance(added, int) and isinstance(removed, int):
                item(INDENT, counts_words(added, removed))
            hidden = change.get('hidden')
            diff = change.get('diff') if isinstance(change.get('diff'), str) else ''
            if hidden == 'secret':
                item(INDENT, _('No line of it is shown: its name matches a pattern of files that hold secrets.'))
                item(INDENT, _('Nor is what the call asks shown: its old text quotes the file, and its new text '
                               'would be written to it.'))
            elif hidden == 'tooLarge':
                item(WARN, _('The file is too large to show the change line by line: what the call asks is shown '
                             'instead.'))
                body = _edit_texts(facts, call, width, room, item)
            elif hidden == 'picture':
                body = _edit_texts(facts, call, width, room, item)
            elif diff:
                lines = diff.split('\n')
                block = _Block(lines, width, room, diff=True, colour=colour)
                given = change.get('lines')
                more = (given if isinstance(given, int) else len(lines)) - block.shown
                if more > 0:
                    item(WARN, more_words(more))
                body = block.rows
    elif isinstance(facts.get('command'), str):
        command = facts['command']
        count = len(visible(command).rstrip('\n').split('\n'))
        item(INDENT, _('Command'))
        if count > 1:
            item(WARN, ngettext('{0} line', '{0} lines', count).format(count))
        body = _Block(command.rstrip('\n').split('\n'), width, None).rows
        said = skill_file_words(facts, visible_line)  # a skill's file (WP-301)
        if said and isinstance(facts.get('script'), str):
            said.insert(1, _('File: {0}').format(visible_line(facts['script'])))
        for words in said:
            tail.extend(fitted(INDENT, words, width))
        prefix = facts.get('prefix')
        if isinstance(prefix, list) and prefix and all(isinstance(word, str) for word in prefix):
            tail.extend(fitted(INDENT, _('A rule would cover every command that starts with:'), width))
            tail.extend(fitted(BODY, visible_line(shlex.join(prefix)), width))
    elif isinstance(facts.get('git'), dict):
        git = facts['git']
        if isinstance(git.get('operation'), str):
            item(INDENT, _('Operation: git {0}').format(visible_line(git['operation'])))
        for line in remote_lines(git):
            item(INDENT, line)
        if git.get('leaves') and isinstance(git.get('host'), str):
            item(WARN, _('It connects to {0}: what it sends leaves this computer.').format(visible_line(git['host'])))
        named = [visible_line(path) for path in git.get('paths') or () if isinstance(path, str)]
        if named:
            item(INDENT, _('Paths: {0}').format(', '.join(named)))
        if isinstance(git.get('name'), str):
            item(INDENT, (_('New branch: {0}') if git.get('create') else _('Branch: {0}')).format(
                visible_line(git['name'])))
        if isinstance(git.get('action'), str):
            item(INDENT, _('Stash: {0}').format(visible_line(git['action'])))
        if git.get('staged'):
            item(INDENT, _('Only what is staged changes: the files themselves are left as they are.'))
        if isinstance(git.get('message'), str):
            item(INDENT, _('Message'))
            body = _Block(git['message'].split('\n'), width, room).rows
    return head, body, tail


def remote_lines(git: dict) -> list:
    """The lines of a fetch's, pull's or push's question (WP-179), as the window's card has them: the remote, its
    address, the branch, and for a push how many commits it sends; each value on one line (`visible_line`)."""
    lines = []
    if isinstance(git.get('remote'), str):
        lines.append(_('Remote: {0}').format(visible_line(git['remote'])))
    if isinstance(git.get('address'), str):
        lines.append(_('Address: {0}').format(visible_line(git['address'])))
    if isinstance(git.get('branch'), str):
        lines.append(_('Branch: {0}').format(visible_line(git['branch'])))
    count = git.get('commits')
    if isinstance(count, int) and not isinstance(count, bool):
        lines.append((ngettext('The remote has no such branch: all {0} commit of it would be pushed.',
                               'The remote has no such branch: all {0} commits of it would be pushed.', count)
                      if git.get('newBranch') else
                      ngettext('{0} commit would be pushed.', '{0} commits would be pushed.', count)).format(count))
    return lines


def _arguments_of(call: Optional[dict]) -> dict:
    given = (call or {}).get('arguments')
    if isinstance(given, dict):
        return given
    try:
        found = json.loads(given) if isinstance(given, str) and given else {}
    except (ValueError, RecursionError):
        return {}
    return found if isinstance(found, dict) else {}


def _edit_texts(facts: dict, call: Optional[dict], width: int, room: Optional[int], item) -> list:
    """Where a change has no diff to show (the file is large, or the edit would fail), what the call itself asks:
    an edit's old and new text, a write's size and content, a diagram's source; each bounded (`bounded`, and `room` rows shared), how many
    more lines there are said above it. Its rows; the lines before them through `item`."""
    arguments = _arguments_of(call)
    tool = facts.get('tool')
    if tool == 'edit' and isinstance(arguments.get('old_text'), str) and isinstance(arguments.get('new_text'), str):
        parts = [(_('Text to Replace'), arguments['old_text']), (_('Replacement'), arguments['new_text'])]
    elif tool == 'write' and isinstance(arguments.get('content'), str):
        size = len(arguments['content'].encode('utf-8'))
        item(INDENT, ngettext('The new content is {0} byte.', 'The new content is {0} bytes.', size).format(size))
        parts = [(_('New Content'), arguments['content'])]
    elif tool == 'export_diagram' and isinstance(arguments.get('source'), str):
        parts = [(_('Mermaid Text'), arguments['source'])]
    else:
        return []
    share = max(FEWEST_ROWS // 2, room // len(parts)) if room is not None else None
    rows: list = []
    for heading, text in parts:
        lines, more = bounded(text)
        block = _Block(lines, width, share)
        rows += fitted(INDENT, heading, width)
        more += len(lines) - block.shown
        if more > 0:
            rows += fitted(WARN, more_words(more), width)
        rows += block.rows
    return rows


def note_lines(notes: list, width: int = WIDTH) -> list:
    """The sentences after a question (`notes_of`), a line each: where it would run and plain facts after `INDENT`,
    every other kind (a warning; what is sent to which model) after `WARN`; each `visible` on one line."""
    return [line for note in notes
            for line in fitted(INDENT if note.get('kind') in PLAIN_NOTES else WARN, visible_line(note['text']), width)]


def question_lines(interrupt, call: Optional[dict], number: int = 1, total: int = 1, width: int = WIDTH,
                   height: Optional[int] = None, colour: bool = False, documents: Optional[dict] = None) -> list:
    """The lines that put `interrupt` (with `call`, the call it asks about, `{name, arguments}`) to a person, ending
    with the keys offered, fitted to `width` cells (`fitted`); what came from outside cleaned, on one line, and cut.
    An OS tool's question shows its change, its command or its git operation (`os_lines`) and its notes in place of
    the arguments, its long part cut to fit `height` rows with the rest of the question and the prompt (None: the
    engine's bound alone), a diff coloured when `colour`. Any other approval's notes (the name a call gave its model,
    WP-276) are lines of their own after its facts (`note_lines`). `documents` are the versions of the plan document
    read for a plan's question (`runner.Asked.documents`)."""
    facts = _facts(interrupt)
    if isinstance(facts.get(PLAN_KEY), dict):
        return plan_question_lines(interrupt, number, total, width, documents)
    listed = asked_questions(interrupt)
    if listed is not None:
        message = one_line(interrupt.get('message') or '', MESSAGE_WIDTH)
        lead = _('Question {0} of {1}: {2}').format(number, total, message) if total > 1 else message
        return [*fitted(f'{PROGRAM}: ', lead, width),
                *(line for place, asked in enumerate(listed, 1)
                  for line in asked_lines(asked, place, len(listed), width))]
    if interrupt.get('reason') != ev.LIMIT and _is_os(facts):
        return _os_question(interrupt, call, number, total, width, height, colour)
    words, notes = notes_of(interrupt) if interrupt.get('reason') == ev.APPROVAL else (interrupt.get('message'), [])
    message = one_line(words or '', _message_width(interrupt))
    lead = _('Question {0} of {1}: {2}').format(number, total, message) if total > 1 else message
    items = [(f'{PROGRAM}: ', lead)]
    if interrupt.get('reason') != ev.LIMIT:
        tool = facts.get('tool') or (call or {}).get('name')
        if tool:
            items.append((INDENT, _('Tool: {0}').format(one_line(tool))))
        if facts.get('risk'):
            items.append((INDENT, _('Class: {0}').format(class_words(facts['risk']))))
        if facts.get('serverId'):
            items.append((INDENT, _('From outside Tureen: the server {0}, its tool {1}').format(
                one_line(facts.get('server') or facts['serverId']), one_line(facts.get('serverTool') or ''))))
        if isinstance(facts.get('reads'), dict):  # `read_resource`: the server it asks, and the address it opens
            items.append((INDENT, _('Server: {0}').format(one_line(facts['reads'].get('server') or ''))))
            if isinstance(facts['reads'].get('address'), str):
                items.append((INDENT, _('Address: {0}').format(visible_line(facts['reads']['address']))))
        if isinstance(facts.get('adds'), dict):  # what a call keeps in the library (WP-370)
            from ..run_words import adding_lines
            items += [(INDENT, visible_line(line)) for line in adding_lines(facts)]
        if isinstance(facts.get('note'), dict):  # a note, its words whole (WP-374)
            from ..run_words import note_lines
            items += [(INDENT, visible_line(line)) for line in note_lines(facts)]
        if facts.get('site'):
            items.append((INDENT, _('Address: {0}').format(one_line(facts['site']))))
        if facts.get('model'):
            items.append((INDENT, _('Model: {0}').format(one_line(facts['model']))))
        if facts.get('thinking') is not None:  # `spawn_agent`: how much the sub-agent will think
            from ..import_words import thinking_line
            items.append((INDENT, thinking_line(facts['thinking'])))
        if facts.get('hostId'):
            items.append((INDENT, _('Host: {0}').format(one_line(facts['hostId']))))
        items += [(INDENT, one_line(line, MESSAGE_WIDTH)) for line in put_in_lines(facts)]
        if facts.get('alwaysAsk'):
            items.append((INDENT, _('Asked about every time: it can be allowed for this call only.')))
        items += [(INDENT if note.get('kind') in PLAIN_NOTES else WARN, visible_line(note['text'])) for note in notes]
        if call is not None:
            shown, cut = arguments_shown(call.get('arguments'))
            items.append((INDENT, _('Arguments: {0}').format(shown)))
            if cut:
                items.append((INDENT, _('(Shortened: --trace shows the whole call.)')))
    for key, _option, words in choices(interrupt):
        items.append((INDENT, f'{key} = {words}'))
    return [line for lead_text, text in items for line in fitted(lead_text, text, width)]


def plan_question_lines(interrupt, number: int = 1, total: int = 1, width: int = WIDTH,
                        documents: Optional[dict] = None) -> list:
    """The lines of the plan's question (WP-285): the question, where the model bound to the role planner planned and
    another does the work both named as the window's card names them (WP-289), which version the answer would take the place of where the agent saw only a part
    of that (WP-477), the version of the plan
    document it asks about under its number (WP-331, its text in `documents`), else the answer that ended planning under
    its heading, each of its lines kept and cleaned, the checklist where there is one as `tureen run` prints one, a line a
    step, then the keys."""
    from ..run_words import plan_lines, plan_replaces_words, planned_by_words
    found = _facts(interrupt)[PLAN_KEY]
    message = one_line(interrupt.get('message') or '', MESSAGE_WIDTH)
    lead = _('Question {0} of {1}: {2}').format(number, total, message) if total > 1 else message
    items = [(f'{PROGRAM}: ', lead)]
    models = planned_by_words(found.get('models'))
    if models:
        items.append((INDENT, visible_line(models)))
    replaces = plan_replaces_words(found.get('replaces'))
    if replaces:
        items.append((INDENT, replaces))
    version = found.get('version')
    text = (documents or {}).get(version)
    if text is not None:
        # Translators: over a plan's text in a terminal, before its approval is asked; {0} is its version's number.
        heading = _('The plan, version {0}:').format(version)
    else:
        heading, text = _('The answer:'), found.get('answer') if isinstance(found.get('answer'), str) else ''
    if text.strip():
        items.append((INDENT, heading))
        items += [(INDENT, visible_line(line)) for line in text.strip().splitlines() if line.strip()]
    steps = plan_lines(found.get('plan'))
    if steps:
        items.append((INDENT, _('Plan:')))
        items += [(INDENT, visible_line(line)) for line in steps]
    for key, _option, words in choices(interrupt):
        items.append((INDENT, f'{key} = {words}'))
    return [line for lead_text, text in items for line in fitted(lead_text, text, width)]


def asked_questions(interrupt) -> Optional[list]:
    """The agent's questions an interrupt asks (`ask_user`, WP-290), each `{question, options, recommended?}`; None
    for another question."""
    from ..run_words import asked_questions as found
    return found(_facts(interrupt))


def recommended(asked: dict) -> int:
    """The index of the option an agent's question recommends, else 0: what Enter alone takes."""
    index, options = asked.get('recommended'), asked.get('options') or []
    return index if type(index) is int and 0 <= index < len(options) else 0


def asked_lines(asked: dict, number: int = 1, count: int = 1, width: int = WIDTH) -> list:
    """The lines of one of the agent's questions (WP-290): its words, then each option on a line of its own after its
    number, the recommended marked, its description on the line under it; fitted to `width` cells, each cleaned on one
    line."""
    text = one_line(asked.get('question') or '', MESSAGE_WIDTH)
    items = [(INDENT, _('Question {0} of {1}: {2}').format(number, count, text) if count > 1 else text)]
    marked = asked.get('recommended') if type(asked.get('recommended')) is int else None
    for place, option in enumerate(asked.get('options') or [], 1):
        option = option if isinstance(option, dict) else {}
        label = one_line(option.get('label') or '')
        if place - 1 == marked:
            label = _('{0} (recommended)').format(label)
        items.append((INDENT, f'{place} = {label}'))
        if option.get('description'):
            items.append((MORE, one_line(option['description'])))
    return [line for lead, text in items for line in fitted(lead, text, width)]


def asked_prompt(asked: dict) -> str:
    """The prompt of one of the agent's questions: the numbers, that any other line is words of the person's own, and
    the option Enter alone takes."""
    count = len(asked.get('options') or [])
    return _('Your answer [1-{0}, or your own words; Enter = {1}]: ').format(count, recommended(asked) + 1)


def _group_key(interrupt) -> Optional[tuple]:
    """What the questions answered together share (`asked_together.key`), None for one asked alone."""
    facts = _facts(interrupt)
    return asked_together.key(interrupt.get('reason'), facts, facts.get('options'))


def _numbers(given: str, most: int) -> list:
    """The numbers of a line that is numbers alone, from 1 to `most`, with spaces or commas between, in order and each once;
    none for any other line."""
    words = given.replace(',', ' ').split()
    if not all(word.isascii() and word.isdigit() and len(word) < 6 and 1 <= int(word) <= most for word in words):
        return []
    return sorted({int(word) for word in words})


def group_lines(together: list, calls: dict, number: int = 1, total: int = 1, width: int = WIDTH) -> list:
    """The lines that put several calls of one outside tool as one question (`asked_together`): the tool and its server once,
    then each call, numbered, with what it is for, what is put into it and its arguments; then the keys. Cleaned, cut and
    fitted as `question_lines` does."""
    facts = _facts(together[0])
    agent = facts.get('agent')
    message = one_line(asked_together.group_words(
        len(together), one_line(facts['serverTool'], VALUE_WIDTH), one_line(facts.get('server') or facts['serverId'],
                                                                        VALUE_WIDTH),
        one_line(agent.get('name') or '', VALUE_WIDTH) if isinstance(agent, dict) else None), MESSAGE_WIDTH)
    items = [(f'{PROGRAM}: ', _('Question {0} of {1}: {2}').format(number, total, message) if total > 1 else message)]
    if facts.get('tool'):
        items.append((INDENT, _('Tool: {0}').format(one_line(facts['tool']))))
    if facts.get('risk'):
        items.append((INDENT, _('Class: {0}').format(class_words(facts['risk']))))
    cut_any = False
    for place, interrupt in enumerate(together, 1):
        ours = _facts(interrupt)
        items.append((INDENT, f'{place}. {one_line(asked_together.call_words(ours))}'))
        items += [(BODY, one_line(line, MESSAGE_WIDTH)) for line in put_in_lines(ours)]
        call = calls.get(interrupt.get('toolCallId'))
        if call is not None:
            shown, cut = arguments_shown(call.get('arguments'))
            items.append((BODY, _('Arguments: {0}').format(shown)))
            cut_any = cut_any or cut
    if cut_any:
        items.append((INDENT, _('(Shortened: --trace shows the whole call.)')))
    for key, option, words in choices(together[0]):
        items.append((INDENT, f'{key} = {_("no, none of them") if option == REJECT_ONCE else words}'))
    items.append((INDENT, f'1-{len(together)} = ' + _('refuse the calls with these numbers, and allow the others once: 2 or '
                                                    '1 3')))
    return [line for lead, text in items for line in fitted(lead, text, width)]


def put_in_lines(facts: dict) -> list:
    """What is put into the call's text for its handles (WP-451), a line each, as the window's card says it."""
    if not facts.get('putIn'):
        return []
    from ..run_words import put_in
    return [line for line, _url in put_in(facts)]


def check_fact_words() -> str:
    """What a question about a recipe's check says of it (the executor's fact `check`, WP-231), in the window's words
    (`widgets.approval_card.check_fact_words`, which the command does not load)."""
    return _('The recipe’s check: Tureen runs it in the working folder once the model has answered, and the run '
             'completes only when it passes.')


def _os_question(interrupt, call: Optional[dict], number: int, total: int, width: int, height: Optional[int],
                 colour: bool) -> list:
    """`question_lines` for an OS tool's question (see there)."""
    facts = _facts(interrupt)
    words, notes = notes_of(interrupt)
    message = one_line(words, MESSAGE_WIDTH)
    lead = _('Question {0} of {1}: {2}').format(number, total, message) if total > 1 else message
    first = fitted(f'{PROGRAM}: ', lead, width)
    if facts.get('check') is True:  # a recipe's check (WP-231), as the window's card says it
        first += fitted(INDENT, check_fact_words(), width)
    tool = facts.get('tool') or (call or {}).get('name')
    if tool:
        first += fitted(INDENT, _('Tool: {0}').format(one_line(tool)), width)
    if facts.get('risk'):
        first += fitted(INDENT, _('Class: {0}').format(class_words(facts['risk'])), width)
    for line in put_in_lines(facts):
        first += fitted(INDENT, one_line(line, MESSAGE_WIDTH), width)
    if facts.get('alwaysAsk'):
        first += fitted(INDENT, _('Asked about every time: it can be allowed for this call only.'), width)
    keys = [line for key, _option, said in choices(interrupt) for line in fitted(INDENT, f'{key} = {said}', width)]
    after = note_lines(notes, width)
    if covers_folder(facts, facts.get('risk'), facts.get('options')):  # as the window's card says it
        after += fitted(INDENT, covers_folder_words(), width)
    head, _body, tail = os_lines(facts, call, width, None, colour)
    room = None
    if height is not None:  # the prompt's own line, the line that says how many more, and one to spare
        room = max(FEWEST_ROWS, height - len(first) - len(head) - len(tail) - len(after) - len(keys) - 3)
    head, body, tail = os_lines(facts, call, width, room, colour)
    return [*first, *head, *body, *tail, *after, *keys]


def form_lines(interrupt, number: int = 1, total: int = 1, width: int = WIDTH) -> list:
    """The lines that put a server's question to a person: the daemon's words, the server's as outside text, and the
    keys; fitted to `width` cells."""
    asked = _facts(interrupt).get(questions.KEY) or {}
    message = one_line(interrupt.get('message') or '', MESSAGE_WIDTH)
    lead = _('Question {0} of {1}: {2}').format(number, total, message) if total > 1 else message
    items = [(f'{PROGRAM}: ', lead)]
    if asked.get('words'):
        items.append((INDENT, _('The server’s words: {0}').format(one_line(asked['words'], questions.WORDS_MOST))))
    items += [(INDENT, f'{key} = {form_answer_words(action, True)}') for action, key in FORM_KEYS.items()]
    return [line for lead_text, text in items for line in fitted(lead_text, text, width)]


def form_answer_words(action: str, offered: bool = False) -> str:
    """A server's question's answer in words: as a key offers it, or as it was answered."""
    if action == questions.ACCEPT:
        return _('fill in the form and send it') if offered else _('sent, the form filled in')
    if action == questions.CANCEL:
        return _('cancel') if offered else _('cancelled')
    return _('decline') if offered else _('declined')


def field_items(name: str, field: dict, required: bool) -> list:
    """What is said of one field of a server's form before it is asked for: (lead, text) items, from outside cleaned
    and on one line."""
    title = one_line(field.get('title') or name, VALUE_WIDTH)
    items = [(INDENT, (_('{0} (required): {1}') if required else _('{0}: {1}')).format(title, form.kind_words(field)))]
    if field.get('description'):
        items.append((MORE, one_line(field['description'], MESSAGE_WIDTH)))
    for number, (_value, words) in enumerate(form.choices(field), 1):
        items.append((MORE, f'{number} = {one_line(words, VALUE_WIDTH)}'))
    if 'default' in field:
        given = ', '.join(field['default']) if isinstance(field['default'], list) else field['default']
        items.append((MORE, _('Enter alone gives {0}.').format(one_line(default_words(given), VALUE_WIDTH))))
    elif not required:
        items.append((MORE, _('Enter alone leaves it out.')))
    return items


def default_words(value) -> str:
    if isinstance(value, bool):
        return _('yes') if value else _('no')
    return str(value)


def prompt_line(offered: list, planned: bool = False) -> str:
    """The prompt's last line, the program's own: the keys, and what Enter alone answers; for the plan's question
    (`planned`), the keys alone, as Enter alone answers nothing."""
    keys = '/'.join(key for key, _option, _words in offered)
    if planned:
        return _('Your answer [{0}]: ').format(keys)
    default = next((key for key, option, _words in offered if option in SAYS_NO), None)
    return _('Your answer [{0}, Enter = {1}]: ').format(keys, default or _('no'))


class _Alone:
    """What a question asked outside a run waits on (`Terminal.ask_line`): nothing but a signal, which raises, ends
    the wait, and there is no run to turn."""
    wake = -1

    def __init__(self):
        self.over = threading.Event()

    def poll(self, seconds: float) -> bool:
        time.sleep(seconds)
        return False


class Terminal:
    """The approver on one terminal, open as `fd`: see the module. `output` is the command's, whose lock is held
    while the question is written."""

    def __init__(self, fd: int, output):
        self.fd, self.output = fd, output
        self.encoding = locale.getpreferredencoding(False) or 'utf-8'
        self._saved: Optional[list] = None

    def close(self):
        self.restore()
        if self.fd >= 0:
            os.close(self.fd)
            self.fd = -1

    def restore(self):
        """The terminal's modes as they were before it was asked on; not from the background, where setting them
        would stop the process (they are put back once it is in front again, or left to the job in front)."""
        if self._saved is None or self.fd < 0 or foreground(self.fd) != FRONT:
            return
        saved, self._saved = self._saved, None
        try:
            termios.tcsetattr(self.fd, termios.TCSANOW, saved)
        except (termios.error, OSError):
            pass

    def _line_mode(self) -> bool:
        """Canonical mode with echo and signals, a line break read as one and written as one, while asking: whether
        the terminal is in canonical mode now, read back."""
        try:
            now = termios.tcgetattr(self.fd)
        except (termios.error, OSError):
            return False
        wanted = list(now)
        wanted[6] = list(now[6])
        wanted[0] |= termios.ICRNL
        wanted[0] &= ~termios.INLCR & ~termios.IGNCR
        wanted[1] |= termios.OPOST | termios.ONLCR
        wanted[3] |= _LINE_FLAGS
        if wanted != now:
            if self._saved is None:
                self._saved = now
            try:
                termios.tcsetattr(self.fd, termios.TCSANOW, wanted)
            except (termios.error, OSError):
                pass
        try:
            return bool(termios.tcgetattr(self.fd)[3] & termios.ICANON)
        except (termios.error, OSError):
            return False

    def width(self) -> int:
        """The terminal's width in cells, as it says (TIOCGWINSZ); `WIDTH` when it does not."""
        try:
            return os.get_terminal_size(self.fd).columns or WIDTH
        except (OSError, ValueError):
            return WIDTH

    def height(self) -> int:
        """The terminal's height in rows, as it says (TIOCGWINSZ); `HEIGHT` when it does not."""
        try:
            return os.get_terminal_size(self.fd).lines or HEIGHT
        except (OSError, ValueError):
            return HEIGHT

    @staticmethod
    def colour() -> bool:
        """Whether a diff is coloured: the terminal is not `dumb` (`TERM`) and `NO_COLOR` is not set
        (no-color.org)."""
        return not os.environ.get('NO_COLOR') and os.environ.get('TERM', '') not in ('', 'dumb')

    def _write(self, text: str):
        data = text.encode(self.encoding, 'backslashreplace')
        try:
            with self.output.held():
                self._put(data)
        except TimeoutError:
            self._put(data)  # the output's lock is held by a stuck thread: the question is not kept from the person

    def _say(self, text: str):
        """A line of the program's own, fitted to the terminal's width."""
        self._write('\n'.join(fitted(f'{PROGRAM}: ', text, self.width())) + '\n')

    def _put(self, data: bytes):
        while data:
            try:
                data = data[os.write(self.fd, data):]
            except InterruptedError:
                continue
            except OSError:
                return  # the terminal went: the read says so

    def _flush_input(self):
        """What was typed and not read is dropped; not from the background, where it would stop the process."""
        if foreground(self.fd) != FRONT:
            return
        try:
            termios.tcflush(self.fd, termios.TCIFLUSH)
        except (termios.error, OSError):
            pass

    # Asking.

    def ask_line(self, items: list, prompt: str) -> Optional[str]:
        """A question of a command's own, outside a run (`collections delete`), by the rules a run's question is
        asked by: `items`, each (lead, text) fitted to the width (the caller cleaned what came from outside), then
        `prompt` after the input is flushed, and one line read, never by a blocking read. The line typed, without its
        line break; None at the end of input, for keys ended without Enter, and when the terminal went, cannot read a
        line or is not this process's to read. A signal raises from within (`files.interruptible`): the prompt's line
        is ended, what was typed dropped and the modes put back."""
        alone = _Alone()
        try:
            if self._in_front(alone) is not FRONT:
                return None
            if not self._line_mode():
                self._say(_('The terminal cannot be set to read a line, so nothing is asked and the answer is no.'))
                return None
            width = self.width()
            self._write('\n'.join(line for lead, text in items for line in fitted(lead, text, width)) + '\n')
            self._flush_input()
            self._write(prompt)
            line = self._read_line(alone)
        except BaseException:
            self._write('\n')
            self._flush_input()
            raise
        finally:
            self.restore()
        if line is None:
            self._write('\n')  # the end of input leaves the cursor on the prompt's line
        return line if isinstance(line, str) else None

    def answer(self, asked) -> Optional[list]:
        try:
            if self._in_front(asked) is not FRONT:
                return None
            if not self._line_mode():
                self._say(_('The terminal cannot be set to read a line, so nothing is asked and the answer is no.'))
                return None
            entries = []
            found = asked_together.groups(asked.interrupts, _group_key)
            for number, together in enumerate(found, 1):
                if len(together) > 1:
                    given = self._ask_group(asked, together, number, len(found))
                else:
                    entry = self._ask(asked, together[0], number, len(found))
                    given = None if entry is None else [entry]
                if given is None:
                    return None
                entries += given
            order = {interrupt['id']: place for place, interrupt in enumerate(asked.interrupts)}
            return sorted(entries, key=lambda entry: order[entry['interruptId']])
        finally:
            self.restore()

    def plan(self, asked, item) -> bool:
        try:
            if foreground(self.fd) != FRONT or not self._line_mode():
                return False
            self._say(_('Use the ChatGPT plan for this command?'))
            self._say(_('Host') + ' — ' + visible_line(item['hostName']))
            self._say(_('Model') + ' — ' + visible_line(item['model']))
            self._say(_('Plan limits apply. OpenAI may use credits. Tureen’s dollar budget cannot limit this use.'))
            return self._yes(asked, _('Allow for This Run')) is True and foreground(self.fd) == FRONT
        finally:
            self.restore()

    def _in_front(self, asked):
        """Wait, without touching the terminal, while this process is in the background there: `FRONT` once it is in
        front, `_OVER` once the answer is no longer wanted, `_GONE` when the terminal went."""
        while True:
            if asked.over.is_set():
                return _OVER
            where = foreground(self.fd)
            if where == FRONT:
                return FRONT
            if where == GONE:
                return _GONE
            if asked.poll(POLL_SECONDS):
                return _OVER

    def _ask_group(self, asked, together: list, number: int, total: int) -> Optional[list]:
        """Calls answered together, asked as one question: an entry for each, or None once the answer is no longer wanted or
        the terminal went."""
        if self._in_front(asked) is not FRONT:
            return None
        self._write('\n'.join(group_lines(together, asked.calls, number, total, self.width())) + '\n')
        offered = choices(together[0])
        prompt = prompt_line([*offered, (f'1-{len(together)}', '', '')])
        option = REJECT_ONCE
        refused: list = []
        for _try in range(TRIES):
            line = self._line(asked, prompt)
            if line is _OVER or line is _GONE:
                return None
            if line is None:
                break
            if line is not _PART:
                assert isinstance(line, str)
                given = line.strip().lower()
                if not given:
                    break
                found = next((each for key, each, _words in offered if key == given), None)
                if found is not None:
                    option = found
                    break
                numbers = _numbers(given, len(together))
                if numbers:
                    option, refused = (ALLOW_ONCE, numbers) if len(numbers) < len(together) else (REJECT_ONCE, [])
                    break
            self._say(_('Answer with one of {0}.').format(
                ', '.join([*(key for key, _option, _words in offered), f'1-{len(together)}'])))
        else:
            self._say(_('No answer was understood, so the answer is no.'))
        words = (_('yes, but not {0}').format(', '.join(str(each) for each in refused)) if refused
                 else _('no') if option == REJECT_ONCE else _option_words(option, _facts(together[0])))
        self._say(_('Answered: {0}.').format(words))
        ids = [interrupt['id'] for interrupt in together]
        made = asked_together.entries(ids, [ids[each - 1] for each in refused], option)
        return [ev.resume_entry(each, payload={'optionId': made[each]}) for each in ids]

    def _ask(self, asked, interrupt, number: int, total: int) -> Optional[dict]:
        """One question asked and answered: its resume entry, or None once the answer is no longer wanted or the
        terminal went."""
        if interrupt.get('reason') == ev.ELICITATION:
            return self._ask_form(asked, interrupt, number, total)
        if asked_questions(interrupt) is not None:
            return self._ask_questions(asked, interrupt, number, total)
        offered = choices(interrupt)
        say_no = next((option for _key, option, _words in offered if option in SAYS_NO), None)
        # The plan's question (WP-285): Enter alone is asked again and the end of input leaves it unanswered, never
        # Stop nor Approve, so that a stray Enter neither throws the run's work away nor lets it change anything.
        plan = _facts(interrupt).get(PLAN_KEY)
        planned = isinstance(plan, dict)
        # The version of the plan document the answer is for (WP-331).
        version = {'version': plan['version']} if isinstance(plan, dict) and type(plan.get('version')) is int else {}
        if planned:
            say_no = None
        if self._in_front(asked) is not FRONT:
            return None
        if written_skill(_facts(interrupt)) is not None:
            return self._ask_skill(asked, interrupt, number, total)
        lines = question_lines(interrupt, asked.calls.get(interrupt.get('toolCallId')), number, total, self.width(),
                               self.height(), self.colour(), asked.documents)
        if not offered:
            self._write('\n'.join(lines) + '\n')
            self._say(_('This question cannot be answered on a terminal, so it is answered no.'))
            return ev.resume_entry(interrupt['id'], ev.CANCELLED)
        self._write('\n'.join(lines) + '\n')
        chosen: Optional[str] = None
        for _try in range(TRIES):
            line = self._in_front(asked)
            if line is FRONT:
                self._flush_input()
                self._write(prompt_line(offered, planned))
                line = self._read_line(asked)
            if line is _OVER or line is _GONE:
                self._over(asked, line)
                return None
            if line is None:
                self._write('\n')  # the end of input leaves the cursor on the prompt's line
                chosen = say_no
                break
            if line is not _PART:
                assert isinstance(line, str)
                given = line.strip().lower()
                if not given and not planned:
                    chosen = say_no
                    break
                found = next((option for key, option, _words in offered if key == given), None)
                if found is not None:
                    chosen = found
                    break
            self._say(_('Answer with one of {0}.').format(', '.join(key for key, _option, _words in offered)))
        else:
            self._say(_('No answer was understood, so the answer is no.'))
            chosen = say_no
        if planned and chosen is None:
            self._say(_('The plan was not answered.'))
            return ev.resume_entry(interrupt['id'], ev.CANCELLED)
        words = next((words for _key, option, words in offered if option == chosen), _('no'))
        self._say(_('Answered: {0}.').format(words))
        if chosen is None:
            return ev.resume_entry(interrupt['id'], ev.CANCELLED)
        if chosen == PLAN_REVISE:
            # The words to send back, a line read after the key; none is sent back without words.
            line = self._line(asked, _('What to change: '))
            if line is _OVER or line is _GONE:
                return None
            said = line.strip() if isinstance(line, str) else ''
            return ev.resume_entry(interrupt['id'], payload={'optionId': chosen, **version,
                                                             **({'message': said} if said else {})})
        if planned:
            return ev.resume_entry(interrupt['id'], payload={'optionId': chosen, **version})
        return self._ticked(asked, interrupt, chosen)

    def _ticked(self, asked, interrupt, chosen: str) -> Optional[dict]:
        """The resume entry of the option `chosen`: where the question has boxes (WP-312) and it was a yes, each is asked about,
        and no is what Enter alone says. None once the answer is no longer wanted or the terminal went."""
        boxes = boxes_of(_facts(interrupt))
        if not boxes:
            return ev.resume_entry(interrupt['id'], payload={'optionId': chosen})
        ticked = []
        for box in boxes if chosen not in SAYS_NO else ():
            if box['id'] == SCRIPTS_BOX and written_skill(_facts(interrupt)) is not None:
                words = _('Let its scripts run?')
            else:
                words = visible_line(str(box.get('label') or box['id'])).removesuffix('?') + '?'
            yes = self._yes(asked, words)
            if yes is None:
                return None
            if yes:
                ticked.append(box['id'])
        return ev.resume_entry(interrupt['id'], payload={'optionId': chosen, 'ticked': ticked})

    def _yes(self, asked, words: str) -> Optional[bool]:
        """A question of yes or no, where Enter alone, the end of input and a line never understood are no; None once the answer is
        no longer wanted or the terminal went."""
        for _try in range(TRIES):
            line = self._line(asked, f'{words} [y/N] ')  # the letters are never translated
            if line is _OVER or line is _GONE:
                return None
            given = line.strip().lower() if isinstance(line, str) and line is not _PART else None
            if line is None or given in ('', 'n', 'no'):
                return False
            if given in ('y', 'yes'):
                return True
            self._say(_('Answer with one of {0}.').format('y, n'))
        self._say(_('No answer was understood, so the answer is no.'))
        return False

    def _ask_skill(self, asked, interrupt, number: int, total: int) -> Optional[dict]:
        """Whether a skill the agent wrote is installed (WP-312): the whole of it first (`skill_imports.draw_written`), its texts by
        its call's arguments, then yes or no, and then its scripts. Where its texts cannot be shown the answer is no."""
        from .skill_imports import Page, draw_written
        facts, width = _facts(interrupt), self.width()
        message = visible_line(str(interrupt.get('message') or ''))
        lead = _('Question {0} of {1}: {2}').format(number, total, message) if total > 1 else message
        page = Page(width=width)
        whole = draw_written(page, written_skill(facts) or {}, _arguments_of(
            asked.calls.get(interrupt.get('toolCallId'))))
        self._write(clean('\n'.join([*fitted(f'{PROGRAM}: ', lead, width), *page.lines, ''])) + '\n')
        if not whole:
            self._say(_('What the agent wrote cannot be shown here, so it is answered no.'))
            return ev.resume_entry(interrupt['id'], payload={'optionId': REJECT_ONCE})
        yes = self._yes(asked, _('Install it?'))
        if yes is None:
            return None
        if not yes:
            self._say(_('Answered: {0}.').format(_('no')))
            return ev.resume_entry(interrupt['id'], payload={'optionId': REJECT_ONCE})
        self._say(_('Answered: {0}.').format(_('yes, once')))
        return self._ticked(asked, interrupt, ALLOW_ONCE)

    def _line(self, asked, prompt: str):
        """The prompt, after the input is flushed, and a line read (`_read_line`); `_OVER` or `_GONE` once the
        answer is no longer wanted (said, `_over`) or the terminal went."""
        line = self._in_front(asked)
        if line is FRONT:
            self._flush_input()
            self._write(prompt)
            line = self._read_line(asked)
        if line is _OVER or line is _GONE:
            self._over(asked, line)
        elif line is None:
            self._write('\n')  # the end of input leaves the cursor on the prompt's line
        return line

    def _ask_questions(self, asked, interrupt, number: int, total: int) -> Optional[dict]:
        """The agent's questions (WP-290, see the module), one after another: its resume entry, `{answers}` with an
        option's label or the person's words for each; `cancelled` at the end of input, or where a line was never
        understood; None once the answer is no longer wanted or the terminal went."""
        listed = asked_questions(interrupt) or []
        if self._in_front(asked) is not FRONT:
            return None
        message = one_line(interrupt.get('message') or '', MESSAGE_WIDTH)
        lead = _('Question {0} of {1}: {2}').format(number, total, message) if total > 1 else message
        self._write('\n'.join(fitted(f'{PROGRAM}: ', lead, self.width())) + '\n')
        answers = []
        for place, one in enumerate(listed, 1):
            labels = [option.get('label') for option in one.get('options') or [] if isinstance(option, dict)]
            self._write('\n'.join(asked_lines(one, place, len(listed), self.width())) + '\n')
            answer: Optional[dict] = None
            for _try in range(TRIES):
                line = self._line(asked, asked_prompt(one))
                if line is _OVER or line is _GONE:
                    return None
                if line is None:
                    self._say(_('The questions were not answered.'))
                    return ev.resume_entry(interrupt['id'], ev.CANCELLED)
                if not isinstance(line, str):
                    continue  # ended without Enter: asked again
                given = line.strip()
                if not given:
                    answer = {'label': labels[recommended(one)]}
                elif given.isdigit() and 1 <= int(given) <= len(labels):
                    answer = {'label': labels[int(given) - 1]}
                else:
                    answer = {'words': given[:WORDS_CHARS]}
                break
            if answer is None:
                self._say(_('The questions were not answered.'))
                return ev.resume_entry(interrupt['id'], ev.CANCELLED)
            self._say(_('Answered: {0}.').format(one_line(answer.get('label') or answer.get('words') or '')))
            answers.append(answer)
        return ev.resume_entry(interrupt['id'], payload={'answers': answers})

    def _ask_form(self, asked, interrupt, number: int, total: int) -> Optional[dict]:
        """A server's question (see the module): its resume entry, or None once the answer is no longer wanted."""
        if self._in_front(asked) is not FRONT:
            return None
        self._write('\n'.join(form_lines(interrupt, number, total, self.width())) + '\n')
        keys = {key: action for action, key in FORM_KEYS.items()}
        prompt = _('Your answer [{0}, Enter = {1}]: ').format('/'.join(keys), FORM_KEYS[questions.DECLINE])
        action = questions.DECLINE
        for _try in range(TRIES):
            line = self._line(asked, prompt)
            if line is _OVER or line is _GONE:
                return None
            if line is None or isinstance(line, str) and not line.strip():
                break
            if isinstance(line, str) and line.strip().lower() in keys:
                action = keys[line.strip().lower()]
                break
            self._say(_('Answer with one of {0}.').format(', '.join(keys)))
        content: Optional[dict] = None
        if action == questions.ACCEPT:
            schema = (_facts(interrupt).get(questions.KEY) or {}).get('requestedSchema') or {}
            content = self._fill(asked, schema)
            if content is _OVER:
                return None
            if content is None:
                action = questions.DECLINE
        self._say(_('Answered: {0}.').format(form_answer_words(action)))
        payload: dict = {'action': action}
        if content is not None:
            payload['content'] = content
        return ev.resume_entry(interrupt['id'], payload=payload)

    def _fill(self, asked, schema: dict):
        """The form filled in, field by field, and checked against `schema`; None when it was not (said), `_OVER`
        once the answer is no longer wanted."""
        required = schema.get('required') or ()
        content: dict = {}
        for name, field in (schema.get('properties') or {}).items():
            width = self.width()
            self._write('\n'.join(line for lead, text in field_items(name, field, name in required)
                                  for line in fitted(lead, text, width)) + '\n')
            for _try in range(TRIES):
                line = self._line(asked, f'{one_line(field.get("title") or name, VALUE_WIDTH)}: ')
                if line is _OVER or line is _GONE:
                    return _OVER
                if line is None:
                    return None
                if not isinstance(line, str):
                    continue
                value, why = form.value_of(line, field, name in required)
                if why is None:
                    if value is not form.SKIP:
                        content[name] = value
                    break
                self._say(why)
            else:
                self._say(_('No answer was understood, so the question is declined.'))
                return None
        wrong = questions.misfit(content, schema)
        if wrong is not None:
            self._say(_('The form as filled in does not fit what the server asked for, so the question is declined: '
                        '{0}').format(one_line(wrong, MESSAGE_WIDTH)))
            return None
        return content

    def _over(self, asked, why):
        """The answer is no longer wanted (`why` is `_OVER`), or the terminal went (`_GONE`): the prompt's line
        ended, why said when it is the question's own, and what was typed meanwhile dropped, so that it does not
        reach the shell."""
        if why is _GONE:
            return
        from . import runner
        reason = asked.why()
        said = {runner.OVER_ANSWERED: _('The question was answered elsewhere.'),
                runner.OVER_EXPIRED: _('The question expired.')}.get(reason)
        self._write('\n')
        if said:
            self._say(said)
        self._flush_input()

    def _read_line(self, asked):
        """A line the person typed, without its line break; None at the end of input; `_PART` for what was ended
        without a line break (Ctrl+D after some keys), which answers nothing; `_OVER` once the answer is no longer
        wanted, `_GONE` when the terminal went."""
        while True:
            where = self._in_front(asked)
            if where is not FRONT:
                return where
            watched = [self.fd] + ([asked.wake] if asked.wake >= 0 else [])
            try:
                ready = select.select(watched, [], [], POLL_SECONDS)[0]
            except InterruptedError:
                ready = []
            except (OSError, ValueError):
                return _GONE
            if asked.poll(0.0):
                return _OVER
            if self.fd not in ready or foreground(self.fd) != FRONT:
                continue  # nothing typed; or put in the background meanwhile: not read from there
            try:
                piece = os.read(self.fd, 4096)
            except InterruptedError:
                continue
            except OSError:
                return _GONE
            if not piece:
                return None
            # A read in canonical mode gives one line: with its line break, or without one when the person ended it
            # with Ctrl+D, whose line is then ended here, and which is no answer.
            if not piece.endswith(b'\n'):
                self._write('\n')
                return _PART
            return piece.decode(self.encoding, 'replace')[:-1]
