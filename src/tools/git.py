"""Tureen's git tool (step 7, WP-178): `git{operation, …}`, of the source `os` beside the file tools and `shell`.
Headless. Registered with them, listed only for a run with a working folder, never offered to an outside MCP client: a
call the user types reaches it, and tests. Local work, and `fetch`, `pull` and `push` (WP-179, **Remotes** below); in
the Flatpak there is none (WP-187).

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

**In the Flatpak** there is no git tool, but with host access (WP-187): there git is this computer's `/usr/bin/git`,
its version found by the start-up check's probe (`tools.host.Facts`), run through the guarded `tools.host.start` in
the second fixed profile (`host.GitCall`: the working folder alone writable, read-only where its grant is, no
network, the home folder hidden) with this module's environment and options (`Git._through`), each word after the
operation as this module builds it (`host._forms`); fetch, pull and push are refused in words (`reaching_refused`),
and so is the tool where a writable folder of the run is or holds one of this computer's tools' folders
(`host.HOST_PATH`) or, in a folder of the file dialog, where `host.dialog_fault` finds one; every check below reads
the repository through the path Tureen opens it at (`paths.seen`).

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

**In a run that reviews a task of a project's plan** (`paths.Folders.reviews`, step 25, WP-467) every changing operation and every one that
reaches a remote is refused before anything is started, whatever the folder's trust: also where the person lets the review change files.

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
person reads is translated.

**Remotes** (WP-179): `fetch {remote}`, `pull` and `push {remote, branch}`. **Which remote:** one the repository's
configuration names (`remote.<name>.url`), by its name (ASCII letters, digits, `.`, `_`, `-`), never an address; by
default the current branch's (`branch.<b>.remote`), else `origin`. **Tureen's own refspecs:** a fetch writes
`+refs/heads/*:refs/remotes/<name>/*` alone, with `--refmap=` (the repository's `remote.<name>.fetch` decides
nothing), `--no-tags`, `--no-prune` and `--no-write-fetch-head`; `pull` takes no field: it is that fetch of the
current branch's upstream remote, then `merge --ff-only` of `refs/remotes/<remote>/<b>` where `branch.<b>.merge` names
`refs/heads/<b>` (never `git pull` or `@{upstream}`, so no rebase, merge or refspec setting is read), after a count of
the commits on each side (`rev-list --left-right --count`): diverged branches are refused in words and nothing is
merged (the fetch stands); so is an upstream tree that holds an attributes file naming a filter, or a folder that
would be a bare repository (`_upstream_tree`, read with `ls-tree` and `grep` on the tree). `push` sends the current
branch alone, to the same name (`refs/heads/X:refs/heads/X`); a `+`, a refspec, and the fields `force` and `tags` are
refused; git's own refusal of a push that is not a fast-forward is shown and not retried. **The record:** the folder's
record (`agent_folders.repositories`, WP-178) also keeps, for each `.git` folder it holds, the configuration that
says where a remote is (`remotes`: every `remote.*` key, and `url.*.insteadOf` and `pushInsteadOf`, each value as a
hash, with the remotes' names and addresses as shown and the config file's hash, `remotes`, bounded in time); a
remote whose keys, or the repository's `insteadOf` keys, are not those recorded (one added since, or given another
address) is refused in words that say to Look Again in Preferences, Folders. **The address** is git's own (`remote
get-url --all`, with `--push` for a push: `pushurl` and `insteadOf` applied), one alone; its transport (`transport`):
`ssh://` and `[user@]host:path` (git's own rule for telling that from a path) over SSH; `https://` for `fetch` and
`pull`; a path or `file:///` in the folders of this run. The host shown is the host reached: a host of ASCII letters,
digits, `.`, `_` and `-` not beginning with `-` (or an IPv6 address in brackets), a port of digits, no `%` or
non-ASCII character in the host part; a user part only over SSH and only a plain user name; any user part of an https
address is refused and never shown (`shown_address` takes it out of every word, fact and result). Plain http,
`git://`, `ext::` and any `<helper>::`, and other schemes are refused in words. **Pinned beside the hardening**
(`network_front`, `network_environment`): `protocol.<that one>.allow=always` alone, `transfer.bundleURI=false`,
`push.followTags=false`, an empty `push.pushOption`, `push.gpgSign=false`, `fetch.recurseSubmodules=false`,
`push.recurseSubmodules=no`, `http.followRedirects=false`, empty `http.cookieFile` and `http.proxy`,
`http.saveCookies=false`; `GIT_ASKPASS` and `SSH_ASKPASS` a program that fails, `SSH_ASKPASS_REQUIRE=never`, no prompt,
`credential.helper` empty (WP-178's); `HOME` an empty folder Tureen makes for the operation and removes after it, so no
`~/.netrc` or other file of the user's is read (no proxy variable is passed, as for every git). **Over SSH, the SSH
agent's socket and nothing else** (the user's decision): `SSH_AUTH_SOCK`, from the daemon's own environment where it
names a socket, and `GIT_SSH_COMMAND`, the first `ssh` on the daemon's `PATH` found as git is (never one in a folder a
run may change), with `-F /dev/null` and the options of `ssh_options`: the user's `~/.ssh/known_hosts`, by its full
path, is the one thing read from `~/.ssh`; `GIT_SSH_VARIANT=ssh`. With no socket, a remote over SSH is refused before
git starts, in words that say how to go on. **The repository's own keys** that would name a program or another way
out are refused for these three, naming the key (`REACHING_REFUSED`): `core.sshCommand`, `core.gitProxy`,
`core.alternateRefsCommand`, `credential.*helper`, `remote.*.uploadpack`, `.receivepack`, `.proxy`, `.vcs`,
`.mirror`, every `http.*` key and `fetch.bundleURI`; `core.askPass` is beaten by `GIT_ASKPASS`; a reftable repository
is refused. **A remote that is a folder** (`_local`, `_remote_config`) lies in the run's folders, is a repository its
granted folder's record holds, in a folder no check has held; a bare one with no `.git` inside it, none with a
`commondir`, a `config.worktree`, a `reftable` or a non-empty `objects/info/alternates` or `http-alternates`; its
configuration, listed as git reads it there (`GIT_DIR` its git folder, no global or system configuration), refused for
the keys above and `REMOTE_REFUSED`; a push goes only to a bare repository (never one with a working tree, nor one
whose `core.bare` is false) in a folder that is not `read_only`. git starts its `upload-pack` or `receive-pack` with
none of the `-c` given here, so Tureen gives its own (`--upload-pack`, `--receive-pack`, `pack`: hooks, fsmonitor,
gc, `core.alternateRefsCommand` and attributes off, `receive.denyCurrentBranch=refuse`). A recorded bare repository
is protected as a `.git` is (`paths.Grant.bare`: the file tools do not change it, a command names it only after a
question, the sandbox binds it read-only, `Watch` looks at it). **One turn for the operation** (`runner.turns`): the
working folder's, and for a remote that is a folder its granted folder's and its repository's, taken in sorted
order, held from the checks to the last git start, so that no command or other git of those folders runs between.
**After each,** the check after a command (`Watch`) runs as it does for `shell`. **Who asks:** `fetch` is `network`
with the working folder's `where` (offered once, for this run and no: no rule names a folder, so no `tool` rule covers
it and Never writes none); `pull` is a `write` there that also reaches the network (`Risk.reaches`): asked as a write
in an `ask` folder, as `approval.network` in a `trusted` one, and nothing that covers a fetch covers it; `push` is
`network` asked every time (`Risk.ask_every`: no rule, answer for the run or `--yes` covers it, a typed call does),
refused, not asked, where what it would push cannot be worked out, and refused as it runs where the remote, address,
branch, commit count or the commit HEAD is at differ from what the person answered (`ToolContext.answered`); none of
them runs in a `read_only` folder."""
import fnmatch
import hashlib
import logging
import os
import posixpath
import re
import shlex
import shutil
import stat
import tempfile
import threading
import time
import urllib.parse
from dataclasses import dataclass
from gettext import gettext as _
from typing import Any, Callable, Iterable, Optional

from .. import flatpak
from ..cli.output import MARK, clean
from . import contain, paths, runner
from . import os as reading
from .types import (INFO, NETWORK, READ, WHERE as RUNS_WHERE, WRITE, Preview, Risk, Tool, ToolContext, ToolError,
                    ToolResult, note)

log = logging.getLogger(__name__)

SOURCE = reading.SOURCE
READING = ('status', 'diff', 'log', 'show')
CHANGING = ('add', 'commit', 'branch', 'switch', 'restore', 'stash')
REACHING = ('fetch', 'pull', 'push')
# Why none of those runs in a review of a task of a project's plan, for a model: in this tool's refusal and the shell's (`os_shell`).
REVIEWS = 'This run reviews a task of the project\'s plan, and a review stages, commits and pushes nothing'
OPERATIONS = READING + CHANGING + REACHING
# Each operation's own fields, and those it must have.
FIELDS = {'status': (), 'diff': ('paths', 'staged'), 'log': ('count', 'ref', 'paths'), 'show': ('ref', 'paths'),
          'add': ('paths',), 'commit': ('message',), 'branch': ('name',), 'switch': ('name', 'create'),
          'restore': ('paths', 'staged'), 'stash': ('action', 'message'), 'fetch': ('remote',), 'pull': (),
          'push': ('remote', 'branch')}
# What asks for a forced push, or for tags, by a field (each refused in its own words, see the module).
FORCED_FIELDS = ('force', 'forced', 'forceWithLease', 'force_with_lease', 'forceIfIncludes')
TAG_FIELDS = ('tags', 'tag', 'followTags', 'follow_tags')
FORCE_WORDS = ('The git tool never forces a push (no force field, no +, no lease): a push that is not a fast-forward '
               'is refused by git, and the user can force one in a terminal if they mean it.')
TAGS_WORDS = ('The git tool does not send or fetch tags by request: push sends the current branch alone. The user can '
              'push tags in a terminal.')
REQUIRED = {'add': ('paths',), 'commit': ('message',), 'switch': ('name',), 'restore': ('paths',),
            'stash': ('action',)}
STASH_ACTIONS = ('push', 'list', 'pop', 'apply')
LOG_COUNT = 20
LOG_MOST = 200
# Where git runs, in words for the model and the record (CF6).
WHERE = 'on this computer, outside the sandbox, as Tureen\'s git tool'
FORM = runner.Form((), WHERE)
REACHING_WHERE = 'on this computer, outside the sandbox, with the network, as Tureen\'s git tool'
REACHING_FORM = runner.Form((), REACHING_WHERE)
# A remote's transport (`transport`), and the protocol git's `protocol.<name>.allow` calls it.
SSH, HTTPS, LOCAL = 'ssh', 'https', 'file'
# What the three operations pin beside the hardening, and the environment they add (see the module).
REACHING_OPTIONS = (('transfer.bundleURI', 'false'), ('push.followTags', 'false'), ('push.pushOption', ''),
                    ('push.gpgSign', 'false'), ('fetch.recurseSubmodules', 'false'),
                    ('push.recurseSubmodules', 'no'), ('http.followRedirects', 'false'), ('http.cookieFile', ''),
                    ('http.saveCookies', 'false'), ('http.proxy', ''))
FAILING = '/bin/false'
REACHING_ENVIRONMENT = (('GIT_ASKPASS', FAILING), ('SSH_ASKPASS', FAILING), ('SSH_ASKPASS_REQUIRE', 'never'),
                        ('GIT_TERMINAL_PROMPT', '0'))
# The options of a remote that is a folder's own git (`pack`): its hooks and the programs its configuration names off.
PACK_OPTIONS = (('core.hooksPath', '/dev/null'), ('core.fsmonitor', 'false'), ('gc.auto', '0'),
                ('maintenance.auto', 'false'), ('receive.autogc', 'false'), ('core.alternateRefsCommand', ''),
                ('receive.denyCurrentBranch', 'refuse'), ('receive.denyDeleteCurrent', 'refuse'),
                ('core.attributesFile', '/dev/null'))
