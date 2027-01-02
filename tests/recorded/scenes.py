"""The scenes: what each plays, and in which order. What a scene does is its script; what came of it is not looked at here
but where the script goes on from it: the recording holds all of it, and the comparison says what is another."""
import functools
import json
import shutil
import subprocess

import folder as made_up
import host as hosts
import play
from host import Gate, Reply, call
from play import WAITS, WORK

SCENES = {}
RIVER = str(WORK / 'river')
DONE, FAILED, CANCELED = 'TASK_STATE_COMPLETED', 'TASK_STATE_FAILED', 'TASK_STATE_CANCELED'
APPROVAL, INPUT = 'TASK_STATE_AUTH_REQUIRED', 'TASK_STATE_INPUT_REQUIRED'
READ = 'read_instructions'
OUTSIDE = ['read', 'register__look', 'register__note', 'register__wait']


def scene(played=None, *, folder=True):
    """A scene, by its function's name, in the order they stand. `folder`: it begins with the packed data folder."""
    if played is None:
        return functools.partial(scene, folder=folder)

    @functools.wraps(played)
    def play_it():
        made = play.Scene(played.__name__, folder)
        began = made.files()
        try:
            made.open()
            played(made)
            return made.recorded(began)
        except BaseException:
            made.give_up()
            raise
    SCENES[played.__name__] = play_it
    return play_it


@scene
def chat(s):
    """Three turns: a tool called, an image and a text attached, and the draft of the folder sent. The answer of the first turn
    begins a minute after it was asked for, and ends two minutes later."""
    say = s.host.say
    say('I look at the models. ', calls=[call('list_models')], tokens=(200, 9))
    begins, ends = Gate(), Gate()
    say(begins, 'There are ', ends, 'several.', tokens=(300, 4))
    first = s.run(s.build.chat.send_params(s.settings(view={'tools_enabled': True}), 'Which models are there?', tool_names=['list_models']))
    s.pass_at(begins)
    first.heard('There are ')
    s.pass_at(ends, 2)
    first.reach(DONE)
    image = s.ask('artifacts/write', {'mediaType': 'image/png', 'data': play.encoded(play.picture())})['artifactId']
    text = s.ask('artifacts/write', {'mediaType': 'text/plain', 'data': play.encoded(b'Seen at the weir:\n- a heron\n- a wren\n')})['artifactId']
    say('A small picture, ', 'and a list of two birds.', thinking='The list has two lines.', tokens=(500, 12))
    s.run(s.build.chat.send_params(
        s.settings(thinking=True, system='Answer in one line.', options={'temperature': 0.2, 'seed': 7}), 'What are these?',
        [(image, 'image/png'), (text, 'text/plain')], context_id=first.session, names={image: 'small.png', text: 'seen.txt'})).reach(DONE)
    draft = s.ask('drafts/get', {'id': s.names['draft']})
    picture, = draft['attachments']
    say('A square of four colours.', tokens=(600, 6))
    s.run(s.build.chat.send_params(s.settings(), draft['text'], [(picture['artifactId'], picture['mediaType'])], context_id=first.session,
                                   draft=(draft['id'], draft['revision']))).reach(DONE)
    s.ask('sessions/list', {})
    s.read(s.ask('sessions/export', {'contextId': first.session, 'format': 'markdown'})['artifactId'])
    s.ask('sessions/search', {'query': 'heron'})


@scene
def agent_in_a_folder(s):
    """Reads, a new file, an edit, a command whose output is told while it runs, and the next message of the same session, in a folder granted just now, whose
    AGENTS.md is therefore asked about. The last reply begins a minute after it was asked for, and ends two minutes later."""
    weir = WORK / 'weir'
    weir.mkdir(mode=0o700)
    (weir / 'AGENTS.md').write_text('Write British English.\n')
    (weir / 'heron.txt').write_text('The grey heron stands at the weir.\nIt was seen in March.\n')
    s.ask('folders/add', {'path': str(weir), 'trust': 'ask'})
    s.window.quietly('recorder/activity', {})
    run = s.agent('Write a page on the wren like the one on the heron.',
                  Reply('I read the page.', calls=[call('ls', path='.'), call('read', path='heron.txt')], tokens=(3000, 20)),
                  Reply(calls=[call('write', path='wren.txt', content='The wren nests under the bridge.\nIt was seen in May.\n')]),
                  Reply(calls=[call('edit', path='heron.txt', old_text='in March', new_text='in March and in April')]),
                  Reply('Now I count.', calls=[call('shell', command='cat heron.txt wren.txt | wc -l; sleep 1; echo counted >> counted.log')]),
                  Reply('The page on the wren is written.', tokens=(3400, 30)), folder=str(weir), to=WAITS)
    s.yes(run, READ)
    s.say_yes(run, DONE)
    s.ask('changes/list', {'contextId': run.session})
    begins, ends = Gate(), Gate()
    s.host.say(calls=[call('read', path='heron.txt')])
    s.host.say(begins, 'That it was seen in March ', ends, 'and in April.')
    later = s.run(s.build.agent.send_params('And what does the page on the heron say now?', s.target(), folder=str(weir), context_id=run.session))
    s.pass_at(begins)
    later.heard('That it was seen in March ')
    s.pass_at(ends, 2)
    later.reach(DONE)
    s.ask('sessions/context', {'contextId': run.session})
    s.ask('runs/outline', {'taskId': run.id})


