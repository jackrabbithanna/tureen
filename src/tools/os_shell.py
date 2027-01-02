"""Tureen's tool that runs a command (step 7, WP-177): `shell`, of the source `os` beside the file tools, of the
`execute` class. Headless. Registered with them, listed only for a run with a working folder, never offered to an
outside MCP client: a call the user types reaches it, and tests.

**Where it runs** is the mode the daemon decided as it started (`Engine.containment`, `tools.contain.decide`): contained,
in the bubblewrap profile (`contain.form`) with the working folder's network switch, the home folder hidden as the
global `agent.hide_home` says now (read from the store at each command, never a run's copy) and the folder's confirmed
bind-backs; in "ask by rule", the command itself through `sh -c` (`runner.PLAIN`). In the Flatpak (`no_shell`), and
where nothing decided the mode (an engine with no daemon around it), no command runs, and the words say why: an
undecided mode is never taken as contained. A command runs in the run's working folder, which must be a granted
folder; with none, it is refused in words. A folder the profile cannot hold (`contain.Refused`) is refused in its
words.

**Who asks** is the policy's (`policy.check`), from the call's risk: the command line, whether it is contained, and
whether it has the network (contained, the folder's switch; not contained, always), with the working folder as where.
Not contained, a command that the unasked list or a prefix rule could let through is looked at first: each word of
each of its pieces after the program (`commands.parse`'s pieces; an option's value after `=`) is taken as a path
against the working folder, `~` as the home folder, and resolved (`tools.paths`); one that lies outside the run's
folders, is protected (`.git`, Tureen's own) or names a file that holds secrets (`tools.os.secret`, with the user's
patterns) marks the call asked every time (`Risk.ask_every`), and so does a word that cannot be checked (`~name`, an
option word holding a path with no `=`, a path that is not text). A word that names no file (`hello`, `-n`, `+%F`)
resolves inside and changes nothing. A line the parser does not take apart (a redirection, a substitution …) is never
let through unasked by the list or a rule, so nothing is looked for in it.

**The question** says where the command would run (`preview`: the fact `where`, in English as the record keeps it, and
the words a person reads) and its time limit (`seconds`, `runner.limit`, as the run would give it), and for one not contained that it may not be fully stoppable (decision 3); for one asked
every time, the word that made it so, and for a file that holds secrets the model and host what it prints goes to.

**The result** is the runner's (`Ran.words`): how it ended, where it ran, for how long, and the end of its output,
the whole kept as `text#n` (the result's artifact), and the result says how the run reads it. A command that did not
end with exit code 0, or that was ended at its time limit or by a stop, is an error result with its output attached (the plan's tools
section); `ToolResult.facts` keeps `where`, `contained`, `network`, `exitCode`, `signal`, `timedOut`, `cancelled`,
`stoppable`, the processes `left` and how many files were `covered`. Not contained, the result says a command may not be fully stoppable. Its time is
`runner.limit` of the run's settings and the call's `timeout`; its environment the runner's (`runner.environment`)
with the folder's own values, a secret one read from the keyring and replaced in the output.

**The network rules** (WP-192): contained, with the folder's network on, the command runs under the Landlock rules
`contain.network_rules` gives from the kernel's ABI the daemon found (`Check.landlock`), the run's
`agent.network_ports` and an interpreter outside the run's folders, the home folder and Tureen's own. The question's
words and its fact `where` say what they hold (`contain.local_services`, `contain.network_where`), and so does the
result's `where`, naming once the ports it may connect to. Where they could not be put on, the launcher ran nothing
(`contain.failed_closed`), and the result, an error of code `NO_RULES`, says so.

**Files that may hold secrets** (WP-191): contained, those the profile covers (`contain.prepared`, the run's
`agent.guarded_files` beside Tureen's patterns, each granted folder's own switch) are counted in the question (a note
of kind `info`, from a walk made for the question alone, left out where the walk is refused) and in the result: the
fact `covered`, and a sentence for the model that says how many, that opening one fails, that `read` asks for one,
and the first `COVERED_NAMED` by name, from the working folder (names only: a listing shows them anyway, and the
model is kept from taking an empty `.env` for the real one). Not contained, nothing is covered; a command that names
one asks every time, as above, and the mode's words say commands can read them (`contain.readable`).

**Git** (WP-178): a command line that runs a git which may change a repository (`commands.git_refused`) is refused
in words that name the git tool, contained or not, typed or not; one that only reads it runs as any command. After
every command, contained or not, the repositories of the run's folders are looked at again (`git.Watch`: its "before"
taken once the command holds its folder, the runner's `started`): what could make git run a program that was not
there before is said in the result, in English, and kept with the granted folder (`agent_folders.hold_git`, through
`submit`), and the git tool refuses the folder until the user has had it looked at again. A folder that could not be
checked is said and nothing is held; an error in the check is logged and leaves the result as it was.

**A skill's files** (step 13, WP-301): in a run that has a list of skills (`ToolContext.skill_scripts`), a command that
names a path of a skill whose scripts may not run (not loaded, not allowed by the person, changed since …) is refused in
words that say which and what to do instead (`_skills`), contained or not, typed or not, before any rule, when it is
checked and again as it starts; reading a file of it is refused alike, and the words name the tool that reads one. A path
that ends inside the run's own folders is the run's matter, a skill's or not, and none is refused. Where a skill's
scripts may run, nothing else changes: its path is one outside the run's folders and is asked about as any. The question,
the result and the card say whose file it is (`Risk.script`), the question offers no answer that lasts (`policy`), and
it keeps the file's text as it is then (`_script_facts`), never read again for an answered one. **This goes by the
command's words and is no boundary:** each word of each command the line runs is looked at, the program's too, those given to `sh -c`, `eval` and `find -exec` with
them, an option's value after `=`, and, of a line the parser does not take apart, the words as well as they are made
out, a heredoc's body among them (text that only mentions a skill's path is refused). Not found is a path a
shell or a program makes: from a variable, a glob, a substitution or a file's text
(`sh -c "$(cat x)"`), after a `cd` to a folder above, in an assignment, joined to an option (`-f/x`) or after another
mark (`if=/x`). What a sandbox shows a command is what holds it.
**In a sandbox** (`_shown`), of whatever form, a command sees of the skills kept outside the project only those the run's
agent has loaded and whose scripts may run, read-only, asked anew as it starts: `contain.MOST_SKILLS` at most in this
computer's, in the Flatpak's as many as its ten folders leave room for, the first loaded first. A loaded skill of the run's
project is one of them where it lies above the run's folders (WP-302). One that lies in the run's folders is seen there. A command that names one that is not shown is refused in words. A folder of the run that is or lies
in a folder of skills (`paths.in_skills`) is read-only to a command, and so is every such folder in a writable one
(`contain.scan`); in the Flatpak's own sandbox the whole `.agents`, `.claude` or `.codex` that holds one is, so that it
costs one of the ten folders and cannot be moved aside. The result names what was read-only for that. The `command` tool needs nothing of this: it starts no
command, and what it waits for, reads, stops or sends input to was checked as `shell` started it.

**In the Flatpak** (WP-185), contained means the Flatpak's own sandbox (`contain.Check.kind`, `tools.portal`): the
command is started through the Flatpak portal, in the workspace or a folder Tureen sees through a filesystem
permission (WP-186, `flatpak.place`); a working folder chosen in the file dialog, which that sandbox cannot be given,
is refused in words that say what would let commands run there (`dialog_refused`), and a further folder of the file
dialog is not shown to the command, which its question says. Each folder shown is writable (read-only for a
`read_only` grant, a filesystem permission given read-only among them, `agent_folders`), with its `.git` folders and
folders of linked files read-only (`contain.scan`'s walk; a Unix socket in it, which
the portal cannot cover, refuses the command), the network whole or not at all by the folder's switch (no Landlock
there: the question and the result say a command reaches everything this computer can), and only the runtime's
programs. Nothing that may hold secrets is covered there: the portal cannot hide a file inside a folder it shows.

**With host access** (WP-187), contained means this computer's bubblewrap with the profile, started through the
guarded `tools.host.start` (`host.prepared`, `host.run`): the folders, the files that may hold secrets, the network
rules and the result as natively, the home folder always hidden, the walk made through the folders as Tureen sees them,
and a folder of the file dialog given at its real place (its question says Tureen checks it only through the dialog's
view of it) only where `host.dialog_fault` finds nothing: else it is as without host access, the working folder
refused in words (`host.dialog_refused`) and a further one not shown, which its question says. A folder bound back
that Tureen cannot see from the Flatpak is not given to the command, which its question says (`host.seeable`).

The runner starts every command on a thread of the command's own that lives as long as it does (WP-266): bubblewrap's
`--die-with-parent` is tied to the thread that started it, so a command the call's thread started would end with that
thread. When the executor gives a call up at a stop, the runner still ends the command.

**Kept running** (step 10, WP-266): in a run whose tools have `command` on (`ToolContext.commands`), a command still
running at its time limit is not ended: the call returns with its handle (`tools.running`), how long it has run and its
output so far (`runner.Ran.running`), the result not an error, its facts `running` and `handle` beside the usual; its
folder's turn is given back, and the repositories are looked at as after any command, then again once it has ended,
whoever asked or not, from what the first look saw (`git.Watch.again`). `stdin` keeps its input open as a pipe, for
the `command` tool's `send` (refused in words in a run without that tool); every form gives one. In any other call
(typed, a run with `command` off, the git tool, a recipe's check) a command is ended at its limit as before.

**`command`** (`Command`, the source `os`, listed beside `shell` and offered where it is) works with a kept command by
its handle, the calling agent's own alone: `wait` until it ends or `seconds` pass (a wait that only waited is marked
`tools.types.WAITING`), `read` what it wrote since the last look, `send` text to its input (at most
`runner.INPUT_BYTES`, given up after `runner.SEND_SECONDS`), `stop` it. An ending is reported once, as `shell`'s
result, the whole output kept as `text#n`, and the handle is gone. `wait`, `read` and `stop` are of the class `read`
and never asked about (`Risk.unasked`); `send` is of the class `execute`: contained, decided as a command contained in
its folder is; not contained, asked about every time, since its input is no command line the lists or the rules can
judge and the program that reads it may do with it whatever a command could.

Words a model reads are English and not translated; a question's words are."""
import codecs
import logging
import os
import posixpath
import stat
import time
from dataclasses import replace
from gettext import gettext as _, ngettext
from typing import Any, Callable, Iterable, Optional

