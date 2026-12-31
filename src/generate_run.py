"""A single response on the engine: one prompt, and its images, sent to one model's raw generate with no
history, tools or sources, its reply streamed with its reasoning and ended with the figures a chat's reply has.
A reply of reasoning alone cut off at its length fails the run in words, with the code `length`
(`chat_run.cut_reasoning`).

The request record is `records.KINDS['generate']`: its target, system prompt, thinking, options, format, keep
alive and log probabilities. A host that offers no raw generate refuses it in the words the tab has always used.
The tab that sends it keeps nothing: it deletes the session when it closes or is replaced (`GenerateTab`).
"""
from gettext import gettext as _
import base64
import copy
import json
import time
import uuid

from dataclasses import replace

from gi.repository import Gio

from .artifact_ids import artifact_url, parse_artifact_url
from .chat_run import (COMPLETE, EDITOR, FAILED, HANDLE, STOPPED, _editor_of, _piece, _Reply, _usage, chat_title,
                       check_target, cut_reasoning, cut_reasoning_words, record_target, target_of, with_sizes)
from .engine import events as ev
from .engine import records as rec
from .engine.run import RunKind
from .providers import ProviderError, RequestCancelled, failure_code
from .records import METRIC_KEYS, RequestSettings, ViewState, WireOptions
from .sending import unavailable
from .structured import validate_response


def request_record(settings):
    """The request record of a single response: its target and what `settings` (a RequestSettings) sends, and
    the panel's state as `editor`, as a chat's (whether its statistics are shown, among it). Tools and sources
    are not offered, so neither is kept."""
    wire, target = settings.wire, settings.target
    view = replace(settings.view, tools_enabled=False, tools_text='', knowledge={}, query_override='')
    return rec.request_record(
        'generate', target=record_target(target), system=wire.system or None,
        thinking=wire.thinking, options=copy.deepcopy(wire.options) or None, format=copy.deepcopy(wire.format),
        keep_alive=wire.keep_alive, logprobs=True if wire.logprobs else None,
        top_logprobs=wire.top_logprobs if wire.logprobs else None, editor=_editor_of(view, replace(wire, tools=None)))


def settings_from_record(record):
    """The RequestSettings a record sends, and the panel's state it keeps."""
    wire = WireOptions(options=copy.deepcopy(record.get('options') or {}), system=record.get('system'),
                       thinking=record.get('thinking'), format=copy.deepcopy(record.get('format')),
                       keep_alive=record.get('keepAlive'), logprobs=bool(record.get('logprobs')),
                       top_logprobs=record.get('topLogprobs'))
    editor = record.get('editor') or {}
    kept = {name: copy.deepcopy(editor[key]) for key, name in EDITOR.items() if key in editor}
    if isinstance(wire.format, dict) and 'schema_text' not in kept:
        kept['schema_text'] = json.dumps(wire.format, indent=2, ensure_ascii=False)
    return RequestSettings(target=target_of(record), wire=wire, view=ViewState(**kept), endpoint='generate')


def send_params(settings, prompt, attachments=(), context_id=None):
    """`SendMessage` params that start a single response in the session `context_id`, or in a new one: the
    prompt, then each attachment, an artifact's (id, media type), by its URL. The session is the tab's, to hold
    its responses while it is open; no response reads another."""
    parts = [rec.text_part(prompt)] if prompt else []
    parts += [rec.url_part(artifact_url(artifact_id), media_type) for artifact_id, media_type in attachments]
    message = rec.message(str(uuid.uuid4()), rec.ROLE_USER, parts, context_id=context_id)
    return rec.send_params(message, request_record(settings))


