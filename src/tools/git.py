"""Tureen's git tool (step 7, WP-178): `git{operation, …}`, of the source `os` beside the file tools and `shell`.
Headless. Registered with them, listed nowhere until the New Agent, never offered to an outside MCP client: a call the
user types reaches it, and tests. Local work only: no operation reaches a remote (fetch, pull and push are WP-179's),
and in the Flatpak there is none (WP-187).

**Operations.** Reading: `status`, `diff`, `log`, `show`. Changing: `add`, `commit`, `branch` (create one, or list
them; no deletion), `switch` (to a branch, or a new one), `restore` (the working tree from the index, or the index
from HEAD: never from another source), `stash` (`push`, `list`, and `pop` or `apply` of the latest). Each takes its own
fields (`FIELDS`), and a field another operation takes is refused. **The model never writes a git command line:**
Tureen builds the arguments (`arguments`); every value that begins with `-` is refused but a `message`, which goes as
`--message=…`; a NUL is refused in any; a branch name and a revision are checked as git's ref rules have them (no `..`,
`:`, `@{`, control characters, and for a branch no `~` or `^`), and `show` and `log` take a commit alone (`^{commit}`
is put after the revision, so a blob's or a tree's name fails in git's words); every path is taken against the working
folder (`tools.paths`), must lie in it once its links are followed, not in a `.git` nor one of Tureen's own folders,
and goes after `--` as a literal pathspec (`:(literal)`).

**Where.** Outside the sandbox, on this computer, by the runner's own form for it (`runner.run` with `argv`: git and
its arguments, no shell), in the working folder, which must be a granted folder and hold the repository at its top: a
`.git` folder (not a file, as a linked worktree or a submodule has, nor a link). **Which git** (`program`): the first
`git` on the absolute folders of the daemon's `PATH`, refused, in words, where it or the folder it is found in lies in
a granted folder that is not read-only (any of the folders store's, not this run's alone: another run's contained
command may write there), in a folder of this run or in Tureen's own; git is given a `PATH` of the absolute folders
of the daemon's, those inside the same folders left out (`safe_path`). **Its version** is read once per git (by its
path, size and time; `git version`, hardened as every other start) and below `FLOOR`, 2.36, it is refused in words
that say the version found: 2.36 is where `core.fsmonitor=false` is read as "off" (before it, a path to a program,
`false`); the other overrides are older (`core.hooksPath` 2.9, `protocol.allow` 2.12, `user.useConfigOnly` 2.8,
`maintenance.auto` 2.29, `switch` and `restore` 2.23, `GIT_OPTIONAL_LOCKS` 2.15, `GIT_COMMON_DIR` 2.5) but for
`safe.bareRepository` (2.38) and `GIT_NO_LAZY_FETCH` (2.44), which an older git ignores and which the pinned folders
and `protocol.allow=never` cover there. Its environment is the runner's fixed list (`runner.environment` with no
folder: the folder's own variables are not given to git), that `PATH`, and git's pins (`environment`): `GIT_DIR` and
`GIT_COMMON_DIR` the working folder's `.git`, `GIT_WORK_TREE` the working folder. Its time limit is the runner's; its
output the runner's tail, the whole kept as `text#n`; a failure is git's own words, cleaned.

**The hardening** is D15's set, exactly (`D15_OPTIONS` and `D15_ENVIRONMENT`: the folders pinned; `core.hooksPath`,
`core.fsmonitor`, `core.pager`, `core.editor`, `diff.ignoreSubmodules`, `submodule.recurse`; the global and system
configuration not read, no prompt, `PAGER` and `EDITOR`), and what this module adds (`ADDED_OPTIONS`,
`ADDED_ENVIRONMENT`, `--no-pager`, and each operation's own flags): `sequence.editor` and `GIT_SEQUENCE_EDITOR` (no
editor), `core.attributesFile=/dev/null` (the user's global attributes are not read), `commit.gpgSign`, `tag.gpgSign`
and `log.showSignature` off and a fixed `--format` on `log`, `show` and `stash list` (no `format.pretty` or `pretty.*`
of the repository's can bring `%G?`), so nothing signs or verifies and no `gpg.program` runs (it is not refused: no
operation reaches it), `protocol.allow=never`, `GIT_NO_LAZY_FETCH` and `GIT_PROTOCOL_FROM_USER=0` (no transport, so no
`core.sshCommand`, `core.gitProxy`, `url.*.insteadOf`, remote helper or credential helper runs; `credential.helper`
emptied besides), `gc.auto=0` and `maintenance.auto=false`, `status.submoduleSummary=false`, `--ignore-submodules=all`
and `--no-recurse-submodules` where an operation takes them, `color.ui=never` and `--no-color`, `user.useConfigOnly`
(git invents no author), `safe.bareRepository=explicit` (D15's m22), `GIT_ATTR_NOSYSTEM`, `GIT_OPTIONAL_LOCKS=0`,
`GIT_PAGER`; `--no-ext-diff --no-textconv` on every operation that prints a patch (`diff`, `show`), so `diff.external`
runs nothing; `--no-verify` and `--no-gpg-sign` on `commit`. **Ignored files:** the user's global ignore file named by
`core.excludesFile` is not read (the global configuration is not); git's default one, `~/.config/git/ignore` (the
daemon's `HOME`; `XDG_CONFIG_HOME` is not given), is read, as git reads it for anyone.

**The repository's own configuration** can name programs too. A `-c` on the command line beats it, which covers the
keys above (and `core.worktree`, which the pinned `GIT_WORK_TREE` beats). What no override can reach is refused:
before every operation the repository's configuration (its own and its worktree's; the user's global and the system's
are not read) is listed with includes not followed (`git config --list -z --no-includes`, read by NUL: every record
must be a key, with its value after a line break; one that is not, as anything git writes to its error stream, which
the runner reads with the output, and a git that does not end with 0 refuse), and a key of `REFUSED_KEYS` stops the
operation, in words that name it: `include.path` and `includeIf.*.path` (a file anywhere may set anything),
`filter.*.clean`, `.smudge`, `.process`, `diff.*.command`, `.textconv`, `merge.*.driver` (drivers of any name, chosen by
`.gitattributes`), `hook.*` (hooks set in the configuration) and `protocol.*.allow` (it would beat
`protocol.allow=never`, for one transport). Left as they are, since none of these operations reaches them: `alias.*`
(git runs no alias named as a command of its own, and the tool runs those alone), `trailer.*.command` (only with
`--trailer`), `submodule.*.update` (only `submodule update`), `uploadpack.*` and `receive.*` (a server's),
`core.alternateRefsCommand` (a fetch's or a push's), `difftool.*`, `mergetool.*`, `sendemail.*`, `web.browser` and
`gpg.*program` (see above). **Filters the tool cannot see:** a `filter=` in any `.gitattributes` of the working folder
(by the bounded walk) or in `.git/info/attributes` refuses `add`, `commit`, `switch`, `restore` and `stash` (but
`list`), in words naming the file: git-lfs and the other filters are set in the user's configuration, which the tool
does not read, so git would store or write the files unfiltered. Reading goes on.

**Who a commit is by** is the repository's own `user.name` and `user.email`: with either missing the commit is refused
in words and none is made; git invents none (`user.useConfigOnly`), and the global configuration, where they usually
are, is not read. A repository that asks for signed commits gets an unsigned one, and the result says so.

**Repositories the folder did not have** (`agent_folders.repositories`): the tool works only on the repository at the
top of the working folder, and only when the granted folder's record holds it; before every operation the working
folder is walked again (`contain.git_entries`, bounded) and a repository that is not in the record (a `.git`, or a
folder holding a bare repository's `HEAD`, `objects` and `refs`), planted in a subfolder, refuses the call. A folder
with no record (granted before the record was kept, or too large to look through) refuses until a window has it
looked at again (`folders/update` with `repositories: "rescan"`, WP-183's button). **A check after each command**
(`Watch`, used by `shell` for a contained command and for one that is not): its "before" is taken once the command
holds its folder (`runner.run`'s `started`), at the top of the working folder, of every folder of the run it may
change (every folder of the run, not contained) and of each repository their records hold, up to `WATCHED`; after,
a `.git` that became a file or a link or another folder (or a new one), a new `.git/commondir`, new top-level entries
in `.git` that git does not make itself (`GIT_OWN`), new folders in `.git/modules` or `.git/worktrees`, a changed
`.gitmodules`, a rebase left pending, and, by the walk of each of those folders, a repository not in its record. What
it finds is said in the command's result and kept with the folder (`agent_folders.hold_git`), and the tool refuses the
folder until the same window call. A walk that cannot finish (too large, too slow, stopped) holds nothing: the result
says the folder could not be checked, and the tool's own checks before each operation remain. **Never continued:** no
operation continues, aborts or skips a rebase, a merge, a cherry-pick, a revert or a bisect; with one pending
(`PENDING`) the changing operations are refused in words.

**Who asks.** A reading operation is a read of the working folder (class `read`: it runs where a read runs). A
changing operation is a write to the working folder (class `write`: refused in a `read_only` folder, asked once a run
in an `ask` one, unasked in a `trusted` one); its question shows the operation, the paths, the message, the name
(`preview`), for `add` what it would stage (`git status`, up to `SHOWN` names and a count) and for a `restore` of the
working tree the files whose changes it would discard. **Files that hold secrets** (C9, `tools.os.secret`, the user's
patterns too): `diff`, `show` and `add` list what they would touch, and each such file is left out by an exclude
pathspec unless a path names it exactly, the result saying which were left out; one named exactly is asked about every
time (a read for `diff` and `show`, a change for `add`, in their words), and the others stay left out. **Work Tureen
cannot put back:** `restore` of the working tree discards changes with no record of `file_changes`, so it is asked
about every time with the files it discards; the results of `restore`, `switch` and `stash pop` and `apply` say that
Tureen's revert does not cover what git changed. A typed call is the approval (decision 6); none of the refusals is
lifted for it.

**What stays open,** as D15 found it, for git outside the tool: a program in the work tree that the user's own
configuration (or a hook, a Makefile, a script) names and runs (D15's m13: refused by the tool only where the
repository's own configuration names it, as a filter or driver; the global configuration is not read by the tool, but
a `git` the user types reads it), and a rebase left pending whose to-do list a `git rebase --continue` the user types
would carry out (m20: the tool never continues one, and the check after a command says when one is left). A
repository planted in a subfolder still meets a `git status` the user types there; the tool refuses it. The checks and
the operation are several runs of git, and a command run outside the sandbox in the same folder between them is not
seen (commands in one folder run one at a time, the git tool's among them). A file whose name holds a control
character cannot be named exactly to git by Tureen (git's list of names comes cleaned), so a secret file named so
may escape its exclusion where a path names another file of the same pattern. What the model reads is English; what a
person reads is translated."""
import fnmatch
import hashlib
import logging
import os
import posixpath
import re
import stat
import threading
from dataclasses import dataclass
from gettext import gettext as _
from typing import Any, Callable, Iterable, Optional

