"""Commands and the policy (step 7, WP-172): the command line read into pieces, the blocked list, the unasked list, the
prefix an "always" remembers, and the order of the check for a call that runs a command.

Every command line here is data: it is parsed and weighed, never run. Many are the dangerous lines the lists exist
for. Tables first: each kind of line as read; each kind against each list; the check alone for each step of the order.
Then through the executor of a real engine, with the kit's `kit_execute` giving a command risk: a question's facts, a
prefix rule made by "always" and matched word by word, none offered for an interpreter, "never" writing a deny, a
blocked line refused when typed, and a contained line run unasked."""
import unittest
from dataclasses import replace

from src.engine import records as rec
from src.settings_policy import ASKING
from src.tools import EXECUTE, Risk, ToolContext, commands
from src.tools.commands import parse
from src.tools.paths import Folders, Grant, Where
from src.tools.policy import (ALLOW_ALWAYS, ALLOW_ONCE, ALLOW_RUN, BLOCKED, BY_ANSWER, BY_CONTAINED, BY_RULE,
                              BY_SETTING, BY_TYPED, BY_UNASKED, CHAT, DENY, NOBODY, REJECT_ALWAYS, REJECT_ONCE,
                              TERMINAL_OPTIONS, Allow, Answer, Ask, Call, Limit, Refuse, check)
from src.tools.types import Script
from test_tool_executor import ExecutorCase, call, ours
from tool_kit import Execute, shell_call

NEVER, ONCE_PER_RUN, ALWAYS = ASKING
PREFIXED = (ALLOW_ONCE, ALLOW_RUN, ALLOW_ALWAYS, REJECT_ONCE, REJECT_ALWAYS)
UNPREFIXED = (ALLOW_ONCE, ALLOW_RUN, REJECT_ONCE)
BARE = (ALLOW_ONCE, REJECT_ONCE)

# Each kind of line as read: (line, its pieces, or why it is one unknown command).
READ_AS = [
    ('ls', (('ls',),)),
    ('ls -la src', (('ls', '-la', 'src'),)),
    ('  ls  -l  ', (('ls', '-l'),)),
    ('ls\n', (('ls',),)),  # a line break at the end runs nothing more
    ('make && make check', (('make',), ('make', 'check'))),
    ('make || true', (('make',), ('true',))),
    ('cd build; ninja', (('cd', 'build'), ('ninja',))),
    ('cat a | wc -l', (('cat', 'a'), ('wc', '-l'))),
    ("echo 'a; b && c | d'", (('echo', 'a; b && c | d'),)),
    ('echo "a > b" x\\ y', (('echo', 'a > b', 'x y'),)),
    ('r""m -rf /', (('rm', '-rf', '/'),)),
    ("find . -name '*.py'", (('find', '.', '-name', '*.py'),)),
    ('git commit -m "if then $"', commands.EXPANSION),
    ('echo "$(id)"', commands.SUBSTITUTION),
    ('ls > out.txt', commands.REDIRECTION),
    ('ls 2>&1', commands.REDIRECTION),
    ('cat < in', commands.REDIRECTION),
    ('cat <<EOF', commands.REDIRECTION),
    ('diff <(ls a) <(ls b)', commands.SUBSTITUTION),
    ('echo $(id)', commands.SUBSTITUTION),
    ('echo `id`', commands.SUBSTITUTION),
    ('echo $HOME', commands.EXPANSION),
    ('echo ${HOME}', commands.EXPANSION),
    ('ls *.py', commands.GLOB),
    ('ls file?', commands.GLOB),
    ('ls [ab]', commands.GLOB),
    ('echo {a,b}', commands.GLOB),
    ('CC=gcc make', commands.ASSIGNMENT),
    ('X+=1 reboot', commands.ASSIGNMENT),
    ('(cd x && make)', commands.SUBSHELL),
    ('{ ls; }', commands.GLOB),
    ('sleep 1 &', commands.BACKGROUND),
    ('ls # all', commands.COMMENT),
    ('ls\nrm x', commands.NEWLINE),
    ('ls \\\nrm', commands.NEWLINE),
    ('if true; then ls; fi', commands.KEYWORD),
    ('! ls', commands.KEYWORD),
    ('time make', commands.KEYWORD),
    ('ls |& cat', commands.REDIRECTION),
    ('ls ;; ls', commands.KEYWORD),
    ('ls && ', commands.EMPTY),
    ('&& ls', commands.EMPTY),
    ('ls; ', commands.EMPTY),
    ('', commands.EMPTY),
    ("echo 'open", commands.QUOTE),
    ('echo "open', commands.QUOTE),
    ('ls\x07', commands.CONTROL),
]

