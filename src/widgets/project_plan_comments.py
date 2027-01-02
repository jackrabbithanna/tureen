"""The person's comments on a project's plan (step 25, WP-471b): kept with the plan in the daemon until an agent has read them or they are removed (`projectPlans/changeComments`), and sent to one agent at work on it
(`projectPlans/sendComments`; `ProjectPlanComments`); and what stands round the button that sends them (`Recipients`): the choice of the session where several take a message, to whom they went, and what went wrong.

**They are the daemon's,** and so is what became of those that were sent (`sentTo`): on their way to a run, gone once it has read them, or there as before where it ended without. Each change, a sending too, is made
on a worker, one after the other, and the comments are drawn from its answer: nothing typed is let go, and nothing is taken out of the list, before that. A read of the plan that comes meanwhile says nothing of them.

**An answer that was lost** with its connection, or that came too late, is no refusal: what was asked for may have been done. Of a comment that was added or changed the form keeps the words, and once the
plan is read with them in it, it closes; saved again before that, they are looked for first. Of comments that were sent, the next read of the plan says whether they are on their way; until then the button is off.

**Who is sent them** is the person's word: with one agent at work that takes a message it is that one; of several none is chosen for them. One they chose stays chosen while its run takes messages, and no other is put
in its place, also where one alone is left: they choose again. A press of the button that began while it was for another does not count.

**One for a plan,** kept by `project_windows.ProjectWindows` beyond its window until all that was asked for is answered."""
from gettext import gettext as _
import logging
from typing import Any, Callable, List, NamedTuple, Optional, Set

from gi.repository import Gtk

from ..agent.plan import cleaned
from ..engine.client import CallTimedOut
from ..engine.connection import ConnectionClosed
from ..engine.errors import ClientNotPermittedError, EngineError, ProjectPlanRefusedError
from ..hidden_text import visible_line
from ..plan_comments import cut
from ..task_states import work_words
from .other_sessions import SessionNames, shown_title
from .plan_comment_list import Beside, Comments, handed_on
from .versions import Choice
from .writing_in_place import NamedLine, Place, Presses, said, words_label

log = logging.getLogger(__name__)


def whole(each: dict) -> dict:
    """What a comment says, as the daemon keeps it: `each` as the window makes one (`plan_comments.comment`) or as the plan has it. A heading is cut as what is quoted is."""
    return {**{name: cleaned(each[name]).strip() for name in ('quote', 'text')}, 'heading': cut(cleaned(each['heading']).strip()), 'version': each['version'],
            **{name: each.get(name, False) for name in ('diagram', 'named')}}


def silent(error: Exception) -> bool:
    """Whether what failed so was not answered."""
    return not isinstance(error, EngineError) or isinstance(error, (ConnectionClosed, CallTimedOut))


def unanswered(error: Exception) -> bool:
    """Whether what failed so may have been done all the same: it was not answered, or the daemon's answer is a fault and no refusal."""
    return silent(error) or type(error) is EngineError


def why_not_sent(error: Exception) -> str:
    if silent(error):
        return _('There was no answer as they were sent, so it is not known yet whether they arrived.')
    if isinstance(error, ClientNotPermittedError):  # a run that uses a ChatGPT plan, whose own refusal is of the sign-in
        return _('This agent takes messages only from where it was started, so the comments were not sent.')
    words = visible_line(str(error))
    return words if unanswered(error) or isinstance(error, ProjectPlanRefusedError) else _('The comments could not be sent: {0}').format(words)


class Lost(NamedTuple):
    """A sending of which it is not known whether it was done: the `worker` they were to go to, as the plan had it, the `ids` of them, and whether there was no answer at all (`silent`)."""
    worker: dict
    ids: Set[int]
    silent: bool


class Asked:
    """What one form asks to be kept: the comment it was opened on (`was`), None for a new one; and of the last asking that was not answered what it `said`, and the form's `taken`."""

    def __init__(self, was: Optional[dict]) -> None:
        self.was = was
        self.said: Optional[dict] = None
        self.taken: Callable[[str], None] = lambda _refused: None


