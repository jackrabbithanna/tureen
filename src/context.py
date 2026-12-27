"""Advisory text estimates; never modifies an inference request."""
from gettext import gettext as _
import json
import math

from .settings_registry import DEFAULT_NEAR_FULL

# Where the size of a model's context comes from (`agent.context.Window.source`): the request's own `num_ctx`, the size a
# person gave the model, what its host says, or the size assumed where nobody says.
REQUEST, PERSON, HOST, ASSUMED = 'request', 'person', 'host', 'assumed'


# model-updates: token-estimate
def estimate_tokens(text):
    """UTF-8 bytes ÷ 4: close for English prose, low for dense text and many other languages."""
    return math.ceil(len(text.encode('utf-8')) / 4)


def estimate_context(messages, wire, retrieval=None, page_tokens=0, capacity=None, source=None,
                     near=DEFAULT_NEAR_FULL):
    """`wire` is a WireOptions; a draft estimate passes unparsed tools and schema text. A message's PDFs
    (`documents`, each with its `pages`) are counted by their pages at `page_tokens`, the host's type's figure; one
    whose text is sent in its place (`pdf_text`) by its `tokens`, where they are known.
    The texts attached to it (`texts`, `attached_text`) by the `tokens` of each.
    `capacity` is the model's context and `source` where it comes from (`agent.context.window`); without it, the
    request's own `num_ctx`, where it names one. The result holds them as `explicit_context`, whatever the source, and
    `context_source`; its `warning` says whether they reach `near` percent of it (`agent.near_full_share`), which it
    holds as `near_share` where that is not the default."""
    def tokens(value):
        if not isinstance(value, str):
            value = json.dumps(value, ensure_ascii=False) if value else ''
        return estimate_tokens(value)
    parts = dict(history=0, prompt=0, system=tokens(wire.system or ''),
                 tools_schema=tokens(wire.tools) + tokens(wire.format),
                 retrieval=sum(tokens(h.get('text', '')) for h in (retrieval or {}).get('hits', [])))
    visible = [m for m in messages if m.get('role') != 'system']
    for index, message in enumerate(visible):
        documents = sum(document['tokens'] if document.get('tokens') else page_tokens * (document.get('pages') or 1)
                        for document in message.get('documents') or ())
        texts = sum(text['tokens'] for text in message.get('texts') or ())
        parts['prompt' if index == len(visible) - 1 and message['role'] == 'user' else 'history'] += \
            tokens(message.get('content', '')) + documents + texts
        parts['history'] += tokens(message.get('thinking', message.get('thinking_content', ''))) + tokens(message.get('tool_calls'))
    options = wire.options
    reserve = max(0, options.get('num_predict') or 0)
    if not capacity:
        capacity = options.get('num_ctx') or None
        source = REQUEST if capacity else None
    total = sum(parts.values())
    return dict(parts=parts, text_tokens=total, output_allowance=reserve, explicit_context=capacity,
        context_source=source,
        warning=bool(capacity and 100 * (total + reserve) >= near * capacity),
        image_overhead_unknown=any(m.get('images') for m in messages), template_overhead_unknown=True,
        **({} if near == DEFAULT_NEAR_FULL else {'near_share': near}))


def _size_words(estimate):
    """The meter's line on the context: its size and where that comes from. An estimate kept before its source was has
    the request's own."""
    size, source = estimate['explicit_context'], estimate.get('context_source')
    if not size:
        return _('Context size uses the server default; model capacity may differ.')
    if source == PERSON:
        return _('Context size you gave this model: {0}').format(size)
    if source == HOST:
        return _('Context the host reports: {0}').format(size)
    if source == ASSUMED:
        return _('Assumed context: {0}. The host does not say; give this model its Context Size in Manage '
                 'Models.').format(size)
    return _('Explicit context: {0}').format(size)


def counted_tokens(estimate):
    """The tokens the host counted in the very request of `estimate`, before it was sent (`chat_run.counted`) or as the
    person asked (Count Exactly); None where it is an estimate alone."""
    tokens = estimate.get('counted')
    return tokens if type(tokens) is int else None


def nearly_full(estimate):
    """Whether what an estimate is of nearly fills the context: by the host's count where there is one."""
    tokens, size = counted_tokens(estimate), estimate['explicit_context']
    if tokens is None:
        return estimate['warning']
    return bool(size and 100 * (tokens + estimate['output_allowance'])
                >= estimate.get('near_share', DEFAULT_NEAR_FULL) * size)


def reached_words(estimate):
    """What a chat whose next message nearly fills the model's context says, by its estimate, to offer Compact."""
    return _('The next message would reach {0}% of the model’s context.').format(
        100 * (estimate['text_tokens'] + estimate['output_allowance']) // estimate['explicit_context'])


def full_words(estimate):
    """What an estimate that nearly fills the model's context (`nearly_full`) says of it: by the host's count where there
    is one."""
    percent = f"{estimate.get('near_share', DEFAULT_NEAR_FULL)}%"
    if counted_tokens(estimate) is not None:
        return _('Counted input and output allowance reach {percent} of this context.').format(percent=percent)
    # One that holds no share was made with the default, or before the share was a setting.
    return _('Estimated input and output allowance reach {percent} of this context.').format(percent=percent)


def describe_context(estimate):
    percent = f"{estimate.get('near_share', DEFAULT_NEAR_FULL)}%"
    tokens = counted_tokens(estimate)
    if tokens is not None:
        lines = [_('Counted by the host: {0} tokens').format(tokens),
                 _('Output allowance: {0}').format(estimate['output_allowance']), _size_words(estimate)]
        if nearly_full(estimate):
            lines.append(full_words(estimate))
        return '\n'.join(lines)
    lines = [_('Estimated text tokens: {0} (UTF-8 bytes ÷ 4)').format(estimate['text_tokens']),
        _('History: {history}; prompt: {prompt}; system: {system}; tools/schema: {tools_schema}; sources: {retrieval}').format(**estimate['parts']),
        _('Output allowance: {0}').format(estimate['output_allowance'])]
    lines.append(_size_words(estimate))
    lines.append(_('Image and chat-template overhead are unknown. This is an advisory estimate.'))
    if estimate['warning'] and estimate.get('compacts'):
        # A chat's draft, with Autocompact on (`widgets.chat_view`): what it does there, in the warning's place.
        lines.append(_('At {percent} of this context the earlier messages are compacted before the next message is sent, '
                       'where there is enough to compact.').format(percent=percent))
    elif estimate['warning']:
        lines.append(full_words(estimate))
    return '\n'.join(lines)
