"""OpenRouter: the OpenAI-compatible chat API at one address, with a catalog that describes each model."""
from dataclasses import dataclass, replace
from gettext import gettext as _

from ..host_account import AccountFigures, HostAccount, KeyFigures, dollars, less
from ..records import ceiling_words
from . import imaging, systemone
from .base import Capabilities, named, supports
from .openai import OpenAICompatibleProvider, effort, find, fingerprint, narrowed, table
from .transport import ProviderError, error_text

URL = 'https://openrouter.ai/api'

# The thinking settings as `reasoning.effort` takes them. On has no effort of its own.
# model-updates: openrouter-efforts
EFFORTS = {False: 'none', 'low': 'low', 'medium': 'medium', 'high': 'high', 'max': 'max'}
# The models a prompt cache's markers are sent to, by how their id begins after a leading `~` (an alias): Anthropic's
# alone. A Gemini model is sent none: a marker that moves with each request makes it write a new cache of the whole
# prompt every time, at more than the plain price (measured), and it caches by itself.
# model-updates: openrouter-cache
CACHE_MARKED = ('anthropic/',)

# A PDF sent with a message (`documents`) goes as a `file` part (`openai.file_part`) to a model whose list entry says it
# reads files, through this service and the Vercel AI Gateway. Each passes it on and the model's own provider counts it:
# measured on 2026-12-25 (WP-317) with two short pages, 76 tokens in all on an OpenAI model, about 270 a page on a
# Google one and about 1,600 a page on an Anthropic one. One figure for the type, so the highest: the estimate errs
# high, never low.
# model-updates: gateway-documents
PAGE_TOKENS = 1600

# The step of the service's routing at which a request no provider may have is refused, as its error names it
# (`metadata.failed_routing_step`).
# model-updates: openrouter-privacy
DATA_POLICY = 'Filter by Data Policy'
# model-updates: openrouter-ceiling
MAX_PRICE = 'Filter by Max Price'

# The most fallbacks a request may name, and how the error ends that refuses the whole request for a name not known.
# model-updates: gateway-fallbacks
FALLBACKS = 3
UNKNOWN_MODEL = ' is not a valid model ID'


def _extracted():
    """Marks text that is translated where it is displayed, not here."""
    _('OpenRouter')


def thinking_levels(reasoning, parameters):
    """The thinking settings to offer, or None for a model that does not think."""
    if not isinstance(reasoning, dict):
        return [False, True] if {'reasoning', 'reasoning_effort'} & set(parameters) else None
    efforts = reasoning.get('supported_efforts')
    levels: list
    if 'supported_efforts' not in reasoning:
        levels = [False, True]  # No choice of effort.
    elif not isinstance(efforts, list):
        levels = list(EFFORTS)  # Null: every effort is accepted.
    else:
        levels = [level for level, name in EFFORTS.items() if name in efforts]
        if 'xhigh' in efforts and 'max' not in levels:
            levels.append('max')  # The highest this model has; the service takes the nearest effort.
    # A model that must think rejects being told not to.
    return [level for level in levels if level is not False or reasoning.get('mandatory') is not True]


def describe(model):
    parameters = [name for name in model.get('supported_parameters') or [] if isinstance(name, str)]
    reasoning = model.get('reasoning')
    levels = thinking_levels(reasoning, parameters)
    offered = (('vision', sees(model)), ('documents', reads_files(model)),
               ('tools', 'tools' in parameters), ('thinking', levels is not None))
    # The catalog answers for every model, so a capability not listed here is one it lacks.
    result = {'capabilities': ['completion'] + [name for name, has in offered if has],
              'supported_parameters': parameters, 'reasoning': reasoning}
    if levels is not None:
        result['thinking_levels'] = levels
    limits = dict(context_length=model.get('context_length'),
                  max_completion_tokens=table(model.get('top_provider')).get('max_completion_tokens'))
    result.update({key: value for key, value in limits.items() if type(value) is int})
    prices = listed_prices(model)
    if prices:
        result['pricing'] = prices
    return result


