"""A remembered answer to approvals (`rules/list`'s rule) in the words a person reads, for Preferences' list and for
`tureen rules list`, and a call's class of risk as a question about it says it, for the terminal's and the window's
approval; no widgets."""
import shlex
from gettext import gettext as _
from typing import Callable, Optional

_CLASSES = {'read': lambda: _('reads, and changes nothing'), 'write': lambda: _('changes files or data'),
            'network': lambda: _('reaches the network'), 'paid': lambda: _('uses a paid host, which may cost money'),
            'execute': lambda: _('runs a program')}


def risk_words(risk) -> Optional[str]:
    """What a class of risk (`tools.RISKS`) means, in words; None for a class these do not know."""
    words = _CLASSES.get(risk)
    return words() if words is not None else None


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
        if server:
            words = (_('Always allow {tool} of the server {server}') if allow
                     else _('Never allow {tool} of the server {server}'))
            return words.format(tool=shown(rule['tool']), server=shown(server))
        words = (_('Always allow {tool} of an outside server') if allow
                 else _('Never allow {tool} of an outside server'))
        return words.format(tool=shown(rule['tool']))
    if kind == 'command':
        words = (_('Always allow commands starting with {prefix}') if allow
                 else _('Never allow commands starting with {prefix}'))
        # The words as a shell reads them, so that a word holding a space shows as one.
        return words.format(prefix=shown(shlex.join(rule['prefix'])))
    return (_('Always allow {tool}') if allow else _('Never allow {tool}')).format(tool=tool)