from .. import flatpak
from ..cli.output import MARK, clean
from . import contain, paths, runner
from . import os as reading
from .types import INFO, READ, WHERE as RUNS_WHERE, WRITE, Preview, Risk, Tool, ToolContext, ToolError, ToolResult, note

log = logging.getLogger(__name__)

SOURCE = reading.SOURCE
READING = ('status', 'diff', 'log', 'show')
CHANGING = ('add', 'commit', 'branch', 'switch', 'restore', 'stash')
OPERATIONS = READING + CHANGING
# Each operation's own fields, and those it must have.
FIELDS = {'status': (), 'diff': ('paths', 'staged'), 'log': ('count', 'ref', 'paths'), 'show': ('ref', 'paths'),
          'add': ('paths',), 'commit': ('message',), 'branch': ('name',), 'switch': ('name', 'create'),
          'restore': ('paths', 'staged'), 'stash': ('action', 'message')}
REQUIRED = {'add': ('paths',), 'commit': ('message',), 'switch': ('name',), 'restore': ('paths',),
            'stash': ('action',)}
STASH_ACTIONS = ('push', 'list', 'pop', 'apply')
LOG_COUNT = 20
LOG_MOST = 200
# Where git runs, in words for the model and the record (CF6).
WHERE = 'on this computer, outside the sandbox, as Tureen\'s git tool'
FORM = runner.Form((), WHERE)
# How long a question's preview waits for git, at most; how many names it shows.
PREVIEW_SECONDS = 10.0
SHOWN = 50
# How long a run's start waits at most for the look at its repository's uncommitted changes (C10, `Git.uncommitted`).
UNCOMMITTED_SECONDS = 3.0
# The most files that hold secrets an operation leaves out by name.
LEFT_OUT_MOST = 500
# The oldest git the tool runs (see the module).
FLOOR = (2, 36)

# D15's hardened set ("pinned, no submodules", experiments/d15): the options and the environment, as measured.
D15_OPTIONS = (('core.hooksPath', '/dev/null'), ('core.fsmonitor', 'false'), ('core.pager', 'cat'),
               ('core.editor', 'true'), ('diff.ignoreSubmodules', 'all'), ('submodule.recurse', 'false'))
D15_ENVIRONMENT = (('GIT_CONFIG_GLOBAL', '/dev/null'), ('GIT_CONFIG_NOSYSTEM', '1'), ('GIT_TERMINAL_PROMPT', '0'),
                   ('PAGER', 'cat'), ('EDITOR', 'true'))
# What this module adds to it (see the module).
ADDED_OPTIONS = (('sequence.editor', 'true'), ('core.attributesFile', '/dev/null'), ('commit.gpgSign', 'false'),
                 ('tag.gpgSign', 'false'), ('log.showSignature', 'false'), ('protocol.allow', 'never'),
                 ('credential.helper', ''), ('gc.auto', '0'), ('maintenance.auto', 'false'),
                 ('status.submoduleSummary', 'false'), ('color.ui', 'never'), ('user.useConfigOnly', 'true'),
                 ('safe.bareRepository', 'explicit'))
ADDED_ENVIRONMENT = (('GIT_PAGER', 'cat'), ('GIT_SEQUENCE_EDITOR', 'true'), ('GIT_ATTR_NOSYSTEM', '1'),
                     ('GIT_OPTIONAL_LOCKS', '0'), ('GIT_NO_LAZY_FETCH', '1'), ('GIT_PROTOCOL_FROM_USER', '0'))
# The flags of an operation that prints a patch; the fixed formats of those that print commits.
PATCH = ('--no-ext-diff', '--no-textconv', '--no-color')
LOG_FORMAT = '--format=%h %ad %an%d%n    %s'
SHOW_FORMAT = '--format=commit %H%nAuthor: %an <%ae>%nDate:   %ad%n%n%w(0,4,4)%B'
STASH_FORMAT = '--format=%gd: %gs'
# The keys of the repository's configuration that refuse an operation (see the module): (section, whether a
# subsection is there, None for either, the names; None for any).
REFUSED_KEYS = (('include', False, ('path',)), ('includeif', True, ('path',)),
                ('filter', True, ('clean', 'smudge', 'process')), ('diff', True, ('command', 'textconv')),
                ('merge', True, ('driver',)), ('hook', None, None), ('protocol', True, ('allow',)))