def sees(model):
    return 'image' in (table(model.get('architecture')).get('input_modalities') or [])


def reads_files(model):
    return 'file' in (table(model.get('architecture')).get('input_modalities') or [])


def holds_files(messages):
    """Whether a request's messages, as they are sent, hold a `file` part."""
    return any(isinstance(part, dict) and part.get('type') == 'file' for message in messages
               if isinstance(message.get('content'), list) for part in message['content'])


def tag(model):
    slug = model.get('canonical_slug')
    return {'name': model['id'], **({'digest': fingerprint(slug)} if isinstance(slug, str) and slug else {})}


def listed_prices(model):
    """US dollars per token, as the decimal strings the catalog gives. Its other entries are not prices."""
    return {key: value for key, value in table(model.get('pricing')).items() if isinstance(value, str)}


def context(model):
    length = model.get('context_length')
    return length if type(length) is int and length > 0 else None


def describe_embedding(model):
    result: dict = {'capabilities': ['embedding', 'vision'] if sees(model) else ['embedding']}
    if context(model):
        result['context_length'] = context(model)
    prices = listed_prices(model)
    return dict(result, pricing=prices) if prices else result


def describe_decision(model):
    return dict(describe_embedding(model), capabilities=systemone.capabilities(sees(model)))


def image_settings(model):
    """The settings an image model takes, in the shape `image_generation.parameters_from_schema` reads."""
    return {name: spec for name, spec in table(model.get('supported_parameters')).items() if isinstance(spec, dict)}


def describe_image(model):
    settings = image_settings(model)
    most = table(settings.get('input_references')).get('max')
    result = {'capabilities': imaging.capabilities(type(most) is int and most > 0), 'image_parameters': settings}
    return dict(result, image_streaming=True) if model.get('supports_streaming') is True else result


# model-updates: openrouter-account
def key_figures(key):
    """What the service says of the key a request is made with."""
    limit, reset = dollars(key.get('limit')), key.get('limit_reset')
    # Null is a key with no limit; an answer that does not say, or says it in a way not known, is neither.
    limited = True if limit is not None else False if 'limit' in key and key['limit'] is None else None
    return KeyFigures(dollars(key.get('usage')), dollars(key.get('usage_daily')), dollars(key.get('usage_weekly')),
                      dollars(key.get('usage_monthly')), limited, limit, dollars(key.get('limit_remaining')),
                      reset if isinstance(reset, str) and reset else None)


def refused(words, detail):
    """Why a gateway refused a request for the host's own fields, in the application's words, the gateway's after them."""
    return f'{words}\n{error_text(detail)}'


def privacy_refused(detail):
    return refused(_('No provider of this model meets this host’s privacy switches. Choose another model, or change the '
                     'switches of this host.'), detail)


