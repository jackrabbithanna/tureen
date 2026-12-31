"""A decision as a run of the engine: the request a form or a `decide` call fills in, the kind that answers it,
and a run read back from its events; no widgets."""
from gettext import gettext as _
import base64
import copy
import json
import uuid
from dataclasses import dataclass, replace
from typing import Any, Optional

import jsonschema
from gi.repository import Gio

from .artifact_ids import ArtifactError, artifact_url, parse_artifact_url
from .decision import InvalidQuestions, check_request, parse_questions, parse_result, questions_object
from .engine import events as ev
from .engine import reader as rd
from .engine import records as rec
from .engine.run import RunKind, Stopped
from .image_convert import in_formats
from .providers import RequestCancelled, validate_url
from .records import DecisionSettings, ModelTarget
from .structured import parse_json
from .tools.tureen import DECIDE

TOOL = 'decide'
# A decision run gives one result, the first of its kind in the run.
HANDLE = 'decision#1'


@dataclass
class Prepared:
    """A request that can be sent: its host's connection, what it asks, and how the host takes images."""
    connection: Any
    settings: DecisionSettings
    questions: list
    # What is sent: the text as entered, or the JSON it holds.
    state: Any
    images: list
    # The image formats the host takes, by name; empty where it reads whatever it is sent.
    formats: tuple = ()


def read_state(text, mode):
    """What is sent as the state: the text as entered, or the JSON it holds."""
    if mode != 'json':
        return text
    try:
        return parse_json(text)
    except (ValueError, RecursionError) as exc:
        raise ValueError(_('The state is not valid JSON: {0}').format(exc)) from exc


def prepare(context, host, settings, text, images=(), entry=None):
    """A request ready to send, or ValueError saying what has to change first.

    `host` is the host record `settings.target` names, and `entry` the model's
    entry in that host's list of decision models.
    """
    target = settings.target
    if host is None or target is None or target.host_id != host['id']:
        raise ValueError(_('Select an available model before sending.'))
    connection = context.connection(host)
    capabilities = connection.decision_capabilities(entry)
    reason = check_request((), (), capabilities)
    if reason:
        raise ValueError(reason)
    if not target.model:
        raise ValueError(_('Select an available model before sending.'))
    questions = parse_questions(settings.questions)
    reason = check_request(questions, images, capabilities)
    if reason:
        raise ValueError(reason)
    state = read_state(text, settings.state_mode)
    resolved = replace(settings, questions=questions_object(questions), target=ModelTarget(
        host['id'], validate_url(host['hostname']), target.model, host.get('name')))
    return Prepared(connection, resolved, questions, state, copy.deepcopy(list(images)),
                    capabilities.decision_image_formats)


def decision_models(app, connection, cancel=None):
    """The host's list of decision models, as the catalogue `app.services.catalog` has it; None when it cannot be
    had. Asks the host when the list is not cached (the catalogue keeps it a minute)."""
    try:
        listed = app.services.catalog.request_decision_models(connection, cancel).result()
    except Exception:
        return None
    return [entry for entry in listed if isinstance(entry, dict)] if isinstance(listed, list) else None


def model_entry(app, connection, model, cancel=None, listed=None):
    """The model's entry in the host's list of decision models (`listed`, else `decision_models`); None if unknown,
    or when the list cannot be had."""
    listed = decision_models(app, connection, cancel) if listed is None else listed
    return next((entry for entry in listed or () if entry.get('name') == model), None)


@dataclass
class Decided:
    """What a host answered a decision: its answer as it came (`raw`), read (`result`, a `decision.Result`), and the
    tokens it used as one usage entry (None when it reported none)."""
    raw: Any
    result: Any
    usage: Optional[dict]


def send(app, prepared, model, cancellable, ready=None):
    """Ask the host of `prepared` (`prepare`) to decide with `model`: the `Decided`. The images are made the formats
    the host takes first; then `ready()` is called, when given, before anything reaches the host; the model is
    reserved while it is asked (`ModelUseRegistry.using`, ValueError when it is not free). Raises RequestCancelled
    when `cancellable` is set off, and the host's or the reading's error otherwise. The decision kind and the
    `decide` tool both send through here."""
    connection = prepared.connection
    images = prepared.images
    if images and prepared.formats:
        try:
            images = in_formats(images, prepared.formats)
        except Exception:
            pass  # sent as they are; the server says what it does not take
    if ready is not None:
        ready()
    with app.services.models.using(connection, model):
        raw = connection.decide(model, prepared.state, questions_object(prepared.questions), images=images or None,
                                cancellable=cancellable)
    result = parse_result(raw, prepared.questions)
    counted = (result.input_tokens, result.output_tokens) != (None, None)
    usage = ev.token_usage(connection.kind, result.model or model, result.input_tokens,
                           result.output_tokens) if counted else None
    return Decided(raw, result, usage)


# The request.