# A key as `git config --list` writes it: a section, a subsection that may hold anything but a line break, a name.
_KEY = re.compile(r'[A-Za-z0-9-]+(?:\.[^\n]*)?\.[A-Za-z][A-Za-z0-9-]*')
# What git makes at the top of a `.git` folder itself (git 2.39 to 2.56): a new name besides these is a finding
# (`changes`). `commondir` and `config.worktree` are not among them; `modules`, `worktrees`, `rebase-merge` and
# `rebase-apply` are looked at on their own besides.
GIT_OWN = frozenset((
    'HEAD', 'config', 'description', 'hooks', 'info', 'objects', 'refs', 'logs', 'index', 'packed-refs', 'ORIG_HEAD',
    'FETCH_HEAD', 'MERGE_HEAD', 'MERGE_MSG', 'MERGE_MODE', 'MERGE_RR', 'MERGE_AUTOSTASH', 'AUTO_MERGE',
    'CHERRY_PICK_HEAD', 'REVERT_HEAD', 'REBASE_HEAD', 'BISECT_LOG', 'BISECT_START', 'BISECT_TERMS', 'BISECT_NAMES',
    'BISECT_EXPECTED_REV', 'BISECT_ANCESTORS_OK', 'BISECT_RUN', 'BISECT_FIRST_PARENT', 'BISECT_HEAD',
    'COMMIT_EDITMSG', 'SQUASH_MSG', 'TAG_EDITMSG', 'NOTES_MERGE_PARTIAL', 'NOTES_MERGE_REF', 'NOTES_MERGE_WORKTREE',
    'NOTES_EDITMSG', 'EDIT_DESCRIPTION', 'sequencer', 'rr-cache', 'shallow', 'branches', 'remotes', 'gc.log', 'gc.pid',
    'lfs', 'gitk.cache', 'reftable', 'lost-found', 'fsmonitor--daemon', 'fsmonitor--daemon.ipc', 'index.lock',
    'modules', 'worktrees', 'rebase-merge', 'rebase-apply'))
_GIT_OWN_FORMS = re.compile(r'.*\.lock|sharedindex\.[0-9a-f]+|index\.stash\.[0-9]+|next-index-[0-9]+\.lock')
# What a pending operation leaves at the top of `.git`, and what it is, in words.
PENDING = (('rebase-merge', 'a rebase'), ('rebase-apply', 'a rebase or an am'), ('MERGE_HEAD', 'a merge'),
           ('CHERRY_PICK_HEAD', 'a cherry-pick'), ('REVERT_HEAD', 'a revert'), ('sequencer', 'a cherry-pick or revert'),
           ('BISECT_LOG', 'a bisect'))
# The operations a `filter=` in an attributes file refuses (`stash` but its `list`).
FILTERED = ('add', 'commit', 'switch', 'restore', 'stash')
_FILTER = re.compile(r'(?:^|\s)filter=')
# How many places a check after a command looks at, at most.
WATCHED = 100
# Words the refusals and results share.
LOOK_AGAIN = ('The user can have the folder looked at again in Tureen\'s window (its list of folders), which records '
              'the repositories it holds now.')
NOT_PUT_BACK = ('Tureen\'s revert does not cover what git changed here: put it back with git, or by hand, if '
                'needed.')
_CONTROL = re.compile(r'[\x00-\x1f\x7f]')
_SUFFIX = re.compile(r'(?:[~^][0-9]*)*$')
ATTRIBUTES_BYTES = GITMODULES_BYTES = 1024 * 1024
# The versions read, by the git's path, size and time.
_VERSIONS: dict = {}


def _plain(words: Iterable[str]) -> str:
    return ', '.join(clean(word) for word in words)


def _branch(name) -> Optional[str]:
    """Why `name` is no branch name git would take (its ref rules, `git check-ref-format --branch`), or None."""
    if not isinstance(name, str) or not name:
        return 'it is empty'
    if name.startswith('-'):
        return 'it begins with -'
    if _CONTROL.search(name) or ' ' in name:
        return 'it holds a space or a control character'
    bad = next((mark for mark in ('~', '^', ':', '?', '*', '[', '\\') if mark in name), None)
    if bad is not None:
        return f'it holds {bad}'
    if '..' in name or '@{' in name or name == '@':
        return 'it holds .. or @{, or is @'
    if name.startswith('/') or name.endswith(('/', '.', '.lock')) or '//' in name:
        return 'it begins or ends with /, ends with . or .lock, or holds //'
    if any(part.startswith('.') or part.endswith('.lock') for part in name.split('/')):
        return 'a part of it begins with . or ends with .lock'
    return None


def _revision(ref) -> Optional[str]:
    """Why `ref` is no revision the tool takes (a branch, a tag, a commit's name, HEAD, each with `~n` and `^n` after
    it), or None. `:` (a file in a commit), `..` (a range), `@{` (the reflog) and options are not taken."""
    if not isinstance(ref, str) or not ref:
        return 'it is empty'
    base = _SUFFIX.sub('', ref)
    if not base:
        return 'it names no commit'
    return _branch(base)


def _value(field: str, value) -> None:
    """ToolError, in words, for a field's value that holds a NUL, or begins with `-` but a message."""
    for text in (value if isinstance(value, list) else [value]):
        if isinstance(text, str) and text.startswith('-') and field != 'message':
            raise ToolError(f'{field} may not begin with -: values are never read as git options.')
        if isinstance(text, str) and '\0' in text:
            raise ToolError(f'{field} may not hold a NUL character.')


def asked(args: dict) -> dict:
    """The call's fields, checked (see the module): ToolError, in words, for an unknown operation, a field its
    operation does not take or must have, or a value that does not fit."""
    operation = args.get('operation')
    if operation not in FIELDS:
        raise ToolError(f'operation is one of {", ".join(OPERATIONS)}.')
    given = {key: value for key, value in args.items() if key != 'operation'}
    unknown = sorted(set(given) - set(FIELDS[operation]))
    if unknown:
        takes = ', '.join(FIELDS[operation]) or 'no other field'
        raise ToolError(f'{operation} does not take {", ".join(unknown)}: it takes {takes}.')
    missing = [field for field in REQUIRED.get(operation, ()) if field not in given]
    if missing:
        raise ToolError(f'{operation} needs {", ".join(missing)}.')
    for field, value in given.items():
        _value(field, value)
    if 'ref' in given:
        why = _revision(given['ref'])
        if why is not None:
            raise ToolError(f'ref {clean(str(given["ref"]))} is not taken: {why}. Give a branch, a tag or a commit, '
                            'with ~n or ^n after it if needed.')
    if 'name' in given:
        why = _branch(given['name'])
        if why is not None:
            raise ToolError(f'name {clean(str(given["name"]))} is not a branch name git takes: {why}.')
    if 'message' in given and (not isinstance(given['message'], str) or not given['message'].strip()):
        raise ToolError('message is text that is not empty.')
    if operation == 'stash' and given['action'] not in STASH_ACTIONS:
        raise ToolError(f'action is one of {", ".join(STASH_ACTIONS)}.')
    if operation == 'stash' and 'message' in given and given['action'] != 'push':
        raise ToolError('message is for action push alone.')
    if 'count' in given and (isinstance(given['count'], bool) or not isinstance(given['count'], int)
                             or not 1 <= given['count'] <= LOG_MOST):
        raise ToolError(f'count is a whole number from 1 to {LOG_MOST}.')
    return {'operation': operation, **given}