# Each kind of line against each list: (line, blocked by, runs unasked, the prefix "always" would remember).
LISTS = [
    # Plain, reading: on the unasked list.
    ('ls -la', None, True, ('ls',)),
    ('cat README.md', None, True, ('cat',)),
    ('wc -l src/main.py', None, True, ('wc',)),
    ('grep -rn TODO src', None, True, ('grep',)),
    ('head -n 5 a.txt', None, True, ('head',)),
    ("find . -name '*.py' -type f", None, True, None),  # find: never a prefix (-exec)
    ('sort -k2 -t, data.csv', None, True, ('sort',)),
    ('date +%F', None, True, ('date',)),
    ('date -d yesterday +%F', None, True, ('date',)),
    ('echo /etc/passwd', None, True, ('echo',)),  # echo's operands are words, not paths
    ('pwd', None, True, ('pwd',)),
    # Reading programs with an option, an operand or a path that is not read-only, or not inside: asked.
    ('cat /etc/passwd', None, False, ('cat',)),
    ('cat ~/.ssh/id_ed25519', None, False, ('cat',)),
    ('cat ../outside.txt', None, False, ('cat',)),
    ('grep -r key /', None, False, ('grep',)),
    ("find . -name x -exec rm '{}' ';'", None, False, None),
    ('find . -delete', None, False, None),
    ('find . -fprint out', None, False, None),
    ('sort -o out data', None, False, ('sort',)),
    ('sort -no out data', None, False, ('sort',)),
    ('sort --out=x data', None, False, ('sort',)),
    ('sort --compress-program=gzip data', None, False, ('sort',)),
    ('uniq in out', None, False, ('uniq',)),
    ('date -s 2020-01-01', None, False, ('date',)),
    ('date 0101000020', None, False, ('date',)),
    ('file -C -m magic', None, False, ('file',)),
    ('tree -o list.txt', None, False, ('tree',)),
    ('pwd extra', None, False, ('pwd',)),
    ('./ls', None, False, ('./ls',)),  # a file of the folder, not the program
    ('/usr/bin/ls', None, False, ('/usr/bin/ls',)),
    # Not on the list at all.
    ('git status', None, False, None),
    ('sed -n 1p a.txt', None, False, None),
    ('awk 1 a.txt', None, False, None),
    ('tee out.txt', None, False, None),  # programs that change, signal or transfer: never a prefix
    ('curl https://example.org', None, False, None),
    ('wget https://example.org', None, False, None),
    ('rm -rf build', None, False, None),
    ('cp a b', None, False, None),
    ('tar xf a.tar', None, False, None),
    ('apt-get install x', None, False, None),
    ('pytest tests', None, False, ('pytest',)),  # a program of its own: its name alone
    ('mkdir build', None, False, ('mkdir',)),
    ('touch a.txt', None, False, ('touch',)),
    ('pip install -e .', None, False, ('pip', 'install')),
    # A pipeline of reading pieces is not a single command.
    ('ls | wc -l', None, False, None),
    ('cat a && cat b', None, False, None),
    # Subcommands, scripts and runners.
    ('npm test', None, False, ('npm', 'test')),
    ('npm test -- --watch', None, False, ('npm', 'test')),
    ('npm run build', None, False, ('npm', 'run', 'build')),
    ('cargo build --release', None, False, ('cargo', 'build')),
    ('meson test -C build', None, False, ('meson', 'test')),
    ('make', None, False, ('make',)),
    ('make check', None, False, ('make', 'check')),
    ('make -j4 check', None, False, None),  # an option before the target: none
    ('./configure --prefix=/usr', None, False, ('./configure',)),
    # Interpreters, shells and wrappers: no prefix.
    ('python3 -c "print(1)"', None, False, None),
    ('python3.12 setup.py', None, False, None),
    ('node -e 1', None, False, None),
    ('bash -c "make"', None, False, None),
    ('sh build.sh', None, False, None),
    ('env make', None, False, None),
    ('xargs echo', None, False, None),
    ('git log', None, False, None),
    ('npx something', None, False, None),
    ('npm exec something', None, False, None),
    ('uv run pytest', None, False, None),
    ('go run .', None, False, None),
    ('docker run x', None, False, None),
    # Unknown lines: never unasked, never a prefix.
    ('make > log', None, False, None),
    ('CC=gcc make', None, False, None),
    # The blocked list: anywhere in a line, through wrappers, through quoting, in an unknown line.
    ('rm -rf /', 'rm', False, None),
    ('rm -rf /*', 'rm', False, None),
    ('rm -rf ~', 'rm', False, None),
    ('rm -rf ~/', 'rm', False, None),
    ('rm -r -f "$HOME"', 'rm', False, None),
    ('rm -fr /usr', 'rm', False, None),
    ('rm --recursive /home/someone', 'rm', False, None),
    ('rm -rf ~/..', 'rm', False, None),
    ('rm --no-preserve-root -rf x', 'rm', False, None),
    ('ls && rm -rf /', 'rm', False, None),
    ('r""m -rf /', 'rm', False, None),
    ('sudo ls', 'sudo', False, None),
    ('doas make install', 'doas', False, None),
    ('su -c id', 'su', False, None),
    ('pkexec id', 'pkexec', False, None),
    ('timeout 5 sudo id', 'sudo', False, None),
    ('env -i X=1 shutdown -h now', 'shutdown', False, None),
    ('nice -n 10 rm -rf /', 'rm', False, None),
    ('bash -c "rm -rf /"', 'rm', False, None),
    ('sh -ec "reboot"', 'reboot', False, None),
    ('echo $(sudo id)', 'sudo', False, None),
    ('echo "`poweroff`"', 'poweroff', False, None),
    ("find / -delete", 'find', False, None),
    ("find ~ -exec rm -rf '{}' +", 'find', False, None),
    ("find . -exec sudo id ';'", 'sudo', False, None),
    ('mkfs.ext4 /dev/sdb1', '/dev/sdb1', False, None),
    ('mkfs -t ext4 part.img', 'mkfs', False, None),
    ('dd if=/dev/zero of=/dev/sda bs=1M', 'of=/dev/sda', False, None),
    ('cat image > /dev/nvme0n1', '/dev/nvme0n1', False, None),
    ('wipefs -a disk.img', 'wipefs', False, None),
    ('shutdown -h now', 'shutdown', False, None),
    ('reboot', 'reboot', False, None),
    ('systemctl poweroff', 'systemctl', False, None),
    ('systemctl --user stop x', 'systemctl', False, None),
    ('loginctl terminate-user me', 'loginctl', False, None),
    ('gnome-session-quit --force', 'gnome-session-quit', False, None),
    (':(){ :|:& };:', 'fork bomb', False, None),
    ('bomb() { bomb | bomb & }; bomb', 'fork bomb', False, None),
    ('kill -1', 'kill', False, None),
    ('kill 0', 'kill', False, None),
    ('kill -9 -1', 'kill', False, None),
    ('kill -KILL -- -1', 'kill', False, None),
    ('kill -s TERM -2345', 'kill', False, None),
    ('killall python3', 'killall', False, None),
    ('pkill -f server', 'pkill', False, None),
    ('chmod -R 777 /', 'chmod', False, None),
    ('chown -R me ~', 'chown', False, None),
    ('mv ~ /tmp/x', 'mv', False, None),
    ('flatpak-spawn --host id', 'flatpak-spawn', False, None),
    ('nohup ./server', 'nohup', False, None),
    ('setsid ./server', 'setsid', False, None),
    ('systemd-run --user ./server', 'systemd-run', False, None),
    ('crontab -r', 'crontab', False, None),
    # Round 2 of the lead's review, by its numbers.
    # 1. The value of an option is a path too, inside; an option word holding one elsewhere is not let through.
    ('file -f /abs/list', None, False, ('file',)),
    ('file -f list', None, False, ('file',)),  # reads the names of the files to read from a file
    ('file --files-from=list', None, False, ('file',)),
    ('file -z a.gz', None, False, ('file',)),  # may run a program to uncompress
    ('file --uncompress a.gz', None, False, ('file',)),
    ('file -m /abs/magic a', None, False, ('file',)),
    ('file -m/abs/magic a', None, False, ('file',)),
    ('file -m magic a', None, True, ('file',)),
    ('grep -f/abs/file src', None, False, ('grep',)),
    ('grep -f../x src', None, False, ('grep',)),
    ('grep -f /abs/file src', None, False, ('grep',)),
    ('grep --file=/abs/file src', None, False, ('grep',)),
    ('grep -f patterns.txt src', None, True, ('grep',)),
    ('date -f dates.txt', None, False, ('date',)),
    ('date --file=dates.txt', None, False, ('date',)),
    ('date --fi=dates.txt', None, False, ('date',)),
    ('date -r /etc/passwd', None, False, ('date',)),
    ('date -r/etc/passwd', None, False, ('date',)),
    ('date --reference=/etc/passwd', None, False, ('date',)),
    ('date -r a.txt', None, True, ('date',)),
    ("date -I -s '+1 day'", None, False, ('date',)),
    ('date -Iseconds', None, True, ('date',)),
    ('sort --files0-from=list', None, False, ('sort',)),
    ('wc --files0-from=list', None, False, ('wc',)),
    ('du --files0=list', None, False, ('du',)),
    ('ls --color=never src', None, True, ('ls',)),
    # 3. An assignment in first place, `+=` too.
    ('X+=1 reboot', 'reboot', False, None),
    ('X+=1 make', None, False, None),
    # 4. After a wrapper, each rest from a word that is not an option.
    ('timeout -s KILL 5 reboot', 'reboot', False, None),
    ('timeout -k 5 10 reboot', 'reboot', False, None),
    ('timeout -k 5 10 rm -rf /', 'rm', False, None),
    ('env -u A -u B reboot', 'reboot', False, None),
    ('ionice -c 3 -n 7 reboot', 'reboot', False, None),
    ('strace -o a -o b reboot', 'reboot', False, None),
    ('timeout 5 make reboot', 'reboot', False, None),  # an argument named so is refused too: the list errs so
    ('timeout 5 make check', None, False, None),
    # 5. A shell's `-c` line, `env -S`, and running out of depth.
    ("bash -c -- 'reboot'", 'reboot', False, None),
    ("bash -c -x 'reboot'", 'reboot', False, None),
    ("bash -xc 'reboot'", 'reboot', False, None),
    ("env -S'reboot now'", 'reboot', False, None),
    ("env --split-string='shutdown -h now'", 'shutdown', False, None),
    ("env -u A -S 'reboot now'", 'reboot', False, None),
    ('timeout 9 timeout 9 timeout 9 timeout 9 reboot', 'reboot', False, None),
    ('nice nice nice nice nice make', None, False, None),  # wrappers in one piece are no depth
    ('eval eval eval eval eval ls', commands.NESTED, False, None),
    ("bash -c ':(){ :|:& };:'", 'fork bomb', False, None),
    # 6. More shells, wrappers and programs that run what they are given.
    ('ash -c reboot', 'reboot', False, None),
    ('nu -c reboot', 'reboot', False, None),
    ('xonsh -c reboot', 'reboot', False, None),
    ('prlimit --nofile=10 reboot', 'reboot', False, None),
    ('dbus-run-session -- reboot', 'reboot', False, None),
    ('fakeroot make install', None, False, None),
    ('tmux new-session make', None, False, None),
    ('ipython x.py', None, False, None),
    ('ts-node x.ts', None, False, None),
    ('sqlite3 a.db', None, False, None),
    ('vim a.txt', None, False, None),
    ('emacs --batch a', None, False, None),
    ('tclsh8.6 x.tcl', None, False, None),
    ('wish8.6 x.tcl', None, False, None),
    ('guile3.0 x.scm', None, False, None),
    ('pypy3 x.py', None, False, None),
    ('python3.12 -m pytest', None, False, None),
    # 7. Values of options are not operands.
    ('mv -t /tmp a b', None, False, None),
    ('mv --target-directory=/tmp a b', None, False, None),
    ('mv -t /tmp/x ~', 'mv', False, None),
    ('mv --target-directory /tmp/x a ~/', 'mv', False, None),
    ('systemctl -n 50 status x', None, False, ('systemctl',)),
    ('systemctl --user -t service list-units', None, False, ('systemctl',)),
    ('systemctl --lines 50 status x', None, False, ('systemctl',)),
    ('systemctl -t service stop x', 'systemctl', False, None),
    ('loginctl -p Name show-session 1', None, False, ('loginctl',)),
    ('loginctl -p Name terminate-session 1', 'loginctl', False, None),
    ('rm -rf ./build', None, False, None),
    ('mv a b', None, False, None),
    ('kill 1234', None, False, None),
    ('kill -9 1234', None, False, None),
    ('systemctl status x', None, False, ('systemctl',)),
    # 8. Subcommands by name; none after an option, or for a bare program but one with a default target.
    ('/usr/bin/npm exec x', None, False, None),
    ('/usr/bin/npm test', None, False, ('/usr/bin/npm', 'test')),
    ('npm --silent exec x', None, False, None),
    ('uv -q run x', None, False, None),
    ('cmake --build .', None, False, None),
    ('cmake -E rm x', None, False, None),
    ('go -C d run .', None, False, None),
    ('rake -e x', None, False, None),
    ('npm', None, False, None),
    ('npm run', None, False, None),
    ('npm run --silent build', None, False, None),
    ('ninja', None, False, ('ninja',)),
    ('rake', None, False, ('rake',)),
    ('ninja -C build', None, False, None),
    ('composer exec x', None, False, None),
    ('nx exec x', None, False, None),
    ('yarn node x', None, False, None),
    ('npm explore x', None, False, None),
    ('mix run x', None, False, None),
    ('mix eval x', None, False, None),
    ('cargo script x', None, False, None),
    ('bun x y', None, False, None),
    ('./gradlew build', None, False, ('./gradlew', 'build')),
    # Not blocked: the same programs on their own things, or named as words.
    ('rm -f /tmp/file', None, False, None),
    ('chmod -R u+w build', None, False, None),
    ('kill 12345', None, False, None),
    ('kill -9 12345', None, False, None),
    ('echo sudo reboot', None, True, ('echo',)),
    ('git commit -m "rm -rf /"', None, False, None),
    ('systemctl --user status x', None, False, ('systemctl',)),
    ('crontab -l', None, False, ('crontab',)),
    ('dd if=a of=b', None, False, None),
    ('cat /dev/null', None, False, ('cat',)),
]


