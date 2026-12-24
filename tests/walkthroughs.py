"""The nine walk-throughs of the engine protocol, built with the engine's constructors.

Each builder gives a `Walk`: the events in the order a subscriber from the start receives them (a passing event
has sequence None), the A2A changes in generation order (each stamped as the store stamps it), and what the
clients sent. Where a walk-through elides with "…", the gap is filled with what such a run would write.
Later tests replay these: the engine, the reader, the views. The tenth, `engine_tool_call` (WP-70), needs the chat's
own kind and the executor, so `test_chat_run` plays it and `all_walks`, whose players script every kind, leaves it out.
"""
import json
import uuid
from dataclasses import dataclass, field
from typing import Optional

from src.engine import events as ev
from src.engine import records as rec

AT = 1764259200.0  # 2025-11-27T16:00:00Z: when the walks happen
THREAD = '5b2e0000-0000-4000-8000-000000000001'
TASK = 'e93c0000-0000-4000-8000-000000000002'
TARGET = rec.target('a41d', 'qwen3.5:0.8b')
IMAGE_ARTIFACT = 'a1000000-0000-4000-8000-000000000003'


def ident(name):
    """A stable id for a name in a walk: the walk-throughs' short names, as the opaque strings ids are."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f'tureen-walk/{name}'))


@dataclass
class Walk:
    name: str
    request: dict
    thread_id: str = THREAD
    task_id: str = TASK
    events: list = field(default_factory=list)   # (sequence or None, event)
    changes: list = field(default_factory=list)  # stamped StreamResponse items, generation 1 first
    sent: list = field(default_factory=list)     # SendMessage params, in the order sent
    states: list = field(default_factory=list)   # (generation, state) for each change that sets one
    stretches: list = field(default_factory=list)  # (sequence of the stretch's RUN_STARTED, its runId)
    task_seen: Optional[dict] = None  # the task GetTask returns, where a walk reads one
    # Everything in the order it happened: ('event', sequence, event) and ('change', item, state).
    timeline: list = field(default_factory=list)

    # Writing.

    @property
    def sequence(self):
        return max([s for s, _e in self.events if s is not None], default=0)

    @property
    def generation(self):
        return len(self.changes)

    def stored(self, event):
        self.events.append((self.sequence + 1, event))
        self.timeline.append(('event', self.sequence, event))
        return self.sequence

    def passing(self, event):
        self.events.append((None, event))
        self.timeline.append(('event', None, event))

    def change(self, item, state=None):
        self.changes.append(rec.stamp(item, self.generation + 1, AT + self.generation))
        self.timeline.append(('change', self.changes[-1], state))
        if state is not None:
            self.states.append((self.generation, state))
        return self.generation

    def state(self, state, said=None):
        return self.change(rec.status_update(self.task_id, self.thread_id, rec.status(state, said)), state)

    def send(self, params):
        self.sent.append(params)
        return params

    # The common shapes.

    def start(self, message, request=None):
        """A client starts the run: the task is made (1) and takes the client's message (2)."""
        self.send(rec.send_params(message, request or self.request))
        self.change(rec.task_item(rec.task(self.task_id, self.thread_id, rec.status(rec.SUBMITTED), 1)),
                    rec.SUBMITTED)
        self.change(rec.message_update(self.task_id, self.thread_id, {**message, 'taskId': self.task_id}))

    def stretch(self, run_id, messages=(), tools=None, resume=None):
        """The task goes to working and a stretch opens, echoing the request."""
        self.state(rec.WORKING)
        given = ev.run_input(self.thread_id, run_id, self.task_id, self.request, messages, tools, resume)
        self.stretches.append((self.stored(ev.run_started(self.thread_id, run_id, given)), run_id))

    def finish(self, run_id, outcome=None, **fields):
        self.stored(ev.run_finished(self.thread_id, run_id, outcome or ev.success(), **fields))

    def text(self, message_id, *pieces, role='assistant', name=None, subagent=None, end=True):
        self.stored(ev.text_message_start(message_id, role, name, subagent))
        for piece in pieces:
            self.passing(ev.text_message_content(message_id, piece, subagent))
        if end:
            self.stored(ev.text_message_end(message_id, subagent))

    def call(self, call_id, name, arguments, parent=None, origin=None):
        self.stored(ev.tool_call_start(call_id, name, parent, origin=origin))
        self.passing(ev.tool_call_args(call_id, json.dumps(arguments)))
        self.stored(ev.tool_call_end(call_id))

    def artifact(self, handle, *parts):
        return self.change(rec.artifact_update(self.task_id, self.thread_id, rec.artifact(ident(handle), parts, name=handle)))

    # Reading.

    def cut(self, before_sequence):
        """The walk as far as it got when the daemon stopped just before writing `before_sequence`."""
        end = next(i for i, entry in enumerate(self.timeline) if entry[0] == 'event' and entry[1] == before_sequence)
        timeline = self.timeline[:end]
        events = [(entry[1], entry[2]) for entry in timeline if entry[0] == 'event']
        changes = [entry[1] for entry in timeline if entry[0] == 'change']
        return Walk(self.name, self.request, self.thread_id, self.task_id, events, changes, self.sent,
                    [(g, state) for g, state in self.states if g <= len(changes)],
                    [(s, run) for s, run in self.stretches if s < before_sequence], timeline=timeline)

    def stream(self):
        return [event for _sequence, event in self.events]

    def stored_events(self):
        return [(sequence, event) for sequence, event in self.events if sequence is not None]

    def after(self, last_seen):
        """What a subscriber that has seen `last_seen` receives: what follows it, as it was sent live."""
        index = next(i for i, (sequence, _e) in enumerate(self.events) if sequence == last_seen)
        return self.events[index + 1:]


