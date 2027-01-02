"""What keeps the text a person writes for a project plan's document, and has not saved, with the plan (step 25, WP-471a; `projectPlans/keepText`): while they type, over a restart too, and where the
connection is away as soon as it is there again.

**As a draft is kept** (`drafts.DraftController`, whose form it has for the main window, which waits for it as it quits and has it made again): by a lane of its own, one call after the other, off the
main thread, at most one that waits and always the whole text. Typing is gathered for `KEEP_MS`; as the editor closes, at once (`flush`).

**It writes over nothing unasked.** Each call names the revision of the text this one was written on. Where another window kept one since, nothing is kept and that one is held (`other`), until the person
says which of the two it is to be (`take_over`, `take_other`). An answer that was lost with its connection is no other window: what is there then is one of those that were sent from here.

**It lets go of nothing unasked.** An editor closes once this was answered (`keep_first`). What could not be kept by then, and what could not be given up (`give_up`), stays wanted: it is made again, or an
editor opened again goes on with it. Only what the person was asked about and gave up is forgotten. All of it is in memory alone, so one that cannot be kept (`other`, `too_long`) goes as Tureen quits.

**One for a plan,** kept by `project_windows.ProjectWindows` until all of it is kept, so that a window opened again goes on with what is not kept yet."""
import hashlib
import threading
from typing import Any, Callable, NamedTuple, Optional, Set

from gi.repository import GLib

from ..agent.plan import cleaned
from ..drafts import Lane
from ..engine.connection import CALL_SECONDS
from ..engine.errors import ProjectPlanNotFoundError, ProjectPlanRefusedError
from .project_dialogs import refusal

# For how long what is typed is gathered, in milliseconds.
KEEP_MS = 1000
# The most bytes of a text that is kept (`project_text_store.MOST_TEXT_BYTES`, written out, since a window loads no store; a test holds them together).
MOST_KEPT = 512 * 1024


class Text(NamedTuple):
    """A text, None for one that is to be given up, and the version it was begun from, None where the plan had none."""
    text: Optional[str]
    made_from: Optional[int]


def _mark(text: Optional[str]) -> bytes:
    """By which a text is known again as the one that is stored."""
    return hashlib.sha256(cleaned(text).encode()).digest() if text is not None else b''