def settings(**asking):
    values = {f'approval.{risk}': ALWAYS for risk in ('read', 'write', 'network', 'paid', 'execute')}
    values.update({f'approval.{risk}': value for risk, value in asking.items()})
    values.update({'limits.max_tool_calls': 20, 'limits.cost_budget': None})
    return values


def rule(rule_id, prefix, effect='allow'):
    return {'id': rule_id, 'kind': 'command', 'effect': effect, 'profile': '', 'prefix': list(prefix)}


def matching(line, rules):
    """The rules `RuleDatabase.matching` would find for each piece, word by word, as the executor hands them in."""
    return tuple(tuple(found for found in rules if list(words[:len(found['prefix'])]) == found['prefix'])
                 for words in parse(line).guessed)


EXECUTE_TOOL = Execute()


def denies(line, rules):
    """The deny rules `RuleDatabase.matching` would find for each command the line runs through its wrappers
    (`commands.unwrapped`), as the executor hands them in."""
    return tuple(found for words in commands.unwrapped(parse(line)) for found in rules
                 if found['effect'] == 'deny' and list(words[:len(found['prefix'])]) == found['prefix'])


def command_call(line, contained=False, network=False, rules=(), tool_rules=(), kind='agent', profile='tab',
                 can_ask=True, values=None, ask_every=False, where=None, script=None, **facts):
    return Call(EXECUTE_TOOL, Risk(EXECUTE, where=where, command=line, contained=contained, network=network,
                                   ask_every=ask_every, script=script), {}, kind, profile,
                settings() if values is None else values, can_ask=can_ask, source='os', rules=tool_rules,
                command_rules=matching(line, rules), command_denies=denies(line, rules), **facts)


