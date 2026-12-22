"""Bringing skills into Tureen's library from the Skill Manager (step 13, WP-307): a zip or a folder is chosen, read here,
sent to the engine as an artifact, and what it holds is reviewed and installed; or an address on GitHub is given, which the
engine fetches from (WP-308).

**Read on a worker** (`read_zip`, `read_folder`), never on the main loop, and on a thread of the imports' own (`ImportLane`):
a disk that answers no more keeps none of the window's workers. A zip through `Gio.File`, one with no path too, its
size asked first and its bytes counted; a folder packed by `skills.packing`. The engine opens no path and nothing chosen is
run or opened by another program.

**From GitHub** (`GitHubImport`) the first page is a field (`AddressPage`), and what brings the preview is the engine's job
(`skills/fetch`), waited for on the same thread, its words shown as it goes. A failure is said under the field, whose address
stays to be mended and fetched again. The window reaches no name itself. A result of SkillsMP's (`skillsmp_page`) is brought in
the same way: its address is in the field and fetched at once, and that SkillsMP listed it goes with it (`via`). An update of a
skill of the library is one more such import (`skill_update.UpdateImport`), with no field; its review is `OfferPage` with what an
update has beside, first: from which commit to which, that the person changed the skill on this computer, the files that would
change, and the lines of `SKILL.md` that differ, each with its sign; and each finding that was not there before says so.

**One import** (`SkillImport`) holds it from the choice to its ending, on pages over the manager's list: `ReadingPage` while
it is on its way, and where it was refused; then the review, `ListPage`, or `OfferPage` alone where there is one skill and
nothing refused. From the list a row opens its skill's `OfferPage` over it: Install there installs that skill and goes back
to the list where others are left, and Cancel goes back.

**It ends once** (`end`): by Cancel, its first page popped, the dialog closed, all installed or the preview gone. The preview
is let go then (`skills/discard`), or by the worker, where that brings one after the end. While an install is on its way
nothing ends it but the window's own closing: the dialog stays.

**Installed** (`install`) is what is ticked, in one call, a replacement asked about first, by the switch the one in the library
has now (`replaces.on`), which the new one keeps. What was installed is said before anything else. What failed stays, with the
engine's words. What the check found is said in `skills.words`' sentences, and no page says a skill may be relied on. All of
an archive is another's text: no markup, every hidden character shown."""
import json
import threading
import time
from gettext import gettext as _, ngettext
from typing import Any, Callable, List, Optional

from gi.repository import Adw, Gio, GLib, Gtk, Pango

from ..directory import ENDED, gone as job_gone
from ..engine.artifacts import write_whole
from ..engine.errors import SkillNotFoundError, SkillRefusedError
from ..hidden_text import visible, visible_line
from ..skills import packing
from ..skills.github_address import ADDRESS_MOST
from ..skills.words import (fault_words, finding_words, hour_words, named, offered_marks, place_words, short_commit,
                            where_words)
from .json_view import lines_view
from .skill_view import BETWEEN, SkillView
from .tool_switches import boxed

ZIP, FOLDER = 'zip', 'folder'
# The most a zip may hold, which the engine holds it to as well.
ARCHIVE_MOST = packing.BYTES_MOST
PIECE = 1024 * 1024
# The skills a question names.
NAMED = 10
# How long a fetch's news is waited for before the job is read all the same, and how long the end of one cancelled.
NEWS_SECONDS = 1.0
LAST_SECONDS = 10.0
# What a line that was added, taken away or is the same begins with, so that no colour says it alone.
SIGNS = {'added': '+', 'removed': '-', 'same': ' '}


class NotTaken(Exception):
    """A file or a folder that is not sent, in words."""


class _Ended(Exception):
    """The import ended while a worker was at it: nothing is said of it."""


class ImportLane:
    """The one thread a window's imports are read, sent and unpacked on, one import at a time: `busy` until its work is done,
    whatever became of the import or of the dialog it was begun in. No `drafts.Lane`: the window's closing waits for those."""

    def __init__(self) -> None:
        self.busy = False
        self._told: List[Callable[[], Any]] = []

    def connect(self, told: Callable[[], Any]) -> Callable[[], None]:
        """Call `told()` on the main loop each time it is free again; returns what ends that."""
        self._told.append(told)
        return lambda: self._told.remove(told)

    def call(self, work: Callable[[], Any], done: Callable[[Any, Any], Any]) -> None:
        """Make `work()` on the thread, then `done(result, error)` on the main loop."""
        self.busy = True

        def ended(result: Any, error: Any) -> bool:
            self.busy = False
            done(result, error)
            for told in list(self._told):
                told()
            return False

        def run() -> None:
            result = error = None
            try:
                result = work()
            except Exception as exc:
                error = exc
            GLib.idle_add(ended, result, error)
        threading.Thread(target=run, name='TureenSkillImport', daemon=True).start()


def label(text: str = '', *classes: str, **more: Any) -> Gtk.Label:
    return Gtk.Label(label=text, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, css_classes=list(classes), **more)


