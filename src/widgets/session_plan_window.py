"""The plan's window for a session's own plan (step 14, WP-332): `plan_window.PlanWindow` filled from one session.

**Whose it is.** One for a session, made by the view that draws the session's timeline, the Agents tab or the Activity
window's page of a session (`agent_view.AgentRows.open_plan`), from the Plan panel's Open Plan, the timeline's line of a version
and the plan's question's card; opened again, it is raised, at the version asked for. It closes with that view (the tab closed, the window or the
application ending), and once the engine no longer has the
session, whoever removed it; its owner is told by nothing but `rows.plan_window`, None from then on.

**What it has beside the document.** In the column the session's checklist (**Steps**, `timeline.PlanDrawing`). **Restore This Version** is off while a run of the
session is at work or waits, and its tooltip says why.

**Make Project Plan** (`make_project_plan`, WP-470) is in the bar of tools while the session is in a project and has a document or steps; not in the Activity window (`rows.makes_plans`).

**The plan's question,** while it waits, is answered here as on its card, through the same `Answering`: the bar's buttons send
the timeline's `answer`, and may be pressed when the card's may. They are offered at the version the question asks about
alone. What a refused answer says is said here too (`Answering.failure`).

**The answer a question is about** (WP-477), where that would take the place of a version the agent had not read whole, is one more entry of both drop-downs while the question waits (`ANSWER`, a
number that stands for it in these windows alone): with the text the question carries, compared, copied and saved as a version is, and with no number anywhere. The card's **Compare** opens it against that
version. It takes no comments, whose message names a version by its number. Approved, it is the version it was kept as, in the place it was read at; answered in any other way it is gone, and the newest
version shown (`settle`).

**Comments** are the tab's (`rows.comments`), and the Activity window's page, which has none, offers no comment. One button sends them all, its words saying where: with the plan's
question's answer Send Back, to the run at work, or into the tab's next message.

It reads the engine on a worker: the session, its plan and the versions (`sessions/planDocument`) once, and again as the
owner's runs write a version, answer the question or end (`moved`) and as the engine says the session changed; and the text of a
version by its number, once."""
from gettext import gettext as _
import logging
from types import SimpleNamespace
from typing import Any, List, Optional

from gi.repository import Adw, GLib, Gtk

from .. import named_diagrams, plan_comments, run_words
from ..engine import events as ev
from ..engine import reader as rd
from ..history import display_chat_title
from ..named_diagrams import Names
from . import timeline as tl
from .answering import compacting, newest, open_questions, waits
from .make_project_plan import MakeProjectPlan
from .plan_comment_list import NEXT, RUN, handed_on
from .plan_question import APPROVE, REVISE, STOP, answer_text, asked, plan_question, replaced
from .plans_part import make_words
from .plan_window import ANSWER, PlanWindow, Read, _said, _words
from .versions import version_words

log = logging.getLogger(__name__)


def _version(item) -> Optional[int]:
    """The version of the plan document an item of a run says was written, or cleared it; None for any other item."""
    content = item.fields.get('content')
    if item.fields.get('activityType') != run_words.PLAN_DOCUMENT or not isinstance(content, dict):
        return None
    version = content.get('version')
    return version if type(version) is int else None


def about_words(version: int) -> str:
    """What the plan's question is about, where something else is shown."""
    if version == ANSWER:
        # Translators: in the window of a plan document: the plan to approve is the agent's answer, which is no version yet.
        return _('The question is about the answer.')
    # Translators: in the window of a plan document, at another version than the one to approve.
    return _('The question is about version {n}.').format(n=version)