def session_title(state, mode, questions):
    """The first line of the state, or all of a JSON state on one line; the question names when there is none."""
    words = ' '.join(state.split()) if mode == 'json' else next(iter(state.strip().splitlines()), '')
    return (words or ', '.join(questions))[:60] or 'Decision'


def request_record(settings):
    """The request record of a decision: its target, its questions, and how its state is read."""
    target = settings.target
    return rec.request_record('decision', target=rec.target(target.host_id, target.model),
                              questions=copy.deepcopy(settings.questions), state_mode=settings.state_mode)


def request_message(text, attachments=(), context_id=None, message_id=None, draft=None, project_id=None):
    """The message that starts a decision: its state as text, then each attachment, an artifact's
    (id, media type), by its URL. `draft` is the (id, revision) of the draft it was written in,
    `project_id` the project the session it makes is put in."""
    parts = [rec.text_part(text)] if text else []
    parts += [rec.url_part(artifact_url(artifact_id), media_type) for artifact_id, media_type in attachments]
    return rec.message(message_id or str(uuid.uuid4()), rec.ROLE_USER, parts, context_id=context_id,
                       metadata=rec.start_metadata(draft, project_id=project_id))


def send_params(settings, text, attachments=(), context_id=None, draft=None, project_id=None):
    """`SendMessage` params that start a decision in the session `context_id`, or in a new one; the run consumes
    the draft (id, revision) `draft` names."""
    return rec.send_params(request_message(text, attachments, context_id, draft=draft, project_id=project_id),
                           request_record(settings))


def questions_from_decide(questions):
    """A `decide` call's questions in the form `decision.parse_questions` reads: `criteria` is what is asked,
    `options` a choice's names and what each means, `levels` a score's levels in order."""
    made = {}
    for name, question in questions.items():
        item: dict = {'type': question['type']}
        if 'criteria' in question:
            item['instructions'] = question['criteria']
        if question['type'] == 'choice':
            item['criteria'] = {option['name']: option.get('description') for option in question.get('options', [])}
        elif question['type'] == 'score':
            item['criteria'] = list(question.get('levels', []))
        made[name] = item
    return made


def request_from_decide(arguments, target=None, resolve=None, context_id=None):
    """The `SendMessage` params a `decide` tool call starts a decision with.

    `target` is the (host id, model) its role or model was resolved to; without one, its `model` names them as
    `{"host", "name"}`. `resolve` turns an image's handle (`{"ref": "image#2"}`) into an artifact's
    (id, media type). Arguments the schema or the questions refuse raise `records.InvalidRequest`.
    """
    try:
        jsonschema.validate(arguments, DECIDE)
    except jsonschema.ValidationError as exc:
        raise rec.InvalidRequest(f'decide: {exc.message}', tuple(exc.absolute_path)) from None
    if target is None:
        model = arguments.get('model')
        if not (isinstance(model, dict) and isinstance(model.get('host'), str) and isinstance(model.get('name'), str)):
            raise rec.InvalidRequest('model: a decide call names its model, or is resolved to one', ('model',))
        target = (model['host'], model['name'])
    questions = questions_from_decide(arguments['questions'])
    try:
        parse_questions(questions)
    except InvalidQuestions as exc:
        raise rec.InvalidRequest(f'questions: {exc}', ('questions',)) from None
    images = arguments.get('images', [])
    if images and resolve is None:
        raise rec.InvalidRequest('images: no handle can be resolved here', ('images',))
    attachments = [resolve(image['ref']) for image in images]
    settings = DecisionSettings(ModelTarget(target[0], model=target[1]), questions, 'text')
    return send_params(settings, arguments['state'], attachments, context_id)


# The run.