def fact(title: str, *lines: str) -> Adw.ActionRow:
    """A row that says something of a name or a path, in lines, and does nothing."""
    row = Adw.ActionRow(title_lines=0, subtitle_lines=0, subtitle_selectable=True)
    row.set_use_markup(False)  # before the words: they are another's
    row.set_title(visible_line(title))
    row.set_subtitle('\n'.join(map(visible_line, lines)))
    return row


def said(error: Any) -> str:
    return visible(str(error)) or _('Error occurred.')


def check_words() -> str:
    """What the check is, said wherever what it found is."""
    return _('The check looks for a few known signs. It finds no fault with what it does not know, and it does not say a '
             'skill is safe.')


def _told_by(finding: dict) -> tuple:
    """What tells a finding from another of a skill's earlier files, in which it may have been at another line."""
    return finding['code'], finding['file'], json.dumps(finding['facts'], sort_keys=True)


def finding_rows(findings: List[dict], more: int = 0, before: Optional[List[dict]] = None) -> list:
    """A row for each thing the check found, the warnings first: its sentence, its level, and its file and line. With `before`,
    what it found of the skill as it was, each that is not among those is marked."""
    made = []
    known = None if before is None else set(map(_told_by, before))
    for finding in sorted(findings, key=lambda each: each['level'] != 'warning'):
        warns = finding['level'] == 'warning'
        row = fact(finding_words(finding), BETWEEN.join(filter(None, (
            _('Warning') if warns else _('Note'), _('New') if known is not None and _told_by(finding) not in known else '',
            where_words(finding)))))
        row.add_prefix(Gtk.Image(icon_name='dialog-warning-symbolic' if warns else 'dialog-information-symbolic',
                                 css_classes=['warning'] if warns else ['dim-label'],
                                 accessible_role=Gtk.AccessibleRole.PRESENTATION))
        made.append(row)
    if more:
        made.append(fact(_('and {0} more').format(more)))
    return made or [fact(_('The check found none of the signs it looks for.'))]


def lines_that_differ(updates: dict) -> list:
    """What an update changes of `SKILL.md` (`updates` of `skills/preview`), as the widgets that show it."""
    if updates['lines'] is None:
        return [label(_('The texts are too long to compare line by line. The whole of the new one is below.'))]
    if not updates['lines']:
        return [label(_('No line of it differs.'))]
    shown: List[tuple] = []
    for line in updates['lines']:
        if 'skipped' in line:
            shown.append(('hunk', ngettext('⋯ {0} line that is the same', '⋯ {0} lines that are the same',
                                           line['skipped']).format(line['skipped'])))
        shown.append((line['kind'], SIGNS[line['kind']] + line['text']))
    made: list = [lines_view([words for _kind, words in shown], _('SKILL.md, Line by Line'), lambda _line, at: shown[at][0],
                             kind='unified-diff')]
    if updates['more']:
        made.append(label(ngettext('{0} more line is not shown here.', '{0} more lines are not shown here.',
                                   updates['more']).format(updates['more']), 'dim-label'))
    return made


# Choosing and reading.

def _text(name: Optional[str]) -> str:
    """A file's name as JSON's text can carry it."""
    return (name or '').encode('utf-8', 'replace').decode('utf-8') or '/'


def choose_zip(manager: Any) -> None:
    """Ask for a zip and begin its import."""
    archives = Gtk.FileFilter(name=_('Skill archives'))
    for ending in ('zip', 'skill'):
        archives.add_suffix(ending)
    every = Gtk.FileFilter(name=_('All files'))
    every.add_pattern('*')
    filters = Gio.ListStore.new(Gtk.FileFilter)
    filters.append(archives)
    filters.append(every)
    dialog = Gtk.FileDialog(title=_('Choose a Skill Archive'), filters=filters)
    dialog.open(manager.window(), manager.requests.new_cancel(), _chosen(
        manager, dialog.open_finish, lambda file: manager.bring_in(
            _text(file.get_basename()), ZIP, lambda cancel: (read_zip(file, cancel), []))))


def choose_folder(manager: Any) -> None:
    """Ask for a folder and begin its import."""
    dialog = Gtk.FileDialog(title=_('Choose Folder'))
    dialog.select_folder(manager.window(), manager.requests.new_cancel(), _chosen(
        manager, dialog.select_folder_finish, lambda file: manager.bring_in(
            _text(file.get_basename()), FOLDER, lambda cancel: read_folder(file.get_path(), cancel))))


def _chosen(manager: Any, finish: Callable, begin: Callable[[Gio.File], Any]) -> Callable:
    """What is done as the desktop's dialog answers: `begin(file)`, or nothing where none was chosen."""
    manager.choosing = True
    manager.offer_adding()

    def answered(_dialog: Any, result: Any) -> None:
        manager.choosing = False
        file = None
        try:
            file = finish(result)
        except GLib.Error as exc:
            if not exc.matches(Gtk.dialog_error_quark(), Gtk.DialogError.DISMISSED) and \
                    not exc.matches(Gtk.dialog_error_quark(), Gtk.DialogError.CANCELLED):
                manager.toast(said(exc.message))
        if file is not None and not manager.requests.closed:
            begin(file)
        manager.offer_adding()
    return answered


