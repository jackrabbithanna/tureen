"""The model a person sees in Quick Ask, resolved the same way at the window and the daemon."""
from gettext import gettext as _

from .providers import public_url
from .settings_registry import DEFAULT_MODEL, QUICK_ASK_MODEL


def changed():
    return _('The host, account or model changed. Check the selection and send again.')


def choice(values, hosts):
    quick = values.get(QUICK_ASK_MODEL)
    if quick:
        return next((h for h in hosts if h['id'] == quick['hostId']), None), quick['model']
    return next((h for h in hosts if h['default']), hosts[0] if hosts else None), values.get(DEFAULT_MODEL.key)


def read(engine):
    values = engine.get_settings({'keys': [QUICK_ASK_MODEL, DEFAULT_MODEL.key]})['values']
    return {key: found['value'] for key, found in values.items()}


def same_host(host, record):
    target = record['target']
    return (host['id'] == target['hostId'] and (host['provider'] or 'ollama') == record['quickProvider']
            and host['name'] == target.get('hostName') and public_url(host['hostname']) == target.get('hostUrl'))


def matches(engine, record):
    """Recheck the window's choice before accepting a question or acting on a plan decision."""
    host, model = choice(read(engine), engine.host_store.get_all_hosts())
    return (host and model == record['target']['model'] and same_host(host, record)
            and (host['provider'] != 'chatgpt' or
                 engine.context.chatgpt.generation(host['id']) == record.get('quickGeneration')))