class Keeping:
    """See the module. `failed(keeping, error)` is told, on the main loop, of a call that failed and is made again by `retry`; `told()` that what is said here may be another."""

    def __init__(self, engine: Any, plan_id: str, failed: Callable[['Keeping', Exception], Any]) -> None:
        self.engine, self.plan_id, self._tell_failed = engine, plan_id, failed
        self.lane = Lane('TureenPlanText')
        self.read: Optional[Callable[[], Text]] = None  # gives the text as it is now, while an editor is open
        self.told: Optional[Callable[[], Any]] = None
        self.error: Optional[Exception] = None
        self.other: Optional[dict] = None  # the text that another window kept since, as `projectPlans/text` gives it
        self.too_long = False  # it is over what is kept
        self._revision: Optional[int] = None  # of the text there is that this one was written on; the lane's alone
        self._kept: Optional[Text] = None  # that text, as far as it is known here
        self._unanswered: Set[bytes] = set()  # the `_mark` of each that was asked for since the last answer: any of them may be the one that is stored
        self._lock = threading.Lock()
        self._wanted: Optional[Text] = None  # what is to be kept and is not yet
        self._queued = False
        self._source = 0

    # What the main window asks of a draft.

    @property
    def idle(self) -> bool:
        return self.lane.idle

    @property
    def failing(self) -> bool:
        return self.error is not None

    @property
    def dirty(self) -> bool:
        """Whether something is not kept yet."""
        return bool(self._source) or self._wanted is not None

    def retry(self) -> None:
        if self.error is not None:
            self._submit()

    @property
    def rests(self) -> bool:
        """Whether nothing is to be kept any more."""
        return self.idle and not self.dirty

    @property
    def settled(self) -> bool:
        """Whether so, and no editor is open."""
        return self.read is None and self.rests and not self.failing

    # While it is written.

    def begin(self, then: Callable[[Optional[dict], Optional[Exception]], Any]) -> None:
        """`then(text, error)` on the main loop with the text there is, as `projectPlans/text` gives it, None for none: what was not kept yet before what is stored."""
        def job() -> None:
            found = error = None
            waiting = self._wanted
            try:
                if waiting is not None and waiting.text is not None:
                    found = {'text': waiting.text, 'from': waiting.made_from}
                else:
                    found = self.engine.project_plan_text({'id': self.plan_id})
                    self._revision, self.other, self.too_long = found['revision'] if found is not None else None, None, False
                    self._kept = Text(found['text'], found['from']) if found is not None else None
                    with self._lock:
                        self._wanted = self.error = None  # a text that was to be given up and is there still is gone on with
            except Exception as exc:
                error = exc
            GLib.idle_add(lambda: then(found, error) and False)
        self.lane.submit(job)

    def typed(self) -> None:
        """The text is another: kept within `KEEP_MS`, however long the person goes on."""
        if not self._source:
            self._source = GLib.timeout_add(KEEP_MS, self._due)

    def _due(self) -> bool:
        self._source = 0
        if self.read is not None:
            self._keep(self.read())
        return GLib.SOURCE_REMOVE

    def flush(self) -> None:
        """What was typed is kept now."""
        if self._source:
            GLib.source_remove(self._source)
            self._due()

    def _keep(self, text: Text) -> None:
        with self._lock:
            self._wanted = text
        self._submit()

    def _submit(self) -> None:
        with self._lock:
            if self._queued:
                return
            self._queued = True
        self.lane.submit(self._make)

    def _make(self) -> None:
        """Keep what is wanted. An error stays only with what is still wanted, for `retry`, and is told."""
        with self._lock:
            self._queued, wanted = False, self._wanted
        if wanted is not None and self.other is None:
            try:
                self._try(wanted)
            except Exception as exc:
                self.error = exc
                GLib.idle_add(lambda exc=exc: self._tell_failed(self, exc) and False)
                return
        self.error = None
        self._tell()

    def _try(self, wanted: Text) -> None:
        """Have it kept, unless it is already, or cannot be, which `too_long` and `other` say then. Raises what may be made again."""
        self.too_long = wanted.text is not None and len(cleaned(wanted.text).encode()) > MOST_KEPT
        if self.too_long:  # not sent at all
            return
        if self._unanswered or wanted != (self._kept or Text(None, wanted.made_from)):  # else no other window is to be disturbed
            try:
                self._revision = self._sent(wanted)
            except ProjectPlanNotFoundError:
                pass  # it went with its plan
            except ProjectPlanRefusedError as exc:
                why = refusal(exc)
                if why.get('reason') not in ('textChanged', 'long'):
                    raise
                self.other, self.too_long = why.get('text') if why['reason'] == 'textChanged' else None, why['reason'] == 'long'
                return
            else:
                self._kept = wanted if wanted.text is not None else None
        self._done(wanted)

    def _done(self, wanted: Text) -> None:
        with self._lock:
            if self._wanted is wanted:
                self._wanted = None

    def _sent(self, wanted: Text) -> Optional[int]:
        """The revision of the text once it is kept, None once it is given up. What is stored is no other window's where it was sent from here and not answered."""
        params = {'id': self.plan_id, 'text': wanted.text, 'from': wanted.made_from, 'revision': self._revision}
        try:
            try:
                made = self.engine.keep_plan_text(params)
            except ProjectPlanRefusedError as exc:
                found = refusal(exc).get('text')
                if not isinstance(found, dict) or _mark(found['text']) not in self._unanswered:
                    raise
                made = self.engine.keep_plan_text({**params, 'revision': found['revision']})
        except (ProjectPlanRefusedError, ProjectPlanNotFoundError):
            self._unanswered.clear()
            raise
        except Exception:
            self._unanswered.add(_mark(wanted.text))
            raise
        self._unanswered.clear()
        return made['revision']

    def _tell(self) -> None:
        GLib.idle_add(lambda: self.told() and False if self.told is not None else False)

    # Where another window wrote on it.

    def take_over(self) -> None:
        """This text is to be it, in place of the other, which the person has read of."""
        other, self.other = self.other, None
        if other is not None and self.read is not None:
            self._revision, self._kept = other['revision'], Text(other['text'], other['from'])
            self._keep(self.read())

    def take_other(self) -> Optional[dict]:
        """The other is to be it: the text, which the editor goes on with."""
        other, self.other = self.other, None
        if other is not None:
            self._revision, self._kept = other['revision'], Text(other['text'], other['from'])
            with self._lock:
                self._wanted = None
        return other

    # The end of it.

    def save(self, text: str, made_from: Optional[int], then: Callable[[Optional[dict], Optional[Exception]], Any]) -> None:
        """Write the text as the plan's next version, made from that one, after what is being kept: `then(answer, error)` on the main loop. What was kept of it goes with that (`projectPlans/write`)."""
        def job() -> None:
            answer = error = None
            kept = {'keptText': self._revision} if self._revision is not None else {}
            try:
                answer = self.engine.write_plan_version({'id': self.plan_id, 'text': text, 'from': made_from, **kept})
            except Exception as exc:
                error = exc
            else:
                self.forget()
            GLib.idle_add(lambda: then(answer, error) and False)
        self.flush()
        self.retry()
        self.lane.submit(job)

    def keep_first(self, then: Callable[[], Any]) -> None:
        """What was typed is kept before anything else is done: `then()` on the main loop once that was answered, which `other` and `too_long` say where it cannot be, or after `CALL_SECONDS` at the latest."""
        waits = [then]

        def answered() -> bool:
            if waits:
                GLib.source_remove(late)
                waits.pop()()
            return GLib.SOURCE_REMOVE

        def passed() -> bool:
            waits.pop()()
            return GLib.SOURCE_REMOVE
        late = GLib.timeout_add(int(CALL_SECONDS * 1000), passed)
        self.flush()
        self.retry()
        self.lane.submit(lambda: GLib.idle_add(answered))

    def give_up(self, then: Callable[[Optional[Exception]], Any]) -> None:
        """Nothing of it is kept any more: `then(error)` on the main loop, None where it is gone. One that another window kept since stays, which the error says. After any other error the text is wanted as
        before, the editor's as it is now."""
        self._stop()
        if self.read is not None:
            with self._lock:
                self._wanted = self.read()

        def job() -> None:
            error = None
            try:
                self._sent(Text(None, None))
            except ProjectPlanNotFoundError:
                pass
            except Exception as exc:
                error = exc
            if error is None or refusal(error).get('reason') == 'textChanged':
                self.forget()
            elif self._wanted is not None:
                self._submit()
            GLib.idle_add(lambda: then(error) and False)
        self.lane.submit(job)

    def forget(self) -> None:
        """Nothing is to be kept of what was written here."""
        with self._lock:
            self._wanted = None
        self._revision = self._kept = self.other = self.error = None
        self._unanswered.clear()
        self.too_long = False

    def _stop(self) -> None:
        if self._source:
            GLib.source_remove(self._source)
            self._source = 0

    def close(self, given_up: bool = False) -> None:
        """The editor is closed: what was typed is kept, and what cannot be stays wanted, but for a text the person gave up."""
        if given_up:
            self._stop()
        else:
            self.flush()
        self.read = self.told = None

        def job() -> None:
            wanted = self._wanted
            if given_up or self.other is not None and wanted is not None and wanted.text is None:  # of the last nothing was written here
                self.forget()
        self.lane.submit(job)


__all__ = ['KEEP_MS', 'Keeping', 'MOST_KEPT', 'Text']