def read_zip(file: Gio.File, cancel: Gio.Cancellable) -> bytes:
    """The bytes of a chosen zip; `NotTaken` for one too large, which is not read to its end, or that cannot be read."""
    try:
        info = file.query_info('standard::size,standard::type', Gio.FileQueryInfoFlags.NONE, cancel)
        if info.get_file_type() not in (Gio.FileType.REGULAR, Gio.FileType.UNKNOWN):  # a pipe could keep us for ever
            raise NotTaken(fault_words('not_zip', {}))
        size = info.get_size() if info.has_attribute('standard::size') else 0
        data = bytearray()
        if size <= ARCHIVE_MOST:
            stream = file.read(cancel)
            try:
                while len(data) <= ARCHIVE_MOST:
                    piece = stream.read_bytes(PIECE, cancel).get_data()
                    if not piece:
                        return bytes(data)
                    data += piece
            finally:
                stream.close(None)
    except GLib.Error as exc:
        raise NotTaken(exc.message) from None
    raise NotTaken(fault_words('archive_too_large', {}))


def read_folder(path: Optional[str], cancel: Gio.Cancellable) -> tuple:
    """(a chosen folder packed as a zip, what was left out of it); `NotTaken` for one that is not packed."""
    if path is None:
        raise NotTaken(_('This folder has no path on this computer, so it cannot be read.'))
    try:
        return packing.pack(path, cancel)
    except packing.NotPacked as exc:
        if exc.code == packing.STOPPED:
            raise _Ended() from None
        raise NotTaken(fault_words(exc.code, exc.facts)) from None


# The import.

class Offer:
    """A skill of a preview: its row of `skills/unpack`, and what the person said of it."""

    def __init__(self, row: dict) -> None:
        self.row = row
        self.ticked = not self.warns and row['replaces'] is None
        self.scripts = False
        self.failed = ''  # why the engine did not install it, in words

    @property
    def warns(self) -> bool:
        return bool(self.row['findings']['warnings'])

    def again(self, whole: dict) -> None:
        """What is to be known of it as `skills/preview` gives it now: the library may have changed."""
        self.row = {**self.row, **{key: whole[key] for key in ('on', 'replaces', 'hides', 'hasScripts')}}


def job_ended(engine: Any, job: str, told: threading.Event, over: Callable[[], bool], say: Callable[[str], Any]) -> dict:
    """On a worker: the record of a job of the engine's once it has ended, `say(words)` made on the main loop as it goes. `told`
    is set where jobs have news. Once `over()`, it is cancelled and its end waited for, and that no longer than
    `LAST_SECONDS`."""
    cancelled: Optional[float] = None
    while True:
        told.clear()
        record = engine.get_job({'id': job})
        if record is None:
            raise NotTaken(job_gone())
        if record['state'] in ENDED:
            return record
        if not over():
            GLib.idle_add(say, record.get('status', ''))
        elif cancelled is None:
            cancelled = time.monotonic()
            engine.cancel_job({'id': job})
        elif time.monotonic() - cancelled > LAST_SECONDS:
            raise _Ended()
        told.wait(NEWS_SECONDS)