@scene
def wire_anthropic(s):
    """The short agent's run on Anthropic: the hour's cache switched on, and a thinking block carried back."""
    short_run(s, hosts.CLAUDE, 'anthropic', hosts.ANTHROPIC, 1, thinking='high')


@scene
def wire_openai(s):
    """The same on OpenAI's Responses."""
    short_run(s, hosts.GPT, 'openai', hosts.OPENAI, 2, thinking='low')
    s.ask('sessions/countTokens', s.build.chat.send_params(s.settings(hosts.GPT, 'openai'), 'How long is this?'))


@scene
def wire_openrouter(s):
    """The same on OpenRouter, whose prices are known: each reply's cost is reckoned by them, and the last one's is as the host says."""
    s.names['router'] = s.ask('hosts/add', {'name': 'Router', 'url': f'{hosts.OPENROUTER}/api', 'provider': 'openrouter',
                                            'apiKey': 'made-up-key-of-the-router'})['id']
    short_run(s, hosts.ROUTED, 'router', hosts.OPENROUTER, 3, cost=0.0123, thinking='low')


@scene
def wire_plan(s):
    """The same on a ChatGPT plan, each use allowed by the window as it is asked, over the plan's WebSocket."""
    s.allow_plan()
    short_run(s, hosts.GPT, 'plan', hosts.OPENAI, 4)
    s.ask('hosts/status', {'id': s.names['plan']})


def short_run(s, model, host, at, wire, cost=None, **fields):
    """`wire`: a number of its own, by which what is read from the cache, written to it and thought are others on each."""
    run = s.agent('Read the page on the heron, and plan the next one.',
                  Reply('I read it.', calls=[call('read', path='heron.txt')], thinking='The page is short.', at=at,
                        tokens=(7500, 40), written=7000 + wire, thought=20 + wire),
                  Reply(calls=[call('update_plan', plan=[{'step': 'Read the page', 'status': 'completed'},
                                                         {'step': 'Write the next', 'status': 'pending'}])],
                        thinking='Now a plan.', at=at, tokens=(7700, 50), cached=7000 + wire, written=600 - wire, thought=10 + wire),
                  Reply('The heron stands at the weir. ', 'The wren is next.', at=at, tokens=(7900, 30), cached=7600 + wire, written=200 - wire, thought=wire),
                  folder=RIVER, model=model, host=host, **fields)
    s.say_yes(run, DONE)
    later = s.agent('Which page is next?', Reply('The one on the wren.', at=at, tokens=(8100, 9), cached=7800 + wire, written=100 - wire, cost=cost), folder=RIVER,
                    model=model, host=host, context_id=run.session, **fields)
    s.say_yes(later, DONE)


@scene
def single_response(s):
    """The raw generate, with an output format and the probabilities asked for."""
    s.host.say('{"bird": ', '"heron"}')
    settings = s.settings(hosts.WREN, format={'type': 'object', 'properties': {'bird': {'type': 'string'}}}, system='In JSON.',
                          logprobs=True, top_logprobs=2, keep_alive=60)
    s.run(s.build.generate.send_params(settings, 'Which bird stands at the weir?')).reach(DONE)


@scene
def decision(s):
    """Questions on a text, of each form."""
    made = s.build.settings
    questions = {'bird': {'type': 'noul'}, 'which': {'type': 'choice', 'criteria': {'heron': 'A grey one', 'wren': 'A small one'}},
                 'certain': {'type': 'score', 'criteria': ['not at all', 'somewhat', 'wholly']}}
    settings = made.DecisionSettings(target=made.ModelTarget(s.names['kitchen'], None, hosts.PLOVER), questions=questions)
    s.run(s.build.decision.send_params(settings, 'The heron stands at the weir.')).reach(DONE)


@scene
def image(s):
    """An image generated by a paid host."""
    made = s.build.settings
    settings = made.ImageSettings(target=made.ModelTarget(s.names['openai'], None, 'gpt-image-2'), options={'quality': 'low'})
    s.run(s.build.image.send_params(settings, 'A heron at a weir')).reach(DONE)


@scene
def comparison(s):
    """One prompt to two models, both asked at once, the second answering once the first has ended."""
    s.apart = 'requests'
    gate = Gate()
    s.host.say('It is grey.', to=hosts.HERON, who='the heron')
    s.host.say(gate, 'It is ', 'small.', to=hosts.WREN, who='the wren')
    targets = [{'host_id': s.names['kitchen'], 'model': model} for model in (hosts.HERON, hosts.WREN)]
    run = s.run(s.build.comparison.send_params(s.settings(options={'seed': 3}), targets, 'What is the bird like?'))
    gate.wait()
    play.until(lambda: any(event['type'] in ('SUBAGENT_FINISHED', 'RUN_FINISHED') or 'FINISHED' in event['type'] for event in run.log()),
               'the end of the first reply')
    gate.open()
    run.reach(DONE)


