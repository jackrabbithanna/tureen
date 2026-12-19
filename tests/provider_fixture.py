"""Replace a provider operation for every connection, and providers that differ from Ollama."""
from dataclasses import replace
from unittest.mock import MagicMock, patch

from src.providers import LOCAL_SERVER, Capabilities, OllamaProvider


class LimitedProvider(OllamaProvider):
    """Chat with tools and nothing else, as a provider that lacks most options."""
    kind = 'limited'
    capabilities = Capabilities(tools=True)


def limited_host(storage):
    """A saved host of LimitedProvider. Call inside `patch.dict(PROVIDERS, LIMITED)`."""
    return storage.save_host('Limited', 'http://localhost:11434', provider='limited')


LIMITED = {'limited': LimitedProvider}


class OptionalKeyProvider(OllamaProvider):
    """Takes an API key but works without one, at a suggested address."""
    kind = 'optional_key'
    label = 'Optional Key Server'
    key_optional = True
    default_url = 'http://localhost:1234'
    name_example = url_example = ''


OPTIONAL_KEY = {'optional_key': OptionalKeyProvider}


class RequiredKeyProvider(OllamaProvider):
    """Needs an API key, at any address."""
    kind = 'required_key'
    label = 'Required Key Server'
    requires_key = True


# Two keyed types that can share an address. The optional one stays last.
KEYED = {'required_key': RequiredKeyProvider, **OPTIONAL_KEY}


class CarryingProvider(OllamaProvider):
    """Ollama as a type that takes back what its replies carried (`carries_reasoning`), but not past a summary."""
    kind = 'carrying'
    label = 'Carrying Server'
    capabilities = replace(LOCAL_SERVER, carries_reasoning=True)


class CarryingOnProvider(OllamaProvider):
    """As CarryingProvider, and also past a summary (`carries_past_summary`)."""
    kind = 'carrying_on'
    label = 'Carrying On Server'
    capabilities = replace(LOCAL_SERVER, carries_reasoning=True, carries_past_summary=True)


CARRYING = {'carrying': CarryingProvider, 'carrying_on': CarryingOnProvider}
# Each request a provider whose type takes nothing back was sent with a message holding `carried`: (its kind, the
# messages). The scripted chat of `provider_patch` records it and refuses the request, in every test.
CARRIED_LEAKS: list = []


# Each request a provider whose type reads no PDF was sent with a message holding `documents` (WP-253): (its kind, the
# messages), recorded and refused as `carried` is.
DOCUMENT_LEAKS: list = []


def refuse_carried(provider, messages):
    """Record and refuse a request of `messages` to `provider` that holds a key its type does not know: `carried`,
    or `documents` for a type that reads no PDF."""
    if not isinstance(messages, list):
        return
    if not provider.capabilities.documents and any(isinstance(message, dict) and 'documents' in message
                                                   for message in messages):
        DOCUMENT_LEAKS.append((provider.kind, messages))
        raise AssertionError(f'A provider of type {provider.kind} was sent `documents`')
    if provider.capabilities.carries_reasoning:
        return
    if any(isinstance(message, dict) and 'carried' in message for message in messages):
        CARRIED_LEAKS.append((provider.kind, messages))
        raise AssertionError(f'A provider of type {provider.kind} was sent `carried`')


class ReadingProvider(OllamaProvider):
    """Ollama as a type that reads a PDF (`documents`) for a model whose details say so, each page counted at 100."""
    kind = 'reading'
    label = 'Reading Server'
    capabilities = replace(LOCAL_SERVER, documents=True, page_tokens=100)

    def model_capabilities(self, details):
        reads = isinstance(details, dict) and 'documents' in (details.get('capabilities') or ())
        return replace(self.capabilities, documents=reads)


READING = {'reading': ReadingProvider}


class provider_patch:
    """Like patch.object, but the mock is called as mock(provider, *args, **kwargs).

    A call made only with keywords, as the chat strategies make, passes the
    provider as `host=`. Patches of the same operation may nest; the innermost
    one applies.
    """
    def __init__(self, name, **kwargs):
        self.mock = mock = MagicMock(name=name, **kwargs)

        def method(self, *args, **kw):
            if name == 'chat':
                refuse_carried(self, kw.get('messages', args[1] if len(args) > 1 else None))
            return mock(self, *args, **kw) if args else mock(host=self, **kw)
        self._patch = patch.object(OllamaProvider, name, method)

    def start(self):
        self._patch.start()
        return self.mock

    def stop(self):
        self._patch.stop()

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()
        return False
