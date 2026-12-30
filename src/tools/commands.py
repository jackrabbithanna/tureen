"""Reading a command line for the policy (step 7, WP-172): its pieces, the blocked list, the unasked list, and the
prefix an "always" may remember. Headless and pure: nothing here runs, opens or looks up anything.

**This is a guard against accidents, not a boundary.** The sandbox is the boundary (A7): a contained command is held
by the kernel whatever its line says. These lists read text, and text can always say more than they see.

**Parsing** (`parse`). A line of plain words joined by `&&`, `||`, `;` or `|` is read into its pieces, each a list of
words with the quoting taken off as `sh` would (single quotes, double quotes, a backslash). Anything else makes the
whole line one unknown command (`Line.why` says what): a redirection, a substitution (`$(…)`, backticks, `<(…)`), a
variable or other `$` expansion, a glob or a brace that would expand to names nobody has read, an assignment
(`NAME=value cmd`, `NAME+=value cmd`), a here-document, a subshell or a group, a background `&`, a comment, a
newline, a shell keyword (`if`, `for`, `!`, `time` …), an empty piece, an unclosed quote, or any control
character. An unknown line is never
covered by the unasked list or a prefix rule. Its pieces are still made out as well as they can be (`Line.guessed`,
with the inside of each `$(…)`, `(…)` and backtick read again), for the blocked list and deny rules alone.

**The blocked list** (`blocked`, `BLOCKED`): refused whatever else is true, a typed call and a contained command
included. A piece is checked through what runs another command (`through`): a wrapper (`sudo`, `env`, `timeout`,
`xargs`, see `WRAPPERS`), each rest of it that starts at a word that is not an option being weighed, so that an
option's value never hides the command; a shell's `-c` line, `env -S` and `eval`; `find -exec …`. A blocked piece
anywhere blocks the line; a word that names a disk device (`DEVICE`) blocks it whatever program has it, and so does a
fork bomb's shape; a line given inside a line deeper than `_DEPTH` is blocked too (`NESTED`). A rest that only
happens to start with a blocked program's name, as an argument (`timeout 5 make reboot`), is blocked as well: the list
errs toward refusing. What it cannot catch: a name
made when the line runs (`$X -rf /`, `$(echo rm)`), a program fed its commands on standard input (`… | sh`) or from a
file (a script, a Makefile, an alias), an interpreter's own code (`python -c '…'` that calls `reboot` itself), a program
copied or linked under another name, and a request sent to a service (a D-Bus call to log out). The kernel is what
holds such a command, where it is contained; where it is not, it is asked about by rule, and these are the rules.

**The unasked list** (`unasked`, `READS`): a single plain command whose program only reads, each with its own check
of options, and whose operands, and the value of every option that takes one, are paths inside the working folder
(no leading `/` or `~`, no `..`); an option word holding `/`, `~` or `..` anywhere else is not let through, and
`--files0-from` never is. Nothing on it writes a file, runs another program or reaches the network; `git` is not on
it, nor any interpreter, shell, `env`, `xargs`, `sed`, `awk`, `tee`, `curl` or `wget`. A pipeline of such pieces is not
a single command and is asked about. A link inside the folder may still lead out: the `shell` tool (WP-177) resolves
an unasked command's operands with `tools.paths` and, where one lies outside the folders, is protected or is a secret
file, marks its call `Risk.ask_every`, which asks every time.

**The prefix** (`prefix`): what "always" on a command's question remembers (a `command` rule, matched word by word):
the program as typed, with its subcommand where it has one (`SUBCOMMANDS`, matched by name: `npm test`, `cargo build`,
`make check`; `npm run build` takes the script's name too). For such a program, none where the word after it is an
option or missing (`npm --silent exec x`, `cmake --build .`), but the bare program alone where it runs its default
target (`make`, `ninja`, see `BARE_TARGETS`). None for an unknown line, a compound one, a blocked one, or a program
that runs whatever it is given (`NO_PREFIX`, `NO_PREFIX_SUBCOMMANDS`: a shell, an interpreter, a wrapper, `git`),
or one whose rule would allow too much (`NO_PREFIX` too: one that deletes, overwrites, moves or links files, changes
their modes or owners, unpacks an archive, signals, transfers over the network, mounts, or installs for the system).
Such a question offers once, for this run and no.

**Git** (`git_refused`, WP-178): a git that would change a repository is the git tool's, never a command's. Each
command a line runs (`unwrapped`: through wrappers, a shell's `-c`, `env -S`, `eval`, `find -exec`), whose program is
`git` or a dashed `git-…` by name, is read past git's own options (those taking a value, `GIT_TAKES`) to its
subcommand: one of `GIT_READS` (`branch` only listing, `GIT_BRANCH_LISTS`) runs as any command, by the rules above,
unless git is given an option that points it at another repository or configuration (`GIT_GLOBAL_REFUSED`: `-c`,
`--config-env`, `--git-dir`, `--work-tree`, `--exec-path`, `-C`) or the subcommand one that writes a file, runs a
program or reads outside the repository (`GIT_READ_REFUSED`: `--output`, `--ext-diff`, `--textconv`, `--no-index`,
`--contents`, `--filters`, and `grep`'s `-O`); any other subcommand (`init` and `clone` among them, which neither the
shell nor the git tool offers), a git whose subcommand cannot be found in the words read, and any git in a line the
parser does not take apart (a redirection of a reading git's output, `git diff > p.txt`, among them) are refused,
contained or not, typed or not. Nothing else changes for git: it is on no list that lets a command through and no
prefix is offered for it.
"""
import posixpath
import re
from dataclasses import dataclass
from typing import Callable, Iterable, Iterator, Optional

JOINS = ('&&', '||', ';', '|')
# What made a line one unknown command (`Line.why`).
REDIRECTION, SUBSTITUTION, EXPANSION, GLOB, ASSIGNMENT, SUBSHELL, BACKGROUND = (
    'redirection', 'substitution', 'expansion', 'glob', 'assignment', 'subshell', 'background')
