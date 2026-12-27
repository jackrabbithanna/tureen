"""A run of three agents written by hand as the loop writes one (step 10, WP-262's views): a parent that starts the
sub-agents a, b and c at once and waits; c answers at once; a asks to write, so the stretch ends with its question, a
suspended with it and b at rest. `carried` goes on: the question answered, a and b announced again, the parent told
that c and then a ended, and its answer. `test_subagent_views` holds that the views read this log as they read the
same scene played through a real engine with a scripted host.

`events(task_id, session_id, carried)` gives the events, `rows(...)` them as stored rows, numbered, each start's text
as its `content`. A sub-agent's id is `<task>-a` and so on; the question's interrupt id `<task>-i`."""
from src.engine import events as ev

TARGET = {'hostId': 'a41d', 'model': 'one', 'hostName': 'Local'}
CHILD_TARGET = {'hostId': 'a41d', 'model': 'two', 'hostName': 'Local'}
REQUEST = {'kind': 'agent', 'target': TARGET, 'tools': ['kit_read', 'kit_write']}
NAMES = ('a', 'b', 'c')
QUESTION = 'Sub-agent a: Allow Note to run?'
TOLD_C = 'Sub-agent c has ended. Its answer is kept as text#1: use wait_agent to read it, or pass {{text#1}} on.'
TOLD_A = 'Sub-agent a has ended. Its answer is kept as text#3: use wait_agent to read it, or pass {{text#3}} on.'
OPTIONS = [{'optionId': 'allow_once', 'name': 'Allow Once', 'kind': 'allow_once'},
           {'optionId': 'reject_once', 'name': 'No', 'kind': 'reject_once'}]


def agent_id(task_id, name):
    return f'{task_id}-{name}'


def _record(name, number, recipe=None, thinking=None):
    record = {'name': name, 'number': number, 'target': CHILD_TARGET, 'tools': ['kit_read', 'kit_write']}
    if name in (thinking or {}):
        record['thinking'] = thinking[name]
    if recipe is not None:
        record['recipe'] = {'id': 'recipe-1', 'name': recipe, 'updatedAt': 1.0}
    return ev.tureen_metadata(agent=record)


class _Writer:
    def __init__(self, task_id, session_id):
        self.task_id, self.session_id = task_id, session_id
        self.made: list = []  # (event, content)
        self.stretches = 0

    def add(self, event, content=None):
        self.made.append((event, content))
        return self

    def start(self, messages=(), resume=None):
        self.stretches += 1
        stretch = f'{self.task_id}-s{self.stretches}'
        return self.add(ev.run_started(self.session_id, stretch, ev.run_input(
            self.session_id, stretch, self.task_id, REQUEST, list(messages), resume=resume)))

    def stretch(self):
        return f'{self.task_id}-s{self.stretches}'

    def text(self, message_id, text, role='assistant', owner=None, metadata=None):
        return self.add(ev.text_message_start(message_id, role=role, subagent_run_id=owner, metadata=metadata), text) \
            .add(ev.text_message_end(message_id, subagent_run_id=owner))

    def call(self, call_id, name, arguments, parent, owner=None):
        return self.add(ev.tool_call_start(call_id, name, parent, subagent_run_id=owner), arguments) \
            .add(ev.tool_call_end(call_id, subagent_run_id=owner))

    def result(self, call_id, content, owner=None):
        return self.add(ev.tool_call_result(f'{call_id}-r', call_id, content, subagent_run_id=owner,
                                            metadata=ev.tureen_metadata(ending='ok')))

    def step(self, name, owner=None, finished=False):
        return self.add((ev.step_finished if finished else ev.step_started)(name, subagent_run_id=owner))


LIMIT = 'This run has reached its limit of tool calls: 2. Allow 2 more?'
LIMIT_OPTIONS = [{'optionId': 'raise', 'name': 'Allow More', 'kind': 'allow_once'},
                 {'optionId': 'finish', 'name': 'Finish Here', 'kind': 'reject_once'}]