def _hits(path: str, pattern: str) -> bool:
    """Whether `path` matches the one secret pattern `pattern`, as `tools.os.secret` matches its patterns."""
    parts = [part.casefold() for part in path.split('/') if part]
    wanted = [part.casefold() for part in str(pattern).split('/') if part]
    if not wanted:
        return False
    for start in range(len(parts) - len(wanted) + 1):
        if (all(fnmatch.fnmatchcase(part, want) for part, want in zip(parts[start:], wanted))
                and (start + len(wanted) == len(parts) or wanted[-1] == '*')):
            return True
    return False


def _glob(pattern: str) -> str:
    """A secret pattern (`tools.os.secret`) as a glob pathspec matching it in any folder."""
    parts = [part for part in pattern.split('/') if part]
    if parts and parts[-1] == '*' and len(parts) > 1:
        return '**/' + '/'.join(parts[:-1]) + '/**'
    return '**/' + '/'.join(parts)


def patterns(extra: Iterable[str] = ()) -> list:
    """The patterns of files that hold secrets: Tureen's and the user's (`extra`)."""
    return [pattern for pattern in (*reading.SECRET_PATTERNS, *extra) if isinstance(pattern, str) and pattern.strip('/')]


def excludes(extra: Iterable[str] = (), named: Iterable[str] = (), listed: Iterable[str] = ()) -> tuple:
    """The exclude pathspecs that leave out every file whose name matches a pattern of files that hold secrets but
    those named exactly (`named`, relative paths): a glob for each pattern no named file matches, and for those that
    one does, each file of `listed` (relative paths git gave) that matches it and is not named."""
    named, listed = list(named), list(listed)
    made = []
    held = []
    for pattern in patterns(extra):
        if any(_hits(name, pattern) for name in named):
            held.append(pattern)
        else:
            made.append(f':(exclude,glob,icase){_glob(pattern)}')
    for name in listed:
        if name not in named and any(_hits(name, pattern) for pattern in held):
            made.append(f':(exclude,literal){name}')
    return tuple(made)


def arguments(fields: dict, specs: Iterable[str] = (), left_out: Iterable[str] = ()) -> list:
    """git's arguments after its own options (`front`) for checked `fields` (`asked`): `specs` the paths as
    pathspecs, `left_out` the exclude pathspecs of what holds secrets. Pure."""
    operation = fields['operation']
    specs, left_out = list(specs), list(left_out)
    if operation == 'status':
        return ['status', '--short', '--branch', '--ignore-submodules=all']
    if operation == 'diff':
        return ['diff', *PATCH, '--ignore-submodules=all', *(['--cached'] if fields.get('staged') else []), '--',
                *specs, *left_out]
    if operation == 'log':
        return ['log', f'--max-count={fields.get("count", LOG_COUNT)}', '--no-color', '--date=short', LOG_FORMAT,
                *([fields['ref'] + '^{commit}'] if 'ref' in fields else []), '--', *specs]
    if operation == 'show':
        return ['show', *PATCH, '--ignore-submodules=all', SHOW_FORMAT, fields.get('ref', 'HEAD') + '^{commit}', '--',
                *specs, *left_out]
    if operation == 'add':
        return ['add', '--', *specs, *left_out]
    if operation == 'commit':
        return ['commit', '--no-verify', '--no-gpg-sign', f'--message={fields["message"]}']
    if operation == 'branch':
        if 'name' not in fields:
            return ['branch', '--list', '--no-color', '--no-column']
        return ['branch', '--no-track', '--', fields['name']]
    if operation == 'switch':
        return ['switch', '--no-guess', '--no-recurse-submodules', *(['--create'] if fields.get('create') else []),
                fields['name']]
    if operation == 'restore':
        return ['restore', '--staged' if fields.get('staged') else '--worktree', '--no-recurse-submodules', '--',
                *specs]
    action = fields['action']
    if action == 'push':
        return ['stash', 'push', *([f'--message={fields["message"]}'] if 'message' in fields else [])]
    if action == 'list':
        return ['stash', 'list', '--no-color', STASH_FORMAT]
    return ['stash', action]


def listing(fields: dict, specs: Iterable[str] = ()) -> Optional[list]:
    """git's arguments after `front` that list, NUL after each, the files an operation would touch, for its files
    that hold secrets (`diff`, `show`, `add`); None for another. Pure."""
    operation, specs = fields['operation'], list(specs)
    if operation == 'diff':
        return ['diff', '--name-only', '-z', '--no-renames', *PATCH, '--ignore-submodules=all',
                *(['--cached'] if fields.get('staged') else []), '--', *specs]
    if operation == 'show':
        return ['show', '--name-only', '-z', '--no-renames', '--format=', *PATCH, '--ignore-submodules=all',
                fields.get('ref', 'HEAD') + '^{commit}', '--', *specs]
    if operation == 'add':
        return ['ls-files', '-z', '--modified', '--others', '--deleted', '--exclude-standard', '--', *specs]
    return None


def front(program: str) -> list:
    """git and its own options, before an operation's: no pager, and every `-c` of the hardening."""
    made = [program, '--no-pager']
    for key, value in (*D15_OPTIONS, *ADDED_OPTIONS):
        made += ['-c', f'{key}={value}']
    return made


def safe_path(path: str, unsafe: Iterable[str] = ()) -> str:
    """`path` (a `PATH`) with its absolute folders alone, and none inside `unsafe`."""
    unsafe = list(unsafe)
    kept = [folder for folder in path.split(':') if os.path.isabs(folder)
            and not any(paths.within(os.path.normpath(folder), place) for place in unsafe)]
    return ':'.join(dict.fromkeys(kept))


def environment(working: str, environ: Optional[dict] = None, unsafe: Iterable[str] = ()) -> dict:
    """git's environment: the runner's fixed list (no folder's values) with its `PATH` made safe (`safe_path`), then
    D15's and the added pins, with the working folder's repository pinned (see the module)."""
    made = runner.environment(None, None, environ)[0]
    made['PATH'] = safe_path(made.get('PATH', ''), unsafe)
    dot = os.path.join(working, '.git')
    made.update(D15_ENVIRONMENT)
    made.update(ADDED_ENVIRONMENT)
    made.update({'GIT_DIR': dot, 'GIT_COMMON_DIR': dot, 'GIT_WORK_TREE': working})
    return made


def entries(text: str) -> list:
    """The (key, value) records of `git config --list -z` as the runner gives it (each NUL made `MARK`), a key with
    no value having None; ValueError for a record that is not a key's, or for output that does not end with one."""
    records = text.split(MARK)
    if records[-1] != '':
        raise ValueError(records[-1][:80])
    found = []
    for record in records[:-1]:
        key, has_value, value = record.partition('\n')
        if not _KEY.fullmatch(key):
            raise ValueError(record[:80])
        found.append((key, value if has_value else None))
    return found


def refused_key(key: str) -> bool:
    """Whether a key of the repository's configuration refuses an operation (`REFUSED_KEYS`)."""
    section, _dot, rest = key.partition('.')
    sub, _dot, name = rest.rpartition('.')
    for wanted, has_sub, names in REFUSED_KEYS:
        if (section.lower() == wanted and (has_sub is None or has_sub == bool(sub))
                and (names is None or name.lower() in names)):
            return True
    return False


def values(found: Iterable[tuple]) -> dict:
    """The last value of each key with no subsection among `entries`' records, by its name in lower case."""
    return {key.lower(): value for key, value in found if key.count('.') == 1}


def _true(value: Optional[str]) -> bool:
    return value is None or value.strip().lower() in ('true', 'yes', 'on', '1')