NEWLINE, COMMENT, KEYWORD, EMPTY, QUOTE, CONTROL = 'newline', 'comment', 'keyword', 'empty', 'quote', 'control'
# Words a shell reads as its own grammar when they begin a piece.
KEYWORDS = frozenset(('if', 'then', 'else', 'elif', 'fi', 'for', 'while', 'until', 'do', 'done', 'case', 'esac',
                      'select', 'function', 'time', 'coproc', '!', '[[', ']]', '{', '}', 'in'))
_NAME = re.compile(r'[A-Za-z_][A-Za-z0-9_]*\+?=')  # an assignment: `NAME=value`, `NAME+=value`
_DEPTH = 3  # how deep a line given inside a line (`bash -c '…'`, `env -S`, `eval`, `find -exec`) is read
NESTED = 'nesting'  # what blocks a line given inside lines deeper than `_DEPTH`


@dataclass(frozen=True)
class Line:
    """A command line read: its `pieces` (tuples of words) and the `joins` between them, for a plain line; `why` it
    is one unknown command, else None; and its pieces as well as they could be made out (`guessed`), for the blocked
    list and deny rules alone (a plain line's are its pieces)."""
    text: str
    pieces: tuple = ()
    joins: tuple = ()
    why: Optional[str] = None
    guessed: tuple = ()

    @property
    def unknown(self) -> bool:
        return self.why is not None

    @property
    def single(self) -> bool:
        """A single plain command: known, and one piece."""
        return self.why is None and len(self.pieces) == 1


def _scan(text: str) -> tuple:
    """(pieces, joins, why) of `text`. On the first thing a plain line may not hold, `why` names it and the scan goes
    on leniently: an operator it does not take ends a piece, a character it does not take is kept in its word."""
    pieces: list = []
    joins: list = []
    words: list = []
    word: Optional[list] = None  # the word being read, as characters; None between words
    raw: list = []  # the word as typed, quotes and all
    why: list = []

    def note(reason):
        if not why:
            why.append(reason)

    def end_word():
        nonlocal word, raw
        if word is not None:
            typed = ''.join(raw)
            if not words and (typed in KEYWORDS or _NAME.match(typed)):
                note(KEYWORD if typed in KEYWORDS else ASSIGNMENT)  # dropped from the guess: the command follows
            elif not (typed in ('{', '}') and not words):
                words.append(''.join(word))
        word, raw = None, []

    def end_piece(join):
        end_word()
        if not words:
            note(EMPTY)
        else:
            pieces.append(tuple(words))
        words.clear()
        if join is not None:
            joins.append(join)

    def char(c, typed=None):
        nonlocal word
        if word is None:
            word = []
        word.append(c)
        raw.append(c if typed is None else typed)

    i, n = 0, len(text)
    while i < n:
        c = text[i]
        two = text[i:i + 2]
        if c in ' \t':
            end_word()
        elif c in '\n\r':
            note(NEWLINE)
            end_piece(None)
        elif ord(c) < 32 or ord(c) == 127:
            note(CONTROL)
            end_word()
        elif c == "'":
            close = text.find("'", i + 1)
            if close < 0:
                note(QUOTE)
                close = n
            if word is None:
                word = []
            word.extend(text[i + 1:close])
            raw.append(text[i:close + 1])
            i = close + 1
            continue
        elif c == '"':
            if word is None:
                word = []
            raw.append('"')
            i += 1
            while i < n and text[i] != '"':
                d = text[i]
                if d == '\\' and i + 1 < n and text[i + 1] in '"\\$`':
                    word.append(text[i + 1])
                    i += 2
                    continue
                if d in '$`':
                    note(SUBSTITUTION if d == '`' or text[i:i + 2] == '$(' else EXPANSION)
                elif d in '\n\r' or d == '\\' and i + 1 < n and text[i + 1] in '\n\r':
                    note(NEWLINE)
                elif ord(d) < 32 or ord(d) == 127:
                    note(CONTROL)
                word.append(d)
                i += 1
            if i >= n:
                note(QUOTE)
            raw.append('"')
            i += 1
            continue
        elif c == '\\':
            if i + 1 >= n or text[i + 1] in '\n\r':
                note(NEWLINE if i + 1 < n else QUOTE)
                i += 2
                continue
            char(text[i + 1], text[i:i + 2])
            i += 2
            continue
        elif two in ('&&', '||'):
            end_piece(two)
            i += 2
            continue
        elif two in ('|&', ';;', ';&'):
            note(REDIRECTION if two == '|&' else KEYWORD)
            end_piece(None)
            i += 2
            continue
        elif c in ';|':
            end_piece(c)
        elif c == '&':
            note(BACKGROUND)
            end_piece(None)
        elif c in '<>':
            note(SUBSTITUTION if text[i + 1:i + 2] == '(' else REDIRECTION)
            end_piece(None)
        elif c in '()':
            note(SUBSHELL)
            end_piece(None)
        elif c == '`':
            note(SUBSTITUTION)
            end_piece(None)
        elif c == '$':
            note(SUBSTITUTION if text[i + 1:i + 2] == '(' else EXPANSION)
            char(c)
        elif c in '*?[':
            note(GLOB)
            char(c)
        elif c in '{}':
            note(GLOB)
            char(c)
        elif c == '#' and word is None:
            note(COMMENT)
            char(c)
        else:
            char(c)
        i += 1
    end_word()
    if words:
        pieces.append(tuple(words))
    elif joins or not pieces:
        note(EMPTY)  # a line that ends on a join, or holds nothing
    return tuple(pieces), tuple(joins), why[0] if why else None


# The inside of `$(…)`, `<(…)`, `(…)` and backticks, innermost first, read again for an unknown line's guess.
_INNER = re.compile(r'\(([^()]*)\)|`([^`]*)`')


def parse(text: str) -> Line:
    """`text` read (see the module). ValueError for one that is not text."""
    if not isinstance(text, str):
        raise ValueError('A command line is text')
    pieces, joins, why = _scan(text.strip(' \t\r\n'))  # a line break at either end runs nothing
    if why is None:
        return Line(text, pieces, joins, None, pieces)
    guessed = list(pieces)
    inner, seen = text, 0
    while seen < 8:
        found = [one or two for one, two in _INNER.findall(inner)]
        if not found:
            break
        for part in found:
            guessed.extend(_scan(part)[0])
        inner = _INNER.sub(' ', inner)
        seen += 1
    return Line(text, (), joins, why, tuple(dict.fromkeys(guessed)))