def seen(verdict):
    if isinstance(verdict, Allow):
        return ('allow', verdict.by, verdict.rule_ids)
    if isinstance(verdict, Ask):
        return ('ask', verdict.options, verdict.prefix)
    if isinstance(verdict, Refuse):
        return ('refuse', verdict.code, verdict.rule_ids)
    assert isinstance(verdict, Limit)
    return ('limit', verdict.key)


TYPED = {'kind': 'tool', 'profile': 'cli', 'typed': True}
READ_ONLY_FOLDER = Where('/w/locked', Grant('/w/locked', 'read_only', 2))
NPM = rule(1, ('npm', 'test'))
KINDS = (('inside with the network', {'contained': True, 'network': True}),
         ('outside', {'contained': False, 'network': False}))


def check_rows():
    """(name, call, what the check says), for each step of a command's order."""
    yield from [
        # 1. Blocked: whatever else is true.
        ('blocked, not contained', command_call('rm -rf /'), ('refuse', BLOCKED, ())),
        ('blocked, contained with the network off', command_call('rm -rf ~', contained=True),
         ('refuse', BLOCKED, ())),
        ('blocked, typed', command_call('sudo id', **TYPED), ('refuse', BLOCKED, ())),
        ('blocked, under an allow rule for it', command_call('rm -rf /', rules=(rule(2, ('rm',)),)),
         ('refuse', BLOCKED, ())),
        ('blocked, under execute never', command_call('shutdown now', values=settings(execute=NEVER)),
         ('refuse', BLOCKED, ())),
        ('the chat rule', command_call('ls', kind='chat'), ('refuse', CHAT, ())),
        # 3. Deny rules: its tool's, or a piece's, in a plain line or one made out of an unknown one.
        ('a deny rule for a piece', command_call('ls && npm publish', rules=(rule(3, ('npm', 'publish'), 'deny'),)),
         ('refuse', DENY, (3,))),
        ('a deny rule in an unknown line', command_call('npm publish > log', contained=True,
                                                        rules=(rule(3, ('npm', 'publish'), 'deny'),)),
         ('refuse', DENY, (3,))),
        ('a deny rule of its tool', command_call('ls', tool_rules=({'id': 4, 'kind': 'tool', 'effect': 'deny',
                                                                     'profile': ''},)), ('refuse', DENY, (4,))),
        ('a typed call meets a deny rule', command_call('npm publish', rules=(rule(3, ('npm', 'publish'), 'deny'),),
                                                        **TYPED), ('refuse', DENY, (3,))),
        # Typed: every class, contained or not; no question.
        ('typed, not contained', command_call('npm publish', can_ask=False, **TYPED), ('allow', BY_TYPED, ())),
        ('typed, an unknown line', command_call('make > log', can_ask=False, **TYPED), ('allow', BY_TYPED, ())),
        # Contained, the network off: runs, an unknown line too.
        ('contained, network off', command_call('npm install', contained=True), ('allow', BY_CONTAINED, ())),
        ('contained, network off, unknown', command_call('make > log 2>&1', contained=True),
         ('allow', BY_CONTAINED, ())),
        # Contained with the network on, or not contained: the unasked list, then rules, then the setting.
        *((f'{place}: the unasked list', command_call('ls -la', **flags), ('allow', BY_UNASKED, ()))
          for place, flags in (('network on', {'contained': True, 'network': True}), ('not contained', {}))),
        *((f'{place}: a prefix rule', command_call('npm test --watch', rules=(NPM,), **flags),
           ('allow', BY_RULE, (1,))) for place, flags in (('network on', {'contained': True, 'network': True}),
                                                          ('not contained', {}))),
        ('a prefix rule is word by word', command_call('npm testx', rules=(NPM,)),
         ('ask', PREFIXED, ('npm', 'testx'))),
        ('a prefix rule does not cover a shorter line', command_call('npm', rules=(NPM,)),
         ('ask', UNPREFIXED, None)),
        ('a compound line: each piece by a rule or the list', command_call('npm test && ls', rules=(NPM,)),
         ('allow', BY_RULE, (1,))),
        ('a compound line: one piece uncovered asks', command_call('npm test && npm publish', rules=(NPM,)),
         ('ask', UNPREFIXED, None)),
        ('a compound line of reading pieces alone asks', command_call('ls | wc -l'), ('ask', UNPREFIXED, None)),
        ('an unknown line is covered by no rule', command_call('npm test > log', rules=(NPM,)),
         ('ask', UNPREFIXED, None)),
        ('a tool rule allows no command', command_call('npm test', tool_rules=({'id': 5, 'kind': 'tool',
                                                                                'effect': 'allow', 'profile': ''},)),
         ('ask', PREFIXED, ('npm', 'test'))),
        ('approval.execute never', command_call('npm publish', values=settings(execute=NEVER)),
         ('allow', BY_SETTING, ())),
        ('approval.execute always', command_call('npm publish'), ('ask', PREFIXED, ('npm', 'publish'))),
        ('an interpreter is offered no always', command_call('python3 -c "print(1)"'), ('ask', UNPREFIXED, None)),
        ('a shell is offered no always', command_call('bash -c make'), ('ask', UNPREFIXED, None)),
        ('git alone is offered no always', command_call('git status'), ('ask', UNPREFIXED, None)),
        ('an always-ask command', Call(EXECUTE_TOOL, Risk(EXECUTE, always_ask=True, command='npm test'), {}, 'agent',
                                       'tab', settings(execute=NEVER), can_ask=True, source='os'),
         ('ask', BARE, None)),
        # Asked every time where its tool says so (`Risk.ask_every`), the unasked list and answers notwithstanding.
        ('ask_every on a listed command', command_call('ls', ask_every=True, values=settings(execute=NEVER)),
         ('ask', BARE, None)),
        ('ask_every in a contained command', command_call('make', contained=True, ask_every=True),
         ('ask', BARE, None)),
        ('ask_every, typed', command_call('ls', can_ask=False, ask_every=True, **TYPED), ('allow', BY_TYPED, ())),
        ('ask_every with nobody to ask', command_call('ls', can_ask=False, ask_every=True), ('refuse', NOBODY, ())),
        # 9. A deny rule meets the command through its wrappers and by its program's name; an allow only as typed.
        *((f'a deny rule through {line}', command_call(line, rules=(rule(3, ('npm', 'publish'), 'deny'),)),
           ('refuse', DENY, (3,))) for line in ('nice npm publish', 'command npm publish', 'timeout 60 npm publish',
                                                '/usr/bin/npm publish', "bash -c 'npm publish'",
                                                'timeout -k 5 10 /usr/bin/npm publish --tag x')),
        ('an allow rule is not read through a wrapper', command_call('timeout 60 npm test', rules=(NPM,)),
         ('ask', UNPREFIXED, None)),
        ('an allow rule is not read by the program\'s name', command_call('/usr/bin/npm test', rules=(NPM,)),
         ('ask', PREFIXED, ('/usr/bin/npm', 'test'))),
        # 10. A piece a rule covers may not read a pipe; one the list covers may.
        ('a rule-covered piece fed by a pipe asks', command_call("echo 'x' | make check -f -",
                                                                 rules=(rule(6, ('make', 'check')),)),
         ('ask', UNPREFIXED, None)),
        ('two rule-covered pieces joined by && run', command_call('make check && npm test',
                                                                  rules=(rule(6, ('make', 'check')), NPM)),
         ('allow', BY_RULE, (6, 1))),
        ('a rule-covered piece feeding a reader runs', command_call('make check | tail -20',
                                                                    rules=(rule(6, ('make', 'check')),)),
         ('allow', BY_RULE, (6,))),
        # 13. A command in a read_only folder, not contained: asked every time unless on the unasked list or typed.
        ('read_only folder: a command asks every time', command_call(
            'npm test', rules=(NPM,), values=settings(execute=NEVER), where=READ_ONLY_FOLDER), ('ask', BARE, None)),
        ('read_only folder: an answer for this run does not cover it', command_call(
            'make check', where=READ_ONLY_FOLDER, answers=(Answer(ALLOW_RUN, 'kit_execute', EXECUTE, source='os',
                                                                  command='make check', contained=False,
                                                                  network=False),)), ('ask', BARE, None)),
        ('read_only folder: a listed command runs', command_call('ls -la', where=READ_ONLY_FOLDER),
         ('allow', BY_UNASKED, ())),
        ('read_only folder: typed, it runs', command_call('npm test', where=READ_ONLY_FOLDER, can_ask=False, **TYPED),
         ('allow', BY_TYPED, ())),
        ('read_only folder: contained, the sandbox holds it', command_call('npm test', contained=True,
                                                                           where=READ_ONLY_FOLDER),
         ('allow', BY_CONTAINED, ())),
        ('read_only folder: contained with the network, as anywhere', command_call(
            'npm test', contained=True, network=True, rules=(NPM,), where=READ_ONLY_FOLDER), ('allow', BY_RULE, (1,))),
        ('an ask folder: as anywhere', command_call('npm test', rules=(NPM,), where=Where('/w/work', Grant(
            '/w/work', 'ask', 1))), ('allow', BY_RULE, (1,))),
        # While the run plans first (WP-285): not contained and not on the unasked list, asked every time, once or no,
        # whatever the rules, settings, answers or typing; contained, as ever (its tool holds the folders read-only).
        ('planning: a command asks every time under an allow rule', command_call(
            'npm test', rules=(NPM,), values=settings(execute=NEVER), planning=True), ('ask', BARE, None)),
        ('planning: an answer for this run does not cover it', command_call(
            'make check', planning=True, answers=(Answer(ALLOW_RUN, 'kit_execute', EXECUTE, source='os',
                                                         command='make check', contained=False, network=False),)),
         ('ask', BARE, None)),
        ('planning: typed, it is asked too', command_call('npm test', planning=True, **TYPED), ('ask', BARE, None)),
        ('planning: nobody to ask', command_call('npm test', can_ask=False, planning=True), ('refuse', NOBODY, ())),
        ('planning: a listed command runs', command_call('ls -la', planning=True), ('allow', BY_UNASKED, ())),
        ('planning: contained, as ever', command_call('npm test', contained=True, planning=True),
         ('allow', BY_CONTAINED, ())),
        ('planning: a deny rule first', command_call('npm publish', rules=(rule(7, ('npm', 'publish'), 'deny'),),
                                                     planning=True), ('refuse', DENY, (7,))),
        ('planning: blocked first', command_call('rm -rf /', planning=True), ('refuse', BLOCKED, ())),
        # Who is asked.
        ('nobody to ask', command_call('npm publish', can_ask=False), ('refuse', NOBODY, ())),
        ('a command\'s run is offered the terminal\'s options', command_call('npm publish', profile='cli'),
         ('ask', TERMINAL_OPTIONS, None)),
        ('yes execute never covers a command', command_call('npm publish', profile='cli',
                                                            yes=frozenset({EXECUTE})),
         ('ask', TERMINAL_OPTIONS, None)),
        # Answers: once per run by source, for each later command where the question said so (WP-410), else by
        # containment and network too; for this run by the same line.
        ('once_per_run after a yes to another command of the source', command_call(
            'make', values=settings(execute=ONCE_PER_RUN),
            answers=(Answer(ALLOW_ONCE, 'kit_execute', EXECUTE, source='os', command='npm test', contained=False,
                            network=False),)), ('allow', BY_ANSWER, ())),
        *((f'once_per_run after a yes that covers later ones: {first}, then {then}', command_call(
            'make', values=settings(execute=ONCE_PER_RUN), **later,
            answers=(Answer(ALLOW_ONCE, 'kit_execute', EXECUTE, source='os', command='npm test', covers=True, **asked),)),
           ('allow', BY_ANSWER, ()))
          for first, asked in KINDS for then, later in KINDS if first != then),
        ('once_per_run not for a skill\'s command after a yes that covers later ones', command_call(
            'make', values=settings(execute=ONCE_PER_RUN), script=Script('pdf', 'run.sh', None, True),
            answers=(Answer(ALLOW_ONCE, 'kit_execute', EXECUTE, source='os', command='npm test', contained=True,
                            network=True, covers=True),)), ('ask', BARE, None)),
        ('once_per_run not after a yes of another source that covers later ones', command_call(
            'make', values=settings(execute=ONCE_PER_RUN),
            answers=(Answer(ALLOW_ONCE, 'kit_execute', EXECUTE, source='kit', command='make', contained=False,
                            network=False, covers=True),)), ('ask', PREFIXED, ('make',))),
        ('once_per_run not after a no that would have covered later ones', command_call(
            'make', values=settings(execute=ONCE_PER_RUN),
            answers=(Answer(REJECT_ONCE, 'kit_execute', EXECUTE, source='os', command='npm test', contained=False,
                            network=False, covers=True),)), ('ask', PREFIXED, ('make',))),
        ('once_per_run not after a yes inside the sandbox whose question did not say so', command_call(
            'make', values=settings(execute=ONCE_PER_RUN),
            answers=(Answer(ALLOW_ONCE, 'kit_execute', EXECUTE, source='os', command='make', contained=True,
                            network=True),)), ('ask', PREFIXED, ('make',))),
        ('once_per_run not after a yes of another source', command_call(
            'make', values=settings(execute=ONCE_PER_RUN),
            answers=(Answer(ALLOW_ONCE, 'kit_execute', EXECUTE, source='kit', command='make', contained=False,
                            network=False),)), ('ask', PREFIXED, ('make',))),
        ('once_per_run not after a yes to an execute that ran no command', command_call(
            'make', values=settings(execute=ONCE_PER_RUN),
            answers=(Answer(ALLOW_ONCE, 'kit_execute', EXECUTE, source='os'),)), ('ask', PREFIXED, ('make',))),
        ('for this run covers the same line', command_call(
            'make check', answers=(Answer(ALLOW_RUN, 'kit_execute', EXECUTE, source='os', command='make check',
                                          contained=False, network=False),)), ('allow', BY_ANSWER, ())),
        ('for this run not another line', command_call(
            'make install', answers=(Answer(ALLOW_RUN, 'kit_execute', EXECUTE, source='os', command='make check',
                                            contained=False, network=False),)),
         ('ask', PREFIXED, ('make', 'install'))),
    ]


