"""Tureen's tool that runs a command (step 7, WP-177): `shell`, of the source `os` beside the file tools, of the
`execute` class. Headless. Registered with them, listed nowhere until the New Agent, never offered to an outside MCP
client: a call the user types reaches it, and tests.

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
the whole kept as `text#n` (the result's artifact), which `read` pages. A command that did not end with exit code 0,
or that was ended at its time limit or by a stop, is an error result with its output attached (the plan's tools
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

`runner.run` starts the command on the thread that calls `run`, the executor's thread for the call, and returns only
once the command has ended: bubblewrap's `--die-with-parent` is tied to that thread, which so lives as long as the
command. When the executor gives a call up at a stop, the thread goes on until the runner has ended the command.

Words a model reads are English and not translated; a question's words are."""
import logging
import os
import posixpath
import stat
from dataclasses import replace
from gettext import gettext as _, ngettext
from typing import Any, Callable, Iterable, Optional

from .. import flatpak
from ..cli.output import clean
from ..settings_registry import HIDE_HOME, NETWORK_PORTS
from . import commands, contain, host, paths, portal, runner
from . import git as git_tool
from . import os as reading
from .types import EXECUTE, INFO, SENT, WHERE, Preview, Risk, Tool, ToolContext, ToolError, ToolResult, note

log = logging.getLogger(__name__)

SOURCE = reading.SOURCE

# What makes a call asked every time (`_named`): a word outside the folders, protected, naming a file that holds
# secrets, or one that cannot be checked.
OUTSIDE, PROTECTED, SECRET, UNSURE = 'outside', 'protected', 'secret', 'unsure'
# What the result says of a command that was not contained (decision 3).
NOT_STOPPABLE = ('It was not contained: a command outside the sandbox may not be fully stoppable, and programs it '
                 'starts can outlive it.')
# How many of the files and folders covered for holding secrets the model is told by name (WP-191).
COVERED_NAMED = 5
# A result's code where the network rules could not be put on and nothing ran (WP-192).
NO_RULES = 'no_network_rules'


def _working(ctx: ToolContext) -> tuple:
    """(the run's folders, its working folder), or ToolError in words for a run with none."""
    folders = ctx.folders if ctx.folders is not None else paths.Folders()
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