def _name(word: str) -> Optional[str]:
    """The program a piece's first word names, for the lists: a bare name, or an absolute path's last part. A
    relative path (`./build.sh`) is a file of the folder, named by no list."""
    if '/' not in word:
        return word
    return posixpath.basename(word) if word.startswith('/') else None


# The blocked list.

_HOME = '/home/user'  # `~` and `$HOME` stand for a home folder when a path is weighed


def _whole(word: str) -> bool:
    """Whether a path names the whole system, a top-level folder of it, or a home folder: `/`, `/usr`, `/*`, `~`,
    `~/`, `$HOME`, `/home/name`, `~/..`."""
    path = word.strip()
    for home in ('${HOME}', '$HOME', '~'):
        if path == home or path.startswith(home + '/'):
            path = _HOME + path[len(home):]
            break
    else:
        if re.match(r'~[^/]+', path):  # another user's home folder
            path = '/home/' + path[1:]
    if not path.startswith('/'):
        return False
    while path.endswith(('/*', '/.')):
        path = path[:-2]
    path = posixpath.normpath(path or '/')
    if path.startswith('//'):
        path = path[1:]
    parts = [part for part in path.split('/') if part]
    return len(parts) <= 1 or len(parts) == 2 and parts[0] in ('home', 'Users')


def _operands(args) -> list:
    """The words of `args` that are not options (all of them after `--`)."""
    found, ended = [], False
    for word in args:
        if ended or word == '-' or not word.startswith('-'):
            found.append(word)
        elif word == '--':
            ended = True
    return found


def _has(args, short: str, long: str) -> bool:
    """Whether `args` hold the short option `short` (alone or among others, `-rf`) or the long one `long` (or a
    shortening of it, as GNU's reading takes one), before any `--`."""
    for word in args:
        if word == '--':
            return False
        if word.startswith('--'):
            given = word[2:].split('=', 1)[0]
            if given and long.startswith(given):
                return True
        elif word.startswith('-') and any(letter in word[1:] for letter in short):
            return True
    return False


def _removes_whole(args) -> bool:
    """`rm` of the whole system or a home folder, recursively, or with `--no-preserve-root`."""
    if _has(args, '', 'no-preserve-root'):
        return True
    return _has(args, 'rR', 'recursive') and any(_whole(word) for word in _operands(args))


def _changes_whole(args) -> bool:
    """`chmod`, `chown`, `chgrp` of the whole system or a home folder, recursively."""
    return (_has(args, '', 'no-preserve-root')
            or _has(args, 'R', 'recursive') and any(_whole(word) for word in _operands(args)))


def _moves_whole(args) -> bool:
    """`mv` of the whole system or a home folder: any operand but the last, the destination; with `-t DIR`
    (`--target-directory`) every operand, the destination being the option's value."""
    sources, target, ended, taking = [], False, False, False
    for word in args:
        if taking:
            taking = False
        elif ended or word == '-' or not word.startswith('-'):
            sources.append(word)
        elif word == '--':
            ended = True
        elif word.startswith('--'):
            name, has_value, _value = word.partition('=')
            if len(name) > 3 and '--target-directory'.startswith(name):
                target, taking = True, not has_value
        elif 't' in word[1:]:
            target = True
            taking = word.endswith('t')  # `-t DIR`; `-tDIR` holds its value
    return any(_whole(word) for word in (sources if target else sources[:-1]))


def _finds_and_deletes(args) -> bool:
    """`find` from the whole system or a home folder that deletes what it finds, or runs a program that removes or
    changes it."""
    starts = []
    for word in args:
        if word.startswith('-') or word in ('(', '!', ')'):
            break
        starts.append(word)
    if not any(_whole(word) for word in starts):
        return False
    if '-delete' in args:
        return True
    for index, word in enumerate(args):
        if word in FIND_RUNS and index + 1 < len(args):
            if _name(args[index + 1]) in ('rm', 'shred', 'chmod', 'chown', 'chgrp', 'mv', 'dd', 'truncate'):
                return True
    return False


def _signals_many(args) -> bool:
    """`kill` of more than one process: PID 0 (its group), -1 (every process) or another negative number (a group);
    `kill -1` alone too, which reads as either."""
    words = list(args)
    if words in (['-1'], ['0']):
        return True
    targets, index = [], 0
    if index < len(words) and words[index] in ('-s', '-n', '--signal'):
        index += 2
    elif index < len(words) and words[index].startswith('-') and words[index] != '--':
        index += 1  # the signal: `-9`, `-KILL`
    for word in words[index:]:
        if word != '--':
            targets.append(word)
    return any(word == '0' or re.fullmatch(r'-\d+', word) for word in targets)


def _verb_not(allowed: frozenset, takes: str, takes_long: frozenset) -> Callable:
    """A check that blocks a program unless the first word that is not an option, nor the value of one that takes a
    value (short `takes`, long `takes_long`, given apart), is one of `allowed`."""
    def check(args) -> bool:
        taking = False
        for word in args:
            if taking:
                taking = False
            elif word.startswith('--'):
                taking = '=' not in word and word in takes_long
            elif word.startswith('-') and len(word) > 1:
                taking = word[-1] in takes
            else:
                return word not in allowed
        return False
    return check


def _crontab_changes(args) -> bool:
    """`crontab` but `crontab -l`, which only lists."""
    return list(args) != ['-l']


def ALWAYS(args) -> bool:
    """Blocked whatever its arguments."""
    return True

