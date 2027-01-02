"""The approval card: a question of the executor's (an approval of a tool call, a limit reached, or which model a role
with none is to use) put to a person, in a large form and a small one that read the question the same way and say it
in the same words.

- `ApprovalCard`, the large form, a widget of its own that needs only the question's fields (the reader's interrupt
  item), the call's name and arguments, and two callables: `answer(option_id)` and `stop()`. It shows what kind of
  question it is, the tool's title, the question, the facts the executor kept (the class of risk in words, the site,
  the model and its host, whether it is asked about every time), what is put into them for handles (`timeline.PutIn`, a line each, pressed
  to open the stored text: `opens`), the arguments as they were written, read-only and
  pretty, when an answer is due, a button for each option offered (by its id and name, styled by its kind), and Stop
  Run for an approval. Once the question no longer waits: how it was answered, or that it was not, and no buttons.
  A role's question (`role_question`) is "Model needed": the role and the tool, a host and model picker limited to
  the allowed models of the role's kind (a `role_picker.RolePicker` the owner makes, `picker(kind, role)`), whether
  the choice holds for this run or for the session, Use and Stop Run; Use answers with `choose(payload)`
  (`{hostId, model, remember}`, the executor's `ROLE_SCHEMA`).
- `ApprovalRow`, a timeline's row for `row_widgets[INTERRUPT]` (the Agents tab's):
  the executor's questions as the large card, several calls of one outside tool that one reply made as one card
  (`group_card.GroupCard`, WP-461), an outside server's question as its own card
  (`server_question.ServerQuestionCard`), any other (a pause) as the timeline's own row asks it.
- `CompactToolRow`, the small form, a timeline's row for `row_widgets[TOOL]` (the chat's): the call in one line, its
  approval's question and buttons on it. The plan's question of a run that plans first is drawn on a card of its own
  (`plan_question.PlanQuestionCard`, WP-285), and so are the agent's questions with options
  (`ask_question.AskQuestionCard`, WP-290) and a skill the agent wrote (`create_skill_card.CreateSkillCard`, WP-312).
- What both forms read: `executors(fields)`, `options_of(options)`, `option_button`, `fact_lines`, `expires_words`,
  `chosen` (a choice kept until the run's other questions have theirs) and the timeline's `answered_words`.

Every text from a model, a tool or another client is set as plain text, cleaned (`timeline.plain`): nothing in it is
markup, and nothing is opened.
"""
from gettext import gettext as _, ngettext
import json
import shlex
from dataclasses import dataclass
from typing import Any, Callable, List, Optional

from gi.repository import GLib, Gtk, Pango

from ..engine import events as ev
from ..engine import reader as rd
from ..import_words import thinking_line
from ..asked_together import group_words, option_words
from ..rule_words import covers_folder, covers_folder_words, risk_words, skill_file_words
from ..run_words import adding_lines, boxes_of, diagram_change_lines, note_lines, plan_change_lines, plan_change_titles, plan_task_lines
from . import timeline as tl
from .json_view import diff_view, lines_view
from .ask_question import AskQuestionCard, ask_question
from .create_skill_card import CreateSkillCard, TickBoxes, written_question
from .plan_question import PlanQuestionCard, plan_question
from .server_question import ServerQuestionCard, server_question
from .timeline import plain

# The mark the executor's questions carry under Tureen's key (`tools.executor.ASKER`).
EXECUTOR = 'executor'


# The executor's question of a role's model (`tools.executor.ROLE_QUESTION`), and how long a choice holds.
ROLE = 'role'
FOR_RUN, FOR_SESSION = 'run', 'session'


def role_question(fields: dict) -> bool:
    """Whether a question is the executor's of which model a role is to use."""
    ours = fields.get('metadata') or {}
    return (fields.get('reason') == ev.QUESTION and ours.get('asker') == EXECUTOR and ours.get('question') == ROLE
            and isinstance(ours.get('role'), str))


def executors(fields: dict) -> bool:
    """Whether a question is the executor's: an approval of a call, a limit of the run's, or a role's model; or an
    outside server's that the executor put (`server_question`), answered with the others."""
    return (fields.get('reason') in (ev.APPROVAL, ev.LIMIT) and (fields.get('metadata') or {}).get(
        'asker') == EXECUTOR) or role_question(fields) or server_question(fields)


def role_payload(binding: tuple, remember: str) -> dict:
    """The answer to a role's question: the host and model chosen, and how long it holds."""
    return {'hostId': binding[0], 'model': binding[1], 'remember': remember}


def answer_payload(choice) -> dict:
    """The answer a choice kept until the run's other questions have theirs makes: a role's model chosen, a
    server's question answered or an option with its boxes (a dict, as the card made it), or an option's id."""
    return dict(choice) if isinstance(choice, dict) else {'optionId': choice}


def role_chosen(choice: dict, hosts: dict) -> dict:
    """What a role question's card says of the model chosen and not yet sent (`choice`, `chosen`); `hosts` names
    each host by its id."""
    host = hosts.get(choice.get('hostId')) or choice.get('hostId')
    return {'choice': ROLE, 'chosen': _('Chosen: {0} on {1}. Sent once every question here is answered.').format(
        plain(choice.get('model')), plain(host))}


def role_words(fields: dict, hosts: Optional[dict] = None) -> str:
    """How a role's question that no longer waits ended: the model chosen, on which host (its name in `hosts`), and
    for how long; else as any question's (`answered_words`)."""
    payload = fields.get('payload')
    if fields.get('state') == ev.RESOLVED and isinstance(payload, dict) and payload.get('model'):
        host = str(payload.get('hostId') or '')
        words = (_('Answered: {0} on {1}, for this session') if payload.get('remember') == FOR_SESSION
                 else _('Answered: {0} on {1}, for this run'))
        return plain(words.format(payload['model'], (hosts or {}).get(host) or host))
    return tl.answered_words(fields, [])


@dataclass(frozen=True)
class Option:
    """One answer a question offers: its id, its name as the question gives it (cleaned), and its kind (ACP's)."""
    id: str
    name: str
    kind: str

    @property
    def refuses(self) -> bool:
        return self.kind.startswith('reject')


def options_of(given) -> List[Option]:
    """The options a question offers, in its order, as they are drawn."""
    return [Option(str(option.get('optionId') or ''), plain(option.get('name') or option.get('optionId')),
                   str(option.get('kind') or '')) for option in given or () if isinstance(option, dict)]


def project_of(fields: dict) -> dict:
    """The project an approval's answers in this project are for (`inProject`: its `name`, and for a command that may be allowed
    there the `folders` it had as it was asked); {} where the question offers none."""
    found = (fields.get('metadata') or {}).get('inProject')
    return found if isinstance(found, dict) else {}


def project_lines(fields: dict) -> List[str]:
    """What the card says above its buttons of the answers in this project: which project that is, and for a command the folders
    where an allowance would hold, every one of them, each a line, as the rule is written for them (`executor._remember`)."""
    found = project_of(fields)
    if not found:
        return []
    lines = [_('This project: {name}').format(name=tl.visible_line(str(found.get('name') or '')))]
    folders = [path for path in found.get('folders') or () if isinstance(path, str)]
    if folders:
        lines.append(_('Always Allow in This Project would hold in these folders alone:'))
        lines += [tl.visible_line(path) for path in folders]
    return lines