class ProjectPlanComments(Comments):
    """See the module. `call(work, then)` makes a call of the engine on a worker, `then(result, error)` on the main loop. The window's are `changed`, told when the comments do, `moved`, told when what is said of their
    sending does, and `over`, told once the last change is answered or a sending failed: the plan is to be read again."""

    def __init__(self, engine: Any, plan_id: str, call: Callable[[Callable[[], Any], Callable[[Any, Any], Any]], None]) -> None:
        super().__init__()
        self.engine, self.plan_id, self._call = engine, plan_id, call
        self.moved: Optional[Callable[[], None]] = None
        self.over: Optional[Callable[[], None]] = None
        self.trouble = ''  # what is said at the button
        self.to: Optional[dict] = None  # the worker they are being sent to, while they are (`sending`)
        self.went: Optional[dict] = None  # the session and the run that read those sent last, until one is written again
        self._jobs: List[tuple] = []  # the changes asked for that wait for the one under way
        self._changing = self._passed = False  # whether there is one, and whether a read of the plan was passed over since
        self._asked: Optional[Asked] = None  # a form's whose answer was lost
        self._lost: Optional[Lost] = None
        self._removing: Set[int] = set()  # those the person is removing, and those of them for which that failed
        self._unremoved: Set[int] = set()

    @property
    def busy(self) -> bool:
        """Whether they are being changed or sent."""
        return self._changing or bool(self._jobs)

    @property
    def settled(self) -> bool:
        """Whether nothing is asked for, or left to learn: they may be sent then."""
        return not (self.busy or self._lost)

    def unsent(self) -> List[dict]:
        """Those that are to be sent: none on its way, and none that the person is removing."""
        return [each for each in self.all if not self.on_its_way(each) and each['id'] not in self._removing]

    def on_its_way(self, each: dict) -> str:
        sent = each['sentTo']
        if sent is None or not sent['onItsWay']:
            return ''
        # Translators: under a comment on a plan that was sent to an agent at work and that it has not read yet; {session} is the title of its session.
        return _('On its way to “{session}”, which reads it with its next request.').format(session=shown_title(sent['title']))

    def unread(self) -> str:
        """Of those that were sent in vain, which agents ended before they read them."""
        ended = {each['sentTo']['taskId']: each['sentTo']['title'] for each in self.unsent() if each['sentTo'] is not None}
        # Translators: over the person's comments on a plan, which were sent to an agent and are there again; {session} is the title of its session. And where that session was deleted.
        return '\n'.join(_('“{session}” ended before it read them.').format(session=shown_title(title)) if title is not None else _('The agent they were sent to ended before it read them.')
                         for title in ended.values())

    def _say(self, trouble: str) -> None:
        self.trouble = trouble
        if self.moved is not None:
            self.moved()

    def _calm(self) -> None:
        """The person goes on: what went wrong before is not said any more, but for what is so still."""
        if self._lost is None:
            self._say('')

    def _over(self) -> None:
        if self.over is not None:
            self.over()

    # Changing them.

    def _change(self, work: Callable[[], List[dict]], done: Callable[[Optional[Exception]], None]) -> None:
        """`work()` after the changes asked for before, which gives the comments there are then; `done(error)` once they are drawn."""
        self._jobs.append((work, done))
        self._next()

    def _next(self) -> None:
        if self._changing or not self._jobs:
            return
        self._changing = True
        work, done = self._jobs.pop(0)

        def answered(found: Any, error: Any) -> None:
            if error is None:
                self._have(found)
            self._changing = False
            done(error)
            self._next()
            if not self.busy and (error is None or self._passed):
                self._passed = False
                self._over()
        self._call(work, answered)

    def _put(self, **changes: Any) -> List[dict]:
        return self.engine.change_plan_comments({'id': self.plan_id, **changes})['comments']

    def _have(self, comments: List[dict]) -> None:
        """These are the comments now: each that is as it was is the one it was."""
        known = {each['id']: each for each in self.all}
        found = [known[each['id']] if known.get(each['id']) == each else each for each in comments]
        for number in known.keys() - {each['id'] for each in found}:
            if self.on_its_way(known[number]):
                self.went = known[number]['sentTo']  # nobody can change or remove it: it was read
        if [id(each) for each in found] != [id(each) for each in self.all]:
            self.all = found
            self._tell()

    def written(self, each: dict, was: Optional[dict] = None) -> Callable[[str, Callable[[str], None]], None]:
        asked = Asked(was)

        def save(text: str, taken: Callable[[str], None]) -> None:
            new = whole({**each, 'text': text})

            def work() -> List[dict]:
                there = asked.was
                if asked.said is not None:  # the answer to the last asking was lost
                    there = self._there(asked.said, self.engine.get_project_plan({'id': self.plan_id})['comments']) or there
                return self._put(**({'add': [new]} if there is None else {'change': [{**new, 'id': there['id']}]}))

            def done(error: Any) -> None:
                if error is None:
                    asked.said = None
                    self._asked = None if self._asked is asked else self._asked
                    self.went = None
                    self._calm()
                    if self.moved is not None:
                        self.moved()
                    taken('')
                    return
                log.info('A comment on plan %s was not kept: %s', self.plan_id, error)
                if unanswered(error):
                    asked.said, asked.taken, self._asked = new, taken, asked
                    taken(_('There was no answer, so what you wrote may not be kept yet. Try again: it is kept only once.') if silent(error) else visible_line(str(error)))
                else:
                    taken(visible_line(str(error)))
                self._over()
            self._change(work, done)
        return save

    @staticmethod
    def _there(said: dict, comments: List[dict]) -> Optional[dict]:
        return next((each for each in comments if whole(each) == said), None)

    def remove(self, *these: dict) -> None:
        ids = {each['id'] for each in these}

        def done(error: Any) -> None:
            self._removing -= ids
            if error is None:
                return
            log.info('Comments on plan %s were not removed: %s', self.plan_id, error)
            self._unremoved = ids
            self._say(_('The comment was not removed: {0}').format(visible_line(str(error))))
            self._over()
        self._unremoved = set()
        self._removing |= ids
        self._calm()
        self._change(lambda: self._put(remove=sorted(ids)), done)

    def take(self, comments: List[dict]) -> None:
        """The comments as the plan was read with them now: what was not known is, and what is still to be done is done. Nothing while they are being changed, which may be since that read."""
        if self.busy:
            self._passed = True
            return
        self._have(comments)
        ids = {each['id'] for each in comments}
        asked = self._asked
        if asked is not None and asked.said is not None:
            there = self._there(asked.said, comments)
            if there is not None:
                asked.was, asked.said, self._asked = there, None, None
                asked.taken('')
        if self._unremoved and not self._unremoved & ids:
            self._unremoved = set()
            self._calm()
        if self._lost is not None:
            lost, self._lost = self._lost, None
            left = [each for each in self.all if each['id'] in lost.ids]
            went = not left or any(each['sentTo'] is not None and each['sentTo']['taskId'] == lost.worker['taskId'] for each in left)
            if not left:
                self.went = lost.worker  # it has read them
            self._say('' if went or lost.silent else self.trouble)

    # Sending them.

    def send(self, worker: dict, text: str) -> None:
        """Send Comments: those of `unsent`, which `text` is the message of, to the run of this worker."""
        ids = {each['id'] for each in self.unsent()}
        if not self.settled or not ids:
            return

        def done(error: Any) -> None:
            self.sending, self.to = False, None
            if error is None:
                if not ids & {each['id'] for each in self.all}:
                    self.went = worker  # it has read them by now
                self._say('')
                return
            log.warning('The comments on plan %s were not sent, or that is not known: %s', self.plan_id, error)
            if unanswered(error):
                self._lost = Lost(worker, ids, silent(error))
            self._say(why_not_sent(error))
            self._over()
        self.sending, self.to, self.went = True, worker, None
        self._change(lambda: self.engine.send_plan_comments({'id': self.plan_id, 'comments': sorted(ids), 'taskId': worker['taskId'], 'text': text})['comments'], done)
        self._calm()