# Each blocked program, and when: ALWAYS, or a check of its arguments. Programs are matched by name (`_name`), and a
# piece is weighed through its wrappers (`WRAPPERS`), so `sudo rm -rf /` and `env X=1 shutdown` are both caught.
BLOCKED: dict = {
    # Another user's rights, or a way out of Tureen's sandbox.
    'sudo': ALWAYS, 'sudoedit': ALWAYS, 'su': ALWAYS, 'doas': ALWAYS, 'pkexec': ALWAYS, 'run0': ALWAYS,
    'flatpak-spawn': ALWAYS,  # `--host` leaves the Flatpak's sandbox
    'host-spawn': ALWAYS, 'distrobox-host-exec': ALWAYS,  # likewise, out of a toolbox or a distrobox
    # A process the call's stop would not reach: started by the service manager, at a time, or let go of.
    'systemd-run': ALWAYS, 'nohup': ALWAYS, 'setsid': ALWAYS, 'disown': ALWAYS, 'at': ALWAYS, 'batch': ALWAYS,
    'crontab': _crontab_changes,
    # Ending the system or the session.
    'shutdown': ALWAYS, 'reboot': ALWAYS, 'poweroff': ALWAYS, 'halt': ALWAYS, 'init': ALWAYS, 'telinit': ALWAYS,
    'kexec': ALWAYS, 'gnome-session-quit': ALWAYS,
    'systemctl': _verb_not(frozenset(('status', 'show', 'cat', 'list-units', 'list-unit-files', 'list-timers',
                                      'list-sockets', 'list-dependencies', 'is-active', 'is-enabled', 'is-failed')),
                           'tpPsHMno', frozenset(('--type', '--property', '--state', '--signal', '--host', '--machine',
                                                  '--lines', '--output', '--kill-whom', '--kill-value', '--root',
                                                  '--image', '--what', '--job-mode', '--preset-mode', '--timestamp',
                                                  '--message', '--boot-loader-entry', '--boot-loader-menu',
                                                  '--reboot-argument', '--when', '--check-inhibitors', '--drop-in'))),
    'loginctl': _verb_not(frozenset(('list-sessions', 'list-users', 'list-seats', 'show-session', 'show-user',
                                     'show-seat', 'session-status', 'user-status', 'seat-status')),
                          'pPsHMno', frozenset(('--property', '--signal', '--host', '--machine', '--lines', '--output',
                                                '--kill-whom', '--kill-value'))),
    # A signal to more than one process.
    'killall': ALWAYS, 'killall5': ALWAYS, 'pkill': ALWAYS, 'skill': ALWAYS, 'kill': _signals_many,
    # Destroying a disk or a file system (`DEVICE` catches a device named to any program, `dd of=/dev/sda` too).
    'mkfs': ALWAYS, 'mke2fs': ALWAYS, 'mkswap': ALWAYS, 'wipefs': ALWAYS, 'fdisk': ALWAYS, 'sfdisk': ALWAYS,
    'cfdisk': ALWAYS, 'parted': ALWAYS, 'gdisk': ALWAYS, 'sgdisk': ALWAYS, 'blkdiscard': ALWAYS,
    # Removing, giving away or moving the whole system or a home folder.
    'rm': _removes_whole, 'chmod': _changes_whole, 'chown': _changes_whole, 'chgrp': _changes_whole,
    'mv': _moves_whole, 'find': _finds_and_deletes,
}
# A word that names a disk, a partition or memory, alone or after `=` (`of=/dev/sda`): blocked in any piece.
DEVICE = re.compile(r'(^|=)/dev/(sd[a-z]|hd[a-z]|vd[a-z]|xvd[a-z]|nvme\d|mmcblk\d|md\d|dm-\d|loop\d|sr\d|mapper/|'
                    r'disk/|mem$|kmem$|port$)')
# A function that calls itself twice at once, piped, the fork bomb's shape (`:(){ :|:& };:`).
FORK_BOMB = re.compile(r'(?:^|[\s;&|])(?:function\s+)?(\S+?)\s*(?:\(\s*\))?\s*\{[^}]*?\1\s*\|\s*\1')

# The programs that run another command given after their own options, whose rest is weighed again: the rest from
# each word that is not an option (an option's value may come first: `timeout -s KILL 5 reboot`).
WRAPPERS = frozenset(('sudo', 'doas', 'run0', 'pkexec', 'env', 'nice', 'nohup', 'timeout', 'time', 'command', 'exec',
                      'builtin', 'stdbuf', 'ionice', 'chrt', 'taskset', 'setsid', 'unshare', 'nsenter', 'chroot',
                      'flock', 'watch', 'strace', 'ltrace', 'xargs', 'parallel', 'firejail', 'systemd-run', 'runuser',
                      'sg', 'script', 'caffeinate', 'gtimeout', 'busybox', 'toybox',
                      'prlimit', 'setpriv', 'fakeroot', 'faketime', 'xvfb-run', 'dbus-run-session', 'tmux', 'screen'))
# The programs whose `-c` takes a command line as one word: it is read again (`bash -c 'rm -rf /'`).
SHELLS = frozenset(('sh', 'bash', 'dash', 'zsh', 'ksh', 'mksh', 'yash', 'fish', 'csh', 'tcsh', 'busybox', 'su',
                    'flock', 'script', 'eval', 'ash', 'rbash', 'ksh93', 'oksh', 'posh', 'nu', 'xonsh', 'elvish',
                    'osh', 'ysh'))
# The actions of `find` that run a command given after them, to `;` or `+`.
FIND_RUNS = frozenset(('-exec', '-execdir', '-ok', '-okdir'))


def _given_line(name: str, args) -> Optional[str]:
    """The command line a shell is given with `-c` (`bash -ec '…'`, `bash -c -- '…'`: the first word after it that is
    not an option), or `env` with `-S` (`-S '…'`, `-S'…'`, `--split-string=…`); None for none."""
    for index, word in enumerate(args):
        if word == '--':
            return None
        if name == 'env':
            if word in ('-S', '--split-string'):
                return args[index + 1] if index + 1 < len(args) else None
            if word.startswith('--split-string='):
                return word.partition('=')[2]
            if word.startswith('-S'):
                return word[2:]
        elif name in SHELLS and word.startswith('-') and not word.startswith('--') and 'c' in word[1:]:
            return next((later for later in args[index + 1:] if not later.startswith('-')), None)
    return None


def _program(name: str) -> Optional[Callable]:
    if name.startswith('mkfs.') or name.startswith('mkfs_'):
        name = 'mkfs'
    return BLOCKED.get(name)