# ssh's options (`ssh_options`, each checked against OpenSSH 10.2's ssh_config(5)); the socket and the known hosts are
# added. How long ssh waits for a connection.
SSH_CONNECT_SECONDS = 30
SSH_OPTIONS = ('BatchMode=yes', 'StrictHostKeyChecking=yes', 'IdentitiesOnly=no', 'IdentityFile=none',
               'ProxyCommand=none', 'ProxyJump=none', 'PermitLocalCommand=no', 'ForwardAgent=no', 'ForwardX11=no',
               'ClearAllForwardings=yes', 'ControlMaster=no', 'ControlPath=none', 'UpdateHostKeys=no',
               f'ConnectTimeout={SSH_CONNECT_SECONDS}')
# A path ssh is given in an option: nothing ssh expands (`%`, `$`, `~`) or splits on.
_SSH_PATH = re.compile(r'/[A-Za-z0-9_/.+@=,-]*')
# The keys of the repository's own configuration that refuse fetch, pull and push (as `REFUSED_KEYS`, see the module).
REACHING_REFUSED = (('core', False, ('sshcommand', 'gitproxy', 'alternaterefscommand')),
                    ('credential', None, ('helper',)),
                    ('remote', True, ('uploadpack', 'receivepack', 'proxy', 'vcs', 'mirror')), ('http', None, None),
                    ('fetch', False, ('bundleuri',)))
# What a remote that is a folder may not set besides (`Git._remote_config`, WP-179): a worktree's own configuration, a
# working tree elsewhere, refs kept as a reftable, and refs handed to a proc-receive hook.
REMOTE_REFUSED = (('extensions', False, ('worktreeconfig', 'refstorage')), ('core', False, ('worktree',)),
                  ('receive', False, ('procreceiverefs',)))
# The most repositories of a folder whose remotes are recorded (`remotes`), and how long that may take in all.
REMOTES_MOST = 200
REMOTES_SECONDS = 30.0
# The most repositories whose changed configuration one listing of the folders reads again (`looked_again`), all at
# once, and how long each may take; the others are said not looked at (`notLooked`).
LOOK_MOST = 8
LOOK_SECONDS = 5.0
# How long past `LOOK_SECONDS` the listing waits for the runner to have ended one that did not answer.
LOOK_GRACE_SECONDS = 5.0
SUPPORTED = ('The git tool reaches only remotes over SSH, with the user\'s SSH agent, a public repository over https '
             'for fetch and pull, and repositories in the folders of this run.')
LOOK_AGAIN_REMOTES = ('If the user made this change, they can choose Look Again for the folder in Preferences, '
                      'Folders, which records the remotes as they are now.')
# How long a question's preview waits for git, at most; how many names it shows.
PREVIEW_SECONDS = 10.0
SHOWN = 50
# How long a run's start waits at most for the look at its repository's uncommitted changes (C10, `Git.uncommitted`).
UNCOMMITTED_SECONDS = 3.0
# How long the look at which files differ in a run's repository may take (`Git.differing`, WP-376), before its first
# request and as each of its stretches ends: a repository of 20,000 files took a quarter of a second. And the most
# files it names: past them the repository is not followed.
DIFFERING_SECONDS = 5.0
DIFFERING_MOST = 20_000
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
# The operations a `filter=` in an attributes file refuses (`stash` but its `list`; `pull`, which writes the work tree).
FILTERED = ('add', 'commit', 'switch', 'restore', 'stash', 'pull')
_FILTER = re.compile(r'(?:^|\s)filter=')
# How many places a check after a command looks at, at most.
WATCHED = 100
# How long the look as a kept command ends waits for the look as it was handed back (`Watch.again`, WP-266).
AGAIN_SECONDS = 30.0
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
    if operation in REACHING and set(given) & set(FORCED_FIELDS):
        raise ToolError(FORCE_WORDS)
    if operation in REACHING and set(given) & set(TAG_FIELDS):
        raise ToolError(TAGS_WORDS)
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
    for field in ('remote', 'branch'):
        if field not in given:
            continue
        text = given[field]
        if isinstance(text, str) and text.startswith('+'):
            raise ToolError(FORCE_WORDS)
        if field == 'branch' and isinstance(text, str) and ':' in text:
            raise ToolError('branch is the name of the current branch, not a refspec: it is pushed to the same name.')
        why = _branch(text)
        if why is not None:
            raise ToolError(f'{field} {clean(str(text))} is not taken: {why}. '
                            + ('remote names a remote of the repository (such as origin), never an address.'
                               if field == 'remote' else 'Give the current branch\'s name.'))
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
    those named exactly (`named`, relative paths) and those of `listed` that are free: named as Tureen's patterns leave
    uncovered (`tools.os.SECRET_EXCEPTIONS`, `.env.example`) and covered by no other (`tools.os.secret`). A glob for
    each pattern no named or free file matches, and for those that one does, each file of `listed` (relative paths
    git gave) that matches it and is neither named nor free."""
    named, listed = list(named), list(listed)
    free = [name for name in listed if name.rsplit('/', 1)[-1].casefold() in reading.SECRET_EXCEPTIONS
            and not reading.secret(name, extra)]
    made = []
    held = []
    for pattern in patterns(extra):
        if any(_hits(name, pattern) for name in (*named, *free)):
            held.append(pattern)
        else:
            made.append(f':(exclude,glob,icase){_glob(pattern)}')
    for name in listed:
        if name not in named and name not in free and any(_hits(name, pattern) for pattern in held):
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


def refused_key(key: str, reaching: bool = False, remote: bool = False) -> bool:
    """Whether a key of the repository's configuration refuses an operation (`REFUSED_KEYS`), or, `reaching`, one of
    fetch, pull and push (`REACHING_REFUSED` besides), or, `remote`, a remote that is a folder (`REMOTE_REFUSED`
    besides)."""
    section, _dot, rest = key.partition('.')
    sub, _dot, name = rest.rpartition('.')
    for wanted, has_sub, names in (*REFUSED_KEYS, *(REACHING_REFUSED if reaching or remote else ()),
                                   *(REMOTE_REFUSED if remote else ())):
        if (section.lower() == wanted and (has_sub is None or has_sub == bool(sub))
                and (names is None or name.lower() in names)):
            return True
    return False


def values(found: Iterable[tuple]) -> dict:
    """The last value of each key with no subsection among `entries`' records, by its name in lower case."""
    return {key.lower(): value for key, value in found if key.count('.') == 1}


def _true(value: Optional[str]) -> bool:
    return value is None or value.strip().lower() in ('true', 'yes', 'on', '1')


def program(path: str, unsafe: Iterable[str] = (), name: str = 'git') -> str:
    """The git that runs (or the ssh, `name`): the first `name` on the absolute folders of `path` (the daemon's
    `PATH`), resolved. ToolError, in words, for none, and for one in or found in a folder of `unsafe` (see the
    module)."""
    unsafe = list(unsafe)
    for folder in path.split(':'):
        if not os.path.isabs(folder):
            continue
        found = os.path.join(folder, name)
        if os.path.isfile(found) and os.access(found, os.X_OK):
            real = os.path.realpath(found)
            if any(paths.within(place, unsafe_place) for place in (real, os.path.normpath(folder),
                                                                    os.path.realpath(folder))
                   for unsafe_place in unsafe):
                raise ToolError(f'The {name} found first on the daemon\'s PATH, {clean(found)}, lies in a folder that '
                                'a run may change or in Tureen\'s own, so it is not run.')
            return real
    if name == 'ssh':
        raise ToolError('There is no ssh on this computer (none on the daemon\'s PATH), so the git tool cannot reach '
                        'a remote over SSH.')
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


_SCHEME = re.compile(r'([A-Za-z][A-Za-z0-9+.-]*)://')
_HELPER = re.compile(r'([A-Za-z0-9][A-Za-z0-9+.-]*)::')
# A host or a user name the git tool reaches as it is shown (WP-179): ASCII letters, digits, `.`, `_` and `-`, not
# beginning with `-`; or a host as an IPv6 literal in brackets; a port of digits.
_NAME = re.compile(r'[A-Za-z0-9._][A-Za-z0-9._-]*')
_LITERAL = re.compile(r'\[[0-9A-Fa-f:.]+\]')
_PORT = re.compile(r'[0-9]{1,5}')


def shown_address(address: str) -> str:
    """`address` as it may be shown: with no user part (what is before an `@` in its host part), which may hold a
    token or a password, and cleaned (`clean`). Pure."""
    scheme = _SCHEME.match(address)
    if scheme is not None:
        rest = address[len(scheme.group(0)):]
        cut = min([index for index in (rest.find('/'), rest.find('?'), rest.find('#')) if index >= 0] or [len(rest)])
        authority = rest[:cut]
        if '@' in authority:
            address = scheme.group(0) + '…@' + authority.rpartition('@')[2] + rest[cut:]
    elif _HELPER.match(address) is None:
        colon, slash = address.find(':'), address.find('/')
        if colon >= 0 and not 0 <= slash < colon and '@' in address[:colon]:
            address = '…@' + address[:colon].rpartition('@')[2] + address[colon:]
    return clean(address)


def _host(hostport: str, shown: str, port: bool) -> str:
    """The host of a host part (`host`, `host:port` where `port`, `[IPv6]`), lower case; ToolError, in words, for
    one the git tool does not reach as it is shown."""
    if hostport.startswith('['):
        end = hostport.find(']')
        literal, rest = hostport[:end + 1], hostport[end + 1:]
        if end < 0 or not _LITERAL.fullmatch(literal) or rest and not (port and rest.startswith(':')
                                                                         and _PORT.fullmatch(rest[1:])):
            raise ToolError(f'The remote\'s address {shown} names a host the git tool cannot read as it is shown, so it '
                            'does not reach it.')
        return literal[1:-1].lower()
    host, has_port, number = hostport.partition(':') if port else (hostport, '', '')
    if not _NAME.fullmatch(host) or has_port and not _PORT.fullmatch(number):
        raise ToolError(f'The remote\'s address {shown} names a host with a character the git tool does not take in '
                        'a host name (only ASCII letters, digits, ".", "_" and "-", or an IPv6 address in brackets, '
                        'with a port of digits), so it does not reach it: the host shown must be the host reached.')
    return host.lower()


def _user(user: str, shown: str) -> None:
    if not _NAME.fullmatch(user):
        raise ToolError(f'The remote\'s address {shown} has a user part that is not a plain user name (only ASCII '
                        'letters, digits, ".", "_" and "-"), so the git tool does not reach it.')


