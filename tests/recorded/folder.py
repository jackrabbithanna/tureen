"""Makes the data folder every scene begins with, from nothing, by the calls a window makes (`recorded.sh folder`).

**It is an input, and is not made again when a recording is:** a later Tureen has to open what the last one of step 25 left,
which this is (`folder.tar.xz`). All of it is made up."""
import json
import tarfile

import host as hosts
import play
import reach
from host import Reply, call
from play import HERE, NAMES, RAN, WORK

RIVER = WORK / 'river'
PLAN = '''# The book of the river

What the book is for: a page for each bird of the river, and a map.

## The pages

Each page says where the bird was seen, and when. {{diagram#1}}

## The map

One drawing of the river, with the weir and the two bridges.
'''
PAGES = {'version': 1, 'name': 'the-pages'}
DRAWING = 'flowchart LR\n  spring --> weir --> bridge --> sea'


def made(scene):
    """What the window stores, call by call: the scene's `names` keep the ids."""
    names = scene.names
    ask = scene.ask

    def host(key, **fields):
        names[key] = ask('hosts/add', fields)['id']
    host('kitchen', name='Kitchen', url=hosts.OLLAMA, provider='ollama', isDefault=True, paid=False)
    host('anthropic', name='Anthropic', url=hosts.ANTHROPIC, provider='anthropic', apiKey='made-up-key-of-anthropic', cacheHour=True)
    host('openai', name='OpenAI', url=hosts.OPENAI, provider='openai_official', apiKey='made-up-key-of-openai')
    host('plan', name='A Plan', url=hosts.OPENAI, provider='chatgpt')
    ask('recorder/signIn', {'id': names['plan']})

    # Questions are asked as a person who wants to be asked has them: the window's own defaults ask about next to nothing.
    for key, value in {'approval.paid': 'always', 'approval.write': 'once_per_run', 'approval.execute': 'always',
                       'approval.wait_seconds': 86400 * 20, 'agent.contain': False, 'agent.autocompact': False,
                       'chat.autocompact': False}.items():
        ask('settings/set', {'key': key, 'value': value})
    ask('roles/set', {'name': 'writer', 'hostId': names['kitchen'], 'model': hosts.WREN})
    ask('roles/set', {'name': 'judge', 'hostId': names['kitchen'], 'model': hosts.PLOVER})

    # A working folder, with files of its own.
    RIVER.mkdir(mode=0o700)
    (RIVER / 'AGENTS.md').write_text('Write British English. The weir is called the Long Weir.\n')
    (RIVER / 'heron.txt').write_text('The grey heron stands at the weir.\nIt was seen in March.\n')
    (RIVER / 'check.sh').write_text('echo checked >> checks.log\ntest -f done.txt\n')
    ask('folders/add', {'path': str(RIVER), 'trust': 'ask'})

    # An outside server, its tools read and accepted.
    server = ask('servers/add', {'name': 'register', 'transport': 'stdio', 'command': 'python3', 'trust': 'ask_writes',
                                 'arguments': [str(play.OUTSIDE), str(RAN)], 'contained': False, 'isEnabled': True})
    names['register'] = server['id']
    job = ask('servers/test', {'id': names['register'], 'name': 'register', 'transport': 'stdio', 'command': 'python3', 'trust': 'ask_writes',
                               'arguments': [str(play.OUTSIDE), str(RAN)], 'contained': False, 'isEnabled': True})['jobId']
    scene.job(job)
    ask('servers/accept', {'id': names['register'], 'jobId': job})

    # A saved agent and the recipes.
    target = {'hostId': names['kitchen'], 'model': hosts.HERON}
    recipe = {'format': 1, 'name': 'Describe', 'prompt': 'Describe {{bird}} in one line.',
              'variables': [{'name': 'bird', 'type': 'text', 'default': 'the wren'}],
              'roles': {'orchestrator': target}}
    names['describe'] = ask('recipes/put', {'document': recipe})['recipe']['id']
    names['tidy'] = ask('recipes/put', {'document': {
        'format': 1, 'name': 'Tidy', 'preset': 'agent', 'prompt': 'Tidy {{file}}.', 'roles': {'orchestrator': target},
        'variables': [{'name': 'file', 'type': 'text', 'default': 'heron.txt'}],
        'check': {'command': 'sh check.sh', 'tries': 2}}})['recipe']['id']
    names['warden'] = ask('agents/put', {'document': {
        'format': 1, 'name': 'Warden', 'description': 'Looks after the notes on the river.', 'target': target, 'thinking': True,
        'system': 'Be exact, and name the place.', 'tools': ['read', 'list_models', 'update_plan', 'spawn_agent', 'wait_agent'],
        'agentRecipes': ['describe'],
        'roles': {'writer': {'hostId': names['kitchen'], 'model': hosts.WREN}},
        'settings': {'limits.max_tool_calls': 6}}})['agent']['id']

    # A project with a plan, its tasks and a diagram, and a collection.
    names['project'] = ask('projects/put', {'name': 'River', 'description': 'A book of the birds of a river.',
                                            'folder': str(RIVER)})['project']['id']
    names['book'] = ask('projectPlans/put', {'projectId': names['project'], 'name': 'The book'})['plan']['id']
    ask('projectPlans/write', {'id': names['book'], 'from': None, 'text': PLAN})
    ask('projectPlans/changeTasks', {'id': names['book'], 'changes': [
        {'text': 'Write the page on the heron', 'section': PAGES}, {'text': 'Write the page on the wren', 'section': PAGES},
        {'text': 'Draw the map', 'section': {'version': 1, 'name': 'the-map'}}]})
    ask('projectPlans/approve', {'id': names['book'], 'version': 1})
    ask('rules/addNever', {'project': names['project'], 'from': {'command': ['rm', '-rf']}})
    ask('notes/add', {'words': 'The river is told of in British English.', 'folder': str(RIVER)})
    collection = ask('collections/create', {'name': 'Notes', 'host': hosts.OLLAMA, 'model': hosts.TEAL,
                                            'digest': f'made-up-digest-of-{hosts.TEAL}'})
    names['collection'] = collection['id']
    scene.job(collection['jobId'])
    for title, text in (('The heron', 'The grey heron stands at the weir in March.'),
                        ('The wren', 'The wren nests under the second bridge.')):
        job = ask('documents/import', {'text': text, 'title': title, 'collectionId': collection['id']})
        scene.job(job['jobId'])


