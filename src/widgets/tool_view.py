"""Editors and transcript cards for the manual tool-calling playground, and how the result of a call of one of
Tureen's own tools is shown on its compact card (`tool_renderers`)."""
from gettext import gettext as _
from decimal import Decimal, InvalidOperation
import json
from gi.repository import Gtk
from ..artifact_ids import parse_artifact_url
from ..engine import events as ev
from ..model_summary import amount
from . import timeline as tl
from .decision_images import Bounded, load
from .json_view import TextEditor, code_view
from ..tool_calling import EXAMPLE_TOOLS, parse_tools, valid_call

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


def _figures(fields, host_name):
    """A line naming the host and the model a tool asked, and what the call cost, where the result says them."""
    ours = _ours(fields)
    said = []
    if isinstance(ours.get('host'), str) and isinstance(ours.get('model'), str):
        said.append(f'{host_name(ours["host"]) or ours["host"]} · {ours["model"]}')
    elif isinstance(ours.get('model'), str):
        said.append(ours['model'])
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
    return _box(tl._text(text) if text else None, _figures(fields, host_name))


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
    """Passages a search found, as a list: each its title, score and pages, an address it came from as text, and
    its text. A result too large to keep its passages in the log shows its words."""
    structured = _ours(fields).get('structured')
    hits = structured.get('hits') if isinstance(structured, dict) else None
    if not isinstance(hits, list) or fields.get('ending') not in (None, ev.ENDED_OK):
        return text_result(fields, host_name)
    if not hits:
        return text_result(fields, host_name)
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


def tool_renderers(read, submit, host_name=lambda host_id: None):
    """What shows the result of each of Tureen's tools on its card, by the tool's name (`Timeline.renderers`):
    `read(artifact_id)` gives an artifact's bytes on a worker that `submit` runs, and `host_name(host_id)` a host's
    name, or None."""
    def images(fields):
        return image_result(fields, read, submit, host_name)
    def text(fields):
        return text_result(fields, host_name)
    return {'view_image': images, 'generate_image': images, 'search_collection': passages_result,
            'fetch_url': page_result, 'generate_text': text, 'decide': text, 'list_models': text}
