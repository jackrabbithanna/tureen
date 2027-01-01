"""The Plan panel of the agent tab's side pane (step 12, WP-283; in the pane since step 22, WP-413): the session's plan as it
stands, then the plan of each sub-agent of the session's newest run. Nothing on it is edited.

**The switches** are not on it but in `list`, a group of their own, which the tab places under it (WP-426): the agent's
plan (`presets.PLAN`), `on()` and `set_on()`, `changed()` called when the person switches it, not when it is set; and under
it Plan first (`approval.plan_first`, WP-285), the guard panel's row (`place_plan_first`). Last in it is Project Plans (`presets.PROJECT_PLANS`, WP-466),
`plans_on()` and `set_plans_on()`, shown only while the tab is in a project (`show_project`): out of one it stands as it was, unseen.

**The plan** is drawn as the timeline's row draws it (`timeline.PlanDrawing`): how many steps are done, the explanation, and a line a step with its mark, said in words to
a reader of the screen; over it "From an earlier run." where the session's newest run did not write it; under its count,
a dim line where the newest run ended with steps left, in the words every place says it (`show_ended`, WP-286). **Each
sub-agent's plan** follows under its name and its state (`run_words.agent_state_words`), in the order the sub-agents
were started; one with no plan, or one cleared, is not listed. Where there is no plan, a line says so; where the
switch is off, a line says that instead, and a plan that stands is still shown under it.

Where Plan first is on and the session's plan was approved, a line says so, with **Plan Again** (`plan_again()`, which the
tab answers with `sessions/update`'s `planAgain`). Over it an error of Plan first or of Plan Again (`say`), which the guard
panel's line in the lower part does not show while that is folded.

**The order** of the session's plan (WP-411): the steps, then the buttons, then the document, so that a long document pushes
neither out of sight. Without steps the buttons come first.

**The plan document** (WP-331) is drawn under the buttons as a reply is drawn, with steps or without (`show_document`): the
session's, its newest version. Where a version was approved, a line over it says so, "Approved: version N", or, where the
newest is another, "Changed since you approved it (version N approved)", with a button that shows the approved version in
its place and goes back. Over the approved text a line says when it was approved. Where the document was cleared
(WP-334) none is drawn, nor the approved text, and the line on the approval goes: the next run plans first again. In its place
(WP-418) the line says who cleared it, when, and how many versions with a text are kept, where one is.

**Copy Plan** (WP-287), under the steps and shown with the session's plan, puts the plan on the clipboard, the document as it is
drawn and then the steps as an export writes them in Markdown (`markdown`), and says so as the app's other copies do (`feedback.copy_text`).
**Open Plan** (WP-332), beside it where the session has a document, opens the plan's window (`plan_window`) at the version
drawn: `open_plan(version)`, the tab's; where the document was cleared, at the newest version with a text. **Clear Plan…** (WP-322b), beside them where the session has a document and no run
of it is at work or waits, asks, and on yes calls `clear_plan()`, the tab's. **Make Project Plan** (WP-470), beside it while the tab is in a project and the session has a document or steps, is the tab's too
(`make_plan()`), also while a run is at work.

**Diagrams** (WP-401), under the plan: the session's named diagrams (`diagram_list`, `show_diagrams`), each with Open, which is
the tab's (`open_diagram(name, version)`).

What it shows is given (`show`, `show_document`, `show_diagrams`): the tab reads the plan from a run under way's events and from
the engine's `sessions/plan`, `sessions/planDocument` and `sessions/diagrams` (`agent_view`). `count()` is what stands under the pane's button, while steps are left."""
from gettext import gettext as _, ngettext
from typing import Any, Callable, List, Optional

from gi.repository import Adw, Gtk, Pango

from .. import run_words
from ..engine.names import CLEARED_BY_AGENT
from ..markdown_view import MarkdownView
from .agent_folders import ask
from .diagram_list import DiagramList
from .feedback import copy_text
from .plan_comment_list import handed_on
from .plans_part import make_words
from .timeline import PlanDrawing, plain
from .tool_switches import boxed
from .versions import newest_of


