"""The agent tab's Plan page (step 12, WP-283): the switch of the agent's plan at its head, then the session's plan as
it stands, then the plan of each sub-agent of the session's newest run. Nothing on it is edited but the switch.

**The switch,** `Plan` (`presets.PLAN`), is what was on the Sub-agents page: `on()` and `set_on()`, `changed()` called
when the person switches it, not when it is set. **The plan** is drawn as the timeline's row draws it
(`timeline.PlanDrawing`): how many steps are done, the explanation, and a line a step with its mark, said in words to
a reader of the screen; over it "From an earlier run." where the session's newest run did not write it. **Each
sub-agent's plan** follows under its name and its state (`run_words.agent_state_words`), in the order the sub-agents
were started; one with no plan, or one cleared, is not listed. Where there is no plan, a line says so; where the
switch is off, a line says that instead, and a plan that stands is still shown under it.

What it shows is given (`show`): the tab reads the plan from a run under way's events and from the engine's
`sessions/plan` (`agent_view`). `title()` is the page's title, with the count while steps are left."""
from gettext import gettext as _
from typing import Any, Callable, List, Optional

from gi.repository import Adw, Gtk, Pango

from .. import run_words
from .timeline import PlanDrawing
from .tool_switches import boxed


class PlanPage(Gtk.Box):
    """See the module. `changed()` is called when the person switches the plan."""

    def __init__(self, changed: Callable[[], Any]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        self.changed = changed
        self.restoring = False
        self.list = boxed(_('Plan'))
        self.switch = Adw.SwitchRow(title=_('Plan'), use_markup=False, title_lines=2,
                                    subtitle=_('The agent keeps a list of steps and marks them as it works.'))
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
        self.plan_box.append(self.earlier)
        self.plan_box.append(self.drawing)
        # Each sub-agent's, a drawing each, made as needed and kept.
        self.agents_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, visible=False)
        self.agent_drawings: List[PlanDrawing] = []
        self.agent_ids: List[str] = []  # the sub-agents shown, in order
        for child in (self.list, self.line, self.plan_box, self.agents_box):
            self.append(child)
        self.plan: Optional[dict] = None
        self.from_earlier = False
        self._show_line()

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

    def title(self) -> str:
        """The page's title: with how many steps of the session's plan are done, of how many, while some are left."""
        steps = run_words.plan_steps(self.plan)
        done = sum(1 for _text, status in steps if status == run_words.COMPLETED)
        if not steps or done == len(steps):
            return _('Plan')
        # Translators: the Plan page's title while steps of the agent's plan are left: how many are done, of how many.
        return _('Plan {done}/{count}').format(done=done, count=len(steps))