def _user(text, name='u1', context=True):
    return rec.message(ident(name), rec.ROLE_USER, [rec.text_part(text)], context_id=THREAD if context else None)


def _given(message):
    return rec.user_message_from(message)


def chat_turn():
    """1. A chat turn, with thinking."""
    walk = Walk('1. A chat turn, with thinking', rec.request_record('chat', target=TARGET, thinking=True))
    asked = _user('Why is the sky blue?')
    walk.start(asked)
    walk.stretch(ident('S1'), [_given(asked)])
    walk.stored(ev.reasoning_start('r1'))
    walk.stored(ev.reasoning_message_start('r1'))
    for piece in ('The user asks', ' why the sky is blue.'):
        walk.passing(ev.reasoning_message_content('r1', piece))
    walk.stored(ev.reasoning_message_end('r1'))
    walk.stored(ev.reasoning_end('r1'))
    walk.text(ident('m1'), 'Sunlight is', ' scattered by', ' the air.')
    walk.finish(ident('S1'), usage=[ev.token_usage('ollama', 'qwen3.5:0.8b', 412, 96)],
                metadata=ev.figures(first_token_seconds=0.41, elapsed_seconds=3.2, done_reason='stop'))
    walk.artifact('text#1', rec.text_part('Sunlight is scattered by the air.'))
    walk.state(rec.COMPLETED)
    return walk


WEATHER = ev.tool('get_weather', 'The weather in a city.',
                  {'type': 'object', 'properties': {'city': {'type': 'string'}}, 'required': ['city']})


def answered_tool_call():
    """2. A chat turn whose tool call the user answers."""
    walk = Walk('2. A chat turn whose tool call the user answers',
                rec.request_record('chat', target=TARGET, tools=[WEATHER]))
    asked = _user('What is the weather in Leeds?')
    walk.start(asked)
    walk.stretch(ident('S1'), [_given(asked)], tools=[WEATHER])
    walk.text(ident('m1'), 'Let me look that up.')
    walk.call('c1', 'get_weather', {'city': 'Leeds'}, parent=ident('m1'))
    walk.finish(ident('S1'), ev.success(['c1']))
    walk.state(rec.INPUT_REQUIRED)
    result = ev.tool_message(ident('t1'), 'c1', '14°C, rain')
    walk.send(rec.send_params(rec.tool_results_message(ident('a1'), TASK, [result]), if_generation_match=walk.generation))
    walk.change(rec.message_update(TASK, THREAD, walk.sent[-1]['message']))
    walk.stretch(ident('S2'), [result], tools=[WEATHER])
    walk.stored(ev.tool_call_result(ident('t1'), 'c1', '14°C, rain'))
    walk.text(ident('m2'), 'It is 14°C in Leeds,', ' with rain.')
    walk.finish(ident('S2'))
    walk.artifact('text#1', rec.text_part('It is 14°C in Leeds, with rain.'))
    walk.state(rec.COMPLETED)
    return walk


