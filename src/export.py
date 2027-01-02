"""Portable, credential-free conversation snapshots."""
from gettext import gettext as _
import base64
import copy
import json
import re

from .citations import listed, marks, numbered
from .decision import EDGES, parse_questions, parse_result
from .image_generation import LABELS, media_type
from .run_words import plan_markdown


def portable(value):
    if isinstance(value, dict):
        return {k: portable(v) for k, v in value.items()
                if k.lower() not in ('credential_id', 'credential_ref', 'credential', 'credentials',
                                     'api_key', 'api-key', 'authorization', 'access_token', 'password')}
    if isinstance(value, list):
        return [portable(v) for v in value]
    return value


# A type the file names otherwise than the app does, as the files have named it since they were first written.
FILE_KINDS = {'conversation': 'model_conversation'}


def _portable(snapshot):
    """A decision's questions and answers, and an image's settings, are named by the user and hold no
    credential, so they are kept whole."""
    whole = ('options', 'runs') if snapshot.get('kind') in ('decision', 'image') else ()
    kept = portable({key: value for key, value in snapshot.items() if key not in whole})
    kept.update((key, copy.deepcopy(snapshot[key])) for key in whole if key in snapshot)
    return kept


def export_json(snapshot):
    conversation = _portable(copy.deepcopy(snapshot))
    if 'kind' in conversation:
        conversation['kind'] = FILE_KINDS.get(conversation['kind'], conversation['kind'])
    return json.dumps({'format': 'tureen-conversation', 'version': 1,
                       'conversation': conversation}, ensure_ascii=False, indent=2) + '\n'


def _image(index, encoded, kind=None, label='Attachment'):
    """An image as a data URL, of its recorded type or, without one, the type its bytes show."""
    head, _sep, data = encoded.rpartition(',')
    if not kind and head.startswith('data:'):
        kind = head[5:].split(';', 1)[0]
    return f'![{label} {index + 1}](data:{kind or media_type(data)};base64,{data})'


def _text(value):
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _cell(value):
    return _text(value).replace('\\', '\\\\').replace('|', '\\|').replace('\n', '<br>')


def _percent(value):
    return f'{value * 100:.1f}%'


def _shares(values):
    return ', '.join(f'{key} {_percent(value)}' for key, value in sorted(values.items(), key=lambda item: -item[1]))


def _answer(answer):
    """One row of the answers table: the answer, how sure the model is, and what else it said."""
    confidence = '' if answer.confidence is None else _percent(answer.confidence)
    details = []
    if answer.type == 'noul':
        value = _percent(answer.value) + ' yes'
    elif answer.type == 'choice':
        value = answer.value
        details.append(answer.probabilities and 'Probabilities: ' + _shares(answer.probabilities))
    elif answer.type == 'score':
        value = f'{answer.value:.2f}'
        details.append(answer.legend and 'Legend: ' + '; '.join(
            f'{key} = {_text(text)}' for key, text in answer.legend.items()))
        details.append(answer.probabilities and 'Probabilities: ' + _shares(answer.probabilities))
    elif answer.type == 'box':
        value = ', '.join(f'{edge} {answer.box[edge]:.3f}' for edge in EDGES)
    else:
        value = {'refusal': 'Refused', 'missing': 'No answer'}.get(answer.type, 'Invalid answer')
    if answer.extra:
        details.append(json.dumps(answer.extra, ensure_ascii=False))
    return '| ' + ' | '.join(_cell(item) for item in (
        answer.name, answer.type, value, confidence, '\n'.join(filter(None, details)))) + ' |'


def _decision_run(run):
    target = run.get('target') or {}
    heading = filter(None, ('Run {}'.format(run['position'] + 1), target.get('model'),
                            target.get('host_name') or target.get('host')))
    parts = ['## ' + ' · '.join(heading), '', 'Status: ' + run['status'], '', '### State', '']
    parts += ['```json', run['state'], '```', ''] if run['state_mode'] == 'json' else [run['state'], '']
    for index, encoded in enumerate(run.get('images', [])):
        parts += [_image(index, encoded), '']
    parts += ['### Questions', '']
    for name, question in run['questions'].items():
        parts += [f'**{name}** ({question.get("type")})', '']
        if question.get('instructions') is not None:
            parts += [_text(question['instructions']), '']
        criteria = question.get('criteria')
        if criteria:
            pairs = enumerate(criteria) if isinstance(criteria, list) else criteria.items()
            parts += [f'- {key}: {_text(value)}' for key, value in pairs] + ['']
    if run['status'] == 'done':
        try:
            result = parse_result(run['result'], parse_questions(run['questions']))
        except ValueError as exc:
            return parts + ['Error: ' + str(exc), '']
        parts += ['### Answers', '', '| Question | Type | Answer | Confidence | Details |', '|---|---|---|---|---|']
        parts += [_answer(answer) for answer in result.answers] + ['']
        usage = [f'{label}: {value}' for label, value in (
            ('Model', result.model), ('Input tokens', result.input_tokens), ('Output tokens', result.output_tokens),
            ('Cost', None if result.cost is None else f'${result.cost:.6f}')) if value not in (None, '')]
        if usage:
            parts += [' · '.join(usage), '']
    elif run.get('error'):
        parts += ['Error: ' + run['error'], '']
    return parts