def option_button(option: Option, large: bool = False, prefix: Optional[str] = None) -> Gtk.Button:
    """A button for an option: destructive for a refusal; on the large card, suggested for allowing once. An option that
    writes a command's rule (`RULE_OPTIONS`) names the prefix the rule covers (`prefix`), where the question gives
    one; its form for this project alone (`PROJECT_OPTIONS`) names it in its tooltip, as its name is long already."""
    if prefix is not None and option.id in PROJECT_OPTIONS:
        button = Gtk.Button(label=option.name)
        button.set_tooltip_text(_('Writes a rule for this project alone, for every command that starts with {0}.').format(prefix))
    elif prefix is not None and option.id in RULE_OPTIONS:
        # The prefix may be long: the label is cut at its end, and the whole is in the tooltip and the line above the
        # buttons (`ApprovalCard.prefix`).
        button = Gtk.Button(label=_('{0}: {1} …').format(option.name, prefix))
        child = button.get_child()
        if isinstance(child, Gtk.Label):
            child.set_ellipsize(Pango.EllipsizeMode.END)
            child.set_max_width_chars(PREFIX_CHARS)
        button.set_tooltip_text(_('Writes a rule for every command that starts with {0}.').format(prefix))
    else:
        button = Gtk.Button(label=option.name)
    if option.refuses:
        button.add_css_class('destructive-action')
    elif large and option.kind == ev.ALLOW_ONCE:
        button.add_css_class('suggested-action')
    return button


def settings_button(server_id: Callable[[], Optional[str]]) -> Gtk.Button:
    """When to Ask…, on a question about an outside server's tool: Preferences at that server's tools, where it is set
    whether each is asked about (`timeline.open_server`). It answers nothing."""
    button = Gtk.Button(label=_('When to Ask…'), css_classes=['flat'], halign=Gtk.Align.START, visible=False,
                        can_shrink=True)

    def pressed(_button):
        found = server_id()
        if found:
            tl.open_server(button, found, tools=True)
    button.connect('clicked', pressed)
    return button


def outside_server(fields: dict) -> Optional[str]:
    """The id of the outside server whose tool an approval asks about, or None."""
    found = (fields.get('metadata') or {}).get('serverId') if fields.get('reason') == ev.APPROVAL else None
    return found if isinstance(found, str) and found else None


def check_mark_words() -> str:
    """What marks a recipe's check (WP-231), the `shell` call Tureen makes as the run ends, on its card."""
    return _('The recipe’s check')


def check_fact_words() -> str:
    """What an approval of a recipe's check says of it (the executor's fact `check`), as the terminal says it too."""
    return _('The recipe’s check: Tureen runs it in the working folder once the model has answered, and the run '
             'completes only when it passes.')


def fact_lines(fields: dict, host: Optional[str] = None) -> List[str]:
    """What the executor kept of the call an approval asks about, a line each, in the terminal's words: that it is a
    recipe's check, what a yes covers in an Ask Before Writing folder (`rule_words.covers_folder`), its class of
    risk, the outside server it comes from and its name there, the site it reaches, the model it asks, a
    sub-agent's thinking, and on which host (`host`, the host's name, else its id), the file
    or the folder of an OS tool's call, a command's time limit, and whether it is asked about every time. None for a
    limit."""
    if fields.get('reason') != ev.APPROVAL:
        return []
    ours = fields.get('metadata') or {}
    lines = [check_fact_words()] if ours.get('check') is True else []
    risk = fields.get('risk')
    if covers_folder(ours, risk, fields.get('options')):  # an Ask Before Writing folder: what a yes covers
        lines.append(covers_folder_words())
    if isinstance(risk, str) and risk:
        lines.append(_('Class: {0}').format(risk_words(risk) or plain(risk)))
    if ours.get('serverId'):
        lines.append(_('From outside Tureen: the server {0}, its tool {1}').format(
            plain(ours.get('server') or ours['serverId']), plain(ours.get('serverTool') or '')))
    if isinstance(ours.get('reads'), dict):  # `read_resource`: the server it asks, and the address it opens
        lines.append(_('Server: {0}').format(plain(ours['reads'].get('server') or '')))
        if isinstance(ours['reads'].get('address'), str):
            lines.append(_('Address: {0}').format(tl.visible_line(ours['reads']['address'])))
    lines += [tl.visible_line(line) for line in adding_lines(ours)]  # what a call keeps in the library (WP-370)
    lines += [tl.visible_line(line) for line in note_lines(ours)]  # a note, its words whole (WP-374)
    if ours.get('site'):
        lines.append(_('Address: {0}').format(plain(ours['site'])))
    if ours.get('model'):
        lines.append(_('Model: {0}').format(plain(ours['model'])))
    if ours.get('thinking') is not None:  # `spawn_agent`: how much the sub-agent will think
        lines.append(thinking_line(ours['thinking']))
    if ours.get('hostId'):
        lines.append(_('Host: {0}').format(plain(host or ours['hostId'])))
    if isinstance(ours.get('path'), str) and ours['path']:
        if isinstance(ours.get('command'), str) or isinstance(ours.get('git'), dict):
            lines.append(_('Folder: {0}').format(tl.visible(ours['path'])))
        else:
            lines.append(_('File: {0}').format(tl.visible(ours['path'])))
    seconds = ours.get('seconds')
    if isinstance(ours.get('command'), str) and isinstance(seconds, (int, float)) and not isinstance(seconds, bool):
        whole = int(seconds) if float(seconds).is_integer() else seconds
        lines.append(ngettext('Time limit: {0} second', 'Time limit: {0} seconds', int(seconds)).format(whole))
    if ours.get('alwaysAsk'):
        lines.append(_('Asked about every time: it can be allowed for this call only.'))
    return lines


# The options an "always" or "never" of a command's question writes a rule for (`tools.policy`), by their ids.
RULE_OPTIONS = ('allow_always', 'reject_always')
# Their forms for the run's project alone.
PROJECT_OPTIONS = ('allow_project', 'reject_project')
# The most of an edit's own text a card shows, as `tools.os_write` bounds a diff (`DIFF_LINES`, `DIFF_BYTES`).
SHOWN_LINES = 120
SHOWN_BYTES = 8 * 1024
# The most characters a button that names a command's prefix shows before it is cut at its end.
PREFIX_CHARS = 40
# The kinds of a note (`tools.types.NOTE_KINDS`) a card shows plainly; every other kind is a warning.
PLAIN_NOTES = ('where', 'info')


def prefix_words(fields: dict) -> Optional[str]:
    """The prefix of the command's words a rule written by "always" or "never" would cover (`prefix`), as a command
    line, every character that could change how it reads shown (`timeline.visible`); None where the question offers
    none."""
    found = (fields.get('metadata') or {}).get('prefix')
    if not isinstance(found, list) or not found or not all(isinstance(word, str) for word in found):
        return None
    return tl.visible(shlex.join(found))