def program(path: str, unsafe: Iterable[str] = ()) -> str:
    """The git that runs: the first `git` on the absolute folders of `path` (the daemon's `PATH`), resolved.
    ToolError, in words, for none, and for one in or found in a folder of `unsafe` (see the module)."""
    unsafe = list(unsafe)
    for folder in path.split(':'):
        if not os.path.isabs(folder):
            continue
        found = os.path.join(folder, 'git')
        if os.path.isfile(found) and os.access(found, os.X_OK):
            real = os.path.realpath(found)
            if any(paths.within(place, unsafe_place) for place in (real, os.path.normpath(folder),
                                                                    os.path.realpath(folder))
                   for unsafe_place in unsafe):
                raise ToolError(f'The git found first on the daemon\'s PATH, {clean(found)}, lies in a folder that a '
                                'run may change or in Tureen\'s own, so it is not run.')
            return real
    raise ToolError('There is no git on this computer (none on the daemon\'s PATH), so the git tool cannot work. Git '
                    'is not part of Tureen: it is installed from the system\'s packages.')


def version_of(text: str) -> Optional[tuple]:
    """The version `git version` printed, as numbers, or None."""
    match = re.search(r'git version (\d+)\.(\d+)(?:\.(\d+))?', text)
    return tuple(int(part or 0) for part in match.groups()) if match is not None else None


def attributes_filter(files: Iterable[str]) -> Optional[str]:
    """The first of `files` (attributes files) that names a `filter=`, or cannot be read; None for none."""
    for path in files:
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        except FileNotFoundError:
            continue
        except OSError:
            return path
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return path
            text = os.read(fd, ATTRIBUTES_BYTES).decode('utf-8', 'replace')
        except OSError:
            return path
        finally:
            os.close(fd)
        if any(_FILTER.search(line) for line in text.splitlines() if not line.lstrip().startswith('#')):
            return path
    return None


@dataclass(frozen=True)
class _Path:
    """A path a call names: as given against the working folder, resolved, relative to the working folder, its
    pathspec, and whether its name matches a pattern of files that hold secrets."""
    given: str
    resolved: str
    relative: str
    spec: str
    secret: bool


@dataclass(frozen=True)
class _State:
    """Where a call works: the run's folders, the working folder, its `paths.Where`, and its granted folder's row."""
    folders: paths.Folders
    working: str
    where: paths.Where
    row: dict


@dataclass
class _Plan:
    """What a call's checks with git found: git, the folders it may not come from, the repository's configuration,
    the exclude pathspecs of files that hold secrets and those files by name."""
    git: str
    unsafe: list
    config: dict
    left_out: tuple = ()
    secrets: tuple = ()


class _Stop:
    """A stop for a look the caller no longer waits for: what the runner and the walk ask (`is_cancelled`)."""

    def __init__(self) -> None:
        self.event = threading.Event()

    def is_cancelled(self) -> bool:
        return self.event.is_set()


def _pending(dot: str) -> Optional[str]:
    return next((what for name, what in PENDING if os.path.lexists(os.path.join(dot, name))), None)