class SkillImport:
    """See the module. `read(cancel)` gives the zip's bytes and what was left out of it, on a worker."""

    updating = False  # whether it is an update of a skill of the library

    def __init__(self, manager: Any, name: str, kind: str, read: Callable[[Gio.Cancellable], tuple]) -> None:
        self.manager, self.engine, self.directory = manager, manager.engine, manager.directory
        self.name, self.kind, self._read = name, kind, read
        self.cancel = manager.requests.new_cancel()
        self.over = self.installing = False
        self._guard = threading.Lock()
        self._held: Optional[str] = None  # the id of the preview, until it is let go
        self.offers: List[Offer] = []
        self.refused: List[dict] = []
        self.more = 0
        self.left: List[str] = []
        self.more_left = 0
        self.hour: Optional[dict] = None  # what is left of GitHub's hour (`skills.words.hour_words`)
        self.open: Optional[OfferPage] = None  # a skill's page over the list of them
        self.page: Any = self._first_page()

    def _first_page(self) -> '_Page':
        """The page it begins with; what was chosen is on its way at once."""
        self.manager.lane.call(self._bring, self._brought)
        return ReadingPage(self)

    def _made(self) -> tuple:
        """On a worker: the preview of what was chosen, and what was left out as it was packed."""
        data, left = self._read(self.cancel)
        if self.over:
            raise _Ended()
        artifact = write_whole(self.engine, data, 'application/zip')['artifactId']
        del data
        if self.over:
            raise _Ended()
        return self.engine.unpack_skills({'artifact': artifact, 'name': self.name, 'kind': self.kind}), left

    def _bring(self) -> tuple:
        """On a worker: as `_made`, the preview held for as long as this import is."""
        made, left = self._made()
        if made['skills']:  # else there is nothing the engine holds
            with self._guard:
                ended = self.over
                if not ended:
                    self._held = made['id']
            if ended:
                self.engine.discard_skills({'id': made['id']})
        return made, left

    def _brought(self, found: Optional[tuple], error: Any) -> None:
        if self.over:
            return
        if found is None:
            self._failed(error)
        else:
            made, left = found
            self.offers = [Offer(row) for row in made['skills']]
            self.refused, self.more = made['refused'], made['more']
            self.left, self.more_left = [*left, *made['left']], made['moreLeft']
            self.name, self.hour = made['name'], made.get('github')
            self.page = OfferPage(self, self.offers[0], True) if len(self.offers) == 1 and not self.refused \
                and not self.more else ListPage(self)
            self.manager.put_over(self.page)

    def _failed(self, error: Any) -> None:
        self.page.fail(said(error))

    @property
    def preview(self) -> str:
        """The preview's id; once it is let go, one no preview has."""
        return self._held or '-'

    # Its ending.

    def end(self) -> None:
        """Let the import go, once: its work stopped, its preview discarded."""
        with self._guard:
            if self.over:
                return
            self.over = True
            held, self._held = self._held, None
        self.cancel.cancel()
        for page in (self.page, self.open):
            if isinstance(page, OfferPage):
                page.close()
        if held is not None:
            self.directory.call(self.engine.discard_skills, lambda *_args: None, {'id': held})
        self.manager.import_over(self)

    def leave(self) -> None:
        """End it and go back to the page it was begun over."""
        self.end()
        self.manager.go_back()

    def left_page(self, page: Adw.NavigationPage) -> None:
        """A page was popped."""
        if page is self.page:
            self.end()
        elif page is self.open and self.open is not None:
            self.open.close()
            self.open = None
            self.page.draw()

    def gone(self, error: Any) -> bool:
        """Whether an error says the preview is held no longer; then that is said, and the review left."""
        if not isinstance(error, SkillNotFoundError) or 'id' not in (error.data or {}):
            return False
        self.manager.toast(self.out_of_date())
        self.leave()
        return True

    def out_of_date(self) -> str:
        return _('This review is out of date. Choose the file again.')

    # The review.

    def show(self, offer: Offer) -> None:
        """A skill's page over the list, one at a time."""
        if self.open is None and not self.over:
            self.open = OfferPage(self, offer, False)
            self.manager.navigation.push(self.open)

    def left_words(self) -> str:
        """What was passed over of the archive or the folder; '' for nothing."""
        if not self.left:
            return ''
        most = 10
        names = ', '.join(visible_line(name) for name in self.left[:most])
        more = len(self.left) - most + self.more_left
        # Translators: {0} is the names of files that were not taken from an archive, as .DS_Store.
        return _('Left out: {0}.').format(_('{0} and {1} more').format(names, more) if more > 0 else names)

    def notes(self) -> str:
        """What is said at the foot of the review."""
        return '\n'.join(filter(None, (self.left_words(), hour_words(self.hour))))

    def _pages(self) -> list:
        return [page for page in (self.page, self.open) if page is not None]

    def _wait(self, installing: bool) -> None:
        """An install begins, or has ended however it did: until then no page can be left and the dialog not closed."""
        self.installing = installing
        self.manager.set_can_close(not installing)
        for page in self._pages():
            page.set_can_pop(not installing)
            page.draw()

    def install(self, offers: List[Offer]) -> None:
        """Install these, asking first about any that would replace one of the library."""
        if self.over or self.installing or not offers:
            return
        asked = [{'name': offer.row['name'], 'scripts': offer.scripts, 'replace': offer.row['replaces'] is not None}
                 for offer in offers]
        replacing = [offer for offer in offers if offer.row['replaces'] is not None]
        if not replacing:
            self._send(asked)
            return
        if len(replacing) == 1:
            row = replacing[0].row
            stays = row['replaces']['on']  # as the one there is now, never as the preview's own `on`
            heading = _('Replace {0}?').format(visible_line(row['name']))
            body = [_('The one in your library is moved to the trash. It keeps its switch: it stays on.') if stays else
                    _('The one in your library is moved to the trash. It keeps its switch: it stays off.'),
                    _('Scripts are not allowed for the new one unless you ticked the box.')]
        else:
            count = len(replacing)
            heading = ngettext('Replace {0} skill?', 'Replace {0} skills?', count).format(count)
            body = [named((visible_line(offer.row['name']) for offer in replacing), NAMED),
                    _('Those in your library are moved to the trash. Each keeps its switch: one that is off stays off.'),
                    _('Scripts are not allowed for a new one unless you ticked its box.')]
        self.manager.ask(heading, '\n\n'.join(body), _('Replace'), lambda: self._send(asked))

    def _send(self, asked: List[dict]) -> None:
        with self._guard:
            held = self._held
        if self.over or self.installing or held is None:
            return
        engine = self.engine

        def work() -> tuple:
            made = engine.install_skills({'id': held, 'skills': asked})
            seen: dict = {}
            unread: Optional[Exception] = None
            # The library was given one of the name since: what it would replace is to be seen before it is asked again.
            for each in made['failed']:
                if made['held'] and each['reason'] == 'exists' and unread is None:
                    try:
                        seen[each['name']] = engine.preview_skill({'id': held, 'name': each['name']})
                    except Exception as exc:  # what was installed is said all the same
                        unread = exc
            return made, seen, unread

        def done(found: Optional[tuple], error: Any) -> None:
            self._wait(False)
            if self.over:
                return
            if found is not None:
                self._installed(*found)
            elif not self.gone(error):
                for page in self._pages():
                    page.say(said(error))
        self._wait(True)
        self.manager.call(work, done)

    def _installed(self, made: dict, seen: dict, unread: Optional[Exception]) -> None:
        """Say what an install did: those installed leave the review, those that failed stay with why. `unread`, why one of
        those could not be read again after it."""
        names = [each['skill']['name'] for each in made['installed']]
        failed = {each['name']: each['message'] for each in made['failed']}
        if not made['held']:
            with self._guard:
                self._held = None  # it went with its last skill
        self.offers = [offer for offer in self.offers if offer.row['name'] not in names]
        for offer in self.offers:
            name = offer.row['name']
            if name in failed:
                offer.failed = failed[name]
                if name in seen:
                    offer.again(seen[name])
        self.manager.installed(made['installed'])
        if not made['held'] or not self.offers or not failed and self.open is None:
            for words in failed.values():
                self.manager.toast(visible(words))
            self.leave()
        elif unread is not None and self.gone(unread):
            pass
        elif not failed:  # one was installed from its own page, and others wait
            self.page.draw()
            self.manager.navigation.pop_to_page(self.page)
        else:
            for page in self._pages():
                page.draw()
            page = self.open or self.page
            if isinstance(page, OfferPage):
                page.say(page.offer.failed)
                page.load()
            elif unread is not None:
                page.say(said(unread))