@scene
def conversation(s):
    """Two models that talk for two rounds, told something by the person in the first, stopped in the second, and asked to go on."""
    gate, never = Gate(), Gate()
    for words in (['I am a heron.'], [gate, 'I am a wren.'], ['Where do ', never, 'you live?']):
        s.host.say(*words)
    both = [s.settings(hosts.HERON, system='You are a heron.'), s.settings(hosts.WREN, system='You are a wren.')]
    asked = s.build.conversation.send_params(both, 2, 'Talk about the river.')
    run = s.run(asked)
    gate.wait()
    s.ask('SendMessage', s.build.conversation.steer_params(run.id, run.session, 'Speak of the weir too.'), busy=True)
    gate.open()
    never.wait()
    run.heard('Where do ')
    s.ask('CancelTask', {'id': run.id}, busy=True)
    never.open()
    run.reach(CANCELED)
    for words in ('Where do you live?', 'Under the bridge.'):
        s.host.say(words)
    s.run(s.build.conversation.continue_params(s.build.records.read_send(asked).request, run.id, run.session, 'Continue')).reach(DONE)


@scene
def one_tool(s):
    """A tool called alone by a command; and one that would be asked about, and is refused, for nobody is there to be asked."""
    command = s.attach('command')
    s.run(s.build.tool.send_params('list_models', {}), command).reach(DONE)
    s.run(s.build.tool.send_params('fetch_url', {'url': 'http://127.0.0.1:9/'}), command).reach()


@scene
def own_plan(s):
    """A session's own plan with Plan first on: written and asked about, sent back, approved; changed by the agent in the
    same run; and a later run that is told of it."""
    s.ask('settings/set', {'key': 'approval.plan_first', 'value': True})
    plan = '# The page on the wren\n\n1. Read the page on the heron.\n2. Write the page.\n'
    run = s.agent('Write the page on the wren.', Reply('', calls=[call('read', path='heron.txt')]),
                  Reply(calls=[call('write_plan', content=plan)]), 'The plan is ready.', folder=RIVER, to=(INPUT,))
    s.host.say(calls=[call('write_plan', old_text='2. Write the page.', new_text='2. Write the page, in two lines.')])
    s.host.say('The plan is ready, with two lines.')
    run.answer(('plan_revise', 'Two lines only.'))
    run.reach(INPUT)
    s.ask('sessions/planDocument', {'contextId': run.session})
    s.host.say(calls=[call('update_plan', plan=[{'step': 'Write the page', 'status': 'in_progress'}])])
    s.host.say(calls=[call('write', path='wren.txt', content='The wren is small.\nIt nests under the bridge.\n')])
    s.host.say(calls=[call('write_plan', old_text='1. Read the page on the heron.', new_text='1. Read the page on the heron: done.')])
    s.host.say('The page is written.')
    run.answer('plan_approve')
    run.reach()
    s.say_yes(run, DONE)
    s.ask('sessions/plan', {'contextId': run.session})
    later = s.agent('Is anything left?', 'Nothing is left.', folder=RIVER, context_id=run.session)
    s.say_yes(later, DONE)


@scene
def project_plan(s):
    """A run on a task of a project's plan, told of it in short, for no run before asked its model and its host has not said how large
    the context is; the plan changed by the person while the run waits, the news in its next request, and the task done. Then two
    comments of the person's on the plan: one is the message of a run on another model, whose context is known, and which is told of
    the plan whole; the other is sent to that run at work, which reads it in its next request."""
    project, book = s.names['project'], s.names['book']
    first = s.agent('Look at the plan.', 'I have looked.', project_id=project, folder=RIVER)
    s.say_yes(first, DONE)
    session = first.session
    s.ask('sessions/update', {'contextId': session, 'planId': book, 'planWork': {'for': 'task', 'task': 1}})
    run = s.agent('Do your task.', Reply('I take it.', calls=[call('update_project_tasks', plan=1, changes=[{'task': 1, 'status': 'in progress'}])]),
                  Reply(calls=[call('write', path='page-heron.txt', content='The heron, at the weir, in March.\n')]),
                  model=hosts.WREN, folder=RIVER, context_id=session, to=WAITS)
    while 'plan' in run.questions()[0]['message'].lower() and run.state() in WAITS:
        run.answer(run.options()[0])
        run.reach(*WAITS)
    text = s.ask('projectPlans/version', {'id': book, 'version': 1})['text']
    text = text.replace('and when.', 'and when, and by whom.')
    s.ask('projectPlans/write', {'id': book, 'from': 1, 'text': text})
    s.ask('projectPlans/changeTasks', {'id': book, 'changes': [{'text': 'Ask who saw the wren', 'section': {'version': 2, 'name': 'the-pages'}}]})
    s.host.say(calls=[call('update_project_tasks', plan=1, changes=[{'task': 1, 'status': 'done', 'result': 'The page is page-heron.txt.'}])])
    s.host.say('The page is written, and the task is done.')
    s.say_yes(run, DONE)

    s.ask('projectPlans/changeComments', {'id': book, 'add': [
        {**s.build.comments.comment(quote, heading, 2, words), 'diagram': False, 'named': False}
        for quote, heading, words in (('by whom', 'The pages', 'Only the first name.'), ('the two bridges', 'The map', 'Name both of them.'))]})
    s.look('once both comments are written')
    plan = s.ask('projectPlans/get', {'id': book})
    named, bridges = plan['comments']

    def message(comment):
        return s.build.comments.project_message([comment], 2, text, plan['number'], plan['name'])
    held = Gate()
    s.host.say(held, 'I read the page first.', calls=[call('read', path='page-heron.txt')])
    later = s.run(s.build.agent.send_params(message(named), s.target(), folder=RIVER, context_id=session, carried=[named['id']]))
    held.wait()
    s.ask('projectPlans/sendComments', {'id': book, 'comments': [bridges['id']], 'taskId': later.id, 'text': message(bridges)}, busy=True)
    s.host.say('First names alone, and both bridges named.')
    held.open()
    later.reach()
    s.say_yes(later, DONE)
    s.ask('projectPlans/get', {'id': book})
    s.ask('projectPlans/list', {'projectId': project})
    s.ask('projects/overview', {'id': project})


