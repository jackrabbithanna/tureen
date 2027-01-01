"""Storage records, request settings, and policy shared by controllers and persistence."""
import copy
import math
from dataclasses import dataclass, field, fields
from decimal import Decimal
from gettext import gettext as _


# The figures a host's last chunk may carry, as a reply's end keeps them (`metrics`). Of the prompt, the tokens read
# from a cache and those written to one (`prompt_eval_cache_write_count`), and of these those written for an hour
# (`prompt_eval_cache_write_hour_count`, where there were any). Of the output, the tokens the model
# reasoned with (`eval_reasoning_count`); of what a reply carried, the blocks the host dropped
# (`reasoning_dropped_count`) and a request sent again without them (`reasoning_resent_count`); the model that
# answered where another than the one asked did, as the host names it, or a fallback as the person listed it
# (`answered_by`); the searches the host made as
# the model answered (`web_search_count`, `tools.host_search`); the speed that served it, `fast` or `standard`, on a
# reply Fast was asked for and one the host says it made fast (`speed`).
METRIC_KEYS = ('total_duration', 'load_duration', 'prompt_eval_count',
               'prompt_eval_cached_count', 'prompt_eval_cache_write_count', 'prompt_eval_cache_write_hour_count',
               'prompt_eval_duration', 'eval_count', 'eval_duration', 'done_reason', 'eval_reasoning_count',
               'reasoning_dropped_count',
               'reasoning_resent_count', 'answered_by', 'web_search_count', 'speed')

# The one speed a request may ask for (`WireOptions.speed`); none is Standard.
FAST = 'fast'
# How full a reply a request may ask for (`WireOptions.verbosity`), Reply Detail; none is Automatic, the model's own.
VERBOSITIES = ('low', 'medium', 'high')
# Every thinking setting (`WireOptions.thinking`), in the order offered: the model's default, off, on, then the levels.
THINKING = (None, False, True, 'low', 'medium', 'high', 'max')
# The model's default by name, where an agent's thinking is kept or sent: there, none says nothing was chosen, and a
# run's request that says nothing has its session's.
MODEL_DEFAULT = 'default'


def is_thinking(value):
    """Whether `value` is an agent's thinking as it is kept or sent (a run's request, a session's settings, a draft, a
    saved agent): false, true, a level, or `MODEL_DEFAULT`."""
    return isinstance(value, (bool, str)) and (value == MODEL_DEFAULT or value in THINKING)


def chosen_thinking(value):
    """What an agent's thinking, as it is kept, chooses: one of `THINKING`, None for the model's default, whether it is
    named, nothing is said, or what is there does not read."""
    return value if is_thinking(value) and value != MODEL_DEFAULT else None


# What a model calls each of `THINKING` by, in its order, in a tool's argument and answer, to how an agent keeps it.
THINKING_NAMES = {MODEL_DEFAULT: MODEL_DEFAULT, 'off': False, 'on': True,
                  **{level: level for level in THINKING if isinstance(level, str)}}


def named_thinking(values):
    """The names (`THINKING_NAMES`) of the settings `values` of `THINKING`, in its order."""
    return [name for name, value in THINKING_NAMES.items() if chosen_thinking(value) in values]


def keep_nothing_title():
    """A gateway's host's first switch (`hosts.keep_nothing`), as the host editor names it."""
    return _('Only Providers That Keep Nothing')


def no_training_title():
    """Its second (`hosts.no_training`)."""
    return _('Only Providers That Do Not Train on Requests')


def max_input_title():
    """The first figure of a host's price ceiling (`hosts.max_input_price`), as the host editor names it."""
    return _('Most per 1M Input Tokens (US dollars)')


def max_output_title():
    """Its second (`hosts.max_output_price`)."""
    return _('Most per 1M Output Tokens (US dollars)')


def region_words(region):
    """A host's region (`hosts.region`) in words; none is any."""
    if not region:
        return _('Any')
    return {'us': _('United States'), 'eu': _('European Union'), 'au': _('Australia'),
            'jp': _('Japan')}.get(region, region)


def is_ceiling(price):
    """Whether `price` may be one figure of a host's price ceiling: a finite number over nothing."""
    return type(price) in (int, float) and math.isfinite(price) and price > 0


def ceiling_refused():
    return _('Each figure of the price ceiling is a number of US dollars over 0; leave it empty for no ceiling.')


def ceiling_words(prompt, completion):
    """A host's price ceiling (`hosts.max_input_price`, `hosts.max_output_price`) in words, either None for none; '' where
    there is neither."""
    def dollars(price):
        text = format(Decimal(str(price)).normalize(), 'f')
        # Cents read as two digits.
        return text + '0' if len(text.partition('.')[2]) == 1 else text
    if prompt is None and completion is None:
        return ''
    if completion is None:
        # Translators: the most a million input tokens may cost, in US dollars.
        return _('${0} input per 1M tokens').format(dollars(prompt))
    if prompt is None:
        # Translators: the most a million output tokens may cost, in US dollars.
        return _('${0} output per 1M tokens').format(dollars(completion))
    return _('${0} input and ${1} output per 1M tokens').format(dollars(prompt), dollars(completion))