class Shell(Tool):
    """`shell`: one command line, run in the working folder (see the module). `containment` gives the mode the daemon
    decided (`Engine.containment`, None for none); `folders` is the store of granted folders (`agent_folders`), for
    the working folder's row; `settings` the settings store, for the global `agent.hide_home`; `secrets` gives the
    credential store a folder's secret values are read from; `hosts` names a model's host in a question."""
    name = 'shell'
    description = ('Run a command line in the working folder, through sh, with no terminal and no input, and get its '
                   'exit code and the end of its output (standard output and error together, the last 200 lines or '
                   '16 KiB); a longer output is kept whole as text#n, which read pages. Where it runs is said in the '
                   'result: in a sandbox, where only the run\'s folders can be changed, .git is read-only and the '
                   'network is off unless the folder turns it on; or, where there is no sandbox, on this computer. '
                   'It is stopped at its time limit; timeout asks for longer, in seconds. Some commands are refused '
                   'whatever is allowed (those that end the session, use another user\'s rights or erase disks).')
    input_schema = {
        'type': 'object',
        'properties': {
            'command': {'type': 'string', 'minLength': 1, 'description': 'The command line to run, as sh reads it.'},
            'timeout': {'type': 'number', 'minimum': 1,
                        'description': 'Seconds it may take, when it needs longer than the usual limit.'},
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
        _git(command)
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
        return Risk(EXECUTE, where=where, command=command, contained=contained, network=network, ask_every=every)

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
                        'seconds': runner.limit(ctx.settings, args.get('timeout'))}, tuple(words))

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
            _git(risk.command)
            folders, working = _working(ctx)
        except ToolError as exc:
            return ToolResult(error=str(exc))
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
        if contained and _flatpak(mode):
            return self._in_flatpak(args, ctx, cancel, risk, folders, working, row)
        facts = host.mode(mode) if contained else None
        if facts is not None:
            return self._on_host(args, ctx, cancel, risk, folders, working, row, facts)
        found = contain.Scan()
        rules = contain.Rules()
        if contained:
            try:
                call = self._call(ctx, risk, folders, working, row)
                rules = call.rules if call.network else rules
                form, found = contain.prepared(call, cancel=cancel)
            except contain.Refused as exc:
                return ToolResult(error=str(exc), code='uncontainable')
        else:
            form = runner.PLAIN
        watch = None
        try:
            watch = git_tool.Watch(working, folders, self.folders, contained)
        except Exception:
            log.exception('The folders of a command could not be made ready to check')
        try:
            variables, hidden = runner.environment(row, self.secrets())
            ran = runner.run(risk.command, working, cwd=working, form=form,
                             seconds=runner.limit(ctx.settings, args.get('timeout')), variables=variables,
                             hidden=hidden, cancel=cancel, progress=ctx.progress, store=ctx.store_artifact,
                             started=watch.take if watch is not None else None)
        except runner.NotRun as exc:
            return ToolResult(error=str(exc), code=exc.reason)
        if rules.active and contain.failed_closed(ran.code, ran.tail):
            return _unguarded(ran, risk.network)
        held, notes = self._checked(watch, cancel)
        return _result(ran, contained, risk.network, held, notes, found, working)

    def _in_flatpak(self, args, ctx: ToolContext, cancel: Any, risk: Risk, folders: paths.Folders, working: str,
                    row: Optional[dict]) -> ToolResult:
        """The command in the Flatpak's sandbox, through the portal (see the module)."""
        try:
            folders = _in_reach(folders)[0]
            writable, read_only, identities = _exposed(folders, cancel)
        except ToolError as exc:
            return ToolResult(error=str(exc), code='uncontainable')
        except contain.Refused as exc:
            return ToolResult(error=str(exc), code='uncontainable')
        watch = None
        try:
            watch = git_tool.Watch(working, folders, self.folders, True)
        except Exception:
            log.exception('The folders of a command could not be made ready to check')
        try:
            variables, hidden = portal.environment(row, self.secrets(), paths.home_folder())
            ran = portal.run(risk.command or '', working, where=portal.NETWORK_WHERE if risk.network else
                             portal.NO_NETWORK_WHERE, cwd=working,
                             seconds=runner.limit(ctx.settings, args.get('timeout')), variables=variables,
                             hidden=hidden, cancel=cancel, progress=ctx.progress, store=ctx.store_artifact,
                             network=risk.network, writable=writable, read_only=read_only, expected=identities,
                             started=watch.take if watch is not None else None)
        except runner.NotRun as exc:
            return ToolResult(error=str(exc), code=exc.reason)
        held, notes = self._checked(watch, cancel)
        return _result(ran, True, risk.network, held, notes)

    def _on_host(self, args, ctx: ToolContext, cancel: Any, risk: Risk, folders: paths.Folders, working: str,
                 row: Optional[dict], facts: Any) -> ToolResult:
        """The command in this computer's sandbox, from the Flatpak with host access (WP-187, `tools.host`)."""
        try:
            call, found, where = host.prepared(self._call(ctx, risk, folders, working, row), facts, cancel)
        except contain.Refused as exc:
            return ToolResult(error=str(exc), code='uncontainable')
        watch = None
        try:
            watch = git_tool.Watch(working, folders, self.folders, True)
        except Exception:
            log.exception('The folders of a command could not be made ready to check')
        try:
            variables, hidden = host.environment(row, self.secrets(), call.home)
            ran = host.run(host.Contained(call, found, risk.command or '', facts), working, where=where,
                           seconds=runner.limit(ctx.settings, args.get('timeout')), variables=variables,
                           hidden=hidden, cancel=cancel, progress=ctx.progress, store=ctx.store_artifact,
                           started=watch.take if watch is not None else None)
        except runner.NotRun as exc:
            return ToolResult(error=str(exc), code=exc.reason)
        if call.network and call.rules.active and contain.failed_closed(ran.code, ran.tail):
            return _unguarded(ran, risk.network)
        held, notes = self._checked(watch, cancel)
        return _result(ran, True, risk.network, held, notes, found, working)

    def _checked(self, watch: Any, cancel: Any) -> tuple:
        """(what the check after the command found and holds, notes to say) (see the module, `git.checked`)."""
        return git_tool.checked(watch, self.folders, self.submit, cancel)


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


