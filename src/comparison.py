"""Fresh-prompt comparison preparation and independent target lifecycles."""
from gettext import gettext as _
import copy
import uuid
from dataclasses import dataclass, field
from gi.repository import Gio, GLib
from .providers import ProviderError, RequestCancelled, supports, validate_url
from .knowledge import augmented_messages, validate_rag
from dataclasses import replace
from .context import estimate_context
from .records import ModelTarget
from .session import RequestState, ChatStrategy
from .request_runner import RequestRunner


@dataclass
class ComparisonRun:
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    cancellable: Gio.Cancellable = field(default_factory=Gio.Cancellable)
    states: dict = field(default_factory=dict)
    pending: set = field(default_factory=set)
    # ((host_id, model), claim) for each target, held from the start of the run until that target ends.
    claims: list = field(default_factory=list)

    def __post_init__(self):
        self.cancellable.connect(lambda *args: [state.cancellable.cancel() for state in list(self.states.values())])


def prepare_run(context, active, prompt, images, settings, targets, draft_id, revision):
    """`settings` is the RequestSettings every target shares; each gets its own target."""
    settings, images, targets = copy.deepcopy((settings, images, targets))
    wire, knowledge = settings.wire, settings.view.knowledge
    if not 2 <= len(targets) <= 4:
        raise ValueError(_('Choose two to four targets.'))
    identities = [(t['host_id'], t['model']) for t in targets]
    if len(set(identities)) != len(identities):
        raise ValueError(_('Each target must use a different host and model pair.'))
    resolved = []
    for target in targets:
        if active.cancellable.is_cancelled():
            raise RequestCancelled()
        host = context.storage.get_host(target['host_id'])
        if host is None or not target['model']:
            raise ValueError(_('Select an available model before sending.'))
        connection = context.connection(host)
        models = dict(context.services.catalog.models(connection, active.cancellable))
        if target['model'] not in models:
            raise ValueError(_('Selected model is no longer available.'))
        details = models[target['model']]
        if details is None:
            try:
                details = context.services.catalog.details(connection, target['model'], active.cancellable)
            except RequestCancelled:
                raise
            except ProviderError:
                details = None
        caps = details.get('capabilities') if details else None
        if caps is not None:
            if 'embedding' in caps and 'completion' not in caps:
                raise ValueError(_('Embedding models cannot generate comparisons.'))
            if 'decision' in caps and 'completion' not in caps:
                raise ValueError(_('Decision models cannot generate text.'))
            if wire.thinking not in (None, False) and 'thinking' not in caps:
                raise ValueError(_('Every target must support the selected thinking option.'))
        # Asked apart from the list: some servers report capabilities one by one.
        if images and supports(details, 'vision') is False:
            raise ValueError(_('Every target must support the shared images.'))
        connection.check(wire, host, target['model'], details)
        family = (details or {}).get('details', {}).get('family', '').replace('-', '').lower()
        if family == 'gptoss' and wire.thinking not in (None, 'low', 'medium', 'high'):
            raise ValueError(_('The selected thinking level is incompatible with a target.'))
        levels = (details or {}).get('thinking_levels')
        if levels is not None and wire.thinking is not None and wire.thinking not in levels:
            raise ValueError(_('The selected thinking level is incompatible with a target.'))
        resolved.append((target, host, connection, supports(details, 'vision') is True))
    retrieval = None
    if knowledge.get('enabled'):
        validate_rag(knowledge)
        retrieval = copy.deepcopy(context.knowledge.retrieve(knowledge, settings.view.query_override or prompt, active.cancellable))
    messages = [{'role': 'user', 'content': prompt}]
    if images:
        messages[0]['images'] = copy.deepcopy(images)
    if wire.system:
        messages.insert(0, {'role': 'system', 'content': wire.system})
    sent = augmented_messages(messages, retrieval)
    # Retrieved images go only to the targets that see them.
    pictures = context.knowledge.hit_images(retrieval) if retrieval else []
    seeing = augmented_messages(messages, retrieval, pictures) if pictures else sent
    run = dict(id=active.id, prompt=prompt, images=images, settings=settings.to_stored(), retrieval=retrieval,
               message_uid=str(uuid.uuid4()), targets=[], draft_id=draft_id, draft_revision=revision)
    for target, host, connection, sees in resolved:
        id = str(uuid.uuid4())
        request = seeing if sees else sent
        effective = replace(settings, endpoint='chat', target=ModelTarget(
            host['id'], validate_url(host['hostname']), target['model'], host.get('name')))
        state = RequestState(effective, prompt, images, messages=copy.deepcopy(request), connection=connection, retrieval=copy.deepcopy(retrieval))
        state.metadata['retrieval'] = copy.deepcopy(retrieval)
        state.metadata['context_estimate'] = estimate_context(messages, wire, retrieval)
        active.states[id] = state
        run['targets'].append(dict(id=id, settings=effective.to_stored(), request=dict(
            messages=copy.deepcopy(request), model=target['model'], **copy.deepcopy(wire.provider_args()))))
    if active.cancellable.is_cancelled():
        raise RequestCancelled()
    active.pending = set(active.states)
    return run


