"""Editors and transcript cards for the manual tool-calling playground, and how the result of a call of one of
Tureen's own tools is shown on its card (`tool_renderers`): a file tool's change as its diff, a command's and a git
operation's how it ended and the end of its output, each kept whole behind Open Whole (`WholeText`)."""
from gettext import gettext as _, ngettext
from decimal import Decimal, InvalidOperation
import json
import logging
from gi.repository import Adw, GLib, Gtk
from ..agent.presets import SKILL_TOOLS
from ..artifact_ids import parse_artifact_url
from ..engine import events as ev
from ..model_summary import amount
from ..notifications import plain
from ..rule_words import skill_file_words
from ..run_words import origin_words, stale_session, stale_words
from ..tools.types import ORIGINS
from . import timeline as tl
from .decision_images import Bounded, load
from .json_view import TextEditor, code_view, diff_view
from .other_sessions import SessionLine
from ..tool_calling import EXAMPLE_TOOLS, parse_tools, valid_call

log = logging.getLogger(__name__)

# The side a tool's image is shown at, at most.
IMAGE_SIDE = 240


class ToolsEditor(TextEditor):
    def __init__(self, text, on_apply):
        super().__init__(text, on_apply, title=_('Tool Definitions'), validate=parse_tools,
                         import_title=_('Import Tools'),
                         hint=_('Define an Ollama tools array. Results are supplied manually. Example prompt: Read calculator.py, fix add so it adds instead of subtracting, then run python3 -m unittest -v.'))
        example = Gtk.Button(label=_('Example'))
        example.connect('clicked', lambda *args: self.editor.get_buffer().set_text(EXAMPLE_TOOLS))
        export = Gtk.Button(label=_('Export…'))
        export.connect('clicked', lambda *args: self.export_text(_('Export Tools'), 'tools.json'))
        actions = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, column_spacing=6, row_spacing=6,
                              min_children_per_line=1, max_children_per_line=2, halign=Gtk.Align.START)
        actions.append(example)
        actions.append(export)
        self.content_box.prepend(actions)


def text_block(text):
    view = code_view()
    view.get_buffer().set_text(text)
    return Gtk.ScrolledWindow(child=view, min_content_height=60, max_content_height=180,
                             propagate_natural_height=True, hscrollbar_policy=Gtk.PolicyType.NEVER)