from .. import flatpak
from ..cli.output import clean
from ..engine.peer import ForRun
from ..knowledge import image_mime
from ..settings_registry import HIDE_HOME, NETWORK_PORTS
from . import commands, contain, host, paths, portal, runner, running
from . import git as git_tool
from . import os as reading
from .types import (EXECUTE, INFO, READ, SENT, WAITING, WHERE, Preview, Risk, Script, Tool, ToolContext, ToolError,
                    ToolResult, note)

log = logging.getLogger(__name__)

SOURCE = reading.SOURCE

# What makes a call asked every time (`_named`): a word outside the folders, protected, naming a file that holds
# secrets, or one that cannot be checked.
OUTSIDE, PROTECTED, SECRET, UNSURE = 'outside', 'protected', 'secret', 'unsure'
# What the result says of a command that was not contained (decision 3).
NOT_STOPPABLE = ('It was not contained: a command outside the sandbox may not be fully stoppable, and programs it '
                 'starts can outlive it.')
# How much of a skill's script its question keeps, in bytes (WP-301).
SCRIPT_BYTES = 32 * 1024
# How many of the files and folders covered for holding secrets the model is told by name (WP-191).
COVERED_NAMED = 5
# A result's code where the network rules could not be put on and nothing ran (WP-192).
NO_RULES = 'no_network_rules'
# While the run plans first (step 12, WP-285): what a contained command's result ends with, and the refusal of a call
# that would keep a command's input open past it. Words a model reads, in English.
READ_ONLY_WHILE_PLANNING = 'The run\'s folders were read-only to this command: the plan is not approved yet.'
# What a contained command's result says of what was read-only to it for the skills in it (WP-301).
READ_ONLY_SKILLS = ('Read-only to this command, since each is, holds or lies in a folder of skills, which no command may '
                    'change: {folders}.')
NOT_KEPT_WHILE_PLANNING = ('No command is kept running while the plan is not approved, so stdin cannot keep its input '
                           'open: the command was not run. Run it without stdin.')


def _working(ctx: ToolContext) -> tuple:
    """(the run's folders, its working folder), or ToolError in words for a run with none. While the run plans first
    (`ToolContext.planning`, WP-285), every folder it may reach is held read-only, as a folder granted read-only is."""
    folders = ctx.folders if ctx.folders is not None else paths.Folders()
    if ctx.planning:
        folders = replace(folders, granted=tuple(replace(grant, trust=paths.TRUST[0]) for grant in folders.granted))
    if folders.working is None:
        raise ToolError('A command runs in the run\'s working folder, and this run has none, so no command can run. '
                        'The run must be given a working folder.')
    return folders, folders.working


def _unready(mode: Any) -> Optional[str]:
    """Why no command can run in `mode` (the daemon's `contain.Check`, or None), in words; None where one can."""
    if mode is None:
        return ('No command can run here: whether commands run in a sandbox has not been decided, as the daemon '
                'decides it when it starts, and a command is never run as if it were contained.')
    if getattr(mode, 'mode', None) == contain.NO_SHELL and getattr(mode, 'kind', None) == contain.FLATPAK_SANDBOX:
        return ('No command can run here: Tureen runs as a Flatpak, and the Flatpak\'s sandbox for commands did not '
                f'start ({getattr(mode, "cause", None)}: {getattr(mode, "detail", "") or "no detail"}), so there is no '
                'shell. The file tools still work.')
    if getattr(mode, 'mode', None) == contain.NO_SHELL:
        return ('No command can run here: Tureen runs as a Flatpak, where it cannot start its sandbox for commands, '
                'so there is no shell. The file tools still work.')
    if getattr(mode, 'mode', None) not in (contain.CONTAINED, contain.ASK_BY_RULE):
        return 'No command can run here: the mode commands are in is not one Tureen knows.'
    return None


def _operand(word: str, home: str) -> tuple:
    """(the path a word of a piece may name, or None for none; whether it cannot be checked)."""
    if word in ('-', '--'):
        return None, False
    if word.startswith('-'):
        name, has_value, value = word.partition('=')
        if not has_value:
            return None, any(mark in name for mark in ('/', '~'))  # `-f/etc/x`: a value the reader cannot part
        word = value
        if not word:
            return None, False
    if word.startswith('~'):
        if word != '~' and not word.startswith('~/'):
            return None, True  # another user's home folder
        word = home + word[1:]
    return word, False


def _named(command: str, ctx: ToolContext) -> Optional[tuple]:
    """(why the call is asked every time, the word or path that made it so) for the first such word of a command
    line's pieces; None when none (see the module)."""
    line = commands.parse(command)
    if line.unknown:
        return None
    folders = ctx.folders if ctx.folders is not None else paths.Folders()
    home = paths.home_folder()
    extra = reading._added(ctx)
    for words in line.pieces:
        for word in words[1:]:
            path, unsure = _operand(word, home)
            if unsure:
                return UNSURE, word
            if path is None:
                continue
            try:
                os.fsencode(path)
                where = folders.where(path)
            except (paths.PathError, UnicodeEncodeError, ValueError):
                return UNSURE, word
            if where.protected is not None:
                return PROTECTED, where.path
            if not where.inside:
                return OUTSIDE, where.path
            given = posixpath.normpath(posixpath.join(folders.working or '/', path))
            if reading.secret(where.path, extra) or reading.secret(given, extra):
                return SECRET, where.path
    return None


