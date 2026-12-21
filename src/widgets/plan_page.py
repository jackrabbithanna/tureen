"""The agent tab's Plan page (step 12, WP-283): the switch of the agent's plan at its head, then the session's plan as
it stands, then the plan of each sub-agent of the session's newest run. Nothing on it is edited but the switch.

**The switch,** `Plan` (`presets.PLAN`), is what was on the Sub-agents page: `on()` and `set_on()`, `changed()` called
when the person switches it, not when it is set. **The plan** is drawn as the timeline's row draws it
(`timeline.PlanDrawing`): how many steps are done, the explanation, and a line a step with its mark, said in words to
a reader of the screen; over it "From an earlier run." where the session's newest run did not write it; under its count,
a dim line where the newest run ended with steps left, in the words every place says it (`show_ended`, WP-286). **Each
sub-agent's plan** follows under its name and its state (`run_words.agent_state_words`), in the order the sub-agents
were started; one with no plan, or one cleared, is not listed. Where there is no plan, a line says so; where the
switch is off, a line says that instead, and a plan that stands is still shown under it.

**Plan first** (`approval.plan_first`, WP-285) is under the switch, the guard panel's row (`place_plan_first`). Where
Plan first is on and the session's plan was approved, a line says so, with **Plan Again** (`plan_again()`, which the
tab answers with `sessions/update`'s `planAgain`); and where a plan was approved, its text is drawn over the steps as a
reply is drawn, under a line that says when (`show_approval`).

**Copy Plan** (WP-287), under the session's plan and shown with it, puts the plan on the clipboard as an export writes
it in Markdown (`markdown`), and says so as the app's other copies do (`feedback.copy_text`).

What it shows is given (`show`, `show_approval`): the tab reads the plan from a run under way's events and from the
engine's `sessions/plan` (`agent_view`). `title()` is the page's title, with the count while steps are left."""
from gettext import gettext as _
from typing import Any, Callable, List, Optional

from gi.repository import Adw, Gtk, Pango

from .. import run_words
from ..markdown_view import MarkdownView
from .feedback import copy_text
from .timeline import PlanDrawing
from .tool_switches import boxed


class PlanPage(Gtk.Box):
    """See the module. `changed()` is called when the person switches the plan."""

    def __init__(self, changed: Callable[[], Any], plan_again: Optional[Callable[[], Any]] = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        self.changed = changed
        self.plan_again = plan_again
        self.restoring = False
        self.list = boxed(_('Plan'))
        self.switch = Adw.SwitchRow(title=_('Plan tool'), use_markup=False, title_lines=2,
                                    subtitle=_('The agent can keep a list of steps and marks them as it works.'))
        self.switch.connect('notify::active', self._switched)
        self.list.append(self.switch)
        # Where there is no plan, or the switch is off.
        self.line = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, css_classes=['dim-label'])
        # The session's plan, under the line that says it is of an earlier run where it is. An approved plan's text
        # (WP-285) goes between that line and the steps.
        self.plan_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, visible=False)
        self.earlier = Gtk.Label(label=_('From an earlier run.'), xalign=0, wrap=True,
                                 css_classes=['dim-label', 'caption'], visible=False)
        self.drawing = PlanDrawing(_('Plan'))
        # The approved plan's text (WP-285), under when it was approved.
        self.approved_on = Gtk.Label(xalign=0, wrap=True, css_classes=['dim-label', 'caption'], visible=False)
        self.approved_text = MarkdownView()
        self.approved_text.set_visible(False)
        self.plan_box.append(self.earlier)
        self.plan_box.append(self.approved_on)
        self.plan_box.append(self.approved_text)
        self.plan_box.append(self.drawing)
        # Copy Plan (WP-287): the plan as an export writes it, shown with the plan.
        self.copy = Gtk.Button(label=_('Copy Plan'), halign=Gtk.Align.START)
        self.copy.connect('clicked', lambda button: copy_text(button, self.markdown()))
        self.plan_box.append(self.copy)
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
        for child in (self.list, self.approved_box, self.line, self.plan_box, self.agents_box):
            self.append(child)
        self.plan: Optional[dict] = None
        self.from_earlier = False
        self.approval: Optional[dict] = None
        self._text: Optional[str] = None
        self._show_line()

    def place_plan_first(self, row: Gtk.Widget) -> None:
        """Plan first's row (`approval.plan_first`, WP-285), the session's setting the guard panel writes, under the
        switch."""
        self.list.append(row)

    def _again(self, _button) -> None:
        self.again.set_sensitive(False)  # one press; the session's change draws the page again
        if self.plan_again is not None:
            self.plan_again()

    def show_approval(self, approval: Optional[dict], text: Optional[str], plan_first: bool) -> None:
        """Show the session's approval of its plan (`approval`, `{at, taskId}` as `sessions/plan` gives it; None for
        none) and the approved plan's text (`text`): the line and Plan Again where Plan first is on (`plan_first`)
        and it was approved; the text over the steps, under when it was approved."""
        self.approval = approval if isinstance(approval, dict) else None
        self.approved_box.set_visible(self.approval is not None and plan_first)
        self.again.set_sensitive(True)
        shown = text if isinstance(text, str) and text.strip() and self.approval is not None else None
        if shown != self._text:
            self._text = shown
            self.approved_text.update(shown or '')
        self.approved_text.set_visible(shown is not None)
        when = run_words.when(self.approval.get('at')) if self.approval is not None else ''
        # Translators: over the approved plan's text on the agent tab's Plan page; {date} is a date and time.
        self.approved_on.set_text(_('Approved on {date}').format(date=when) if shown is not None and when else '')
        self.approved_on.set_visible(bool(self.approved_on.get_text()))

    def on(self) -> bool:
        return self.switch.get_active()

    def set_on(self, on: bool) -> None:
        restoring, self.restoring = self.restoring, True
        try:
            self.switch.set_active(on)
        finally:
            self.restoring = restoring

    def _switched(self, *_args) -> None:
        self._show_line()
        if not self.restoring:
            self.changed()

    def _show_line(self) -> None:
        if not self.on():
            words = _('The plan is switched off for this session.')
        elif self.plan is None:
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
        self.plan_box.set_visible(self.plan is not None)
        self.earlier.set_visible(self.from_earlier)
        self._show_line()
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
        """The session's plan as Copy Plan copies it: in Markdown as an export writes it, a list item a step
        (`run_words.plan_markdown`); '' for none."""
        return run_words.plan_markdown('\n'.join(run_words.plan_lines(self.plan)))

    def show_ended(self, words: str) -> None:
        """Under the count of the session's plan, the words of the newest run that ended with its plan's steps left
        (`run_words.plan_ended_words`, WP-286); '' for none: a run under way, or the plan finished or cleared."""
        self.drawing.set_note(words)

    def title(self) -> str:
        """The page's title: with how many steps of the session's plan are done, of how many, while some are left."""
        steps = run_words.plan_steps(self.plan)
        done = sum(1 for _text, status in steps if status == run_words.COMPLETED)
        if not steps or done == len(steps):
            return _('Plan')
        # Translators: the Plan page's title while steps of the agent's plan are left: how many are done, of how many.
        return _('Plan {done}/{count}').format(done=done, count=len(steps))