# A question as a decision's form asks it, and an answer as a SystemOne host gives it.
QUESTIONS = {'polite': {'type': 'noul', 'instructions': 'Is the text polite?'}}
ANSWERS = {'model': 'gemma-3-4b', 'answers': {'polite': {'type': 'noul', 'noul': 0.97}},
           'usage': {'input_tokens': 120, 'output_tokens': 14, 'cost': 0.00004}}


def decision():
    """3. A decision."""
    walk = Walk('3. A decision', rec.request_record('decision', target=TARGET, questions=QUESTIONS, state_mode='text'))
    asked = _user('Thank you for your letter of the 3rd.')
    walk.start(asked)
    walk.stretch(ident('S1'), [_given(asked)])
    # Ids the run makes, as a real decision's are.
    walk.call(ident('c1'), 'decide', {'questions': QUESTIONS})
    walk.stored(ev.tool_call_result(ident('t1'), ident('c1'), json.dumps(ANSWERS)))
    walk.finish(ident('S1'), usage=[ev.token_usage('ollama', 'gemma-3-4b', 120, 14)],
                metadata=ev.figures(cost=ev.cost(0.00004)))
    walk.artifact('decision#1', rec.data_part(ANSWERS))
    walk.state(rec.COMPLETED)
    return walk


def image_generation(artifact_url):
    """4. An image generation. `artifact_url` makes the `tureen:artifact/<id>` URL of the stored image.

    As an image is made (WP-31): the settings by the names of `image_generation.OPTIONS`, the call's arguments
    the prompt and the settings as sent, and what the host answered beside its image and text on the result.
    """
    options = {'aspect_ratio': '1:1'}
    walk = Walk('4. An image generation', rec.request_record('image', target=TARGET, options=options))
    asked = _user('A lighthouse at dusk.')
    walk.start(asked)
    walk.stretch(ident('S1'), [_given(asked)])
    # Ids the run makes, as a real image's are.
    walk.call(ident('c1'), 'generate_image', {'prompt': 'A lighthouse at dusk.', 'options': options})
    url = artifact_url(IMAGE_ARTIFACT)
    walk.stored(ev.tool_call_result(ident('t1'), ident('c1'), [ev.text_part('Here is the lighthouse.'),
                                                        ev.media_part('image', url, 'image/png')],
                                    metadata=ev.tureen_metadata(extra={'usage': {'cost': 0.04}})))
    walk.finish(ident('S1'), metadata=ev.figures(cost=ev.cost(0.04)))
    walk.artifact('image#1', rec.url_part(url, 'image/png'))
    walk.state(rec.COMPLETED)
    return walk


