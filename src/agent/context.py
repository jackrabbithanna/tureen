"""How full a model's context is before a request is sent, without a tokeniser: an estimate from characters, made
truer by what the host said of the request before. Pure.

The estimate is `context.estimate_tokens` (UTF-8 bytes ÷ 4, rounded up) over the request as a host is sent it: each
message as JSON, its images left out and counted at `IMAGE_TOKENS` each, its PDFs left out and counted by their pages
at the figure the host's type gives (`Capabilities.page_tokens`), a few tokens more for each message's frame
(`FRAME_TOKENS`), and the tool definitions as JSON. It runs low for dense text and many languages, so where the
run's previous request was counted by its host (its reply's `prompt_eval_count`), the count stands for the part sent
then and the estimate for what was added since; the higher of that and the estimate is taken, since a host that
reuses a cached prefix may count only what it read anew.

The context a model has is the one it is loaded with (`window`). A `num_ctx` the request itself is sent with rules.
A host that sets the context per request (`Capabilities.context_size`: Ollama) loads a model with its own default,
whatever the most the model takes (its details' `context_length`, from the model's information), and cuts what does
not fit without a word; so there the context is the size the host says the model is loaded with (`/api/ps`'s
`context_length`), else the `num_ctx` its parameters name (a Modelfile's), never more than the most; and where
neither is known it is not known: nothing is refused or warned of, and the figures say the most, not that it fits.
Elsewhere it is what the details say: as loaded where the host says (LM Studio's loaded instance), else the most the
model takes (`context_length`, `max_context_length`); where they say nothing, the size assumed.

The size assumed (step 14, WP-324) is `agent.assumed_context`, read from a run's settings in one place
(`assumed_context`). It is never used on a host that sets the context per request, which cuts a long request without a
word: there an unknown context stays unknown, and the fixed figures for one (`UNKNOWN_RESULT`, `FLAT_OUTPUT`) are for that
case alone. It is never sent to a host, and being a guess it fails no run and keeps no request back by itself
(`agent.loop`): a server that refuses the request decides. `Window.source` says where a limit comes from: `REQUEST`,
`PERSON`, `HOST` or `ASSUMED`; a size held to the most the model takes is the host's.

A person may give a model on a host a size of context (step 14, WP-323): `KEY` of the settings store's `model_settings`,
a whole number from `CONTEXT_LEAST` to `CONTEXT_MOST`, read in one place (`given_context`). On a host that sets the
context per request it is put into every request to the model as its `num_ctx` (`with_context`), unless the request names
its own, and never past the most the model takes: Ollama loads a model again for a request that names another size, so
every request to it names the same. Elsewhere it only tells Tureen: the context is the lesser of it and what the details
say, or it alone where they say nothing.

Where the host's type counts a request before it is sent (`Capabilities.exact_count`, step 16, WP-349), the loop has it
counted on a run's first request with a picture or a PDF and wherever it reaches the share it is warned of from; the count
is then what the request holds (`Fullness.counted_by`), and may be less than the estimate, which nothing else here is.

Where the host may ask another model in this one's place (its fallbacks, step 16, WP-353, `fallbacks`), the context and
the most it writes are the smallest of the model's and of those the request is sent with.

A request whose estimate and the reply's cap pass it is not sent, unless it is only assumed; one that reaches the
share `agent.near_full_share` of it (`near_share`) is warned of, once each time it crosses.

The reply's cap (`output_cap`) is worked out from `agent.max_output_tokens` for each model: a number is the person's,
brought down to the most the model writes in a reply (its details' `max_completion_tokens`); 0 sends none; empty is
automatic, the least of that most, a share of the context it is loaded with (`agent.auto_output_share`) and a ceiling
(`agent.auto_output_most`; `auto_output` reads both), with `FLAT_OUTPUT`, or the ceiling where it is lower, where
neither of the first two is known. A host or model that takes no cap is sent none.

What a model reads of one tool's result (`result_tokens`, step 12, WP-278) follows the context it is loaded with too:
the least of a share of it (`agent.result_share`, `AUTO_SHARE` percent where empty) and a ceiling
(`agent.max_result_tokens`, `AUTO_RESULT` where empty); `UNKNOWN_RESULT` where the context is not known, or the
ceiling where it is lower; never less than `RESULT_FLOOR`. Bytes are four to a token, as the estimate counts them
(`RESULT_BYTES_PER_TOKEN`): the executor hands the figure to each call as bytes (`ToolContext.result_bytes`)."""
import json
import math
import re
from dataclasses import dataclass, replace
from gettext import gettext as _
from typing import Any, Iterable, Optional