FORK = 'fork bomb'


def _weighed(word: str) -> bool:
    """Whether a rest whose program is `word` is weighed on all its words: one on the blocked list, or one that is
    given a line (`-c`, `-S`, `eval`, `-exec`). Any other is the blocked list's by its name alone."""
    name = _name(word)
    return name is not None and (_program(name) is not None or name in SHELLS or name in ('env', 'eval', 'find'))


def _through(words: tuple, depth: int, most: Optional[int] = None) -> Iterator:
    """`through`, each command with whether it is a line of its own (`True`) or a rest of one given before (`False`,
    whose words were all seen in it). A rest not `_weighed` is given with its first `most` words (its name alone for
    None), so that a long line's rests are not each copied whole."""
    if not words:
        return
    if depth > _DEPTH:
        yield NESTED, True
        return
    rests = [words]
    name = _name(words[0])
    if name in WRAPPERS:  # every later rest is one of these: a wrapper inside needs no walk of its own
        rests += [words[index:] if _weighed(words[index]) else words[index:index + (most or 1)]
                  for index in range(1, len(words)) if not (words[index].startswith('-') or _NAME.match(words[index]))]
    for number, command in enumerate(rests):
        yield command, number == 0
        name = _name(command[0])
        if name is None:
            continue
        args = command[1:]
        given = ' '.join(args) if name == 'eval' else _given_line(name, args)
        if given is not None:
            inner = parse(given)
            if FORK_BOMB.search(inner.text):
                yield FORK, True
            for piece in inner.guessed:
                yield from _through(piece, depth + 1, most)
        if name == 'find':
            for index, word in enumerate(args):
                if word in FIND_RUNS:
                    rest = []
                    for later in args[index + 1:]:
                        if later in (';', '+'):
                            break
                        rest.append(later)
                    yield from _through(tuple(rest), depth + 1, most)


def through(words: tuple, depth: int = 0) -> Iterator:
    """Each command a piece runs, as the blocked list and deny rules weigh it: the piece itself; for a wrapper, each
    rest of it that starts at a word that is not an option; for a shell's `-c`, `env -S` and `eval`, the pieces of the
    line given, and `FORK` where it has a fork bomb's shape; for `find -exec …`, the command given. `NESTED` where a
    line is given deeper than `_DEPTH`."""
    for command, _own in _through(words, depth):
        yield command


def _blocked_piece(words: tuple, own: bool = True) -> Optional[str]:
    """The program one command (`through`) is blocked by, or the word naming a device (looked for in a line of its
    own: a rest's words were all in it); None when it is not."""
    if own:
        for word in words:
            if DEVICE.search(word):
                return word
    name = _name(words[0])
    check = _program(name) if name is not None else None
    return name if check is not None and check(words[1:]) else None


def blocked_text(text: str, depth: int = 0) -> Optional[str]:
    """`blocked` for a command line given as text."""
    return NESTED if depth > _DEPTH else blocked(parse(text), depth)


def blocked(line: Line, depth: int = 0) -> Optional[str]:
    """What blocks a command line: the program, the word naming a device, `FORK` or `NESTED`; None when nothing on
    the blocked list is found (see the module for what it cannot find)."""
    if FORK_BOMB.search(line.text):
        return FORK
    for words in line.guessed:
        for command, own in _through(words, depth):
            found = command if isinstance(command, str) else _blocked_piece(command, own)
            if found:
                return found
    return None


RULE_WORDS = 32  # the most words of a command a rule is matched against through its wrappers (`unwrapped`)


def unwrapped(line: Line) -> tuple:
    """Each command a line runs (`through` each of its pieces, as well as made out), its program by name where it is
    named by an absolute path (`/usr/bin/npm`), cut to its first `RULE_WORDS` words: what a deny `command` rule is
    matched against beside the pieces as typed."""
    found: dict = {}
    for words in line.guessed:
        for command, _own in _through(words, 0, RULE_WORDS):
            if isinstance(command, tuple):
                command = command[:RULE_WORDS]
                name = _name(command[0])
                found[command] = None
                if name is not None and name != command[0]:
                    found[(name, *command[1:])] = None
    return tuple(found)


# The shell's own that change the folder the commands after them work in.
MOVES = frozenset(('cd', 'chdir', 'pushd', 'popd'))


def moves(line: Line) -> bool:
    """Whether a line of several commands may change the folder it works in as it goes, so that where it begins does not say
    where each of them works: `cd ../other && make check`. As well as it is made out, and one run through a wrapper counts."""
    return len(line.guessed) > 1 and any(command[0] in MOVES for command in unwrapped(line))


def words(line: Line) -> Iterator:
    """Every word of the commands a line runs, as well as they are made out (`Line.guessed`), those of a line given to a
    shell's `-c`, `env -S` or `eval` and of `find -exec` among them: (the word, whether it is its command's first,
    whether it is surely the word sh reads: False in a line not plain and in a line given, where a `$` or a `*` may stand
    for something else)."""
    for piece in line.guessed:
        for number, (command, own) in enumerate(_through(piece, 0)):
            if own and isinstance(command, tuple):
                for index, word in enumerate(command):
                    yield word, index == 0, number == 0 and not line.unknown


# The unasked list.

@dataclass(frozen=True)
class Reads:
    """A program on the unasked list, and its check: the short options (`refused`, letters) and the long ones
    (`refused_long`, whole names; any shortening of one is refused too) that would write, run or reach out; the short
    options that take a value (`takes`: the rest of the word, or else the next word) and those that take one only in
    the rest of their word (`optional`), each value being a path inside the working folder (`_local`); whether its
    operands are paths (`paths`), each to be inside the working folder; the most operands it takes (`most`); and a
    check of its own (`check`, given the words after the program and those that are operands)."""
    refused: str = ''
    refused_long: tuple = ()
    takes: str = ''
    optional: str = ''
    paths: bool = True
    most: Optional[int] = None
    check: Optional[Callable] = None


def _find_reads(args, operands) -> bool:
    """`find` with none of the actions that run, delete or write a file."""
    return not any(word in FIND_REFUSED for word in args)