def notes_of(fields: dict) -> tuple:
    """(the question's own words, the sentences after them as [{kind, text}]) of an approval: the executor puts each
    sentence after its question in `notes` as well, with its kind; a message that does not end with them is the
    question whole, with none."""
    given = fields.get('message')
    message = given if isinstance(given, str) else ''
    notes = [note for note in (fields.get('metadata') or {}).get('notes') or ()
             if isinstance(note, dict) and isinstance(note.get('text'), str) and note['text']]
    tail = ' ' + ' '.join(note['text'] for note in notes)
    if not notes or not message.endswith(tail):
        return message, []
    return message[:-len(tail)], notes


def _line(text: str, *classes: str) -> Gtk.Label:
    label = tl._label(label=text, css_classes=list(classes))
    return label


def counts_words(added, removed) -> str:
    """How many lines a change adds and removes, in words."""
    return _('{added}, {removed}').format(
        added=ngettext('{0} line added', '{0} lines added', added).format(added),
        removed=ngettext('{0} line removed', '{0} lines removed', removed).format(removed))


def more_line(more: int) -> Gtk.Label:
    """That `more` lines are not shown: a warning, above what is shown."""
    return _line(ngettext('{0} more line is not shown.', '{0} more lines are not shown.', more).format(more),
                 'warning')


def bounded(text: str) -> tuple:
    """(the lines of `text` within `SHOWN_LINES` and `SHOWN_BYTES`, how many more there are)."""
    lines = text.split('\n')
    shown: list = []
    size = 0
    for line in lines[:SHOWN_LINES]:
        cost = len(line.encode('utf-8')) + 1
        if shown and size + cost > SHOWN_BYTES:
            break
        shown.append(line)
        size += cost
    return shown, len(lines) - len(shown)


def arguments_of(call: Optional[dict]) -> dict:
    """The call's arguments as written, or nothing."""
    given = (call or {}).get('arguments')
    if isinstance(given, dict):
        return given
    try:
        found = json.loads(given) if isinstance(given, str) and given else {}
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def _texts(parts: list) -> List[Gtk.Widget]:
    """Each (heading, text) of the call's own text, bounded (`bounded`), the lines more than shown said above it."""
    made: List[Gtk.Widget] = []
    for heading, text in parts:
        shown, more = bounded(text)
        made.append(tl._caption(heading, 'caption-heading'))
        if more > 0:
            made.append(more_line(more))
        made.append(lines_view(shown, heading))
    return made


def edit_parts(fields: dict, arguments: dict) -> List[Gtk.Widget]:
    """Where a change has no diff to show (`tooLarge`: the file is large; `picture`; `failed`), what the call itself
    asks: an edit's old and new text, a write's content (its first lines) and size, a diagram's source; cleaned and
    bounded as a diff is. Never for a file that holds secrets (`change_parts`)."""
    tool = (fields.get('metadata') or {}).get('tool')
    if tool == 'edit' and isinstance(arguments.get('old_text'), str) and isinstance(arguments.get('new_text'), str):
        return _texts([(_('Text to Replace'), arguments['old_text']), (_('Replacement'), arguments['new_text'])])
    if tool == 'write' and isinstance(arguments.get('content'), str):
        size = len(arguments['content'].encode('utf-8'))
        return [_line(ngettext('The new content is {0} byte.', 'The new content is {0} bytes.', size).format(size),
                      'dim-label'), *_texts([(_('New Content'), arguments['content'])])]
    if tool == 'export_diagram' and isinstance(arguments.get('source'), str):
        return _texts([(_('Mermaid Text'), arguments['source'])])
    return []


def change_parts(fields: dict, arguments: dict) -> List[Gtk.Widget]:
    """What a file tool's question shows of its change (`change`, `tools.os_write`'s preview): the warnings its facts
    carry that its question's words do not (outside the run's folders; a protected place; the file was not text);
    that the edit would fail and why, or that the file is new; the lines it adds and removes and how many more there
    are than shown, then its diff; where no diff is shown, why, and for a large file, a picture or a failed edit what the
    call itself asks (`edit_parts`); for a file that holds secrets, neither. Each a line; warnings in the warning style."""
    ours = fields.get('metadata') or {}
    found = ours.get('change')
    change: dict = found if isinstance(found, dict) else {}
    made: List[Gtk.Widget] = []
    if ours.get('outside'):
        made.append(_line(_('It is outside the folders this run may use.'), 'warning'))
    if ours.get('protected'):
        made.append(_line(_('It is in a protected place: a .git folder or one of Tureen’s own folders.'), 'warning'))
    if isinstance(change.get('failed'), str):
        made.append(_line(_('The edit would fail: {0}').format(tl.visible(change['failed'])), 'warning'))
        return made + edit_parts(fields, arguments)
    if change.get('created'):
        made.append(_line(_('A new file.')))
    if 'binary' in (change.get('warnings') or ()):
        made.append(_line(_('What the file holds now is not text: it would be replaced whole.'), 'warning'))
    added, removed = change.get('added'), change.get('removed')
    if isinstance(added, int) and isinstance(removed, int):
        made.append(_line(counts_words(added, removed), 'dim-label'))
    hidden = change.get('hidden')
    diff = change.get('diff') if isinstance(change.get('diff'), str) else ''
    if hidden == 'secret':
        made.append(_line(_('No line of it is shown: its name matches a pattern of files that hold secrets.')))
        made.append(_line(_('Nor is what the call asks shown: its old text quotes the file, and its new text would '
                            'be written to it.')))
    elif hidden == 'tooLarge':
        made.append(_line(_('The file is too large to show the change line by line: what the call asks is shown '
                            'instead.'), 'warning'))
        made += edit_parts(fields, arguments)
    elif hidden == 'picture':
        made += edit_parts(fields, arguments)
    elif diff:
        total = change.get('lines')
        more = total - len(diff.split('\n')) if isinstance(total, int) else 0
        if change.get('cut') and more > 0:
            made.append(more_line(more))
        made.append(diff_view(diff))
    return made


def command_parts(fields: dict) -> List[Gtk.Widget]:
    """What a command's question shows of it: the command line whole, in a fixed-width font, wrapped, selectable,
    scrolled when it is long, never cut, every character that could change how it reads shown as its code point
    (`timeline.visible`: a newline is a line break, a tab a tab); how many lines it has when more than one; and for the
    script of a skill, whose it is and its text (`script_parts`)."""
    command = (fields.get('metadata') or {}).get('command')
    text = command if isinstance(command, str) else ''
    label = tl._label(label=tl.visible(text), css_classes=['monospace'])
    label.set_direction(Gtk.TextDirection.LTR)
    label.update_property([Gtk.AccessibleProperty.LABEL], [_('Command')])
    scrolled = Gtk.ScrolledWindow(child=label, max_content_height=200, propagate_natural_height=True,
                                  hscrollbar_policy=Gtk.PolicyType.NEVER, css_classes=['editor-frame'])
    made: List[Gtk.Widget] = [tl._caption(_('Command'), 'caption-heading')]
    count = len(tl.visible(text).rstrip('\n').split('\n'))
    if count > 1:
        made.append(_line(ngettext('{0} line', '{0} lines', count).format(count), 'warning'))
    return made + [scrolled, *script_parts(fields.get('metadata') or {})]