from ..context import ASSUMED, HOST, PERSON, REQUEST, estimate_tokens
from ..settings_descriptors import Descriptor, InvalidValue
from ..settings_registry import (ASSUMED_CONTEXT, AUTO_OUTPUT_MOST, AUTO_OUTPUT_SHARE, CONTEXT_LEAST, CONTEXT_MOST,
                                 DEFAULT_ASSUMED_CONTEXT, DEFAULT_AUTO_OUTPUT_MOST, DEFAULT_AUTO_OUTPUT_SHARE,
                                 DEFAULT_NEAR_FULL, NEAR_FULL, figure)

# What one image is counted as: hosts do not say before, and models differ widely.
# model-updates: image-tokens
IMAGE_TOKENS = 1024
# What each message's frame (its role and the template's markers) is counted as.
FRAME_TOKENS = 8
# The automatic output cap where neither the model's most for a reply nor its context is known.
# model-updates: output-cap
FLAT_OUTPUT = 8192
# What a model reads of one result (`result_tokens`): the share of its context and the ceiling where their settings are
# empty, what it reads where its context is not known (16 KiB), the least it ever reads (1 KiB), and the bytes a token
# is counted as.
# model-updates: result-limit
AUTO_SHARE = 12.5
AUTO_RESULT = 32768
UNKNOWN_RESULT = 4096
RESULT_FLOOR = 256
RESULT_BYTES_PER_TOKEN = 4
# The per-model setting (`settings_store.model_setting`) that holds the context size a person gives, in tokens, from
# `CONTEXT_LEAST` to `CONTEXT_MOST`.
KEY = 'context_size'


@dataclass(frozen=True)
class Fullness:
    """A request against its model's context: `used`, the tokens it is reckoned to hold; `limit`, the model's
    context, None where not known; `output`, the tokens kept for the reply (the output cap sent, else 0);
    `estimate`, the plain estimate before what the host said of the request before was taken into account."""
    used: int
    limit: Optional[int]
    output: int = 0
    estimate: int = 0
    # The most the model takes, where its details say: kept in the figures, never itself a limit where the context
    # loaded is not known.
    most: Optional[int] = None
    # Where the limit comes from (`Window.source`).
    source: Optional[str] = None
    # The percent of the context from which it is warned of (`near_share`); not among the figures.
    share: int = DEFAULT_NEAR_FULL
    # The tokens the host counted in this very request before it was sent (`counted_by`), which `used` then is; None where
    # `used` is reckoned.
    counted: Optional[int] = None

    @property
    def over(self) -> bool:
        """Whether the request and its reply cannot fit: it is not sent, unless the limit is only assumed."""
        return self.limit is not None and self.used + self.output > self.limit

    @property
    def near(self) -> bool:
        """Whether the request and its reply reach `share` percent of the context."""
        return self.limit is not None and 100 * (self.used + self.output) >= self.share * self.limit

    @property
    def percent(self) -> Optional[int]:
        return None if not self.limit else math.ceil(100 * (self.used + self.output) / self.limit)

    def figures(self) -> dict:
        """What a reply's end keeps of it (`context`), for a reader and for the next request's estimate."""
        made: dict = {'estimate': self.estimate, 'tokens': self.used, 'output': self.output}
        if self.limit is not None:
            made['limit'] = self.limit
            if self.source is not None:
                made['source'] = self.source
        if self.most is not None:
            made['most'] = self.most
        if self.counted is not None:
            made['counted'] = self.counted
        return made

    def counted_by(self, tokens: Optional[int]) -> 'Fullness':
        """This request as its host counted it, at `tokens`, more or fewer than it was reckoned to hold; as it is for None.
        The estimate stays, for the next request's to be corrected by (`before`)."""
        return self if tokens is None else replace(self, used=tokens, counted=tokens)


def _size(value: Any) -> Optional[int]:
    return value if type(value) is int and value > 0 else None