class GitHubImport(SkillImport):
    """An import from an address on GitHub, which its first page asks for; or `given`, one another site listed, with what is
    kept of that (`via` of `skills/fetch`)."""

    def __init__(self, manager: Any, given: str = '', via: Optional[dict] = None) -> None:
        self.address, self.given, self.via = '', given, via
        self._told = threading.Event()  # a job has news, or this import ended
        super().__init__(manager, 'GitHub', 'github', lambda _cancel: (b'', []))
        self._disconnect = self.directory.connect('jobs', lambda _params: self._told.set())

    def _first_page(self) -> '_Page':
        return AddressPage(self)

    def fetch(self, address: str) -> None:
        """Have the engine fetch what an address names; what comes of it is `_brought`."""
        if not self.over and not self.manager.lane.busy:
            self.address = address
            self.page.wait()
            self.manager.lane.call(self._bring, self._brought)

    def _made(self) -> tuple:
        """On a worker: the preview the job brings. A job whose import ended is cancelled and seen to its end, since one that
        was done by then has a preview to let go."""
        engine = self.engine
        record = job_ended(engine, engine.fetch_skills(self._asks())['jobId'], self._told, lambda: self.over, self._say)
        if record['state'] != 'completed':
            raise SkillRefusedError(record.get('error') or _('The fetch was cancelled.'), record.get('errorData'))
        if self.over:
            engine.discard_skills(record['result'])
            raise _Ended()
        return engine.preview_skill(record['result']), []

    def _asks(self) -> dict:
        """What `skills/fetch` is asked."""
        listed = self.via is not None and self.address == self.given  # not one mended by hand
        return {'address': self.address, **({'via': self.via} if listed else {})}

    def _say(self, words: str) -> bool:
        if not self.over and isinstance(self.page, (AddressPage, ReadingPage)):
            self.page.progress(words)
        return False

    def _failed(self, error: Any) -> None:
        data = getattr(error, 'data', None) or {}
        used_up = data.get('code') == 'github_hour'
        self.page.fail(said(error), '' if used_up else hour_words(data.get('github')))

    def end(self) -> None:
        super().end()
        self._disconnect()
        self._told.set()

    def out_of_date(self) -> str:
        return _('This review is out of date. Fetch the skill again.')


class _Page(Adw.NavigationPage):
    """A page of an import: a column that scrolls, over a foot of buttons."""

    def __init__(self, title: str) -> None:
        super().__init__(title=title)
        self.error = label('', 'error', visible=False)
        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=12, margin_bottom=12,
                               margin_start=12, margin_end=12)
        self.content.append(self.error)
        self.foot = Gtk.Box(spacing=12, halign=Gtk.Align.END, margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        whole = Adw.ToolbarView(bottom_bar_style=Adw.ToolbarStyle.RAISED)
        whole.add_top_bar(Adw.HeaderBar())
        whole.set_content(Gtk.ScrolledWindow(child=self.content, hscrollbar_policy=Gtk.PolicyType.NEVER))
        whole.add_bottom_bar(self.foot)
        self.set_child(whole)

    def say(self, words: str) -> None:
        self.error.set_text(words)
        self.error.set_visible(bool(words))

    def section(self, heading: str) -> Gtk.Box:
        """A part of the page under a heading, which `fill` fills."""
        made = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, visible=False)
        made.append(label(heading, 'heading'))
        self.content.append(made)
        return made

    @staticmethod
    def fill(section: Gtk.Box, *children: Gtk.Widget) -> None:
        """Put these under a section's heading in place of what is there; with none it is not shown."""
        heading = section.get_first_child()
        while heading is not None and (old := heading.get_next_sibling()) is not None:
            section.remove(old)
        for child in children:
            section.append(child)
        section.set_visible(bool(children))


