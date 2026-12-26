"""Vercel AI Gateway: the OpenAI-compatible chat API at one address, with a public list that describes each model."""
import re
from dataclasses import dataclass, replace
from gettext import gettext as _

from ..host_account import AccountFigures, HostAccount, dollars
from ..records import region_words
from . import imaging, systemone
from .base import Capabilities, named, supports
from .openai import OpenAICompatibleProvider, effort, find, fingerprint, narrowed, table
from .openrouter import EFFORTS, FALLBACKS, PAGE_TOKENS, privacy_refused, refused
from .transport import ProviderError, error_text

URL = 'https://ai-gateway.vercel.sh'

# The efforts a model may list that the application has a level for, in the order offered.
# model-updates: vercel-levels
LEVELS = ('low', 'medium', 'high', 'max')

# The prices kept, by the name the application uses. The units of the others are not known.
# model-updates: vercel-prices
PRICES = {'input': 'prompt', 'output': 'completion', 'input_cache_read': 'input_cache_read',
          'input_cache_write': 'input_cache_write'}
# The models a prompt cache's markers are sent to, by how their id begins: Anthropic's alone. A Gemini model through
# the gateway lets a marker pass and caches by itself (measured).
# model-updates: vercel-cache
CACHE_MARKED = ('anthropic/',)

# The regions a model may be asked to run in, as `inferenceRegion.geoRegion` names them and a model's `regions` lists them.
# model-updates: vercel-regions
REGIONS = ('us', 'eu', 'au', 'jp')
# The gateway's errors where no provider is left: zero retention's `type`, how the message of no training begins, and the
# region's `param.name`.
# model-updates: vercel-privacy
NO_ZERO_RETENTION = 'no_zdr_providers_available'
NO_TRAINING = 'No providers that disallow prompt training'
NO_REGION = 'NoInferenceEndpointProvidersError'

# How the gateway writes an amount of the account's credit.
# model-updates: vercel-account
AMOUNT = re.compile(r'-?[0-9]+(\.[0-9]+)?')

# The most images one request to the images API asks for. The gateway takes ten; few models make that many.
# model-updates: vercel-images
IMAGE_COUNT = 4
# The most reference images sent, by route: the documented limit of the edits API, and Gemini's.
REFERENCES = {'images': 16, 'chat': 14}
# The aspect ratios offered; every image model the gateway lists takes these.
ASPECT_RATIOS = ('1:1', '16:9', '9:16', '4:3', '3:4')


def _extracted():
    """Marks text that is translated where it is displayed, not here."""
    _('Vercel AI Gateway')


def thinking_levels(model):
    """The thinking settings to offer, or None for a model that does not think."""
    options = [option for option in model.get('reasoning_options') or [] if isinstance(option, dict)]
    toggle = any(option.get('type') == 'toggle' for option in options)
    efforts = {value for option in options if option.get('type') == 'effort'
               for value in option.get('values') or [] if isinstance(value, str)}
    # Effort `none` is ignored by a model that does not list it, so only a listed way of stopping is Off.
    levels: list = [False] if toggle or 'none' in efforts else []
    levels += [True] if toggle else []
    levels += [level for level in LEVELS if level in efforts]
    if 'xhigh' in efforts and 'max' not in efforts:
        levels.append('max')  # The highest this model has.
    if levels:
        return levels
    parameters = {name for name in model.get('supported_parameters') or [] if isinstance(name, str)}
    return [False, True] if {'reasoning', 'reasoning_effort'} & parameters else None


def prices(model):
    """US dollars per token, as the decimal strings the list gives."""
    return {PRICES[key]: value for key, value in table(model.get('pricing')).items()
            if key in PRICES and isinstance(value, str)}


def tag(model):
    return {'name': model['id'], 'digest': fingerprint(model['id'], model.get('released'))}


def context(model):
    length = model.get('context_window')
    return length if type(length) is int and length > 0 else None