def transport(address: str, working: str) -> tuple:
    """(the transport, the host, the folder) of a remote's `address` as git reads it: `SSH` with its host, `HTTPS`
    with its host, or `LOCAL` with the path resolved against `working`. ToolError, in words that never show a user
    part (`shown_address`), for an address the git tool does not reach (see the module). Pure but for resolving a
    local path."""
    shown = shown_address(address)
    if not address or _CONTROL.search(address) or address != address.strip():
        raise ToolError(f'The remote\'s address {shown} is empty or holds a space or a control character at its '
                        'ends, so the git tool does not use it.')
    helper = _HELPER.match(address)
    if helper is not None:
        raise ToolError(f'The remote\'s address uses the transport {clean(helper.group(1))}::, which runs a program '
                        'of its own, so the git tool does not reach it. ' + SUPPORTED)
    scheme = _SCHEME.match(address)
    if scheme is None:
        colon, slash = address.find(':'), address.find('/')
        if colon < 0 or 0 <= slash < colon:  # git's own rule: a path, not [user@]host:path
            return LOCAL, None, os.path.realpath(os.path.join(working, address))
        if address.startswith('['):  # git's [host]:path, an IPv6 address
            end = address.find(']')
            if end < 0 or address[end + 1:end + 2] != ':':
                raise ToolError(f'The remote\'s address {shown} cannot be read as [host]:path, so the git tool does '
                                'not reach it.')
            return SSH, _host(address[:end + 1], shown, False), None
        user, at, host = address[:colon].rpartition('@')
        if at:
            _user(user, shown)
        return SSH, _host(host, shown, False), None
    name = scheme.group(1).lower()
    rest = address[len(scheme.group(0)):]
    if name == 'file':
        if not rest.startswith('/'):
            raise ToolError(f'The remote\'s address {shown} names a folder on another host, which the git tool does '
                            'not reach. ' + SUPPORTED)
        return LOCAL, None, os.path.realpath(urllib.parse.unquote(rest))
    if name == 'http':
        raise ToolError(f'The remote\'s address {shown} uses plain http, which sends everything unencrypted, so the '
                        'git tool does not reach it. ' + SUPPORTED)
    if name == 'git':
        raise ToolError(f'The remote\'s address {shown} uses the git protocol (git://), which is neither encrypted '
                        'nor checked, so the git tool does not reach it. ' + SUPPORTED)
    if name not in ('ssh', 'git+ssh', 'ssh+git', 'https'):
        raise ToolError(f'The remote\'s address {shown} uses {clean(name)}://, which the git tool does not reach. '
                        + SUPPORTED)
    kind = HTTPS if name == 'https' else SSH
    cut = min([index for index in (rest.find('/'), rest.find('?'), rest.find('#')) if index >= 0] or [len(rest)])
    authority = rest[:cut]
    if not authority.isascii() or '%' in authority:
        raise ToolError(f'The remote\'s address {shown} has an escaped (%) or non-ASCII character in its host part, '
                        'so the host shown might not be the host reached, and the git tool does not reach it.')
    user, at, hostport = authority.rpartition('@')
    if at and kind == HTTPS:
        raise ToolError('The remote\'s address holds a user name, a token or a password before its host, which the '
                        'git tool does not use or show: only a public repository can be fetched over https, and SSH '
                        'remotes, with the user\'s SSH agent, are reached with a key.')
    if at:
        _user(user, shown)
    return kind, _host(hostport, shown, True), None


def agent_socket(environ: Optional[dict] = None) -> Optional[str]:
    """The SSH agent's socket the daemon was started with (`SSH_AUTH_SOCK` of `environ`, the daemon's own when None),
    where it names a socket by a path ssh takes as it is; None otherwise."""
    found = (os.environ if environ is None else environ).get('SSH_AUTH_SOCK')
    if not isinstance(found, str) or not _SSH_PATH.fullmatch(found):
        return None
    try:
        return found if stat.S_ISSOCK(os.stat(found).st_mode) else None
    except OSError:
        return None


def ssh_options(socket: str, known_hosts: str) -> list:
    """ssh's options for git, with the agent's `socket` and the user's `known_hosts` (see the module)."""
    made = ['-F', '/dev/null']
    for option in (*SSH_OPTIONS, f'UserKnownHostsFile={known_hosts}', f'IdentityAgent={socket}'):
        made += ['-o', option]
    return made


def ssh_command(ssh: str, socket: str, known_hosts: str) -> str:
    """`GIT_SSH_COMMAND`: the host's `ssh` and `ssh_options`, as the shell git starts it with reads them."""
    return shlex.join([ssh, *ssh_options(socket, known_hosts)])


def known_hosts(environ: Optional[dict] = None) -> Optional[str]:
    """The user's `~/.ssh/known_hosts` by the daemon's `HOME`, where ssh takes the path as it is; None otherwise."""
    home = (os.environ if environ is None else environ).get('HOME')
    if not isinstance(home, str) or not os.path.isabs(home):
        return None
    made = os.path.join(os.path.normpath(home), '.ssh', 'known_hosts')
    return made if _SSH_PATH.fullmatch(made) else None


def pack(git: str, which: str) -> str:
    """The command a remote that is a folder is started with (`upload-pack` or `receive-pack`): this git, with its
    hooks and the programs its configuration names off, as the shell git starts it with reads it."""
    made = [git]
    for key, value in PACK_OPTIONS:
        made += ['-c', f'{key}={value}']
    return shlex.join([*made, which])


def network_front(git: str, kind: str) -> list:
    """`front`, then the transport `kind` allowed alone and what the three operations pin (see the module)."""
    made = front(git) + ['-c', f'protocol.{kind}.allow=always']
    for key, value in REACHING_OPTIONS:
        made += ['-c', f'{key}={value}']
    return made


def network_environment(base: dict, kind: str, ssh: Optional[str] = None, socket: Optional[str] = None,
                        known: Optional[str] = None, home: Optional[str] = None) -> dict:
    """git's environment (`environment`'s, `base`) for a remote over `kind`: no prompt and no program that asks;
    `HOME` the empty folder `home` Tureen made for the operation (so that no `~/.netrc` or other file of the user's is
    read); over SSH, the agent's socket and the ssh Tureen builds (see the module)."""
    made = dict(base)
    made.update(REACHING_ENVIRONMENT)
    if home is not None:
        made['HOME'] = home
    if kind == SSH:
        if ssh is None or socket is None or known is None:
            raise ValueError('A remote over SSH needs ssh, the agent\'s socket and the known hosts')
        made.update({'SSH_AUTH_SOCK': socket, 'GIT_SSH_COMMAND': ssh_command(ssh, socket, known),
                     'GIT_SSH_VARIANT': 'ssh'})
    return made


def network_arguments(operation: str, remote: str, kind: str, git: str, branch: Optional[str] = None) -> list:
    """git's arguments after `network_front` for a fetch (also a pull's) or a push of `branch` to `remote` (a name),
    over `kind`, each with Tureen's own refspec: a fetch writes `refs/remotes/<remote>/*` alone, whatever the
    repository's `remote.<remote>.fetch` says (`--refmap=`), with no tags, no pruning and no FETCH_HEAD. Pure."""
    if operation == 'push':
        return ['push', '--porcelain', '--no-verify', '--no-signed', '--no-follow-tags', '--recurse-submodules=no',
                *([f'--receive-pack={pack(git, "receive-pack")}'] if kind == LOCAL else []), '--', remote,
                f'refs/heads/{branch}:refs/heads/{branch}']
    return ['fetch', '--no-recurse-submodules', '--no-auto-maintenance', '--no-tags', '--no-prune',
            '--no-write-fetch-head', '--refmap=',
            *([f'--upload-pack={pack(git, "upload-pack")}'] if kind == LOCAL else []), '--', remote,
            f'+refs/heads/*:refs/remotes/{remote}/*']


# A pull's fast-forward, of the remote-tracking branch Tureen's fetch wrote (`merge_arguments`).
MERGE = ['merge', '--ff-only', '--no-edit', '--no-verify-signatures', '--no-autostash', '--no-stat']


def merge_arguments(upstream: str) -> list:
    """git's arguments after `front` that fast-forward the current branch to `upstream` (`refs/remotes/R/B`). Pure."""
    return [*MERGE, upstream]


def locating(key: str) -> bool:
    """Whether a key of `git config --list` says where a remote is: `remote.*`, `url.*.insteadOf`, `.pushInsteadOf`."""
    return key.startswith('remote.') or key.startswith('url.') and key.rpartition('.')[2] in ('insteadof',
                                                                                              'pushinsteadof')


def digest(value: Optional[str]) -> str:
    """What the record keeps of a key's value: a hash, so that an address holding a password is not kept."""
    return hashlib.sha256(('=' + value if value is not None else '-').encode('utf-8', 'surrogatepass')).hexdigest()


def remote_part(found: Iterable, name: str) -> list:
    """Of (key, value) records, those that say where the remote `name` is: its own keys and every `insteadOf`."""
    prefix = f'remote.{name}.'
    return [[key, value] for key, value in found
            if key.startswith(prefix) and '.' not in key[len(prefix):] or key.startswith('url.')
            and locating(key)]


def _quietly(argv: list, shown: str, working: str, unsafe: list, seconds: float, cancel: Any,
             variables: Optional[dict] = None, through: Optional[Callable[..., Any]] = None) -> tuple:
    """Run git for the tool's own sake in `working` (with `variables`, else `environment`'s): (its exit code, all it
    printed, how it ran); ToolError, in words, where it was not run, was stopped or printed more than is kept. With
    `through` (`Git._through`, host access in the Flatpak), git runs on this computer by it, `argv`'s program left
    out."""
    kept: dict = {}

    def store(kind, text=None, **_given):
        kept['text'] = text or ''
        return 'kept'
    try:
        if through is not None:
            ran = through(argv[1:], shown, working, seconds=seconds, cancel=cancel, store=store)
        else:
            ran = runner.run(shown, working, cwd=working, form=FORM, seconds=seconds,
                             variables=variables if variables is not None else environment(working, unsafe=unsafe),
                             cancel=cancel, store=store, argv=argv)
    except runner.NotRun as exc:
        raise ToolError(str(exc)) from None
    if ran.timed_out or ran.cancelled or ran.failed:
        raise ToolError(f'{shown} did not work. ' + ran.words())
    if ran.left_out:
        raise ToolError(f'{shown} printed more than Tureen keeps, so it could not be checked.')
    return ran.code, kept.get('text', ''), ran


def recorded_keys(entry: Any) -> Optional[list]:
    """The [key, value hash] pairs a record keeps of one repository's remotes (`remotes`), from either form it has
    been written in; None for none (not read)."""
    if isinstance(entry, list):
        return entry
    if isinstance(entry, dict) and isinstance(entry.get('keys'), list):
        return entry['keys']
    return None


def _listed_remotes(found: list) -> list:
    """[name, address as shown] of each remote among a configuration's (key, value) records, by name."""
    return sorted([key[len('remote.'):-len('.url')], shown_address(value or '')] for key, value in found
                  if key.startswith('remote.') and key.endswith('.url') and key.count('.') >= 2)


def _remote_record(git: str, dot: str, unsafe: list, seconds: float) -> Optional[dict]:
    """What the record keeps of the remotes of the repository at `dot` (see `remotes`); None where its configuration
    cannot be listed."""
    config = _hashed(os.path.join(dot, 'config'))
    code, text, _ran = _quietly([git, '--no-pager', 'config', '--list', '-z', '--no-includes'], 'git config --list',
                                os.path.dirname(dot), unsafe, seconds, None)
    if code != 0:
        return None
    found = entries(text)
    return {'keys': [[key, digest(value)] for key, value in found if locating(key)], 'shown': _listed_remotes(found),
            'config': config}


def remotes(found: Iterable[str], unsafe: Iterable[str], seconds: float = 10.0,
            total: float = REMOTES_SECONDS) -> Optional[dict]:
    """What the record of a granted folder keeps of where its repositories' remotes are (see the module): for each
    `.git` folder of `found` (its repositories, `contain.repositories`), up to `REMOTES_MOST`, one git start each, one
    after another on the caller's thread, each bounded by `seconds` and all by `total`: the keys of its
    configuration that `locating` names, as [key, a hash of its value (`digest`)] in order (`keys`), its remotes'
    names and addresses as a person is shown them (`shown`), and a hash of its config file (`config`). A repository
    whose configuration cannot be listed, or that the bound left unread, has None (the git tool then refuses to reach
    its remotes, in words, until the folder is looked at again). None where git cannot be run here (in the Flatpak,
    none, or one in `unsafe`, see `program`)."""
    if flatpak.in_flatpak():
        return None
    unsafe = list(unsafe)
    try:
        git = program(runner.environment(None, None)[0].get('PATH', ''), unsafe)
    except ToolError:
        return None
    made: dict = {}
    deadline = time.monotonic() + total
    dots = [entry for entry in found if os.path.basename(entry) == '.git']
    for dot in dots[:REMOTES_MOST]:
        left = deadline - time.monotonic()
        made[dot] = None
        if left <= 0:
            continue
        try:
            if not stat.S_ISDIR(os.lstat(dot).st_mode):
                continue
            made[dot] = _remote_record(git, dot, unsafe, min(seconds, left))
        except (OSError, ToolError, ValueError):
            log.warning('The remotes of %s could not be recorded', dot, exc_info=True)
    unread = [dot for dot, entry in made.items() if entry is None]
    if unread:
        log.warning('The remotes of %d repositories could not be recorded within %g seconds: %s', len(unread), total,
                    ', '.join(unread[:5]))
    return made