def _date_reads(args, operands) -> bool:
    """`date` showing a time: its operands are formats (`+%F`), never a time to set."""
    return all(word.startswith('+') for word in operands)


FIND_REFUSED = frozenset((*FIND_RUNS, '-delete', '-fprint', '-fprint0', '-fprintf', '-fls'))
# Refused on every program of the list: it reads the names of the files to read from a file named by its value.
REFUSED_LONG = ('--files0-from',)
_ANY = Reads()
_WORDS = Reads(paths=False)

# Each program that runs unasked, one per line, with its check. Nothing here writes, runs another program or reaches
# the network with the options it lets through.
READS: dict = {
    'ls': _ANY, 'cat': _ANY, 'head': _ANY, 'tail': _ANY, 'wc': _ANY, 'nl': _ANY, 'tac': _ANY, 'rev': _ANY,
    'od': _ANY, 'hexdump': _ANY, 'strings': _ANY, 'stat': _ANY, 'du': _ANY, 'df': _ANY, 'diff': _ANY, 'cmp': _ANY,
    'comm': _ANY, 'join': _ANY, 'paste': _ANY, 'cut': _ANY, 'fold': _ANY, 'fmt': _ANY, 'expand': _ANY,
    'unexpand': _ANY, 'column': _ANY, 'realpath': _ANY, 'readlink': _ANY, 'test': _ANY,
    'md5sum': _ANY, 'sha1sum': _ANY, 'sha224sum': _ANY, 'sha256sum': _ANY, 'sha384sum': _ANY, 'sha512sum': _ANY,
    'b2sum': _ANY, 'cksum': _ANY,
    'grep': _ANY, 'egrep': _ANY, 'fgrep': _ANY,  # GNU grep has no option that writes or runs anything
    'find': Reads(check=_find_reads),  # not -exec, -execdir, -ok, -okdir, -delete, -fprint, -fprint0, -fprintf, -fls
    # -C writes a compiled magic file; -f reads the names of the files to read from a file; -z and -Z may run a
    # program to uncompress.
    'file': Reads(refused='CfzZ', refused_long=('--compile', '--files-from', '--uncompress', '--uncompress-noreport'),
                  takes='emFP'),
    'sort': Reads(refused='oT', refused_long=('--output', '--compress-program', '--temporary-directory'),
                  takes='kStT'),  # -o writes; --compress-program runs a program; -T writes temporary files there
    'uniq': Reads(most=1),  # a second operand is a file it writes
    'tree': Reads(refused='oR', takes='LPIH'),  # -o writes its listing to a file; -R, with -H, writes one in each
    # -s sets the time; -f prints a date for each line of a file; -r takes a file, inside; -I takes its value attached.
    'date': Reads(refused='sf', refused_long=('--set', '--file'), takes='dr', optional='I', paths=False,
                  check=_date_reads),
    'pwd': Reads(paths=False, most=0), 'echo': _WORDS, 'printf': _WORDS, 'true': _WORDS, 'false': _WORDS,
    'tr': _WORDS, 'seq': _WORDS, 'sleep': _WORDS, 'basename': _WORDS, 'dirname': _WORDS, 'which': _WORDS,
    'whoami': _WORDS, 'id': _WORDS, 'uname': _WORDS, 'nproc': _WORDS, 'arch': _WORDS,
}


def _local(word: str) -> bool:
    """Whether a path given to a reading program stays in the working folder: relative, not through `..`, not the
    home folder. (A link inside may still lead out; the sandbox, where there is one, holds that.)"""
    return word == '-' or not (word.startswith(('/', '~')) or '..' in word.split('/'))


def _plain(word: str) -> bool:
    """Whether an option's word names no path: no `/`, `~` or `..` in it."""
    return not ('/' in word or '~' in word or '..' in word)


def reads(words: tuple) -> bool:
    """Whether one piece's program is on the unasked list and its options and operands pass its check."""
    if not words or '/' in words[0]:
        return False
    spec = READS.get(words[0])
    if spec is None:
        return False
    args = words[1:]
    operands = []
    ended = taking = False
    for word in args:
        if taking:  # the value of the option before: a path inside, whatever the program
            if not _local(word):
                return False
            taking = False
            continue
        if ended or word == '-' or not word.startswith('-') or spec is READS['find']:
            operands.append(word)
            continue
        if word == '--':
            ended = True
        elif word.startswith('--'):
            name, has_value, value = word.partition('=')
            if len(name) > 2 and any(refused.startswith(name) for refused in (*spec.refused_long, *REFUSED_LONG)):
                return False
            if not _plain(name) or has_value and not _local(value):
                return False
        else:
            rest = word[1:]
            for index, letter in enumerate(rest):
                if letter in spec.refused:
                    return False
                if letter in spec.takes or letter in spec.optional:
                    value = rest[index + 1:]
                    if value and not _local(value):
                        return False
                    taking = not value and letter in spec.takes  # its value is the next word
                    break
            else:
                if not _plain(word):  # `-f/etc/x`: a value attached to an option the list does not know
                    return False
    if spec.most is not None and len(operands) > spec.most:
        return False
    if spec.paths and not all(_local(word) for word in operands if not (spec is READS['find'] and
                                                                     word.startswith('-'))):
        return False
    return spec.check is None or spec.check(args, operands)


def unasked(line: Line) -> bool:
    """Whether a line runs unasked by the list: a single plain command that only reads (`reads`)."""
    return line.single and reads(line.pieces[0])


# The prefix an "always" remembers.

# The programs that take a subcommand, which their prefix includes: `npm test`, `cargo build`, `make check`. Matched
# by name (`_name`), `./gradlew` and `./mvnw` as typed.
SUBCOMMANDS = frozenset(('npm', 'pnpm', 'yarn', 'cargo', 'go', 'meson', 'make', 'gmake', 'ninja', 'pip', 'pip3',
                         'uv', 'poetry', 'pipenv', 'pdm', 'hatch', 'tox', 'nox', 'gradle', 'gradlew', './gradlew',
                         'mvn', './mvnw', 'dotnet', 'rustup', 'gem', 'bundle', 'rake', 'composer', 'mix', 'zig',
                         'just', 'task', 'turbo', 'nx', 'flatpak-builder', 'cmake', 'ctest', 'conda', 'mise', 'asdf'))