def script_parts(ours: dict) -> List[Gtk.Widget]:
    """What a command's question shows of the skill whose file it names (WP-301): the skill, the file as named, how many
    more such files the command names, and behind a row that opens, closed at first, its text as it was when the question was asked, kept in the question, so
    that an answered one shows the same whatever the file holds now."""
    said = skill_file_words(ours, tl.visible_line)
    if not said or not isinstance(ours.get('script'), str):
        return []
    said.insert(1, _('File: {0}').format(tl.visible_line(ours['script'])))
    made: List[Gtk.Widget] = [_line(words) for words in said]
    text, more = ours.get('scriptText'), ours.get('scriptMore')
    if not isinstance(text, str) or not text:
        return made
    title = _('Text of the script') if ours.get('isScript') else _('Text of the file')
    expander = Gtk.Expander(label=title)

    def opened(*_args):
        if not expander.get_expanded() or expander.get_child() is not None:
            return
        shown, left = bounded(text)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        if left > 0:
            box.append(more_line(left))
        box.append(lines_view(shown, title))
        if isinstance(more, int) and more > 0:
            box.append(_line(ngettext('and {0} more byte', 'and {0} more bytes', more).format(more), 'warning'))
        expander.set_child(box)
    expander.connect('notify::expanded', opened)
    return [*made, expander]


def git_parts(fields: dict) -> List[Gtk.Widget]:
    """What a git operation's question shows of it (`git`, `tools.git`'s preview): the operation, its paths, its
    message, the branch and the stash's action; for a fetch, pull or push the remote, its address, the branch, the
    commits a push sends and, in the warning style, the host it connects to; each as `timeline.visible` shows it."""
    found = (fields.get('metadata') or {}).get('git')
    git = found if isinstance(found, dict) else {}
    lines = []
    if isinstance(git.get('operation'), str):
        lines.append(_('Operation: git {0}').format(tl.visible(git['operation'])))
    lines += remote_lines(git, tl.visible)
    named = [tl.visible(path) for path in git.get('paths') or () if isinstance(path, str)]
    if named:
        lines.append(_('Paths: {0}').format(', '.join(named)))
    if isinstance(git.get('name'), str):
        lines.append((_('New branch: {0}') if git.get('create') else _('Branch: {0}')).format(
            tl.visible(git['name'])))
    if isinstance(git.get('action'), str):
        lines.append(_('Stash: {0}').format(tl.visible(git['action'])))
    if git.get('staged'):
        lines.append(_('Only what is staged changes: the files themselves are left as they are.'))
    made: List[Gtk.Widget] = [_line(line) for line in lines]
    if git.get('leaves') and isinstance(git.get('host'), str):
        made.append(_line(leaves_words(tl.visible(git['host'])), 'warning'))
    if isinstance(git.get('message'), str):
        made.append(tl._caption(_('Message'), 'caption-heading'))
        message = tl._label(label=tl.visible(git['message']), css_classes=['monospace'])
        message.set_direction(Gtk.TextDirection.LTR)
        made.append(message)
    return made


def remote_lines(git: dict, shown: Callable[[str], str]) -> List[str]:
    """The lines of a fetch's, pull's or push's question (WP-179) from its `git` facts, each value as `shown` gives
    it: the remote, its address, the branch, and for a push how many commits it sends. The terminal's are a copy of
    these (`cli.approver.remote_lines`), since the window may not import the command line's modules: the two are
    kept alike by hand, and their tests check the same lines."""
    lines = []
    if isinstance(git.get('remote'), str):
        lines.append(_('Remote: {0}').format(shown(git['remote'])))
    if isinstance(git.get('address'), str):
        lines.append(_('Address: {0}').format(shown(git['address'])))
    if isinstance(git.get('branch'), str):
        lines.append(_('Branch: {0}').format(shown(git['branch'])))
    count = git.get('commits')
    if isinstance(count, int) and not isinstance(count, bool):
        lines.append((ngettext('The remote has no such branch: all {0} commit of it would be pushed.',
                               'The remote has no such branch: all {0} commits of it would be pushed.', count)
                      if git.get('newBranch') else
                      ngettext('{0} commit would be pushed.', '{0} commits would be pushed.', count)).format(count))
    return lines


def leaves_words(host: str) -> str:
    """That a fetch, pull or push connects to `host`, off this computer."""
    return _('It connects to {0}: what it sends leaves this computer.').format(host)


def note_parts(notes: List[dict]) -> List[Gtk.Widget]:
    """The sentences after an approval's question (`notes_of`), a line each, styled by its kind: where it would run
    and plain facts dim, every other kind (a warning; what is sent to which model) in the warning style; each as
    `timeline.visible` shows it, since a sentence may name a path."""
    return [_line(tl.visible(note['text']), 'dim-label' if note.get('kind') in PLAIN_NOTES else 'warning')
            for note in notes]


def plan_parts(fields: dict, call: Optional[dict] = None) -> List[Gtk.Widget]:
    """What the question about a change of a project's plan shows of it (WP-466): of its document the diff, or a new one's beginning, after its headings where that
    is not all, with **Open** for the whole text the call gives where some of it is not shown; of its tasks a line for each thing that would change. Of a diagram of the project (WP-468)
    the same of its source, after its title and the plans that show it."""
    ours = fields.get('metadata') or {}
    made: List[Gtk.Widget] = [_line(tl.visible_line(line)) for line in (*plan_change_lines(ours), *diagram_change_lines(ours))]
    diagram = ours.get('diagramChange')
    found = ours.get('planChange') if diagram is None else diagram
    if not isinstance(found, dict):
        lines = plan_task_lines(ours)
        return [tl._text('\n'.join(tl.visible_line(line) for line in lines))] if lines else []
    if isinstance(found.get('added'), int) and isinstance(found.get('removed'), int):
        made.append(_line(counts_words(found['added'], found['removed']), 'dim-label'))
    long = found.get('diff') or found.get('text') or ''
    more = found.get('lines', 0) - len(long.split('\n')) if long else 0
    if more > 0:
        made.append(more_line(more))
    if long:
        made.append(diff_view(long) if found.get('diff') else lines_view(long.split('\n'), _('Plan document') if diagram is None else _('Diagram')))
    arguments = arguments_of(call)
    whole = arguments.get('content' if diagram is None else 'source') or arguments.get('new_text')
    if (more > 0 or found.get('hidden')) and isinstance(whole, str):
        button = Gtk.Button(label=_('Open'), halign=Gtk.Align.START, tooltip_text=_('Show the whole text the agent wrote'))
        tool = 'write_project_plan' if diagram is None else 'draw_project_diagram'
        button.connect('clicked', lambda pressed: _open_whole(pressed, whole, tool))
        made.append(button)
    return made


def _open_whole(button: Gtk.Button, text: str, tool: str) -> None:
    from .tool_view import WholeText  # it draws cards itself
    WholeText(plan_change_titles()[tool], '', lambda _id: text.encode('utf-8', 'surrogatepass'), lambda work: work()).present(button)


def _of_plan(ours: dict) -> bool:
    return any(isinstance(ours.get(key), dict) for key in ('planChange', 'diagramChange')) or isinstance(ours.get('planTasks'), list)