def comparison(every_model_fails=False, provider='openrouter'):
    """5. A comparison: one model answers, the other fails. With `every_model_fails`, the run fails.

    As the comparison kind writes it (WP-32), which differs from the walk-through as written: each subagent's id
    is an opaque id, its name is its host's and its whole model's; each message starts with its first piece, so
    `ma` starts after `mb`'s piece; the answer's end carries the host's counts and why it stopped, and its
    subagent's end the answer's usage, which `provider` names (the host's type). The walk-through has
    SUBAGENT_ERROR end message `ma`, still open; AG-UI ends only the invocation, so the kind closes `ma` first.
    """
    targets = [TARGET, rec.target('b52e', 'google/gemma-3-4b-it')]
    walk = Walk('5. A comparison' + (', in which every model fails' if every_model_fails else ''),
                rec.request_record('comparison', targets=targets))
    a, b = ident('a'), ident('b')
    asked = _user('Name a blue flower.')
    walk.start(asked)
    walk.stretch(ident('S1'), [_given(asked)])
    walk.stored(ev.subagent_started(a, 'Local / qwen3.5:0.8b'))
    walk.stored(ev.subagent_started(b, 'OpenRouter / google/gemma-3-4b-it'))
    walk.stored(ev.text_message_start(ident('mb'), subagent_run_id=b))
    walk.passing(ev.text_message_content(ident('mb'), 'Cornflower.', b))
    walk.stored(ev.text_message_start(ident('ma'), subagent_run_id=a))
    walk.passing(ev.text_message_content(ident('ma'), 'The', a))
    usage = ev.token_usage(provider, 'google/gemma-3-4b-it', 9, 3)
    if every_model_fails:
        walk.stored(ev.text_message_end(ident('mb'), b))
        walk.stored(ev.subagent_error(b, 'The model stopped answering.'))
    else:
        walk.stored(ev.text_message_end(ident('mb'), b, ev.tureen_metadata(
            metrics={'prompt_eval_count': 9, 'eval_count': 3}, doneReason='stop')))
        walk.stored(ev.subagent_finished(b, ev.success(), metadata=ev.tureen_metadata(usage=usage)))
    walk.stored(ev.text_message_end(ident('ma'), a))
    walk.stored(ev.subagent_error(a, 'Connection refused'))
    if every_model_fails:
        walk.stored(ev.run_error('Every model failed.'))
        walk.state(rec.FAILED, rec.message(ident('why'), rec.ROLE_AGENT, [rec.text_part('Every model failed.')]))
        return walk
    walk.finish(ident('S1'), usage=[usage])
    walk.artifact('text#1', rec.text_part('Cornflower.'))
    walk.state(rec.COMPLETED)
    return walk


def conversation():
    """6. A model-to-model conversation, paused and resumed."""
    participants = [{'target': TARGET, 'name': 'A'}, {'target': rec.target('b52e', 'google/gemma-3-4b-it'), 'name': 'B'}]
    walk = Walk('6. A model-to-model conversation', rec.request_record('conversation', participants=participants, rounds=2))
    asked = _user('Discuss the best season.')
    walk.start(asked)
    walk.stretch(ident('S1'), [_given(asked)])
    for turn, (message_id, name, text) in enumerate((('m1', 'A', 'Spring, for the light.'),
                                                    ('m2', 'B', 'Autumn, for the colour.')), start=1):
        walk.stored(ev.step_started(f'turn-{turn}'))
        walk.text(ident(message_id), text, name=name)
        walk.stored(ev.step_finished(f'turn-{turn}'))
    walk.finish(ident('S1'), ev.interrupted([ev.interrupt('i1', ev.PAUSED)]))
    walk.state(rec.INPUT_REQUIRED, rec.message(ident('paused'), rec.ROLE_AGENT, [rec.text_part('Paused')]))
    entries = [ev.resume_entry('i1')]
    walk.send(rec.send_params(rec.resume_message(ident('go on'), TASK, entries), if_generation_match=walk.generation))
    walk.change(rec.message_update(TASK, THREAD, walk.sent[-1]['message']))
    walk.stretch(ident('S2'), resume=entries)
    for turn, (message_id, name, text) in enumerate((('m3', 'A', 'Spring, still.'), ('m4', 'B', 'Autumn, still.')),
                                                    start=3):
        walk.stored(ev.step_started(f'turn-{turn}'))
        walk.text(ident(message_id), text, name=name)
        walk.stored(ev.step_finished(f'turn-{turn}'))
    walk.finish(ident('S2'))
    walk.state(rec.COMPLETED)
    return walk


OPTIONS = [ev.permission_option('allow_once', 'Allow once', ev.ALLOW_ONCE),
           ev.permission_option('allow_run', 'Allow for this run', ev.ALLOW_ALWAYS),
           ev.permission_option('allow_prefix', 'Always allow `git push`', ev.ALLOW_ALWAYS),
           ev.permission_option('reject_once', 'No', ev.REJECT_ONCE)]