class Git(Tool):
    """`git`: one operation on the working folder's repository (see the module). `folders` is the store of granted
    folders (`agent_folders`), for the folder's record and the folders a git may not come from; `submit(job)` runs
    one of its writes on the storage writer, guarded (as `os_write`'s); `hosts` names a model's host in a question."""
    name = 'git'
    description = (
        'Work with the git repository at the top of the working folder, outside the sandbox. operation is one of: '
        'status; diff {paths, staged: the staged changes}; log {count: 1 to 200, default 20; ref; paths}; show {ref, '
        'default HEAD; paths}; add {paths}; commit {message}: commits what is staged; branch {name}: makes a branch at '
        'HEAD, or lists them with no name; switch {name, create: make it first}; restore {paths, staged}: puts the '
        'working tree back as staged, discarding changes (asked every time), or with staged unstages them; stash '
        '{action: push (with message), list, pop or apply, the latest}. Give only the fields of the operation. paths '
        'are inside the working folder; ref names a commit. Nothing reaches a remote; there is no merge, rebase, reset '
        'or deletion. Files that hold secrets are left out of diff, show and add unless a path names one exactly. The '
        'user\'s global git configuration is not read, nor a global ignore file it names (~/.config/git/ignore is). '
        'Commands in the shell may read git but not change it.')
    input_schema = {
        'type': 'object',
        'properties': {
            'operation': {'type': 'string', 'enum': list(OPERATIONS), 'description': 'What to do.'},
            'paths': {'type': 'array', 'items': {'type': 'string', 'minLength': 1}, 'minItems': 1,
                      'description': 'Files or folders, relative to the working folder.'},
            'staged': {'type': 'boolean', 'description': 'diff: the staged changes; restore: unstage.'},
            'count': {'type': 'integer', 'minimum': 1, 'maximum': LOG_MOST, 'description': 'log: how many commits.'},
            'ref': {'type': 'string', 'minLength': 1, 'description': 'A branch, tag or commit, with ~n or ^n.'},
            'message': {'type': 'string', 'minLength': 1, 'description': 'commit, stash push: the message.'},
            'name': {'type': 'string', 'minLength': 1, 'description': 'branch, switch: the branch.'},
            'create': {'type': 'boolean', 'description': 'switch: make the branch first.'},
            'action': {'type': 'string', 'enum': list(STASH_ACTIONS), 'description': 'stash: what to do.'},
        },
        'required': ['operation'],
        'additionalProperties': False,
    }
    kind = 'text'

    def __init__(self, folders: Any = None, submit: Optional[Callable] = None, hosts: Any = None):
        self.title = _('Git')
        self.folders, self.hosts = folders, hosts
        self.submit = submit or (lambda job: job())

    # What a call may work on.

    def _state(self, ctx: ToolContext, changing: bool) -> _State:
        """The call's working folder and its record, checked without starting anything (see the module); ToolError,
        in words."""
        if flatpak.in_flatpak():
            raise ToolError('There is no git tool in the Flatpak: it would need git on this computer, which the '
                            'Flatpak cannot start.')
        folders = ctx.folders if ctx.folders is not None else paths.Folders()
        working = folders.working
        if working is None:
            raise ToolError('The git tool works in the run\'s working folder, and this run has none.')
        where = folders.where(working)
        grant = where.grant
        row = (self.folders.get(grant.folder_id) if grant is not None and grant.folder_id is not None
               and self.folders is not None else None)
        if row is None:
            raise ToolError(f'The working folder {clean(working)} is not a granted folder, so the git tool does not '
                            'work in it.')
        if row['git_held']:
            raise ToolError('After a command in this folder, Tureen found what could make git run a program: '
                            + ' '.join(row['git_held']) + ' The git tool does not work in the folder until the user '
                            'has looked at it. ' + LOOK_AGAIN)
        dot = os.path.join(working, '.git')
        try:
            info = os.lstat(dot)
        except FileNotFoundError:
            raise ToolError(f'There is no repository at the top of the working folder: {clean(dot)} does not exist. '
                            'The git tool works only on the repository whose .git is there.') from None
        except OSError as exc:
            raise ToolError(f'{clean(dot)} cannot be looked at: {exc.strerror}.') from None
        if not stat.S_ISDIR(info.st_mode):
            kind = 'a link' if stat.S_ISLNK(info.st_mode) else 'a file'
            raise ToolError(f'{clean(dot)} is {kind}, not a folder (a linked worktree or a submodule has one), and the '
                            'git tool works only on a repository whose .git folder is at the top of the working '
                            'folder.')
        if os.path.lexists(os.path.join(dot, 'commondir')):
            raise ToolError(f'{clean(dot)} has a commondir file, which points git at another repository, so the git '
                            'tool does not work on it.')
        if row['repositories'] is None:
            raise ToolError(f'Tureen has no record of the repositories in {clean(row["path"])}: it was granted before '
                            'Tureen kept one, or was too large to look through. ' + LOOK_AGAIN)
        if dot not in row['repositories']:
            raise ToolError(f'{clean(dot)} was not in {clean(row["path"])} when the folder was granted or last '
                            'looked at, so the git tool does not work on it. ' + LOOK_AGAIN)
        pending = _pending(dot)
        if changing and pending is not None:
            raise ToolError(f'{pending.capitalize()} is under way in this repository. The git tool never continues, '
                            'aborts or skips one, and changes nothing while one is under way; the user can finish it '
                            'in a terminal.')
        return _State(folders, working, where, row)

    def _paths(self, fields: dict, state: _State, ctx: ToolContext) -> list:
        """The call's paths, each checked (see the module); ToolError, in words."""
        working = state.working
        extra = reading._added(ctx)
        made = []
        for path in fields.get('paths', ()):
            given = posixpath.normpath(path if posixpath.isabs(path) else posixpath.join(working, path))
            try:
                os.fsencode(given)
                where = state.folders.where(given)
            except (paths.PathError, UnicodeEncodeError, ValueError):
                raise ToolError(f'{reading._name(path)} is not a usable path.') from None
            if not paths.within(given, working) or not paths.within(where.path, working):
                raise ToolError(f'{reading._name(path)} leads to {reading._name(where.path)}, outside the working '
                                'folder, and the git tool names only paths inside it.')
            if paths.is_git(given) or where.protected is not None:
                raise ToolError(f'{reading._name(path)} is protected (a .git folder or one of Tureen\'s own), and the '
                                'git tool does not name it.')
            relative = posixpath.relpath(given, working)
            made.append(_Path(given, where.path, relative, ':(literal)' + relative,
                              reading.secret(where.path, extra) or reading.secret(given, extra)))
        return made

    def risk(self, args, ctx):
        fields = asked(args)
        operation = fields['operation']
        state = self._state(ctx, operation in CHANGING)
        named = self._paths(fields, state, ctx)
        secret = next((path for path in named if path.secret), None) if operation in ('diff', 'show', 'add') else None
        if operation in READING:
            if secret is not None:
                return Risk(READ, where=state.folders.where(secret.given), ask_every=True)
            return Risk(READ, where=state.where)
        if secret is not None:
            return Risk(WRITE, where=state.folders.where(secret.given), ask_every=True)
        if operation == 'restore' and not fields.get('staged'):
            return Risk(WRITE, where=state.where, ask_every=True,
                        ask_words=_('It discards uncommitted changes, which Tureen cannot put back, so it is asked '
                                    'about every time.'))
        return Risk(WRITE, where=state.where)

    # Running git.

    def _unsafe(self, state: _State) -> list:
        """The folders a git may not come from (see the module)."""
        made = [grant.path for grant in state.folders.granted if grant.trust != 'read_only']
        if self.folders is not None:
            made += [row['path'] for row in self.folders.folders() if row['trust'] != 'read_only']
        made += list(state.folders.own)
        return list(dict.fromkeys(made))

    def _quiet(self, argv: list, shown: str, state: _State, unsafe: list, seconds: float, cancel: Any) -> str:
        """Run git for the tool's own sake: all it printed; ToolError, in words, where it was not run, did not end
        with 0 or printed more than is kept."""
        kept: dict = {}

        def store(kind, text=None, **_given):
            kept['text'] = text or ''
            return 'kept'
        try:
            ran = runner.run(shown, state.working, cwd=state.working, form=FORM, seconds=seconds,
                             variables=environment(state.working, unsafe=unsafe), cancel=cancel, store=store,
                             argv=argv)
        except runner.NotRun as exc:
            raise ToolError(str(exc)) from None
        if ran.code != 0 or ran.timed_out or ran.cancelled or ran.failed:
            raise ToolError(f'{shown} did not work. ' + ran.words())
        if ran.left_out:
            raise ToolError(f'{shown} printed more than Tureen keeps, so it could not be checked.')
        return kept.get('text', '')

    def _version(self, git: str, state: _State, unsafe: list, seconds: float, cancel: Any):
        """ToolError, in words, for a git older than `FLOOR`, or one whose version cannot be read."""
        try:
            info = os.stat(git)
        except OSError as exc:
            raise ToolError(f'{clean(git)} cannot be looked at: {exc.strerror}.') from None
        key = (git, info.st_size, info.st_mtime_ns)
        found = _VERSIONS.get(key)
        if found is None:
            text = self._quiet([*front(git), 'version'], 'git version', state, unsafe, seconds, cancel)
            found = version_of(text)
            if found is None:
                raise ToolError(f'{clean(git)} did not say its version, so the git tool does not run it.')
            _VERSIONS[key] = found
        if found[:2] < FLOOR:
            raise ToolError(f'The git on this computer, {clean(git)}, is version {".".join(map(str, found))}; the '
                            f'git tool needs {FLOOR[0]}.{FLOOR[1]} or newer, where all of its safeguards hold.')

    def _config(self, git: str, state: _State, unsafe: list, seconds: float, cancel: Any) -> dict:
        """The repository's own configuration, the last value of each key with no subsection; ToolError, in words,
        where it sets a key that refuses an operation (`REFUSED_KEYS`) or cannot be read."""
        text = self._quiet([git, '--no-pager', 'config', '--list', '-z', '--no-includes'], 'git config --list',
                           state, unsafe, seconds, cancel)
        try:
            found = entries(text)
        except ValueError as exc:
            raise ToolError('git config --list printed what is not configuration (an error or a warning, or a value '
                            f'Tureen cannot read: {clean(str(exc))}), so the git tool does not run git here.') from None
        refused = sorted({key for key, _value in found if refused_key(key)})
        if refused:
            raise ToolError(f'The repository\'s own configuration sets {_plain(refused)}, which can make git run a '
                            'program that the git tool cannot switch off, so it does not run git here. The user can '
                            'remove it with git config --unset in a terminal.')
        return values(found)

    def _walked(self, state: _State, operation: str, fields: dict, cancel: Any):
        """ToolError, in words, for a repository in the working folder that the folder's record does not hold, and for
        an attributes file naming a filter where the operation changes files (see the module)."""
        try:
            found, attributes = contain.git_entries(state.working, state.folders.own, cancel)
        except contain.Refused as exc:
            raise ToolError(str(exc)) from None
        new = [path for path in found if path not in state.row['repositories']]
        if new:
            raise ToolError(f'The working folder holds a repository it did not hold when it was granted or last looked '
                            f'at: {_plain(new[:5])}{" and more" if len(new) > 5 else ""}. The git tool does not work '
                            'in it. ' + LOOK_AGAIN)
        if operation in FILTERED and fields.get('action') != 'list':
            named = attributes_filter([*attributes, os.path.join(state.working, '.git', 'info', 'attributes')])
            if named is not None:
                raise ToolError(f'{clean(named)} names a filter (filter=), or cannot be read. Filters such as git-lfs '
                                'are set in the user\'s own git configuration, which the git tool does not read, so '
                                f'git {operation} would store or write the files unfiltered; the git tool does not '
                                'run it here. Reading (status, diff, log, show) goes on.')

    def _plan(self, fields: dict, state: _State, named: list, ctx: ToolContext, seconds: float, cancel: Any) -> _Plan:
        """Every check with git before an operation (see the module); ToolError, in words."""
        operation = fields['operation']
        self._walked(state, operation, fields, cancel)
        unsafe = self._unsafe(state)
        git = program(runner.environment(None, None)[0].get('PATH', ''), unsafe)
        self._version(git, state, unsafe, seconds, cancel)
        plan = _Plan(git, unsafe, self._config(git, state, unsafe, seconds, cancel))
        listed = listing(fields, [path.spec for path in named])
        if listed is not None:
            text = self._quiet([*front(git), *listed], f'git {listed[0]} --name-only', state, unsafe, seconds,
                               cancel)
            extra = reading._added(ctx)
            exact = [path.relative for path in named if path.secret]
            names = [name for name in text.split(MARK) if name]
            secrets = [name for name in names if name not in exact
                       and reading.secret(os.path.join(state.working, name), extra)]
            if len(secrets) > LEFT_OUT_MOST:
                raise ToolError(f'git {operation} would touch more than {LEFT_OUT_MOST} files that hold secrets, which '
                                'is more than the git tool leaves out by name. Name fewer paths.')
            plan.left_out = excludes(extra, exact, names)
            plan.secrets = tuple(secrets)
        return plan

    def preview(self, args, ctx, risk):
        try:
            fields = asked(args)
            state = self._state(ctx, fields['operation'] in CHANGING)
            named = self._paths(fields, state, ctx)
        except ToolError:
            return None
        operation = fields['operation']
        if operation in READING:
            return None
        facts: dict = {'operation': operation, 'paths': [path.relative for path in named]}
        facts.update({key: fields[key] for key in ('message', 'name', 'create', 'staged', 'action') if key in fields})
        words: list = [note(RUNS_WHERE, _('It would run git {0} in {1}, on this computer and not in the sandbox.').format(
            operation, clean(state.working)))]
        if operation == 'restore' and not fields.get('staged'):
            discarded = self._listed(fields, state, named, ctx, 'restore')
            facts['discarded'] = discarded
            if discarded is None:
                words.append(_('The files whose changes it would discard could not be listed.'))
            elif discarded:
                words.append(_('It would discard the uncommitted changes to these files: {0}.').format(
                    _shown(discarded, True)))
            else:
                words.append(note(INFO, _('None of these paths has changes to discard.')))
        if operation == 'add':
            staged = self._listed(fields, state, named, ctx, 'add')
            facts['toStage'] = staged
            if staged is None:
                words.append(_('The files it would stage could not be listed.'))
            elif staged:
                words.append(note(INFO, _('It would stage: {0}.').format(_shown(staged, True))))
            else:
                words.append(note(INFO, _('There is nothing to stage in these paths.')))
        return Preview({'git': facts}, tuple(words))

    def uncommitted(self, folders: paths.Folders, seconds: float = UNCOMMITTED_SECONDS) -> Optional[bool]:
        """Whether the repository at the top of a run's working folder (`folders`) has changes not committed, files
        git does not track among them (C10): `git status --porcelain`, after every check an operation has (the
        folder's record, the walk, which git, its version, the repository's configuration) and started as every
        other git of the tool. None where the tool would refuse, where there is no repository, and where no answer
        came within `seconds`: the look is then stopped, and ends by itself on its own thread."""
        found: list = []
        stop = _Stop()

        def look():
            try:
                found.append(self._uncommitted(folders, seconds, stop))
            except Exception:
                log.exception('The repository of %s could not be looked at for uncommitted changes', folders.working)
        thread = threading.Thread(target=look, name='TureenGitLook', daemon=True)
        thread.start()
        thread.join(seconds)
        if thread.is_alive():
            stop.event.set()
            return None
        return found[0] if found else None

    def _uncommitted(self, folders: paths.Folders, seconds: float, cancel: Any) -> Optional[bool]:
        ctx = ToolContext(folders=folders)
        try:
            state = self._state(ctx, False)
            plan = self._plan({'operation': 'status'}, state, [], ctx, seconds, cancel)
            text = self._quiet([*front(plan.git), 'status', '--porcelain', '-z', '--ignore-submodules=all'],
                               'git status', state, plan.unsafe, seconds, cancel)
        except ToolError:
            return None
        return bool(text.replace(MARK, '').strip())

    def _listed(self, fields: dict, state: _State, named: list, ctx: ToolContext, kind: str) -> Optional[list]:
        """The files with changes among the paths, by name: those a `restore` would discard, or those an `add` would
        stage (files that hold secrets left out as the `add` leaves them); None where they cannot be listed."""
        try:
            plan = self._plan(fields, state, named, ctx, PREVIEW_SECONDS, None)
            specs = [path.spec for path in named]
            if kind == 'restore':
                argv = ['diff', '--name-only', '-z', '--no-renames', *PATCH, '--ignore-submodules=all', '--', *specs]
            else:
                argv = ['status', '--porcelain', '-z', '--no-renames', '--untracked-files=all',
                        '--ignore-submodules=all', '--', *specs, *plan.left_out]
            text = self._quiet([*front(plan.git), *argv], f'git {argv[0]}', state, plan.unsafe, PREVIEW_SECONDS, None)
        except ToolError:
            return None
        names = [name for name in text.split(MARK) if name]
        if kind == 'add':
            names = [name[3:] for name in names if len(name) > 3 and name[1] != ' ']  # changed in the working tree
        return names

    def run(self, args, ctx, cancel):
        try:
            fields = asked(args)
            operation = fields['operation']
            state = self._state(ctx, operation in CHANGING)
            named = self._paths(fields, state, ctx)
            seconds = runner.limit(ctx.settings)
            plan = self._plan(fields, state, named, ctx, seconds, cancel)
        except ToolError as exc:
            return ToolResult(error=str(exc), code='refused')
        config = plan.config
        notes = []
        if operation == 'commit':
            missing = [key for key in ('user.name', 'user.email') if not (config.get(key) or '').strip()]
            if missing:
                return ToolResult(error=f'The repository\'s own configuration has no {" and no ".join(missing)}, so '
                                        'the git tool does not commit: it does not make up who a commit is by, and it '
                                        'does not read the user\'s global configuration. The user can set them in the '
                                        'repository with git config in a terminal. Nothing was committed.',
                                  code='refused')
            if 'commit.gpgsign' in config and _true(config['commit.gpgsign']):
                notes.append('The repository asks for signed commits (commit.gpgSign); the git tool does not sign, '
                             'so this commit is not signed.')
        if plan.secrets:
            notes.append('Left out as files that hold secrets (name one exactly in paths to include it, which asks '
                         f'the user): {_shown(plan.secrets)}.')
        if operation in ('restore', 'switch') and not fields.get('staged') or fields.get('action') in ('pop', 'apply'):
            notes.append(NOT_PUT_BACK)
        words = arguments(fields, [path.spec for path in named], plan.left_out)
        try:
            ran = runner.run('git ' + ' '.join(words[:1]), state.working, cwd=state.working, form=FORM,
                             seconds=seconds, variables=environment(state.working, unsafe=plan.unsafe), cancel=cancel,
                             progress=ctx.progress, store=ctx.store_artifact, argv=[*front(plan.git), *words])
        except runner.NotRun as exc:
            return ToolResult(error=str(exc), code=exc.reason)
        said = f'git {operation}: ' + ran.words() + ''.join('\n' + note for note in notes)
        facts = {'operation': operation, 'where': ran.where, 'git': plan.git, 'exitCode': ran.code,
                 'signal': ran.signal, 'timedOut': ran.timed_out, 'cancelled': ran.cancelled,
                 'seconds': round(ran.seconds, 3), 'outputBytes': ran.size, 'leftOut': list(plan.secrets)}
        if ran.timed_out or ran.cancelled or ran.failed or ran.code != 0:
            code = ('timed_out' if ran.timed_out else 'cancelled' if ran.cancelled else 'unwatched' if ran.failed
                    else 'exit')
            return ToolResult(error=said, code=code, artifact=ran.artifact, facts=facts)
        return ToolResult(summary=said, artifact=ran.artifact, facts=facts)