def os_parts(fields: dict, notes: List[dict], call: Optional[dict] = None) -> List[Gtk.Widget]:
    """What an OS tool's question shows beyond its facts: a change, a command or a git operation; or one about a project's plan (`plan_parts`); then its notes."""
    ours = fields.get('metadata') or {}
    if isinstance(ours.get('change'), dict):
        made = change_parts(fields, arguments_of(call))
    elif isinstance(ours.get('command'), str):
        made = command_parts(fields)
    elif isinstance(ours.get('git'), dict):
        made = git_parts(fields)
    elif _of_plan(ours):
        made = plan_parts(fields, call)
    else:
        made = []
    return made + note_parts(notes)


def shows_work(fields: dict) -> bool:
    """Whether an approval is an OS tool's that its card shows in its own form (a change, a command, a git
    operation), or one about a project's plan, in place of the arguments as written."""
    ours = fields.get('metadata') or {}
    return fields.get('reason') == ev.APPROVAL and (isinstance(ours.get('change'), dict) or isinstance(
        ours.get('command'), str) or isinstance(ours.get('git'), dict) or _of_plan(ours))


def expires_words(value) -> Optional[str]:
    """When a question stops waiting (its `expiresAt`), as a time of day here; None when it names none that reads.
    Said once: nothing counts down."""
    if not isinstance(value, str) or not value:
        return None
    try:
        when = GLib.DateTime.new_from_iso8601(value, None)
    except (TypeError, GLib.Error):
        return None
    if when is None:
        return None
    return _('Answer by {0}').format(when.to_local().format('%X'))


def chosen(choices: Optional[dict], interrupt_id, options) -> dict:
    """The option chosen for a question and not yet sent (`choices`, by interrupt id), and the words its card says
    it with: a dict for the card's labels (`choice`, `chosen`), empty when none is."""
    option = (choices or {}).get(interrupt_id)
    if option is None:
        return {}
    name = next((each.get('name') for each in options or () if each.get('optionId') == option), option)
    return {'choice': option, 'chosen': _('Chosen: {0}. Sent once every question here is answered.').format(name)}


