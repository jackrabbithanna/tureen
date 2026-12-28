"""`tureen hosts`: Tureen's hosts, which are added and changed in the window only. `hosts list` makes one Read call,
`hosts/list`, and prints each host as a row: its name and short name (what `--host` takes), its type, whether it is
the default, is paid and has a key, and its address (with no user or password). `hosts test [NAME]` asks one host,
or each host, whether it answers (`hosts/test`, a Read call: the daemon reaches the host, as the window's test does,
and nothing is asked about), and prints what each said; its status is 0 when every host tested answered, 1 when one
did not, and 2 for a name that is no host's. `hosts account NAME` asks a gateway's host what its key and its account
have spent and what is left (`hosts/account`, a Read call), and prints the lines the host editor shows; its status is 2
for a host whose type cannot say it, and 1 where the host did not answer.

With `--json`, the call's result as one JSON object, as the protocol gives it: `hosts/list`'s, `hosts/account`'s, and for
`hosts test` `{"results": [...]}`, each `hosts/test`'s result with the host's `id` and `name` beside it.

A keyring that is locked, or that could not be reached, is said on standard error after the hosts, and that hosts
with no key still work (decision 6 of step 3): `hosts/list`'s `keyring` field, which says what the keyring was the
last time the daemon asked it. A host is named as the tools find one: by its id, else by its name (case aside) when
one host has it, else by its short name; `hosts/test` and `hosts/account` take only an id."""
from gettext import gettext as _
from typing import Optional

from . import statuses

LOCKED, ABSENT = 'locked', 'absent'


def add(commands):
    hosts = commands.add_parser('hosts', help=_('List and test the hosts'),
                                description=_('Tureen’s hosts. They are added and changed in Tureen’s window.'))
    actions = hosts.add_subparsers(title=_('Commands'), metavar=_('COMMAND'))
    hosts.set_defaults(run=None, parser=hosts)
    listing = actions.add_parser('list', help=_('List the hosts'),
                                 description=_('List Tureen’s hosts: the name and the short name that --host takes, '
                                               'the type, whether each is the default, is paid and has a key, and '
                                               'the address.'))
    listing.add_argument('--json', action='store_true', help=_('Print the call’s result as JSON'))
    listing.set_defaults(run=list_hosts)
    test = actions.add_parser('test', help=_('Test whether the hosts answer'),
                              description=_('Ask a host whether it answers, or each host when none is named. The '
                                            'status is 0 when every host tested answered, and 1 when one did not.'))
    test.add_argument('name', nargs='?', metavar=_('NAME'), help=_('The host’s name, short name or id'))
    test.add_argument('--json', action='store_true', help=_('Print the call’s result as JSON'))
    test.set_defaults(run=test_hosts)
    account = actions.add_parser('account', help=_('Show what is left on a host’s account'),
                                 description=_('Ask an OpenRouter or a Vercel AI Gateway host what its key or its '
                                               'account has spent and what is left, in US dollars. A key’s limit is '
                                               'not the account’s balance.'))
    account.add_argument('name', metavar=_('NAME'), help=_('The host’s name, short name or id'))
    account.add_argument('--json', action='store_true', help=_('Print the call’s result as JSON'))
    account.set_defaults(run=show_account)


def keyring_words(state) -> Optional[str]:
    """What a person is told of the keyring's state, or None when it answered."""
    if state == LOCKED:
        return _('The keyring is locked, so the keys saved in it cannot be read. Hosts that need no key still work.')
    if state == ABSENT:
        return _('No keyring could be reached, so the keys saved in it cannot be read. Hosts that need no key still '
                 'work.')
    return None


def _say_keyring(service, listed: dict):
    words = keyring_words(listed.get('keyring'))
    if words:
        service.output.say(words)


def list_hosts(arguments, service) -> int:
    listed = service.call(lambda engine: engine.list_hosts())
    if arguments.json:
        for host in listed.get('hosts', []):
            host.pop('sessionGeneration', None)
        service.output.json(listed)
    else:
        labels = {kind.get('provider'): kind.get('label') for kind in listed.get('types') or []}
        rows = [[host.get('name'), host.get('shortName') or '', _type(labels, host.get('provider')),
                 _('Yes') if host.get('isDefault') else _('No'), _('Yes') if host.get('paid') else _('No'),
                 _key(host), host.get('url')] for host in listed.get('hosts') or []]
        if rows:
            # The address last: the one column that is wrapped to the terminal's width.
            service.output.table([_('Name'), _('Short name'), _('Type'), _('Default'), _('Paid'), _('Key'),
                                  _('Address')], rows)
        else:
            service.output.say(_('No host is set up. Add one in Tureen’s window.'))
    _say_keyring(service, listed)
    return statuses.OK