class ComparisonController:
    """A tab's comparison: one run at a time, checked, saved, sent to every target, and saved again; no widgets.

    Every callback is called on the main context. `changed` follows each change
    of `request`; `started` is called with the stored run once it is saved;
    `chunk(id, content, thinking, logprobs)` as a target streams;
    `target_finished(id, state)` once a target's end is saved, and `finished`
    with the run once every target's end is; `failed(error)` when the run is
    refused before anything is saved. A run stopped before it is saved ends
    with `changed` alone.
    """
    def __init__(self, context, changed=lambda: None, started=lambda run: None,
                 chunk=lambda id, content, thinking, logprobs: None, target_finished=lambda id, state: None,
                 finished=lambda run: None, failed=lambda error: None):
        self.context = context
        self.storage = context.storage
        self.changed, self.started, self.chunk = changed, started, chunk
        self.target_finished, self.finished, self.failed = target_finished, finished, failed
        # The run in flight, from `start` until every target's end is saved; its targets' models are claimed meanwhile.
        self.request = None

    def start(self, prompt, images, settings, targets, draft_id=None, draft_revision=None):
        """Send one run and return it, or None while another is in flight.

        `settings` is the RequestSettings every target shares, and `targets` the
        `host_id` and `model` of each.
        """
        if self.request is not None:
            return None
        active = ComparisonRun()
        self._claim(active, targets)
        self.request = active
        self.changed()

        def prepare():
            try:
                run = prepare_run(self.context, active, prompt, images, settings, targets, draft_id, draft_revision)
            except Exception as exc:
                GLib.idle_add(refused, exc)
                return
            self.storage.submit(self.storage.library.create_comparison, run, on_done=lambda: self._dispatch(active, run))

        def refused(error):
            self._end(active)
            if not active.cancellable.is_cancelled():
                self.failed(error)
            self.changed()
            return False
        self.context.services.inference.submit(prepare)
        return active

    def stop(self, id=None):
        """Stop the whole run, or only the target `id`."""
        if self.request is None:
            return
        if id is None:
            self.request.cancellable.cancel()
        elif id in self.request.states:
            self.request.states[id].cancellable.cancel()

    def _claim(self, active, targets):
        """Claim each target's model. A target whose host is gone or unusable is left to `prepare_run` to refuse."""
        for target in targets:
            host = self.storage.get_host(target['host_id'])
            if host is None or not target['model']:
                continue
            try:
                claim = self.context.services.models.claim(host, target['model'])
            except ValueError:
                continue
            active.claims.append(((target['host_id'], target['model']), claim))

    def _release(self, active, target=None):
        """Release the claim of one target, a ModelTarget, or of every target."""
        for identity, claim in active.claims:
            if target is None or identity == (target.host_id, target.model):
                claim.release()

    def _end(self, active):
        self._release(active)
        if self.request is active:
            self.request = None

    def _dispatch(self, active, run):
        self.started(run)
        for id, state in active.states.items():
            def work(id=id, state=state):
                self.storage.submit(self.storage.library.start_comparison_target, id)
                RequestRunner(self.context.services).run(ChatStrategy(self.storage), state,
                    lambda *parts: self.chunk(id, *parts), lambda status, error: finished(id, state, status, error))
            self.context.services.inference.submit(work)

        def finished(id, state, status, error):
            state.finish(status, error)
            message = dict(uid=id, role='assistant', model=state.settings.target.model, content=state.content,
                thinking_content=state.thinking, api_details=state.api_details(), response_metadata=state.metadata)
            def saved():
                active.pending.discard(id)
                self._release(active, state.settings.target)
                self.target_finished(id, state)
                if not active.pending:
                    self._end(active)
                    self.finished(run)
                    self.changed()
            self.storage.submit(self.storage.library.finish_comparison_target, id, copy.deepcopy(message), on_done=saved)