@dataclass(frozen=True)
class OpenRouterProvider(OpenAICompatibleProvider):
    kind = 'openrouter'
    label = default_name = name_example = 'OpenRouter'
    url_example = ''  # The address is fixed.
    key_url = 'https://openrouter.ai/keys'
    fixed_url = URL
    requires_key = True
    is_paid = True
    key_optional = False
    # Not every model takes every option; the service leaves out what a model's provider lacks.
    capabilities = Capabilities(embeddings=True, thinking_levels=True, structured_output=True, tools=True,
                                logprobs=True, sampling_extras=True, thinking_text=True, image_embeddings=True,
                                # Few models answer a box question; the service says so for one that does not.
                                decisions=True, decision_images=True, decision_boxes=True,
                                decision_image_formats=systemone.ASSET_FORMATS,
                                image_generation=True, image_references=True, privacy_switches=True,
                                price_ceiling=True, fallback_models=FALLBACKS, account=True,
                                documents=True, page_tokens=PAGE_TOKENS)

    @classmethod
    def check_url(cls, url):
        if url != cls.fixed_url:
            raise ValueError(_('OpenRouter requires {0}.').format(cls.fixed_url))

    def _address(self, endpoint):
        if self.url != self.fixed_url:
            raise ProviderError(_('OpenRouter requires {0}.').format(self.fixed_url))
        return super()._address(endpoint)

    def model_capabilities(self, details):
        caps = narrowed(self.capabilities, details)
        # A model whose details do not say it reads a PDF is taken as reading none.
        return replace(caps, documents=caps.documents and supports(details, 'documents') is True)

    def _explain(self, status, detail):
        step = table(table(detail).get('metadata')).get('failed_routing_step')
        if status == 404 and step == DATA_POLICY and (self.keep_nothing or self.no_training):
            return privacy_refused(detail)
        ceiling = ceiling_words(self.max_input_price, self.max_output_price)
        if status == 404 and step == MAX_PRICE and ceiling:
            return refused(_('No provider of this model is within the price ceiling of the host {host}: {ceiling}. Choose '
                             'another model, or change the ceiling: open Manage hosts and edit {host}.').format(
                                 host=self.host_name or _(self.label), ceiling=ceiling), detail)
        return super()._explain(status, detail)

    def _explain_fallback(self, status, detail, model, fallbacks):
        name, unknown, _rest = (error_text(detail) or '').partition(UNKNOWN_MODEL)
        gone = next((each for each in fallbacks if each == name.strip(' "\'')), None) if status == 400 and unknown else None
        if gone is None:
            return None
        return refused(_('{fallback}, a fallback of {model}, is not a model OpenRouter has any more, and it refuses every '
                         'request that names it. Open Manage models and take it out of the Fallback Models of '
                         '{model}.').format(fallback=gone, model=model), detail)

    def _ceiling(self):
        """The rule of the host's price ceiling, for chat completions alone: the Image API ignores it."""
        prices = {name: price for name, price in (('prompt', self.max_input_price),
                                                  ('completion', self.max_output_price)) if price is not None}
        return {'max_price': prices} if prices else {}

    def routing(self, **rules):
        """The `provider` object of a request: `rules`, and what the host's switches say of who may have it. The one
        place that says where a request may go."""
        if self.keep_nothing:
            rules['zdr'] = True
        if self.no_training:
            rules['data_collection'] = 'deny'
        return rules

    def routed(self, data, **rules):
        rules = self.routing(**rules)
        return {**data, 'provider': rules} if rules else data

    def request_body(self, *settings, fallbacks=(), **named):
        # Left to itself the service may route to an upstream provider that lacks an option sent, which
        # ignores it and does not say so. This makes it choose one that takes them all, or refuse.
        data = self.routed(super().request_body(*settings, **named), require_parameters=True, **self._ceiling())
        if fallbacks:
            data['models'] = list(fallbacks)
        if holds_files(data['messages']):
            # Left to itself the service parses a PDF for a model that reads no files, with an engine that may be
            # charged by the page; `native` never does. It does not refuse such a model either: it leaves the PDF out
            # and says nothing (measured on 2026-12-25). So `model_capabilities` is what keeps a PDF from one, and this
            # is the second guard, against a charge.
            data['plugins'] = [{'id': 'file-parser', 'pdf': {'engine': 'native'}}]
        return data

    def caches(self, model):
        return isinstance(model, str) and model.removeprefix('~').startswith(CACHE_MARKED)

    def thinking_fields(self, thinking):
        return {'reasoning': {'enabled': True} if thinking is True else {'effort': effort(thinking, EFFORTS)}}

    def _models(self, timeout, cancellable):
        def chats(model):
            outputs = table(model.get('architecture')).get('output_modalities')
            return not isinstance(outputs, list) or 'text' in outputs
        return [model for model in self._listed(lambda: self._address('/models'), 'data', 'id', timeout, cancellable)
                if chats(model)]

    def _embedders(self, timeout, cancellable):
        # Models that embed have a list of their own. It has come whole; a further page would not be read.
        return self._listed(lambda: self._address('/embeddings/models'), 'data', 'id', timeout, cancellable)

    def _deciders(self, timeout, cancellable):
        # Decision models have a list of their own as well.
        return self._listed(lambda: self._address('/models') + '?output_modalities=decisions', 'data', 'id',
                            timeout, cancellable)

    def list_decision_models(self, timeout=10, cancellable=None):
        return [dict(tag(model), capabilities=systemone.capabilities(sees(model)),
                     **({'context_length': context(model)} if context(model) else {}))
                for model in self._deciders(timeout, cancellable)]

    def decide(self, model, state, questions, images=None, keep_alive=None, timeout=120, cancellable=None):
        """Ask a decision model the named `questions` about `state`; returns the server's answer as it came."""
        if keep_alive is not None:
            raise ProviderError(_('This server does not accept: {0}.').format('keep_alive'))
        data = systemone.assets_body(systemone.request(model, state, questions), images)
        return systemone.post(self, lambda: self._address('/systemone'), self.routed(data), timeout, cancellable)

    def _imagers(self, timeout, cancellable):
        # Image models have one too, the models among them that also write text included.
        return self._listed(lambda: self._address('/images/models'), 'data', 'id', timeout, cancellable)

    def list_image_models(self, timeout=10, cancellable=None):
        # The list gives no slug; when the model was added stands in for it.
        return [dict({'digest': fingerprint(model['id'], model.get('created'))}, **tag(model), **describe_image(model))
                for model in self._imagers(timeout, cancellable)]

    def generate_image(self, model, prompt, options, references=None, timeout=300, cancellable=None):
        """Ask an image model for images of `prompt`; returns the server's answer as it came."""
        fields = {'response_format': 'b64_json', 'provider': self.routing(require_parameters=True)}
        body = imaging.images_body(model, prompt, options, references, **fields)
        return imaging.post(self, lambda: self._address('/images'), body, timeout, cancellable)

    def account(self, timeout=10, cancellable=None):
        """What the key has spent and what is left of its limit, and the account's credit, where the key may read it."""
        def asked(endpoint):
            found = self.transport.request(lambda: self._address(endpoint), None, 'GET', timeout, cancellable,
                                           **self._hooks())
            return table(found.get('data'))
        figures = key_figures(asked('/key'))
        try:
            credit = asked('/credits')
        except ProviderError as exc:
            # An organization's account is told only to some of its keys; what this key spent stands all the same.
            if exc.status not in (401, 403):
                raise
            return HostAccount(AccountFigures(readable=False), figures)
        bought, spent = dollars(credit.get('total_credits')), dollars(credit.get('total_usage'))
        return HostAccount(AccountFigures(bought=bought, spent=spent, left=less(bought, spent)), figures)

    def list_models(self, timeout=10, cancellable=None):
        # Each with its prices, so that a list of them can say which are over the host's ceiling before one is opened.
        return [dict(tag(model), **({'pricing': listed_prices(model)} if listed_prices(model) else {}))
                for model in self._models(timeout, cancellable)]

    def list_embedding_models(self, timeout=10, cancellable=None):
        return [dict(tag(model), capabilities=describe_embedding(model)['capabilities'],
                     **({'context_length': context(model)} if context(model) else {}))
                for model in self._embedders(timeout, cancellable)]

    def model_tag(self, name, timeout=10, cancellable=None):
        # The embedding list first: it is the short one, and a collection asks about a model on it.
        return (named(self.list_embedding_models(timeout, cancellable), name)
                or named(self.list_models(timeout, cancellable), name))

    def embedding_context(self, name, timeout=10, cancellable=None):
        return context(find(self._embedders(timeout, cancellable), 'id', name))

    def show_model(self, name, timeout=10, cancellable=None):
        # The catalog has no entry for one model, so the whole list is read again.
        for model in self._models(timeout, cancellable):
            if model['id'] == name:
                return describe(model)
        for model in self._embedders(timeout, cancellable):
            if model['id'] == name:
                return describe_embedding(model)
        for model in self._deciders(timeout, cancellable):
            if model['id'] == name:
                return describe_decision(model)
        return describe_image(find(self._imagers(timeout, cancellable), 'id', name))