class ToolCallsView(Gtk.Box):
    """A round of calls a model made: each with its arguments and how it was checked, the result given for it,
    and, while the round waits, a button to enter each result, Continue and Cancel Tool Round.

    `calls` are the host's calls as it made them and `validation` each one's check (`tool_calling.inspect_calls`);
    `save_result(index, text)`, `continue_round()` and `cancel_round()` are the owner's."""
    def __init__(self, calls, validation, save_result, continue_round, cancel_round):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12, hexpand=True)
        self.calls, self.validation = calls, validation
        self.save_result = save_result
        self.state, self.results = 'pending', [None] * len(calls)
        self.dialog = None
        self.buttons = []
        self.displays = []
        self.status = Gtk.Label(xalign=0, wrap=True)
        self.append(self.status)
        for index, call in enumerate(calls):
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            name = call['function']['name'] if valid_call(call) else _('Malformed tool call')
            box.append(Gtk.Label(label=_('Tool {0}: {1}').format(index + 1, name), xalign=0, wrap=True, selectable=True))
            raw = json.dumps(call, ensure_ascii=False, indent=2)
            arguments = json.dumps(call['function']['arguments'], ensure_ascii=False, indent=2) if valid_call(call) else raw
            box.append(text_block(arguments))
            box.append(Gtk.Label(label=validation[index]['message'], xalign=0, wrap=True, selectable=True))
            actions = Gtk.Box(spacing=6)
            copy = Gtk.Button(label=_('Copy Call'))
            copy.connect('clicked', lambda button, raw=raw: button.get_clipboard().set(raw))
            actions.append(copy)
            result = Gtk.Button(label=_('Enter Result…'))
            result.connect('clicked', self.edit_result, index)
            actions.append(result)
            self.buttons.append(result)
            box.append(actions)
            display = Gtk.Label(xalign=0, wrap=True, selectable=True)
            box.append(display)
            self.displays.append(display)
            frame = Gtk.Frame(child=box)
            box.set_margin_top(12)
            box.set_margin_bottom(12)
            box.set_margin_start(12)
            box.set_margin_end(12)
            self.append(frame)
        # Who answers the results: the model the round's run was sent to, whatever the panel holds now.
        self.answerer = Gtk.Label(xalign=0, wrap=True, css_classes=['dim-label'])
        self.append(self.answerer)
        self.actions = Gtk.Box(spacing=6)
        self.continue_button = Gtk.Button(label=_('Continue'))
        self.continue_button.add_css_class('suggested-action')
        self.continue_button.connect('clicked', lambda *args: continue_round())
        self.cancel_button = Gtk.Button(label=_('Cancel Tool Round'))
        self.cancel_button.connect('clicked', lambda *args: cancel_round())
        self.actions.append(self.continue_button)
        self.actions.append(self.cancel_button)
        self.append(self.actions)
        self.update('pending', self.results, False)

    def update(self, state, results, editable, answerer=None):
        """Show the round as it is: `state` is pending, submitted, cancelled, incomplete or invalid, `results`
        each call's text, None for one not given, and `answerer` the model that Continue sends them to."""
        self.state, self.results = state, list(results)
        labels = {'pending': _('Awaiting manual tool results'), 'submitted': _('Tool results submitted'),
                  'cancelled': _('Tool round cancelled'), 'incomplete': _('Incomplete tool calls'),
                  'invalid': _('Malformed tool calls cannot be continued')}
        self.status.set_text(labels[state])
        pending = state == 'pending'
        self.actions.set_visible(pending)
        self.actions.set_sensitive(editable)
        self.answerer.set_visible(pending and bool(answerer))
        self.answerer.set_text(_('Continue sends the results to {0}.').format(answerer) if answerer else '')
        self.continue_button.set_sensitive(editable and all(r is not None for r in self.results))
        for index, button in enumerate(self.buttons):
            result = self.results[index]
            button.set_visible(pending)
            button.set_sensitive(editable)
            button.set_label(_('Edit Result…') if result is not None else _('Enter Result…'))
            self.displays[index].set_text(_('Saved mock result: {0}').format(result if result else _('(empty)'))
                                          if result is not None else '')

    def edit_result(self, button, index):
        if not button.get_sensitive() or self.dialog is not None:
            return
        def apply(text):
            self.save_result(index, text)
        self.dialog = TextEditor(self.results[index] or '', apply, title=_('Mock Tool Result'),
                                 hint=_('Enter the result to send to the model. Text, JSON, and empty results are accepted. No tool is executed.'),
                                 apply_label=_('Save Result'))
        self.dialog.connect('closed', lambda *args: setattr(self, 'dialog', None))
        self.dialog.present(self)

    def close_editor(self):
        if self.dialog is not None:
            self.dialog.close()


# The results of Tureen's own tools, on a call's compact card. A result is untrusted, whoever made it: every text is
# set as plain text, never as markup, and an address is shown as text to select, never as a link; nothing in a
# result is opened or fetched, but an image the result names as an artifact of the session, read through the engine.

def _ours(fields):
    return (fields.get('metadata') or {}).get(ev.TUREEN) or {}


def _result_text(fields):
    """What the model read of the call, as text."""
    result = fields.get('result')
    if isinstance(result, str):
        return result
    return ''.join(part.get('text', '') for part in result or () if isinstance(part, dict) and part.get('type') == 'text')


def figures(fields, host_name):
    """A line naming the host and the model a tool asked, with the name the call gave where the model asked is
    another (`namedModel`, WP-276), and what the call cost, where the result says them."""
    ours = _ours(fields)
    said = []
    model = ours.get('model')
    if isinstance(model, str) and isinstance(ours.get('namedModel'), str):
        model = _('{0} (named “{1}”)').format(model, ours['namedModel'])
    if isinstance(ours.get('host'), str) and isinstance(model, str):
        said.append(f'{host_name(ours["host"]) or ours["host"]} · {model}')
    elif isinstance(model, str):
        said.append(model)
    cost = ours.get('cost')
    if isinstance(cost, dict):
        try:
            said.append(_('Cost: ${0}').format(amount(Decimal(str(cost.get('amount'))))))
        except (InvalidOperation, ValueError, TypeError):
            pass
    return tl._label(label='\n'.join(said), css_classes=['dim-label', 'caption']) if said else None