@dataclass(frozen=True)
class Window:
    """A model's context: `limit`, the one it is loaded with, None where not known; `most`, the most it takes;
    `source`, where the limit comes from (`REQUEST`, `PERSON`, `HOST`, `ASSUMED`), None where it is None."""
    limit: Optional[int]
    most: Optional[int] = None
    source: Optional[str] = None


@dataclass(frozen=True)
class Sizes:
    """The sizes of context the settings hold for a request to a model: the one a person gave it (`given_context`) and
    the one assumed where nobody says (`assumed_context`), read together (`chat_run.with_sizes`)."""
    given: Optional[int] = None
    assumed: Optional[int] = None


def _parameter(details: Any, name: str) -> Optional[int]:
    """A whole number a model's stored parameters name (Ollama's `/api/show` `parameters`, one per line)."""
    text = details.get('parameters') if isinstance(details, dict) else None
    found = re.search(rf'^\s*{name}\s+(\d+)\s*$', text, re.MULTILINE) if isinstance(text, str) else None
    return _size(int(found[1])) if found else None


def window(details: Any, options: Optional[dict] = None, per_request: bool = False,
           loaded: Any = None, given: Optional[int] = None, assumed: Optional[int] = None,
           fallbacks: Iterable[Any] = ()) -> Window:
    """The context a model is loaded with (see the module): the request's own `num_ctx` (`options`); for a host that
    sets it per request (`per_request`), the size the host says it is loaded with (`loaded`), else the `num_ctx` of
    its parameters, else not known; elsewhere what its details say. The size a person gave the model (`given`,
    `given_context`) comes after the request's own `num_ctx`: per request it is the size the request is sent with
    (`with_context`), elsewhere it only lowers what the details say, or stands where they say nothing; and there, with
    none given, it is `assumed` (`assumed_context`). Never more than the most it takes. With `fallbacks`
    (`fallbacks.Fallback`, those the request is sent with, `WireOptions.sent_fallbacks`), any of which may answer it, the
    smallest of its context and theirs: one whose context is not known does not lower it."""
    found = _own_window(details, options, per_request, loaded, given, assumed)
    for each in fallbacks:
        if each.window.limit and (not found.limit or each.window.limit < found.limit):
            found = Window(each.window.limit, found.most, each.window.source)
    return found


def _own_window(details: Any, options: Optional[dict], per_request: bool, loaded: Any, given: Optional[int],
                assumed: Optional[int]) -> Window:
    """`window` of the model alone."""
    table = details if isinstance(details, dict) else {}
    most = _size(table.get('context_length')) or _size(table.get('max_context_length'))
    asked = _size((options or {}).get('num_ctx'))
    if asked is None and not per_request:
        if given and (most is None or given <= most):
            return Window(given, most, PERSON)
        if most:
            return Window(most, most, HOST)
        return Window(assumed, most, ASSUMED if assumed else None)
    for known, source in ((asked, REQUEST), (given, PERSON), (_size(loaded) or _parameter(table, 'num_ctx'), HOST)):
        if known:
            return Window(most, most, HOST) if most and known > most else Window(known, most, source)
    return Window(None, most)


def given_size(value: Any) -> Optional[int]:
    """`value` where it is a size a person may give a model: a whole number within the bounds; else None."""
    return value if type(value) is int and CONTEXT_LEAST <= value <= CONTEXT_MOST else None


def check_size(value: Any) -> Optional[int]:
    """`value` where it is a size a person may give a model, or None, for none; else `InvalidValue`, in words that name
    the bounds."""
    if value is not None and given_size(value) is None:
        raise InvalidValue(_('The context size must be a whole number of tokens from {0} to {1}.').format(
            CONTEXT_LEAST, CONTEXT_MOST), KEY)
    return value


def over_most(given: int, most: int) -> str:
    """Why a model is not loaded with the size `given`, over the most it takes."""
    return _('The context size you gave this model, {0}, is more than the {1} it takes.').format(given, most)


def loaded_as_given(loaded: Optional[int], given: Optional[int]) -> bool:
    """Whether a model loaded with the context `loaded` (None where not known) is as a load with the size `given` would
    make it: any size is, where none is given."""
    return given is None or loaded is None or loaded == given