LONG_TEXT = 'The river runs from the spring to the sea, past the weir and under two bridges. ' * 300


@scene
def compact_by_hand(s):
    """A compact the person asks for, and undoes; the compact made again with words of theirs to keep, and the run after it."""
    run = s.agent('Tell me all of the river.', Reply(calls=[call('read', path='heron.txt')]), Reply(LONG_TEXT, tokens=(9000, 900)), folder=RIVER)
    s.say_yes(run, DONE)
    for again in ('And again?', 'And once more?'):
        s.say_yes(s.agent(again, Reply(LONG_TEXT, tokens=(10000, 900)), folder=RIVER, context_id=run.session), DONE)
    s.ask('sessions/compact', {'contextId': run.session, 'dryRun': True})
    s.host.say('The river was told of.', tokens=(9500, 8))
    s.compacted(s.ask('sessions/compact', {'contextId': run.session}), run.session)
    s.ask('sessions/undoCompact', {'contextId': run.session})
    s.ask('sessions/context', {'contextId': run.session})
    s.host.say('The river was told of twice: spring, weir, two bridges, sea.', tokens=(9500, 30))
    s.compacted(s.ask('sessions/compact', {'contextId': run.session, 'keepWords': 'Keep the weir.'}), run.session)
    later = s.agent('Where does it end?', 'At the sea.', folder=RIVER, context_id=run.session)
    s.say_yes(later, DONE)
    s.ask('sessions/context', {'contextId': run.session})


@scene
def too_long(s):
    """The host refuses a request as too long: the summary, the retry, and the answer. And once more, where nothing is left to
    summarise and the run says that it could not go on. Then the automatic compact, before the host refuses."""
    def refused():
        return Reply(status=400, error={'error': 'the input length exceeds the context length'})
    s.host.sizes = False  # nobody says what the model's context is
    run = s.agent('Tell me all of the river.', Reply(LONG_TEXT, tokens=(9000, 6000)), folder=RIVER)
    s.say_yes(run, DONE)
    s.say_yes(s.agent('And again?', Reply(LONG_TEXT, tokens=(16000, 6000)), folder=RIVER, context_id=run.session), DONE)
    s.say_yes(s.agent('And a third time?', refused(), Reply('The river was told of twice.', tokens=(15000, 12)),
                      Reply(LONG_TEXT, tokens=(9000, 6000)), folder=RIVER, context_id=run.session), DONE)
    s.agent('And a fourth?', refused(), folder=RIVER, context_id=run.session)
    s.ask('settings/set', {'key': 'agent.autocompact', 'value': True})
    s.ask('modelSettings/set', {'hostId': s.names['kitchen'], 'model': hosts.HERON, 'contextSize': 24000})
    s.say_yes(s.agent('And now?', Reply('A river, told of three times.', tokens=(9500, 20)), 'It runs to the sea.', folder=RIVER,
                      context_id=run.session), DONE)


PARENT, HERON_KEEPER, WREN_KEEPER = 'Have both pages looked after.', 'Correct the page on the heron.', 'Say what the page on the wren lacks.'