class GenerateKind(RunKind):
    """One prompt to one model's raw generate. It takes no message while it works and asks nothing.

    Constructed with the application's context, for its hosts, providers, model claims and catalogue."""
    name = 'generate'
    steerable = False
    pausable = False

    def __init__(self, context):
        self.app = context

    def title(self, record, message):
        return chat_title(''.join(part['text'] for part in message.get('parts', []) if 'text' in part))

    def run(self, context):
        """The model is counted in use from here until the run ends, however it ends."""
        claim = None
        try:
            target = context.request['target']
            host = self.app.storage.get_host(target['hostId'])
            if host is not None:
                try:
                    claim = self.app.services.models.claim(self.app.connection(host), target['model'])
                except ValueError:
                    claim = None  # an address that is no address: the checks say so
            return self._run(context)
        finally:
            if claim is not None:
                claim.release()

    def _run(self, context):
        record = context.request
        wire = settings_from_record(record).wire
        not_asked = ev.tureen_metadata(asked=False)
        context.spent(None, not_asked)  # a stop before the host is asked says so
        cancel = Gio.Cancellable()
        context.on_cancel(cancel)
        parts = (context.message or {}).get('parts', [])
        urls = [part['url'] for part in parts if 'url' in part]
        try:
            _host, connection, _sees, details = check_target(self.app, record['target'], wire, bool(urls), cancel,
                                                             led=context.led)
            reason = unavailable(connection.capabilities, self.name)
            if reason:
                raise ValueError(reason)
            images = [base64.b64encode(context.read_artifact(parse_artifact_url(url))[0]).decode('ascii')
                      for url in urls]
        except RequestCancelled:
            context.check()
            return context.fail(_('Stopped'), 'cancelled', metadata=not_asked)
        except KeyError:
            return context.fail(_('Error occurred.'), 'artifact', metadata=not_asked)
        except (ValueError, ProviderError) as exc:
            return context.fail(str(exc) or _('Error occurred.'), metadata=not_asked)
        wire, _sizes = with_sizes(self.app, connection, record['target']['model'], details, wire, cancel=cancel)
        prompt = ''.join(part['text'] for part in parts if 'text' in part)
        # The host is asked from here: a stop before it says anything closes the run with how long it was asked.
        asked_at = time.monotonic()
        context.spent(None, lambda: ev.tureen_metadata(asked=True, elapsedSeconds=time.monotonic() - asked_at))
        return self._ask(context, connection, record['target']['model'], prompt, images, wire, cancel)

    def _ask(self, context, connection, model, prompt, images, wire, cancel):
        reply = _Reply(context, wire, {})  # no maker: a single response has no later turn, and keeps no part
        try:
            if cancel.is_cancelled():
                raise RequestCancelled()
            with self.app.services.models.using(connection, model):
                for chunk in connection.generate(model=model, **wire.provider_args(), prompt=prompt,
                                                 system=wire.system, images=images, cancellable=cancel):
                    piece = _piece(chunk)  # taken before a stop is looked at, as a chat's
                    if chunk.get('done'):
                        done = chunk
                        break
                    reply.write(*piece)
                    if cancel.is_cancelled():
                        raise RequestCancelled()
                else:
                    raise ProviderError(_('Response ended before completion.'))
        except RequestCancelled:
            context.check()
            reply.end(STOPPED)
            return context.cancelled()
        except Exception as exc:
            context.check()
            error = str(exc) or _('Error occurred.')
            reply.end(FAILED, error=error)
            return context.fail(error, failure_code(exc))
        metrics = {key: done[key] for key in METRIC_KEYS if key in done}
        usage = _usage(connection.kind, model, metrics)
        figures = ev.figures(first_token_seconds=reply.first, elapsed_seconds=time.monotonic() - reply.started,
                             done_reason=done.get('done_reason'))
        context.spent([usage] if usage else None, figures)
        with context.holding():
            reply.write(*piece)
            # Reasoning alone, cut off at its length: the response fails at once, in words (`chat_run.cut_reasoning`).
            cutting = cut_reasoning(reply, done)
            if cutting is not None:
                failure = cut_reasoning_words((wire.options or {}).get('num_predict'), cutting)
                reply.end(FAILED, error=failure, metrics=metrics or None, doneReason=done.get('done_reason'))
                return context.fail(failure, 'length', usage=[usage] if usage else None, metadata=figures)
            validation = None
            if wire.format is not None:
                try:
                    validation = validate_response(reply.text, wire.format, COMPLETE)
                except Exception as exc:
                    validation = {'status': 'incomplete', 'error': str(exc)}
            reply.end(COMPLETE, metrics=metrics or None, doneReason=done.get('done_reason'), validation=validation)
        with context.keeping():
            return context.finish([context.artifact([rec.text_part(reply.text)], name=f'{HANDLE}#1')],
                                  usage=[usage] if usage else None, metadata=figures)