class PlanPage(Gtk.Box):
    """See the module. `changed()` is called when the person switches the plan."""

    def __init__(self, changed: Callable[[], Any], plan_again: Optional[Callable[[], Any]] = None,
                 open_plan: Optional[Callable[[int], Any]] = None,
                 clear_plan: Optional[Callable[[], Any]] = None,
                 open_diagram: Optional[Callable[[str, int], Any]] = None,
                 make_plan: Optional[Callable[[], Any]] = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_start=12, margin_end=12)
        self.changed = changed
        self.plan_again = plan_again
        self.open_plan = open_plan
        self.clear_plan = clear_plan
        self.restoring = False
        self.list = boxed(_('Plan'))
        self.switch = Adw.SwitchRow(title=_('Plan tool'), use_markup=False, title_lines=2,
                                    subtitle=_('The agent can keep a list of steps and marks them as it works.'))
        self.switch.connect('notify::active', self._switched)
        self.list.append(self.switch)
        # Translators: a switch of an agent's tab in a project: whether the agent can use the plans kept with the project.
        self.plans_switch = Adw.SwitchRow(title=_('Project Plans'), use_markup=False, title_lines=2, visible=False,
                                          subtitle=_('The agent can read and change the plans of this project, and draw its diagrams.'))
        self.plans_switch.connect('notify::active', self._switched)
        self.list.append(self.plans_switch)
        self.notice = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, visible=False, css_classes=['error'])
        # Where there is no plan, or the switch is off.
        self.line = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, css_classes=['dim-label'])
        # The session's plan (WP-411): the steps, under the line that says they are of an earlier run where they are, then
        # the buttons, then the plan document (WP-331).
        self.plan_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, visible=False)
        self.earlier = Gtk.Label(label=_('From an earlier run.'), xalign=0, wrap=True,
                                 css_classes=['dim-label', 'caption'], visible=False)
        self.drawing = PlanDrawing(_('Plan'))
        # Which version was approved, and the button that shows it in place of a newer one (WP-331); when it was. Of a
        # document that was cleared, that it was (WP-418).
        self.version_line = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, visible=False)
        self.swap = Gtk.Button(child=Gtk.Label(wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR), halign=Gtk.Align.START,
                               visible=False)
        self.swap.connect('clicked', self._swap)
        self.approved_on = Gtk.Label(xalign=0, wrap=True, css_classes=['dim-label', 'caption'], visible=False)
        self.document_text = MarkdownView()
        self.document_text.set_visible(False)
        # Copy Plan (WP-287): the plan as an export writes it, shown with the plan.
        self.copy = Gtk.Button(label=_('Copy Plan'))
        self.copy.connect('clicked', lambda button: copy_text(button, self.markdown()))
        self.open = Gtk.Button(label=_('Open Plan'), visible=False)
        self.open.connect('clicked', self._open)
        buttons = Adw.WrapBox(child_spacing=6, line_spacing=6)
        buttons.append(self.copy)
        buttons.append(self.open)
        # Translators: a button that asks, and then takes a session's plan document away from its later runs.
        self.clear = Gtk.Button(label=_('Clear Plan…'), visible=False)
        self.clear.connect('clicked', self._ask_clear)
        self.question: Optional[Adw.AlertDialog] = None  # Clear Plan's, while it is open
        self.make = Gtk.Button(label=make_words(), visible=False)
        self.make.connect('clicked', lambda _button: make_plan() if make_plan is not None else None)
        buttons.append(self.make)
        buttons.append(self.clear)
        for child in (self.earlier, self.drawing, buttons, self.version_line, self.swap, self.approved_on,
                      self.document_text):
            self.plan_box.append(child)
        # Where Plan first is on and the session's plan was approved: the line, and Plan Again.
        self.approved_box = Gtk.Box(spacing=12, visible=False)
        self.approved_line = Gtk.Label(label=_('This session’s plan was approved.'), xalign=0, wrap=True,
                                       hexpand=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
        self.again = Gtk.Button(label=_('Plan Again'), valign=Gtk.Align.CENTER)
        self.again.connect('clicked', self._again)
        self.approved_box.append(self.approved_line)
        self.approved_box.append(self.again)
        # Each sub-agent's, a drawing each, made as needed and kept.
        self.agents_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, visible=False)
        self.agent_drawings: List[PlanDrawing] = []
        self.agent_ids: List[str] = []  # the sub-agents shown, in order
        # The session's named diagrams (WP-401).
        self.open_diagram = open_diagram or (lambda _name, _version: None)
        self.diagrams = DiagramList(self.open_diagram)
        for child in (self.notice, self.approved_box, self.line, self.plan_box, self.diagrams, self.agents_box):
            self.append(child)
        self.plan: Optional[dict] = None
        self.from_earlier = False
        self.approval: Optional[dict] = None
        self.document: Optional[dict] = None  # the newest version, `{version, text}`
        self._approved: Optional[str] = None  # the approved version's text
        self._text: Optional[str] = None  # as drawn
        self._names: dict = {}
        self._swapped = False  # the approved version is shown in place of a newer one
        self._kept: Optional[int] = None  # of a document that was cleared, the version Open Plan opens, and the line's words
        self._cleared = ''
        self._show_line()

    def place_plan_first(self, row: Gtk.Widget) -> None:
        """Plan first's row (`approval.plan_first`, WP-285), the session's setting the guard panel writes, under the
        switch."""
        self.list.insert(row, 1)

    def show_project(self, inside: bool) -> bool:
        """Whether the tab is in a project, whose plans its agent can be given; whether that is news."""
        if inside == self.plans_switch.get_visible():
            return False
        root = self.plans_switch.get_root()
        focus = root.get_focus() if root is not None else None
        if not inside and focus is not None and (focus is self.plans_switch or focus.is_ancestor(self.plans_switch)):
            self.switch.grab_focus()  # nothing that goes keeps the keyboard
        self.plans_switch.set_visible(inside)
        self._show_plan_box()
        return True

    def say(self, words: str) -> None:
        """An error of Plan first or of Plan Again, over the plan; '' for none."""
        self.notice.set_text(plain(words))
        self.notice.set_visible(bool(words))

    def _again(self, _button) -> None:
        self.again.set_sensitive(False)  # one press; the session's change draws the page again
        if self.plan_again is not None:
            self.plan_again()

    def show_document(self, document: Optional[dict], approval: Optional[dict], approved: Optional[str],
                      plan_first: bool, cleared: bool = False, at_work: bool = False,
                      names: Optional[dict] = None, versions=(), cleared_by: Optional[str] = None) -> None:
        """Show the session's plan document (`document`, its newest version as `sessions/planDocument` gives it; None for
        none) and the approval of its plan (`approval`, `{at, taskId, version?}` as `sessions/plan` gives it, None for
        none, and `approved`, the approved text): the line and Plan Again where Plan first is on (`plan_first`) and it was
        approved; over the document which version was approved, and the way to it where that is not the newest. Where it
        was `cleared`, an approval of one of its versions is as none. Clear Plan is not offered while a run of the session is
        `at_work` or waits. `names`: what the names of diagrams are in the document (`document`) and in the approved text
        (`approved`), as `named_diagrams.read` gives them (WP-401). `versions`, every one kept, and `cleared_by`, who cleared it,
        both as `sessions/planDocument` gives them: what the line on a document that was cleared says (WP-418)."""
        before = self.approval
        self.approval = approval if isinstance(approval, dict) \
            and not (cleared and approval.get('version') is not None) else None
        if self.approval != before:
            self._swapped = False
        self.approved_box.set_visible(self.approval is not None and plan_first)
        self.again.set_sensitive(True)
        self.document = document if isinstance(document, dict) and isinstance(document.get('text'), str) else None
        self._names = names or {}
        self._approved = approved if isinstance(approved, str) and approved.strip() and self.approval is not None else None
        self.clear.set_visible(self.document is not None and not at_work)
        self._show_cleared(versions if cleared and self.document is None else (), cleared_by)
        self._show_document()
        self._show_plan_box()

    def _show_cleared(self, versions, by: Optional[str]) -> None:
        """The words on a document that was cleared, and the version Open Plan opens: the newest with a text, of those no turn
        replaced where one is; none where no version with a text is kept."""
        kept = [row for row in versions if row.get('size')]
        self._kept, self._cleared = None, ''
        if not kept:
            return
        stands = newest_of(kept)
        self._kept = kept[0]['version'] if stands is None else stands
        when = run_words.when(next((row.get('at') for row in versions if not row.get('superseded')), None))
        # Translators: on the agent tab's Plan page, in place of the plan document; {date} is a date and time.
        said = _('The agent cleared the plan document on {date}.') if by == CLEARED_BY_AGENT else \
            _('You cleared the plan document on {date}.')
        # Translators: follows "You cleared the plan document on …": how many versions of it from before are kept.
        count = ngettext('{n} earlier version is kept.', '{n} earlier versions are kept.', len(kept))
        self._cleared = f'{said.format(date=when)} {count.format(n=len(kept))}'

    def show_diagrams(self, diagrams: Optional[list]) -> None:
        """Show the session's named diagrams (as `sessions/diagrams` gives them; None for none)."""
        self.diagrams.show(diagrams)

    def _ask_clear(self, _button) -> None:
        if self.question is not None or self.clear_plan is None:
            return

        def closed() -> None:
            self.question = None
        self.question = ask(
            self, _('Clear the Plan?'),
            _('Later runs of this session are no longer given the plan document. Its versions are kept, and Open on '
              'a version’s line in the timeline still shows them.'),
            'clear', _('Clear Plan'), self.clear_plan, destructive=True, closed=closed)

    def _open(self, _button) -> None:
        number = self.approval.get('version') if self._swapped and self.approval is not None else (
            self.document.get('version') if self.document is not None else self._kept)
        if self.open_plan is not None and number is not None:
            self.open_plan(number)

    def _swap(self, _button) -> None:
        self._swapped = not self._swapped
        self._show_document()

    def _show_document(self) -> None:
        number = self.approval.get('version') if self.approval is not None else None
        newest = self.document.get('version') if self.document is not None else None
        changed = number is not None and newest is not None and newest != number
        swaps = changed and self._approved is not None
        # The approved text where the person asked for it, where it is the newest, and where there is no newest: steps
        # approved with no document, or the turns that wrote it replaced since.
        self._swapped = self._swapped and swaps
        whole = self.document is None or not changed and number is not None or swaps and self._swapped
        shown = self._approved if whole and self._approved is not None else (
            self.document['text'] if self.document is not None else None)
        if changed:
            # Translators: over the plan document on the agent tab's Plan page, where the agent changed it after the
            # person approved it; {n} is the number of the version approved.
            words = _('Changed since you approved it (version {n} approved)').format(n=number)
        elif number is not None:
            # Translators: over the plan document on the agent tab's Plan page; {n} is the number of its version.
            words = _('Approved: version {n}').format(n=number)
        else:
            words = ''
        self.version_line.set_text(self._cleared or (words if shown is not None else ''))
        self.version_line.set_visible(bool(self.version_line.get_text()))
        label = self.swap.get_child()
        assert isinstance(label, Gtk.Label)
        label.set_text(_('Show the Newest Version') if self._swapped else _('Show the Approved Version'))
        self.swap.set_visible(swaps)
        self.open.set_visible(self.document is not None or self._kept is not None)
        self.document_text.set_names(self._names.get('approved' if whole and self._approved is not None else 'document') or {},
                                     self.open_diagram)
        if shown != self._text:
            self._text = shown
            self.document_text.update(shown or '')
        self.document_text.set_visible(shown is not None)
        when = run_words.when(self.approval.get('at')) if self.approval is not None and shown is not None \
            and shown == self._approved and whole else ''
        # Translators: over the approved plan's text on the agent tab's Plan page; {date} is a date and time.
        self.approved_on.set_text(_('Approved on {date}').format(date=when) if when else '')
        self.approved_on.set_visible(bool(self.approved_on.get_text()))

    def _show_plan_box(self) -> None:
        has = self.plan is not None or self._text is not None
        self.plan_box.set_visible(has or bool(self._cleared))
        self.copy.set_visible(has)  # of a document that was cleared, with no steps, there is nothing to copy
        makes = self.plans_switch.get_visible() and (self.plan is not None or self.document is not None)
        if not makes:
            handed_on(self.make, self.copy)  # to none where that is away too: the next button clears the plan
        self.make.set_visible(makes)
        self.drawing.set_visible(self.plan is not None)
        self._show_line()

    def on(self) -> bool:
        return self.switch.get_active()

    def set_on(self, on: bool) -> None:
        self._set(self.switch, on)

    def plans_on(self) -> bool:
        return self.plans_switch.get_active()

    def set_plans_on(self, on: bool) -> None:
        self._set(self.plans_switch, on)

    def _set(self, switch: Adw.SwitchRow, on: bool) -> None:
        restoring, self.restoring = self.restoring, True
        try:
            switch.set_active(on)
        finally:
            self.restoring = restoring

    def _switched(self, *_args) -> None:
        self._show_line()
        if not self.restoring:
            self.changed()

    def _show_line(self) -> None:
        if not self.on():
            words = _('The plan is switched off for this session.')
        elif self.plan is None and self._text is None and not self._cleared:
            words = _('No plan yet. The agent writes one for work of several steps.')
        else:
            words = ''
        self.line.set_text(words)
        self.line.set_visible(bool(words))

    def show(self, plan: Optional[dict], earlier: bool = False, agents=()) -> None:
        """Show the session's plan (`plan`, its activity's content `{steps, explanation?}`; None, or one with no steps,
        for none), said to be of an earlier run where `earlier`; and the sub-agents' (`agents`, each (id, name, state,
        its plan's content))."""
        self.plan = plan if run_words.plan_steps(plan) else None
        self.from_earlier = earlier and self.plan is not None
        if self.plan is not None:
            self.drawing.draw(self.plan)
        self.earlier.set_visible(self.from_earlier)
        self._show_plan_box()
        listed = [(agent_id, name, state, content) for agent_id, name, state, content in agents
                  if run_words.plan_steps(content)]
        while len(self.agent_drawings) < len(listed):
            drawing = PlanDrawing('')
            self.agent_drawings.append(drawing)
            self.agents_box.append(drawing)
        for drawing, (_agent_id, name, state, content) in zip(self.agent_drawings, listed):
            drawing.set_heading(name)
            drawing.set_note(run_words.agent_state_words(state))
            drawing.draw(content)
            drawing.set_visible(True)
        for drawing in self.agent_drawings[len(listed):]:
            drawing.set_visible(False)
        self.agent_ids = [found[0] for found in listed]
        self.agents_box.set_visible(bool(listed))

    def markdown(self) -> str:
        """The session's plan as Copy Plan copies it: the document as it is drawn, then the steps in Markdown as an export
        writes them, a list item a step (`run_words.plan_markdown`); '' for none."""
        steps = run_words.plan_markdown('\n'.join(run_words.plan_lines(self.plan)))
        return '\n\n'.join(part for part in ((self._text or '').strip('\n'), steps) if part)

    def show_ended(self, words: str) -> None:
        """Under the count of the session's plan, the words of the newest run that ended with its plan's steps left
        (`run_words.plan_ended_words`, WP-286); '' for none: a run under way, or the plan finished or cleared."""
        self.drawing.set_note(words)

    def count(self) -> str:
        """How many steps of the session's plan are done, of how many, while some are left; else ''."""
        steps = run_words.plan_steps(self.plan)
        done = sum(1 for _text, status in steps if status == run_words.COMPLETED)
        if not steps or done == len(steps):
            return ''
        return f'{done}/{len(steps)}'