@scene
def sub_agents(s):
    """Two sub-agents, begun one after the other: one asks for an approval, one answers and is then sent a message; the parent
    waits for both, and ends. Each agent is a thread, so what each does is recorded by itself (`Scene.apart`), and what one is
    told of another is held to one order: a reply waits at its gate until the log has what is to come before it."""
    s.apart = True
    asks, ended, lacks, place = Gate(), Gate(), Gate(), Gate()

    def parent(*text, **how):
        s.host.say(*text, to=PARENT, who='the parent', **how)

    def heron(*text, **how):
        s.host.say(*text, to=HERON_KEEPER, lacks=PARENT, who='heron-keeper', **how)

    def wren(*text, **how):
        s.host.say(*text, to=WREN_KEEPER, lacks=PARENT, who='wren-keeper', **how)

    def waits(name):
        parent(calls=[call('wait_agent', agents=[name], seconds=60)])

    def logged(count, kind, tool=None):
        """Until the log has `count` events of a kind, and of a tool."""
        play.until(lambda: sum(event['type'] == kind and tool in (None, event.get('toolCallName')) for event in run.log()) >= count, kind)
    parent('I ask for help.', calls=[call('spawn_agent', task=HERON_KEEPER, name='heron-keeper')])
    heron(asks, calls=[call('write', path='heron.txt', content='The grey heron stands at the Long Weir.\n')])
    waits('heron-keeper')
    run = s.run(s.build.agent.send_params(PARENT, s.target(), folder=RIVER))
    logged(1, 'TOOL_CALL_START', 'wait_agent')
    asks.open()
    run.reach(APPROVAL)
    heron('The page is corrected.')
    parent(ended, calls=[call('spawn_agent', task=WREN_KEEPER, name='wren-keeper')])
    wren(lacks, 'It lacks a place.')
    waits('wren-keeper')
    parent(calls=[call('send_input', agent='wren-keeper', message='Which place?')])
    wren(place, 'The bridge.')
    waits('wren-keeper')
    parent(calls=[call('close_agent', agent='wren-keeper')])
    parent('Both pages are looked after.')
    run.answer('allow_once')
    logged(2, 'SUBAGENT_FINISHED')  # as it stopped to ask, and now
    ended.open()
    logged(2, 'TOOL_CALL_START', 'wait_agent')
    lacks.open()
    logged(3, 'TOOL_CALL_START', 'wait_agent')
    place.open()
    run.reach(DONE)
    s.ask('runs/outline', {'taskId': run.id})


EVERYTHING = 'See to everything there is.'


@scene
def every_other_tool(s):
    """An agent in the project that calls, one to a reply, the tools no other scene does: what each is asked, what the model
    reads of it, and what it leaves. Its message to the person is answered by the window as shown."""
    s.host.say('The Long Weir ', 'is long.', to='One line on the weir.', lacks=EVERYTHING)
    s.ask('roles/set', {'name': 'illustrator', 'hostId': s.names['openai'], 'model': 'gpt-image-2'})
    calls = [
        call('generate_text', role='writer', prompt='One line on the weir.', temperature=0.1),
        call('read_result', result={'ref': 'text#1'}), call('decide', role='judge', state='The heron stands.', questions={
            'bird': {'type': 'noul', 'criteria': 'Is it of a bird?'}}),
        call('search_collection', collection='Notes', query='heron'), call('read_document', document='The heron', collection='Notes'),
        call('create_collection', name='Seen'), call('add_to_collection', collection='Notes', title='The otter', text='An otter, at dusk.'),
        call('fetch_url', url=f'{hosts.OLLAMA}/page'), call('notify', message='The pages are done.', title='River'),
        call('remember', note='The otter comes at dusk.', scope='folder'), call('recall', query='otter'), call('forget', id=2),
        call('remember', note='The book is to have four pages.', scope='everywhere'),
        call('draw_diagram', name='flow', source='flowchart LR\n  spring --> sea', title='The flow'), call('project_plans', plan=1, whole=True),
        call('write_project_plan', plan=1, old_text='two bridges', new_text='three bridges'), call('draw_project_diagram', name='river'),
        call('load_skill', name='tureen-diagrams'), call('read_skill_resource', skill='tureen-diagrams', path='references/class.md'),
        call('create_skill', name='bird-pages', description='How a page on a bird is written.',
                                                         body='Say where, and when.\n'),
        call('generate_image', role='illustrator', prompt='A heron at a weir'), call('view_image', image={'ref': 'image#1'}), call('list_agents')]
    one_by_one(s, calls, folder=RIVER, project_id=s.names['project'])


def one_by_one(s, calls, **fields):
    """An agent's run that makes each of the calls in a reply of its own, each allowed."""
    for number, each in enumerate(calls):
        s.host.say('I begin.' if not number else '', calls=[each], to=EVERYTHING)
    s.host.say('All is seen to.', to=EVERYTHING)
    run = s.run(s.build.agent.send_params(EVERYTHING, s.target(), **fields))
    run.reach()
    s.say_yes(run, DONE)


@scene
def commands_and_files(s):
    """An agent in a folder that is a git repository: it looks for files and words, asks git, starts a command that waits for its
    input and one that it stops, and writes a picture of a diagram. A file the command made is told of as another's change."""
    weir = WORK / 'weir'
    shutil.copytree(WORK / 'river', weir)
    repository(weir)
    s.ask('folders/add', {'path': str(weir), 'trust': 'ask'})
    s.ask('settings/set', {'key': 'agent.command_seconds', 'value': 1})
    one_by_one(s, [
        call('find', path='.', name='*.txt'), call('grep', pattern='weir', paths=['.']), call('git', operation='status'),
        call('git', operation='log', count=3), call('shell', command='echo ready; read bird; echo heard $bird; echo $bird > seen.txt', stdin=True),
        call('command', handle='c1', action='read'), call('command', handle='c1', action='send', input='heron\n'),
        call('command', handle='c1', action='wait', seconds=20), call('shell', command='sleep 60'), call('command', handle='c2', action='stop'),
        call('export_diagram', source='flowchart LR\n  spring --> sea', path='river.svg')], folder=str(weir))
    s.ask('changes/list', {'contextId': s.runs[-1].session})