def _asked_for_approval(name):
    """The first stretch of an agent run that stops to ask whether it may push: events 1 to 7."""
    walk = Walk(name, rec.request_record('agent', folder='~/Projects/site', tools=['shell']))
    asked = _user('Publish the site.')
    walk.start(asked)
    walk.stretch(ident('S1'), [_given(asked)])
    walk.stored(ev.activity_snapshot(ident('plan'), 'checklist', {'steps': ['Check the branch', 'Push it']}))
    walk.text(ident('m1'), 'The branch is ready;', ' pushing it.')
    walk.call('c4', 'shell', {'command': 'git push origin main'}, parent=ident('m1'))
    question = ev.interrupt('i1', ev.APPROVAL, 'Run `git push origin main` in ~/Projects/site?', 'c4',
                            ev.approval_schema(OPTIONS), '2026-11-27T18:30:00Z', OPTIONS, 'network')
    walk.finish(ident('S1'), ev.interrupted([question]))
    walk.state(rec.AUTH_REQUIRED, rec.message(ident('why'), rec.ROLE_AGENT,
                                              [rec.text_part('Run `git push origin main` in ~/Projects/site?')]))
    return walk


def _resumed(walk, entries):
    walk.stretch(ident('S2'), resume=entries)
    walk.stored(ev.tool_call_result(ident('t4'), 'c4', 'Everything up-to-date'))
    walk.text(ident('m2'), 'The site is published.')
    walk.finish(ident('S2'))
    walk.artifact('text#1', rec.text_part('The site is published.'))
    walk.state(rec.COMPLETED)


def approval():
    """7. An agent run with an approval, two frontends answering: the window first, so the notification is refused."""
    walk = _asked_for_approval('7. An agent run with an approval')
    seen = walk.generation
    allow = [ev.resume_entry('i1', payload={'optionId': 'allow_once'})]
    window = walk.send(rec.send_params(rec.resume_message(ident('window'), TASK, allow), if_generation_match=seen))
    walk.change(rec.message_update(TASK, THREAD, window['message']))
    # The notification's answer was sent against the same generation; the daemon refuses it (-32010).
    walk.send(rec.send_params(rec.resume_message(ident('notification'), TASK,
                                                 [ev.resume_entry('i1', payload={'optionId': 'reject_once'})]),
                              if_generation_match=seen))
    _resumed(walk, allow)
    return walk


def late_joiner():
    """8. A frontend that joins while a reply is half written: the stored events, the text so far once, then live."""
    whole = chat_turn()
    walk = Walk('8. A frontend that joins late', whole.request, changes=whole.changes[:3], sent=whole.sent[:1],
                states=whole.states[:2], stretches=whole.stretches)
    start, opened = next((s, e) for s, e in whole.events if e['type'] == ev.TEXT_MESSAGE_START)
    message_id = opened['messageId']
    # The stored events in order, each start that has text followed by all of it in one piece (corrected with
    # WP-22: the reasoning's text was left out, which the rule for replay does not allow).
    walk.events = []
    for s, e in whole.events:
        if s is not None and s <= start:
            walk.events.append((s, e))
            if e['type'] in ev.CONTENT and e is not opened:
                piece, key = ev.CONTENT[e['type']]
                text = ''.join(p['delta'] for q, p in whole.events if q is None and p['type'] == piece
                               and p[key] == e[key])
                walk.events.append((None, ev.content_piece(e['type'], e[key], text)))
    walk.timeline = [('event', s, e) for s, e in walk.events]
    walk.passing(ev.text_message_content(message_id, 'Sunlight is scattered by'))  # all so far, once
    walk.passing(ev.text_message_content(message_id, ' the air.'))                 # live
    walk.stored(ev.text_message_end(message_id))
    return walk