class ReadingTests(unittest.TestCase):
    def test_each_kind_of_line_is_read_into_pieces_or_is_one_unknown_command(self):
        for text, expected in READ_AS:
            with self.subTest(text=text):
                line = parse(text)
                if isinstance(expected, tuple):
                    self.assertEqual((line.pieces, line.why), (expected, None))
                    self.assertEqual(line.guessed, expected)
                else:
                    self.assertEqual((line.pieces, line.why), ((), expected))
                    self.assertTrue(line.unknown)

    def test_an_unknown_line_s_pieces_are_made_out_with_what_is_inside_it(self):
        self.assertEqual(parse('FOO=1 rm -rf / > log').guessed, (('rm', '-rf', '/'), ('log',)))
        self.assertIn(('sudo', 'id'), parse('echo "x $(sudo id) y"').guessed)
        self.assertIn(('poweroff',), parse('echo `poweroff`').guessed)
        with self.assertRaises(ValueError):
            parse(['ls'])

    def test_every_word_of_what_a_line_runs_and_whether_it_is_surely_the_word(self):
        self.assertEqual(list(commands.words(commands.parse("cat 'a $b' && ./x.sh -n"))), [
            ('cat', True, True), ('a $b', False, True), ('./x.sh', True, True), ('-n', False, True)])
        found = list(commands.words(commands.parse('sh -c "./in.sh $x" > out')))
        self.assertIn(('./in.sh', True, False), found)
        self.assertFalse([word for word in found if word[2]])
        self.assertIn(('./y.sh', True, False), list(commands.words(commands.parse(r'find . -exec ./y.sh {} +'))))

    def test_each_kind_of_line_against_each_list(self):
        for text, blocked, unasked, prefix in LISTS:
            with self.subTest(text=text):
                line = parse(text)
                self.assertEqual((commands.blocked(line), commands.unasked(line), commands.prefix(line)),
                                 (blocked, unasked, prefix))

    def test_the_lists_hold_what_the_plan_names(self):
        self.assertNotIn('git', commands.READS)
        for program in ('sh', 'bash', 'python', 'python3', 'node', 'env', 'xargs', 'sed', 'awk', 'tee', 'curl', 'wget',
                        'perl'):
            with self.subTest(program=program):
                self.assertNotIn(program, commands.READS)
        for program in ('bash', 'sh', 'python', 'node', 'env', 'xargs', 'git'):
            with self.subTest(program=program):
                self.assertIn(program, commands.NO_PREFIX)
        for program in ('sudo', 'su', 'doas', 'shutdown', 'reboot', 'killall', 'pkill', 'mkfs'):
            with self.subTest(program=program):
                self.assertIs(commands.BLOCKED[program], commands.ALWAYS)