def repository(folder):
    """Make the folder a git repository with one commit, by a made-up person on a fixed day."""
    who = {f'GIT_{role}_{part}': value for role in ('AUTHOR', 'COMMITTER')
           for part, value in (('NAME', 'Somebody'), ('EMAIL', 'somebody@example.org'), ('DATE', '2031-03-01T10:00:00Z'))}
    for words in (('init', '-q', '-b', 'main', '--template='), ('add', 'heron.txt'), ('commit', '-q', '-m', 'The page on the heron')):
        subprocess.run(['git', *words], cwd=folder, env={**play.environment(), **who}, check=True, timeout=30)


@scene
def recipe_check(s):
    """A recipe whose check waits for approval, fails, is given back to the model, and then passes."""
    s.host.say('I have tidied it.')
    run = s.run(s.build.agent.recipe_params(name='Tidy', values={'file': 'heron.txt'}, folder=RIVER))
    run.reach(APPROVAL)
    s.host.say('The check wants a file.', calls=[call('write', path='done.txt', content='done\n')])
    s.host.say('Now it is tidy.')
    s.say_yes(run, DONE)


@scene
def several_calls(s):
    """One reply with several calls, of which one reads, one is allowed and one is refused with a reason."""
    run = s.agent('See to the pages.', Reply('Three things.', calls=[
        call('read', path='heron.txt'), call('write', path='wren.txt', content='The wren.\n'), call('shell', command='rm heron.txt')]),
        'The heron stays.', folder=RIVER, to=(APPROVAL,))
    asked = [run.options(place) for place in range(len(run.questions()))]
    run.answer(*[('reject_once', 'Keep the heron.') if place == len(asked) - 1 else 'allow_once' for place in range(len(asked))])
    run.reach()
    s.say_yes(run, DONE)


@scene
def outside_calls(s):
    """Several calls of an outside server's tools in one reply: one that reads, and two that write, both answered in one message as their
    card does."""
    run = s.agent('Note both birds.', Reply('I look, and note.', calls=[
        call('register__look', bird='heron'), call('register__note', bird='heron', line='At the weir.'),
        call('register__note', bird='wren', line='Under the bridge.')]), 'Both are noted.', folder=RIVER, tools=OUTSIDE, to=(APPROVAL,))
    run.answer('allow_once')
    run.reach(DONE)
    s.ask('servers/list', {})


@scene
def stop_in_a_reply(s):
    """A stop in the middle of a reply, and the next message of the session."""
    gate = Gate()
    s.host.say('The heron ', gate, 'never ends.')
    run = s.run(s.build.agent.send_params('Tell me of the heron.', s.target(), folder=RIVER))
    gate.wait()
    run.heard('The heron ')
    s.ask('CancelTask', {'id': run.id}, busy=True)
    gate.open()
    run.reach(CANCELED)
    s.say_yes(s.agent('And of the wren?', 'It is small.', folder=RIVER, context_id=run.session), DONE)


@scene
def stop_at_a_tool(s):
    """A stop while a tool is at work, and the next message."""
    s.host.say('I wait.', calls=[call('register__wait', hide='north')])
    run = s.run(s.build.agent.send_params('Wait at the hide.', s.target(), folder=RIVER, tools=OUTSIDE))
    play.until(lambda: play.outside_ran().get('outside: wait'), 'the tool at work')
    s.ask('CancelTask', {'id': run.id}, busy=True)
    run.reach(CANCELED)
    s.say_yes(s.agent('Did somebody come?', 'Nobody came.', folder=RIVER, context_id=run.session), DONE)


@scene
def question_over_a_restart(s):
    """A question left open, the daemon ended and started again on the same folder, the answer, and the end."""
    run = s.agent('Which bird comes first?', Reply('I ask.', calls=[call('ask_user', questions=[{
        'question': 'Which bird first?', 'recommended': 'Heron',
        'options': [{'label': 'Heron', 'description': 'The grey one.'}, {'label': 'Wren', 'description': 'The small one.'}]}])]),
        folder=RIVER, to=(INPUT,))
    s.restart()
    run = s.taken_up(run)
    s.host.say('Then the wren comes first.')
    run.answer({'answers': [{'label': 'Wren'}]})
    run.reach(DONE)


@scene
def approval_of_the_folder(s):
    """The approval that the data folder's own run waits at, answered; the run to its end."""
    run = s.taken_up(None, s.names['waiting run'], s.names['waiting session'])
    s.ask('sessions/list', {})
    s.host.say('It has two lines.')
    run.answer('allow_once')
    run.reach(DONE)
    s.say_yes(s.agent('And the words?', 'Twelve.', folder=RIVER, context_id=run.session), DONE)


@scene
def saved_things(s):
    """The saved agent run as the window runs one, told of a recipe its sub-agents may run; and the recipe run from its values."""
    warden = s.ask('agents/get', {'id': s.names['warden']})
    document = warden['document']
    s.host.say('I look.', calls=[call('read', path='heron.txt')])
    s.host.say('All is well.')
    run = s.run(s.build.agent.send_params(
        'Look after the notes.', document['target'], system=document['system'], thinking=document['thinking'], tools=document['tools'],
        folder=RIVER, agent_recipes=[s.names['describe']], session_settings={
            'overrides': document['settings'], 'roles': document['roles'],
            'agent': {name: warden[name] for name in ('id', 'name', 'updatedAt')}}))
    run.reach()
    s.say_yes(run, DONE)
    s.host.say('A grey bird at the weir.')
    s.run(s.build.agent.recipe_params(name='Describe', values={'bird': 'the heron'})).reach(DONE)