def _box(*widgets):
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    for widget in widgets:
        if widget is not None:
            box.append(widget)
    return box


def text_result(fields, host_name=lambda host_id: None):
    """The smallest honest form of a result: the words the model read (its start, the whole when opened), then
    the host, model and cost where the result names them. `generate_text`, `decide`, `list_models` and any tool
    with no form of its own."""
    text = _result_text(fields)
    return _box(tl._text(text) if text else None, figures(fields, host_name))


def _image(artifact_id, read, submit):
    """An image of the session, read as every view reads one (`decision_images.load`: kept at most `KEPT_SIDE`)
    and shown at most `IMAGE_SIDE` either way, a small one at its own size."""
    picture = Gtk.Picture(content_fit=Gtk.ContentFit.SCALE_DOWN, can_shrink=True, halign=Gtk.Align.START,
                          valign=Gtk.Align.START)
    load(artifact_id, lambda seen: picture.set_paintable(Bounded(seen.texture, IMAGE_SIDE) if seen else None),
         submit, lambda: read(artifact_id))
    return picture


def image_result(fields, read, submit, host_name=lambda host_id: None):
    """An image a tool showed or made, read from its artifact by id; the handles of every image it made named,
    then the words the model read. `view_image` and `generate_image`."""
    ours = _ours(fields)
    try:
        artifact_id = parse_artifact_url(ours.get('artifactUrl'))
    except ValueError:
        artifact_id = None
    images = (ours.get('structured') or {}).get('images') if isinstance(ours.get('structured'), dict) else None
    handles = [handle for handle in images or () if isinstance(handle, str)] or (
        [ours['artifact']] if isinstance(ours.get('artifact'), str) else [])
    shown = _image(artifact_id, read, submit) if artifact_id and fields.get('ending') in (None, ev.ENDED_OK) else None
    named = tl._label(label=', '.join(handles), css_classes=['dim-label']) if handles else None
    return _box(shown, named, text_result(fields, host_name))


def passages_result(fields, host_name=lambda host_id: None):
    """Passages a search found, as a list: each its title, score and pages, where it came from as text, and
    its text. A result too large to keep its passages in the log shows its words."""
    structured = _ours(fields).get('structured')
    hits = structured.get('hits') if isinstance(structured, dict) else None
    if not isinstance(hits, list) or fields.get('ending') not in (None, ev.ENDED_OK):
        return text_result(fields, host_name)
    if not hits:
        return text_result(fields, host_name)
    origins = (_ours(fields).get('facts') or {}).get(ORIGINS) or {}
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    for number, hit in enumerate(hits, 1):
        if not isinstance(hit, dict):
            continue
        heading = f'[{number}] {hit.get("title") or ""}'
        if isinstance(hit.get('score'), (int, float)):
            heading += ' · ' + _('Similarity: {0:.4f}').format(hit['score'])
        pages = ', '.join(str(page) for page in hit.get('pages') or () if isinstance(page, (int, str)))
        if pages:
            heading += ' · ' + _('Pages: {0}').format(pages)
        item = _box(tl._label(label=heading, css_classes=['heading']))
        source = hit.get('web_source')
        if isinstance(source, dict) and isinstance(source.get('final_url'), str):
            item.append(tl._label(label=source['final_url'], css_classes=['dim-label', 'caption']))
        origin = origin_words(origins.get(hit.get('document_id')))
        if origin:
            item.append(tl._label(label=plain(origin), css_classes=['dim-label', 'caption']))
        text = hit.get('text') if isinstance(hit.get('text'), str) else ''
        if text:
            item.append(tl._text(text))
        box.append(item)
    return box