def _values(record):
    return {f.name: copy.deepcopy(getattr(record, f.name)) for f in fields(record)}


def _known(cls, data, names=None):
    """Take a dataclass's fields out of `data`; a stored null means the default."""
    values = {}
    for f in fields(cls):
        if f.name in (names or [f.name]) and f.name in data:
            value = data.pop(f.name)
            if value is not None:
                values[f.name] = value
    return values


@dataclass(frozen=True)
class ModelTarget:
    """Where a request goes. `url` is None until the host record is resolved."""
    host_id: str | None = None
    url: str | None = None
    model: str | None = None
    # The host's name when the request was made; a response keeps it after a rename.
    host_name: str | None = None


@dataclass(frozen=True)
class WireOptions:
    """Everything a provider may be sent besides the messages. Nothing else is."""
    options: dict = field(default_factory=dict)
    system: str | None = None
    thinking: bool | str | None = None
    format: dict | str | None = None
    keep_alive: int | str | None = None
    tools: list | None = None
    logprobs: bool = False
    top_logprobs: int | None = None
    # `FAST`, or None for Standard. Said nowhere where it is None, so that a request at Standard is what it always was.
    speed: str | None = None
    # One of `VERBOSITIES`, or None for Automatic, said nowhere either.
    verbosity: str | None = None
    # The models the host may ask in the model's place (`fallbacks.Fallback`), in order: a fact of the host and the model,
    # put here as each request's model is known (`chat_run.with_sizes`) and never kept.
    fallbacks: tuple = ()

    def sent_fallbacks(self):
        """Those of the fallbacks the request is sent with: beside tools, only those that may call them."""
        return tuple(each for each in self.fallbacks if each.calls_tools or not self.tools)

    def provider_args(self):
        """Keyword arguments shared by Provider.chat and Provider.generate; `speed` only where Fast is asked for and
        `verbosity` only where one is, which only the types whose models have them take (`providers.sent_speed`,
        `providers.sent_verbosity`); `fallbacks`, by their names, only where there are any, which only a type that has them
        is given (`Capabilities.fallback_models`)."""
        others = [each.model for each in self.sent_fallbacks()]
        return dict(options=self.options, thinking=self.thinking, logprobs=self.logprobs,
                    top_logprobs=self.top_logprobs, format=self.format, keep_alive=self.keep_alive,
                    **self.asked(), **({'fallbacks': others} if others else {}))

    def asked(self):
        """`{'speed': …, 'verbosity': …}`, each where it is asked for."""
        return {name: value for name, value in (('speed', self.speed), ('verbosity', self.verbosity)) if value}


@dataclass(frozen=True)
class ViewState:
    """Panel and knowledge state: stored and displayed, never sent to a provider."""
    show_stats: bool = True
    output_mode: str = 'text'
    schema_text: str = ''
    tools_enabled: bool = False
    tools_text: str = ''
    knowledge: dict = field(default_factory=dict)
    query_override: str = ''
    draft_settings: dict = field(default_factory=dict)
    # What the panel holds for options the host or model lacks, as typed and under the names a chat's
    # options use. Kept so it applies again on a host and model that take it.
    unsent: dict = field(default_factory=dict)
    # Stored keys this version does not know, kept so they survive a save.
    extra: dict = field(default_factory=dict)