# The size as the window's row on a model's page shows it (`widgets.setting_rows`), its value checked by `check_size`.
SIZE = Descriptor(KEY, 'number', integer=True, nullable=True, label=lambda: _('Context Size (tokens)'),
                  help=lambda: _('Leave it empty to go by what the host says.'), empty=lambda: _('Automatic'),
                  # A model's own setting, which the settings file does not carry; were it carried, it would wait.
                  imports='confirm')


def given_context(settings: Any, host_id: Any, model: str) -> Optional[int]:
    """The context size a person gave `model` on the host `host_id`, from the settings store; None for none."""
    return given_size(settings.model_setting(host_id, model, KEY)) if host_id else None


def assumed_context(values: Any) -> int:
    """The context assumed where nobody says, from a run's settings (`values`, by key); the default where they hold none,
    as those of a run begun before there was one."""
    return given_size((values or {}).get(ASSUMED_CONTEXT)) or DEFAULT_ASSUMED_CONTEXT


def near_share(values: Any) -> int:
    """The percent of the context from which a request is warned of, from a run's settings (`values`)."""
    return figure(values, NEAR_FULL)


def auto_output(values: Any) -> tuple:
    """(the percent of the context, the most tokens) the automatic output cap is held to, from a run's settings
    (`values`): what `output_cap` takes as `share` and `ceiling`."""
    return figure(values, AUTO_OUTPUT_SHARE), figure(values, AUTO_OUTPUT_MOST)


def with_context(wire: Any, details: Any, per_request: bool, given: Optional[int]) -> Any:
    """`wire` (`records.WireOptions`) as it is sent to a model given the size `given`: on a host that sets the context
    per request, with it as `num_ctx`, never past the most the model takes, unless the request names its own; else as
    it is."""
    if not per_request or given is None or _size((wire.options or {}).get('num_ctx')):
        return wire
    return replace(wire, options=dict(wire.options or {}, num_ctx=window(details, None, True, given=given).limit))


def most_written(details: Any, fallbacks: Iterable[Any] = ()) -> Optional[int]:
    """The most tokens the model of `details`, and each of its `fallbacks`, writes in a reply; None where not known."""
    known = [_size(each.get('max_completion_tokens')) for each in (details, *(each.details for each in fallbacks))
             if isinstance(each, dict)]
    return min((size for size in known if size), default=None)