def events(task_id, session_id, carried=False, recipe=None, question='a', thinking=None):
    """The run's events; with `recipe`, b runs the saved recipe of that name; `thinking` is what an agent's record
    keeps of it by its name, one not in it as before it was kept (WP-381). `question` is who asks as the first
    stretch ends: a (`a`), a and b each (`ab`: b asks to write too), or nobody but the run, at its limit of tool
    calls with a's call waiting (`limit`); only a's question is carried on."""
    log = _Writer(task_id, session_id)
    a, b, c = (agent_id(task_id, name) for name in NAMES)
    t = task_id
    log.start([ev.user_message(f'{t}-u', 'Do it.')])
    log.step('turn 1').text(f'{t}-p1', 'Starting.')
    for name in NAMES:
        log.call(f'{t}-spawn-{name}', 'spawn_agent', f'{{"task": "Task {name.upper()}.", "name": "{name}"}}', f'{t}-p1')
    for number, name in enumerate(NAMES, 1):
        log.add(ev.subagent_started(agent_id(t, name), name, parent_tool_call_id=f'{t}-spawn-{name}',
                                    metadata=_record(name, number, recipe if name == 'b' else None, thinking)))
        log.text(f'{t}-task-{name}', f'Task {name.upper()}.', role='user', owner=agent_id(t, name))
        log.result(f'{t}-spawn-{name}', f'{{"agent": "{agent_id(t, name)}", "name": "{name}"}}')
    log.step('turn 1', finished=True)
    for name in NAMES:
        log.step('turn 1', agent_id(t, name))
    log.step('turn 2').text(f'{t}-p2', '').call(f'{t}-wait-1', 'wait_agent', '{"seconds": 600}', f'{t}-p2')
    log.text(f'{t}-ra1', '', owner=a).call(f'{t}-write', 'kit_write', '{"key": "k"}', f'{t}-ra1', a)
    log.text(f'{t}-rc1', 'C found it.', owner=c).step('turn 1', c, finished=True)
    log.add(ev.subagent_finished(c, result={'handle': 'text#1'}))
    if question == 'ab':
        log.text(f'{t}-rb1', '', owner=b).call(f'{t}-write-b', 'kit_write', '{"key": "j"}', f'{t}-rb1', b)
    else:
        log.text(f'{t}-rb1', '', owner=b).call(f'{t}-read', 'kit_read', '{"key": "b"}', f'{t}-rb1', b)
        log.result(f'{t}-read', 'kit_read ran', b)
    log.step('turn 1', b, finished=True)
    log.result(f'{t}-wait-1', '{"agents": []}', None).step('turn 2', finished=True)
    log.step('turn 1', a, finished=True)
    log.add(ev.subagent_finished(a, ev.subagent_suspended([f'{t}-i'])))
    log.add(ev.subagent_finished(b, ev.subagent_suspended([f'{t}-i-b'] if question == 'ab' else None)))
    if question == 'limit':
        asked = [ev.interrupt(f'{t}-i', ev.LIMIT, LIMIT, None, ev.approval_schema(LIMIT_OPTIONS),
                              options=LIMIT_OPTIONS, metadata={'asker': 'executor', 'calls': [f'{t}-write'], 'limit': {
                                  'key': 'limits.max_tool_calls', 'value': 2, 'raised': 0, 'over': 0, 'raise': 2}})]
    else:
        asked = [ev.interrupt(f'{t}-i', ev.APPROVAL, QUESTION, f'{t}-write', ev.approval_schema(OPTIONS),
                              options=OPTIONS, risk='write', subagent_run_id=a,
                              metadata={'asker': 'executor', 'tool': 'kit_write', 'agent': {'id': a, 'name': 'a'}})]
    if question == 'ab':
        asked.append(ev.interrupt(f'{t}-i-b', ev.APPROVAL, QUESTION.replace('Sub-agent a', 'Sub-agent b'),
                                  f'{t}-write-b', ev.approval_schema(OPTIONS), options=OPTIONS, risk='write',
                                  subagent_run_id=b,
                                  metadata={'asker': 'executor', 'tool': 'kit_write', 'agent': {'id': b, 'name': 'b'}}))
    log.add(ev.run_finished(session_id, log.stretch(), ev.interrupted(asked)))
    if not carried:
        return log.made
    log.start(resume=[ev.resume_entry(f'{t}-i', payload={'optionId': 'allow_once'})])
    for name in ('a', 'b'):
        log.add(ev.subagent_started(agent_id(t, name), name, parent_tool_call_id=f'{t}-spawn-{name}',
                                    metadata=_record(name, NAMES.index(name) + 1, recipe if name == 'b' else None,
                                                     thinking)))
    log.text(f'{t}-told-c', TOLD_C, role='user', metadata=ev.tureen_metadata(agentEnded=c))
    log.step('turn 1', a).result(f'{t}-write', 'kit_write ran', a).step('turn 1', a, finished=True)
    log.step('turn 3').text(f'{t}-p3', '').call(f'{t}-wait-2', 'wait_agent', '{"seconds": 600}', f'{t}-p3')
    log.step('turn 2', b).text(f'{t}-rb2', 'B read.', owner=b).step('turn 2', b, finished=True)
    log.add(ev.subagent_finished(b, result={'handle': 'text#2'}))
    log.step('turn 2', a).text(f'{t}-ra2', 'A wrote.', owner=a).step('turn 2', a, finished=True)
    log.add(ev.subagent_finished(a, result={'handle': 'text#3'}))
    log.result(f'{t}-wait-2', '{"agents": []}').step('turn 3', finished=True)
    log.text(f'{t}-told-a', TOLD_A, role='user', metadata=ev.tureen_metadata(agentEnded=a))
    log.step('turn 4').text(f'{t}-p4', 'Done.').step('turn 4', finished=True)
    log.add(ev.run_finished(session_id, log.stretch(), ev.success()))
    return log.made


def rows(task_id, session_id, carried=False, recipe=None, question='a', thinking=None):
    """`events` as a run's stored rows, numbered as written."""
    return [{'sequence': number, 'type': event['type'], 'event': event, 'content': content}
            for number, (event, content) in enumerate(
                events(task_id, session_id, carried, recipe, question, thinking), 1)]


def run(task_id, session_id, carried=False, state=None, recipe=None, question='a', thinking=None):
    """The run as `sessions/read` gives it."""
    from src.engine import records as rec
    return {'id': task_id, 'state': state or (rec.COMPLETED if carried else rec.AUTH_REQUIRED),
            'events': rows(task_id, session_id, carried, recipe, question, thinking)}