def changed_configs(rows: Iterable[dict]) -> list:
    """The repositories of the folders' `rows` whose config file changed since their remotes were recorded, in the
    order the records list them; none in the Flatpak, where none is read again."""
    if flatpak.in_flatpak():
        return []
    changed = []
    for row in rows:
        kept = row.get('remotes')
        if not isinstance(kept, dict):
            continue
        for dot in sorted(kept):
            if isinstance(kept[dot], dict) and kept[dot].get('config') != _hashed(os.path.join(dot, 'config')):
                changed.append(dot)
    return changed


def looked_again(dots: Iterable[str], unsafe: Iterable[str], most: int = LOOK_MOST,
                 seconds: float = LOOK_SECONDS) -> dict:
    """The remotes of the first `most` repositories of `dots` as they are now (`_remote_record`), each by one git start,
    all at once, each bounded by `seconds` (the runner ends one that does not answer, by its own process id): dot ->
    its record, None where git could not be run, failed or did not answer in time. The rest are not looked at, and
    not in what is given back."""
    dots = list(dict.fromkeys(dots))[:most]
    if not dots:
        return {}
    unsafe = list(unsafe)
    try:
        git = program(runner.environment(None, None)[0].get('PATH', ''), unsafe)
    except ToolError:
        return dict.fromkeys(dots)
    found: dict = {}

    def look(dot: str) -> None:
        try:
            found[dot] = _remote_record(git, dot, unsafe, seconds)
        except (OSError, ToolError, ValueError):
            found[dot] = None
    threads = [threading.Thread(target=look, args=(dot,), name='TureenRemotes', daemon=True) for dot in dots]
    for thread in threads:
        thread.start()
    deadline = time.monotonic() + seconds + LOOK_GRACE_SECONDS
    for thread in threads:
        thread.join(max(0.0, deadline - time.monotonic()))
    return {dot: found.get(dot) for dot in dots}


def remotes_shown(row: dict, unsafe: Iterable[str], looked: Optional[dict] = None) -> list:
    """For a folder's record (the engine's `remotes` field, WP-179): each repository with remotes, its remotes as
    recorded ([name, address shown]), whether they could not be read then (`unread`), and, where they differ now,
    as they are now (`now`; read again only where the config file's hash changed, `looked`, as `looked_again` gave it
    for this listing, else for this folder alone). One whose config changed and that was not read again (past the
    bound, or no answer in time) has `notLooked`."""
    kept = row.get('remotes')
    if not isinstance(kept, dict):
        return []
    if looked is None:
        looked = looked_again(changed_configs([row]), unsafe)
    made = []
    for dot in sorted(kept):
        entry = kept[dot]
        shown = entry.get('shown') if isinstance(entry, dict) else None
        record = {'repository': dot, 'remotes': [{'name': name, 'address': address} for name, address in shown or ()],
                  'unread': recorded_keys(entry) is None}
        if isinstance(entry, dict) and entry.get('config') != _hashed(os.path.join(dot, 'config')) \
                and not flatpak.in_flatpak():
            now = looked.get(dot)
            if now is None:
                record['notLooked'] = True
            elif now['keys'] != entry.get('keys'):
                record['now'] = [{'name': name, 'address': address} for name, address in now['shown']]
        if record['remotes'] or record['unread'] or record.get('now') or record.get('notLooked'):
            made.append(record)
    return made


@dataclass(frozen=True)
class Reach:
    """Where a fetch, pull or push goes, as its checks found it: the remote by `name`, its `address` (git's own),
    transport (`kind`) and `host` (None for a folder); the current `branch`; for a push the `commits` it would send
    and whether the remote is `known` to have the branch (a remote-tracking branch of it), and the `head` commit's id;
    for a pull, the `upstream` remote-tracking branch it fast-forwards to; for SSH, the `ssh`, the agent's `socket` and
    the `known` hosts file; for a remote that is a folder, the folders whose turn the operation takes besides the
    working folder's (`locked`)."""
    name: str
    address: str
    kind: str
    host: Optional[str]
    branch: Optional[str] = None
    commits: Optional[int] = None
    tracked: bool = False
    ssh: Optional[str] = None
    socket: Optional[str] = None
    known_hosts: Optional[str] = None
    head: Optional[str] = None
    upstream: Optional[str] = None
    locked: tuple = ()


