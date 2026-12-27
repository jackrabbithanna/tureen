"""A request its host refused as too long for the model's context, as a person is told of it (step 14, WP-324): in the
timeline, where the refused reply's end says so (`tooLong`, `chat_run.TOO_LONG`), and by a command whose run it ended.
What happened, the host's own words, the size of context Tureen went by and where that came from, and the way to give
the model its size. Pure: no widgets and no provider, so that a command may load it."""
import re
import shlex
from gettext import gettext as _
from typing import Any, NamedTuple, Optional

from .context import ASSUMED, HOST, PERSON, REQUEST
from .settings_registry import CONTEXT_LEAST, CONTEXT_MOST

# The most characters of a host's own words that are shown.
WORDS_MOST = 500

# A number of tokens as a host writes it, whole: 8192 or 8,192, no longer than `CONTEXT_MOST` is; never the start of a
# longer one, of one with decimals or of a word (8k).
_NUMBER = r'(\d{1,3}(?:,\d{3}){1,2}|\d{1,9})(?![.,]?\d|\w)'
# The wordings of `providers.transport`'s table (`too-long-wordings` on documentation/model-updates.md) that carry the
# context's limit as a number, each with the limit alone in its group: never the request's own length beside it.
_LIMITS = tuple(re.compile(pattern) for pattern in (
    r'maximum context length is ' + _NUMBER,                               # OpenAI's chat completions, vLLM, OpenRouter
    r'available context size \(' + _NUMBER,                                # llama.cpp's server
    r'prompt is too long: \d[\d,]* tokens > ' + _NUMBER,                   # Anthropic's
    r'exceeds? (?:the )?context limit: \d[\d,]* \+ \d[\d,]* > ' + _NUMBER,  # Anthropic's, the reply counted in
    r'exceeds the maximum number of tokens allowed \(' + _NUMBER,          # Gemini's
    r'too large for model with ' + _NUMBER + ' maximum context length',    # Mistral's
    r'context length of only ' + _NUMBER,                                  # LM Studio's
))


def named_limit(words: Any) -> Optional[int]:
    """The model's context as the host's `words` for a refusal name it, in tokens; None where they name none plainly,
    name two, or one that is no size a person may give a model. Beside `providers.too_long`, whose wordings it reads."""
    if not isinstance(words, str):
        return None
    text = words.lower()
    found = {int(number.replace(',', '')) for pattern in _LIMITS for number in pattern.findall(text)}
    limit = found.pop() if len(found) == 1 else None
    return limit if limit is not None and CONTEXT_LEAST <= limit <= CONTEXT_MOST else None


class Refusal(NamedTuple):
    """A refused request: the host's `words`; the context Tureen went by (`limit`, None where not known) and where it
    came from (`source`, as `agent.context.Window` has it, None for a reply of before it was kept); the size the words
    name, where it is worth offering (`offered`); and the host and the model that were asked, where they are known."""
    words: str
    limit: Optional[int]
    source: Optional[str]
    offered: Optional[int]
    host_id: Optional[str] = None
    model: Optional[str] = None


def _asked(target: Any) -> tuple:
    """The host's id and the model a target names, each None where it names none."""
    asked = target if isinstance(target, dict) else {}
    host_id, model = (value if isinstance(value, str) and value else None
                      for value in (asked.get('hostId'), asked.get('model')))
    return host_id, model


def refusal(ours: Any, target: Any = None) -> Optional[Refusal]:
    """The refusal a reply's end keeps, from Tureen's metadata of it (`ours`): an agent's holds the context it was
    measured by (`context`), a chat's its estimate's (`contextEstimate`). What the reply was asked of is what the end
    says (`refusedBy`, `chat_run.REFUSED_BY`), else, for one written before it did, `target` (`{hostId, model}`). None
    for a reply that did not fail as too long."""
    if not isinstance(ours, dict) or ours.get('tooLong') is not True:
        return None
    measured, estimate = ours.get('context'), ours.get('contextEstimate')
    if isinstance(measured, dict):
        limit, source = measured.get('limit'), measured.get('source')
    elif isinstance(estimate, dict):
        limit, source = estimate.get('explicit_context'), estimate.get('context_source')
    else:
        limit = source = None
    limit = limit if type(limit) is int and limit > 0 else None
    error = ours.get('error')
    words = error if isinstance(error, str) else ''
    offered = named_limit(words)
    if offered == limit and source == PERSON:
        offered = None  # the person gave it already
    host_id, model = _asked(ours.get('refusedBy'))
    if host_id is None or model is None:
        host_id, model = _asked(target)
    return Refusal(words, limit, source if isinstance(source, str) else None, offered, host_id, model)


def happened_words() -> str:
    return _('The server refused this request as too long for the model’s context.')


def cut_words(words: str) -> str:
    """The host's own words, no longer than `WORDS_MOST`."""
    return words if len(words) <= WORDS_MOST else words[:WORDS_MOST] + '…'


def size_words(refused: Refusal) -> str:
    """The context Tureen went by and where it came from."""
    if refused.limit is None:
        return _('Tureen does not know this model’s context.')
    words = {HOST: _('Tureen went by a context of {0} tokens, which the host reports.'),
             PERSON: _('Tureen went by a context of {0} tokens, which you gave this model.'),
             REQUEST: _('Tureen went by a context of {0} tokens, which this request’s options name.'),
             ASSUMED: _('Tureen went by a context of {0} tokens, which is assumed: the host does not say.')}
    return words.get(refused.source or '', _('Tureen went by a context of {0} tokens.')).format(refused.limit)


def command_words(refused: Refusal, host: str) -> str:
    """The command that gives the model its size, as a shell takes it: `host` is the host's name, or its id; the size
    is the one the host named, else the letter N."""
    command = (f'tureen settings model --host {shlex.quote(host)} --model {shlex.quote(refused.model or "")} '
               f'--context-size {refused.offered or "N"}')
    return _('Set the model’s context size with: {0}').format(command)
