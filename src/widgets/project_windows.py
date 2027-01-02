"""The windows of the plans of projects, and of the diagrams of projects, that are open (step 25, WP-469): one for each, kept by the main window beside the Activity window
and over none, so that one stays as a tab it was opened from is closed. The main window closes them as it shuts down (`ProjectWindows.close`), or the
application would not end.

They are opened by the main window (`show_plan`, `show_project_diagram`), and from anywhere else, a plan's own window too, by an action of the application
(`open_plan`, `open_diagram`), as a session is (`other_sessions.open_session`).

**A diagram** is named by its project and its name, as a plan shows it, or by its id, as a run's line has it. Each read of one says its id, so two windows that were opened at one diagram in the
two ways are told then: the later closes, and the one that was there shows its version (`ProjectWindows.is_of`).

**The person's comments** on a plan (`project_plan_comments.ProjectPlanComments`) are held here while something of them is asked for or left to do, beyond the plan's window too.

**A text that is not saved** of a plan's document (`plan_keeping.Keeping`) is held here until it is kept, beyond its window: the main window waits for it as it quits, as it does for its drafts."""
from gettext import gettext as _
from typing import Any, Callable, Collection, Dict, List, Optional

from gi.repository import Gio, GLib

OPEN_PLAN, OPEN_DIAGRAM = 'open-project-plan', 'open-project-diagram'
# The form of what each is given: the plan, a version of it, 0 for the newest, and the name of a heading, '' for none; the project or '', the diagram's id or '', its name, and a version as above.
GIVEN = {OPEN_PLAN: '(sis)', OPEN_DIAGRAM: '(sssi)'}


def ask(action: str, *given: Any) -> None:
    app = Gio.Application.get_default()
    if app is not None:
        app.activate_action(action, GLib.Variant(GIVEN[action], given))


def open_plan(plan_id: str, version: Optional[int] = None, section: Optional[str] = None) -> None:
    """Open a plan's window, at a version of its document and at the heading of a name; the newest and the beginning for None."""
    ask(OPEN_PLAN, plan_id, version or 0, section or '')


def open_diagram(where: dict, name: str, version: Optional[int] = None) -> None:
    """Open the window of a project's diagram of this `name` at a version, the newest for None: `where`, its `projectId`, or its `id`."""
    ask(OPEN_DIAGRAM, where.get('projectId') or '', where.get('id') or '', name, version or 0)


class ProjectWindows:
    """See the module. `window` is the main one."""

    def __init__(self, window: Any) -> None:
        self.window, self.context = window, window.context
        self.plans: Dict[str, Any] = {}  # each plan's id: its `project_plan_window.ProjectPlanWindow`
        self.diagrams: List[Any] = []  # the `diagram_window.DiagramWindow` of each diagram
        self.comments: Dict[str, Any] = {}  # by the plan's id, the person's comments on it that no agent has read
        self.texts: Dict[str, Any] = {}  # by the plan's id, what keeps the text that is written for it (`plan_keeping.Keeping`)

    def submit(self, work: Callable[[], None]) -> bool:
        """`work` given to a worker; False where the workers are shut down."""
        try:
            self.context.services.control.submit(work)
        except RuntimeError:
            return False
        return True

    def call(self, work: Callable[[], Any], then: Callable[[Any, Any], Any]) -> None:
        """A call of the engine on a worker, and `then(result, error)` on the main loop."""
        def made() -> None:
            result = error = None
            try:
                result = work()
            except Exception as exc:
                error = exc
            GLib.idle_add(lambda: then(result, error) and False)
        if not self.submit(made):
            GLib.idle_add(lambda: then(None, RuntimeError(_('Error occurred.'))) and False)

    def asked(self, action: str, given: Any) -> None:
        """One of the two actions, with what it was given."""
        if action == OPEN_PLAN:
            plan_id, version, section = given
            self.show_plan(plan_id, version or None, section or None)
        else:
            project_id, diagram_id, name, version = given
            self.show_diagram({'id': diagram_id} if diagram_id else {'projectId': project_id}, name, version or None)

    def show_plan(self, plan_id: str, version: Optional[int] = None, section: Optional[str] = None, task: Optional[int] = None) -> Any:
        """The window of a plan: the one open, raised, or a new one; at a `task` of it, by its number. Returns it."""
        window = self.plans.get(plan_id)
        if window is None:
            from .project_plan_window import ProjectPlanWindow
            window = self.plans[plan_id] = ProjectPlanWindow(self, plan_id, version)
        elif version is not None:
            window.show_version(version)
        if section:
            window.show_section(section, version)
        if task is not None:
            window.show_task(task)
        window.present()
        return window

    def show_diagram(self, where: dict, name: str, version: Optional[int] = None) -> Any:
        """The same of a project's diagram."""
        window = next((each for each in self.diagrams if each.named.is_at(where, name)), None)
        if window is None:
            from .diagram_versions import project_window
            window = project_window(self, where, name, version)
            self.diagrams.append(window)
        else:
            window.named.show_version(version)
        window.present()
        return window

    def text_of(self, plan_id: str) -> Any:
        """What keeps the text written for a plan: the one of before, where that has something left to keep."""
        from .plan_keeping import Keeping
        self.texts = {each: keeping for each, keeping in self.texts.items() if each == plan_id or not keeping.settled}
        if plan_id not in self.texts:
            self.texts[plan_id] = Keeping(self.context.engine, plan_id, self.window.text_failed)
        return self.texts[plan_id]

    def comments_of(self, plan_id: str) -> Any:
        """The person's comments on a plan: those of before, where something of them is left to do."""
        from .project_plan_comments import ProjectPlanComments
        self.comments = {each: comments for each, comments in self.comments.items() if each in self.plans or not comments.settled}
        if plan_id not in self.comments:
            self.comments[plan_id] = ProjectPlanComments(self.context.engine, plan_id, self.call)
        return self.comments[plan_id]

    def sessions_moved(self, session_ids: Collection[str]) -> None:
        """The engine told of these sessions, a new title of one among it, of which a plan's window hears nothing else."""
        for window in self.plans.values():
            window.sessions_moved(session_ids)

    def is_of(self, window: Any, diagram_id: str) -> None:
        """A diagram's window learnt the id of what it shows: where another shows it already, that one takes its place."""
        other = next((each for each in self.diagrams if each is not window and each.named.id == diagram_id), None)
        if other is not None:
            other.named.show_version(window.named.shown)
            other.present()
            window.close()

    def gone(self, window: Any) -> None:
        """One has closed."""
        self.plans = {plan_id: each for plan_id, each in self.plans.items() if each is not window}
        self.diagrams = [each for each in self.diagrams if each is not window]

    def close(self) -> None:
        for window in [*self.plans.values(), *self.diagrams]:
            window.close()


__all__ = ['GIVEN', 'OPEN_DIAGRAM', 'OPEN_PLAN', 'ProjectWindows', 'ask', 'open_diagram', 'open_plan']
