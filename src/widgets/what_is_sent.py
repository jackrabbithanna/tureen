"""What Is Sent, at the end of an agent's tab's Instructions panel (step 23, WP-444): the instructions the session's last request
was sent with, as they were (`runs/instructions`), or what its next run would begin with (`runs/instructionsPreview`), in the
parts they are joined of, each with where it comes from, about how many tokens it takes and, opened, its words and the way to
where it is changed. Every word is shown as it is: a part holds whatever a file or a note held.

**Read** while it is seen alone, at most once each `GATHER_MS`: as it comes into view, at a choice made here, and as the tab says
something moved: the session's newest run (`moved`), what Run would send (`settings_moved`, the preview alone), or a notice of what
the preview shows beside it (`NOTICES`; of plans, those of its project alone). Each view has one read under way at a time and never waits for the other's; at a choice
what was shown is taken away at once, and an answer to what is no longer chosen is dropped. A preview asks no host: Refresh alone
may, and a preview is never made on a worker other calls of the window's need.

After the parts stands **the project's plan**, `PLAN`: what the run was told of the plan it works on, or would be (the answer's `plan`). It is sent beside
the conversation and is no part of the system prompt, so it is not among `run_instructions.KINDS`; what stands under its name is what the Plan panel says of it.

A row stays as it is drawn again, while its part is there, and one that comes back is open where it was; the keyboard's focus is handed on before one goes."""
import json
import re
from gettext import gettext as _
from typing import Any, Callable, Dict, List, Optional

from gi.repository import Adw, GLib, Gtk, Pango

from ..run_instructions import (AGENT, AGENTS_FILE, COLLECTIONS, FOLDER, NOTES, OWN, PLANNED, PLANNING, PLANS, PROJECT, ROLES, RULES, SERVERS,
                                SKILLS, SUBAGENTS)
from ..run_words import when
from .project_parts import describe, holds_focus
from .timeline import plain, visible, visible_line
from .tool_switches import boxed

# The least time between a change and the read it asks for, in which others are gathered.
GATHER_MS = 300
# The most a part's words take of the panel, in pixels: longer ones scroll.
TEXT_HEIGHT = 240
# The directory's notices the preview is made again for: settings, roles and allowed models, approval rules (a plan may be denied),
# folders, projects, their plans, collections, notes, skills, recipes, hosts, what they offer, a model's own settings, and Tureen's tools.
NOTICES = ('settings', 'roles', 'rules', 'folders', 'projects', 'project-plans', 'knowledge', 'notes', 'skills', 'recipes', 'hosts', 'models',
           'model_settings', 'tools')

# Each part's name, where it comes from, and what its button is called, None for Tureen's own.
PARTS: Dict[str, tuple] = {
    RULES: (lambda: _('Tureen’s Rules for Tools'), lambda: _('Part of Tureen; not changed here'), None),
    SUBAGENTS: (lambda: _('Sub-agents'), lambda: _('Tureen’s words and the text under Delegating'), lambda: _('Show Instructions')),
    ROLES: (lambda: _('Roles and Models'), lambda: _('The roles’ models and those a call may name'), lambda: _('Show Models')),
    FOLDER: (lambda: _('The Folder’s Rules'), lambda: _('From the folder the agent works in'), lambda: _('Folder Settings…')),
    AGENTS_FILE: (lambda: 'AGENTS.md', lambda: _('A file of the working folder'), lambda: _('Folder Settings…')),
    OWN: (lambda: _('Your Instructions'), lambda: _('From Preferences, for every agent'), lambda: _('Open Preferences')),
    PROJECT: (lambda: _('Project Instructions'), lambda: _('Taken from the project as the session began'), lambda: _('Open Project')),
    NOTES: (lambda: _('Notes'), lambda: _('Kept from earlier sessions'), lambda: _('Show Memory')),
    COLLECTIONS: (lambda: _('The Project’s Collections'), lambda: _('Their names, from the project'), lambda: _('Open Project')),
    PLANS: (lambda: _('The Project’s Plans'), lambda: _('Their names, from the project'), lambda: _('Open Project')),
    SKILLS: (lambda: _('Skills'), lambda: _('The skills the run is offered'), lambda: _('Skill Manager')),
    SERVERS: (lambda: _('MCP Servers'), lambda: _('Tools switched off, and servers that did not start'), lambda: _('Show Tools')),
    PLANNING: (lambda: _('Planning'), lambda: _('Until the plan is approved'), lambda: _('Show Instructions')),
    AGENT: (lambda: _('The Agent’s Instructions'), lambda: _('This session’s own, or the default'), lambda: _('Show Instructions')),
}
# The project's plan, drawn after the parts: a row's name, where it comes from and its button, as theirs.
PLAN = 'project-plan'
PLAN_PART = (lambda: _('The Project’s Plan'), lambda: _('Sent beside the conversation'), lambda: _('Show Plan'))
# A name in the quotes the record keeps the names of plans in (`hidden_text.quoted`), at the end of its line.
QUOTED = re.compile(r'(?m)^(- plan [0-9]+(?:, approved)?: )("(?:[^"\\\n]|\\.)*")$')