class CommandCheckTests(unittest.TestCase):
    def test_each_call_gets_its_verdict(self):
        names = set()
        for name, given, expected in check_rows():
            with self.subTest(name):
                self.assertNotIn(name, names)
                names.add(name)
                self.assertEqual(seen(check(given)), expected)

    def test_a_command_risk_says_what_it_runs_and_how(self):
        where = Where('/w/work', Grant('/w/work', 'ask', 1, True))
        risk = Execute().risk(shell_call('ls', contained=True, network=True),
                              ToolContext(folders=Folders('/w/work', (where.grant,))))
        self.assertEqual(risk, Risk(EXECUTE, where=where, command='ls', contained=True, network=True))
        self.assertEqual(Execute().risk({'argv': ['ls']}, ToolContext()), EXECUTE)
        for bad in ({'risk_class': 'write', 'command': 'ls'}, {'risk_class': EXECUTE, 'command': ' '},
                    {'risk_class': EXECUTE, 'contained': True}, {'risk_class': EXECUTE, 'command': 'ls',
                                                                  'network': 'yes'}):
            with self.subTest(**{key: repr(value) for key, value in bad.items()}), self.assertRaises(ValueError):
                Risk(**bad)
        refused = check(command_call('sudo id'))
        self.assertIn('blocked list', refused.reason)
        self.assertIn('sudo', refused.reason)


