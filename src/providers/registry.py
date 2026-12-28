"""Builds the provider for a host record."""
from gettext import gettext as _

from .anthropic import AnthropicProvider
from .chatgpt import ChatGPTProvider
from .gemini import GeminiProvider
from .ollama import OllamaCloudProvider, OllamaProvider
from .inference_manager import InferenceManagerProvider
from .lmstudio import LMStudioProvider
from .openai import OpenAICompatibleProvider
from .openai_platform import OpenAIProvider
from .openrouter import OpenRouterProvider
from .vercel import VercelProvider

PROVIDERS = {cls.kind: cls for cls in (OllamaProvider, OllamaCloudProvider, OpenAICompatibleProvider,
                                       LMStudioProvider, InferenceManagerProvider, OpenRouterProvider, VercelProvider,
                                       OpenAIProvider, AnthropicProvider, GeminiProvider, ChatGPTProvider)}


def provider_class(kind):
    try:
        return PROVIDERS[kind or 'ollama']
    except KeyError:
        raise ValueError(_('Invalid host type.')) from None


def capabilities(host):
    """Capabilities for a host record; with no host, those of a local server."""
    return provider_class(host.get('provider') if host else None).capabilities


class ProviderRegistry:
    def __init__(self, transport, credentials):
        self.transport, self.credentials = transport, credentials

    def connection(self, host):
        """Snapshot a host's destination without retrieving its secret, with its own switches (a record that names
        none has them as a new host has)."""
        return provider_class(host.get('provider'))(host['hostname'], host['id'], host.get('credential_id'),
                                                    credentials=self.credentials, transport=self.transport,
                                                    refusal_fallback=bool(host.get('refusal_fallback', True)),
                                                    cache_hour=bool(host.get('cache_hour', False)),
                                                    keep_nothing=bool(host.get('keep_nothing', False)),
                                                    no_training=bool(host.get('no_training', False)),
                                                    region=host.get('region') or None,
                                                    max_input_price=host.get('max_input_price'),
                                                    max_output_price=host.get('max_output_price'),
                                                    host_name=host.get('name') or '')

    def ollama_at(self, url):
        """An Ollama server known only by its URL, such as a stored embedding host."""
        return OllamaProvider(url, transport=self.transport)

    capabilities = staticmethod(capabilities)