def _shown(names: Iterable[str], person: bool = False) -> str:
    """Names for a result, or a question a `person` reads, up to `SHOWN` and a count of the rest."""
    names = list(names)
    shown = ', '.join(clean(name) for name in names[:SHOWN])
    if len(names) <= SHOWN:
        return shown
    return (_('{0} and {1} more') if person else '{0} and {1} more').format(shown, len(names) - SHOWN)


# The check after a command (see the module).

@dataclass(frozen=True)
class Look:
    """What the top of a folder's repository is, as a check takes it: what `.git` is (`folder`, `file`, `link`, or
    None) and its inode, its top-level names, the names in its `modules` and `worktrees`, and a hash of `.gitmodules`
    (None for none)."""
    kind: Optional[str] = None
    inode: Optional[tuple] = None
    names: frozenset = frozenset()
    modules: frozenset = frozenset()
    worktrees: frozenset = frozenset()
    gitmodules: Optional[str] = None


def _names(path: str) -> frozenset:
    try:
        if not stat.S_ISDIR(os.lstat(path).st_mode):
            return frozenset()
        return frozenset(os.listdir(path))
    except OSError:
        return frozenset()


def _hashed(path: str) -> Optional[str]:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return None if not os.path.lexists(path) else 'unreadable'
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return 'not a file'
        return hashlib.sha256(os.read(fd, GITMODULES_BYTES)).hexdigest()
    except OSError:
        return 'unreadable'
    finally:
        os.close(fd)