@scene
def previews(s):
    """What a run would be sent, asked in every way the window asks it, of a model whose context nobody says and of one whose
    host does: nothing is written, and the recording shows no row and no file that is another."""
    agent = s.build.agent
    project, book = s.names['project'], s.names['book']
    s.ask('runs/instructionsPreview', agent.send_params('Go.', s.target(), folder=RIVER))
    for work in (None, {'for': 'task', 'task': 1, 'revision': 1}, {'for': 'review', 'task': 2, 'revision': 1}):
        for target in (s.target(hosts.WREN), s.target(hosts.CLAUDE, 'anthropic')):
            s.ask('runs/instructionsPreview', {**agent.send_params('Go.', target, folder=RIVER, project_id=project),
                                               'works': {'planId': book, 'planSent': 'automatic', 'planWork': work}})
    s.ask('sessions/compact', {'contextId': s.names['conversation'], 'dryRun': True}, refused=None)
    s.ask('sessions/moveEffects', {'contextId': s.names['conversation'], 'projectId': project})
    s.ask('projectPlans/get', {'id': book})
    s.ask('projects/repository', {'id': project}, refused=None)


@scene(folder=False)
def a_new_folder(s):
    """What made the packed folder, played on none: every call that sets Tureen up, every row it stores, and a database made new."""
    made_up.made(s)
    made_up.conversations(s)