def _image_run(run):
    target = run.get('target') or {}
    heading = filter(None, ('Run {}'.format(run['position'] + 1), target.get('model'),
                            target.get('host_name') or target.get('host')))
    parts = ['## ' + ' · '.join(heading), '', 'Status: ' + run['status'], '', '### Prompt', '', run['prompt'], '']
    for index, encoded in enumerate(run.get('references', [])):
        parts += [_image(index, encoded, label='Reference'), '']
    if run.get('options'):
        parts += ['### Settings', '']
        parts += [f'- {LABELS.get(name, name)}: {_text(value)}' for name, value in run['options'].items()] + ['']
    if run.get('images') or run.get('text'):
        parts += ['### Result', '']
        if run.get('text'):
            parts += [run['text'], '']
        for index, image in enumerate(run.get('images', [])):
            parts += [_image(index, image['data'], image.get('media_type'), 'Image'), '']
    cost = (run.get('result') or {}).get('cost')
    if cost is not None:
        parts += [f'Cost: ${cost:.6f}', '']
    if run.get('error'):
        parts += ['Error: ' + run['error'], '']
    return parts


def _escaped(text) -> str:
    """Words that are no markup, a file's or a passage's, as Markdown holds them as they are."""
    return re.sub(r'^(\s*\d+)\.', r'\1\\.', re.sub(r'([\\`*_{}\[\]()<>#+!|~$&=-])', r'\\\1', str(text)), flags=re.M)


def _cited(found) -> list:
    """The list under a reply that cites (`citations.marks`): a number for each `[1]` of its text, what it cites, and the
    words quoted."""
    parts = []
    for number, heading, url, quotes in listed(found, translated=False):
        parts += [f'{number}. {_escaped(heading)}' + (f' · <{url}>' if url and not re.search(r'[\s<>]', url) else ''), '']
        for words, cut in quotes:
            lines = (words.strip() + (' […]' if cut else '')).splitlines()
            parts += ['   > ' + _escaped(line) if line.strip() else '   >' for line in lines] + ['']
    return parts


def _heading_name(name) -> str:
    """A name a model chose (a sub-agent's), as a Markdown heading holds it: one line, with no character that
    Markdown reads as markup."""
    from .notifications import plain
    text = ' '.join(plain(str(name or '')).split())
    return ' '.join(re.sub(r'[\\`*_{}\[\]()<>#+!|~]', '', text).split()) or '?'


