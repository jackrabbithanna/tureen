"""What is left on the account of a gateway's host: the record its type gives (`Provider.account`), and that record, as
`hosts/account` answers it, in the lines the host editor and `tureen hosts account` say.

A figure is a number of US dollars, or None where the host did not give one that can be read: it is then said to be
unknown, never to be nothing. What the key has spent and what is left of the key's own limit are one part; what is left
on the account is the other, and neither is called by the other's name."""
import math
from dataclasses import dataclass
from decimal import Decimal
from gettext import gettext as _
from typing import Any, Optional


@dataclass(frozen=True)
class KeyFigures:
    """What one key has spent, in all and in the UTC day, week and month, and its limit. `limited` is whether it has a
    limit, None where the host did not say so readably; `limit_reset` how often the limit begins again, in the host's
    word, None where it does not or did not say."""
    spent: Optional[float] = None
    spent_today: Optional[float] = None
    spent_week: Optional[float] = None
    spent_month: Optional[float] = None
    limited: Optional[bool] = None
    limit: Optional[float] = None
    limit_left: Optional[float] = None
    limit_reset: Optional[str] = None


@dataclass(frozen=True)
class AccountFigures:
    """The account's credit: bought, spent and left. `readable` is False where the host refuses it to this key."""
    readable: bool = True
    bought: Optional[float] = None
    spent: Optional[float] = None
    left: Optional[float] = None


@dataclass(frozen=True)
class HostAccount:
    """What a host said of its account; `key` is None for a type that says nothing of the key alone."""
    account: AccountFigures
    key: Optional[KeyFigures] = None

    def record(self) -> dict:
        """As `hosts/account` gives it."""
        key, account = self.key, self.account
        return {'key': None if key is None else {
                    'spent': key.spent, 'spentToday': key.spent_today, 'spentWeek': key.spent_week,
                    'spentMonth': key.spent_month, 'limited': key.limited, 'limit': key.limit,
                    'limitLeft': key.limit_left, 'limitReset': key.limit_reset},
                'account': {'readable': account.readable, 'bought': account.bought, 'spent': account.spent,
                            'left': account.left}}


def dollars(value: Any) -> Optional[float]:
    """A number of a host's answer as US dollars; None for anything else, a number no float holds among it."""
    if type(value) not in (int, float):
        return None
    try:
        amount = float(value)
    except OverflowError:
        return None
    return amount if math.isfinite(amount) else None


def less(bought: Optional[float], spent: Optional[float]) -> Optional[float]:
    """What is left of `bought` once `spent` is taken from it; None where either is not known."""
    if bought is None or spent is None:
        return None
    return float(Decimal(str(bought)) - Decimal(str(spent)))


def dollar_words(value: Optional[float]) -> str:
    """A figure in words, as a run's cost is said (`run_words.cost_words`), but never rounded above a cent."""
    from .model_summary import amount
    if value is None:
        return _('Unknown')
    figure = Decimal(str(value))
    size = abs(figure)
    # Translators: what a run cost, in US dollars.
    said = _('${0}').format(amount(size, digits=max(4, size.adjusted() + 3)))
    return f'-{said}' if figure < 0 else said


def _reset_words(word: str) -> str:
    return {'daily': _('Every day (UTC)'), 'weekly': _('Every week (UTC)'), 'monthly': _('Every month (UTC)')}.get(word, word)


def _key_lines(key: dict) -> list:
    lines = [(_('This key has spent in all'), dollar_words(key['spent'])),
             (_('This key has spent today (UTC)'), dollar_words(key['spentToday'])),
             (_('This key has spent this week (UTC)'), dollar_words(key['spentWeek'])),
             (_('This key has spent this month (UTC)'), dollar_words(key['spentMonth']))]
    if key['limited'] is False:
        return [*lines, (_('This key’s limit'), _('No limit'))]
    lines += [(_('This key’s limit'), dollar_words(key['limit'])),
              (_('Left of this key’s limit'), dollar_words(key['limitLeft']))]
    if key['limitReset']:
        lines.append((_('This key’s limit begins again'), _reset_words(key['limitReset'])))
    return lines


def _account_lines(account: dict) -> list:
    title = _('Account balance')
    if not account['readable']:
        return [(title, _('This key may not read the account’s balance.'))]
    left = dollar_words(account['left'])
    if account['bought'] is not None:
        # Translators: what is left on an account, and what was bought: "$24.60 of $25 bought".
        return [(title, _('{0} of {1} bought').format(left, dollar_words(account['bought'])))]
    return [(title, left), (_('The account has spent'), dollar_words(account['spent']))]


def account_lines(found: dict) -> list:
    """The result of `hosts/account` as parts, each a list of lines (title, value): the key's, where the host says
    anything of the key, and the account's."""
    key = found.get('key')
    return [*([_key_lines(key)] if key else []), _account_lines(found['account'])]
