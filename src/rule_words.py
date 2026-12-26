"""A remembered answer to approvals (`rules/list`'s rule) in the words a person reads, for Preferences' list and for
`tureen rules list`, and a call's class of risk as a question about it says it, for the terminal's and the window's
approval, with what allowing a file change in an Ask Before Writing folder covers, and what says a command names a file of
a skill whose scripts may run; no widgets."""
import shlex
from gettext import gettext as _, ngettext
from typing import Callable, Optional

_CLASSES = {'read': lambda: _('reads, and changes nothing'), 'write': lambda: _('changes files or data'),
            'network': lambda: _('reaches the network'), 'paid': lambda: _('uses a paid host, which may cost money'),
            'execute': lambda: _('runs a program')}


def risk_words(risk) -> Optional[str]:
    """What a class of risk (`tools.RISKS`) means, in words; None for a class these do not know."""
    words = _CLASSES.get(risk)
    return words() if words is not None else None


# What a rule about reading what an outside server offers names as its tool (`tools.types.RESOURCE_RULE`, written out so
# that this module loads nothing of the tools; a test holds the two together).
RESOURCE_RULE = 'tureen:read_resource'
# The two allowing options of a question about a file change in an Ask Before Writing folder (`tools.policy`'s
# `ALLOW_ONCE` and `ALLOW_RUN`, written out so that this module loads nothing of the policy).
_ALLOWING_HERE = ('allow_once', 'allow_run')


def covers_folder(facts: dict, risk, options) -> bool:
    """Whether an approval asks about a file change at the step where its folder's trust level, Ask Before Writing,
    asks (`policy.check`, `FOLDER_ASK`), read from the facts the executor keeps (`executor._work`): a `write` with a
    path inside the run's folders at `ask`, no command, not asked every time, not reaching the network, and offered
    both "once" and "for this run" (`options`, the interrupt's, each `{optionId}` or an id). An allowing answer to
    it covers the run's later writes in that folder of the same source and scope, whatever the tool (`policy._once`,
    `_scope`): the file tools and the git tool share their source, so a commit is among them; a write that also
    reaches the network, such as a pull, is a scope of its own."""
    offered = {option.get('optionId') if isinstance(option, dict) else option for option in options or ()}
    return (risk == 'write' and facts.get('trust') == 'ask' and facts.get('outside') is False
            and isinstance(facts.get('folder'), str) and facts.get('command') is None
            and not facts.get('askEvery') and not facts.get('alwaysAsk') and not facts.get('reaches')
            and all(option in offered for option in _ALLOWING_HERE))


def covers_folder_words() -> str:
    """What allowing such a change covers (`covers_folder`), as the window's card and the terminal say it."""
    return _('Allowing this change, once or for this run, also lets this run’s later changes of files in this folder '
             'go through without asking, a commit among them, but not one that also reaches the network, such as a '
             'pull.')


def rule_words(rule: dict, tool_title: Callable, host_name: Callable, shown: Callable = str,
               server_name: Optional[Callable] = None) -> str:
    """What a rule says: `tool_title(name)` gives a tool's title, and `host_name(id)` a host's name; an outside
    server's tool (`mcp_tool`) is said by its own name there, and its server by `server_name(id)` where that gives a
    name. `shown` makes each part that came from outside fit where it is shown (`timeline.plain` in a label)."""
    allow = rule['effect'] == 'allow'
    kind = rule['kind']
    tool = shown(tool_title(rule['tool'])) if rule.get('tool') else ''
    if kind == 'site':
        words = _('Always allow {tool} to reach {site}') if allow else _('Never allow {tool} to reach {site}')
        return words.format(tool=tool, site=shown(rule['site']))
    if kind == 'tool' and rule.get('model'):
        words = (_('Always allow {tool} to use {model} on {host}') if allow
                 else _('Never allow {tool} to use {model} on {host}'))
        return words.format(tool=tool, model=shown(rule['model']), host=shown(host_name(rule['hostId'])))
    if kind == 'mcp_tool':
        # The tool by its own name on its server, as the rule keeps it: never looked up among Tureen's tools' titles.
        server = server_name(rule['serverId']) if server_name is not None and rule.get('serverId') else None
        tool = _('Read Resource') if rule['tool'] == RESOURCE_RULE else shown(rule['tool'])
        if server:
            words = (_('Always allow {tool} of the server {server}') if allow
                     else _('Never allow {tool} of the server {server}'))
            return words.format(tool=tool, server=shown(server))
        words = (_('Always allow {tool} of an outside server') if allow
                 else _('Never allow {tool} of an outside server'))
        return words.format(tool=tool)
    if kind == 'command':
        words = (_('Always allow commands starting with {prefix}') if allow
                 else _('Never allow commands starting with {prefix}'))
        # The words as a shell reads them, so that a word holding a space shows as one.
        return words.format(prefix=shown(shlex.join(rule['prefix'])))
    return (_('Always allow {tool}') if allow else _('Never allow {tool}')).format(tool=tool)


def skill_file_words(facts: dict, shown: Callable[[str], str]) -> list:
    """What a command's question and its step say of a file of a loaded skill it names (step 13, WP-301,
    `tools.types.Script`), from the call's `facts`: whose it is, and whether it is a script; then how many more such files
    the command names, where it does. Nothing for a command that names none. `shown` gives a name as each shows one."""
    if not isinstance(facts.get('skill'), str):
        return []
    whose = _('Runs a script of the skill {0}') if facts.get('isScript') else _('Names a file of the skill {0}')
    more = facts.get('moreFiles')
    said = [ngettext('and {0} more file of skills', 'and {0} more files of skills', more).format(more)] if (
        isinstance(more, int) and more > 0) else []
    return [whose.format(shown(facts['skill'])), *said]