@scene
def what_is_kept_is_changed(s):
    """Each thing a person keeps is changed, and then removed: hosts and models, saved agents, recipes and rules, a project with its
    plans and its diagram, sessions, folders, notes, outside servers, collections and documents, and the settings, which are written
    to a file and read back. What is stored is kept at both points."""
    ask, names = s.ask, s.names
    project, book, target = names['project'], names['book'], {'hostId': names['kitchen'], 'model': hosts.HERON}

    # Hosts and their models, the models allowed, and the roles.
    shed = ask('hosts/add', {'name': 'Shed', 'url': 'http://127.0.0.1:11434/shed', 'provider': 'ollama', 'isDefault': True, 'paid': False})['id']
    ask('hosts/update', {'id': shed, 'name': 'Boat house', 'shortName': 'boat', 'paid': True})
    ask('hosts/update', {'id': names['anthropic'], 'apiKey': 'another-made-up-key', 'cacheHour': False})
    ask('hosts/update', {'id': names['openai'], 'clearKey': True})
    ask('modelSettings/set', {'hostId': shed, 'model': hosts.HERON, 'editFormat': 'block', 'contextSize': 16000})
    ask('allowedModels/set', {'models': [target, {'hostId': shed, 'model': hosts.WREN}], 'profile': 'agent'})
    ask('roles/set', {'name': 'judge', 'hostId': shed, 'model': hosts.PLOVER})

    # Saved agents, recipes, and the rule an approval leaves, which the same command is then run by.
    warden = ask('agents/get', {'id': names['warden']})['document']
    ask('agents/put', {'id': names['warden'], 'document': {**warden, 'name': 'Keeper', 'system': 'Be brief.', 'tools': ['read']}})
    second = ask('agents/put', {'document': {**warden, 'name': 'Second warden'}})['agent']['id']
    recipe = ask('recipes/get', {'id': names['describe']})['document']
    ask('recipes/put', {'id': names['describe'], 'document': {**recipe, 'prompt': 'Describe {{bird}} in two lines.'}})
    run = s.agent('Touch the page.', Reply(calls=[call('shell', command='touch seen.txt')]), Reply(calls=[call('shell', command='touch seen.txt')]),
                  'It is touched twice.', folder=RIVER, to=(APPROVAL,))
    run.answer('allow_always')
    run.reach(DONE)

    # A project: what it is and begins a tab with, its collections, rules and notes; a plan's texts and its end; a session in it.
    chat = {'hostId': names['kitchen'], 'model': hosts.WREN}
    ask('projects/put', {'id': project, 'name': 'The river', 'description': 'A book.', 'addCollectionIds': [names['collection']],
                         'defaults': {'instructions': 'Write plainly.', 'models': {'chat': chat}}})
    ask('rules/addNever', {'project': project, 'from': {'command': ['git', 'push']}})
    ask('projectPlans/keepText', {'id': book, 'text': '# Another beginning\n', 'from': 1, 'revision': None})
    other = ask('projectPlans/put', {'projectId': project, 'name': 'A second'})['plan']['id']
    ask('projectPlans/keepText', {'id': other, 'text': '# A text not done\n', 'from': None, 'revision': None})
    ask('projectPlans/write', {'id': book, 'text': '# Another beginning\n\n## The pages\n\nOne.\n', 'from': 1, 'keptText': 1})
    ask('projectPlans/takeBack', {'id': book, 'version': 1})
    ask('projectPlans/restore', {'id': book, 'version': 1})
    ask('projectPlans/put', {'id': book, 'name': 'The whole book', 'finished': True})
    ask('sessions/update', {'contextId': names['conversation'], 'title': 'The small bird', 'isPinned': True, 'projectId': project})
    ask('sessions/seen', {'contextId': names['conversation']})
    ask('notes/add', {'words': 'The pond has a heron too.', 'projectId': project})
    ask('notes/change', {'id': '1', 'before': 'The river is told of in British English.', 'words': 'In British English, always.'})

    # Folders and the outside server.
    (play.HOME / 'tools').mkdir()
    (WORK / 'pond').mkdir()
    river = ask('folders/list', {})['folders'][0]['id']
    ask('folders/update', {'id': river, 'trust': 'trusted', 'network': True, 'environment': {'BIRD': 'heron'}, 'binds': [str(play.HOME / 'tools')],
                           'skills': 'no'})
    pond = ask('folders/add', {'path': str(WORK / 'pond'), 'trust': 'read_only'})['id']
    register = names['register']
    ask('servers/setTool', {'id': register, 'tool': 'note', 'isEnabled': True, 'trust': 'ask'})
    ask('servers/setTool', {'id': register, 'tool': 'wait', 'isEnabled': False})
    ask('servers/update', {'id': register, 'name': 'birds', 'callSeconds': 20, 'environment': {'BIRD': {'secret': 'a made-up secret'}}})
    web = ask('servers/add', {'name': 'web', 'transport': 'http', 'url': 'http://127.0.0.1:9/mcp', 'trust': 'ask', 'isEnabled': False})['id']

    # Collections and documents: a page of the web, a picture, and a collection of another size of pieces.
    notes = names['collection']
    ask('collections/update', {'id': notes, 'name': 'All notes'})
    wren, heron = (found['id'] for found in ask('documents/list', {'collectionId': notes})['documents'])
    ask('documents/update', {'id': wren, 'title': 'The wren, again'})
    page = s.job(ask('documents/fetch', {'url': f'{hosts.OLLAMA}/page'})['jobId'])['result']['previewId']
    s.job(ask('documents/saveWeb', {'previewId': page, 'collectionId': notes, 'title': 'A page'})['jobId'])
    picture = ask('artifacts/write', {'mediaType': 'image/png', 'data': play.encoded(play.picture())})['artifactId']
    picture = s.job(ask('documents/extract', {'artifactId': picture, 'filename': 'otter.png'})['jobId'])['result']['previewId']
    s.job(ask('documents/import', {'previewId': picture, 'collectionId': notes, 'title': 'The otter', 'caption': 'At dusk.'})['jobId'])
    pieces = ask('collections/create', {'name': 'Small pieces', 'host': hosts.OLLAMA, 'model': hosts.TEAL, 'chunkSize': 200, 'overlap': 20,
                                        'digest': f'made-up-digest-of-{hosts.TEAL}', 'preset': 'nomic', 'documentIds': [wren]})
    s.job(pieces['jobId'])

    # The settings: one changed and one cleared, the file written before that read back, and what waits for a word allowed.
    written = s.read(ask('settings/export', {})['artifactId'])
    ask('settings/set', {'key': 'limits.max_tool_calls', 'value': 7})
    ask('settings/clear', {'key': 'approval.paid'})
    written = json.dumps({**json.loads(written), 'exported': '2031-03-01T10:00:00Z'}, indent=2)
    file = ask('artifacts/write', {'mediaType': 'application/json', 'data': play.encoded(written.encode())})['artifactId']
    read = ask('settings/import', {'artifactId': file, 'filename': 'settings.json'})
    ask('settings/confirmImport', {'importId': read['importId'], 'accept': [each['id'] for each in read['waiting']]})
    s.look('once all was changed')

    ask('collections/remove', {'id': notes, 'documentId': wren})
    ask('documents/delete', {'id': heron})
    ask('collections/delete', {'id': pieces['id']})
    ask('servers/remove', {'id': web})
    ask('servers/remove', {'id': register})
    ask('folders/remove', {'id': pond})
    ask('notes/forget', {'id': '1', 'before': 'In British English, always.'})
    ask('notes/forgetAll', {'projectId': project})
    ask('sessions/delete', {'contextId': names['conversation']})
    ask('drafts/delete', {'id': names['draft']})
    for plan in ask('projectPlans/list', {'projectId': project})['plans']:
        ask('projectPlans/delete', {'id': plan['id']})
    ask('projectDiagrams/remove', {'id': ask('projectDiagrams/list', {'projectId': project})['diagrams'][0]['id']})
    for rule in (*ask('rules/list', {'project': project})['rules'], *ask('rules/list', {})['rules']):
        ask('rules/delete', {'id': rule['id']})
    ask('projects/put', {'id': project, 'archived': True})
    ask('notes/add', {'words': 'The pond is dry.', 'projectId': project}, refused=True)
    ask('projects/delete', {'id': project})
    ask('recipes/delete', {'id': names['tidy']})
    ask('agents/delete', {'id': second})
    ask('roles/clear', {'name': 'writer'})
    ask('allowedModels/set', {'models': [], 'profile': 'agent'})
    ask('hosts/delete', {'id': shed})
    ask('sessions/deleteAll', {'kinds': ['chat']})