def export_markdown(snapshot):
    snapshot = _portable(snapshot)
    parts = ['# ' + snapshot['title'], '']
    for run in snapshot.get('runs', []):
        parts += _image_run(run) if snapshot.get('kind') == 'image' else _decision_run(run)
    model_conversation = snapshot.get('kind') == 'conversation'
    if model_conversation:
        settings = snapshot['options']
        parts += ['Rounds: ' + str(settings['rounds']), '', 'Status: ' + snapshot['run']['status'], '']
        for index, participant in enumerate(settings['participants']):
            parts += ['## Model ' + ('A' if index == 0 else 'B'), '',
                      participant['model'] + ' — ' + participant['host'], '',
                      participant.get('system') or '', '', '```json',
                      json.dumps(participant, ensure_ascii=False, indent=2), '```', '']
    if snapshot.get('kind') == 'agent':
        parts += ['Tools: ' + (', '.join(snapshot['tools']) or 'none'), '']
    if snapshot.get('system'):
        parts += ['## System', '', snapshot['system'], '']
    for message in snapshot.get('messages', []):
        if 'replacedBy' in message:
            continue  # a turn another took the place of: in the JSON file alone
        heading = message.get('model', message['role'].title())
        if message['role'] == 'run':
            heading = 'Run'  # the run's words to its agent: a sub-agent ended (`chat_run.transcript`)
        elif message.get('agent'):
            # A sub-agent's message, after the result of the call that started it: its name, then its model or what
            # the message is (its task, a tool's result).
            heading = 'Sub-agent {} · {}'.format(_heading_name(message['agent']),
                                                 'Task' if message['role'] == 'user' else heading)
        if model_conversation and 'turn' in message:
            heading = 'Round {} · Model {} · Attempt {} · {}'.format(
                message['turn'] // 2 + 1, 'A' if message['participant'] == 0 else 'B', message['attempt'], heading)
        content = message.get('content', '')
        if message['role'] == 'plan':
            # An agent's plan (WP-265): a step a line, as a list, so that each stays a line of its own.
            content = plan_markdown(content)
        elif message['role'] == 'trimmed':
            # Old tool results an agent's run sent in short from here on (`agent.trimming`): each is whole above.
            tokens = message['trimmed'].get('tokens') or {}
            content = 'Old tool results trimmed to make room: {}, about {} tokens became about {}.'.format(
                ', '.join(dict.fromkeys(each.get('handle') or each.get('read') or each['name'] for each in message['trimmed'].get('results') or ())), tokens.get('results'),
                tokens.get('lines'))
        found = marks(content, (message.get('response_metadata') or {}).get('citations')) if message['role'] == 'assistant' else []
        parts += ['## ' + heading, '', numbered(content, found) if found else content, '', *_cited(found)]
        tokens = (message.get('summary') or {}).get('tokens') if message['role'] == 'summary' else None
        if isinstance(tokens, dict):
            # One made before the context was full: asked for, or Autocompact's (`agent.summary.EARLY`).
            early = message['summary'].get('reason') in ('asked', 'auto')
            parts += [('Compacted: about {} tokens became about {}.' if early else
                       'Compacted to fit the model’s context: about {} tokens became about {}.').format(
                tokens.get('summarised'), tokens.get('summary')), '']
        rebuilt = (message.get('summary') or {}).get('rebuilt') if message['role'] == 'summary' else None
        if type(rebuilt) is int:  # from the full history, and not from an earlier summary (WP-343)
            parts += ['Rebuilt from the full history, in {} request{} to the model.'.format(
                rebuilt, '' if rebuilt == 1 else 's'), '']
        if 'undoneBy' in message:  # made between runs, and undone before the next message (WP-342)
            parts += ['This compact was undone: the model is sent the earlier work again.', '']
        for index, encoded in enumerate(message.get('images', [])):
            parts += [_image(index, encoded), '']
        # A PDF as a link of its own type, never as an image; numbered after the message's images.
        for index, encoded in enumerate(message.get('documents', []), len(message.get('images', []))):
            parts += [f'[Attachment {index + 1}](data:application/pdf;base64,{encoded.rpartition(",")[2]})', '']
        # A text attached, as a link that holds it, after the PDFs: what a server gave, and not the message's own words.
        for index, given in enumerate(message.get('texts', []),
                                      len(message.get('images', [])) + len(message.get('documents', []))):
            data = base64.b64encode(given['text'].encode('utf-8')).decode('ascii')
            source = f', from {_heading_name(given["server"])}' if given['server'] else ''
            parts += [f'[Attachment {index + 1}: {_heading_name(given["name"] or "Text")}{source}]'
                      f'(data:text/plain;charset=utf-8;base64,{data})', '']
        metadata = message.get('response_metadata') or {}
        if metadata.get('status'):
            parts += ['Status: ' + metadata['status'], '']
        for hit in (metadata.get('retrieval') or {}).get('hits', []):
            parts += ['### ' + str(hit.get('label', hit.get('id', 'Source'))), '',
                      str(hit.get('title', '')), '', hit.get('text', ''), '']
    document = snapshot.get('planDocument')
    if document:
        # The session's plan document (WP-330), as it was written.
        parts += [f"## Plan document, version {document['version']}", '', document['text'], '']
    return '\n'.join(parts)


def session_snapshot(runs, read_artifact, host_name, session):
    """What export writes of a listed session (a run store row), by its kind's `snapshot` over its runs, read from
    the run store `runs`; `read_artifact` gives an artifact's bytes, `host_name` a host's name. An agent's session with a
    plan document (WP-330) has the newest version as `planDocument`: `{version, at, taskId, text}`."""
    from . import chat_run, comparison, decision_run, image_run, model_conversation
    from .agent import loop
    exports = {'decision': decision_run.snapshot, 'image': image_run.snapshot, 'comparison': comparison.snapshot,
               'conversation': model_conversation.snapshot, 'chat': chat_run.snapshot, 'agent': loop.snapshot}
    read, _before = runs.read_session(session['id'])
    made = exports[session['kind']](session, read, read_artifact, host_name)
    document = runs.plan_document(session['id']) if session['kind'] == 'agent' else None
    if document is not None:
        made['planDocument'] = {'version': document['version'], 'at': document['at'], 'taskId': document['run_id'],
                                'text': document['text']}
    return made


def choose_export(parent, engine, submit, chat_id, format):
    """Ask where to save a listed session, exported as `format`. The engine writes the text as an artifact
    (`sessions/export`); it is read back in pieces on a worker (`submit`) and saved where the user chose."""
    from gi.repository import Gtk, Gio, GLib
    from .engine.artifacts import read_whole
    from .widgets.feedback import toast
    dialog = Gtk.FileDialog(title=_('Export Conversation'), initial_name='conversation.' + ('json' if format == 'json' else 'md'))
    def chosen(dialog, result):
        try:
            file = dialog.save_finish(result)
        except GLib.Error:
            return
        def write():
            try:
                made = engine.export_session({'contextId': chat_id, 'format': format})
                data, _type = read_whole(engine, made['artifactId'])
                file.replace_contents(data, None, False, Gio.FileCreateFlags.REPLACE_DESTINATION, None)
                GLib.idle_add(toast, parent, _('Conversation exported'))
            except Exception as exc:
                GLib.idle_add(toast, parent, str(exc))
        submit(write)
    dialog.save(parent, None, chosen)



def recipe_json(document):
    """A recipe's document as its file holds it: the document as stored, format 1, pretty-printed."""
    return json.dumps(document, ensure_ascii=False, indent=2) + '\n'


def agent_json(document):
    """A saved agent's document as its file holds it: the document as stored, format 1, pretty-printed, as a
    recipe's (`recipe_json`)."""
    return recipe_json(document)


# How many bytes of a recipe's or an agent's file's name its name may give, before `.json`.
NAME_BYTES = 200
# The most of a file read as a recipe or an agent: a pretty-printed export takes more than the compact document the
# engine's check bounds (`agent.recipe.MOST_BYTES`, an agent's too), which judges the size of what is read.
READ_TIMES = 4


def _file_name(name, fallback, ending='.json'):
    kept = ''.join('_' if character in '/\\' or not character.isprintable() else character for character in name or '')
    kept = kept.strip(' .')
    cut = kept.encode('utf-8')[:NAME_BYTES].decode('utf-8', 'ignore').strip(' .')
    return (cut or fallback) + ending


def recipe_file_name(name):
    """The name a recipe's file is offered under: its name, with nothing a file's name cannot hold, cut to
    `NAME_BYTES` bytes of UTF-8 (never inside a character), and `.json`."""
    return _file_name(name, 'recipe')


def agent_file_name(name):
    """The name a saved agent's file is offered under, made as a recipe's (`recipe_file_name`)."""
    return _file_name(name, 'agent')


def plan_file_name(title):
    """The name a version of a plan document is offered under: its title, made as a recipe's name is, and `.md`."""
    return _file_name(title, 'plan', '.md')


def diagram_file_name(title, kind):
    """The name a diagram is offered under: its title, made as a recipe's name is, and its kind's ending."""
    return _file_name(title, 'diagram', '.' + kind)


def _most_read():
    """The most bytes of a file read as a recipe or an agent."""
    from .agent.recipe import MOST_BYTES
    return READ_TIMES * MOST_BYTES


def _read_document(data, larger, not_one):
    """What a file holds: (a JSON object, None), or (None, words): `larger()` past `_most_read`, not text in UTF-8,
    not JSON, or `not_one()` for JSON that is no object."""
    if len(data) > _most_read():
        return None, larger()
    try:
        text = data.decode('utf-8-sig')
    except UnicodeDecodeError:
        return None, _('This file is not text in UTF-8.')
    try:
        found = json.loads(text)
    except json.JSONDecodeError as exc:
        return None, _('This file is not JSON: line {0}, column {1}.').format(exc.lineno, exc.colno)
    except (ValueError, RecursionError):
        return None, _('This file is not JSON.')
    if not isinstance(found, dict):
        return None, not_one()
    return found, None


def read_recipe(data):
    """What a recipe's file holds: (the document, None), or (None, the words of why it cannot be a recipe): larger
    than `READ_TIMES` times what a recipe may hold, not text in UTF-8, not JSON, or not a JSON object. Its size and
    shape are otherwise the engine's checks' to judge."""
    return _read_document(
        data, lambda: _('This file is larger than {0} KiB: it cannot be a recipe.').format(_most_read() // 1024),
        lambda: _('This file is not a recipe.'))


def read_agent(data):
    """What a saved agent's file holds, read as a recipe's is (`read_recipe`), in an agent's words."""
    return _read_document(
        data, lambda: _('This file is larger than {0} KiB: it cannot be an agent.').format(_most_read() // 1024),
        lambda: _('This file is not an agent.'))


def _choose_import(parent, submit, done, title, read_document):
    """Ask which file to import from; read it on a worker (`submit`), at most one byte more than `read_document`
    takes, and give `done(document, refusal)` on the main loop."""
    from gi.repository import Gtk, GLib
    most = _most_read()
    dialog = Gtk.FileDialog(title=title)

    def chosen(dialog, result):
        try:
            file = dialog.open_finish(result)
        except GLib.Error:
            return
        if file is None:
            return

        def read():
            try:
                stream, pieces, size = file.read(None), [], 0
                try:
                    while size <= most:
                        piece = stream.read_bytes(most + 1 - size, None).get_data() or b''
                        if not piece:
                            break
                        pieces.append(piece)
                        size += len(piece)
                finally:
                    stream.close(None)
                made = read_document(b''.join(pieces))
            except GLib.Error as exc:
                made = (None, exc.message or _('Error occurred.'))
            GLib.idle_add(lambda: done(*made) and False)
        submit(read)
    dialog.open(parent, None, chosen)


def choose_recipe_import(parent, submit, done):
    """Ask which file to import a recipe from; read it on a worker (`submit`), at most one byte more than
    `read_recipe` takes, and give `done(document, refusal)` on the main loop."""
    _choose_import(parent, submit, done, _('Import Recipe'), read_recipe)


def choose_agent_import(parent, submit, done):
    """Ask which file to import a saved agent from, read as a recipe's is (`choose_recipe_import`), with
    `read_agent`."""
    _choose_import(parent, submit, done, _('Import Agent'), read_agent)


def choose_save(parent, submit, title, name, data, done):
    """Ask where to save `data`, offering `name`, and write it there on a worker (`submit`); `done(error)` on the main loop
    once it is written, with None or the words of why it is not. Nothing where the person chose no place. `data` may be a
    function, which makes it on the worker."""
    from gi.repository import Gio, GLib, Gtk
    dialog = Gtk.FileDialog(title=title, initial_name=name)

    def chosen(dialog, result):
        try:
            file = dialog.save_finish(result)
        except GLib.Error:
            return

        def write():
            error = None
            try:
                made = data() if callable(data) else data
                file.replace_contents(made, None, False, Gio.FileCreateFlags.REPLACE_DESTINATION, None)
            except Exception as exc:
                error = (exc.message if isinstance(exc, GLib.Error) else str(exc)) or _('Error occurred.')
            GLib.idle_add(lambda: done(error) and False)
        submit(write)
    dialog.save(parent, None, chosen)


def _choose_export(parent, submit, get, title, file_name, exported, gone):
    """Ask where to save what `get()` reads on a worker (`submit`), a stored record with its `name` and `document`
    (None: gone), offering `file_name(name)`; it is written on a worker as JSON (`recipe_json`). What happens is said
    in the window's plain words (`say`): `exported`, `gone`, or what went wrong."""
    from gi.repository import GLib

    def say(words):
        parent.say(words)
        return False

    def read():
        try:
            found, error = get(), None
        except Exception as exc:
            found, error = None, str(exc) or _('Error occurred.')
        GLib.idle_add(lambda: ask(found, error) and False)

    def ask(found, error):
        if found is None:
            say(error or gone)
            return
        choose_save(parent, submit, title, file_name(found['name']), recipe_json(found['document']).encode('utf-8'),
                    lambda error: say(exported if error is None else error))
    submit(read)


def choose_recipe_export(parent, engine, submit, recipe_id):
    """Ask where to save a stored recipe, offering its name; its document is read (`recipes/get`) and written as
    `recipe_json` on a worker (`submit`). What happens is said in the window's plain words (`say`)."""
    _choose_export(parent, submit, lambda: engine.get_recipe({'id': recipe_id}), _('Export Recipe'),
                   recipe_file_name, _('Recipe exported'), _('This recipe no longer exists.'))


def choose_agent_export(parent, engine, submit, agent_id):
    """Ask where to save a saved agent, offering its name; its document is read (`agents/get`) and written as
    `agent_json` on a worker (`submit`), as a recipe's is (`choose_recipe_export`)."""
    _choose_export(parent, submit, lambda: engine.get_agent({'id': agent_id}), _('Export Agent'),
                   agent_file_name, _('Agent exported'), _('This agent no longer exists.'))
