"""How a recording is kept: a folder of text files, a scene to a file, that a person can read and that a diff shows well.

What is long and comes again, a list of tools, a prompt, an answer of a run, is kept once, in the file `kept.json`, and stands
in the scene as `{"kept": 12}`; a text of several lines is a list of them under `"lines"`; and the messages of a request are told
from where they go on after those of the request before, as `{"as before": 12, "then": […]}`. `read` puts all of it back, so that
what is compared is what was recorded."""
import json
from collections import Counter
from pathlib import Path

LONG = 80  # characters of JSON from which a piece that comes again is kept once
KEPT, LINES = 'kept', 'lines'
BEFORE, THEN = 'as before', 'then'
MESSAGES = ('messages', 'input')  # the members of a request's body that hold what was said


def size(value):
    return len(json.dumps(value, ensure_ascii=False))


def _requests(scene, change):
    """The scene with the messages of each request changed by `change(those now, those of the request before)`."""
    def one(requests):
        made, before = [], {}
        for request in requests:
            body = request.get('body')
            for name in MESSAGES if isinstance(body, dict) else ():
                if name in body:
                    told, before[name] = change(body[name], before.get(name) or [])
                    request = {**request, 'body': {**request['body'], name: told}}
            made.append(request)
        return made
    found = scene.get('requests')
    if isinstance(found, list):
        return {**scene, 'requests': one(found)}
    return {**scene, 'requests': {name: one(each) for name, each in found.items()}} if isinstance(found, dict) else scene


def _going_on(messages, before):
    same = 0
    while isinstance(messages, list) and same < min(len(messages), len(before)) and json.dumps(messages[same]) == json.dumps(before[same]):
        same += 1
    return ({BEFORE: same, THEN: messages[same:]} if same > 1 else messages), messages if isinstance(messages, list) else []


def _whole(messages, before):
    if isinstance(messages, dict) and set(messages) == {BEFORE, THEN}:
        messages = [*before[:messages[BEFORE]], *messages[THEN]]
    return messages, messages if isinstance(messages, list) else []


def write(folder, scenes):
    """Write `scenes`, name by name, into the empty or new `folder`; and read them back, for what is not given back as it was
    written would be compared as something else: a value that looks like one of the forms above is one."""
    _written(folder, scenes)
    found = read(folder)
    wrong = [name for name in {**scenes, **found} if name not in found or name not in scenes or json.dumps(found[name]) != json.dumps(scenes[name])]
    if wrong:
        raise ValueError(f'These are not read back as they were written: {", ".join(wrong)}')


def _written(folder, scenes):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob('*.json'):
        old.unlink()
    scenes = {name: _requests(made, _going_on) for name, made in scenes.items()}
    met = Counter()
    keys = {}

    def key(value):
        """A piece's text, by which it is known again; each piece is counted, and one met before is not looked into."""
        if isinstance(value, dict):
            made = '{' + ','.join(json.dumps(name) + ':' + key(item) for name, item in value.items()) + '}'
        elif isinstance(value, list):
            made = '[' + ','.join(map(key, value)) + ']'
        else:
            return json.dumps(value, ensure_ascii=False)
        keys[id(value)] = made
        return made

    def count(value):
        text = keys.get(id(value)) or (json.dumps(value, ensure_ascii=False) if isinstance(value, str) else None)
        if text is not None and len(text) >= LONG:
            met[text] += 1
            if met[text] > 1:
                return
        if isinstance(value, dict):
            for item in value.values():
                count(item)
        elif isinstance(value, list):
            for item in value:
                count(item)
    for made in scenes.values():
        key(made)
        count(made)
    numbers, kept = {}, []

    def put(value, top=False):
        text = keys.get(id(value)) or (json.dumps(value, ensure_ascii=False) if isinstance(value, str) else None)
        if not top and text is not None and len(text) >= LONG and met[text] > 1:
            if text not in numbers:
                numbers[text] = len(kept)
                kept.append(None)
                kept[numbers[text]] = put(value, True)
            return {KEPT: numbers[text]}
        if isinstance(value, dict):
            return {name: put(item) for name, item in value.items()}
        if isinstance(value, list):
            return [put(item) for item in value]
        if isinstance(value, str) and '\n' in value and len(value) > 60:
            return {LINES: value.split('\n')}
        return value
    for name, made in scenes.items():
        _write(folder / f'{name}.json', put(made))
    _write(folder / f'{KEPT}.json', {str(number): value for number, value in enumerate(kept)})


def _write(path, value):
    """JSON of a line for each piece, short pieces whole on theirs."""
    def lines(value, indent, before, after):
        text = json.dumps(value, ensure_ascii=False)
        if len(text) + indent <= 150 or not isinstance(value, (dict, list)) or not value:
            yield ' ' * indent + before + text + after
            return
        opens, closes = '{}' if isinstance(value, dict) else '[]'
        yield ' ' * indent + before + opens
        items = list(value.items()) if isinstance(value, dict) else [(None, item) for item in value]
        for place, (name, item) in enumerate(items):
            yield from lines(item, indent + 1, '' if name is None else json.dumps(name, ensure_ascii=False) + ': ',
                             ',' if place < len(items) - 1 else '')
        yield ' ' * indent + closes + after
    path.write_text('\n'.join(lines(value, 0, '', '')) + '\n', 'utf-8')


def read(folder):
    """Every scene of a recording, whole, by its name."""
    folder = Path(folder)
    if not (folder / f'{KEPT}.json').exists():
        raise FileNotFoundError(f'{folder} holds no recording')
    kept = json.loads((folder / f'{KEPT}.json').read_text('utf-8'))
    whole = {}

    def back(value):
        if isinstance(value, dict):
            if set(value) == {KEPT} and isinstance(value[KEPT], int):
                number = value[KEPT]
                if number not in whole:
                    whole[number] = back(kept[str(number)])
                return whole[number]
            if set(value) == {LINES}:
                return '\n'.join(value[LINES])
            return {name: back(item) for name, item in value.items()}
        return [back(item) for item in value] if isinstance(value, list) else value
    return {path.stem: _requests(back(json.loads(path.read_text('utf-8'))), _whole) for path in sorted(folder.glob('*.json')) if path.stem != KEPT}