def conversations(scene):
    """What was said in the folder before: a chat, a draft, and the agents' runs."""
    names, ask, say = scene.names, scene.ask, scene.host.say
    say('A wren is small, ', 'brown and loud.', tokens=(40, 12))
    earlier = scene.run(scene.build.chat.send_params(scene.settings(hosts.WREN), 'What is a wren like?'))
    earlier.reach(*play.ENDED)
    names['conversation'] = earlier.session
    say('In ivy, ', 'or under a bridge.', tokens=(70, 9))
    scene.run(scene.build.chat.send_params(scene.settings(hosts.WREN), 'Where does it nest?', context_id=earlier.session)).reach(*play.ENDED)

    names['draft'] = scene.message_id()
    picture = ask('artifacts/write', {'mediaType': 'image/png', 'data': play.encoded(play.picture()), 'draftId': names['draft']})
    ask('drafts/save', {'draft': {'id': names['draft'], 'mode': 'chat', 'revision': 0, 'text': 'What is in this picture?',
                                  'targets': [scene.target()], 'attachments': [picture['artifactId']]}})

    drawer = scene.agent('Draw the map of the river.', Reply(calls=[call(
        'draw_project_diagram', name='river', source=DRAWING, title='The river')]), 'The map is drawn.',
        project_id=names['project'], folder=str(RIVER), to=())
    while drawer.state() in play.WAITS:  # the folder's AGENTS.md is asked about, and then the diagram
        drawer.answer(drawer.options()[0])
        drawer.reach()

    # The run that waits: a command asked about, and not answered.
    waits = scene.agent('Count the lines of the page on the heron.', Reply('I count them.', calls=[
        call('shell', command='wc -l heron.txt | tee -a counted.txt')]), folder=str(RIVER))
    if waits.options()[0] == 'read_instructions':
        waits.answer('read_instructions')
        waits.reach('TASK_STATE_AUTH_REQUIRED')
    names['waiting run'], names['waiting session'] = waits.id, waits.session


def packed(scene):
    """The folder as one file: the data, the keys, what the files of the working folder hold, and the names."""
    NAMES.write_text(json.dumps(scene.names, indent=1))
    with tarfile.open(play.FOLDER, 'w:xz', preset=9) as archive:
        for name in ('data', 'work', 'keys.json', 'names.json'):
            archive.add(HERE / name, name, filter=plain)
    return play.FOLDER.stat().st_size


def plain(entry):
    """An entry of the archive with nothing of this computer in it, and not what a daemon keeps of itself alone."""
    if play.NOT_FILES.match(entry.name.split('/')[-1]) and not entry.name.endswith('.db'):
        return None
    entry.uid = entry.gid = 0
    entry.uname = entry.gname = ''
    entry.mtime = 1767225600  # the files' age is read by nothing; one day for all of them
    return entry


def main():
    scene = play.Scene('folder', folder=False, mark=reach.MARK_OF_FOLDER)
    scene.open()
    made(scene)
    conversations(scene)
    scene.stop()
    scene.host.close()
    if scene.host.faults:
        raise play.Fault('\n'.join(scene.host.faults))
    print(packed(scene), 'bytes;', json.dumps(scene.warnings(), indent=1))