class ApprovalCard(Gtk.Box):
    """The large form: see the module. `draw(fields, call, said)` with the question's fields, the call's
    (`{name, arguments}`, or None for a limit) and what the owner says of it: `title` (the tool's), `host` (the
    host's name), `ready` (its buttons may be pressed), `offer` (False: no answer is offered, the question being
    another's to answer), `choice` and `chosen` (an option kept until the run's other questions have theirs, marked,
    the other buttons left to change it). A press makes every answer insensitive at once, until the owner draws the
    card again saying it is ready."""

    def __init__(self, answer: Callable[[str], None], stop: Optional[Callable[[], None]] = None,
                 choose: Optional[Callable[[dict], None]] = None, picker: Optional[Callable] = None,
                 opens: Callable[[str, str], None] = lambda name, artifact_id: None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, css_classes=['card', 'timeline-card'],
                         accessible_role=Gtk.AccessibleRole.GROUP)
        self._answer, self._stop, self._choose, self._picker = answer, stop, choose, picker
        self.kind = tl._caption('', 'caption-heading')
        top = Gtk.Box(spacing=12)
        self.title = tl._caption('', 'heading')
        self.title.set_hexpand(True)
        self.state = tl._caption('', 'dim-label')
        self.state.set_hexpand(False)
        top.append(self.title)
        top.append(self.state)
        self.message = tl._label()
        self.facts = tl._label(css_classes=['dim-label'])
        # An OS tool's question: its change, command or git operation, and the sentences after its question.
        self.details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, visible=False)
        self._details: Optional[str] = None
        self.put_in = tl.PutIn(opens)  # above the arguments, which may be long
        self.arguments_heading = tl._caption(_('Arguments'), 'caption-heading')
        self.arguments = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.expires = tl._label(css_classes=['dim-label'])
        # A role's question: the picker (made for the question, by the owner's `picker`), and how long it holds.
        self.choice = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, visible=False)
        self.role_picker: Optional[Gtk.Widget] = None
        self._picked_handler = 0
        self.for_run = Gtk.CheckButton(label=_('For this run'), active=True)
        self.for_session = Gtk.CheckButton(label=_('For this session'), group=self.for_run)
        lasting = Gtk.Box(spacing=12)
        lasting.append(self.for_run)
        lasting.append(self.for_session)
        self.choice.append(lasting)
        self.use_button: Optional[Gtk.Button] = None
        self._question: Optional[str] = None
        # The prefix a command's "always" or "never" would write a rule for, whole, above the buttons.
        self.prefix = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, visible=False)
        self.prefix.append(tl._caption(_('A rule would cover every command that starts with:'), 'caption-heading'))
        self.prefix_text = tl._label(css_classes=['monospace'])
        self.prefix_text.set_direction(Gtk.TextDirection.LTR)
        self.prefix.append(self.prefix_text)
        self._server: Optional[str] = None  # the outside server whose tool is asked about
        self.settings = settings_button(lambda: self._server)
        self.project = tl._label(css_classes=['dim-label'])  # what "in this project" is, and where it would hold
        self.boxes = TickBoxes()  # what an approval asks beside its options (WP-312)
        self.actions = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, column_spacing=6, row_spacing=6,
                                   max_children_per_line=7, homogeneous=False)
        self.chosen = tl._label(css_classes=['dim-label'])
        self.answered = tl._label(css_classes=['dim-label'])
        for widget in (self.kind, top, self.message, self.facts, self.details, self.put_in, self.arguments_heading,
                       self.arguments, self.expires,
                       self.choice, self.settings, self.prefix, self.project, self.boxes, self.actions, self.chosen, self.answered):
            self.append(widget)
        self.buttons: List[Gtk.Button] = []  # the answers, then Stop Run when offered
        self.stop_button: Optional[Gtk.Button] = None
        self._ids: List[str] = []
        self._shown: Optional[tuple] = None
        self._arguments: Optional[str] = None
        self._ready = False

    def _used(self) -> None:
        """Use: the model the picker holds, for the run or the session, answered at once."""
        binding = self.role_picker.selection() if self.role_picker is not None else None
        if binding is None or self._choose is None:
            return
        for button in self.buttons:
            if button is not self.stop_button:
                button.set_sensitive(False)
        if self.use_button is not None:
            self.use_button.set_sensitive(False)
        self._choose(role_payload(binding, FOR_SESSION if self.for_session.get_active() else FOR_RUN))

    def _picked(self, *_args) -> None:
        if self.use_button is not None:
            self.use_button.set_sensitive(self._ready and self.role_picker is not None
                                          and self.role_picker.selection() is not None)

    def _show_picker(self, fields: dict, waiting: bool) -> None:
        """A role's question's picker, made once for the question while it waits; gone once it is answered."""
        ours = fields.get('metadata') or {}
        question = fields.get('interruptId') if waiting else None
        taken = self.role_picker is not None and self.role_picker.get_parent() is not self.choice
        if question != self._question or taken:  # taken: shown by a card the question was drawn in since
            self._question = question
            if self.role_picker is not None:
                # The owner keeps the picker while its question waits (`role_picker.Pickers`), and disposes it.
                self.role_picker.disconnect(self._picked_handler)
                if self.role_picker.get_parent() is self.choice:
                    self.choice.remove(self.role_picker)
                self.role_picker = None
            made = (self._picker(str(ours.get('roleKind') or 'chat'), str(ours.get('role') or ''), question)
                    if question is not None and self._picker is not None else None)
            if made is not None:
                parent = made.get_parent()
                if parent is not None:
                    parent.remove(made)  # shown by another card the question was drawn in before
                self.role_picker = made
                self._picked_handler = made.connect('changed', self._picked)
                self.choice.prepend(made)
        self.choice.set_visible(self.role_picker is not None)

    def _pressed(self, option_id: str) -> None:
        for button in self.buttons:
            if button is not self.stop_button:
                button.set_sensitive(False)  # at once: one press answers; the owner says when they may be pressed again
        self._answer(option_id)

    def payload(self, option_id: str) -> dict:
        """The answer that gives an option of the question drawn, with the boxes ticked where it has any."""
        return self.boxes.payload(option_id)

    def _show_arguments(self, whole: str) -> None:
        if whole == self._arguments:
            return
        self._arguments = whole
        tl._clear(self.arguments)
        if not whole:
            return
        shown = tl._text(whole)  # a long text's start, the whole behind "Show more", never editable
        (shown.preview if isinstance(shown, tl.LongText) else shown).add_css_class('monospace')
        self.arguments.append(shown)

    def _show_details(self, fields: dict, notes: List[dict], call: Optional[dict]) -> None:
        """An OS tool's change, command or git operation and its notes (`os_parts`), made again only when the
        question is another."""
        key = json.dumps([fields.get('interruptId'), fields.get('message'), fields.get('metadata'),
                          (call or {}).get('arguments')], sort_keys=True, default=str)
        if key == self._details:
            return
        self._details = key
        tl._clear(self.details)
        made = os_parts(fields, notes, call) if fields.get('reason') == ev.APPROVAL else []
        for widget in made:
            self.details.append(widget)
        self.details.set_visible(bool(made))

    @staticmethod
    def _show(widget: Gtk.Label, text: Optional[str]) -> None:
        widget.set_text(text or '')
        widget.set_visible(bool(text))

    def draw(self, fields: dict, call: Optional[dict] = None, said: Optional[dict] = None) -> None:
        said = said or {}
        limit = fields.get('reason') == ev.LIMIT
        role = role_question(fields)
        waiting = fields.get('state') == rd.OPEN and not fields.get('ended')
        heading = _('Limit reached') if limit else _('Model needed') if role else _('Approval needed')
        self.kind.set_text(heading)
        ours = fields.get('metadata') or {}
        title = '' if limit else plain(said.get('title') or ours.get('tool') or (call or {}).get('name'))
        self._show(self.title, title)
        self.update_property([Gtk.AccessibleProperty.LABEL], [title or heading])
        self.state.set_text(_('Waiting for a model') if waiting and role else
                            _('Waiting for approval') if waiting and not limit else '')
        head, notes = notes_of(fields) if fields.get('reason') == ev.APPROVAL else (fields.get('message'), [])
        self._show(self.message, plain(head))
        facts = [_('Role: {0}').format(plain(ours.get('role')))] if role else fact_lines(fields, said.get('host'))
        self._show(self.facts, '\n'.join(facts))
        self._show_details(fields, notes, call)
        self.put_in.draw(ours)
        self._show_picker(fields, waiting and role)
        work = shows_work(fields)
        whole = tl.arguments_text((call or {}).get('arguments') or '')[1] if waiting and call and not work else ''
        self._show_arguments(whole)
        self.arguments_heading.set_visible(bool(whole))
        self.arguments.set_visible(bool(whole))
        self._show(self.expires, expires_words(fields.get('expiresAt')) if waiting else None)
        self._server = outside_server(fields)
        self.settings.set_visible(waiting and self._server is not None)
        given = fields.get('options') or []
        offer = waiting and said.get('offer', True)
        key = (waiting, offer, limit, role, json.dumps(given), prefix_words(fields))
        if key != self._shown:
            self._shown = key
            self.actions.remove_all()
            self.buttons, self._ids, self.stop_button, self.use_button = [], [], None, None
            if offer and role:
                self.use_button = Gtk.Button(label=_('Use'), css_classes=['suggested-action'])
                self.use_button.connect('clicked', lambda *args: self._used())
                self.actions.append(self.use_button)
            for option in options_of(given) if offer else ():
                button = option_button(option, large=True, prefix=key[-1])
                button.connect('clicked', lambda _button, option_id=option.id: self._pressed(option_id))
                self.actions.append(button)
                self.buttons.append(button)
                self._ids.append(option.id)
            if waiting and not limit and self._stop is not None:
                self.stop_button = Gtk.Button(label=_('Stop Run'))
                self.stop_button.connect('clicked', lambda *args: self._stop() if self._stop is not None else None)
                self.actions.append(self.stop_button)
                self.buttons.append(self.stop_button)
        ready = self._ready = bool(said.get('ready'))
        choice = said.get('choice') if waiting else None
        self.boxes.draw(fields.get('interruptId'), boxes_of(ours) if offer else [], ready)
        for button, option_id in zip(self.buttons, self._ids):
            button.set_sensitive(ready)
            tl.mark(button, option_id == choice)
        if self.use_button is not None:
            self._picked()
            tl.mark(self.use_button, choice == ROLE)
            self.for_run.set_sensitive(ready)
            self.for_session.set_sensitive(ready)
        self.actions.set_visible(bool(self.buttons) or self.use_button is not None)
        prefix = key[-1] if offer and any(option_id in RULE_OPTIONS for option_id in self._ids) else None
        self.prefix_text.set_text(prefix or '')
        self.prefix.set_visible(prefix is not None)
        self._show(self.project, '\n'.join(project_lines(fields)) if offer else None)
        self._show(self.chosen, said.get('chosen') if waiting else None)
        answered = role_words(fields, said.get('hosts')) if role else tl.answered_words(fields, given)
        self._show(self.answered, None if waiting else answered)


def owners_picker(timeline, kind: str, role: str, interrupt_id: str):
    """The picker a timeline's owner gives a role's question (`Timeline.pickers`), or None."""
    made = getattr(timeline, 'pickers', None) if timeline is not None else None
    return made(kind, role, interrupt_id) if made is not None else None