def _list_of(name: str, rows: list) -> Gtk.ListBox:
    listed = boxed(name)
    for row in rows:
        listed.append(row)
    return listed


class ReadingPage(_Page):
    """While what was chosen is read, sent and unpacked, and where it was not taken."""

    def __init__(self, bringing: SkillImport, title: str = '', words: str = '') -> None:
        super().__init__(title or visible_line(bringing.name))
        self.spinner = Adw.Spinner(height_request=32, halign=Gtk.Align.CENTER, margin_top=24)
        self.words = label(words or _('Reading {0}…').format(visible_line(bringing.name)), justify=Gtk.Justification.CENTER,
                           halign=Gtk.Align.CENTER)
        self.content.append(self.spinner)
        self.content.append(self.words)
        self.cancel_button = Gtk.Button(label=_('Cancel'))
        self.cancel_button.connect('clicked', lambda *_args: bringing.leave())
        self.foot.append(self.cancel_button)

    def progress(self, words: str) -> None:
        if words:  # a job that has said nothing yet leaves what the page began with
            self.words.set_text(visible_line(words))

    def fail(self, words: str, hour: str = '') -> None:
        self.spinner.set_visible(False)
        self.words.set_visible(False)
        self.cancel_button.set_label(_('Close'))
        self.say('\n'.join(filter(None, (words, hour))))


class AddressPage(_Page):
    """The address of a repository or of a folder of one, and how its fetch goes."""

    def __init__(self, bringing: GitHubImport) -> None:
        super().__init__(_('From GitHub'))
        self.bringing = bringing
        self.field = Adw.EntryRow(title=_('Address'), max_length=ADDRESS_MOST, input_purpose=Gtk.InputPurpose.URL,
                                  text=bringing.given)
        self.field.connect('changed', lambda *_args: self._draw())
        self.field.connect('entry-activated', lambda *_args: self.fetch())
        self.content.prepend(label(_('A public repository’s address, or owner/repo. Tureen asks GitHub for it; nothing else is '
                                     'sent.'), 'dim-label'))
        self.content.prepend(_list_of(_('Address'), [self.field]))
        self.hour = label('', 'dim-label', visible=False)
        self.content.append(self.hour)
        self.waiting = Gtk.Box(spacing=12, visible=False)
        self.words = label('')
        self.waiting.append(Adw.Spinner())
        self.waiting.append(self.words)
        self.content.append(self.waiting)
        self.cancel_button = Gtk.Button(label=_('Cancel'))
        self.cancel_button.connect('clicked', lambda *_args: bringing.leave())
        self.fetch_button = Gtk.Button(label=_('Fetch'), css_classes=['suggested-action'])
        self.fetch_button.connect('clicked', lambda *_args: self.fetch())
        self.foot.append(self.cancel_button)
        self.foot.append(self.fetch_button)
        self.connect('shown', lambda *_args: self.field.grab_focus())
        self._draw()

    def _draw(self) -> None:
        waits = self.waiting.get_visible()
        self.field.set_editable(not waits)
        self.fetch_button.set_sensitive(not waits and bool(self.field.get_text().strip()))

    def _tell(self, error: str, hour: str, waits: bool) -> None:
        self.say(error)
        self.hour.set_text(hour)
        self.hour.set_visible(bool(hour))
        self.waiting.set_visible(waits)
        self._draw()

    def fetch(self) -> None:
        if self.fetch_button.get_sensitive():
            self.bringing.fetch(self.field.get_text().strip())

    def wait(self) -> None:
        self.words.set_text('')
        self._tell('', '', True)

    def progress(self, words: str) -> None:
        self.words.set_text(visible_line(words))

    def fail(self, words: str, hour: str = '') -> None:
        self._tell(words, hour, False)


class _Review(_Page):
    """A page of the review: Install and Cancel at its foot."""

    def __init__(self, bringing: SkillImport) -> None:
        super().__init__(_('Review'))
        self.bringing = bringing
        self.cancel_button = Gtk.Button(label=_('Cancel'))
        self.cancel_button.connect('clicked', lambda *_args: self.cancelled())
        self.install_button = Gtk.Button()
        self.install_button.connect('clicked', lambda *_args: self.install())
        self.foot.append(self.cancel_button)
        self.foot.append(self.install_button)

    def cancelled(self) -> None:
        self.bringing.leave()

    def install(self) -> None:
        raise NotImplementedError

    def draw_foot(self, words: str, offers: List[Offer], ready: bool = True, anyway: str = '') -> None:
        """The button for these: `words`, or `anyway`, Install Anyway unless given, where the check has a warning for one."""
        warns = any(offer.warns for offer in offers)
        self.install_button.set_label((anyway or _('Install Anyway')) if warns else words)
        for name, on in (('destructive-action', warns), ('suggested-action', not warns)):
            (self.install_button.add_css_class if on else self.install_button.remove_css_class)(name)
        self.install_button.set_sensitive(bool(offers) and ready and not self.bringing.installing)
        self.cancel_button.set_sensitive(not self.bringing.installing)


