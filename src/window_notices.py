"""The window's notifications (step 4, WP-109), sent through its application while it is attached; the daemon sends
its own only when no window is (`notifications`).

Each run that moves (`notifications/tasks/list_changed`, heard by `WindowLink`) is read on a worker, and then:

- **A question** with an expiry (an approval, a limit, a role's model; not a pause), of a window's run or of a
  command's that waits for the window, is told unless it is in view: the window focused and the session's tab the one
  shown, or the Activity window focused on the session's page. Withdrawn when it is answered, expires or its run
  ends, and as the window closes, when the daemon tells of it in its turn if nobody else can answer it.
- **A run that ended**, of a window's, which worked `FINISHED_SECONDS` or more since its last stretch began, while
  the window is not focused: an agent's run (`notify.run_finished`), any other reply (`notify.reply_finished`). Not
  withdrawn.
- **A message an agent sends** (`tools.notify`, WP-372), heard as a notice of the engine's own (`Directory`'s `messages`),
  unless its session is in view; the engine is told which (`Directory.answer_notice`). Not withdrawn.

Every notice opens the session (`app.open-session`); nothing on it answers (C38).
"""
import logging
import time
from gettext import gettext as _
from typing import Optional

from gi.repository import Gio, GLib

from . import notifications as notes
from .engine import records as rec
from .settings_registry import NOTIFY_APPROVAL, NOTIFY_REPLY_FINISHED, NOTIFY_RUN_FINISHED

log = logging.getLogger(__name__)

# How long a run must have worked, from its last stretch's start, for its end to be told.
FINISHED_SECONDS = 10.0
KEYS = (NOTIFY_APPROVAL, NOTIFY_RUN_FINISHED, NOTIFY_REPLY_FINISHED)


def as_gio(notice: notes.Notice) -> Gio.Notification:
    made = Gio.Notification.new(notice.title)
    if notice.body:
        made.set_body(notice.body)
    target = GLib.Variant('s', notice.session_id)
    made.set_default_action_and_target('app.' + notes.ACTION, target)
    if notice.button:
        made.add_button_with_target(_('Open'), 'app.' + notes.ACTION, target)
    return made


def read_moved(engine, task_id: str) -> Optional[dict]:
    """What a notice needs of a run that moved, read off the main loop: its row, the question it waits on, the
    switches, and its session's title once it has ended."""
    row = engine.get_run({'taskId': task_id})
    if row is None:
        return None
    found = {'row': row, 'question': None, 'settings': {}, 'title': None}
    if row['state'] in rec.WAITING:
        found['question'] = notes.waiting_question(engine, task_id)
    if row['state'] in rec.WAITING or row['state'] in rec.TERMINAL:
        values = engine.get_settings({'keys': list(KEYS)})['values']
        found['settings'] = {key: values[key]['value'] for key in KEYS if key in values}
    if row['state'] in rec.TERMINAL:
        found['title'] = (engine.get_session({'contextId': row['session_id']}) or {}).get('title')
    return found


class WindowNotices:
    """See the module. Made by the window before its link; `noticed` for each run that moved, on the main loop."""

    def __init__(self, window) -> None:
        self.window = window
        self.closed = False
        self.reading = 0  # reads not yet handled, for tests to wait on
        self._questions: dict = {}  # task id -> (closing, notice id)
        self._working: dict = {}  # task id -> when its stretch was first seen working (monotonic)
        self._disconnect = window.context.directory.connect('messages', self.message)
        self._seen: dict = {}  # task id -> the last sequence handled, so that an older read never undoes a newer

    def application(self):
        app = self.window.get_application()
        return app if app is not None and app.get_is_registered() else None

    def noticed(self, item: dict):
        task_id = item.get('taskId')
        if self.closed or not task_id or self.application() is None or self.window._shutting_down:
            return
        at = time.monotonic()
        engine = self.window.context.engine
        self.reading += 1

        def read():
            try:
                found = read_moved(engine, task_id)
            except Exception:
                log.debug('A run that moved could not be read', exc_info=True)
                found = None
            GLib.idle_add(lambda: self._moved(task_id, at, found) and False)
        try:
            self.window.context.services.control.submit(read)
        except RuntimeError:
            self.reading -= 1  # the workers are shut down

    def _moved(self, task_id: str, at: float, found: Optional[dict]):
        self.reading -= 1
        if self.closed or found is None:
            return
        row = found['row']
        if row['last_sequence'] < self._seen.get(task_id, 0):
            return
        self._seen[task_id] = row['last_sequence']
        standing = self._questions.get(task_id)
        if standing is not None and (row['state'] not in rec.WAITING or row['last_sequence'] != standing[0]):
            del self._questions[task_id]
            self.withdraw(standing[1])
        settings = found['settings']
        if row['state'] in (rec.SUBMITTED, rec.WORKING):
            self._working.setdefault(task_id, at)
        elif row['state'] in rec.WAITING:
            self._working.pop(task_id, None)
            question = found['question']
            if (question is not None and task_id not in self._questions and notes.told_of(question)
                    and settings.get(NOTIFY_APPROVAL) is not False and not self.in_view(question.session_id)):
                notice = notes.question_notice(question)
                self._questions[task_id] = (question.closing, notice.id)
                self.show(notice)
        elif row['state'] in rec.TERMINAL:
            since = self._working.pop(task_id, None)
            if (since is None or at - since < FINISHED_SECONDS or not notes.window_run(row)
                    or settings.get(notes.finished_setting(row['kind'])) is not True or self.window.is_active()):
                return
            finished = notes.finished_notice(row, found['title'])
            if finished is not None:
                self.show(finished)

    def in_view(self, session_id: str) -> bool:
        """Whether a person sees the session now: the window focused, and its tab the one shown; or the Activity
        window focused on its page."""
        activity = getattr(self.window, 'activity', None)
        if activity is not None and activity.shows(session_id):
            return True
        if not self.window.is_active():
            return False
        section = self.window.visible_section()
        page = section.tab_view.get_selected_page() if section is not None else None
        return page is not None and getattr(page.get_child().strategy, 'chat_id', None) == session_id

    def message(self, item: dict):
        """An agent's message to the person (`names.MESSAGE`): sent, unless its session is in view, and the engine told
        what became of it, for the agent."""
        if self.window._shutting_down:
            outcome = 'none'
        elif self.in_view(item['contextId']):
            outcome = 'inView'
        else:
            notice = notes.Notice(item['noticeId'], item['title'], item['body'], item['contextId'], button=True)
            outcome = 'sent' if self.show(notice) else 'none'
        self.window.context.directory.answer_notice(item['noticeId'], outcome)

    def show(self, notice: notes.Notice) -> bool:
        """Hand a notice to the application; whether there was one on the bus to take it."""
        app = self.application()
        if app is not None and app.get_dbus_connection() is not None:
            app.send_notification(notice.id, as_gio(notice))
            return True
        return False

    def withdraw(self, notice_id: str):
        app = self.application()
        if app is not None and app.get_dbus_connection() is not None:
            app.withdraw_notification(notice_id)

    def close(self):
        """The window closes: its questions' notices go, which the daemon tells of in its turn."""
        self.closed = True
        self._disconnect()
        for _closing, notice_id in self._questions.values():
            self.withdraw(notice_id)
        self._questions.clear()