def _exposed(folders: paths.Folders, cancel: Any) -> tuple:
    """(the writable folders, the read-only ones, the identity of each) the Flatpak's sandbox is given: the run's
    folders as granted, and read-only inside them every `.git` and folder of linked files the walk finds, each with
    the (device, inode) it has reached from `/` through no link, which `portal.run` checks the descriptor it sends
    against (a link swapped in between is refused there); contain.Refused, in words, for a Unix socket in them (the
    portal cannot cover one), for a walk past its bounds, and for a folder a link now stands in place of."""
    shown = paths.Folders(folders.working, tuple(replace(grant, show_secrets=True) for grant in folders.granted), ())
    found = contain.scan(shown, cancel)
    if found.sockets:
        raise contain.Refused(f'Commands cannot run in {folders.working}: it holds a Unix socket '
                              f'({clean(found.sockets[0])}), which the Flatpak\'s sandbox cannot keep a command from '
                              'reaching. Remove it to run commands.', contain.SOCKETS)
    writable = [grant.path for grant in folders.granted if grant.trust != 'read_only']
    read_only = [grant.path for grant in folders.granted if grant.trust == 'read_only']
    read_only += [path for path in (*found.gits, *found.links) if path not in read_only]
    identities: dict = {}
    for path in (*writable, *read_only):
        found_at = _identity(path, path in writable)
        if found_at is None:
            raise contain.Refused(f'Commands cannot run: {clean(path)} is no longer the folder or file that was '
                                  'granted or found: a link stands in its place, or on the way to it.', contain.CHANGED)
        identities[path] = found_at
    return writable, read_only, identities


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


def _git(command: str) -> None:
    """ToolError, in words naming the git tool, for a command line that runs a git a command may not (see the
    module)."""
    refused = commands.git_refused(commands.parse(command))
    if refused is None:
        return
    rule = (f'a command may run git only to read, with these subcommands: {", ".join(commands.GIT_READS)} (and none '
            f'of the options {", ".join((*commands.GIT_GLOBAL_REFUSED, *commands.GIT_READ_REFUSED))}); to change the '
            'repository use the git tool: git{operation: …}, for example git{operation: "commit", message: "…"}.')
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
            notes: Iterable[str] = (), covered: contain.Scan = contain.Scan(), working: str = '/') -> ToolResult:
    """The call's result from how the command went (see the module), what the check after it found, and what was
    covered for it."""
    words = ran.words()
    if not contained:
        words += '\n' + NOT_STOPPABLE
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
    if ran.timed_out or ran.cancelled or ran.failed or ran.code != 0:
        code = ('timed_out' if ran.timed_out else 'cancelled' if ran.cancelled else 'unwatched' if ran.failed
                else 'exit')
        return ToolResult(error=words, code=code, artifact=ran.artifact, facts=facts)
    return ToolResult(summary=words, artifact=ran.artifact, facts=facts)


def shell_tools(containment: Optional[Callable[[], Any]] = None, folders: Any = None, settings: Any = None,
                secrets: Optional[Callable[[], Any]] = None, hosts: Any = None,
                submit: Optional[Callable] = None) -> list:
    """The OS tool that runs commands, registered under `SOURCE` with the file tools (see `Shell`)."""
    return [Shell(containment, folders, settings, secrets, hosts, submit)]


__all__ = ['COVERED_NAMED', 'NOT_STOPPABLE', 'NO_RULES', 'OUTSIDE', 'PROTECTED', 'SECRET', 'SOURCE', 'Shell', 'UNSURE',
           'covered_words', 'shell_tools']