# Through the executor.

class Guarded(Execute):
    """`kit_execute` whose `confirm` finds the call touches what must be asked about every time (`Risk.ask_every`),
    as a shell finds a listed command's operand outside the folders, or a secret file."""
    name = 'kit_guarded'

    def confirm(self, args, ctx, risk):
        return replace(risk, ask_every=True)


class CommandRunTests(ExecutorCase):
    def open(self):
        self.kit['kit_guarded'] = Guarded()
        return super().open()

    def asking(self, *lines, **flags):
        return [call('kit_execute', shell_call(line, **flags)) for line in lines]

    def test_always_writes_a_prefix_rule_that_later_lines_match_word_by_word(self):
        task_id = self.run_script(self.asking_script(self.asking('npm test')), state=rec.AUTH_REQUIRED)
        item, = self.asked(task_id)
        facts = ours(item)
        self.assertEqual({key: facts.get(key) for key in ('command', 'contained', 'network', 'prefix', 'source')},
                         {'command': 'npm test', 'contained': False, 'network': False, 'prefix': ['npm', 'test'],
                          'source': 'kit'})
        self.assertEqual([option['optionId'] for option in facts['options']], list(PREFIXED))
        self.assertIn('npm test', item['message'])
        self.respond(task_id, 'allow_always')
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual([(rule['kind'], rule['effect'], rule['prefix'], rule['added_by'])
                          for rule in self.db.rules.rules()], [('command', 'allow', ['npm', 'test'], 'approval')])
        settled, _stored, _items = self.one(self.asking('npm test -- --watch', 'ls -la && npm test'))
        self.assertEqual([(one.ending, one.metadata.get('allowedBy')) for one in settled],
                         [('ok', 'rule'), ('ok', 'rule')])
        task_id = self.run_script([[self.calling(self.asking('npm testx', 'npm'))]], state=rec.AUTH_REQUIRED)
        self.assertEqual([ours(one)['command'] for one in self.asked(task_id)], ['npm testx', 'npm'])

    def test_never_writes_a_deny_rule_and_an_interpreter_is_offered_neither(self):
        task_id = self.run_script(self.asking_script(self.asking('npm publish', 'python3 -c "print(1)"')),
                                  state=rec.AUTH_REQUIRED)
        publish, python = self.asked(task_id)
        self.assertEqual([option['optionId'] for option in ours(python)['options']], list(UNPREFIXED))
        self.assertIsNone(ours(python).get('prefix'))
        self.respond(task_id, 'reject_always', 'reject_once')
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual([(rule['kind'], rule['effect'], rule['prefix']) for rule in self.db.rules.rules()],
                         [('command', 'deny', ['npm', 'publish'])])
        # The deny meets the command through its wrappers and by its program's name (`Call.command_denies`).
        settled, _stored, _items = self.one(self.asking('ls && npm publish --tag x', 'timeout 60 /usr/bin/npm publish',
                                                        contained=True))
        self.assertEqual([(one.ending, one.code) for one in settled], [('refused', 'deny')] * 2)
        self.assertEqual(self.kit['kit_execute'].calls, [])

    def test_a_contained_line_runs_unasked_and_a_blocked_one_is_refused_even_typed(self):
        settled, _stored, _items = self.one(self.asking('ls -la') + self.asking('rm -rf ~', contained=True))
        self.assertEqual([(one.ending, one.code or one.metadata.get('allowedBy')) for one in settled],
                         [('ok', 'unasked'), ('refused', 'blocked')])
        (contained,), _stored, _items = self.one(self.asking('make > log 2>&1', contained=True))
        self.assertEqual((contained.ending, contained.metadata.get('allowedBy')), ('ok', 'contained'))
        for arguments, expected in ((shell_call('npm publish'), ('ok', 'typed')),
                                    (shell_call('sudo make install', contained=True), ('refused', 'blocked'))):
            with self.subTest(command=arguments['command']):
                record = {'kind': 'tool', 'name': 'kit_execute', 'arguments': arguments}
                (typed,), _stored, _items = self.one([call('kit_execute', arguments)], record, 'cli')
                self.assertEqual((typed.ending, typed.code or typed.metadata.get('allowedBy')), expected)

    def test_a_tool_s_confirm_may_have_a_call_asked_every_time_unless_typed(self):
        guarded = [call('kit_guarded', shell_call('ls -la'))]  # on the unasked list, but not for this call
        task_id = self.run_script(self.asking_script(guarded), state=rec.AUTH_REQUIRED)
        item, = self.asked(task_id)
        facts = ours(item)
        self.assertEqual(([option['optionId'] for option in facts['options']], facts.get('askEvery'),
                          facts.get('confirmed')), ([ALLOW_ONCE, REJECT_ONCE], True, True))
        record = {'kind': 'tool', 'name': 'kit_guarded', 'arguments': shell_call('ls -la')}
        (typed,), _stored, _items = self.one([call('kit_guarded', shell_call('ls -la'))], record, 'cli')
        self.assertEqual((typed.ending, typed.metadata.get('allowedBy')), ('ok', 'typed'))

    def test_yes_never_covers_a_command(self):
        (settled,), _stored, _items = self.one(self.asking('npm publish'), {'kind': 'tool', 'name': 'echo',
                                                                            'yes': ['write']}, 'cli')
        self.assertEqual((settled.ending, settled.code), ('refused', 'nobody'))


if __name__ == '__main__':
    unittest.main()