def output_cap(setting: Any, window: Window, details: Any, takes: bool, share: int = DEFAULT_AUTO_OUTPUT_SHARE,
               ceiling: int = DEFAULT_AUTO_OUTPUT_MOST, fallbacks: Iterable[Any] = ()) -> Optional[int]:
    """The output cap a request is sent with (see the module), None for none: `setting` is `agent.max_output_tokens`,
    `window` the context the model is loaded with, `details` its details, `takes` whether the host and the model take
    a cap at all; `share` and `ceiling` are the automatic cap's (`auto_output`). With `fallbacks`, as `window` takes them,
    the most the model writes is the least of its and theirs, where known."""
    if not takes or setting == 0:
        return None
    most = most_written(details, fallbacks)
    if type(setting) is int and setting > 0:
        return min(setting, most) if most else setting
    known = [size for size in (most, max(1, window.limit * share // 100) if window.limit else None) if size]
    return min([*(known or [FLAT_OUTPUT]), ceiling])


def _share(value: Any) -> Optional[float]:
    return value if type(value) in (int, float) and 0 < value <= 100 else None


def result_tokens(share: Any, ceiling: Any, window: Optional[int]) -> int:
    """The most tokens a model reads of one tool's result (see the module): `share` is `agent.result_share`, a percent
    of the context, `ceiling` `agent.max_result_tokens`, each None for automatic; `window` the context the model is
    loaded with (`Window.limit`), None where not known."""
    share = _share(share) or AUTO_SHARE
    ceiling = _size(ceiling) or AUTO_RESULT
    known = _size(window)
    most = min(math.floor(known * share / 100), ceiling) if known else min(UNKNOWN_RESULT, ceiling)
    return max(most, RESULT_FLOOR)


def pages(message: Any) -> int:
    """The pages of a message's PDFs (`documents`, each with its `pages`; one that says none counts as one)."""
    documents = message.get('documents') if isinstance(message, dict) else None
    if not isinstance(documents, list):
        return 0
    return sum(document.get('pages') or 1 if isinstance(document, dict) else 1 for document in documents)


def estimate(messages: Iterable[dict], tools: Optional[list] = None, page_tokens: int = 0) -> int:
    """The tokens a request of `messages` (as a host is sent them) and `tools` (their definitions) is reckoned to
    hold, rounded up; each page of a PDF at `page_tokens`, the host's type's figure, and each attached text not yet in the
    words (`texts`, `attached_text`) at its own."""
    total = 0
    for message in messages:
        images = message.get('images') if isinstance(message, dict) else None
        text = ({key: value for key, value in message.items() if key not in ('images', 'documents', 'texts')}
                if isinstance(message, dict) else message)
        total += estimate_tokens(json.dumps(text, ensure_ascii=False, default=str)) + FRAME_TOKENS
        total += IMAGE_TOKENS * (len(images) if isinstance(images, list) else 0)
        total += page_tokens * pages(message)
        total += sum(each['tokens'] for each in (message.get('texts') or () if isinstance(message, dict) else ()))
    if tools:
        total += estimate_tokens(json.dumps(tools, ensure_ascii=False, default=str))
    return total


def before(figures: Iterable[dict]) -> Optional[tuple]:
    """(the estimate, the host's count) of the latest request whose reply's end kept both, from the ends' Tureen
    metadata in order (`context`, and `metrics.prompt_eval_count`); None when none did."""
    found = None
    for ours in figures:
        kept = ours.get('context') if isinstance(ours, dict) else None
        counted = (ours.get('metrics') or {}).get('prompt_eval_count') if isinstance(ours, dict) else None
        if isinstance(kept, dict) and type(kept.get('estimate')) is int and type(counted) is int and counted > 0:
            found = (kept['estimate'], counted)
    return found


def ratio(previous: Optional[tuple]) -> float:
    """How much higher the host counted a request than its estimate (`previous`, as `before` gives it), never below
    1; 1 where nothing was counted."""
    if previous is None:
        return 1.0
    was, counted = previous
    return max(1.0, counted / was) if was > 0 else 1.0


def was_near(kept: Any, share: int = DEFAULT_NEAR_FULL) -> bool:
    """Whether a request whose reply's end kept `kept` (`Fullness.figures`) reached `share` percent of the context."""
    if not isinstance(kept, dict) or type(kept.get('tokens')) is not int:
        return False
    limit = kept.get('limit')
    return Fullness(kept['tokens'], limit if type(limit) is int else None, kept.get('output') or 0,
                    share=share).near


def measure(messages: Iterable[dict], tools: Optional[list], limit: Optional[int], output: int = 0,
            previous: Optional[tuple] = None, most: Optional[int] = None, scale: float = 1.0,
            page_tokens: int = 0, source: Optional[str] = None, share: int = DEFAULT_NEAR_FULL) -> Fullness:
    """A request's `Fullness`: its estimate, raised to the host's count of the request before (`previous`, as
    `before` gives it) and the estimate of what was added since, where that is higher; with no such count, the
    estimate times `scale` (`ratio`: what the host counted against the estimate before, as after a summary, whose
    request is unlike any counted before it). A PDF's page is counted at `page_tokens`; `source` is where `limit`
    comes from; `share` the percent of it from which the request is warned of (`near_share`)."""
    plain = estimate(messages, tools, page_tokens)
    used = plain
    if previous is not None:
        was, counted = previous
        used = max(plain, counted + max(0, plain - was))
    elif scale > 1:
        used = math.ceil(plain * scale)
    return Fullness(used, limit, max(0, output or 0), plain, most, source, share)


__all__ = ['ASSUMED', 'AUTO_RESULT', 'AUTO_SHARE', 'CONTEXT_LEAST', 'CONTEXT_MOST', 'FLAT_OUTPUT',
           'FRAME_TOKENS', 'Fullness', 'HOST', 'IMAGE_TOKENS', 'KEY', 'PERSON', 'REQUEST',
           'RESULT_BYTES_PER_TOKEN', 'RESULT_FLOOR', 'SIZE', 'Sizes', 'UNKNOWN_RESULT', 'Window', 'assumed_context',
           'auto_output', 'before', 'check_size', 'estimate', 'given_context', 'given_size', 'measure', 'most_written',
           'near_share', 'output_cap', 'pages', 'ratio', 'result_tokens', 'was_near', 'window', 'with_context']