def page_result(fields, host_name=lambda host_id: None):
    """A fetched page: its title, its address as text (the address a model asked for or a server sent: never a
    link), and its text as the model read it, cut for display, with the handle that holds it whole."""
    ours = _ours(fields)
    structured = ours.get('structured')
    if not isinstance(structured, dict) or fields.get('ending') not in (None, ev.ENDED_OK):
        return text_result(fields, host_name)
    title = structured.get('title') if isinstance(structured.get('title'), str) else ''
    url = structured.get('url') if isinstance(structured.get('url'), str) else ''
    text = _result_text(fields)
    # The words a model read are the title and the address on lines of their own, a blank line, the text, then the
    # structured value: the text alone is shown under the title and address.
    tail = '\n' + json.dumps(structured, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    if text.endswith(tail):
        text = text[:-len(tail)]
    if text.startswith(f'{title}\n{url} (') and '\n\n' in text:
        text = text.split('\n\n', 1)[1]
    handle = ours.get('artifact') if isinstance(ours.get('artifact'), str) else None
    return _box(tl._label(label=title, css_classes=['heading']) if title else None,
                tl._label(label=url, css_classes=['dim-label']) if url else None,
                tl._text(text) if text else None,
                tl._label(label=_('The whole text is {0}.').format(handle), css_classes=['dim-label', 'caption'])
                if handle else None)


def message_result(fields, host_name=lambda host_id: None):
    """What `notify` told the person (`tools.notify`, WP-372): the call's own title and message, as text, whether or not a
    notification was sent, then the words the model read, which say it."""
    try:
        given = json.loads(fields.get('arguments') or '{}')
    except ValueError:
        given = None
    given = given if isinstance(given, dict) else {}
    title, message = (plain(given[key]).strip() if isinstance(given.get(key), str) else '' for key in ('title', 'message'))
    return _box(tl._label(label=title, css_classes=['heading']) if title else None, tl._text(message) if message else None,
                text_result(fields, host_name))


def document_result(fields, read, submit, host_name=lambda host_id: None):
    """What `read_document` gave (`tools.documents`): a document's title, the pages it covers, its web address as text,
    and the text alone, without the words around it a model reads; an image document's title, image and caption; or a
    collection's name and its documents' titles. The handle that holds what was given is named."""
    ours = _ours(fields)
    structured = ours.get('structured')
    if not isinstance(structured, dict) or fields.get('ending') not in (None, ev.ENDED_OK):
        return text_result(fields, host_name)
    document, kind = structured.get('document'), structured.get('kind')
    if kind == 'documents':
        collection = structured.get('collection')
        name = collection.get('name') if isinstance(collection, dict) else None
        titles = [each['title'] for each in structured.get('documents') or () if isinstance(each, dict)
                  and isinstance(each.get('title'), str)]
        if not isinstance(name, str) or not titles:
            return text_result(fields, host_name)
        return _box(tl._label(label=name, css_classes=['heading']), tl._text('\n'.join(titles)))
    if not isinstance(document, dict) or not isinstance(document.get('title'), str) or kind not in ('text', 'image'):
        return text_result(fields, host_name)
    handle = ours.get('artifact') if isinstance(ours.get('artifact'), str) else None
    title = tl._label(label=document['title'], css_classes=['heading'])
    named = tl._label(label=handle, css_classes=['dim-label', 'caption']) if handle else None
    if kind == 'image':
        artifact_id = _kept(fields)
        caption = structured.get('caption') if isinstance(structured.get('caption'), str) else ''
        return _box(title, _image(artifact_id, read, submit) if artifact_id else None,
                    tl._text(caption) if caption else None, named)
    start, end = structured.get('offset'), structured.get('end')
    url = structured.get('url') if isinstance(structured.get('url'), str) else ''
    # The words a model read are a line that says where the page stands, a blank line, the document's title as a passage
    # has it, its address, the text, a note, then the structured value.
    text = _result_text(fields).partition('\n\n')[2].partition('\n')[2]
    if url:
        text = text.partition('\n')[2]
    text = text[:end - start] if isinstance(start, int) and isinstance(end, int) and end > start else ''
    if not text.strip():
        return text_result(fields, host_name)
    pages = ', '.join(str(page) for page in structured.get('pages') or () if isinstance(page, int))
    return _box(title, tl._label(label=_('Pages: {0}').format(pages), css_classes=['dim-label']) if pages else None,
                tl._label(label=url, css_classes=['dim-label', 'caption']) if url else None, tl._text(text), named)


def search_result(fields, host_name=lambda host_id: None):
    """A search a model's host made (`tools.host_search`): its query, and each title and address it found, as text
    (the reply's sources are its links)."""
    ours = _ours(fields)
    structured = ours.get('structured')
    if not isinstance(structured, dict) or fields.get('ending') not in (None, ev.ENDED_OK):
        return text_result(fields, host_name)
    query = structured.get('query') if isinstance(structured.get('query'), str) else ''
    found = [item for item in structured.get('results') or () if isinstance(item, dict)
             and isinstance(item.get('url'), str)]
    lines = [tl._label(label=query, css_classes=['heading']) if query else None]
    for item in found:
        title = item.get('title') if isinstance(item.get('title'), str) else ''
        lines += [tl._label(label=title) if title else None, tl._label(label=item['url'], css_classes=['dim-label'])]
    if structured.get('results') is None:  # the host does not say (Gemini's: the reply's sources are its first's)
        lines.append(tl._label(label=_('The host does not say what the search found.'), css_classes=['dim-label']))
    elif not found:
        lines.append(tl._label(label=_('The search found nothing.'), css_classes=['dim-label']))
    return _box(*lines)


class WholeText(Adw.Dialog):
    """What a call kept whole as a text artifact (a diff, a command's output), read through the engine by its id on a
    worker (`read(artifact_id)`, which `submit` runs) and shown read-only, as plain text, in a fixed-width font, every
    character that could change how it reads shown as its code point (`timeline.visible`)."""

    def __init__(self, title: str, artifact_id: str, read, submit) -> None:
        super().__init__(title=title, content_width=760, content_height=560)
        self.artifact_id = artifact_id
        self.closed = False
        self.connect('closed', lambda *args: setattr(self, 'closed', True))
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        self.status = tl._label(label=_('Loading…'), css_classes=['dim-label'], margin_start=12, margin_end=12)
        self.view = code_view(language=None)
        self.view.set_direction(Gtk.TextDirection.LTR)
        self.view.set_monospace(True)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.append(self.status)
        box.append(Gtk.ScrolledWindow(child=self.view, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER))
        view.set_content(box)
        self.set_child(view)
        self.text: str = ''
        self.loaded = False

        def work():
            try:
                data, error = read(artifact_id), None
            except Exception as exc:
                data, error = None, exc
            GLib.idle_add(lambda: self._read(data, error) and False)
        try:
            submit(work)
        except RuntimeError as exc:  # the workers were shut down as the application quit
            self._read(None, exc)

    def _read(self, data, error) -> None:
        if self.closed:
            return
        if error is not None or data is None:
            log.warning('A kept text could not be read: %s', error)
            self.status.set_text(_('It could not be read.'))
            return
        self.text = tl.visible(bytes(data).decode('utf-8', 'replace'))
        self.view.get_buffer().set_text(self.text)  # plain text, nothing in it markup, every mark shown
        self.status.set_visible(False)
        self.loaded = True


def show_stored(opener, name: str, artifact_id: str, read, submit, shown=lambda dialog: None) -> None:
    """The stored text a line of `timeline.PutIn` names, whole in a dialog titled by its handle (`WholeText`) over
    `opener`, once it is read; where it cannot be read (it is gone), nothing opens. `shown` is given the dialog."""
    def done(data) -> bool:
        if data is not None and opener.get_root() is not None:
            dialog = WholeText(name, artifact_id, lambda _artifact_id: data, submit)
            shown(dialog)
            dialog.present(opener)
        return GLib.SOURCE_REMOVE

    def work():
        try:
            data = read(artifact_id)
        except Exception as exc:
            log.warning('A stored text could not be read: %s', exc)
            data = None
        GLib.idle_add(done, data)
    try:
        submit(work)
    except RuntimeError:  # the workers were shut down as the application quit
        pass


def _kept(fields):
    """The id of the artifact a call kept whole (`artifactUrl`), or None."""
    try:
        return parse_artifact_url(_ours(fields).get('artifactUrl'))
    except ValueError:
        return None


def whole_button(fields, label, title, read, submit):
    """A button that shows what the call kept whole (`WholeText`), or None where it kept nothing."""
    artifact_id = _kept(fields)
    if artifact_id is None:
        return None
    button = Gtk.Button(label=label, halign=Gtk.Align.START)

    def opened(*_args):
        dialog = WholeText(title, artifact_id, read, submit)
        button.dialog = dialog  # for tests: the dialog the button opened last
        dialog.present(button.get_root())
    button.connect('clicked', opened)
    return button


def file_result(fields, read, submit, host_name=lambda host_id: None, names=None):
    """A `write` or `edit` (a block's too) as its step shows it: what the model read of it, its diff when the result
    holds it (`tools.os_write`: after a blank line, when it is not too long), and the whole diff behind Open Whole
    Diff. A call that failed or was refused shows its words, after a line for the person where the file was not what the
    agent last saw (WP-440): who changed it, a session by its title as `names` (`other_sessions.SessionNames`) reads it now."""
    text = _result_text(fields)
    if fields.get('ending') not in (None, ev.ENDED_OK):
        facts = _facts(fields)
        why = (SessionLine(lambda title: stale_words(facts, title) or '', names, stale_session(facts))
               if stale_words(facts) else None)
        return _box(why, text_result(fields, host_name))
    words, _gap, diff = text.partition('\n\n')
    lines = diff.split('\n') if diff else []
    shows_diff = bool(lines) and all(line[:1] in ('+', '-', ' ', '@', '\\') or not line for line in lines)
    if not shows_diff:
        words = text
    return _box(tl._text(tl.visible(words)) if words else None, diff_view(diff) if shows_diff else None,
                whole_button(fields, _('Open Whole Diff'), _('Diff'), read, submit))


def _facts(fields):
    found = _ours(fields).get('facts')
    return found if isinstance(found, dict) else {}


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def running_words() -> str:
    """What a command's step says of one kept running past its call (WP-266), as the terminal says it too."""
    return _('Still running when the call returned.')


def ran_words(facts) -> list:
    """How a command or a git operation ended, from its result's facts (`ToolResult.facts`), as (words, warning)
    lines: its exit code or the signal that ended it, stopped at its time limit or cancelled, where it ran, for how
    long or that it was still running as its call returned, and the processes it started that were still running as it
    ended."""
    lines = []
    if facts.get('timedOut'):
        lines.append((_('Stopped at its time limit.'), True))
    elif facts.get('cancelled'):
        lines.append((_('Stopped before it finished: the call was cancelled.'), True))
    if _number(facts.get('exitCode')):
        lines.append((_('Exit code {0}').format(facts['exitCode']), facts['exitCode'] != 0))
    elif _number(facts.get('signal')):
        lines.append((_('Ended by signal {0}').format(facts['signal']), True))
    if 'contained' in facts:
        if not facts.get('contained'):
            lines.append((_('It ran on this computer, not contained.'), True))
        elif facts.get('network'):
            lines.append((_('It ran in a sandbox with the network on.'), False))
        else:
            lines.append((_('It ran in a sandbox with no network.'), False))
    elif 'operation' in facts:
        lines.append((_('It ran on this computer, outside the sandbox.'), False))
    seconds = facts.get('seconds')
    if facts.get('running') is True:  # kept running past its call (WP-266)
        lines.append((running_words(), False))
    elif _number(seconds):
        whole = round(seconds)
        lines.append((ngettext('It took {0} second.', 'It took {0} seconds.', whole).format(whole) if whole >= 1
                      else _('It took less than a second.'), False))
    left = [pid for pid in facts.get('left') or () if _number(pid)]
    if left:
        lines.append((ngettext('{0} process it started was still running as it ended, and may stay until it ends by '
                               'itself.', '{0} processes it started were still running as it ended, and may stay '
                               'until they end by themselves.', len(left)).format(len(left)), True))
    return lines


def ran_result(fields, read, submit, host_name=lambda host_id: None):
    """A `shell` or `git` call as its step shows it: the git operation, the skill whose file it named, how it
    ended (`ran_words`), then what the model read (the end of the output, in a fixed-width font), and the whole output behind Open Whole Output."""
    facts = _facts(fields)
    lines = []
    if isinstance(facts.get('operation'), str):
        lines.append(tl._label(label=_('Operation: git {0}').format(tl.plain(facts['operation'])),
                               css_classes=['heading']))
    lines += _skill_lines(facts)
    for words, warning in ran_words(facts):
        lines.append(tl._label(label=words, css_classes=['warning' if warning else 'dim-label']))
    text = tl.visible(_result_text(fields))
    shown = tl._text(text) if text else None
    if shown is not None:
        (shown.preview if isinstance(shown, tl.LongText) else shown).add_css_class('monospace')
    return _box(*lines, shown, whole_button(fields, _('Open Whole Output'), _('Output'), read, submit))


def _skill_lines(facts):
    return [tl._label(label=words) for words in skill_file_words(facts, tl.visible_line)]


def command_result(fields, host_name=lambda host_id: None):
    """A call of `command` (WP-266): what the model read, after the skill whose file the command it works with names
    (WP-301), where it names one."""
    lines = _skill_lines(_facts(fields))
    made = tl.default_result(fields)
    return _box(*lines, made) if lines else made


def _behind(text):
    """A text behind Show more, set the first time it is opened: none of it shows before."""
    expander = Gtk.Expander(label=_('Show more'))

    def toggled(*_args):
        opened = expander.get_expanded()
        expander.set_label(_('Show less') if opened else _('Show more'))
        if opened and expander.get_child() is None:
            view = code_view(language=None)
            view.get_buffer().set_text(text)
            expander.set_child(Gtk.ScrolledWindow(child=view, max_content_height=400, propagate_natural_height=True,
                                                  hscrollbar_policy=Gtk.PolicyType.NEVER))
    expander.connect('notify::expanded', toggled)
    return expander


def skill_result(fields, host_name=lambda host_id: None):
    """A call of a tool of skills (`agent.skill_tools`, WP-299), from its result's facts: a load's skill and where it is
    kept, a file read's with its path, a search's words and how many skills they found. The text the model read, which
    others wrote, is behind Show more. A call that failed or was refused shows its words."""
    facts = _facts(fields)
    lines = []
    if isinstance(facts.get('skill'), str):
        lines.append(tl._label(label=_('Skill: {0}').format(tl.visible_line(facts['skill'])), css_classes=['heading']))
        if isinstance(facts.get('path'), str):
            lines.append(tl._label(label=_('File: {0}').format(tl.visible_line(facts['path']))))
        if isinstance(facts.get('where'), str):
            lines.append(tl._label(label=_('Kept in: {0}').format(tl.visible_line(facts['where'])),
                                   css_classes=['dim-label']))
        if facts.get('already') is True:
            lines.append(tl._label(label=_('Already loaded.'), css_classes=['dim-label']))
    elif isinstance(facts.get('query'), str) and _number(facts.get('matched')):
        lines += [tl._label(label=_('Search query: {0}').format(tl.visible_line(facts['query']))),
                  tl._label(label=ngettext('Found {0} skill.', 'Found {0} skills.', facts['matched']).format(
                      facts['matched']), css_classes=['dim-label'])]
    if not lines or fields.get('ending') not in (None, ev.ENDED_OK):
        return text_result(fields, host_name)
    text = tl.visible(_result_text(fields))
    return _box(*lines, _behind(text) if text else None)


def tool_renderers(read, submit, host_name=lambda host_id: None, names=None):
    """What shows the result of each of Tureen's tools on its card, by the tool's name (`Timeline.renderers`), the OS
    tools' (`write`, `edit`, `export_diagram`, `shell`, `git`) and the tools of skills among them:
    `read(artifact_id)` gives an artifact's bytes on a worker that `submit` runs, and `host_name(host_id)` a host's
    name, or None; `names` reads other sessions' titles (`file_result`)."""
    def images(fields):
        return image_result(fields, read, submit, host_name)
    def text(fields):
        return text_result(fields, host_name)
    def message(fields):
        return message_result(fields, host_name)
    def document(fields):
        return document_result(fields, read, submit, host_name)
    def resource(fields):  # an image as one, and any other as the words the model read
        seen = str(_ours(fields).get('artifact')).startswith('image#')
        return images(fields) if seen else text(fields)

    def changed(fields):
        return file_result(fields, read, submit, host_name, names)

    def ran(fields):
        return ran_result(fields, read, submit, host_name)
    return {'view_image': images, 'generate_image': images, 'render_diagram': images, 'search_collection': passages_result,
            'read_document': document, 'read_resource': resource,
            'create_collection': text, 'add_to_collection': text, 'notify': message,
            'remember': text, 'recall': text, 'forget': text,
            'fetch_url': page_result, 'web_search': search_result, 'generate_text': text, 'decide': text, 'list_models': text,
            'write': changed, 'edit': changed, 'export_diagram': changed, 'shell': ran, 'git': ran, 'command': command_result,
            **dict.fromkeys(SKILL_TOOLS, skill_result)}