class DecisionKind(RunKind):
    """One question form, one answer: the state and its images are sent to the host as one `decide` tool call.

    Constructed with the application's context, for its hosts, providers, model claims and artifacts.
    """
    name = 'decision'
    pausable = False  # it never reaches a safe point: a pause is refused

    def __init__(self, context):
        self.app = context

    def check(self, record):
        try:
            parse_questions(record['questions'])
        except InvalidQuestions as exc:
            raise rec.InvalidRequest(f'questions: {exc}', ('questions',)) from None

    def title(self, record, message):
        text = ''.join(part['text'] for part in message.get('parts', []) if 'text' in part)
        return session_title(text, record.get('stateMode', 'text'), record.get('questions') or {})

    def run(self, context):
        """The model is counted in use from here until the run ends, however it ends."""
        host = self.app.storage.get_host(context.request['target']['hostId'])
        if host is None:
            return context.fail(_('Select an available model before sending.'))
        refused = context.led(host, context.request['target']['model'])  # before the host is asked anything
        if refused is not None:
            return context.fail(refused)
        connection = self.app.connection(host)
        claim = self.app.services.models.claim(connection, context.request['target']['model'])
        try:
            return self._run(context, host, connection)
        finally:
            claim.release()

    def _run(self, context, host, connection):
        app, record = self.app, context.request
        target = record['target']
        parts = (context.message or {}).get('parts', [])
        text = ''.join(part['text'] for part in parts if 'text' in part)
        try:
            images = [base64.b64encode(context.read_artifact(parse_artifact_url(part['url']))[0]).decode('ascii')
                      for part in parts if 'url' in part]
        except (KeyError, ValueError):
            return context.fail(_('Error occurred.'), 'artifact')
        settings = DecisionSettings(ModelTarget(host['id'], model=target['model']), record['questions'],
                                    record.get('stateMode', 'text'))
        try:
            prepared = prepare(app, host, settings, text, images, self._entry(connection, target['model'], context))
        except ValueError as exc:
            return context.fail(str(exc))
        call = context.tool_call(TOOL, {'questions': questions_object(prepared.questions)})
        cancellable = Gio.Cancellable()

        def ready():
            # A stop while the images were made ends the run cancelled, before anything reaches the host.
            context.check()
            context.on_cancel(cancellable)
        try:
            decided = send(app, prepared, target['model'], cancellable, ready)
        except Stopped:
            raise  # stopped while the images were made (`ready`): the run ends cancelled, as the engine stops it
        except RequestCancelled as exc:
            context.check()
            return context.fail(str(exc) or _('Stopped'), 'cancelled')
        except Exception as exc:
            return context.fail(str(exc) or _('Error occurred.'))
        context.tool_result(call, json.dumps(decided.raw, ensure_ascii=False))
        usage = [decided.usage] if decided.usage else None
        cost = decided.result.cost
        metadata = ev.figures(cost=ev.cost(cost)) if cost is not None else None
        return context.finish([context.artifact([rec.data_part(decided.raw)], name=HANDLE)], usage=usage,
                              metadata=metadata)

    def _entry(self, connection, model, context):
        """The model's entry in the host's list of decision models, as the catalogue has it; None if unknown."""
        cancel = Gio.Cancellable()
        context.on_cancel(cancel)
        return model_entry(self.app, connection, model, cancel)


# A run, read back from its events.

# A refused run is shown failed, its refusal as its error.
STATUS = {rd.FINISHED_STATE: 'done', rd.FAILED: 'failed', rd.CANCELLED: 'cancelled', rd.REJECTED: 'failed'}


def run_from_tree(tree, position):
    """A decision run as its view and its export show it, from a reader's tree of the run.

    Its images are the ids of the artifacts sent with it; its `result` the host's answer, decoded.
    """
    fields = tree['fields']
    record = fields.get('request') or {}
    stretch = rd.find(tree, rd.STRETCH)
    asked: dict = (rd.find(stretch, rd.MESSAGE, role='user') or {}).get('fields', {})
    call: dict = (rd.find(stretch, rd.TOOL_CALL, name=TOOL) or {}).get('fields', {})
    status = STATUS.get(fields['state'], 'running')
    if (status == 'failed' and fields.get('code') == 'interrupted') or fields.get('truncated'):
        status = 'interrupted'
    result = None
    if call.get('state') == rd.CALL_ANSWERED and status == 'done':
        try:
            result = json.loads(call['result'])
        except (TypeError, ValueError):
            result = call['result']
    target = record.get('target') or {}
    return dict(id=fields['taskId'], position=position, status=status, state=asked.get('text', ''),
                state_mode=record.get('stateMode', 'text'), questions=copy.deepcopy(record.get('questions') or {}),
                target=dict(host_id=target.get('hostId'), model=target.get('model')),
                images=list(asked.get('artifacts') or []), result=result,
                error=fields.get('error') if status == 'failed' else None,
                messages=[message.get('id') for message in (stretch['fields'].get('given') or [])] if stretch else [])


def snapshot(session, runs, read_artifact, host_name=lambda host_id: None):
    """What export writes of a decision session: its title, its last questions, and each run in order with its
    images as base64. `runs` are the session's runs as `read_session` gives them."""
    made = []
    for position, reader in enumerate(rd.SessionReader.fold(runs)):
        run = run_from_tree(reader.tree(), position)
        images = []
        for artifact_id in run['images']:
            try:
                images.append(base64.b64encode(read_artifact(artifact_id)).decode('ascii'))
            except (KeyError, OSError, ArtifactError):
                continue  # a file that is gone: the run is written without it
        run['images'] = images
        run['target']['host_name'] = host_name(run['target']['host_id'])
        del run['messages']
        made.append(run)
    last = made[-1] if made else {}
    options = dict(questions=copy.deepcopy(last.get('questions', {})), state_mode=last.get('state_mode', 'text'))
    return dict(id=session['id'], title=session['title'], kind=session['kind'], created_at=session['created_at'],
                updated_at=session['updated_at'], options=options, messages=[], runs=made)