def _skills_named(command: str, ctx: ToolContext) -> list:
    """What a command names of the run's skills, each (the path as given, `agent.skill_scripts.In`), all of skills whose
    scripts may run; ToolError, in words, where it names a path of one whose scripts may not (see the module). Nothing is
    looked at in a run with no list."""
    if ctx.skill_scripts is None:
        return []
    folders = ctx.folders if ctx.folders is not None else paths.Folders()
    working = folders.working or '/'
    home = paths.home_folder()
    named: dict = {}  # each word that may be a path, by the path it is from the working folder
    for word, first, literal in commands.words(commands.parse(command)):
        if first and '/' not in word or not literal and any(mark in word for mark in '$`*?[{'):
            continue
        path, _unsure = _operand(word, home)
        try:
            if path is None or b'\0' in os.fsencode(path):
                continue
        except UnicodeEncodeError:
            continue
        whole = posixpath.join(working, path)
        # A word that is no path (`hello`) names nothing, wherever the command works.
        if '/' in path or os.path.lexists(paths.seen(whole)):
            named.setdefault(whole, path)
    if not named:
        return []
    found = [(path, one) for path, one in zip(named.values(), ctx.skill_scripts(
        list(named), lambda real: folders.where(real).inside)) if one is not None]
    for _path, one in found:
        if one.why is not None:
            raise ToolError(one.words)
    return found


def _skills(command: str, ctx: ToolContext) -> Optional[Script]:
    """The mark of a command that names a skill of the run's whose scripts may run, None for nothing; ToolError as
    `_skills_named` has it."""
    found = _skills_named(command, ctx)
    free = [(path, one) for path, one in found if one.free]
    if not free:
        return None
    path, one = min(free, key=lambda item: (not item[1].script, not item[1].file))
    others = {other.real for _path, other in free if other.file} - {one.real}
    return Script(one.skill, clean(path), one.real if one.file else None, one.script, len(others))


def _shown(ctx: ToolContext, folders: paths.Folders, places: tuple, found: list, most: int, why: str,
           away: Iterable[str] = ()) -> tuple:
    """The real folders of the skills a contained command is shown (see the module), at most `most`, none under the
    folders `away`, which are not the sandbox's own; ToolError, in words, where the command names (`found`,
    `_skills_named`'s) one that is not among them: `why` where that is for want of room."""
    if ctx.skill_scripts is None:
        return ()
    left = {}
    tops: list = []
    seen = set()
    for name, top in ctx.skill_scripts.shown():
        if folders.where(top).inside:
            seen.add(name)  # the run's own matter, seen in its folder
        elif (contain.skill_fault(top, folders, paths.home_folder(), places)
              or any(paths.within(top, path) for path in away)):
            left[name] = 'kept'
        elif len(tops) >= most:
            left[name] = why
        else:
            seen.add(name)
            tops.append(top)
    for _path, one in found:
        if one.skill not in seen and not one.built_in:
            raise ToolError(ctx.skill_scripts.unshown(left.get(one.skill, 'noTime'), one.skill, most))
    return tuple(tops)


def _unwritten(folders: paths.Folders, places: tuple) -> paths.Folders:
    """The run's `folders` with each that is or lies in a folder of skills read-only, as a command is given them."""
    return replace(folders, granted=tuple(
        replace(grant, trust=paths.TRUST[0]) if paths.in_skills(grant.path, places) else grant
        for grant in folders.granted))


def _unwritten_words(folders: paths.Folders, places: tuple, skills: Iterable[str]) -> list:
    """The line that names what a command could not write for the skills in it: the writable ones of the run's `folders`
    `_unwritten` changed, and the folders of `skills`, which the Flatpak's own sandbox alone gives (there a whole
    `.agents` is read-only, which the tool's description does not say; in this computer's sandbox the folders of skills
    found are read-only as `.git` is, said once in the description and in no result); none that lies in another named."""
    held = contain._tops([*skills, *(grant.path for grant in folders.granted if grant.trust != paths.TRUST[0]
                                     and paths.in_skills(grant.path, places))])
    more = f' and {len(held) - COVERED_NAMED} more' if len(held) > COVERED_NAMED else ''
    return [READ_ONLY_SKILLS.format(folders=', '.join(map(clean, held[:COVERED_NAMED])) + more)] if held else []