class ApprovalRow(tl.InterruptRow):
    """A question in a timeline whose owner answers it (`answer` and `stop`): the executor's (`executors`) as the
    large card, any other (a pause) as the timeline's own row asks it, its answers pressable once the owner says it
    is `ready`, a choice marked. The owner's `labels` give `ready`, `choice`, `chosen`, `note` (a line under the
    row), `started` (one above it: whose run asks, WP-360), and for an approval `title`, `host` and `call` (`{name, arguments}`)."""

    def __init__(self, timeline: tl.Timeline) -> None:
        super().__init__(timeline)
        self.started = tl._label(css_classes=['heading'])
        self.started.set_visible(False)
        self.prepend(self.started)
        self.large = ApprovalCard(lambda option_id: self._send(self.large.payload(option_id)), self._stop, self._send,
                                  self._picker, self.open_stored)
        self.append(self.large)
        self.server: Optional[ServerQuestionCard] = None  # made for a server's question
        self.planned: Optional[PlanQuestionCard] = None  # made for the plan's question (WP-285)
        self.agent: Optional[AskQuestionCard] = None  # made for the agent's questions (WP-290)
        self.skill: Optional[CreateSkillCard] = None  # made for a skill the agent wrote (WP-312)
        self.group: Any = None  # a `group_card.GroupCard`, made for calls answered together (WP-461)

    def _answer_group(self, interrupt_id: str, payload: dict) -> None:
        timeline, row = self.timeline, self.row
        if timeline is not None and row is not None:
            timeline.emit('answer', row.task_id or '', interrupt_id, payload)

    def _open_plan(self, version: int) -> None:
        timeline = self.timeline
        if timeline is not None:
            timeline.emit('open-plan', version)

    def _compare_plan(self, version: int) -> None:
        timeline = self.timeline
        if timeline is not None:
            timeline.emit('compare-plan', version)

    def _picker(self, kind: str, role: str, interrupt_id: str):
        """The owner's picker for a role's question (`timeline.pickers`, a callable of the kind, the role and the
        question's interrupt id)."""
        return owners_picker(self.timeline, kind, role, interrupt_id)

    def draw(self, fields):
        said = self.said()
        self.started.set_text(said.get('started') or '')
        self.started.set_visible(bool(said.get('started')))
        plan = plan_question(fields)
        if plan and self.planned is None:
            self.planned = PlanQuestionCard(self._send, self._open_plan, self._compare_plan)
            self.append(self.planned)
        if self.planned is not None:
            self.planned.set_visible(plan)
        agent = ask_question(fields)
        if agent and self.agent is None:
            self.agent = AskQuestionCard(self._send, self._stop)
            self.append(self.agent)
        if self.agent is not None:
            self.agent.set_visible(agent)
        skill = written_question(fields)
        if skill and self.skill is None:
            self.skill = CreateSkillCard(self._send, self._stop)
            self.append(self.skill)
        if self.skill is not None:
            self.skill.set_visible(skill)
        together = bool(said.get('group'))
        if together and self.group is None:
            from .group_card import GroupCard  # it builds on this module
            self.group = GroupCard(self._answer_group, self._stop, self.open_stored)
            self.append(self.group)
        if self.group is not None:
            self.group.set_visible(together)
        if together:
            assert self.group is not None
            self.card.set_visible(False)
            self.large.set_visible(False)
            if self.server is not None:
                self.server.set_visible(False)
            self.group.draw(fields, said)
            self.footnote(said.get('note'))
            return
        if plan or agent or skill:
            self.card.set_visible(False)
            self.large.set_visible(False)
            if self.server is not None:
                self.server.set_visible(False)
            if plan:
                assert self.planned is not None
                self.planned.draw(fields, said)
            elif skill:
                assert self.skill is not None
                self.skill.draw(fields, said.get('call'), said)
            else:
                assert self.agent is not None
                self.agent.draw(fields, said)
            self.footnote(said.get('note'))
            return
        asked = server_question(fields)
        if asked and self.server is None:
            self.server = ServerQuestionCard(self._send, self._stop)
            self.append(self.server)
        if self.server is not None:
            self.server.set_visible(asked)
        large = executors(fields) and not asked
        self.card.set_visible(not large and not asked)
        self.large.set_visible(large)
        if asked:
            assert self.server is not None
            self.server.draw(fields, said)
            self.footnote(said.get('note'))
            return
        if large:
            self.large.draw(fields, said.get('call'), said)
            self.footnote(said.get('note'))
            return
        super().draw(fields)
        waiting = fields.get('state') == rd.OPEN and not fields.get('ended')
        options = fields.get('options') or []
        answers = self.buttons[:len(options) or -1] if waiting else []  # after them is Stop, always to be pressed
        for index, button in enumerate(answers):
            button.set_sensitive(bool(said.get('ready')))
            option = options[index] if index < len(options) else None
            tl.mark(button, option is not None and option.get('optionId') == said.get('choice'))
        self.footnote('\n'.join(text for text in (said.get('chosen') if waiting else None, said.get('note')) if text))


def tool_state(fields: dict, working: bool = False) -> str:
    """The word for how a call stands, as its compact card says it: from its state, how its result says it ended
    (`ending` and `code`), and whether its run is working now (`working`: a call with no result is running only
    then; else it waits, or was left open when its run ended)."""
    state, ended = fields.get('state'), fields.get('ended')
    if state == rd.CALL_ANSWERED:
        ending = fields.get('ending')
        code = ((fields.get('metadata') or {}).get(ev.TUREEN) or {}).get('code')
        if ending == ev.ENDED_ERROR:
            return _('Failed')
        if ending == ev.ENDED_CANCELLED:
            return _('Cancelled')
        if ending == ev.ENDED_INVALID:
            return _('Not run')
        if ending == ev.ENDED_REFUSED:
            if code == 'unanswered':
                return _('Not answered')
            return _('Not run') if code in ('rounds', 'ended', 'limit') else _('Refused')
        return _('Done')
    if ended:
        return tl._ended_word(ended)
    if state == rd.CALL_APPROVAL:
        return _('Waiting for approval')
    if state == rd.CALL_PENDING:
        return _('Awaiting manual tool results')
    return _('Running') if working else _('Waiting')


