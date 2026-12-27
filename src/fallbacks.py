"""The models a gateway may ask in a model's place (step 16, WP-353), where the host's type takes any
(`Capabilities.fallback_models`, the most it takes): `KEY` of the settings store's `model_settings`, the names of other
chat models of the same host, in order, set on the model's own page. Pure.

They are a fact of the host and the model: `chat_run.with_sizes` reads them for every request made of the model, whoever
makes it, and puts them into its wire (`WireOptions.fallbacks`), each a `Fallback`. The gateway decides for each request
which of them answers, beginning again with the model itself; nothing here remembers who answered the last. A request with
tools is sent without those that take none (`WireOptions.sent_fallbacks`), and none is sent a name the host's list no longer holds, where the list is known. The context
a request is measured against is the smallest of the model's and theirs (`agent.context.window`); a reply another gave
says so (`answered_by`) and is priced by that model's prices (`chat_run.reply_cost`)."""
from dataclasses import dataclass, field
from gettext import gettext as _
from typing import Any, Iterable, Optional

from .agent import context as contexts
from .model_summary import MILLION, amount, is_free, prices, token_count
from .providers.base import supports
from .settings_descriptors import InvalidValue

KEY = 'fallback_models'


@dataclass(frozen=True)
class Fallback:
    """One of a model's fallbacks as a request knows it: its name, its details (None where not known), whether it may call
    tools, as far as they say, and its own context (`agent.context.Window`), its limit None where not
    known."""
    model: str
    details: Optional[dict] = None
    calls_tools: bool = True
    window: Any = field(default_factory=lambda: contexts.Window(None))


def of(name: str, details: Any, capabilities: Any, given: Optional[int] = None) -> Fallback:
    """The fallback `name` of `details`, by what the host's type can send it (`capabilities`, as `model_capabilities`
    gives them) and the context size a person gave it (`given`)."""
    details = details if isinstance(details, dict) else None
    own = contexts.window(details, None, False, given=given) if details is not None or given else contexts.Window(None)
    return Fallback(name, details, bool(capabilities.tools) and supports(details, 'tools') is not False, own)


def kept(settings: Any, host_id: Any, model: str) -> list:
    """The names of the fallbacks of `model` on the host `host_id`, in order, from the settings store."""
    found = settings.model_setting(host_id, model, KEY) if host_id else None
    names = [name for name in found if isinstance(name, str) and name and name != model] if isinstance(found, list) else []
    return list(dict.fromkeys(names))


def check(names: list, model: str, most: int, type_label: str) -> None:
    """Refuse `names`, in words, as the fallbacks of `model` on a host of a type that takes `most`: any where it takes
    none, more than that, the model itself, or one twice. Whether each is a model of the host is `check_listed`'s."""
    if not names:
        return
    if not most:
        raise InvalidValue(_('A host of the type {type} takes no fallback models.').format(type=_(type_label)))
    if len(names) > most:
        raise InvalidValue(_('A model may have at most {0} fallback models.').format(most))
    if model in names:
        raise InvalidValue(_('{0} cannot be its own fallback.').format(model))
    twice = next((name for name in names if names.count(name) > 1), None)
    if twice is not None:
        raise InvalidValue(_('{0} is among the fallback models twice.').format(twice))


def check_listed(names: Iterable[str], listed: Iterable[str]) -> None:
    """Refuse, in words, the first of `names` that is not among the chat models the host lists (`listed`)."""
    listed = set(listed)
    for name in names:
        if name not in listed:
            raise InvalidValue(_('{0} is not a chat model of this host.').format(name))


def _priced(costs: dict) -> bool:
    return 'prompt' in costs and 'completion' in costs


def warnings(details: Any, own: Any, others: Iterable[Fallback], listed: Optional[Iterable[str]] = None) -> list:
    """What the page of a model of `details`, with the context `own` (`agent.context.Window`), warns of in its fallbacks, a
    line each and each only where it holds by what is known: one the host no longer lists (`listed`, None where the list
    is not known); a paid one after a free model; one that costs more than the model; one that takes no tools; and one
    with a smaller context."""
    lines, costs = [], prices(details)
    free = is_free(costs)
    for each in others:
        if listed is not None and each.model not in listed:
            lines.append(_('{0} is no longer listed by the host: requests are sent without it.').format(each.model))
            continue
        theirs = prices(each.details)
        paid = _priced(theirs) and not is_free(theirs)
        if paid and free:
            lines.append(_('{0} is paid, and comes after a free model: a request may then cost.').format(each.model))
        if paid and _priced(costs) and not is_free(costs) and (theirs['prompt'] > costs['prompt']
                                                               or theirs['completion'] > costs['completion']):
            lines.append(_('{0} costs more than this model: ${1} / ${2} per 1M tokens.').format(
                each.model, amount(theirs['prompt'], MILLION), amount(theirs['completion'], MILLION)))
        if not each.calls_tools:
            lines.append(_('{0} takes no tools: a request with tools, as an agent’s are, is sent without it.').format(
                each.model))
        if each.window.limit and own.limit and each.window.limit < own.limit:
            lines.append(_('{0} has a smaller context than this model: {1} tokens.').format(
                each.model, token_count(each.window.limit)))
        free = free or is_free(theirs)
    return lines


__all__ = ['Fallback', 'KEY', 'check', 'check_listed', 'kept', 'of', 'warnings']