class OfferRow(Adw.PreferencesRow):
    """A skill in the review's list: its tick box, its name, its description on one line, and its marks, or why it was not
    installed."""

    def __init__(self, offer: Offer, ticked: Callable[[], Any]) -> None:
        super().__init__(activatable=True, use_markup=False)
        self.offer = offer
        name = visible_line(offer.row['name'])
        self.set_title(name)
        self.check = Gtk.CheckButton(valign=Gtk.Align.CENTER, active=offer.ticked)
        self.check.update_property([Gtk.AccessibleProperty.LABEL], [name])

        def toggled(check: Gtk.CheckButton) -> None:
            offer.ticked = check.get_active()
            ticked()
        self.check.connect('toggled', toggled)
        self.marks = label('', 'subtitle')
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER, hexpand=True, css_classes=['title'])
        for child in (label(name, 'title', ellipsize=Pango.EllipsizeMode.END, lines=1),
                      label(visible_line(offer.row['description']), 'subtitle', ellipsize=Pango.EllipsizeMode.END, lines=1),
                      self.marks):
            words.append(child)
        whole = Gtk.Box(spacing=12, css_classes=['header'])
        for child in (self.check, words, Gtk.Image(icon_name='go-next-symbolic')):
            whole.append(child)
        self.set_child(whole)
        self.draw()

    def draw(self) -> None:
        failed = self.offer.failed
        marked = visible(failed) if failed else visible_line(BETWEEN.join(offered_marks(self.offer.row, self.offer.scripts)))
        self.marks.set_text(marked)
        self.marks.set_visible(bool(marked))
        (self.marks.add_css_class if failed else self.marks.remove_css_class)('error')


class ListPage(_Review):
    """The skills an archive holds, and those of it that are not offered."""

    def __init__(self, bringing: SkillImport) -> None:
        super().__init__(bringing)
        self.found = boxed(_('Review'))
        self.found.connect('row-activated', lambda _list, row: bringing.show(row.offer))
        self.rows = [OfferRow(offer, self._draw_foot) for offer in bringing.offers]
        for row in self.rows:
            self.found.append(row)
        self.content.append(self.found)
        self.refused = self.section(_('Not Offered'))
        under: list = []
        if bringing.refused:
            under.append(_list_of(_('Not Offered'), [
                fact(each['folder'] or bringing.name, fault_words(each['reason']['code'], each['reason']['facts']))
                for each in bringing.refused]))
        if bringing.more:
            under.append(label(ngettext('{0} more skill was found than Tureen offers at once.',
                                        '{0} more skills were found than Tureen offers at once.', bringing.more).format(
                                            bringing.more), 'dim-label'))
        self.fill(self.refused, *under)
        left = bringing.notes()
        self.content.append(label(left, 'dim-label', visible=bool(left)))
        self.draw()

    def draw(self) -> None:
        for row in [row for row in self.rows if row.offer not in self.bringing.offers]:
            self.found.remove(row)
            self.rows.remove(row)
        for row in self.rows:
            row.draw()
        self.found.set_visible(bool(self.rows))
        self.found.set_sensitive(not self.bringing.installing)
        self._draw_foot()

    def ticked(self) -> List[Offer]:
        return [offer for offer in self.bringing.offers if offer.ticked]

    def _draw_foot(self) -> None:
        ticked = self.ticked()
        self.draw_foot(ngettext('Install {0} Skill', 'Install {0} Skills', len(ticked)).format(len(ticked)), ticked)
        self.install_button.set_visible(bool(self.rows))
        self.cancel_button.set_label(_('Cancel') if self.rows else _('Close'))

    def install(self) -> None:
        self.say('')
        self.bringing.install(self.ticked())