def unquoted(text: str) -> str:
    """The names of the project's plans as a person reads them, each on its line still."""
    def name(found: re.Match) -> str:
        try:
            return found[1] + visible_line(json.loads(found[2]))
        except ValueError:
            return found[0]
    return QUOTED.sub(name, text)


def tokens_words(count: int) -> str:
    return _('About {n} tokens').format(n=f'{count:,}')


def room_words(room: dict) -> str:
    """What takes the room a plan would be sent in, the most first."""
    names = {'tools': _('Tools'), 'instructions': _('Instructions'), 'conversation': _('Conversation'), 'notes': _('What was sent of the plan before'),
             'ownPlan': _('The session’s own plan'), 'message': _('Message'), 'output': _('Kept for the reply'), 'result': _('Kept for a tool’s result')}
    taken = sorted(((count, name) for name in names if (count := room.get(name))), key=lambda each: -each[0])
    parts = ' · '.join(f'{names[name]}: {count:,}' for count, name in taken)
    if not parts or not room.get('context'):
        return ''
    return _('What takes the room, of {context} tokens: {parts}').format(context=f'{room["context"]:,}', parts=parts)


def plan_lines(plan: dict) -> List[str]:
    """What a person is told of what a run is or would be sent of a plan (`runs/instructions`' and `runs/instructionsPreview`'s `plan`), but for how many tokens."""
    lines = [_('The conversation is compacted first, to make room for the plan.')] if plan['compacts'] else []
    if plan['none']:
        lines += [_('No room: a run would not begin, since its model’s context does not hold what the agent has to be told of the plan.'), room_words(plan['room']),
                  _('What would help: fewer tools, the agent Small Model, or a model with a larger context.')]
    elif plan['short'] and plan['room'].get('context') is None:  # nothing is known to take it
        lines.append(_('It is not known yet how much the model’s context holds, so the plan is given in short.'))
    elif plan['short']:
        lines += [_('Little room: the plan is given in short.'), room_words(plan['room'])]
    if plan['sent'] == 'whole' and plan['sentAs'] != 'whole' and plan['room'].get('context') is not None and not plan['none']:
        lines.append(_('There is no room for the whole plan, so it is sent as Automatic would.'))
    if plan['goesOn'] and not plan['none']:
        lines.append(_('Only what is new: the rest was given before.'))
    every = plan['everyAgent']
    given, named = ([f'“{visible_line(name)}”' for name in every[which]] for which in ('given', 'named'))
    if given:
        lines.append(_('For every agent, given: {names}').format(names=', '.join(given)))
    if named:
        lines.append(_('For every agent, only named: {names}').format(names=', '.join(named)))
    if every['more']:
        lines.append(_('For every agent, not named: {n} more').format(n=f'{every["more"]:,}'))
    return [line for line in lines if line]


