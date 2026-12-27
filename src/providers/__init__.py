"""Model providers and the transport they share.

What asks no host and holds no key (the capabilities, the checks of an address, the transport's errors) is loaded
with the package; the provider classes and their registry only when first named, so that the window, which reaches
hosts through the engine's calls alone, never loads them."""
import importlib
from typing import TYPE_CHECKING, Any

from .base import (LOCAL_SERVER, SEARCHES_LEFT, WEB_SEARCH, Capabilities, Provider, carried_for, decision_capabilities,
                   function_tools, generates, host_search, keeps_key, on_this_machine, sent_speed, sent_verbosity, supports,
                   takes_fast, takes_verbosity, thinking_values)
from .transport import (REFUSAL, Declined, ProviderError, RequestCancelled, Transport, failure_code, public_url,
                        too_long, validate_url)

if TYPE_CHECKING:
    from .anthropic import AnthropicProvider
    from .gemini import GeminiProvider
    from .inference_manager import InferenceManagerProvider
    from .lmstudio import LMStudioProvider
    from .ollama import CLOUD_URL, OllamaCloudProvider, OllamaProvider
    from .openai import OpenAICompatibleProvider
    from .openai_platform import OpenAIProvider
    from .openrouter import OpenRouterProvider
    from .registry import PROVIDERS, ProviderRegistry, capabilities, provider_class
    from .vercel import VercelProvider

# Each name loaded when first asked, and the module it is in.
LAZY = {'AnthropicProvider': 'anthropic', 'GeminiProvider': 'gemini',
        'InferenceManagerProvider': 'inference_manager', 'LMStudioProvider': 'lmstudio', 'CLOUD_URL': 'ollama',
        'OllamaCloudProvider': 'ollama', 'OllamaProvider': 'ollama', 'OpenAICompatibleProvider': 'openai',
        'OpenAIProvider': 'openai_platform', 'OpenRouterProvider': 'openrouter', 'PROVIDERS': 'registry',
        'ProviderRegistry': 'registry', 'capabilities': 'registry', 'provider_class': 'registry',
        'VercelProvider': 'vercel'}

__all__ = [
    'AnthropicProvider', 'CLOUD_URL', 'Capabilities', 'Declined', 'GeminiProvider', 'InferenceManagerProvider',
    'LMStudioProvider', 'LOCAL_SERVER', 'OllamaCloudProvider', 'OllamaProvider', 'OpenAICompatibleProvider',
    'OpenAIProvider', 'OpenRouterProvider', 'PROVIDERS', 'Provider', 'ProviderError', 'ProviderRegistry', 'REFUSAL',
    'RequestCancelled', 'Transport', 'VercelProvider', 'capabilities', 'carried_for', 'decision_capabilities',
    'failure_code', 'function_tools', 'generates', 'host_search', 'keeps_key', 'on_this_machine', 'provider_class',
    'public_url', 'sent_speed', 'sent_verbosity', 'supports', 'takes_fast', 'takes_verbosity', 'thinking_values', 'too_long',
    'validate_url', 'SEARCHES_LEFT', 'WEB_SEARCH',
]


def __getattr__(name: str) -> Any:
    module = LAZY.get(name)
    if module is None:
        raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
    value = getattr(importlib.import_module(f'{__name__}.{module}'), name)
    globals()[name] = value
    return value