class CompactToolRow(tl.OutputRow):
    """A tool call in its small form, the small one of the approval card (`ApprovalCard`): one line with the tool's
    title, a spinner while it runs and the word for how it stands (`tool_state`), and under it, while a call reads a
    model's reply, the reply so far (`show_reply`); behind the line, opened as the
    person chooses and made only then, its arguments and its result. While it waits for approval: the question, the
    arguments in view (`arguments_text`: each value cut, the whole behind an arrow), and a button for each option
    offered (`options_of`, `option_button`), which answer through the timeline's `answer` signal and are all made
    insensitive at a press until the owner says they may be pressed again.

    What the owner's `labels` say of it: `title` (else the call's name), `working` (its run works now), `waits`
    (what it waits for, said in place of an approval: a server's question), `question`
    and `interruptId` (its approval) with its `facts`, of which what is put into the call's text is drawn above the arguments
    (`timeline.PutIn`; of a call that ended, its result's), `options` (offered only while it can be answered here), `ready` (the buttons
    may be pressed), and, for a choice kept until the run's other questions have theirs, `choice` (the option
    marked, the others still there to change it) and `chosen` (words saying so); `note`, a line under the card; and
    for a call answered with others of its reply `group` (`Answering.group`): each such row keeps its question and has a No of its own, and the last has the answers of all.
    Every text is set as plain text, the model's and a server's cleaned (`plain`): nothing in them is markup, and
    nothing is opened."""
    KIND = tl.TOOL

    def __init__(self, timeline: tl.Timeline) -> None:
        super().__init__(timeline)
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, css_classes=['card', 'timeline-card'],
                       accessible_role=Gtk.AccessibleRole.GROUP)
        self.card = card
        self.line = Gtk.Box(spacing=8)
        self.spinner = Gtk.Spinner(visible=False)
        self.name = tl._caption('', 'heading')
        self.name.set_hexpand(True)
        self.state = tl._caption('', 'dim-label')
        self.state.set_hexpand(False)
        for widget in (self.spinner, self.name, self.state):
            self.line.append(widget)
        self.expander = Gtk.Expander(visible=False)
        self.expander.connect('notify::expanded', self._toggled)
        self.result = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.expander.set_child(self.result)
        self.put_in = tl.PutIn(self.open_stored)
        self.question = tl._label(visible=False)
        # The arguments while it asks: their short form in view, the whole behind an arrow when it was cut.
        self.arguments = tl._label(css_classes=['monospace'], visible=False)
        self.whole = Gtk.Expander(label=_('Arguments'), visible=False)
        self.whole.set_child(tl._label(css_classes=['monospace']))
        self.actions = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, column_spacing=6, row_spacing=6,
                                   max_children_per_line=6, homogeneous=False, visible=False)
        self.chosen = tl._label(css_classes=['dim-label'], visible=False)
        # Of a call answered with others of its reply (WP-461): its own No, and on the last of them the question of all, over
        # the one set of buttons.
        self.no = Gtk.ToggleButton(label=_('No'), halign=Gtk.Align.START, visible=False)
        self._refusing = self.no.connect('toggled', lambda button: self._refuse(button.get_active()))
        self.together = tl._label(visible=False)
        self._server: Optional[str] = None
        self.settings = settings_button(lambda: self._server)
        for widget in (self.line, self.expander, self.question, self.put_in, self.arguments, self.whole, self.no,
                       self.together, self.settings, self.actions, self.chosen):
            card.append(widget)
        self.append(card)
        self.buttons: List[Gtk.Button] = []
        self._ids: List[str] = []
        self._in_expander = False
        self._shown: Optional[tuple] = None
        self._result_key: Optional[tuple] = None

    def _place(self, expandable: bool) -> None:
        """The line alone, or the line as the expander's label when there is a result to open."""
        if expandable == self._in_expander:
            return
        self._in_expander = expandable
        if expandable:
            self.card.remove(self.line)
            self.expander.set_label_widget(self.line)
        else:
            self.expander.set_label_widget(None)
            self.card.prepend(self.line)
        self.expander.set_visible(expandable)

    def _toggled(self, expander, _spec):
        if self.row is None:
            return
        self.row.ui['expanded'] = expander.get_expanded()
        self._show_result(self.row.fields)

    def _show_result(self, fields):
        opened = self.expander.get_expanded() and fields.get('state') == rd.CALL_ANSWERED
        key = (self.row.id, fields.get('resultId'), opened)
        if key == self._result_key:
            return
        self._result_key = key
        tl._clear(self.result)
        if opened:  # made the first time it is opened: most never are
            _short, whole, _cut_off = tl.arguments_text(fields.get('arguments') or '')
            self.result.append(tl._caption(_('Arguments'), 'caption-heading'))
            self.result.append(tl._text(whole))
            self.result.append(tl._caption(_('Result'), 'caption-heading'))
            timeline = self.timeline
            render = (timeline.renderers.get(fields.get('name') or '') if timeline is not None else None) or tl.default_result
            self.result.append(render(fields))

    def _answer(self, option_id):
        for button in self.buttons:
            button.set_sensitive(False)  # at once: one press answers; the owner says when they may be pressed again
        timeline, row = self.timeline, self.row
        if timeline is not None and row is not None:
            said = self.said()
            timeline.emit('answer', row.task_id or '', said.get('interruptId') or '',
                          {'optionId': option_id, **({'together': True} if said.get('group') else {})})

    def _refuse(self, refused: bool) -> None:
        timeline, row = self.timeline, self.row
        if timeline is not None and row is not None:
            timeline.emit('answer', row.task_id or '', self.said().get('interruptId') or '', {'refuse': refused})

    def _draw_group(self, said: dict, waiting: bool, options: Optional[list]) -> Optional[list]:
        """A call answered with others: its own No while it may be answered here (`options`), and on the last call of them the
        question of all. Gives the options whose buttons this row has: the group's on its last, none on the others."""
        group: list = (said.get('group') if waiting else None) or []
        own = next((each for each in group if each['interruptId'] == said.get('interruptId')), None)
        self.no.handler_block(self._refusing)  # drawn, not pressed
        self.no.set_active(own is not None and bool(own['refused']))
        self.no.handler_unblock(self._refusing)
        self.no.set_visible(own is not None and options is not None)
        self.no.set_sensitive(bool(said.get('ready')))
        last, words = False, ''
        if own is not None and group[-1] is own:
            last = True
            facts = own['fields'].get('metadata') or {}
            words = plain(group_words(len(group), str(said.get('title') or facts.get('serverTool')),
                                      str(facts.get('server') or facts.get('serverId'))))
        self.together.set_text(words)
        self.together.set_visible(bool(words))
        self._server = (said.get('facts') or {}).get('serverId') if waiting else None
        self.settings.set_visible(self._server is not None and (own is None or last))
        return options if own is None or last else None

    def draw(self, fields):
        said = self.said()
        title = said.get('title') or fields.get('name') or ''
        self.name.set_text(title)
        self.card.update_property([Gtk.AccessibleProperty.LABEL], [title])
        working = bool(said.get('working'))
        word = tool_state(fields, working)
        if fields.get('state') == rd.CALL_APPROVAL and said.get('waits'):
            word = said['waits']  # what it waits for, where it is not an approval
        self.state.set_text(word)
        running = working and fields.get('state') in (rd.CALL_OPEN, rd.CALL_ENDED) and not fields.get('ended')
        self.spinner.set_visible(running)
        self.spinner.set_spinning(running)
        answered = fields.get('state') == rd.CALL_ANSWERED
        self._place(answered)
        self.expander.set_expanded(answered and bool(self.row.ui.get('expanded')))
        self._show_result(fields)
        self.show_reply(fields, self.card, self.expander)
        waiting = fields.get('state') == rd.CALL_APPROVAL and not fields.get('ended')
        question = plain(said.get('question')) if waiting else ''
        self.question.set_text(question)
        self.question.set_visible(bool(question))
        self.put_in.draw(said.get('facts') if waiting else tl._ours(fields))
        short, whole, cut_off = tl.arguments_text(fields.get('arguments') or '') if waiting else ('', '', False)
        self.arguments.set_text(short)
        self.arguments.set_visible(bool(short))
        self.whole.get_child().set_text(whole if cut_off else '')
        self.whole.set_visible(cut_off)
        options = self._draw_group(said, waiting, said.get('options') if waiting else None)
        key = (self.row.id, json.dumps(options))
        if key != self._shown:
            self._shown = key
            self.actions.remove_all()
            self.buttons, self._ids = [], []
            for option in options_of(options):
                button = option_button(option)
                button.connect('clicked', lambda _button, option_id=option.id: self._answer(option_id))
                self.actions.append(button)
                self.buttons.append(button)
                self._ids.append(option.id)
        ready = bool(said.get('ready'))
        choice = said.get('choice') if waiting else None
        group = said.get('group') if waiting else None
        left = sum(not each['refused'] for each in group or ())
        for button, option_id, option in zip(self.buttons, self._ids, options_of(options)):
            if group:
                button.set_label(option_words(option_id, option.name, left))
            button.set_sensitive(ready and (not group or left > 0 or option.refuses))
            tl.mark(button, option_id == choice)
        self.actions.set_visible(bool(self.buttons))
        chosen = said.get('chosen') if waiting else None
        self.chosen.set_text(chosen or '')
        self.chosen.set_visible(bool(chosen))
        self.footnote(said.get('note'))