def _label(words: str = '', *classes: str, **more: Any) -> Gtk.Label:
    return Gtk.Label(label=words, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, css_classes=list(classes), **more)


class PartRow(Adw.ExpanderRow):
    """One part. Its words are made as it is opened first: `view`, and `lead`, the button to where it is changed, None in Tureen's
    own part. `go(kind)` follows it, and `leads(kind)` says whether there is anywhere to go now."""
    __gtype_name__ = 'TureenSentPartRow'

    def __init__(self, kind: str, go: Callable[[str], None], leads: Callable[[str], bool]) -> None:
        self.kind, self._go, self._leads = kind, go, leads
        name, self._where, self._button = PLAN_PART if kind == PLAN else PARTS[kind]
        super().__init__(title=name(), use_markup=False)
        self.part: dict = {}
        self.view: Optional[Gtk.TextView] = None
        self.lead: Optional[Gtk.Button] = None
        self.connect('notify::expanded', lambda *_args: self._opened())

    def show_part(self, part: dict) -> None:
        self.part = part
        asks = [] if not part.get('asksFirst') else [
            _('A run asks before it offers this folder’s skills. They are not in this preview.') if self.kind == SKILLS else
            _('A run asks before it reads this file.')]
        size = [' · '.join((self._where(), _('about {n} tokens').format(n=f'{part["tokens"]:,}')))] if part['text'] else []
        self.set_subtitle('\n'.join([*size, *asks, *part.get('lines', ())]))
        self._fill()

    def _opened(self) -> None:
        if self.view is None and self.get_expanded():
            self.view = Gtk.TextView(editable=False, cursor_visible=False, monospace=True, accepts_tab=False,
                                     wrap_mode=Gtk.WrapMode.WORD_CHAR, top_margin=6, bottom_margin=6, left_margin=6, right_margin=6)
            self.view.update_property([Gtk.AccessibleProperty.LABEL], [self.get_title()])
            self.frame = Gtk.ScrolledWindow(child=self.view, hscrollbar_policy=Gtk.PolicyType.NEVER, css_classes=['editor-frame'],
                                            propagate_natural_height=True, max_content_height=TEXT_HEIGHT)
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=12, margin_bottom=12, margin_start=12,
                          margin_end=12)
            box.append(self.frame)
            if self._button is None:
                box.append(_label(_('Part of Tureen; not changed here'), 'dim-label'))
            else:
                self.lead = Gtk.Button(label=self._button(), halign=Gtk.Align.START, can_shrink=True)
                describe(self.lead, self.get_title())
                self.lead.connect('clicked', lambda *_args: self._go(self.kind))
                box.append(self.lead)
            self.add_row(Gtk.ListBoxRow(child=box, activatable=False, selectable=False, focusable=False))
        self._fill()

    def _fill(self) -> None:
        if self.view is None:
            return
        words, buffer = visible(self.part.get('text')), self.view.get_buffer()
        words = unquoted(words) if self.kind == PLANS else words
        if buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False) != words:
            buffer.set_text(words)
        shown = bool(words)
        if not shown and holds_focus(self.frame):
            self.grab_focus()
        self.frame.set_visible(shown)
        if self.lead is not None:
            leads = self._leads(self.kind)
            if not leads and holds_focus(self.lead):
                self.grab_focus()
            self.lead.set_visible(leads)