class Recipients:
    """See the module. What stands round the button (`beside`), and who they go to (`to`). `chosen()` is told of a choice, and `rest()` is what the keyboard's focus goes to where a widget that has it goes."""

    def __init__(self, names: SessionNames, chosen: Callable[[], None], rest: Callable[[], Gtk.Widget]) -> None:
        self._names, self._chosen, self._rest = names, chosen, rest
        self._run: Optional[str] = None  # the run the person chose
        self._gone = False  # it takes messages no more, and nobody is chosen in its place
        self.to: Optional[dict] = None
        # Translators: a list of the sessions whose agents work on a plan: the person chooses which is sent their comments.
        self.choice = Choice(_('Send To'), self._choose)
        self.choice.set_margin_start(6)
        self.choice.set_margin_end(6)
        self.choice.set_visible(False)
        self.sent = Place()
        self.trouble = words_label('error', accessible_role=Gtk.AccessibleRole.STATUS, margin_start=6)  # read out as it comes
        self.sent.set_margin_start(6)
        self.presses = Presses()
        self.beside = Beside((self.choice,), (self.trouble, self.sent), self.presses.watch)

    def _choose(self, run: Optional[str]) -> None:
        self._run, self._gone = run, self._gone and run is None
        self._chosen()

    def draw(self, plan: dict, comments: ProjectPlanComments) -> tuple:
        """(whether the button is there, whether it may be pressed, what is said under it), as the plan says who is at work."""
        at_work = [worker for worker in plan['workers'] if worker['taskId'] is not None]
        takes = [worker for worker in at_work if worker['takesMessage']]
        if self._run is not None and self._run not in {worker['taskId'] for worker in takes}:
            self._run, self._gone = None, True
        self._gone = self._gone and bool(at_work)
        several = bool(takes) and (len(takes) > 1 or self._gone)
        before, self.to = self.to, next((worker for worker in takes if worker['taskId'] == self._run), None) if several else takes[0] if takes else None
        if (before or {}).get('taskId') != (self.to or {}).get('taskId'):
            self.presses.answered()  # a press that is under way was for another
        there = bool(comments.unsent())
        offered = several and there
        if offered:
            # Translators: the first line of a list of sessions, while none of them is chosen.
            self.choice.offer([(None, _('Choose a Session')), *((worker['taskId'], self._words(worker)) for worker in takes)], self._run)
        elif self.choice.get_visible():
            handed_on(self.choice, self._rest())
        self.choice.set_visible(offered)
        said(self.trouble, comments.trouble or ('' if comments.sending else comments.unread()))
        of, going = comments.to or comments.went, comments.to is not None
        self.sent.show(of and (going, of['contextId'], of['taskId'], of['title']), lambda: self._line(of or {}, going), self._rest())
        if not there:
            return False, False, ''
        if self.to is not None:
            # Translators: under the button that sends comments on a plan: to which session, and what its agent does, as in "To “Pages”: reviews task 5".
            return True, comments.settled, _('To “{session}”: {work}').format(session=shown_title(self.to['title']), work=work_words(self.to))
        if takes:
            return True, False, _('The agent you chose takes no message now. Choose again.') if self._gone else ''
        if not at_work:
            return False, False, _('No agent is at work on this plan. They are kept with it.')
        if all(worker['state'] == 'working' for worker in at_work):
            return True, False, _('The agents at work on this plan take no message now.')
        return True, False, _('They can be sent once the run goes on.')

    @staticmethod
    def _words(worker: dict) -> str:
        return _('“{session}”: {work}').format(session=shown_title(worker['title']), work=work_words(worker))

    def _line(self, worker: dict, going: bool) -> NamedLine:
        known = shown_title(worker['title'])
        # Translators: while the person's comments on a plan are being sent to an agent: {session} is the title of its session.
        words = (_('Sending to “{session}”…') if going
                 # Translators: after an agent has read the person's comments on a plan: {session} is the title of its session.
                 else _('Sent to “{session}”.'))
        return NamedLine(lambda title: words.format(session=known if title is None else title), self._names, worker['contextId'], accessible_role=Gtk.AccessibleRole.STATUS)


__all__ = ['ProjectPlanComments', 'Recipients', 'unanswered', 'whole']