class OfferPage(_Review):
    """One skill of a preview, whole (`skills/preview`). `alone`, the review is this page; else it is over the list."""

    def __init__(self, bringing: SkillImport, offer: Offer, alone: bool) -> None:
        super().__init__(bringing)
        self.offer, self.alone = offer, alone
        self.closed = False
        self.whole: Optional[dict] = None
        self._reads = 0
        self.loading = label(_('Loading…'), 'dim-label')
        self.content.append(self.loading)
        self.try_again = Gtk.Button(label=_('Try Again'), halign=Gtk.Align.START, visible=False)
        self.try_again.connect('clicked', lambda *_args: self.load())
        self.content.append(self.try_again)
        if bringing.updating:  # what is to be known first of an update
            self.about = label('', 'heading', visible=False)
            self.content.append(self.about)
            self.changed_here = _list_of(_('Changed on this computer'), [self._changed_here()])
            self.changed_here.set_visible(False)
            self.content.append(self.changed_here)
            self.changes = self.section(_('What Would Change'))
            self.lines = self.section(_('SKILL.md, Line by Line'))
        self.findings = self.section(_('What the Check Found'))
        self.addresses = self.section(_('Addresses It Names'))
        if not bringing.updating:
            self.changes = self.section(_('What Would Change'))
        self.box = Gtk.CheckButton(valign=Gtk.Align.CENTER, active=offer.scripts)
        self.box.connect('toggled', self._box_toggled)
        self.scripts = Adw.ActionRow(title=_('Its Scripts May Run'), title_lines=0, subtitle_lines=0, activatable_widget=self.box,
                                     subtitle=_('A run that has loaded this skill may then run them. You can decide this '
                                                'later on the skill’s page.'))
        self.scripts.add_prefix(self.box)
        self.scripts_list = _list_of(self.scripts.get_title(), [self.scripts])
        self.scripts_list.set_visible(False)
        self.content.append(self.scripts_list)
        self.view = SkillView(bringing.engine, bringing.manager.call, {'name': offer.row['name']}, waiting=True)
        self.content.append(self.view)
        left = bringing.notes() if alone else ''
        self.content.append(label(left, 'dim-label', visible=bool(left)))
        self.draw()
        self.load()

    def close(self) -> None:
        self.closed = True
        self.view.close()

    def _box_toggled(self, box: Gtk.CheckButton) -> None:
        self.offer.scripts = box.get_active()

    def load(self) -> None:
        """Read the skill; the last asked wins."""
        self._reads += 1
        asked, bringing = self._reads, self.bringing
        engine, params = bringing.engine, {'id': bringing.preview, 'name': self.offer.row['name']}
        self.try_again.set_visible(False)
        self.loading.set_visible(self.whole is None)

        def read(whole: Optional[dict], error: Any) -> None:
            if self.closed or asked != self._reads:
                return
            self.loading.set_visible(False)
            if whole is None:
                if not bringing.gone(error):
                    self.say(said(error))
                    self.try_again.set_visible(True)
                return
            if self.whole is None:
                self.say('')
            self.whole = whole
            self.offer.again(whole)
            self._show(whole)
            self.draw()
        bringing.manager.call(lambda: engine.preview_skill(params), read)

    @staticmethod
    def _changed_here() -> Adw.ActionRow:
        row = fact(_('You changed this skill on this computer since it was installed. An update replaces your changes; the one '
                     'there is moved to the trash.'))
        row.add_prefix(Gtk.Image(icon_name='dialog-warning-symbolic', css_classes=['warning'],
                                 accessible_role=Gtk.AccessibleRole.PRESENTATION))
        return row

    def _show_update(self, whole: dict, updates: dict) -> None:
        # Translators: {0} is the name of a skill, {1} and {2} are commits.
        self.about.set_text(_('An update of {0}, from {1} to {2}').format(
            visible_line(whole['name']), short_commit(updates['from']), short_commit(whole['source']['commit'])))
        self.about.set_visible(True)
        self.changed_here.set_visible(bool(updates['changedHere']))
        self.fill(self.lines, *lines_that_differ(updates))
        if updates['scriptsAllowed']:
            self.scripts.set_subtitle(_('Its scripts were allowed. An update switches that off unless you tick the box.'))

    def _show(self, whole: dict) -> None:
        updates = whole.get('updates')
        if updates is not None:
            self._show_update(whole, updates)
        self.fill(self.findings, label(check_words(), 'dim-label'), _list_of(_('What the Check Found'), finding_rows(
            whole['findings'], whole['moreFindings'], None if updates is None else updates['findingsBefore'])))
        addresses = [fact(each['file'], each['address']) for each in whole['addresses']]
        self.fill(self.addresses, *([_list_of(_('Addresses It Names'), addresses)] if addresses else []))
        self.fill(self.changes, *self._changes(whole))
        self.scripts_list.set_visible(bool(whole['hasScripts']))
        self.view.hand(whole)

    @staticmethod
    def _changes(whole: dict) -> list:
        """What installing it would change: the library's skill of its name, and those elsewhere it would hide."""
        made: list = [label(_('It would hide the one in {0}.').format(visible_line(place_words(place))))
                      for place in whole['hides']]
        old = whole['replaces']
        if old is None:
            return made
        if 'updates' not in whole:  # an update's page says both itself
            made.append(label(_('It replaces the one in your library.')))
            if old['changedSinceInstall']:
                made.append(label(_('The one in your library was changed since it was installed.')))
        if not old['compared']:
            made.append(label(_('Not every file of the two could be compared.')))
        rows = [fact(title, *old[kind]) for title, kind in (
            (_('Files added'), 'added'), (_('Files removed'), 'removed'), (_('Files changed'), 'changed')) if old[kind]]
        if old['more']:
            rows.append(fact(_('and {0} more').format(old['more'])))
        if rows:
            made.append(_list_of(_('What Would Change'), rows))
        elif old['compared']:
            made.append(label(_('Its files are the same.')))
        return made

    def draw(self) -> None:
        self.scripts.set_sensitive(not self.bringing.installing)
        updating = self.bringing.updating
        self.draw_foot(_('Update') if updating else _('Install'), [self.offer], self.whole is not None,
                       _('Update Anyway') if updating else '')

    def cancelled(self) -> None:
        if self.alone:
            super().cancelled()
        else:
            self.bringing.manager.navigation.pop_to_page(self.bringing.page)

    def install(self) -> None:
        self.say('')
        self.bringing.install([self.offer])