# The programs whose `run` takes a script's name after it, which the prefix includes too: `npm run build`.
SCRIPT_RUNNERS = frozenset(('npm', 'pnpm', 'yarn'))
# Those of them that run a default target when given nothing: the bare program alone is offered as a prefix.
BARE_TARGETS = frozenset(('make', 'gmake', 'ninja', 'just', 'task', 'rake', 'ctest', 'tox', 'nox'))
# Programs no prefix is offered for: a shell, an interpreter or a program that runs what it is given, so that a rule
# for it would allow anything, and programs a rule for would allow too much. Matched by name, with a version after
# it or not (`python3.12`, `pypy3`, `tclsh8.6`: `VERSIONED`).
NO_PREFIX = frozenset((
    # Shells.
    'sh', 'bash', 'dash', 'zsh', 'ksh', 'mksh', 'yash', 'fish', 'csh', 'tcsh', 'busybox', 'toybox', 'ash', 'rbash',
    'ksh93', 'oksh', 'posh', 'nu', 'xonsh', 'elvish', 'osh', 'ysh',
    # Interpreters.
    'python', 'pypy', 'node', 'nodejs', 'deno', 'bun', 'perl', 'ruby', 'php', 'lua', 'luajit', 'tclsh', 'wish',
    'Rscript', 'R', 'julia', 'java', 'jshell', 'kotlin', 'scala', 'groovy', 'pwsh', 'powershell', 'osascript',
    'guile', 'racket', 'sbcl', 'clisp', 'ocaml', 'ghci', 'runghc', 'runhaskell', 'irb', 'erl', 'elixir', 'iex',
    'swipl', 'awk', 'gawk', 'mawk', 'nawk', 'sed', 'expect', 'ipython', 'ts-node', 'tsx', 'zx', 'gjs',
    # Programs that run shell commands or code given to them.
    'sqlite3', 'vim', 'vi', 'nvim', 'ed', 'ex', 'emacs',
    # Programs that run another program given to them.
    'env', 'sudo', 'doas', 'su', 'pkexec', 'run0', 'nice', 'nohup', 'timeout', 'time', 'command', 'exec', 'builtin',
    'eval', 'source', '.', 'xargs', 'parallel', 'stdbuf', 'ionice', 'chrt', 'taskset', 'setsid', 'unshare',
    'nsenter', 'chroot', 'flock', 'watch', 'strace', 'ltrace', 'gdb', 'lldb', 'valgrind', 'perf', 'firejail', 'bwrap',
    'flatpak-spawn', 'flatpak', 'systemd-run', 'script', 'sg', 'newgrp', 'runuser', 'ssh', 'docker', 'podman',
    'toolbox', 'distrobox', 'nix', 'nix-shell', 'npx', 'pnpx', 'bunx', 'uvx', 'pipx', 'prlimit', 'setpriv',
    'fakeroot', 'faketime', 'xvfb-run', 'dbus-run-session', 'tmux', 'screen',
    'find',  # -exec runs a program
    'git',  # aliases, hooks and its configuration run programs; git goes through Tureen's git tool (WP-178)
    # Programs that delete, overwrite, move or link files, or change their modes or owners: a rule for the program
    # would allow it on any file.
    'rm', 'rmdir', 'unlink', 'shred', 'truncate', 'mv', 'cp', 'ln', 'install', 'dd', 'tee', 'chmod', 'chown', 'chgrp',
    'chattr', 'setfacl',
    # Programs that unpack an archive, overwriting what is there.
    'tar', 'unzip', 'zip', '7z', 'cpio',
    # Programs that signal a process.
    'kill',
    # Programs that send or fetch over the network.
    'curl', 'wget', 'scp', 'sftp', 'rsync', 'ftp', 'nc', 'ncat', 'netcat', 'socat', 'telnet',
    # Programs that change the system: mounts and package managers (pip and pip3 keep their subcommand form).
    'mount', 'umount', 'apt', 'apt-get', 'dnf', 'yum', 'pacman', 'zypper', 'snap', 'brew',
))
VERSIONED = re.compile(r'-?[0-9][0-9.]*$')  # a version after a program's name: `3.12`, `8.6`, `-3`
# A program's subcommands that run what they are given, for which no prefix is offered either.
NO_PREFIX_SUBCOMMANDS = frozenset((('npm', 'exec'), ('npm', 'x'), ('npm', 'explore'), ('pnpm', 'exec'),
                                   ('pnpm', 'dlx'), ('yarn', 'dlx'), ('yarn', 'exec'), ('yarn', 'node'), ('uv', 'run'),
                                   ('uv', 'tool'), ('poetry', 'run'), ('pipenv', 'run'), ('pdm', 'run'),
                                   ('hatch', 'run'), ('conda', 'run'), ('go', 'run'), ('dotnet', 'exec'),
                                   ('mise', 'exec'), ('mise', 'x'), ('asdf', 'exec'), ('bundle', 'exec'),
                                   ('composer', 'exec'), ('nx', 'exec'), ('mix', 'run'), ('mix', 'eval'),
                                   ('cargo', 'script')))


def _subcommand(word: str) -> bool:
    return bool(word) and not word.startswith('-') and '=' not in word and '/' not in word


def _no_prefix(name: str) -> bool:
    return name in NO_PREFIX or VERSIONED.sub('', name) in NO_PREFIX


def prefix(line: Line) -> Optional[tuple]:
    """The prefix "always" on this line's question remembers, as words as typed; None where none is offered (see
    the module)."""
    if not line.single or blocked(line):
        return None
    words = line.pieces[0]
    name = _name(words[0])
    if name is not None and _no_prefix(name):
        return None
    program = name if name in SUBCOMMANDS else words[0] if words[0] in SUBCOMMANDS else None
    if program is None:
        return words[:1]
    if len(words) == 1:  # the bare program: its default target, for those that have one
        return words if program in BARE_TARGETS else None
    if not _subcommand(words[1]) or (program, words[1]) in NO_PREFIX_SUBCOMMANDS:
        return None  # an option before the subcommand may change what it means (`npm --silent exec`, `go -C d run`)
    if program in SCRIPT_RUNNERS and words[1] in ('run', 'run-script'):
        return words[:3] if len(words) > 2 and _subcommand(words[2]) else None
    return words[:2]