def describe(model):
    parameters = [name for name in model.get('supported_parameters') or [] if isinstance(name, str)]
    levels = thinking_levels(model)
    tags = model.get('tags')
    # A chat model reads a PDF where it has this tag. Without tags it is taken as reading none.
    offered = {'documents': tagged(model, 'file-input'), 'tools': 'tools' in parameters, 'thinking': levels is not None}
    result: dict = {'supported_parameters': parameters}
    if isinstance(tags, list):
        # The list answers for every model with tags, so a capability not listed here is one it lacks.
        offered = {'vision': 'vision' in tags, **offered}
        result['capabilities'] = ['completion'] + [name for name, has in offered.items() if has]
    else:
        result['supports'] = offered  # Without tags, whether it sees images is unknown.
    if levels is not None:
        result['thinking_levels'] = levels
    limits = dict(context_length=model.get('context_window'), max_completion_tokens=model.get('max_tokens'))
    result.update({key: value for key, value in limits.items() if type(value) is int and value > 0})
    if prices(model):
        result['pricing'] = prices(model)
    # Where it can be asked to run (`REGIONS`); an entry with none is a model with no regional endpoint.
    regions = model.get('regions')
    named = [name for name in regions if isinstance(name, str)] if isinstance(regions, list) else []
    return dict(result, regions=named) if named else result


def stated(value):
    """An amount of the gateway's answer, which it writes as text ("95.50"), as US dollars; None where it is none."""
    if isinstance(value, str) and AMOUNT.fullmatch(value):
        value = float(value)
    return dollars(value)


def describe_embedding(model):
    result: dict = {'capabilities': ['embedding']}
    if context(model):
        result['context_length'] = context(model)
    return dict(result, pricing=prices(model)) if prices(model) else result


def sees(model):
    tags = model.get('tags')
    return isinstance(tags, list) and 'vision' in tags


def describe_decision(model):
    return dict(describe_embedding(model), capabilities=systemone.capabilities(sees(model)))


def tagged(model, name):
    tags = model.get('tags')
    return isinstance(tags, list) and name in tags


def makes_images(model):
    """Image-only models, and chat models that make images too."""
    return model.get('type') == 'image' or (model.get('type') == 'language' and tagged(model, 'image-generation'))


def route(model):
    """Where an image model is asked: the images API, or chat for a model that also writes text."""
    return 'images' if model.get('type') == 'image' else 'chat'


def image_settings(model):
    """The settings an image model takes. The list describes none, so these are the ones every model of a route
    takes: aspect ratio, as `aspect_ratio` on the images API and `image_config` in chat (both seen honoured on
    2026-11-24), and a count on the images API."""
    way = route(model)
    settings: dict = {'aspect_ratio': {'type': 'enum', 'values': list(ASPECT_RATIOS)}}
    if way == 'images':
        settings['n'] = {'type': 'range', 'min': 1, 'max': IMAGE_COUNT}
    inputs = table(model.get('modalities')).get('input')
    # Only images listed as input: `file-input` may mean PDF alone, as it does for Seedream 5.5.
    sees_images = isinstance(inputs, list) and 'image' in inputs
    if tagged(model, 'vision') if way == 'chat' else sees_images:
        settings['input_references'] = {'type': 'range', 'min': 0, 'max': REFERENCES[way]}
    return settings


def describe_image(model):
    settings = image_settings(model)
    result = {'capabilities': imaging.capabilities('input_references' in settings), 'image_parameters': settings,
              'route': route(model)}
    # Image-only models are priced per image, in US dollars.
    image = table(model.get('pricing')).get('image')
    costs = dict(prices(model), **({'image': image} if isinstance(image, str) else {}))
    return dict(result, pricing=costs) if costs else result