class WhatIsSent(Gtk.Box):
    """See the module. `call(work, then)` makes an engine call on a worker, `then(result, error)` on the main loop, and `call_apart` one
    that may wait on a host, in a lane of its own; `session()` is
    the id of the session shown, None before there is one; `next_run()` is what Run would send now, as `(what it goes by, to be
    compared, the call on a worker that asks for its preview, `ask` whether the host may be asked)`, None while that is not known; `project()` the id of the project it would be in, None for none; `go` and `leads` are `PartRow`'s."""
    __gtype_name__ = 'TureenWhatIsSent'

    def __init__(self, engine: Any, directory: Any, call: Callable, call_apart: Callable, session: Callable[[], Optional[str]],
                 next_run: Callable[[], Optional[tuple]], project: Callable[[], Optional[str]], go: Callable[[str], None], leads: Callable[[str], bool]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.engine, self._call, self._call_apart, self._session, self._next_run = engine, call, call_apart, session, next_run
        self._project, self._go, self._leads = project, go, leads
        self.rows: Dict[str, PartRow] = {}  # by kind, in order
        self._unfolded: set = set()  # the kinds whose row was open as it was taken away: open again as they come back
        self.chosen: Optional[tuple] = None  # the earlier prompt shown, its run's id and its number there; None for the last
        self.reads = 0  # how many were made, for tests
        self.closed = False
        self._listed: List[dict] = []  # the earlier ones, as the drop-down lists them
        # By view, whether it is the preview: a read under way, and one wanted after it, which may ask the host (`_ask`).
        self._reading, self._again = {False: False, True: False}, {False: False, True: False}
        self._ask = self._filling = False
        self._later = 0  # the source of a read put off
        self._asked: Any = None  # what the preview drawn, or on its way, goes by
        self._last: Any = None  # the session, the run and the number of the last request, and how the newest run stands (`moved`)
        self._following: Any = None

        self.append(_label(_('What Is Sent'), 'heading', accessible_role=Gtk.AccessibleRole.HEADING))
        self.last = Gtk.ToggleButton(label=_('Last Request Sent'), active=True, can_shrink=True)
        self.next = Gtk.ToggleButton(label=_('Preview Next Request'), group=self.last, can_shrink=True)
        views = Gtk.Box(css_classes=['linked'], homogeneous=True, accessible_role=Gtk.AccessibleRole.GROUP)
        views.update_property([Gtk.AccessibleProperty.LABEL], [_('What Is Sent')])
        for button in (self.last, self.next):
            button.get_child().set_wrap(True)
            button.get_child().set_justify(Gtk.Justification.CENTER)
            views.append(button)
        self.last.connect('toggled', self._switched)
        self.append(views)
        self.head = _label('', 'dim-label')
        self.append(self.head)
        self.notes = _label('', 'dim-label', visible=False)  # what is said beside the line above
        self.append(self.notes)
        self.earlier = Gtk.DropDown(model=Gtk.StringList(), visible=False, halign=Gtk.Align.START)
        self.earlier.update_property([Gtk.AccessibleProperty.LABEL], [_('What Is Sent')])
        self.earlier.connect('notify::selected', self._chose)
        self.append(self.earlier)
        self.refresh = Gtk.Button(label=_('Refresh'), halign=Gtk.Align.START, visible=False)
        self.refresh.connect('clicked', self._refreshed)
        self.append(self.refresh)
        self.list = boxed(_('What Is Sent'))
        self.list.set_visible(False)
        self.append(self.list)
        self.foot = _label(_('The tools’ definitions, the conversation and what tools gave back take context too. They are not '
                             'shown here.'), 'dim-label', 'caption', visible=False)
        self.append(self.foot)
        self.connect('map', lambda *_args: self.read())
        self._disconnect = [directory.connect(signal, lambda *given, signal=signal: self._noticed(signal, given)) for signal in NOTICES]

    @property
    def previewing(self) -> bool:
        return not self.last.get_active()  # told as it goes out, before the other is in

    # When it is read.

    def _noticed(self, signal: str, given: tuple) -> None:
        if self.previewing and not (signal == 'project-plans' and (given[0] or {}).get('projectId') not in (None, self._project())):
            self.again()

    def moved(self, session: Optional[str], run: Optional[str], status: Any, number: Any, begun: bool) -> None:
        """How the session's newest run stands: its id, its status, the number its newest reply says its prompt has or, for
        one since that could not be kept, what tells it from others (`run_words.instructions_number`), and whether it has begun a
        turn, before which it sent nothing. The last request is read again where the run or the number is another; a run's first
        prompt has the number 1, which its first turn tells. The next is made again where the run or its status is."""
        last, following = (session, run, number or 1) if begun else self._last, (session, run, status)
        before, self._last, self._following = (self._last, self._following), last, following
        if (following != before[1]) if self.previewing else (last != before[0]):
            self.again()

    def settings_moved(self) -> None:
        """What Run would send may have changed: the preview is made again where it has."""
        if self.previewing and self.get_mapped() and not self.closed:
            found = self._next_run()
            if (found[0] if found is not None else None) != self._asked:
                self.again()

    def again(self) -> None:
        """Read soon, with whatever else moves until then."""
        if not self.closed and self.get_mapped() and not self._later:
            self._later = GLib.timeout_add(GATHER_MS, self._due)

    def _due(self) -> bool:
        self._later = 0
        self.read()
        return GLib.SOURCE_REMOVE

    def still(self) -> bool:
        """Whether no read of the view shown is under way or put off."""
        return not self._reading[self.previewing] and not self._later

    def read(self, ask: bool = False) -> None:
        """Read what the view shown shows; `ask`, the person pressed for it, and the model's host may be asked."""
        if self.closed or not self.get_mapped():
            return
        previewing, session, chosen = self.previewing, self._session(), self.chosen
        if self._reading[previewing]:
            self._again[previewing] = True
            self._ask = self._ask or ask
            return
        if previewing:
            found = self._next_run()
            self._asked = found[0] if found is not None else None
            if found is None:
                self._say(_('Loading…'))
                return

            def work() -> dict:
                return found[1](ask)
        elif session is None:
            self._list([])
            self._say(_('No request was sent yet.'))
            return
        else:
            named = {'runId': chosen[0], 'number': chosen[1]} if chosen is not None else {}

            def work() -> dict:
                return self.engine.run_instructions({'contextId': session, **named})
        self._reading[previewing] = True
        self.reads += 1
        if not self.list.get_visible() and not self.head.get_label():
            self.head.set_label(_('Loading…'))

        def done(answer: Any, error: Any) -> None:
            self._reading[previewing] = False
            again, self._again[previewing] = self._again[previewing], False
            if self.closed or previewing != self.previewing:
                return  # the other view is shown: this one is read as it is chosen
            stands = (chosen, session) == (self.chosen, self._session())
            if stands and error is not None:
                self._say(plain(str(error)) or _('Error occurred.'))
            elif stands:
                self._draw(answer)
            # A choice no longer listed makes the last request wanted (`_list`).
            if again or self._again[previewing] or not stands:
                self._again[previewing] = False
                asks, self._ask = self._ask, False
                self.read(asks and previewing)
        (self._call_apart if previewing else self._call)(work, done)

    # The choices.

    def _loading(self) -> None:
        """What another choice showed is taken away until this one's answer has come."""
        self._say(_('Loading…'))

    def _refreshed(self, *_args: Any) -> None:
        self._loading()
        self.read(ask=True)

    def _switched(self, *_args: Any) -> None:
        self._ask = False
        self.refresh.set_visible(self.previewing)
        if self.previewing and holds_focus(self.earlier):
            self._keep_focus()
        self.earlier.set_visible(not self.previewing and bool(self._listed))
        self._loading()
        self.read()

    def _chose(self, *_args: Any) -> None:
        if self._filling:
            return
        at = self.earlier.get_selected()
        each = self._listed[at - 1] if 0 < at <= len(self._listed) else None
        self.chosen = (each['runId'], each['number']) if each is not None else None
        self._loading()
        self.read()

    def _list(self, earlier: List[dict]) -> None:
        """The drop-down of the last request and those before it, the one chosen still chosen where it is listed."""
        if earlier != self._listed:
            self._listed, self._filling = earlier, True
            words = [_('Last Request Sent'), *((_('Earlier: planning, {time}') if each['phase'] == PLANNED else
                                               _('Earlier: at work, {time}')).format(time=when(each['at'])) for each in earlier)]
            self.earlier.set_model(Gtk.StringList.new(words))
            at = next((number for number, each in enumerate(earlier, 1) if (each['runId'], each['number']) == self.chosen), 0)
            if not at and self.chosen is not None:
                self.chosen, self._again[False] = None, True  # past those listed by now
            self.earlier.set_selected(at)
            self._filling = False
        there = bool(earlier) and not self.previewing
        if not there and holds_focus(self.earlier):
            self._keep_focus()
        self.earlier.set_visible(there)

    # What is drawn.

    def _keep_focus(self) -> None:
        """The keyboard's focus given to the view's own button, which stays."""
        root, button = self.get_root(), self.next if self.previewing else self.last
        if not (button.get_mapped() and button.grab_focus()) and isinstance(root, Gtk.Window):
            root.set_focus(None)

    def _say(self, words: str) -> None:
        """`words` alone, in place of any part."""
        self.head.set_label(words)
        self._note([])
        self._show([])

    def _note(self, lines: List[str]) -> None:
        self.notes.set_label('\n'.join(lines))
        self.notes.set_visible(bool(lines))

    def _draw(self, answer: dict) -> None:
        if not self.previewing:
            self._list(answer['earlier'])
        if 'refused' in answer:
            self._say(_('A run would not begin now: {0}').format(plain(answer['refused'])))
        elif 'failed' in answer:
            failed = answer['failed']
            self._say(_('Last request unavailable'))
            self._note([(_('Sent to {model} on {time}, while planning. Its instructions could not be stored.') if failed['phase'] == PLANNED
                         else _('Sent to {model} on {time}, at work. Its instructions could not be stored.')).format(
                             model=visible_line(failed['model']), time=when(failed['at']))])
        elif 'parts' not in answer:
            self._say(_('The instructions of this run were not kept.') if answer.get('kept') is False
                      else _('No request was sent yet.'))
        else:
            self.head.set_label(
                _('What the next run would begin with, under the settings as they are now.') if self.previewing else
                (_('Sent to {model} since {time}, while planning') if answer['phase'] == PLANNED else
                 _('Sent to {model} since {time}, at work')).format(model=visible_line(answer['model']), time=when(answer['at'])))
            self._note([*([_('A run asks before it begins: {0}').format(plain(answer['asks']))] if 'asks' in answer else []),
                        *([_('Made without asking the host for the model’s details. Refresh asks it.')]
                          if answer.get('unknown') else [])])
            self._show([*answer['parts'], *([{**answer['plan'], 'kind': PLAN, 'lines': plan_lines(answer['plan'])}] if 'plan' in answer else [])])

    def _show(self, parts: List[dict]) -> None:
        wanted = {part['kind']: part for part in parts if part['kind'] in PARTS or part['kind'] == PLAN}
        for kind in [kind for kind in self.rows if kind not in wanted]:
            row = self.rows.pop(kind)
            (self._unfolded.add if row.get_expanded() else self._unfolded.discard)(kind)
            if holds_focus(row):
                self._keep_focus()
            self.list.remove(row)
        rows: Dict[str, PartRow] = {}
        for index, (kind, part) in enumerate(wanted.items()):
            row = self.rows.get(kind) or PartRow(kind, self._go, self._leads)
            if row.get_parent() is None:
                self.list.insert(row, index)
            row.show_part(part)
            if kind in self._unfolded:
                self._unfolded.discard(kind)
                row.set_expanded(True)
            rows[kind] = row
        self.rows = rows
        self.list.set_visible(bool(rows))
        self.foot.set_visible(bool(rows))

    def close(self) -> None:
        self.closed = True
        if self._later:
            GLib.source_remove(self._later)
            self._later = 0
        for disconnect in self._disconnect:
            disconnect()
        self._disconnect = []


__all__ = ['GATHER_MS', 'NOTICES', 'PARTS', 'PLAN', 'PartRow', 'TEXT_HEIGHT', 'WhatIsSent', 'plan_lines', 'room_words', 'tokens_words', 'unquoted']