def _script_facts(script: Optional[Script], ctx: ToolContext) -> dict:
    """The text of the skill's file a question is about, as it is now: `scriptText`, its first `SCRIPT_BYTES` cleaned as `read`
    cleans, and `scriptMore`, how many more bytes it has. Nothing for a file that is not text, is guarded as one that may
    hold secrets, or cannot be opened as what was checked."""
    if script is None or script.file is None or reading.secret(script.file, reading._added(ctx)):
        return {}
    try:
        fd = paths.open_checked(script.file, os.O_RDONLY | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                return {}
            data = b''
            while len(data) <= SCRIPT_BYTES:
                piece = os.read(fd, SCRIPT_BYTES + 1 - len(data))
                if not piece:
                    break
                data += piece
        finally:
            os.close(fd)
    except (OSError, paths.PathError):
        return {}
    if image_mime(data[:reading.SNIFF]) or reading._binary(data[:reading.SNIFF]):
        return {}
    kept = data[:SCRIPT_BYTES]
    if len(data) > SCRIPT_BYTES:  # not within a character
        decoder = codecs.getincrementaldecoder('utf-8')('replace')
        decoder.decode(kept)
        kept = kept[:len(kept) - len(decoder.getstate()[0])]
    text = kept.decode('utf-8', 'replace').removeprefix('\ufeff')
    return {'scriptText': clean(text.replace('\r\n', '\n').replace('\r', '\n')),
            'scriptMore': max(0, max(info.st_size, len(data)) - len(kept))}


def _marked(result: ToolResult, script: Optional[Script]) -> ToolResult:
    """The result of a command that names a skill's script, its facts saying so; one that never ran has none."""
    if script is not None and result.facts is not None:
        result.facts.update(script.facts())
    return result


class Shell(Tool):
    """`shell`: one command line, run in the working folder (see the module). `containment` gives the mode the daemon
    decided (`Engine.containment`, None for none); `folders` is the store of granted folders (`agent_folders`), for
    the working folder's row; `settings` the settings store, for the global `agent.hide_home`; `secrets` gives the
    credential store a folder's secret values are read from; `hosts` names a model's host in a question."""
    name = 'shell'
    live_output = True
    description = ('Run a command line in the working folder, through sh, with no terminal and no input unless stdin '
                   'keeps it open, and get its exit code and the end of its output (standard output and error '
                   'together, as much of its end as fits); a longer output is kept whole as text#n, and the '
                   'result says how to read it. Where it runs is said in the result: in a sandbox, where only the run\'s folders can be '
                   'changed, .git and folders of skills are read-only and the network is off unless the folder turns it on; or, where there '
                   'is no sandbox, on this computer. At its time limit a command is stopped, unless the run has the '
                   'command tool: then it is left running and the result gives a handle for the command tool to wait '
                   'for it, read its output, send it input or stop it. timeout asks for a longer time limit, in '
                   'seconds. Some commands are refused whatever is allowed '
                   '(those that end the session, use another user\'s rights or erase disks).')
    input_schema = {
        'type': 'object',
        'properties': {
            'command': {'type': 'string', 'minLength': 1, 'description': 'The command line to run, as sh reads it.'},
            'timeout': {'type': 'number', 'minimum': 1,
                        'description': 'Seconds it may take, when it needs longer than the usual limit.'},
            'stdin': {'type': 'boolean',
                      'description': 'Keep the command\'s standard input open, to send it input with the command tool; '
                                     'only in a run that has the command tool. Without it the command\'s input is '
                                     'empty.'},
        },
        'required': ['command'],
        'additionalProperties': False,
    }
    kind = 'text'

    def __init__(self, containment: Optional[Callable[[], Any]] = None, folders: Any = None, settings: Any = None,
                 secrets: Optional[Callable[[], Any]] = None, hosts: Any = None, submit: Optional[Callable] = None):
        self.title = _('Run Command')
        self.containment = containment or (lambda: None)
        self.folders, self.settings, self.hosts = folders, settings, hosts
        self.secrets = secrets or (lambda: None)
        self.submit = submit or (lambda job: job())

    def _mode(self) -> Any:
        try:
            return self.containment()
        except Exception:
            return None

    def risk(self, args, ctx):
        command = args['command']
        if not isinstance(command, str) or not command.strip():
            raise ToolError('The command is empty.')
        if args.get('stdin') is True and ctx.planning:
            raise ToolError(NOT_KEPT_WHILE_PLANNING)
        if args.get('stdin') is True and ctx.commands is None:
            raise ToolError('stdin keeps a command\'s input open for the command tool, which this run does not have, so '
                            'the command was not run. Run it without stdin.')
        _git(command, _reviews(ctx))
        script = _skills(command, ctx)
        folders, working = _working(ctx)
        mode = self._mode()
        unready = _unready(mode)
        if unready is not None:
            raise ToolError(unready)
        where = folders.where(working)
        if not where.inside or where.grant is None:
            raise ToolError(f'The working folder {clean(working)} is not a granted folder, so no command can run in '
                            'it.')
        contained = mode.mode == contain.CONTAINED
        if _flatpak(mode):
            _in_reach(folders)
        facts = host.mode(mode)
        if facts is not None:
            try:
                host.in_reach(folders, facts)
            except contain.Refused as exc:
                raise ToolError(str(exc)) from None
        # Contained, the folder's switch; not contained, nothing holds the network back.
        network = where.grant.network if contained else True
        every = not contained and _named(command, ctx) is not None
        return Risk(EXECUTE, where=where, command=command, contained=contained, network=network, ask_every=every,
                    script=script)

    def preview(self, args, ctx, risk):
        if risk.command is None:
            return None
        facts = host.mode(self._mode()) if risk.contained else None
        if facts is not None:
            rules = self._rules(ctx) if risk.network else contain.Rules()
            where = host.where(risk.network, rules)
            words: list = [_('It would run in a sandbox on this computer with the network on.') + ' '
                     + contain.local_services(rules) if risk.network
                     else note(WHERE, _('It would run in a sandbox on this computer with no network.'))]
            count = self._covered(ctx, risk)
            if count:
                words.append(note(INFO, ngettext('{count} file in its folders that may hold secrets is hidden from it.',
                                                 '{count} files in its folders that may hold secrets are hidden from '
                                                 'it.', count).format(count=count)))
            try:
                folders = _working(ctx)[0]
                if folders.working is not None and folders.place(folders.working) == flatpak.DIALOG:
                    words.append(note(INFO, host.dialog_words()))
                words += [note(INFO, _('{path} was chosen in the file dialog, so the command cannot see it.').format(
                    path=clean(path))) for path, _why in host.in_reach(folders, facts)[1]]
                row = self._row(risk)
                unseen = [path for path in (row['binds'] if row is not None else ()) if not host.seeable(path)]
                if unseen:
                    words.append(note(INFO, host.unseen_binds_words(clean(path) for path in unseen)))
            except (ToolError, contain.Refused, LookupError):
                pass
        elif risk.contained and _flatpak(self._mode()):
            where = portal.NETWORK_WHERE if risk.network else portal.NO_NETWORK_WHERE
            words = [
                _('It would run in the Flatpak’s sandbox with the network on.') + ' ' + portal.network_words()
                if risk.network else note(WHERE, _('It would run in the Flatpak’s sandbox with no network.')),
                note(INFO, portal.readable_words())]
            try:
                unseen = _in_reach(_working(ctx)[0])[1]
            except ToolError:
                unseen = []
            words += [note(INFO, _('{path} was chosen in the file dialog, so the command cannot see it.').format(
                path=clean(path))) for path in unseen]
        elif risk.contained:
            rules = self._rules(ctx) if risk.network else contain.Rules()
            where = contain.network_where(rules) if risk.network else contain.NO_NETWORK
            words = [_('It would run in a sandbox with the network on.') + ' ' + contain.local_services(rules)
                           if risk.network else note(WHERE, _('It would run in a sandbox with no network.'))]
            count = self._covered(ctx, risk)
            if count:
                words.append(note(INFO, ngettext('{count} file in its folders that may hold secrets is hidden from it.',
                                                 '{count} files in its folders that may hold secrets are hidden from '
                                                 'it.', count).format(count=count)))
        else:
            where = runner.PLAIN.where
            words = [_('It would run on this computer, not contained: it can do whatever you can, and if it is '
                       'stopped, programs it started may keep running.')]
        if risk.ask_every:
            found = _named(risk.command, ctx)
            if found is not None:
                why, named = found
                shown = clean(named)
                if why == OUTSIDE:
                    words.append(_('It names {0}, which is outside the folders this run may use.').format(shown))
                elif why == PROTECTED:
                    words.append(_('It names {0}, which is protected: a .git folder or one of Tureen’s own '
                                   'folders.').format(shown))
                elif why == SECRET:
                    words.append(_('{0} matches a pattern of files that hold secrets.').format(shown))
                    if ctx.caller is not None:
                        words.append(note(SENT, _('What it holds will be sent to {0} on {1}.').format(
                            clean(ctx.caller.model), clean(self._host_name(ctx.caller.host_id)))))
                else:
                    words.append(_('It names {0}, which Tureen cannot check.').format(shown))
        return Preview({'where': where, 'stoppable': risk.contained,
                        'seconds': runner.limit(ctx.settings, args.get('timeout')),
                        **_script_facts(risk.script, ctx)}, tuple(words))

    def _covered(self, ctx: ToolContext, risk: Risk) -> int:
        """How many files and folders that may hold secrets the command would have covered, by a walk made for the
        question; 0 where none, or where the walk is refused (the command then is too, in its words)."""
        try:
            folders, working = _working(ctx)
            call = self._call(ctx, risk, folders, working, self._row(risk))
            facts = host.mode(self._mode())
            if facts is not None:
                return host.prepared(call, facts)[1].covered
            contain.fit(call)
            return contain.scan(folders, guarded=call.guarded).covered
        except Exception:
            return 0

    def _row(self, risk: Risk) -> Optional[dict]:
        """The working folder's row, None for a folder granted for the run alone; LookupError for one no longer
        granted."""
        grant = risk.where.grant if risk.where is not None else None
        if grant is None or grant.folder_id is None or self.folders is None:
            return None
        row = self.folders.get(grant.folder_id)
        if row is None:
            raise LookupError(grant.folder_id)
        return row

    def _call(self, ctx: ToolContext, risk: Risk, folders: paths.Folders, working: str,
              row: Optional[dict]) -> contain.Call:
        return contain.Call(folders, paths.home_folder(), working, risk.network, self._hides_home(ctx.profile),
                            tuple(row['binds']) if row is not None else (), tuple(reading._added(ctx)),
                            self._rules(ctx) if risk.network else contain.Rules())

    def _rules(self, ctx: ToolContext) -> contain.Rules:
        """The Landlock rules a contained command with the network on runs under (see the module)."""
        mode = self._mode()
        abi = getattr(mode, 'landlock', 0) if getattr(mode, 'mode', None) == contain.CONTAINED else 0
        folders = ctx.folders if ctx.folders is not None else paths.Folders()
        avoid = (*(grant.path for grant in folders.granted), paths.home_folder(), *folders.own)
        facts = host.mode(mode)
        if facts is not None:
            return host.rules(facts.landlock, (ctx.settings or {}).get(NETWORK_PORTS), facts, avoid)
        return contain.network_rules(abi if isinstance(abi, int) else 0, (ctx.settings or {}).get(NETWORK_PORTS),
                                     avoid)

    def _host_name(self, host_id: str) -> str:
        try:
            host = self.hosts.get_host(host_id) if self.hosts is not None else None
        except Exception:
            host = None
        return host['name'] if host and host.get('name') else host_id

    def _hides_home(self, profile: Optional[str]) -> bool:
        """`agent.hide_home` as the store has it now, its global layers alone; hidden where it cannot be read."""
        if self.settings is None:
            return True
        try:
            value = self.settings.resolve_global(HIDE_HOME, profile or 'tab')[0]
        except Exception:
            return True
        return contain.hides_home({HIDE_HOME: value})

    def run(self, args, ctx, cancel):
        try:
            risk = ctx.risk if ctx.risk is not None and ctx.risk.command is not None else self.risk(args, ctx)
            _git(risk.command, _reviews(ctx))
            skills = _skills_named(risk.command, ctx)
            folders, working = _working(ctx)
        except ToolError as exc:
            return ToolResult(error=str(exc))
        return _marked(self._start(args, ctx, cancel, risk, folders, working, skills), risk.script)

    def _start(self, args, ctx: ToolContext, cancel: Any, risk: Risk, folders: paths.Folders, working: str,
               skills: list) -> ToolResult:
        mode = self._mode()
        unready = _unready(mode)
        if unready is not None:
            return ToolResult(error=unready)
        contained = mode.mode == contain.CONTAINED
        if contained != risk.contained:
            return ToolResult(error='The mode commands run in changed after this call was checked, so it was not '
                                    'run. Call it again to have it checked anew.')
        try:
            row = self._row(risk)
        except LookupError:
            return ToolResult(error=f'The working folder {clean(working)} is no longer granted, so the command was '
                                    'not run.')
        granted, places = folders, ()
        if contained:
            places = ctx.skill_places(True) if ctx.skill_places is not None else ()
            folders = _unwritten(folders, places)
        if contained and _flatpak(mode):
            return self._in_flatpak(args, ctx, cancel, risk, granted, working, row, places, skills)
        facts = host.mode(mode) if contained else None
        if facts is not None:
            return self._on_host(args, ctx, cancel, risk, granted, working, row, facts, places, skills)
        found = contain.Scan()
        rules = contain.Rules()
        if contained:
            try:
                call = replace(self._call(ctx, risk, folders, working, row), places=places,
                               skills=_shown(ctx, folders, places, skills, contain.MOST_SKILLS, 'many'))
                rules = call.rules if call.network else rules
                form, found = contain.prepared(call, cancel=cancel)
            except ToolError as exc:
                return ToolResult(error=str(exc))
            except contain.Refused as exc:
                return ToolResult(error=str(exc), code='uncontainable')
        else:
            form = runner.PLAIN
        # The folders of skills found are read-only as `.git` is, which the tool's description says: no line for them.
        said = _unwritten_words(granted, places, ()) if contained else []
        watch = None
        try:
            watch = git_tool.Watch(working, folders, self.folders, contained)
        except Exception:
            log.exception('The folders of a command could not be made ready to check')
        def report(ran: runner.Ran, held: list, notes: list) -> ToolResult:
            return _result(ran, contained, risk.network, held, [*said, *notes], found, working, ctx)
        try:
            variables, hidden = runner.environment(row, self.secrets())
            ran = runner.run(risk.command or '', working, cwd=working, form=form,
                             seconds=runner.limit(ctx.settings, args.get('timeout')), variables=variables,
                             hidden=hidden, cancel=cancel, progress=ctx.progress, store=ctx.store_artifact,
                             started=watch.take if watch is not None else None,
                             for_run=ForRun(ctx.run_id, ctx.given_plans) if ctx.run_id is not None else None,
                             **self._keeping(args, ctx, risk, watch, working, form.where, report))
        except runner.NotRun as exc:
            return ToolResult(error=str(exc), code=exc.reason)
        if rules.active and contain.failed_closed(ran.code, ran.tail):
            return _unguarded(ran, risk.network)
        held, notes = self._checked(watch, cancel)
        return report(ran, held, notes)

    def _in_flatpak(self, args, ctx: ToolContext, cancel: Any, risk: Risk, granted: paths.Folders, working: str,
                    row: Optional[dict], places: tuple, skills: list) -> ToolResult:
        """The command in the Flatpak's sandbox, through the portal (see the module)."""
        try:
            folders = _unwritten(_in_reach(granted)[0], places)
            writable, read_only, identities, held = _exposed(folders, cancel, places)
        except ToolError as exc:
            return ToolResult(error=str(exc), code='uncontainable')
        except contain.Refused as exc:
            return ToolResult(error=str(exc), code='uncontainable')
        try:
            room = max(0, portal.MOST_EXPOSED - len(writable) - len(read_only))
            for path in _shown(ctx, folders, places, skills, room, 'manyFlatpak'):
                identities[path] = _known(path, True)
                _no_socket(path, contain.scan(paths.Folders(path, (paths.Grant(path, 'read_only', show_secrets=True),)),
                                              cancel))
                read_only.append(path)
        except ToolError as exc:
            return ToolResult(error=str(exc))
        except contain.Refused as exc:
            return ToolResult(error=str(exc), code='uncontainable')
        said = _unwritten_words(granted, places, held)
        watch = None
        try:
            watch = git_tool.Watch(working, folders, self.folders, True)
        except Exception:
            log.exception('The folders of a command could not be made ready to check')
        where = portal.NETWORK_WHERE if risk.network else portal.NO_NETWORK_WHERE

        def report(ran: runner.Ran, held: list, notes: list) -> ToolResult:
            return _result(ran, True, risk.network, held, [*said, *notes], ctx=ctx)
        try:
            variables, hidden = portal.environment(row, self.secrets(), paths.home_folder())
            ran = portal.run(risk.command or '', working, where=where, cwd=working,
                             seconds=runner.limit(ctx.settings, args.get('timeout')), variables=variables,
                             hidden=hidden, cancel=cancel, progress=ctx.progress, store=ctx.store_artifact,
                             network=risk.network, writable=writable, read_only=read_only, expected=identities,
                             started=watch.take if watch is not None else None,
                             **self._keeping(args, ctx, risk, watch, working, where, report))
        except runner.NotRun as exc:
            return ToolResult(error=str(exc), code=exc.reason)
        held, notes = self._checked(watch, cancel)
        return report(ran, held, notes)

    def _on_host(self, args, ctx: ToolContext, cancel: Any, risk: Risk, granted: paths.Folders, working: str,
                 row: Optional[dict], facts: Any, places: tuple, skills: list) -> ToolResult:
        """The command in this computer's sandbox, from the Flatpak with host access (WP-187, `tools.host`)."""
        places = (*places, facts.skills) if facts.skills else places
        folders = _unwritten(granted, places)
        try:
            call = replace(self._call(ctx, risk, folders, working, row), places=places,
                           skills=_shown(ctx, folders, places, skills, contain.MOST_SKILLS, 'many',
                                         host.RUNTIME))
            call, found, where = host.prepared(call, facts, cancel)
        except ToolError as exc:
            return ToolResult(error=str(exc))
        except contain.Refused as exc:
            return ToolResult(error=str(exc), code='uncontainable')
        said = _unwritten_words(granted, places, ())
        watch = None
        try:
            watch = git_tool.Watch(working, folders, self.folders, True)
        except Exception:
            log.exception('The folders of a command could not be made ready to check')
        def report(ran: runner.Ran, held: list, notes: list) -> ToolResult:
            return _result(ran, True, risk.network, held, [*said, *notes], found, working, ctx)
        try:
            variables, hidden = host.environment(row, self.secrets(), call.home)
            ran = host.run(host.Contained(call, found, risk.command or '', facts), working, where=where,
                           seconds=runner.limit(ctx.settings, args.get('timeout')), variables=variables,
                           hidden=hidden, cancel=cancel, progress=ctx.progress, store=ctx.store_artifact,
                           started=watch.take if watch is not None else None,
                           **self._keeping(args, ctx, risk, watch, working, where, report))
        except runner.NotRun as exc:
            return ToolResult(error=str(exc), code=exc.reason)
        if call.network and call.rules.active and contain.failed_closed(ran.code, ran.tail):
            return _unguarded(ran, risk.network)
        held, notes = self._checked(watch, cancel)
        return report(ran, held, notes)

    def _checked(self, watch: Any, cancel: Any) -> tuple:
        """(what the check after the command found and holds, notes to say) (see the module, `git.checked`)."""
        return git_tool.checked(watch, self.folders, self.submit, cancel)

    def _keeping(self, args, ctx: ToolContext, risk: Risk, watch: Any, working: str, where: str,
                 report: Callable[[runner.Ran, list, list], ToolResult]) -> dict:
        """The runner's `keep`, `life` and `stdin` for this call (see the module): kept running where the run has its
        commands (`ctx.commands`), its ending reported by `report` with the look at the repositories once it ended."""
        stdin = args.get('stdin') is True
        commands = ctx.commands
        if commands is None:
            return {'stdin': stdin}
        looked: dict = {}

        def after():  # on the command's own thread, once it has ended, whoever asked or not
            if watch is not None:
                watch.again()
            looked['found'] = self._checked(watch, None)

        def made(ran: runner.Ran) -> ToolResult:
            held, notes = looked.get('found', ([], []))
            return report(ran, held, notes)

        def keep(one: Any) -> str:
            return commands.keep(one, command=risk.command or '', folder=os.path.realpath(working), where=where,
                                 risk=risk, report=made, after=after)
        return {'keep': keep, 'life': runner.most(ctx.settings), 'stdin': stdin}


# The `command` tool's actions (WP-266).
WAIT, READ_OUTPUT, SEND, STOP = 'wait', 'read', 'send', 'stop'
ACTIONS = (WAIT, READ_OUTPUT, SEND, STOP)
# How much of the input a question shows (`clean`ed first): its first characters.
INPUT_SHOWN = 400
# How long `stop` waits for the command to end: its ending's stages, the read of what is left and the look after it.
STOP_SECONDS = 15.0


class Command(Tool):
    """`command`: works with a command its run keeps running past its `shell` call, by its handle (see the module)."""
    name = 'command'
    live_output = True
    description = ('Work with a command that was still running when its shell call returned, by its handle: wait for '
                   'it to end (up to "seconds"), read what it has written since you last looked, send text to its '
                   'standard input (if it was started with stdin), or stop it. A command is ended when the run ends, '
                   'and at the latest an hour after it started (the setting\'s time).')
    input_schema = {
        'type': 'object',
        'properties': {
            'handle': {'type': 'string', 'minLength': 1, 'description': 'The handle its shell result gave, such as c1.'},
            'action': {'type': 'string', 'enum': list(ACTIONS),
                       'description': 'wait, read, send or stop.'},
            'seconds': {'type': 'number', 'minimum': 1,
                        'description': 'wait only: the most seconds to wait for it to end.'},
            'input': {'type': 'string',
                      'description': 'send only: the text to write to its standard input; give the newline yourself.'},
            'close': {'type': 'boolean',
                      'description': 'send only: close its standard input after the text, or with no text, to end its '
                                     'input.'},
        },
        'required': ['handle', 'action'],
        'additionalProperties': False,
    }
    kind = 'text'

    def __init__(self):
        self.title = _('Running Commands')

    def risk(self, args, ctx):
        action = args['action']
        given = [name for name in ('seconds', 'input', 'close') if name in args]
        fits = {WAIT: ('seconds',), SEND: ('input', 'close')}.get(action, ())
        wrong = [name for name in given if name not in fits]
        if wrong:
            raise ToolError(f'{" and ".join(wrong)} {"does" if len(wrong) == 1 else "do"} not go with {action}: seconds '
                            'is for wait, input and close for send.')
        if action != SEND:
            return Risk(READ, unasked=True)
        text = args.get('input')
        if text is None and args.get('close') is not True:
            raise ToolError('send needs input, or close: true to end its input.')
        if text is not None and len(text.encode('utf-8', 'replace')) > runner.INPUT_BYTES:
            raise ToolError(f'The input is longer than {runner.INPUT_BYTES} bytes, the most one send may write: send '
                            'it in parts.')
        kept = _held(ctx, args['handle'])
        if not kept.running.stdin:
            raise ToolError(f'{kept.handle} was not started with stdin, so it cannot be sent input: its input is '
                            'empty. Run it again with stdin: true to send it input.')
        if kept.ended:
            raise ToolError(f'{kept.handle} has ended, so it cannot be sent input: wait or read gives how it ended.')
        found = kept.risk
        # Input never writes a rule nor is covered by one: asked every time, offered once or no, unless the command
        # runs contained with its network off, where it is decided as a contained command is (it can do no more).
        return Risk(EXECUTE, where=found.where, command=found.command, contained=found.contained,
                    network=found.network, ask_every=not found.contained or found.network, script=found.script)

    def preview(self, args, ctx, risk):
        if risk.command is None:
            return None
        words: list = [note(WHERE, _('The input goes to this command, which is already running in a sandbox: it can do '
                                     'no more there than the command could.')) if risk.contained
                       else _('The input goes to this command, which is already running on this computer, not '
                              'contained: the program that reads it may do with it whatever a command could, so this '
                              'is asked about every time.')]
        text = args.get('input')
        if text:
            shown = clean(text)
            if len(shown) <= INPUT_SHOWN:
                words.append(note(INFO, _('Input: {0}').format(shown)))
            else:
                size = len(text.encode('utf-8', 'replace'))
                words.append(note(INFO, ngettext('Input ({0} byte in all, its beginning shown): {1}',
                                                 'Input ({0} bytes in all, its beginning shown): {1}', size)
                                  .format(size, shown[:INPUT_SHOWN] + '…')))
            if args.get('close') is True:
                words.append(note(INFO, _('Its input is closed after this.')))
        else:
            words.append(note(INFO, _('Nothing is sent: its input is closed.')))
        try:
            where = _held(ctx, args['handle']).where
        except ToolError:
            where = runner.PLAIN.where if not risk.contained else ''
        return Preview({'where': where, 'stoppable': risk.contained}, tuple(words))

    def run(self, args, ctx, cancel):
        try:
            kept = _held(ctx, args['handle'])
        except ToolError as exc:
            return ToolResult(error=str(exc))
        action = args['action']
        if action == STOP:
            kept.running.ask_stop()
            ended = kept.running.done.wait(STOP_SECONDS)
            if runner._cancelled(cancel):
                return _unreported(kept)
            if not ended:
                return ToolResult(error=f'{kept.handle} was asked to stop and has not yet ended; wait for it, or read '
                                        'it, to see how it ends.', facts=_facts(kept))
            return _reported(ctx, kept)
        if action == SEND:
            return _sent(kept, args)
        if kept.ended:
            return _unreported(kept) if runner._cancelled(cancel) else _reported(ctx, kept)
        if action == READ_OUTPUT:
            return _so_far(kept, ctx)
        asked = args.get('seconds')
        seconds = float(asked) if runner._fits(asked) else runner.limit(ctx.settings)
        until = time.monotonic() + min(seconds, runner.most(ctx.settings))
        progress = kept.running.progress = ctx.progress  # its activity is this call's while it waits
        try:
            while not kept.running.done.wait(max(0.0, min(runner.LOOK_SECONDS * 4, until - time.monotonic()))):
                if runner._cancelled(cancel) or time.monotonic() >= until:
                    break
        finally:
            if kept.running.progress is progress:
                kept.running.progress = None
        if runner._cancelled(cancel):
            return _unreported(kept)
        if kept.ended:
            return _reported(ctx, kept)
        return _so_far(kept, ctx, waited=True)


def _held(ctx: ToolContext, handle: Any) -> running.Kept:
    """The kept command `handle` of the run, the calling agent's; ToolError, in words, for one not held (a run with no
    commands kept holds none) or another agent's."""
    commands = ctx.commands
    if commands is None:
        raise ToolError(running.GONE.format(handle=clean(str(handle))))
    try:
        return commands.find(handle)
    except LookupError as exc:
        raise ToolError(str(exc)) from None


def _facts(kept: running.Kept, **more) -> dict:
    risk = kept.risk
    return {'where': kept.where, 'contained': risk.contained, 'network': risk.network, 'stoppable': risk.contained,
            'running': not kept.ended, running.FACT: kept.handle,
            **(risk.script.facts() if risk.script is not None else {}), **more}


def _unreported(kept: running.Kept) -> ToolResult:
    """The result of a `wait` or `stop` whose call was stopped: a result that is dropped, so its ending is left to be
    reported by the next call, and nothing it wrote is taken as seen."""
    return ToolResult(error=f'The call was stopped; {kept.handle} is still held.', code='cancelled', facts=_facts(kept))


def _so_far(kept: running.Kept, ctx: Optional[ToolContext] = None, waited: bool = False) -> ToolResult:
    """What a command still running wrote since it was last looked at, as much of its end as the model of the call
    `ctx` reads (`runner.tail_bounds`); a wait that only waited marked so."""
    text, left_out, size = kept.running.since(kept.seen, runner.tail_bounds(ctx))
    new = size - kept.seen
    kept.seen = size
    seconds = time.monotonic() - kept.running.started_at
    lines = [f'{kept.handle} is still running, after {seconds:.1f} seconds.']
    if not new:
        lines.append('It wrote nothing since it was last looked at.')
    else:
        lines.append(f'What it wrote since it was last looked at ({new} bytes'
                     + (f', of which the first {left_out} are left out here' if left_out else '') + '):')
        lines.append(text.rstrip('\n'))
    facts = _facts(kept, seconds=round(seconds, 3), outputBytes=size)
    if waited:
        facts[WAITING] = True
    return ToolResult(summary='\n'.join(lines), facts=facts)


def _reported(ctx: ToolContext, kept: running.Kept) -> ToolResult:
    """How a kept command ended, as `shell`'s result, once (see the module); its handle gone after."""
    with kept.lock:
        if kept.reported:
            return ToolResult(error=running.GONE.format(handle=kept.handle))
        kept.checked.wait(running.CHECK_SECONDS)
        ran = runner.ended(kept.running, kept.command, kept.folder, kept.where, 0.0, ctx.store_artifact)
        result = _marked(kept.report(ran), kept.risk.script)
        kept.reported = True
    if ctx.commands is not None:
        ctx.commands.forget(kept)
    return result


def _sent(kept: running.Kept, args: dict) -> ToolResult:
    data = (args.get('input') or '').encode('utf-8', 'replace')
    close = args.get('close') is True
    if not kept.running.stdin:
        return ToolResult(error=f'{kept.handle} was not started with stdin, so it cannot be sent input.')
    written, why = kept.running.send(data, close)
    facts = _facts(kept, sent=written)
    if why == runner.CLOSED:
        return ToolResult(error=f'The input of {kept.handle} is closed, or it has ended: nothing was sent.',
                          facts=facts)
    if why == runner.BLOCKED:
        return ToolResult(error=f'{kept.handle} did not read its input: {written} of {len(data)} bytes were written in '
                                f'{runner.SEND_SECONDS:g} seconds, and the rest was not sent.', facts=facts)
    if why == runner.GONE:
        return ToolResult(error=f'{kept.handle} no longer reads its input (it closed it, or ended): {written} of '
                                f'{len(data)} bytes were written, and its input is now closed.', facts=facts)
    said = f'Sent {written} bytes to {kept.handle}' if data else f'Nothing was sent to {kept.handle}'
    return ToolResult(summary=said + ('; its input is now closed.' if close else '.')
                      + ' read or wait gives what it writes.', facts=facts)


def _flatpak(mode: Any) -> bool:
    """Whether commands are contained by the Flatpak's own sandbox (WP-185)."""
    return getattr(mode, 'mode', None) == contain.CONTAINED and getattr(mode, 'kind', None) == contain.FLATPAK_SANDBOX


def _in_reach(folders: paths.Folders) -> tuple:
    """(the run's `folders` with those the Flatpak's sandbox can be given alone, the paths of the further folders of
    the file dialog it cannot) (WP-186); ToolError, in words, where the working folder is one of the file dialog."""
    if folders.working is not None and folders.place(folders.working) == flatpak.DIALOG:
        raise ToolError(dialog_refused(folders.working))
    kept = tuple(grant for grant in folders.granted if folders.place(grant.path) != flatpak.DIALOG)
    unseen = [grant.path for grant in folders.granted if grant not in kept]
    return replace(folders, granted=kept), unseen


def dialog_refused(working: str) -> str:
    """Why a command does not run in `working`, a folder chosen in the file dialog, in words for the model: what would
    let one run there (WP-186)."""
    real = working if paths.seen(working) != working else None
    command = flatpak.override_command(real if real is not None else 'FOLDER')
    return (f'Commands cannot run in {clean(working)}: it was chosen in the file dialog, and the Flatpak\'s sandbox '
            'for commands can be given only folders Tureen sees at their real place. The file tools work there. '
            f'The user can give Tureen a filesystem permission for it ({command}) and start Tureen again, or the run '
            'can work in the workspace.')


def _exposed(folders: paths.Folders, cancel: Any, places: tuple = ()) -> tuple:
    """(the writable folders, the read-only ones, the identity of each, those read-only for skills) the Flatpak's sandbox
    is given: the run's folders as granted, and read-only inside them every `.git`, folder of linked files and folder of
    skills (`places` among them) the walk finds, for the last the whole folder that holds it (`contain.holder`), which a
    command could else move aside; none that lies in one read-only for skills, read-only with it; each with
    the (device, inode) it has reached from `/` through no link, which `portal.run` checks the descriptor it sends
    against (a link swapped in between is refused there); contain.Refused, in words, for a Unix socket in them (the
    portal cannot cover one), for a walk past its bounds, and for a folder a link now stands in place of."""
    shown = paths.Folders(folders.working, tuple(replace(grant, show_secrets=True) for grant in folders.granted), ())
    found = contain.scan(shown, cancel, places=places)
    _no_socket(folders.working, found)

    held = tuple(contain._tops(contain.holder(path, folders, found.skills) or path for path in found.skills))

    def apart(path: str) -> bool:
        return not any(paths.within(path, folder) for folder in held)
    writable = [grant.path for grant in folders.granted if grant.trust != 'read_only' and apart(grant.path)]
    read_only = [grant.path for grant in folders.granted if grant.trust == 'read_only' and apart(grant.path)]
    read_only += [path for path in (*found.gits, *found.links) if path not in read_only and apart(path)]
    read_only += held
    folders_alone = {*writable, *held}
    return writable, read_only, {path: _known(path, path in folders_alone) for path in (*writable, *read_only)}, held


def _no_socket(folder: Optional[str], found: contain.Scan):
    """contain.Refused, in words, where the walk of `folder` `found` a Unix socket."""
    if found.sockets:
        raise contain.Refused(f'Commands cannot run in {folder}: it holds a Unix socket '
                              f'({clean(found.sockets[0])}), which the Flatpak\'s sandbox cannot keep a command from '
                              'reaching. Remove it to run commands.', contain.SOCKETS)


def _known(path: str, folder: bool) -> tuple:
    """`_identity` of a path the Flatpak's sandbox is given; contain.Refused, in words, where it has none."""
    found = _identity(path, folder)
    if found is None:
        raise contain.Refused(f'Commands cannot run: {clean(path)} is no longer the folder or file that was granted or '
                              'found: a link stands in its place, or on the way to it.', contain.CHANGED)
    return found


def _identity(path: str, folder: bool) -> Optional[tuple]:
    """(device, inode) of `path` reached from `/` through no link, a folder (`folder`) or at least not a link; None
    where it is not."""
    try:
        fd = paths.open_checked(path, getattr(os, 'O_PATH', os.O_RDONLY))
    except (OSError, ValueError):
        return None
    try:
        found = os.fstat(fd)
    finally:
        os.close(fd)
    fits = stat.S_ISDIR(found.st_mode) if folder else not stat.S_ISLNK(found.st_mode)
    return (found.st_dev, found.st_ino) if fits else None


def _reviews(ctx: ToolContext) -> bool:
    """Whether the run reviews a task of a project's plan (`paths.Folders.reviews`)."""
    return ctx.folders is not None and ctx.folders.reviews


def _git(command: str, reviews: bool) -> None:
    """ToolError, in words naming the git tool, for a command line that runs a git a command may not (see the
    module). In a run that `reviews`, which the git tool refuses the same, they say that in its place: the two refusals would else send the model from one to the other."""
    refused = commands.git_refused(commands.parse(command))
    if refused is None:
        return
    rule = (f'a command may run git only to read, with these subcommands: {", ".join(commands.GIT_READS)} (and none '
            f'of the options {", ".join((*commands.GIT_GLOBAL_REFUSED, *commands.GIT_READ_REFUSED))})'
            + (f'. {git_tool.REVIEWS}.' if reviews else
               '; to change the repository use the git tool: git{operation: …}, for example git{operation: "commit", message: "…"}.'))
    if refused == commands.GIT_UNREAD:
        raise ToolError('This command runs git in a way Tureen cannot take apart (a redirection, a substitution, too '
                        'many words), so it is not run: ' + rule)
    if refused.split()[1:2] and refused.split()[1] in commands.GIT_UNOFFERED:
        raise ToolError(f'This command runs {clean(refused)}: neither the shell nor the git tool offers git init or git '
                        'clone.')
    raise ToolError(f'This command runs {clean(refused)}, which a command may not: ' + rule)


def covered_words(found: contain.Scan, working: str) -> str:
    """What the model is told of the files and folders that may hold secrets covered for a command (see the module),
    or '' for none."""
    count = found.covered
    if not count:
        return ''
    named = [(os.path.relpath(path, working) if paths.within(path, working) else path) + ('/' if whole else '')
             for whole, items in ((False, found.guarded), (True, found.guarded_folders)) for path in items]
    shown = ', '.join(reading._name(name) for name in named[:COVERED_NAMED])
    more = f' and {len(named) - COVERED_NAMED} more' if len(named) > COVERED_NAMED else ''
    return (f'{count} file{"s" if count != 1 else ""} that may hold secrets {"were" if count != 1 else "was"} hidden '
            'from the command: opening one fails with "Permission denied", and a folder of them is empty. read gives '
            f'such a file, after asking the user. Hidden: {shown}{more}.')


def _unguarded(ran: runner.Ran, network: bool) -> ToolResult:
    """The result of a command the launcher did not run, its network rules not put on (see the module)."""
    line = ran.tail.strip().splitlines()[0]
    said = line.partition('was not run: ')[2] or line
    facts = {'where': ran.where, 'contained': True, 'network': network, 'exitCode': None, 'signal': None,
             'timedOut': False, 'cancelled': False, 'stoppable': True, 'left': [], 'seconds': round(ran.seconds, 3),
             'outputBytes': 0, 'gitFound': [], 'covered': 0}
    return ToolResult(error='The network rules (Landlock) could not be put on in the sandbox, so the command was not '
                            f'run: {said}. Nothing of it ran; running it again will likely fail the same way.',
                      code=NO_RULES, facts=facts)


def _result(ran: runner.Ran, contained: bool, network: bool, found: Optional[list] = None,
            notes: Iterable[str] = (), covered: contain.Scan = contain.Scan(), working: str = '/',
            ctx: Optional[ToolContext] = None) -> ToolResult:
    """The call's result from how the command went (see the module), what the check after it found, and what was
    covered for it; where the whole output is kept, said as the call's run (`ctx`) reads it."""
    words = ran.words(ctx)
    if not contained:
        words += '\n' + NOT_STOPPABLE
    elif ctx is not None and ctx.planning:
        words += '\n' + READ_ONLY_WHILE_PLANNING
    if covered.covered:
        words += '\n' + covered_words(covered, working)
    if found:
        words += ('\nAfter the command, Tureen found in the repository what could make git run a program: '
                  + ' '.join(found) + ' The git tool does not work in that folder until the user has looked at it.')
    for line in notes:
        words += '\n' + line
    facts = {'where': ran.where, 'contained': contained, 'network': network, 'exitCode': ran.code,
             'signal': ran.signal, 'timedOut': ran.timed_out, 'cancelled': ran.cancelled, 'stoppable': contained,
             'left': list(ran.left), 'seconds': round(ran.seconds, 3), 'outputBytes': ran.size,
             'gitFound': list(found or ()), 'covered': covered.covered}
    if ran.handle is not None:
        facts.update({'running': ran.running, running.FACT: ran.handle})
    if ran.running:
        return ToolResult(summary=words, facts=facts)
    if ran.timed_out or ran.cancelled or ran.failed or ran.code != 0:
        code = ('timed_out' if ran.timed_out else 'cancelled' if ran.cancelled else 'unwatched' if ran.failed
                else 'exit')
        return ToolResult(error=words, code=code, artifact=ran.artifact, facts=facts)
    return ToolResult(summary=words, artifact=ran.artifact, facts=facts)


def shell_tools(containment: Optional[Callable[[], Any]] = None, folders: Any = None, settings: Any = None,
                secrets: Optional[Callable[[], Any]] = None, hosts: Any = None,
                submit: Optional[Callable] = None) -> list:
    """The OS tools that run commands, registered under `SOURCE` with the file tools: `shell`, and `command` beside it
    (see `Shell`, `Command`)."""
    return [Shell(containment, folders, settings, secrets, hosts, submit), Command()]


__all__ = ['ACTIONS', 'COVERED_NAMED', 'Command', 'INPUT_SHOWN', 'NOT_KEPT_WHILE_PLANNING', 'NOT_STOPPABLE', 'NO_RULES',
           'OUTSIDE', 'PROTECTED', 'READ_ONLY_SKILLS', 'READ_ONLY_WHILE_PLANNING', 'SCRIPT_BYTES', 'SECRET', 'SOURCE', 'STOP_SECONDS', 'Shell', 'UNSURE', 'covered_words', 'shell_tools']