@dataclass(frozen=True)
class RequestSettings:
    """The settings of one request. Replace parts with dataclasses.replace."""
    target: ModelTarget | None = None
    wire: WireOptions = field(default_factory=WireOptions)
    view: ViewState = field(default_factory=ViewState)
    endpoint: str = 'chat'
    history_images_omitted: bool = False

    def api_details(self):
        """What a response records about its request: the destination and wire options."""
        wire = _values(self.wire)
        target = self.target or ModelTarget()
        return dict(host=target.url, host_id=target.host_id, host_name=target.host_name,
                    model=target.model, options=wire['options'],
                    thinking=wire['thinking'], system=wire['system'], logprobs=wire['logprobs'],
                    top_logprobs=wire['top_logprobs'], endpoint=self.endpoint, format=wire['format'],
                    keep_alive=wire['keep_alive'], tools=wire['tools'], **self.wire.asked())

    # Comparison targets and model-conversation participants are stored flat.

    def to_stored(self, sparse=False):
        """The flat stored form. `sparse` leaves out panel state still at its default."""
        data = copy.deepcopy(self.view.extra)
        if self.target is not None:
            data.update(host=self.target.url, host_id=self.target.host_id,
                        model=self.target.model, endpoint=self.endpoint)
            if self.target.host_name is not None:
                data['host_name'] = self.target.host_name
        data.update(_values(self.wire))
        del data['fallbacks']
        for name in ('speed', 'verbosity'):
            if not data[name]:
                del data[name]
        view = _values(self.view)
        del view['extra']
        if not view['unsent']:
            del view['unsent']  # A record from before these were kept is written back unchanged.
        if sparse:
            defaults = _values(ViewState())
            view = {k: v for k, v in view.items() if k == 'show_stats' or v != defaults[k]}
        data.update(view)
        if self.history_images_omitted:
            data['history_images_omitted'] = True
        return data

    @classmethod
    def from_stored(cls, data):
        data = copy.deepcopy(data)
        target = None
        if any(key in data for key in ('host', 'host_id', 'model', 'host_name')):
            target = ModelTarget(data.pop('host_id', None), data.pop('host', None), data.pop('model', None),
                                 data.pop('host_name', None))
        endpoint = data.pop('endpoint', None) or 'chat'
        omitted = bool(data.pop('history_images_omitted', False))
        wire = WireOptions(**_known(WireOptions, data, [f.name for f in fields(WireOptions) if f.name != 'fallbacks']))
        view = _known(ViewState, data, [f.name for f in fields(ViewState) if f.name != 'extra'])
        return cls(target, wire, ViewState(**view, extra=data), endpoint, omitted)

    # A chat's export gives sampling options at the top level beside the panel state, as a chat's saved
    # options were. The output format and tool definitions are not given; the panel derives them from the
    # schema and tools text when a request is sent. Values that were not sent are apart, under `unsent`.

    def to_chat_options(self):
        data = copy.deepcopy(self.view.extra)
        data.update(copy.deepcopy(self.wire.options))
        data.update(thinking_val=self.wire.thinking, logprobs=self.wire.logprobs,
                    top_logprobs=self.wire.top_logprobs, show_stats=self.view.show_stats,
                    output_mode=self.view.output_mode, schema_text=self.view.schema_text,
                    keep_alive=self.wire.keep_alive, tools_enabled=self.view.tools_enabled,
                    tools_text=self.view.tools_text, knowledge=copy.deepcopy(self.view.knowledge),
                    **self.wire.asked())
        if self.view.unsent:
            data['unsent'] = copy.deepcopy(self.view.unsent)
        return data


@dataclass(frozen=True)
class DecisionSettings:
    """What a decision asks, and of which model: a session's options, a draft's settings, and each run."""
    target: ModelTarget | None = None
    # The object `decision.questions_object` returns; a draft may hold one still being written.
    questions: dict = field(default_factory=dict)
    # Whether the state is sent as written or parsed as JSON first.
    state_mode: str = 'text'

    def to_stored(self):
        data: dict = dict(questions=copy.deepcopy(self.questions), state_mode=self.state_mode)
        if self.target is not None:
            data['target'] = dict(host=self.target.url, host_id=self.target.host_id,
                                  host_name=self.target.host_name, model=self.target.model)
        return data

    @classmethod
    def from_stored(cls, data):
        data = data or {}
        target = data.get('target')
        questions = data.get('questions')
        return cls(ModelTarget(target.get('host_id'), target.get('host'), target.get('model'), target.get('host_name'))
                   if isinstance(target, dict) else None,
                   copy.deepcopy(questions) if isinstance(questions, dict) else {},
                   'json' if data.get('state_mode') == 'json' else 'text')


@dataclass(frozen=True)
class ImageSettings:
    """What an image is asked for, and of which model: a session's options, a draft's settings, and each run."""
    target: ModelTarget | None = None
    # The settings chosen, by the names of `image_generation.OPTIONS`; one left at the model's default is absent.
    options: dict = field(default_factory=dict)

    def to_stored(self):
        data: dict = dict(options=copy.deepcopy(self.options))
        if self.target is not None:
            data['target'] = dict(host=self.target.url, host_id=self.target.host_id,
                                  host_name=self.target.host_name, model=self.target.model)
        return data

    @classmethod
    def from_stored(cls, data):
        data = data or {}
        target = data.get('target')
        options = data.get('options')
        return cls(ModelTarget(target.get('host_id'), target.get('host'), target.get('model'), target.get('host_name'))
                   if isinstance(target, dict) else None,
                   copy.deepcopy(options) if isinstance(options, dict) else {})


@dataclass
class Draft:
    id: str
    mode: str = 'chat'
    chat_id: str | None = None
    text: str = ''
    images: list[str] = field(default_factory=list)
    settings: dict = field(default_factory=dict)
    targets: list[dict] = field(default_factory=list)
    revision: int = 0
    project_id: str | None = None  # a session's draft has none: it is in its session's
    # The plan of that project its first run works on, how it is sent and what the work is for, as `drafts/save` takes them (`planId`, `planSent`, `planWork`); None for none.
    plan: dict | None = None


def has_saved_work(draft=None):
    """Defaults alone do not turn an unused editor's draft into saved work."""
    draft = draft or {}
    settings = draft.get('settings', {})
    return bool(draft.get('text', '').strip() or draft.get('images') or draft.get('targets')
                or settings.get('_configured') or settings.get('questions') or settings.get('tool_results')
                or settings.get('given_back') or settings.get('planComments'))