@dataclass(frozen=True)
class VercelProvider(OpenAICompatibleProvider):
    kind = 'vercel'
    label = default_name = name_example = 'Vercel AI Gateway'
    url_example = ''  # The address is fixed.
    # The dashboard's own link: it fills in the team of whoever follows it.
    key_url = 'https://vercel.com/d?to=%2F%5Bteam%5D%2F%7E%2Fai-gateway%2Fapi-keys'
    fixed_url = URL
    requires_key = True
    is_paid = True
    key_optional = False
    # No model lists the sampling extras or logprobs; the gateway takes them and returns nothing.
    capabilities = Capabilities(embeddings=True, thinking_levels=True, structured_output=True, tools=True,
                                thinking_text=True,
                                # Few models answer a box question; the gateway says so for one that does not.
                                decisions=True, decision_images=True, decision_boxes=True,
                                decision_image_formats=systemone.ASSET_FORMATS,
                                image_generation=True, image_references=True, privacy_switches=True, regions=REGIONS,
                                fallback_models=FALLBACKS, account=True,
                                documents=True, page_tokens=PAGE_TOKENS)

    @classmethod
    def check_url(cls, url):
        if url != cls.fixed_url:
            raise ValueError(_('Vercel AI Gateway requires {0}.').format(cls.fixed_url))

    def _address(self, endpoint):
        if self.url != self.fixed_url:
            raise ProviderError(_('Vercel AI Gateway requires {0}.').format(self.fixed_url))
        return super()._address(endpoint)

    def _explain(self, status, detail):
        said = table(detail)
        if status == 400:
            words = said.get('message')
            if self.keep_nothing and said.get('type') == NO_ZERO_RETENTION or (
                    self.no_training and isinstance(words, str) and words.startswith(NO_TRAINING)):
                return privacy_refused(detail)
            if self.region and table(said.get('param')).get('name') == NO_REGION:
                return refused(_('No provider of this model runs it in this host’s region, {0}. Choose another model, or '
                                 'change the region of this host.').format(region_words(self.region)), detail)
        # About credit, a payment method, or the free tier, not the key: the gateway's words say which. Among them that
        # zero data retention needs a paid account.
        if status in (402, 403):
            return error_text(detail)
        return super()._explain(status, detail)

    def routing(self, **rules):
        """`rules`, and what the host's fields say to the gateway of who may have a request and where its model runs. The one
        place that says where a request may go."""
        if self.keep_nothing:
            rules['zeroDataRetention'] = True
        if self.no_training:
            rules['disallowPromptTraining'] = True
        if self.region:
            rules['inferenceRegion'] = {'scope': 'zone', 'geoRegion': self.region}
        return rules

    def routed(self, data, **rules):
        # Not under `provider`, the gateway's shorthand: it did not hold a rule given there (measured on 2026-12-26).
        rules = self.routing(**rules)
        return {**data, 'providerOptions': {'gateway': rules}} if rules else data

    def request_body(self, *settings, fallbacks=(), **named):
        rules = {'models': list(fallbacks)} if fallbacks else {}
        return self.routed(super().request_body(*settings, **named), **rules)

    def model_capabilities(self, details):
        caps = narrowed(self.capabilities, details)
        # A model whose details do not say it reads a PDF is taken as reading none.
        return replace(caps, documents=caps.documents and supports(details, 'documents') is True)

    def caches(self, model):
        return isinstance(model, str) and model.startswith(CACHE_MARKED)

    def thinking_fields(self, thinking):
        return {'reasoning': {'enabled': True} if thinking is True else {'effort': effort(thinking, EFFORTS)}}

    def _catalog(self, kind, timeout, cancellable):
        # Chat and embedding models share one list, with images, video, speech, and others.
        return [model for model in self._listed(lambda: self._address('/models'), 'data', 'id', timeout, cancellable)
                if model.get('type') == kind]

    def _models(self, timeout, cancellable):
        return self._catalog('language', timeout, cancellable)

    def _embedders(self, timeout, cancellable):
        return self._catalog('embedding', timeout, cancellable)

    def _deciders(self, timeout, cancellable):
        return self._catalog('evaluation', timeout, cancellable)

    def list_decision_models(self, timeout=10, cancellable=None):
        return [dict(tag(model), capabilities=systemone.capabilities(sees(model)),
                     **({'context_length': context(model)} if context(model) else {}))
                for model in self._deciders(timeout, cancellable)]

    def decide(self, model, state, questions, images=None, keep_alive=None, timeout=120, cancellable=None):
        """Ask a decision model the named `questions` about `state`; returns the server's answer as it came."""
        if keep_alive is not None:
            raise ProviderError(_('This server does not accept: {0}.').format('keep_alive'))
        data = systemone.assets_body(systemone.request(model, state, questions), images)
        # The gateway refuses an image or a box question without this header, which is sent with nothing else.
        marked = bool(images) or systemone.asks_boxes(questions)

        def prepare(message, cancellable):
            if marked:
                message.get_request_headers().replace(systemone.IMAGES_HEADER, 'true')
            return self._prepare(message, cancellable)

        def address():
            # Beside the API the other requests use, not under it.
            return self._address('').removesuffix('/v1') + '/typesafe/v1/systemone'
        return systemone.post(self, address, self.routed(data), timeout, cancellable, prepare)

    def _imagers(self, timeout, cancellable):
        return [model for model in self._listed(lambda: self._address('/models'), 'data', 'id', timeout, cancellable)
                if makes_images(model)]

    def list_image_models(self, timeout=10, cancellable=None):
        return [dict(tag(model), **describe_image(model)) for model in self._imagers(timeout, cancellable)]

    def generate_image(self, model, prompt, options, references=None, timeout=300, cancellable=None):
        """Ask an image model for images of `prompt`; returns the server's answer as it came."""
        # Which API a model is asked through is known only from the list.
        if route(find(self._imagers(timeout, cancellable), 'id', model)) == 'chat':
            config = imaging.chosen(options, ('aspect_ratio',))
            body, endpoint = imaging.chat_body(model, prompt, references), '/chat/completions'
            if config:
                body['image_config'] = config
        elif references:
            # Edits take the images as JSON where each is a data URL, and always answer in base64.
            body = {'model': model, 'prompt': prompt, **imaging.chosen(options, ('n', 'aspect_ratio')),
                    'images': [{'image_url': url} for url in imaging.urls(references)]}
            endpoint = '/images/edits'
        else:
            body = {'model': model, 'prompt': prompt, 'response_format': 'b64_json',
                    **imaging.chosen(options, ('n', 'aspect_ratio'))}
            endpoint = '/images/generations'
        return imaging.post(self, lambda: self._address(endpoint), self.routed(body), timeout, cancellable)

    def list_models(self, timeout=10, cancellable=None):
        return [tag(model) for model in self._models(timeout, cancellable)]

    def list_embedding_models(self, timeout=10, cancellable=None):
        return [dict(tag(model), **({'context_length': context(model)} if context(model) else {}))
                for model in self._embedders(timeout, cancellable)]

    def model_tag(self, name, timeout=10, cancellable=None):
        return (named(self.list_embedding_models(timeout, cancellable), name)
                or named(self.list_models(timeout, cancellable), name))

    def embedding_context(self, name, timeout=10, cancellable=None):
        return context(find(self._embedders(timeout, cancellable), 'id', name))

    def show_model(self, name, timeout=10, cancellable=None):
        # The list has no entry for one model, so the whole list is read again.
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

    def account(self, timeout=10, cancellable=None):
        """The account's credit: what is left and what was spent. The gateway says nothing of the key alone."""
        credit = self.transport.request(lambda: self._address('/credits'), None, 'GET', timeout, cancellable,
                                        **self._hooks())
        return HostAccount(AccountFigures(spent=stated(credit.get('total_used')), left=stated(credit.get('balance'))))

    def probe(self, cancellable=None):
        # The model list is public, so only this shows the key was accepted.
        self.transport.request(lambda: self._address('/credits'), None, 'GET', 10, cancellable, **self._hooks())
        return super().probe(cancellable)