def _type(labels: dict, provider) -> str:
    label = labels.get(provider)
    return _(label) if isinstance(label, str) and label else str(provider or '')


def _key(host: dict) -> str:
    if not host.get('hasKey'):
        return _('No')
    return _('For this session') if host.get('keyForSessionOnly') else _('Yes')


def find(hosts: list, named: str) -> tuple:
    """(the host `named`, None), or (None, why there is none, in words): by its id, else its name (case aside) when
    one host has it, else its short name; the tools' order."""
    for host in hosts:
        if host.get('id') == named:
            return host, None
    wanted = named.strip().casefold()
    found = [host for host in hosts if str(host.get('name') or '').strip().casefold() == wanted]
    if len(found) == 1:
        return found[0], None
    if found:
        return None, _('More than one host is named “{0}”. Name one by its short name or its id: {1}').format(
            named, ', '.join(str(host.get('shortName') or host.get('id')) for host in found))
    for host in hosts:
        if host.get('shortName') == named.strip():
            return host, None
    return None, _('There is no host “{0}”. Run tureen hosts list for the hosts there are.').format(named)


def test_hosts(arguments, service) -> int:
    hosts = service.call(lambda engine: engine.list_hosts()).get('hosts') or []
    empty = not hosts
    if arguments.name is not None:
        host, wrong = find(hosts, arguments.name)
        if host is None:
            service.output.say(wrong)
            return statuses.USAGE
        hosts = [host]
    else:
        hosts = [host for host in hosts if host['provider'] != 'chatgpt']
    results = []
    for host in hosts:
        if host['provider'] == 'chatgpt':
            from . import chatgpt
            from .service import Failed
            try:
                answered = chatgpt.discover(service, host, 'test')
            except Failed as failure:
                answered = {'ok': False, 'code': 'limit' if failure.status == statuses.LIMIT else 'refused'}
            if not answered.get('ok'):
                if answered.get('error'):
                    service.output.say(answered['error'])
                recovery = (answered.get('providerError') or {}).get('recovery')
                code = answered.get('code') or ('limit' if recovery == 'usage' else 'error')
                answered = {'ok': False, 'code': code}
        else:
            answered = service.call(lambda engine, host=host: engine.test_host({'id': host['id']}))
        results.append({'id': host.get('id'), 'name': host.get('name'), **answered})
    if arguments.json:
        service.output.json({'results': results})
    elif results:
        service.output.table([_('Host'), _('Answered'), _('What it said')],
                             [[result['name'], _('Yes') if result.get('ok') else _('No'),
                               result.get('message') if result.get('ok') else result.get('error')]
                              for result in results])
    if empty:
        service.output.say(_('No host is set up. Add one in Tureen’s window.'))
    # The keyring as the tests left it: a key they looked up may have found it locked.
    _say_keyring(service, service.call(lambda engine: engine.list_hosts()))
    return statuses.OK if all(result.get('ok') for result in results) else statuses.FAILED


def show_account(arguments, service) -> int:
    listed = service.call(lambda engine: engine.list_hosts())
    host, wrong = find(listed.get('hosts') or [], arguments.name)
    if host is None:
        service.output.say(wrong)
        return statuses.USAGE
    kinds = {kind.get('provider'): kind for kind in listed.get('types') or []}
    if not ((kinds.get(host.get('provider')) or {}).get('capabilities') or {}).get('account'):
        labels = {provider: kind.get('label') for provider, kind in kinds.items()}
        service.output.say(_('A host of the type {type} does not say what is left on its account.').format(
            type=_type(labels, host.get('provider'))))
        return statuses.USAGE
    found = service.call(lambda engine: engine.host_account({'id': host['id']}))
    if arguments.json:
        service.output.json(found)
    else:
        from ..host_account import account_lines  # what no other command of this group needs
        service.output.table([_('Account'), _('What it said')], [line for part in account_lines(found) for line in part])
    return statuses.OK