def look(place: str) -> Look:
    """The top of `place`'s repository now (`Look`)."""
    dot = os.path.join(place, '.git')
    gitmodules = _hashed(os.path.join(place, '.gitmodules'))
    try:
        info = os.lstat(dot)
    except OSError:
        return Look(gitmodules=gitmodules)
    kind = 'folder' if stat.S_ISDIR(info.st_mode) else 'link' if stat.S_ISLNK(info.st_mode) else 'file'
    if kind != 'folder':
        return Look(kind, (info.st_dev, info.st_ino), gitmodules=gitmodules)
    return Look(kind, (info.st_dev, info.st_ino), _names(dot), _names(os.path.join(dot, 'modules')),
                _names(os.path.join(dot, 'worktrees')), gitmodules)


def changes(place: str, before: Look, after: Look) -> list:
    """What changed at the top of `place`'s repository from `before` to `after` that could make git run a program,
    in sentences for the model and the folder's record."""
    dot = os.path.join(place, '.git')
    said = []
    kinds = {'file': 'a file', 'link': 'a link', 'folder': 'a folder'}
    if before.kind is not None and (after.kind != before.kind or after.inode != before.inode):
        now = 'another ' + (after.kind or '') if after.kind == before.kind else kinds.get(after.kind or '', 'gone')
        said.append(f'{dot} is now {now}, where {kinds[before.kind]} was.')
    elif before.kind is None and after.kind is not None:
        said.append(f'There is a new {dot}, {kinds[after.kind]}.')
    if after.kind == 'folder':
        if 'commondir' in after.names and 'commondir' not in before.names:
            said.append(f'There is a new {dot}/commondir, which points git at another repository.')
        new = sorted(name for name in after.names - before.names
                     if name not in GIT_OWN and name != 'commondir' and not _GIT_OWN_FORMS.fullmatch(name))
        if new:
            said.append(f'There are new entries in {dot} that git does not make itself: {_plain(new[:10])}.')
        modules = sorted(after.modules - before.modules)
        if modules:
            said.append(f'There are new submodules in {dot}/modules: {_plain(modules[:10])}.')
        worktrees = sorted(after.worktrees - before.worktrees)
        if worktrees:
            said.append(f'There are new worktrees in {dot}/worktrees: {_plain(worktrees[:10])}.')
        for name in ('rebase-merge', 'rebase-apply'):
            if name in after.names and name not in before.names:
                said.append(f'A rebase was left under way ({dot}/{name}), whose to-do list may run commands.')
    if after.gitmodules != before.gitmodules:
        said.append(f'{os.path.join(place, ".gitmodules")} changed, which can make git take a new submodule.')
    return said


class Watch:
    """The check after one command (see the module): the places it looks at, from the run's `folders` (a
    `paths.Folders`) and the granted folders' rows in `store`, every folder of the run where the command is not
    `contained`, the writable ones where it is. `take` (the runner's `started`) takes the "before"; `after` gives
    ({folder id: sentences to hold}, notes to say), nothing where `take` was not reached."""

    def __init__(self, working: str, folders: paths.Folders, store: Any, contained: bool):
        self.working, self.folders = working, folders
        self.rows: dict = {}  # a folder of the run -> its granted folder's row
        for grant in folders.granted:
            if (contained and grant.trust == 'read_only') or grant.folder_id is None or store is None:
                continue
            row = store.get(grant.folder_id)
            if row is not None:
                self.rows[grant.path] = row
        places = [working, *self.rows]
        for row in self.rows.values():
            places += [os.path.dirname(entry) for entry in row['repositories'] or ()
                       if os.path.basename(entry) == '.git']
        self.places = list(dict.fromkeys(places))[:WATCHED]
        self.looks: Optional[dict] = None

    def take(self):
        try:
            self.looks = {place: look(place) for place in self.places}
        except Exception:
            log.exception('The repositories of %s could not be looked at before a command', self.working)

    def _row(self, place: str) -> Optional[dict]:
        holders = [path for path in self.rows if paths.within(place, path)]
        return self.rows[max(holders, key=len)] if holders else None

    def after(self, cancel: Any = None) -> tuple:
        held: dict = {}
        notes: list = []
        if self.looks is None:
            return held, notes
        for place, before in self.looks.items():
            said = changes(place, before, look(place))
            row = self._row(place)
            if said and row is not None:
                held.setdefault(row['id'], []).extend(said)
            elif said:
                notes.extend(said)
        for path, row in self.rows.items():
            if row['repositories'] is None:
                continue
            try:
                met = contain.repositories(path, self.folders.own, cancel)
            except contain.Refused as exc:
                notes.append(f'{path} could not be checked for new repositories after the command ({exc}); nothing '
                             'is held against it, and the git tool looks again before each operation.')
                continue
            new = [found for found in met if found not in row['repositories']]
            if new:
                held.setdefault(row['id'], []).append(
                    f'There is a repository the folder did not hold when it was granted: {_plain(new[:5])}.')
        return held, notes


def git_tools(folders: Any = None, submit: Optional[Callable] = None, hosts: Any = None) -> list:
    """The OS tool that works with git, registered under `SOURCE` with the file tools (see `Git`)."""
    return [Git(folders, submit, hosts)]


__all__ = ['ADDED_ENVIRONMENT', 'ADDED_OPTIONS', 'CHANGING', 'D15_ENVIRONMENT', 'D15_OPTIONS', 'FIELDS', 'FILTERED',
           'FLOOR', 'FORM', 'GIT_OWN', 'Git', 'LOG_COUNT', 'LOG_MOST', 'Look', 'OPERATIONS', 'PATCH', 'PENDING',
           'READING', 'REFUSED_KEYS', 'REQUIRED', 'SOURCE', 'STASH_ACTIONS', 'UNCOMMITTED_SECONDS', 'WATCHED',
           'WHERE', 'Watch', 'arguments', 'asked', 'attributes_filter', 'changes', 'entries', 'environment', 'excludes', 'front', 'git_tools',
           'listing', 'look', 'patterns', 'program', 'refused_key', 'safe_path', 'values', 'version_of']