class SessionPlanWindow(PlanWindow):
    """See the module. Made by `rows` (`agent_view.AgentRows`), for its session, at a `version` of its document, or at the answer its question asks about (None) `against` a version."""
    __gtype_name__ = 'TureenSessionPlanWindow'

    def __init__(self, rows: Any, session_id: str, version: Optional[int], against: Optional[int] = None) -> None:
        root = rows.timeline.get_root()
        super().__init__(rows.engine, root.get_application() if isinstance(root, Gtk.Window) else None, rows.call, rows.submit,
                         ANSWER if version is None else version, against, rows.comments)
        self.rows, self.session_id = rows, session_id
        self._over: Optional[tuple] = None  # the question whose answer is an entry: (its run, its id, the version it would take the place of)
        self._plan: Optional[dict] = None  # the session's checklist as read, and as drawn
        self._steps: Any = None
        self._key: Any = None
        self._project: Optional[str] = None  # the one the session is in, whose diagrams a name is looked for among last (WP-468)
        self._question: Optional[str] = None  # the id of the question on the bar
        self._subscription: Optional[int] = None
        rows.answers.failure = ''  # one said before is the owner's
        self.begin()

    # The widgets.

    def tool_parts(self) -> List[Gtk.Widget]:
        self.make = Gtk.Button(label=make_words(), visible=False)
        self.make.connect('clicked', lambda _button: MakeProjectPlan(self.engine, self.call, self.session_id).present(self))
        return [self.make]

    def side_parts(self) -> List[Gtk.Widget]:
        self.steps = tl.PlanDrawing(_('Steps'))
        self.steps.set_margin_start(6)
        self.steps.set_visible(False)
        return [self.steps]

    def bar_parts(self) -> List[Gtk.Widget]:
        """The plan's question while it waits."""
        self.bar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=6, margin_bottom=6, visible=False,
                           accessible_role=Gtk.AccessibleRole.GROUP)
        self.asks = _words('heading')
        self.other = Gtk.Box(spacing=12, visible=False)
        self.other_words = _words()
        self.other_words.set_hexpand(True)
        self.other_button = Gtk.Button(label=_('Show It'), valign=Gtk.Align.CENTER)
        self.other_button.connect('clicked', lambda _button: self._show_asked())
        self.other.append(self.other_words)
        self.other.append(self.other_button)
        # The words of a plan sent back, asked for once the button is pressed.
        self.words_box = Gtk.Box(spacing=6, visible=False)
        self.words = Gtk.Entry(placeholder_text=_('What to change'), hexpand=True)
        self.words.update_property([Gtk.AccessibleProperty.LABEL], [_('What to change')])
        self.words.connect('activate', lambda _entry: self._answer(REVISE))
        self.send = Gtk.Button(label=_('Send Back'))
        self.send.connect('clicked', lambda _button: self._answer(REVISE))
        self.words_box.append(self.words)
        self.words_box.append(self.send)
        self.answers = Adw.WrapBox(child_spacing=6, line_spacing=6, align=1.0, visible=False)
        self.stop = Gtk.Button(label=_('Stop'))
        self.stop.connect('clicked', lambda _button: self._answer(STOP))
        self.revise = Gtk.Button(label=_('Send Back With Words…'))
        self.revise.connect('clicked', lambda _button: self._ask_words())
        self.approve = Gtk.Button(label=_('Approve'), css_classes=['suggested-action'])
        self.approve.connect('clicked', lambda _button: self._answer(APPROVE))
        for button in (self.stop, self.revise, self.approve):
            self.answers.append(button)
        self.chosen = _words('dim-label')
        self.note = _words('dim-label')
        for child in (self.asks, self.other, self.words_box, self.answers, self.chosen, self.note):
            self.bar.append(child)
        return [self.bar]

    # Reading.

    def read_plan(self) -> Optional[Read]:
        session = {'contextId': self.session_id}
        found = self.engine.get_session(session)
        if found is None:
            return None
        versions, plan = self.engine.session_plan_document(session)['versions'], self.engine.session_plan(session)
        title = tl.plain(display_chat_title(found.get('title') or ''))
        # Translators: the title of the window with a session's plan document; {title} is the session's.
        return Read(_('Plan · {title}').format(title=title) if title else _('Plan'), versions, plan.get('approval') or {}, (found.get('projectId'), plan.get('plan')))

    def taken(self, rest: Any) -> None:
        self._project, self._plan = rest

    def read_text(self, version: int) -> Optional[str]:
        return (self.engine.session_plan_document({'contextId': self.session_id, 'version': version}).get('document') or {}).get('text')

    def read_names(self, text: str, approved: Optional[dict]) -> Names:
        return named_diagrams.read(self.engine, self.session_id, text, approved, self._project)

    def write_again(self, version: int) -> int:
        return self.engine.restore_plan_document({'contextId': self.session_id, 'version': version})['version']

    def open_diagram(self, name: str, version: int, of_project: bool = False) -> None:
        self.rows.open_diagram(name, version, of_project)

    def follow(self) -> None:
        try:
            self._subscription = self.engine.listen_sessions(
                lambda item: GLib.idle_add(self._noticed, item.get('contextIds') or []))
        except Exception:
            log.warning('The plan’s window does not follow its session', exc_info=True)

    def _noticed(self, sessions) -> bool:
        if not self.closed and self.session_id in sessions:
            self._read()
        return False

    def unfollow(self) -> None:
        if self._subscription is not None:
            try:
                self.engine.unsubscribe(self._subscription)
            except Exception:
                log.debug('The plan’s window could not stop following its session', exc_info=True)
        if self.rows.plan_window is self:
            self.rows.plan_window = None

    def rejoin(self) -> None:
        """Attached again after a lost connection, which ended what was listened to."""
        if not self.closed:
            self.follow()
            self._read()

    def _run(self):
        return newest(self.rows.timeline)

    def moved(self) -> None:
        """The owner's runs or answers moved: read again where the newest run, how it stands, the versions it wrote or the
        answers to its question are not as they were; and the question's bar and the steps drawn."""
        if self.closed:
            return
        reader = self._run()
        if reader is not None:
            items = list(run_words.walk(reader.root))
            key = (reader.task_id, reader.root.fields.get('state'),
                   max((_version(item) or 0 for item in items), default=0),
                   sum((item.fields.get('content') or {}).get('version') or 0 for item in items
                       if item.fields.get('activityType') in (run_words.NAMED_DIAGRAM, run_words.PROJECT_DIAGRAM)),
                   sum(1 for item in items if item.kind == rd.CUSTOM and item.fields.get('name') == ev.PLAN_ANSWERED))
            if key != self._key:
                self._key = key
                self._read()
        self.settle()
        self._offer()
        self.draw_own()
        self._draw_bar()

    # The versions.

    def _from_answers(self) -> set:
        """The versions Tureen kept from a run's answer, as the session's runs say it."""
        session = self.rows.timeline.session
        return {_version(item) for run in (session.runs.values() if session else ()) for item in run_words.walk(run.root)
                if _version(item) is not None and item.fields['content'].get('from') == run_words.PLAN_FROM_ANSWER}

    def words_of(self, rows: List[dict], newest_one: Optional[int]) -> List[str]:
        from_answers = self._from_answers()
        return [self.version_words(row, newest_one, from_answers) for row in rows]

    def version_words(self, row: dict, newest_one: Optional[int], from_answers: set) -> str:
        """What a version is, in words."""
        # Translators: a version of a plan document with which the agent took the document away.
        return version_words(row, newest_one, self.approved, _('cleared'),
                             _('from the answer') if row['version'] in from_answers else '')

    def more_entries(self) -> List[tuple]:
        # Translators: in the lists of a plan document's versions: the agent's answer that waits for approval and is no version yet.
        return [(ANSWER, _('The answer'))] if ANSWER in self.texts else []

    def _need(self, version: int) -> bool:
        return version in self.texts if version == ANSWER else super()._need(version)  # its question carries the text

    def _takes_comments(self) -> bool:
        return super()._takes_comments() and self.drawn is not None and self.drawn[0] != ANSWER

    def _at_work(self) -> bool:
        """Whether a run or a compact of the session is at work, or a run of it waits, which the engine refuses a restoring for."""
        reader = self._run()
        return compacting(self.rows.timeline) is not None or reader is not None and (waits(reader) or (
            not reader.root.fields.get('truncated') and reader.root.fields.get('state') in (rd.NEW, rd.WORKING)))

    def why_not_restored(self) -> str:
        return _('A run of this session is at work or waits for an answer. Stop it or answer it first, then '
                 'restore the version.') if self._at_work() else ''

    def show_answer(self, against: Optional[int]) -> None:
        """Show the answer the plan's question asks about, against the version it would take the place of: the card's Compare."""
        if self.closed:
            return
        self.shown, self.against = ANSWER, against
        self.settle()
        self._chosen()

    # The answer the question asks about.

    def settle(self) -> None:
        """Have that answer among the entries while its question waits; and once that is answered, what it came to in its place: the version it was kept as, as soon as its text is read, or for one
        not approved the newest."""
        found = self._asked_now()
        over = None
        if found is not None and found[2] == ANSWER:
            over = (found[0].task_id, found[1].fields.get('interruptId'), replaced(found[1].fields))
        if self._over is not None and self._over != over:
            settled, kept = self._came_to(*self._over)
            if settled or over is not None:
                self._answer_gone(kept)
        if found is not None and over is not None and self._over is None:
            self._over = over
            self.texts[ANSWER] = answer_text(found[1].fields)
            for held in (self.names, self._draws):
                held.pop(ANSWER, None)  # what was read late of an answer before it
            self.renew_names()
        if self._over is None and ANSWER in (self.shown, self.against) and self.newest() is not None:
            self._answer_gone(None)  # the card's button, pressed as the question was answered

    def _came_to(self, task_id: str, interrupt_id: str, over: int) -> tuple:
        """Whether it is known what came of an answer whose question waits no more, and the version it was kept as, None for none. Not known: its run is not read so far, or has not kept it yet."""
        session = self.rows.timeline.session
        run = session.runs.get(task_id) if session is not None else None
        item = next((item for item in run_words.walk(run.root) if item.kind == rd.INTERRUPT
                     and item.fields.get('interruptId') == interrupt_id), None) if run is not None else None
        if run is None or item is None:
            return False, None
        ended = run.root.fields.get('truncated') or run.root.fields.get('state') not in (rd.NEW, rd.WORKING, rd.PENDING, rd.WAITING)
        state, payload = item.fields.get('state'), item.fields.get('payload')
        if state == rd.OPEN:
            return bool(item.fields.get('ended') or ended), None
        if state != ev.RESOLVED or not isinstance(payload, dict) or payload.get('optionId') != APPROVE:
            return True, None
        kept = min((row['version'] for row in self.versions if row['version'] > over and not row.get('superseded')), default=None)
        if kept is None:
            return bool(ended and self._known == self._asked), None  # one that ended keeps it no more, once the versions are read after that
        if ANSWER in (self.shown, self.against):
            self._told = max(self._told or 0, kept)  # the person has read it: it is not offered
            return self._need(kept), kept
        return True, kept

    def _answer_gone(self, kept: Optional[int]) -> None:
        """The answer is an entry no more. Where it was shown or compared with, `kept`, the version it was kept as, is from here on, in its place as it is drawn; for None the newest is shown."""
        text, names, draws = self.texts.pop(ANSWER, None), self.names.pop(ANSWER, None), self._draws.pop(ANSWER, None)
        over, self._over = self._over[2] if self._over is not None else self.against, None
        if ANSWER in (self.shown, self.against):
            self.shown = self.shown if self.shown != ANSWER else kept or self.newest() or over or 1
            self.against = self.against if self.against != ANSWER else kept
            if self.against == self.shown:
                self.against = None
        if self.drawn is not None and ANSWER in self.drawn:
            if kept is None or self.texts.get(kept) != text:
                self.drawn = None
            else:
                self.drawn = (kept if self.drawn[0] == ANSWER else self.drawn[0], kept if self.drawn[1] == ANSWER else self.drawn[1])
                self.names[kept] = names or {}
                if draws is not None:
                    self._draws[kept] = draws
                self._offer_comments()
                self._draw_comments()
                self._draw_counted()
                self._offer_pictures()
        self.renew_names()
        self._chosen()

    # The comments.

    def _draw_sending(self) -> None:
        """The button that sends the comments: where they go now."""
        if self.comments is None or self.drawn is None:
            return
        found, ready, note = self._asked_now(), not self.comments.sending, ''
        if found is not None and found[2] != ANSWER:
            reader, item, version = found
            said = self.rows.answers.labels(SimpleNamespace(task_id=reader.task_id, fields=item.fields), reader)
            here = self.drawn[0] == version
            words, ready = _('Send Back With Comments'), said.get('offer', True) and bool(said.get('ready')) and here
            note = '' if here else about_words(version)
        elif self.comments.where() == NEXT:
            words = _('Put Comments in the Next Message')
        else:
            words = _('Send Comments')
            if self.comments.where() != RUN:
                ready, note = False, _('They can be sent once the run goes on or has ended.')
        self.listed.offer(words, ready, note)

    def _remove_comment(self, each: dict) -> None:
        at = next((index for index, row in enumerate(self.listed.rows) if row.comment is each), 0)
        super()._remove_comment(each)
        rows = self.listed.rows
        (rows[min(at, len(rows) - 1)].remove if rows else self.listed.whole).grab_focus()

    def _send_comments(self) -> None:
        """All of them as one message of the person's (`plan_comments.message`), on the version drawn: the words the plan is
        sent back with, a message to the run at work, or put into the next task."""
        comments = self.comments
        if comments is None or not comments.all or self.drawn is None or not self._takes_comments():
            return
        text = plan_comments.message(comments.all, self.drawn[0], self._drawn_text, comments.writes())
        found = self._asked_now()
        if found is not None and found[2] != ANSWER:
            if found[2] == self.drawn[0]:
                comments.sent_back(found[1].fields.get('interruptId') or '', text)
                self._answer(REVISE, text)
        elif comments.where() == RUN:
            comments.send(text)
        elif comments.where() == NEXT:
            comments.put(text)
        self._draw_sending()

    # The steps.

    def draw_own(self) -> None:
        """The session's checklist, as the Plan panel has it: what the newest run wrote, else what the session had."""
        reader = self._run()
        own = run_words.plan_of(reader.root.children, cleared=True) if reader is not None else None
        plan = self._plan if own is None else own
        steps = run_words.plan_steps(plan)
        drawn = (steps, plan.get('explanation') if isinstance(plan, dict) else None)
        if drawn != self._steps:
            self._steps = drawn
            self.steps.draw(plan)
            self.steps.set_visible(bool(steps))
            self._draw_side()
        row = next((each for each in self.versions if each['version'] == self.newest()), None)
        makes = self.rows.makes_plans and self._project is not None and (bool(steps) or row is not None and bool(row['size']))
        if not makes:
            handed_on(self.make, self.scrolled)
        self.make.set_visible(makes)

    # The question.

    def _asked_now(self):
        """The plan's question that waits, with the version it asks about: (its run's reader, its item, the version, or `ANSWER`), or
        None."""
        reader = self._run()
        for item in open_questions(reader) if reader is not None and waits(reader) else ():
            if not plan_question(item.fields):
                continue
            version = asked(item.fields).get('version')
            if type(version) is int:
                return reader, item, version
            if replaced(item.fields) is not None:
                return reader, item, ANSWER
        return None

    def _draw_bar(self) -> None:
        super()._draw_bar()
        if self.closed:
            return
        found = self._asked_now()
        self.bar.set_visible(found is not None)
        if found is None:
            self._question = None
            return
        reader, item, version = found
        interrupt = item.fields.get('interruptId')
        if interrupt != self._question:
            self._question = interrupt
            self.words.set_text('')
            self.words_box.set_visible(False)
        said = self.rows.answers.labels(SimpleNamespace(task_id=reader.task_id, fields=item.fields), reader)
        offer, here = said.get('offer', True), self.drawn is not None and self.drawn[0] == version
        heading = _('Approve the plan, version {n}?').format(n=version) if version != ANSWER else _('Approve the plan?')
        _said(self.asks, heading)
        self.bar.update_property([Gtk.AccessibleProperty.LABEL], [heading])
        _said(self.other_words, about_words(version))
        self.other.set_visible(offer and not here)
        self.answers.set_visible(offer and here)
        if not (offer and here):
            self.words_box.set_visible(False)
        ready = bool(said.get('ready'))
        for widget in (self.stop, self.revise, self.approve, self.words, self.send):
            widget.set_sensitive(ready)
        choice = said.get('choice')
        choice = choice.get('optionId') if isinstance(choice, dict) else choice
        for button, option in ((self.stop, STOP), (self.revise, REVISE), (self.approve, APPROVE)):
            tl.mark(button, option == choice)
        _said(self.chosen, said.get('chosen') or '')
        _said(self.note, said.get('note') or '')

    def failures(self) -> List[str]:
        return [self.rows.answers.failure]

    def _show_asked(self) -> None:
        found = self._asked_now()
        if found is not None:
            self.show_version(found[2])

    def _ask_words(self) -> None:
        self.words_box.set_visible(True)
        self.words.grab_focus()

    def _answer(self, option: str, words: Optional[str] = None) -> None:
        """An answer, sent as the card sends its own; it names the version shown, which is the one asked about, and none where that is the answer. `words`:
        those the plan is sent back with, else the field's."""
        found = self._asked_now()
        if found is None or self.drawn is None or self.drawn[0] != found[2]:
            self._draw_bar()
            return
        reader, item, version = found
        payload: dict = {'optionId': option, **({'version': version} if version != ANSWER else {})}
        words = self.words.get_text().strip() if words is None else words
        if option == REVISE and words:
            payload['message'] = words
        for widget in (self.stop, self.revise, self.approve, self.words, self.send):
            widget.set_sensitive(False)  # at once: one press answers; drawn again as the answer moves
        self.rows.answers.over = self
        try:
            self.rows.timeline.emit('answer', reader.task_id, item.fields.get('interruptId') or '', payload)
        finally:
            self.rows.answers.over = None


__all__ = ['SessionPlanWindow', 'about_words']