def restart_while_waiting():
    """9. The daemon restarts while a run waits; the client reads the task, subscribes after 7, and answers."""
    walk = _asked_for_approval('9. The daemon restarts while a run waits')
    # After the restart: GetTask gives the task as it waits, at the generation the answer is sent against.
    walk.task_seen = rec.task(TASK, THREAD, walk.changes[-1]['statusUpdate']['status'], walk.generation)
    entries = [ev.resume_entry('i1', payload={'optionId': 'allow_once'})]
    sent = walk.send(rec.send_params(rec.resume_message(ident('answer'), TASK, entries), if_generation_match=walk.generation))
    walk.change(rec.message_update(TASK, THREAD, sent['message']))
    _resumed(walk, entries)
    return walk


FETCH = ev.tool('kit_network', 'Fetch a page by its address.',
                {'type': 'object', 'properties': {'url': {'type': 'string'}}, 'required': ['url'],
                 'additionalProperties': False})
# What the executor offers for a `network` call that reaches no site, by its option ids (WP-64).
TOOL_OPTIONS = [ev.permission_option('allow_once', 'Allow Once', ev.ALLOW_ONCE),
                ev.permission_option('allow_run', 'Allow for This Run', ev.ALLOW_ALWAYS),
                ev.permission_option('allow_always', 'Always Allow', ev.ALLOW_ALWAYS),
                ev.permission_option('reject_once', 'No', ev.REJECT_ONCE),
                ev.permission_option('reject_always', 'Never Allow', ev.REJECT_ALWAYS)]
FETCHED = 'kit_network ran\n{"tool":"kit_network","arguments":{"url":"https://example.org"}}'


def engine_tool_call():
    """10. A chat turn whose tool call Tureen runs, once the user allows it (WP-70): walk-through 2 with a tool of
    Tureen's switched on (`toolNames`) in place of the playground's. The executor writes the model's call, asks,
    and the stretch ends to wait; the answer's stretch runs the tool, writes its result against the call's id, and
    the model is asked again with it, all in the one run. The test tool `kit_network` stands for `fetch_url`."""
    walk = Walk('10. A chat turn whose tool call Tureen runs',
                rec.request_record('chat', target=TARGET, tool_names=['kit_network']))
    asked = _user('What does example.org say?')
    walk.start(asked)
    walk.stretch(ident('S1'), [_given(asked)], tools=[FETCH])
    walk.text(ident('m1'), 'Let me fetch it.')
    walk.call('c1', 'kit_network', {'url': 'https://example.org'}, parent=ident('m1'))
    question = ev.interrupt('i1', ev.APPROVAL, 'Allow Fetch to run?', 'c1', ev.approval_schema(TOOL_OPTIONS),
                            '2026-11-27T18:30:00Z', TOOL_OPTIONS, 'network',
                            metadata={'asker': 'executor', 'tool': 'kit_network', 'alwaysAsk': False,
                                      'source': 'kit',
                                      # What the round's results are measured by (WP-278): 4,096 tokens, as the
                                      # model's context is not known here.
                                      'resultBytes': 16384})
    walk.finish(ident('S1'), ev.interrupted([question]))
    walk.state(rec.AUTH_REQUIRED, rec.message(ident('why'), rec.ROLE_AGENT, [rec.text_part('Allow Fetch to run?')]))
    entries = [ev.resume_entry('i1', payload={'optionId': 'allow_once'})]
    sent = walk.send(rec.send_params(rec.resume_message(ident('answer'), TASK, entries), if_generation_match=walk.generation))
    walk.change(rec.message_update(TASK, THREAD, sent['message']))
    walk.stretch(ident('S2'), resume=entries, tools=[FETCH])
    walk.stored(ev.tool_call_result(ident('t1'), 'c1', FETCHED))
    walk.text(ident('m2'), 'It says hello,', ' in a page.')
    walk.finish(ident('S2'))
    walk.artifact('text#1', rec.text_part('It says hello, in a page.'))
    walk.state(rec.COMPLETED)
    return walk


def all_walks(artifact_url):
    return [chat_turn(), answered_tool_call(), decision(), image_generation(artifact_url), comparison(),
            comparison(every_model_fails=True), conversation(), approval(), late_joiner(), restart_while_waiting()]