def _head(dot: str) -> Optional[str]:
    """The current branch of the repository at `dot` (its `HEAD` read), None where HEAD is not on a branch."""
    try:
        fd = os.open(os.path.join(dot, 'HEAD'), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        text = os.read(fd, 4096).decode('utf-8', 'replace').strip()
    except OSError:
        return None
    finally:
        os.close(fd)
    if text.startswith('ref: refs/heads/'):
        name = text[len('ref: refs/heads/'):]
        return name if _branch(name) is None else None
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
    found: tuple = ()  # the configuration's (key, value) records, in order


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
    live_output = True
    description = (
        'Work with the git repository at the top of the working folder, outside the sandbox. operation is one of: '
        'status; diff {paths, staged: the staged changes}; log {count: 1 to 200, default 20; ref; paths}; show {ref, '
        'default HEAD; paths}; add {paths}; commit {message}: commits what is staged; branch {name}: makes a branch at '
        'HEAD, or lists them with no name; switch {name, create: make it first}; restore {paths, staged}: puts the '
        'working tree back as staged, discarding changes (asked every time), or with staged unstages them; stash '
        '{action: push (with message), list, pop or apply, the latest}; fetch {remote: by its name, default the '
        'branch\'s upstream remote, else origin}; pull: fetches the upstream and fast-forwards the current branch, never '
        'merging diverged ones; push {remote, branch: the current one}: pushes the current branch to the same name, '
        'asked every time, never forced, no tags. Only remotes the folder had when it was granted are reached, over SSH '
        'with the user\'s SSH agent (or https for a public fetch). Give only the fields of the operation. paths '
        'are inside the working folder; ref names a commit. There is no merge, rebase, reset, tag or deletion, and no '
        'remote is added or changed. Files that hold secrets are left out of diff, show and add unless a path names one exactly. The '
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
            'remote': {'type': 'string', 'minLength': 1, 'description': 'fetch, push: a remote by its name.'},
            'branch': {'type': 'string', 'minLength': 1, 'description': 'push: the current branch.'},
        },
        'required': ['operation'],
        'additionalProperties': False,
    }
    kind = 'text'

    def __init__(self, folders: Any = None, submit: Optional[Callable] = None, hosts: Any = None,
                 containment: Optional[Callable[[], Any]] = None):
        self.title = _('Git')
        self.folders, self.hosts = folders, hosts
        self.submit = submit or (lambda job: job())
        self.containment = containment or (lambda: None)

    def _host(self) -> Any:
        """In the Flatpak, what the probe found on this computer where commands run there (host access, WP-187,
        `tools.host.Facts`); None natively and without host access."""
        if not flatpak.in_flatpak():
            return None
        from . import host
        try:
            return host.mode(self.containment())
        except Exception:
            return None

    def _through(self, state: _State) -> Optional[Callable[..., Any]]:
        """How git runs on this computer from the Flatpak with host access (`tools.host.run_git`, in the git tool's
        second profile: the working folder read-only where its grant is, the run's writable folders given to the
        guard), or None natively."""
        facts = self._host()
        if facts is None:
            return None
        from . import host
        own = tuple(self.folders.own()) if self.folders is not None and hasattr(self.folders, 'own') else ()
        grant = state.where.grant
        read_only = grant is not None and grant.trust == 'read_only'
        writable = tuple(self._unsafe(state))

        def through(words: list, shown: str, working: str, **given) -> runner.Ran:
            return host.run_git(words, shown, working, facts=facts, own=own, home=paths.home_folder(),
                                read_only=read_only, writable=writable, **given)
        return through

    # What a call may work on.

    def _there(self) -> None:
        """ToolError, in words, where there is no git tool here: in the Flatpak without host access, or with no git on this computer. Said before
        anything of the call or the run is looked at."""
        if flatpak.in_flatpak():
            facts = self._host()
            if facts is None:
                raise ToolError('There is no git tool in the Flatpak: it would need git on this computer, which the '
                                'Flatpak cannot start without host access.')
            if not facts.has_git:
                raise ToolError('There is no git tool here: this computer has no git at /usr/bin/git, version '
                                f'{FLOOR[0]}.{FLOOR[1]} or later, for Tureen to run in its sandbox.')

    def _state(self, ctx: ToolContext, changing: bool) -> _State:
        """The call's working folder and its record, checked without starting anything (see the module); ToolError,
        in words."""
        self._there()
        folders = ctx.folders if ctx.folders is not None else paths.Folders()
        working = folders.working
        if working is None:
            raise ToolError('The git tool works in the run\'s working folder, and this run has none.')
        if flatpak.in_flatpak() and folders.place(working) == flatpak.DIALOG:  # where its real place is sure (WP-187)
            from . import host
            fault = host.dialog_fault(working, self._host(), [grant.path for grant in folders.granted
                                                              if grant.trust != 'read_only'])
            if fault is not None:
                raise ToolError(host.dialog_refused(working, fault[0]))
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
        seen = paths.seen(dot)  # the path Tureen opens it at, in the Flatpak (WP-186)
        try:
            info = os.lstat(seen)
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
        if os.path.lexists(os.path.join(seen, 'commondir')):
            raise ToolError(f'{clean(dot)} has a commondir file, which points git at another repository, so the git '
                            'tool does not work on it.')
        if row['repositories'] is None:
            raise ToolError(f'Tureen has no record of the repositories in {clean(row["path"])}: it was granted before '
                            'Tureen kept one, or was too large to look through. ' + LOOK_AGAIN)
        if dot not in row['repositories']:
            raise ToolError(f'{clean(dot)} was not in {clean(row["path"])} when the folder was granted or last '
                            'looked at, so the git tool does not work on it. ' + LOOK_AGAIN)
        pending = _pending(seen)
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
        self._there()  # where there is no git tool, that is said first, of a review's call too
        if operation in CHANGING + REACHING and ctx.folders is not None and ctx.folders.reviews:
            raise ToolError(f'{REVIEWS}, so git {operation} is not run.')
        state = self._state(ctx, operation in CHANGING or operation == 'pull')
        if operation in REACHING and self._host() is not None:
            raise ToolError(reaching_refused(operation))
        if operation in REACHING:
            if state.where.trust == 'read_only':
                raise ToolError(f'The working folder {clean(state.working)} is read-only to the agent, and git '
                                f'{operation} changes its repository, so it is not run.')
            if operation == 'push':  # refused, not asked, where what it would push cannot be worked out
                try:
                    plan = self._plan(fields, state, [], ctx, PREVIEW_SECONDS, None)
                    self._reach(fields, state, plan, PREVIEW_SECONDS, None)
                except ToolError as exc:
                    raise ToolError(f'The push is not asked about: what it would push could not be worked out. {exc}') \
                        from None
                return Risk(NETWORK, ask_every=True, changes=True)
            if operation == 'pull':  # it writes the working tree there, and reaches the network
                return Risk(WRITE, where=state.where, reaches=True)
            return Risk(NETWORK, where=state.where, changes=True)  # it rewrites FETCH_HEAD and the remote's refs
        named = self._paths(fields, state, ctx)
        secret = next((path for path in named if path.secret), None) if operation in ('diff', 'show', 'add') else None
        if operation in READING:  # a read of its working folder in the executor's order (`Risk.names`)
            if secret is not None:
                return Risk(READ, where=state.folders.where(secret.given), ask_every=True, names=(state.where.path,))
            return Risk(READ, where=state.where, names=(state.where.path,))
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
        made = [grant.path for grant in state.folders.granted if grant.trust != 'read_only' or grant.held]  # another run may change one held
        if self.folders is not None:
            made += [row['path'] for row in self.folders.folders() if row['trust'] != 'read_only']
        made += list(state.folders.own)
        return list(dict.fromkeys(made))

    def _quiet(self, argv: list, shown: str, state: _State, unsafe: list, seconds: float, cancel: Any) -> str:
        """Run git for the tool's own sake: all it printed; ToolError, in words, where it was not run, did not end
        with 0 or printed more than is kept."""
        code, text, ran = _quietly(argv, shown, state.working, unsafe, seconds, cancel, through=self._through(state))
        if code != 0:
            raise ToolError(f'{shown} did not work. ' + ran.words())
        return text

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

    def _config(self, git: str, state: _State, unsafe: list, seconds: float, cancel: Any, reaching: bool = False,
                file: Optional[str] = None) -> list:
        """The repository's own configuration (or the file `file`, a remote's that is a folder), its (key, value)
        records; ToolError, in words, where it sets a key that refuses an operation (`REFUSED_KEYS`, and
        `REACHING_REFUSED` for one that is `reaching`) or cannot be read."""
        text = self._quiet([git, '--no-pager', 'config', *(['--file', file] if file else []), '--list', '-z',
                            '--no-includes'], 'git config --list', state, unsafe, seconds, cancel)
        try:
            found = entries(text)
        except ValueError as exc:
            raise ToolError('git config --list printed what is not configuration (an error or a warning, or a value '
                            f'Tureen cannot read: {clean(str(exc))}), so the git tool does not run git here.') from None
        refused = sorted({key for key, _value in found if refused_key(key, reaching)})
        if refused and file:
            raise ToolError(f'The configuration of the remote repository {clean(file)} sets {_plain(refused)}, which '
                            'can make git run a program or reach elsewhere, so the git tool does not reach it.')
        if refused:
            more = (' or reach the network another way than the git tool allows' if reaching else '')
            raise ToolError(f'The repository\'s own configuration sets {_plain(refused)}, which can make git run a '
                            f'program{more} that the git tool cannot switch off, so it does not run git here. The '
                            'user can remove it with git config --unset in a terminal.')
        return found

    def _walked(self, state: _State, operation: str, fields: dict, cancel: Any):
        """ToolError, in words, for a repository in the working folder that the folder's record does not hold, and for
        an attributes file naming a filter where the operation changes files (see the module)."""
        try:
            found, attributes = contain.git_entries(paths.seen(state.working), state.folders.own, cancel)
        except contain.Refused as exc:
            raise ToolError(str(exc)) from None
        found = tuple(paths.real(path) for path in found)  # as the record keeps them (WP-186)
        new = [path for path in found if path not in state.row['repositories']]
        if new:
            raise ToolError(f'The working folder holds a repository it did not hold when it was granted or last looked '
                            f'at: {_plain(new[:5])}{" and more" if len(new) > 5 else ""}. The git tool does not work '
                            'in it. ' + LOOK_AGAIN)
        if operation in FILTERED and fields.get('action') != 'list':
            named = attributes_filter([*attributes, os.path.join(paths.seen(state.working), '.git', 'info',
                                                                 'attributes')])
            if named is not None:
                named = paths.real(named)
                raise ToolError(f'{clean(named)} names a filter (filter=), or cannot be read. Filters such as git-lfs '
                                'are set in the user\'s own git configuration, which the git tool does not read, so '
                                f'git {operation} would store or write the files unfiltered; the git tool does not '
                                'run it here. Reading (status, diff, log, show) goes on.')

    def _plan(self, fields: dict, state: _State, named: list, ctx: ToolContext, seconds: float, cancel: Any) -> _Plan:
        """Every check with git before an operation (see the module); ToolError, in words."""
        operation = fields['operation']
        self._walked(state, operation, fields, cancel)
        unsafe = self._unsafe(state)
        facts = self._host()
        if facts is not None:  # this computer's git, its version found by the start-up check's probe (WP-187)
            from .host import GIT, HOST_PATH
            tools = next((folder for folder in (GIT, *HOST_PATH.split(':')) for place in unsafe
                          if paths.within(folder, place)), None)
            if tools is not None:
                raise ToolError(f'{tools}, where this computer\'s git or its tools are, lies in a folder that a run '
                                'may change, so the git tool does not run git there.')
            git = GIT
        else:
            git = program(runner.environment(None, None)[0].get('PATH', ''), unsafe)
            self._version(git, state, unsafe, seconds, cancel)
        found = self._config(git, state, unsafe, seconds, cancel, operation in REACHING)
        plan = _Plan(git, unsafe, values(found), found=tuple(found))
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

    # Remotes (see the module).

    def _remote_name(self, fields: dict, plan: _Plan, branch: Optional[str]) -> tuple:
        """(the remote a call reaches, by name; for a pull, the branch of it the current one tracks), checked against
        the configuration; ToolError, in words."""
        last = dict(plan.found)
        operation = fields['operation']
        upstream = last.get(f'branch.{branch}.remote') if branch is not None else None
        merged = None
        if operation == 'pull':
            if branch is None:
                raise ToolError('HEAD is not on a branch, so there is nothing to pull into.')
            merge = last.get(f'branch.{branch}.merge')
            if not upstream or not isinstance(merge, str) or not merge.startswith('refs/heads/'):
                raise ToolError(f'The branch {clean(branch)} has no upstream branch on a remote (branch.'
                                f'{clean(branch)}.remote and a branch.{clean(branch)}.merge naming a branch), and pull '
                                'fast-forwards a branch from the one it tracks alone. The user can set one with git '
                                'branch --set-upstream-to in a terminal.')
            merged = merge[len('refs/heads/'):]
            if _branch(merged) is not None:
                raise ToolError(f'The upstream branch {clean(merged)} has a name the git tool does not take, so it '
                                'does not pull it.')
            name = upstream
        else:
            name = fields.get('remote') or upstream or 'origin'
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            raise ToolError(f'The remote {clean(str(name))} has a name the git tool does not take (only ASCII letters, '
                            'digits, ".", "_" and "-"), so it does not reach it.')
        if f'remote.{name}.url' not in last:
            raise ToolError(f'The repository has no remote named {clean(name)}. The git tool reaches only the remotes '
                            'the repository has, by their names, and does not add or change one.')
        return name, merged

    def _recorded(self, name: str, state: _State, plan: _Plan) -> None:
        """ToolError, in words, where the remote `name`'s keys (or the repository's insteadOf keys) are not those the
        folder's record holds (see the module)."""
        dot = os.path.join(state.working, '.git')
        kept = state.row.get('remotes')
        entry = kept.get(dot) if isinstance(kept, dict) else None
        keys = recorded_keys(entry)
        if keys is None:
            raise ToolError(f'Tureen has no record of the remotes of {clean(dot)}: the folder was granted or looked '
                            'at before Tureen kept one, or they could not be read then. The user can choose Look '
                            'Again for the folder in Preferences, Folders, which records them.')
        recorded = remote_part([tuple(pair) for pair in keys], name)
        now = [[key, digest(value)] for key, value in remote_part(plan.found, name)]
        if recorded == now:
            return
        if not any(key == f'remote.{name}.url' for key, _value in recorded):
            raise ToolError(f'The remote {clean(name)} was not in the repository when the folder was granted or last '
                            'looked at (it may have been added since, by this run), so the git tool does not reach '
                            'it. ' + LOOK_AGAIN_REMOTES)
        raise ToolError(f'The remote {clean(name)} has another address or settings than it had when the folder was '
                        'granted or last looked at, so the git tool does not reach it. ' + LOOK_AGAIN_REMOTES)

    def _local(self, path: str, state: _State, push: bool) -> tuple:
        """(the git folder, whether it is bare, the folders whose turn the operation takes for it) of a remote that is
        a folder at `path` (resolved): ToolError, in words, unless it lies in a folder of this run that no check has
        held, is a repository its granted folder's record holds, and points git nowhere else (see the module); for a
        push, a bare repository in a folder the agent may change."""
        try:
            where = state.folders.where(path)
        except paths.PathError:
            raise ToolError(f'The remote\'s folder {clean(path)} is not a usable path.') from None
        if where.protected == paths.TUREEN or not where.inside or where.grant is None:
            raise ToolError(f'The remote\'s folder {clean(path)} lies outside the folders of this run, so the git tool '
                            'does not reach it. ' + SUPPORTED)
        grant = where.grant
        row = (self.folders.get(grant.folder_id) if grant.folder_id is not None and self.folders is not None
               else None)
        if row is None:
            raise ToolError(f'The remote\'s folder {clean(path)} is not in a granted folder, so the git tool does not '
                            'reach it.')
        if row['git_held']:
            raise ToolError(f'After a command in {clean(row["path"])}, which holds the remote {clean(path)}, Tureen '
                            'found what could make git run a program or read another repository: '
                            + ' '.join(row['git_held']) + ' The git tool does not reach it until the user has looked '
                            'at that folder. ' + LOOK_AGAIN)
        recorded = set(row.get('repositories') or ())
        here = where.path
        if here in recorded and os.path.basename(here) != '.git':
            dot, bare = here, True
            if os.path.lexists(os.path.join(dot, '.git')):
                raise ToolError(f'The remote {clean(dot)} is a bare repository with a .git inside it, which git would '
                                'take in its place and which may point anywhere, so the git tool does not reach it.')
        elif here in recorded or os.path.join(here, '.git') in recorded:
            dot, bare = (here if os.path.basename(here) == '.git' else os.path.join(here, '.git')), False
        else:
            raise ToolError(f'The remote\'s folder {clean(path)} is not a repository its folder held when it was '
                            'granted or last looked at, so the git tool does not reach it. ' + LOOK_AGAIN)
        try:
            info = os.lstat(dot)
        except OSError:
            info = None
        if info is None or not stat.S_ISDIR(info.st_mode):
            raise ToolError(f'The remote\'s repository {clean(dot)} is no longer a folder (a link or a file, which '
                            'may point anywhere), so the git tool does not reach it.')
        for name, why in (('commondir', 'points git at another repository'),
                          ('config.worktree', 'is a worktree\'s own configuration, which git may read besides'),
                          ('reftable', 'keeps its refs as a reftable, which the git tool does not reach')):
            if os.path.lexists(os.path.join(dot, name)):
                raise ToolError(f'The remote\'s repository {clean(dot)} has {name}, which {why}, so the git tool does '
                                'not reach it.')
        for name in ('alternates', 'http-alternates'):
            found = os.path.join(dot, 'objects', 'info', name)
            try:
                size = os.lstat(found).st_size if os.path.lexists(found) else 0
            except OSError:
                size = 1
            if size:
                raise ToolError(f'The remote\'s repository {clean(dot)} has objects/info/{name}, which points git at the '
                                'objects of another repository, so the git tool does not reach it.')
        if push and not bare:
            raise ToolError(f'The remote {clean(dot)} has a working tree: a push there could change files someone '
                            'works on, so the git tool pushes only to a bare repository.')
        if push and grant.trust == 'read_only':
            raise ToolError(f'The remote {clean(dot)} lies in a folder the user made read-only, so the git tool does '
                            'not push to it. Fetch and pull from it go on.')
        top = dot if bare else os.path.dirname(dot)
        return dot, bare, tuple(dict.fromkeys([grant.path, top]))

    def _remote_config(self, dot: str, bare: bool, push: bool, state: _State, plan: _Plan, seconds: float,
                       cancel: Any) -> None:
        """ToolError, in words, where the configuration of a remote that is a folder (its git folder `dot`), as git
        reads it there (with no global or system configuration), sets a key the git tool refuses there
        (`refused_key`), cannot be read, or says that a bare repository is not one, for a push."""
        variables = environment(state.working, unsafe=plan.unsafe)
        variables.pop('GIT_WORK_TREE', None)
        variables.update({'GIT_DIR': dot, 'GIT_COMMON_DIR': dot})
        code, text, ran = _quietly([plan.git, '--no-pager', 'config', '--list', '-z', '--no-includes'],
                                   'git config --list', state.working, plan.unsafe, seconds, cancel, variables)
        if code != 0:
            raise ToolError(f'The configuration of the remote repository {clean(dot)} could not be read. ' + ran.words())
        try:
            found = entries(text)
        except ValueError:
            raise ToolError(f'The configuration of the remote repository {clean(dot)} could not be read, so the git '
                            'tool does not reach it.') from None
        refused = sorted({key for key, _value in found if refused_key(key, remote=True)})
        if refused:
            raise ToolError(f'The configuration of the remote repository {clean(dot)} sets {_plain(refused)}, which can '
                            'make git run a program, read another repository or write elsewhere, so the git tool does '
                            'not reach it.')
        if push and bare and not _true(values(found).get('core.bare', 'true')):
            raise ToolError(f'The remote {clean(dot)} says it is not bare (core.bare): a push there could change '
                            'files someone works on, so the git tool does not push to it.')

    def _reach(self, fields: dict, state: _State, plan: _Plan, seconds: float, cancel: Any) -> Reach:
        """Where a fetch, pull or push goes, after every check (see the module); ToolError, in words."""
        operation = fields['operation']
        dot = os.path.join(state.working, '.git')
        if (plan.config.get('extensions.refstorage') or '').lower() == 'reftable' or os.path.lexists(
                os.path.join(dot, 'reftable')):
            raise ToolError('The repository keeps its refs as a reftable, which the git tool does not fetch, pull or '
                            'push with.')
        branch = _head(dot)
        if operation == 'push':
            if branch is None:
                raise ToolError('HEAD is not on a branch, so there is no branch to push.')
            if fields.get('branch', branch) != branch:
                raise ToolError(f'push sends the current branch alone, {clean(branch)}, to the same name; switch to '
                                f'{clean(str(fields["branch"]))} first to push it.')
        name, merged = self._remote_name(fields, plan, branch)
        self._recorded(name, state, plan)
        text = self._quiet([*front(plan.git), 'remote', 'get-url', '--all', *(['--push'] if operation == 'push'
                                                                              else []), '--', name],
                           'git remote get-url', state, plan.unsafe, seconds, cancel)
        addresses = [line for line in text.split('\n') if line]
        if len(addresses) != 1:
            raise ToolError(f'The remote {clean(name)} has {len(addresses)} addresses; the git tool reaches a remote '
                            'with one alone.')
        address = addresses[0]
        kind, host, path = transport(address, state.working)
        made: dict = {'name': name, 'address': address, 'kind': kind, 'host': host, 'branch': branch,
                      'upstream': f'refs/remotes/{name}/{merged}' if merged is not None else None}
        if kind == HTTPS and operation == 'push':
            raise ToolError('A push over https needs a password or a token, which the git tool does not use: only '
                            'SSH remotes, with the user\'s SSH agent, can be pushed to.')
        if kind == LOCAL:
            assert path is not None
            found, bare, locked = self._local(path, state, operation == 'push')
            self._remote_config(found, bare, operation == 'push', state, plan, seconds, cancel)
            made['locked'] = locked
        if kind == SSH:
            socket = agent_socket()
            if socket is None:
                raise ToolError(f'The remote {clean(name)} is reached over SSH, and Tureen\'s background service has '
                                'no SSH agent (SSH_AUTH_SOCK names no socket), which is the one way the git tool '
                                'reaches a remote over SSH. Nothing was started. The user can start Tureen\'s service '
                                'from a session that has an SSH agent (where SSH_AUTH_SOCK is set: quit Tureen and '
                                'start it again there), or the remote can be a public one over https for a fetch or '
                                'a pull.')
            known = known_hosts(runner.environment(None, None)[0])
            if known is None:
                raise ToolError('The home folder\'s path cannot be given to ssh as it is, so the git tool does not '
                                'reach a remote over SSH.')
            made.update(ssh=program(runner.environment(None, None)[0].get('PATH', ''), plan.unsafe, 'ssh'),
                        socket=socket, known_hosts=known)
        if operation == 'push':
            tracking = f'refs/remotes/{name}/{branch}'
            code, _text, _ran = _quietly([*front(plan.git), 'rev-parse', '--verify', '--quiet', tracking],
                                         'git rev-parse', state.working, plan.unsafe, seconds, cancel)
            counted = self._quiet([*front(plan.git), 'rev-list', '--count',
                                   f'{tracking}..HEAD' if code == 0 else 'HEAD', '--'],
                                  'git rev-list --count', state, plan.unsafe, seconds, cancel)
            head = self._quiet([*front(plan.git), 'rev-parse', '--verify', '--quiet', 'HEAD^{commit}'],
                               'git rev-parse', state, plan.unsafe, seconds, cancel).strip()
            try:
                made.update(commits=int(counted.strip()), tracked=code == 0)
            except ValueError:
                raise ToolError('git rev-list --count did not print a count.') from None
            if not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', head):
                raise ToolError('git rev-parse did not print the id of the commit HEAD is at.')
            made['head'] = head
        return Reach(**made)

    def _reach_preview(self, fields: dict, state: _State, ctx: ToolContext) -> Preview:
        """A question's facts and words for a fetch, pull or push (see the module): the remote, its address and host,
        the branch and, for a push, the commits and the commit HEAD is at (what `run` compares with what it is about
        to push, `_changed`); where it runs; why a push is asked every time. Where they cannot be worked out (for a
        fetch or a pull: a push is refused before it is asked), a warning that says so."""
        operation = fields['operation']
        facts: dict = {'operation': operation}
        words: list = []
        try:
            plan = self._plan(fields, state, [], ctx, PREVIEW_SECONDS, None)
            reach = self._reach(fields, state, plan, PREVIEW_SECONDS, None)
        except ToolError:
            words.append(_('What it would reach could not be worked out; the git tool checks again as it runs, and '
                           'refuses it then.'))
            reach = None
        if reach is not None:
            facts.update({'remote': reach.name, 'address': shown_address(reach.address), 'transport': reach.kind,
                          'host': reach.host, 'leaves': reach.host is not None})
            if operation != 'fetch':
                facts['branch'] = reach.branch
            if operation == 'push':
                facts.update({'commits': reach.commits, 'newBranch': not reach.tracked, 'head': reach.head})
            if reach.host is not None:
                words.insert(0, note(RUNS_WHERE, _('It would run git {0} in {1}, on this computer and not in the '
                                                   'sandbox, and connect to {2} over the network.').format(
                    operation, clean(state.working), clean(reach.host))))
            else:
                words.insert(0, note(RUNS_WHERE, _('It would run git {0} in {1}, on this computer and not in the '
                                                   'sandbox; the remote is a folder on this computer.').format(
                    operation, clean(state.working))))
        if operation == 'push':
            words.append(note(INFO, _('A push publishes commits, so it is asked about every time: no rule, earlier '
                                      'answer or --yes covers it.')))
        return Preview({'git': facts}, tuple(words))

    @staticmethod
    def _changed(reach: Reach, answered: Optional[dict]) -> Optional[str]:
        """What differs between the push a person answered (`answered`, its question's facts) and the one about to
        run, in words; None for nothing, and for a call nobody was asked about (typed)."""
        if answered is None:
            return None
        given = answered.get('git')
        asked: dict = given if isinstance(given, dict) else {}
        now = {'remote': reach.name, 'address': shown_address(reach.address), 'branch': reach.branch,
               'commits': reach.commits, 'head': reach.head}
        differ = [key for key, value in now.items() if asked.get(key) != value or value is None]
        if not differ:
            return None
        return ('What would be pushed changed since the user was asked (' + ', '.join(differ) + '), so nothing was '
                'pushed: ask again.')

    def _locked(self, fields: dict, state: _State, ctx: ToolContext, seconds: float, cancel: Any) -> tuple:
        """The folders whose turn a fetch, pull or push takes (`runner.turns`): the working folder, and for a remote
        that is a folder, its granted folder and its repository's; a first look, before the turns are taken, whose
        checks are made again once they are."""
        try:
            plan = self._plan(fields, state, [], ctx, seconds, cancel)
            reach = self._reach(fields, state, plan, seconds, cancel)
        except ToolError:
            return (state.working,)  # refused again, in words, once the turn is taken
        return tuple(sorted({state.working, *reach.locked}))

    def _reaching(self, fields: dict, state: _State, ctx: ToolContext, seconds: float, cancel: Any) -> ToolResult:
        """Run a fetch, pull or push (see the module), and the check after it: every check made again and git
        started while the turns of its folders are taken, so that no command or other git there runs between."""
        locked = self._locked(fields, state, ctx, seconds, cancel)
        try:
            with runner.turns(locked, time.monotonic() + seconds, cancel):
                try:
                    plan = self._plan(fields, state, [], ctx, seconds, cancel)
                    reach = self._reach(fields, state, plan, seconds, cancel)
                except ToolError as exc:
                    return ToolResult(error=str(exc), code='refused')
                if tuple(sorted({state.working, *reach.locked})) != locked:
                    return ToolResult(error='The remote\'s folder changed while the git tool looked at it, so nothing '
                                            'was run. Try again.', code='refused')
                changed = self._changed(reach, ctx.answered) if fields['operation'] == 'push' else None
                if changed is not None:
                    return ToolResult(error=changed, code='refused')
                home = tempfile.mkdtemp(prefix='tureen-git-home-')
                try:
                    return self._reach_run(fields, state, plan, reach, ctx, seconds, cancel, home)
                finally:
                    shutil.rmtree(home, ignore_errors=True)
        except runner.NotRun as exc:
            return ToolResult(error=str(exc), code=exc.reason)

    def _reach_run(self, fields: dict, state: _State, plan: _Plan, reach: Reach, ctx: ToolContext, seconds: float,
                   cancel: Any, home: str) -> ToolResult:
        operation = fields['operation']
        variables = network_environment(environment(state.working, unsafe=plan.unsafe), reach.kind, reach.ssh,
                                        reach.socket, reach.known_hosts, home)
        front_words = network_front(plan.git, reach.kind)
        watch = None
        try:
            watch = Watch(state.working, state.folders, self.folders, False)
        except Exception:
            log.exception('The folders of a git %s could not be made ready to check', operation)
        shown = shown_address(reach.address)
        facts: dict = {'operation': operation, 'git': plan.git, 'remote': reach.name, 'address': shown,
                       'transport': reach.kind, 'host': reach.host, 'branch': reach.branch}
        if operation == 'push':
            facts.update(commits=reach.commits, newBranch=not reach.tracked, head=reach.head)
        said = [f'Remote {clean(reach.name)}, {shown}.']
        if operation == 'push':
            said.append(f'The branch {clean(reach.branch or "")}: {_commits(reach.commits or 0)} to send'
                        + ('' if reach.tracked else ', all of the branch (the remote has no such branch as far as '
                                                     'this repository knows)') + '.')
        steps = [network_arguments('push' if operation == 'push' else 'fetch', reach.name, reach.kind, plan.git,
                                   reach.branch)]
        ran = None
        for index, words in enumerate(steps):
            try:
                ran = runner.run('git ' + words[0], state.working, cwd=state.working,
                                 form=REACHING_FORM if words[0] != 'merge' else FORM, seconds=seconds,
                                 variables=variables, cancel=cancel, progress=ctx.progress, store=ctx.store_artifact,
                                 argv=[*(front_words if words[0] != 'merge' else front(plan.git)), *words],
                                 started=watch.take if watch is not None and index == 0 else None)
            except runner.NotRun as exc:
                return self._reached(ToolResult(error=str(exc), code=exc.reason), watch, cancel, facts)
            said.append(f'git {words[0]}: ' + ran.words(ctx) + _hint(ran, reach))
            if ran.timed_out or ran.cancelled or ran.failed or ran.code != 0:
                break
            if operation == 'pull' and words[0] == 'fetch':
                assert reach.upstream is not None
                found = self._ahead(state, plan, reach.upstream, seconds, cancel)
                if isinstance(found, str):
                    return self._reached(ToolResult(error='\n'.join([*said, found]), code='refused',
                                                    artifact=ran.artifact), watch, cancel, facts)
                ahead, behind = found
                facts.update(ahead=ahead, behind=behind)
                if behind == 0:
                    said.append(f'Already up to date with its upstream: nothing to fast-forward ({_commits(ahead)} '
                                'here not upstream).')
                else:
                    refused = self._upstream_tree(state, plan, reach.upstream, seconds, cancel)
                    if refused is not None:
                        return self._reached(ToolResult(error='\n'.join([*said, refused]), code='refused',
                                                        artifact=ran.artifact), watch, cancel, facts)
                    steps.append(merge_arguments(reach.upstream))
        assert ran is not None
        facts.update({'where': ran.where, 'exitCode': ran.code, 'signal': ran.signal, 'timedOut': ran.timed_out,
                      'cancelled': ran.cancelled, 'seconds': round(ran.seconds, 3), 'outputBytes': ran.size})
        if operation == 'pull' and len(steps) > 1 and ran.code == 0 and not (ran.timed_out or ran.cancelled
                                                                              or ran.failed):
            said.append(NOT_PUT_BACK)
        text = '\n'.join(said)
        if ran.timed_out or ran.cancelled or ran.failed or ran.code != 0:
            code = ('timed_out' if ran.timed_out else 'cancelled' if ran.cancelled else 'unwatched' if ran.failed
                    else 'exit')
            return self._reached(ToolResult(error=text, code=code, artifact=ran.artifact), watch, cancel, facts)
        return self._reached(ToolResult(summary=text, artifact=ran.artifact), watch, cancel, facts)

    def _ahead(self, state: _State, plan: _Plan, upstream: str, seconds: float, cancel: Any):
        """(commits here not upstream, commits upstream not here) after a pull's fetch, against `upstream` (the
        remote-tracking branch Tureen's fetch wrote); or the words of a refusal where the branches have diverged or
        cannot be counted."""
        try:
            text = self._quiet([*front(plan.git), 'rev-list', '--left-right', '--count', f'HEAD...{upstream}', '--'],
                               'git rev-list --left-right --count', state, plan.unsafe, seconds, cancel)
            ahead, behind = (int(part) for part in text.split())
        except (ToolError, ValueError) as exc:
            return f'The commits of the branch and its upstream could not be counted, so nothing was merged: {exc}'
        if ahead and behind:
            return (f'The branch and its upstream have diverged: {_commits(ahead)} here not upstream and '
                    f'{_commits(behind)} upstream not here, so it cannot be fast-forwarded, and nothing was merged '
                    '(the fetch was made). The git tool does not merge or rebase diverged branches: the user can do '
                    'that in a terminal, or push the commits here first if the upstream should have them.')
        return ahead, behind

    def _upstream_tree(self, state: _State, plan: _Plan, upstream: str, seconds: float, cancel: Any) -> Optional[str]:
        """Why a pull's fast-forward to `upstream` is refused, in words, by what its tree would bring into the working
        folder that makes the git tool refuse a folder (`_walked`): an attributes file naming a filter, a folder that
        is a bare repository; None for nothing. Read with git's plumbing, bounded as every git of the tool is."""
        try:
            listed = self._quiet([*front(plan.git), 'ls-tree', '-r', '-z', '--full-tree', '--name-only', upstream],
                                 'git ls-tree', state, plan.unsafe, seconds, cancel)
            code, text, ran = _quietly([*front(plan.git), 'grep', '-I', '-l', '-z', '--no-color', '-E',
                                        '(^|[[:space:]])filter=', upstream, '--', ':(glob)**/.gitattributes'],
                                       'git grep', state.working, plan.unsafe, seconds, cancel)
        except ToolError as exc:
            return f'What the upstream branch would bring could not be checked, so nothing was merged (the fetch was made): {exc}'
        if code not in (0, 1):
            return ('What the upstream branch would bring could not be checked, so nothing was merged (the fetch was '
                    'made). ' + ran.words())
        named = [name.partition(':')[2] or name for name in text.split(MARK) if name]
        if code == 0 and named:
            return (f'The upstream branch has an attributes file that names a filter (filter=): {_plain(named[:5])}. '
                    'Filters such as git-lfs are set in the user\'s own git configuration, which the git tool does not '
                    'read, so it does not fast-forward to it, and nothing was merged (the fetch was made). The user can '
                    'pull in a terminal.')
        held: dict = {}  # a folder of the tree -> its folders, and its files marked `:file`
        for name in (name for name in listed.split(MARK) if name):
            parts = name.split('/')
            for depth in range(len(parts) - 1):
                held.setdefault('/'.join(parts[:depth]), set()).add(parts[depth])
            held.setdefault('/'.join(parts[:-1]), set()).add(parts[-1] + ':file')
        bare = sorted(folder for folder, met in held.items()
                      if 'HEAD:file' in met and 'objects' in met and 'refs' in met)
        if bare:
            return (f'The upstream branch holds what would be a bare repository in the working folder: '
                    f'{_plain([folder or "." for folder in bare][:5])}. The git tool does not bring a repository the '
                    'folder\'s record does not hold, so it does not fast-forward, and nothing was merged (the fetch '
                    'was made).')
        return None

    def _reached(self, result: ToolResult, watch: Any, cancel: Any, facts: dict) -> ToolResult:
        """`result` with what the check after the operation found (as after a command) and its facts."""
        found, notes = checked(watch, self.folders, self.submit, cancel)
        words = result.error if result.error is not None else result.summary
        if found:
            words += ('\nAfter git, Tureen found in the repository what could make git run a program: '
                      + ' '.join(found) + ' The git tool does not work in that folder until the user has looked at '
                                          'it.')
        for line in notes:
            words += '\n' + line
        if result.error is not None:
            result.error = words
        else:
            result.summary = words
        result.facts = {**facts, 'gitFound': found}
        return result

    def preview(self, args, ctx, risk):
        try:
            fields = asked(args)
            state = self._state(ctx, fields['operation'] in CHANGING or fields['operation'] == 'pull')
            named = self._paths(fields, state, ctx)
        except ToolError:
            return None
        operation = fields['operation']
        if operation in REACHING:
            return self._reach_preview(fields, state, ctx)
        if operation in READING:
            return None
        facts: dict = {'operation': operation, 'paths': [path.relative for path in named]}
        facts.update({key: fields[key] for key in ('message', 'name', 'create', 'staged', 'action') if key in fields})
        words: list = [note(RUNS_WHERE, _('It would run git {0} in {1}, on this computer and not in the sandbox.').format(
            operation, clean(state.working)) if self._host() is None else
            _('It would run git {0} in {1}, in a sandbox on this computer with this computer’s git.').format(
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
        return self._looked(self._uncommitted, folders, seconds)

    @staticmethod
    def _looked(ask: Callable, folders: paths.Folders, seconds: float) -> Any:
        """What `ask(folders, seconds, cancel)` answers, asked on a thread of its own; None past `seconds`, when it is
        told to stop and left, and where it fails."""
        found: list = []
        stop = _Stop()

        def look():
            try:
                found.append(ask(folders, seconds, stop))
            except Exception:
                log.exception('The repository of %s could not be looked at', folders.working)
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

    def standing(self, folders: paths.Folders, seconds: float, cancel: Any) -> dict:
        """How the repository at the top of a run's working folder (`folders`) stands, for a person who asks and no run
        (WP-441): the `branch` HEAD is on, None where it is on none, git's own words of it (`head`: `HEAD (no branch)`), and the `names`
        of what is not committed, a folder git does not track as one. Asked as `uncommitted` asks, with every check an
        operation has, on the caller's thread until `cancel` says to stop; each git has `seconds` at most. ToolError, in the tool's
        words, where the tool would refuse."""
        ctx = ToolContext(folders=folders)
        state = self._state(ctx, False)
        plan = self._plan({'operation': 'status'}, state, [], ctx, seconds, cancel)
        text = self._quiet([*front(plan.git), 'status', '--porcelain', '-z', '--branch', '--no-renames', '--ignore-submodules=all'],
                           'git status', state, plan.unsafe, seconds, cancel)
        lines = text.split(MARK)
        return {'branch': _head(paths.seen(os.path.join(state.working, '.git'))),
                'head': next((line[3:] for line in lines if line.startswith('## ')), ''),
                'names': [line[3:] for line in lines if len(line) > 3 and line[2] == ' ' and not line.startswith('## ')]}

    @staticmethod
    def repository_at(folders: paths.Folders) -> bool:
        """Whether a repository is at the top of a run's working folder, one the tool would work on or not."""
        return folders.working is not None and os.path.lexists(paths.seen(os.path.join(folders.working, '.git')))

    def differing(self, folders: paths.Folders, seconds: Optional[float] = None) -> Optional[dict]:
        """The files of the repository at the top of a run's working folder that differ from its index, or that git
        does not track and does not ignore (WP-376): `{path: mark}`, each with a mark of what it is now, its size and
        its time, or `gone`. Asked as `uncommitted` asks, with every check an operation has. None where the tool would
        refuse, past `DIFFERING_MOST` files, and where no answer came within `seconds` (`DIFFERING_SECONDS`)."""
        return self._looked(self._differing, folders, DIFFERING_SECONDS if seconds is None else seconds)

    def _differing(self, folders: paths.Folders, seconds: float, cancel: Any) -> Optional[dict]:
        ctx = ToolContext(folders=folders)
        try:
            state = self._state(ctx, False)
            plan = self._plan({'operation': 'status'}, state, [], ctx, seconds, cancel)
            text = self._quiet([*front(plan.git), 'ls-files', '-z', '--modified', '--others', '--deleted',
                                '--exclude-standard'], 'git ls-files', state, plan.unsafe, seconds, cancel)
        except ToolError as exc:
            log.info('Which files differ in %s is not known: %s', folders.working, exc)
            return None
        names = {name.rstrip('/') for name in text.split(MARK) if name.strip('/')}
        if len(names) > DIFFERING_MOST:
            return None
        found: dict = {}
        for name in names:
            path = os.path.join(state.working, name)
            try:
                info = os.lstat(paths.seen(path))
            except OSError:
                found[path] = 'gone'
            else:
                found[path] = f'{info.st_size}:{info.st_mtime_ns}'
        return found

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
            state = self._state(ctx, operation in CHANGING or operation == 'pull')
            named = self._paths(fields, state, ctx)
            seconds = runner.limit(ctx.settings)
            if operation in REACHING and self._host() is not None:
                raise ToolError(reaching_refused(operation))
            if operation in REACHING:
                return self._reaching(fields, state, ctx, seconds, cancel)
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
        through = self._through(state)
        try:
            if through is not None:
                ran = through(front(plan.git)[1:] + list(words), 'git ' + ' '.join(words[:1]), state.working,
                              seconds=seconds, cancel=cancel, progress=ctx.progress, store=ctx.store_artifact)
            else:
                ran = runner.run('git ' + ' '.join(words[:1]), state.working, cwd=state.working, form=FORM,
                                 seconds=seconds, variables=environment(state.working, unsafe=plan.unsafe),
                                 cancel=cancel, progress=ctx.progress, store=ctx.store_artifact,
                                 argv=[*front(plan.git), *words])
        except runner.NotRun as exc:
            return ToolResult(error=str(exc), code=exc.reason)
        said = f'git {operation}: ' + ran.words(ctx) + ''.join('\n' + note for note in notes)
        facts = {'operation': operation, 'where': ran.where, 'git': plan.git, 'exitCode': ran.code,
                 'signal': ran.signal, 'timedOut': ran.timed_out, 'cancelled': ran.cancelled,
                 'seconds': round(ran.seconds, 3), 'outputBytes': ran.size, 'leftOut': list(plan.secrets)}
        if ran.timed_out or ran.cancelled or ran.failed or ran.code != 0:
            code = ('timed_out' if ran.timed_out else 'cancelled' if ran.cancelled else 'unwatched' if ran.failed
                    else 'exit')
            return ToolResult(error=said, code=code, artifact=ran.artifact, facts=facts)
        return ToolResult(summary=said, artifact=ran.artifact, facts=facts)


def reaching_refused(operation: str) -> str:
    """Why git `operation` (fetch, pull or push) is refused in the Flatpak with host access (WP-187), in words."""
    return (f'git {operation} is not offered in the Flatpak: there the git tool runs this computer\'s git in a '
            'sandbox with no network, for work on this computer alone (status, diff, log, show, add, commit, branch, '
            'switch, restore, stash). The user can run it in a terminal.')


def _commits(count: int) -> str:
    return f'{count} commit' + ('' if count == 1 else 's')


# What a failed fetch, pull or push printed that says why, and the words that say what the user can do.
HINTS = ((SSH, 'Host key verification failed', 'The host {host} is not in the user\'s known_hosts (~/.ssh/known_hosts), '
          'the one list of hosts the git tool trusts: the user can connect to it once themselves, in a terminal, to '
          'add it.'),
         (SSH, 'Permission denied (publickey', 'The SSH agent has no key the host accepts: the user can add one to '
          'their agent (ssh-add).'),
         (HTTPS, 'could not read Username', 'This remote needs a password or a token, which the git tool does not use: '
          'only a public repository can be fetched over https, and SSH remotes with the user\'s SSH agent are '
          'supported for the rest.'),
         (HTTPS, 'Authentication failed', 'This remote needs a password or a token, which the git tool does not use: '
          'only a public repository can be fetched over https, and SSH remotes with the user\'s SSH agent are '
          'supported for the rest.'))


# What every failed fetch or pull over https is told besides.
HTTPS_PLAIN = ('Over https the git tool uses no proxy and no saved credentials (no credential helper, no .netrc, no '
               'cookies), and follows no redirect.')


def _hint(ran: Any, reach: Reach) -> str:
    """What the user can do about a failed fetch, pull or push, where its output says why (`HINTS`); over https what
    is never used; '' otherwise."""
    if ran.code == 0:
        return ''
    text = ran.words()
    said = ''
    for kind, found, words in HINTS:
        if kind == reach.kind and found in text:
            said = '\n' + words.format(host=clean(reach.host or ''))
            break
    return said + ('\n' + HTTPS_PLAIN if reach.kind == HTTPS else '')


def checked(watch: Any, store: Any, submit: Callable, cancel: Any) -> tuple:
    """(what the check after a command or a git operation found and holds, notes to say): `watch.after`, each
    finding kept with its granted folder (`store.hold_git`, through `submit`); an exception in the check is logged and
    nothing is said."""
    if watch is None:
        return [], []
    try:
        held, notes = watch.after(cancel)
    except Exception:
        log.exception('The repositories could not be checked after a command')
        return [], []
    found = [sentence for sentences in held.values() for sentence in sentences]
    for folder_id, sentences in held.items():
        try:
            if store is None:
                raise RuntimeError('No store of folders')
            submit(lambda folder_id=folder_id, sentences=sentences: store.hold_git(folder_id, sentences))
        except Exception:
            log.exception('What a check found could not be kept with folder %s', folder_id)
            notes.append('Tureen could not keep what it found with the folder, so the git tool may still work '
                         'there; the user should look at it.')
    return found, notes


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
    """What the top of a folder's repository is, as a check takes it: what `.git` (or a bare repository's own folder)
    is (`folder`, `file`, `link`, or None) and its inode, its top-level names, the names in its `modules` and
    `worktrees`, a hash of `.gitmodules` (None for none), a hash of its `config`, each entry of its `hooks` and `info`
    folders with a hash of it, and a hash of `objects/info/alternates`."""
    kind: Optional[str] = None
    inode: Optional[tuple] = None
    names: frozenset = frozenset()
    modules: frozenset = frozenset()
    worktrees: frozenset = frozenset()
    gitmodules: Optional[str] = None
    config: Optional[str] = None
    hooks: frozenset = frozenset()
    info: frozenset = frozenset()
    alternates: Optional[str] = None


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


def _hashes(path: str) -> frozenset:
    """Each entry of the folder `path`, up to `WATCHED`, with a hash of it (`_hashed`)."""
    return frozenset((name, _hashed(os.path.join(path, name))) for name in sorted(_names(path))[:WATCHED])


def look(place: str, dot: Optional[str] = None) -> Look:
    """The top of `place`'s repository now (`Look`): its `.git`, or `dot`, a bare repository's own folder (`place`
    itself), which has no `.gitmodules`."""
    bare = dot is not None
    place = paths.seen(place)  # the paths Tureen opens them at, in the Flatpak (WP-186)
    dot = paths.seen(dot) if dot is not None else os.path.join(place, '.git')
    gitmodules = None if bare else _hashed(os.path.join(place, '.gitmodules'))
    try:
        info = os.lstat(dot)
    except OSError:
        return Look(gitmodules=gitmodules)
    kind = 'folder' if stat.S_ISDIR(info.st_mode) else 'link' if stat.S_ISLNK(info.st_mode) else 'file'
    if kind != 'folder':
        return Look(kind, (info.st_dev, info.st_ino), gitmodules=gitmodules)
    return Look(kind, (info.st_dev, info.st_ino), _names(dot), _names(os.path.join(dot, 'modules')),
                _names(os.path.join(dot, 'worktrees')), gitmodules, _hashed(os.path.join(dot, 'config')),
                _hashes(os.path.join(dot, 'hooks')), _hashes(os.path.join(dot, 'info')),
                _hashed(os.path.join(dot, 'objects', 'info', 'alternates')))


def changes(place: str, before: Look, after: Look, dot: Optional[str] = None) -> list:
    """What changed at the top of `place`'s repository (its `.git`, or `dot`, a bare repository's own folder) from
    `before` to `after` that could make git run a program or read another repository, in sentences for the model and
    the folder's record."""
    dot = dot if dot is not None else os.path.join(place, '.git')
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
        if before.kind == 'folder' and after.config != before.config:
            said.append(f'{dot}/config changed, which can name programs git runs.')
        for folder, what in (('hooks', 'hooks'), ('info', 'files')):
            new = sorted({name for name, _hash in getattr(after, folder) - getattr(before, folder)})
            gone = sorted({name for name, _hash in getattr(before, folder)} - {name for name, _hash in
                                                                                getattr(after, folder)})
            if (new or gone) and before.kind == 'folder':
                said.append(f'There are new, changed or removed {what} in {dot}/{folder}: {_plain((new + gone)[:10])}.')
        if before.kind == 'folder' and after.alternates != before.alternates:
            said.append(f'{dot}/objects/info/alternates changed, which points git at the objects of another '
                        'repository.')
    if after.gitmodules != before.gitmodules:
        said.append(f'{os.path.join(place, ".gitmodules")} changed, which can make git take a new submodule.')
    return said


class Watch:
    """The check after one command (see the module): the places it looks at, from the run's `folders` (a
    `paths.Folders`) and the granted folders' rows in `store`, every folder of the run where the command is not
    `contained`, the writable ones where it is. `take` (the runner's `started`) takes the "before"; `after` gives
    ({folder id: sentences to hold}, notes to say), nothing where `take` was not reached; `again` makes what it saw the
    "before" of the next look (a command kept running, WP-266)."""

    def __init__(self, working: str, folders: paths.Folders, store: Any, contained: bool):
        self.working, self.folders = working, folders
        self.rows: dict = {}  # a folder of the run -> its granted folder's row
        for grant in folders.granted:
            if (contained and grant.trust == 'read_only') or grant.folder_id is None or store is None:
                continue
            row = store.get(grant.folder_id)
            if row is not None:
                self.rows[grant.path] = row
        places = [(working, None), *((path, None) for path in self.rows)]
        for row in self.rows.values():
            places += [(os.path.dirname(entry), None) if os.path.basename(entry) == '.git' else (entry, entry)
                       for entry in row['repositories'] or ()]  # a bare repository is looked at as its own folder
        self.places = list(dict.fromkeys(places))[:WATCHED]
        self.looks: Optional[dict] = None
        self.seen: Optional[dict] = None  # what the last `after` saw
        self.looked = threading.Event()  # an `after` has ended

    def take(self):
        try:
            self.looks = {(place, dot): look(place, dot) for place, dot in self.places}
        except Exception:
            log.exception('The repositories of %s could not be looked at before a command', self.working)

    def _row(self, place: str) -> Optional[dict]:
        holders = [path for path in self.rows if paths.within(place, path)]
        return self.rows[max(holders, key=len)] if holders else None

    def after(self, cancel: Any = None) -> tuple:
        try:
            return self._after(cancel)
        finally:
            self.looked.set()

    def _after(self, cancel: Any) -> tuple:
        held: dict = {}
        notes: list = []
        if self.looks is None:
            return held, notes
        seen: dict = {}
        for (place, dot), before in self.looks.items():
            seen[(place, dot)] = now = look(place, dot)
            said = changes(place, before, now, dot)
            row = self._row(place)
            if said and row is not None:
                held.setdefault(row['id'], []).extend(said)
            elif said:
                notes.extend(said)
        for path, row in self.rows.items():
            if row['repositories'] is None:
                continue
            try:
                met = tuple(paths.real(found) for found in
                            contain.repositories(paths.seen(path), self.folders.own, cancel))
            except contain.Refused as exc:
                notes.append(f'{path} could not be checked for new repositories after the command ({exc}); nothing '
                             'is held against it, and the git tool looks again before each operation.')
                continue
            new = [found for found in met if found not in row['repositories']]
            if new:
                held.setdefault(row['id'], []).append(
                    f'There is a repository the folder did not hold when it was granted: {_plain(new[:5])}.')
        self.seen = seen
        return held, notes

    def again(self, seconds: float = AGAIN_SECONDS):
        """What the last `after` saw becomes the "before" of the next: the look once a command kept running past its
        call has ended, after the look as its call handed it back (WP-266), which it waits for (at most `seconds`: a
        command that ends as it is handed back must not be looked at against the first "before" twice)."""
        if not self.looked.wait(seconds):
            log.warning('The look at the repositories of %s as its command was handed back did not end in time',
                        self.working)
        if self.seen is not None:
            self.looks = self.seen


def git_tools(folders: Any = None, submit: Optional[Callable] = None, hosts: Any = None,
              containment: Optional[Callable[[], Any]] = None) -> list:
    """The OS tool that works with git, registered under `SOURCE` with the file tools (see `Git`); `containment`
    gives the daemon's mode, for host access in the Flatpak (WP-187)."""
    return [Git(folders, submit, hosts, containment)]


__all__ = ['ADDED_ENVIRONMENT', 'ADDED_OPTIONS', 'CHANGING', 'D15_ENVIRONMENT', 'D15_OPTIONS', 'FIELDS', 'FILTERED',
           'FLOOR', 'FORCED_FIELDS', 'FORCE_WORDS', 'FORM', 'GIT_OWN', 'Git', 'HTTPS', 'HTTPS_PLAIN', 'LOCAL',
           'LOG_COUNT', 'LOG_MOST', 'LOOK_GRACE_SECONDS', 'LOOK_MOST', 'LOOK_SECONDS', 'Look', 'MERGE', 'OPERATIONS',
           'PACK_OPTIONS', 'PATCH', 'PENDING', 'REACHING', 'REACHING_ENVIRONMENT', 'REACHING_FORM', 'REACHING_OPTIONS',
           'REACHING_REFUSED', 'REACHING_WHERE', 'READING', 'REFUSED_KEYS', 'REMOTES_MOST', 'REMOTES_SECONDS',
           'REMOTE_REFUSED', 'REQUIRED', 'Reach', 'SOURCE', 'SSH', 'SSH_OPTIONS', 'STASH_ACTIONS', 'TAGS_WORDS',
           'TAG_FIELDS', 'UNCOMMITTED_SECONDS', 'WATCHED', 'WHERE', 'Watch', 'agent_socket', 'arguments', 'asked',
           'attributes_filter', 'changed_configs', 'changes', 'checked', 'digest', 'entries', 'environment', 'excludes',
           'front', 'git_tools', 'known_hosts', 'listing', 'locating', 'look', 'looked_again', 'merge_arguments',
           'network_arguments', 'network_environment', 'network_front', 'pack', 'patterns', 'program',
           'reaching_refused', 'recorded_keys', 'refused_key', 'remote_part', 'remotes', 'remotes_shown', 'safe_path',
           'shown_address', 'ssh_command', 'ssh_options', 'transport', 'values', 'version_of']