# The most words a Never written without a card may name (`rules/addNever`), and the most characters of each. A prefix a card
# offers has three words at most (`prefix`) and no bound on a word's length.
NEVER_WORDS, NEVER_CHARACTERS = 16, 200


def first_words(text: str) -> Optional[tuple]:
    """The words of `text` as a `command` rule keeps them, where it is the beginning of one plain command; None where it is not
    (a sign that joins commands, an expansion, an open quote, nothing at all), since a rule of such words would match no command, nor where they are more or longer than
    a rule made so may name, or one holds a NUL or a line break."""
    line = parse(text)
    if not line.single or len(line.pieces[0]) > NEVER_WORDS:
        return None
    fit = all(word and len(word) <= NEVER_CHARACTERS and not any(sign in word for sign in '\0\r\n') for word in line.pieces[0])
    return line.pieces[0] if fit else None


def unoffered(words: tuple) -> Optional[str]:
    """The program these words name, where it is one no prefix is offered for (`NO_PREFIX`); None for any other. One that Tureen
    has a tool of its own for is among them (`git`), since what that tool does is no command."""
    name = _name(words[0])
    return name if name is not None and _no_prefix(name) else None


# Git (see the module): the subcommands a command line may run, which only read; `branch` only with these words
# (and names only after `--list` or `-l`); git's options before its subcommand that take the next word as their value.
GIT_READS = ('status', 'diff', 'log', 'show', 'rev-parse', 'ls-files', 'ls-tree', 'cat-file', 'rev-list', 'shortlog',
             'grep', 'blame', 'describe', 'branch', 'version')
# What neither the shell nor the git tool offers; git's own options and a reading subcommand's that are refused.
GIT_UNOFFERED = frozenset(('init', 'clone'))
GIT_GLOBAL_REFUSED = ('-c', '--config-env', '--git-dir', '--work-tree', '--exec-path', '-C')
GIT_READ_REFUSED = ('--output', '--ext-diff', '--textconv', '--no-index', '--contents', '--filters')
GIT_GREP_REFUSED = ('-O', '--open-files-in-pager')
GIT_BRANCH_LISTS = frozenset(('--list', '-l', '-a', '--all', '-r', '--remotes', '-v', '-vv', '--verbose',
                              '--show-current', '--no-color', '--no-column'))
GIT_TAKES = frozenset(('-C', '-c', '--git-dir', '--work-tree', '--namespace', '--config-env', '--super-prefix',
                       '--attr-source', '--list-cmds'))
GIT_UNREAD = 'git'  # what `git_refused` gives for a git whose subcommand cannot be found


def _git_subcommand(name: str, args: tuple) -> Optional[tuple]:
    """(git's subcommand, the words after it) for a command whose program is `name` (`git`, or `git-…` dashed), or
    None where none is found in `args`; ('', ()) for git with no subcommand (its version, help or usage)."""
    if name != 'git':
        return name[4:], args
    taking = False
    for index, word in enumerate(args):
        if taking:
            taking = False
        elif word in GIT_TAKES:
            taking = True
        elif not word.startswith('-'):
            return word, args[index + 1:]
    return None if taking else ('', ())


def _option(words: Iterable[str], options: Iterable[str]) -> Optional[str]:
    """The first of `options` among `words`, alone, with `=` and its value, or a short one with its value joined."""
    for word in words:
        for option in options:
            if word == option or word.startswith(option + '=') or len(option) == 2 and word.startswith(option):
                return option
    return None


def _git_reads(subcommand: str, args: tuple) -> bool:
    if subcommand not in GIT_READS:
        return False
    if subcommand != 'branch':
        return True
    listing = any(word in ('--list', '-l') for word in args)
    return all(word in GIT_BRANCH_LISTS if word.startswith('-') else listing for word in args)


def git_refused(line: Line) -> Optional[str]:
    """The git command a line runs that a command may not (its words to the subcommand, or `GIT_UNREAD` where it
    cannot be read); None where it runs none (see the module)."""
    for command in unwrapped(line):
        name = _name(command[0])
        if name is None or not (name == 'git' or name.startswith('git-')):
            continue
        if line.unknown:
            return GIT_UNREAD
        found = _git_subcommand(name, command[1:])
        if found is None or len(command) >= RULE_WORDS:  # its words may go on past those read
            return GIT_UNREAD
        subcommand, args = found
        before = command[1:len(command) - len(args) - (1 if subcommand and name == 'git' else 0)]
        given = _option(before, GIT_GLOBAL_REFUSED)
        if given is not None:
            return f'git {given}'
        if subcommand and not _git_reads(subcommand, args):
            return f'git {subcommand}'
        given = _option(args, GIT_READ_REFUSED + (GIT_GREP_REFUSED if subcommand == 'grep' else ()))
        if given is not None:
            return f'git {subcommand} {given}'
    return None


__all__ = ['NEVER_CHARACTERS', 'NEVER_WORDS', 'BARE_TARGETS', 'BLOCKED', 'DEVICE', 'FIND_REFUSED', 'FORK', 'FORK_BOMB', 'Line', 'NESTED', 'NO_PREFIX',
           'NO_PREFIX_SUBCOMMANDS', 'READS', 'REFUSED_LONG', 'Reads', 'SHELLS', 'SUBCOMMANDS', 'WRAPPERS', 'blocked',
           'blocked_text', 'GIT_BRANCH_LISTS', 'GIT_GLOBAL_REFUSED', 'GIT_GREP_REFUSED', 'GIT_READ_REFUSED',
           'GIT_READS', 'GIT_TAKES', 'GIT_UNOFFERED', 'GIT_UNREAD', 'first_words', 'git_refused', 'moves', 'parse',
           'prefix', 'reads', 'through', 'unasked', 'unoffered', 'unwrapped', 'words']
