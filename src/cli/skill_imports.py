"""`tureen skills add`, `update`, `remove`, `check` and `search` (step 13, WP-311): what the Skill Manager does with Tureen's library
of skills, from a terminal, through the engine's same calls. `cli.skills` has their arguments.

**No install without its review.** `add` reads a zip or packs a folder itself and has the engine unpack it (`skills/unpack`),
or has it fetch from GitHub (`skills/fetch`, a job whose words are shown as it goes); `update` fetches a skill again from where it came
from. What the preview says of each skill is then printed, on standard error always, so that `--json` has standard output to
itself: what the check found, what would be replaced or hidden, and `SKILL.md`; an update's own parts come before those. Then it is
asked once, on the terminal (`approver.terminal`), Enter alone being no. With no terminal there is nobody to ask, and `--yes` says
to go on: it never takes a skill the check warns of, nor, without `--replace`, one that would replace a skill the person has not said
is to go, which for an update is one that was changed on this computer.

**No command lets a skill's scripts run:** what was installed is said with that they may not.

**Every ending lets the preview go** (`Held`): a no, a refusal, a failure, a signal. One whose call was cut off by a signal goes
with the command's connection. A signal while a skill is being installed or removed is kept until what became of it has been said
(`collections._kept`), and otherwise cancels the job at work.

**Another's text** (a name, a description, a finding, an address, `SKILL.md`) is printed with every hidden character shown by its
code point (`hidden_text`), a pipe or not, and on a terminal broken to its width by the program: a line of `SKILL.md` stands
after `MARGIN` in each row it takes, so that none of it can look like a line of the command's own."""
import contextlib
import os
import shlex
import time
from gettext import gettext as _, ngettext
from types import SimpleNamespace
from typing import Any, Callable, Optional

from ..hidden_text import visible, visible_line
from . import files, statuses
from .collections import CANCEL_SECONDS, COMPLETED, UNKNOWN, Jobs, Progress, _kept, _looked, words_of
from .output import INDENT, NARROWEST, PROGRAM, clean
from .skills import BETWEEN, shown

ZIP, FOLDER, GITHUB = FROM = ('zip', 'folder', 'github')
LIBRARY = 'library'
SORTS = ('stars', 'recent')
PAGES_MOST = 1000
# What stands before each row of `SKILL.md`, and what a line of a comparison begins with.
MARGIN = INDENT + '| '
SIGNS = {'added': '+', 'removed': '-', 'same': ' '}
# The paths left out of an archive that are named.
LEFT_NAMED = 10
# The keys that say yes; the question's end, the same in every language as they are.
YES = ('y', 'yes')
KEYS = ' [y/N] '


# The question.

def asked(output, items: list, question: str) -> Optional[bool]:
    """Whether `question`, after its `items` ((lead, text), what is another's made visible), was answered yes on the terminal: Enter
    alone, the end of input and anything but y are no. None where there is no terminal to ask on."""
    from . import approver
    terminal = approver.terminal(output)
    if terminal is None:
        return None
    try:
        line = terminal.ask_line(items, question + KEYS)
    finally:
        terminal.close()
    return isinstance(line, str) and line.strip().lower() in YES


# The review.

class Page:
    """Lines for standard error, gathered and written at once: broken to the terminal's width where a person reads, a line each
    where none does. What is given is made visible already."""

    def __init__(self, output: Any = None, width: Optional[int] = None):
        self.output = output
        self.lines: list = []
        self.width = width
        if output is not None and output.person:
            try:
                self.width = os.get_terminal_size(output.err.fileno()).columns or 80
            except (AttributeError, ValueError, OSError):
                self.width = output.width()

    def line(self, text: str, lead: str = '') -> None:
        if self.width is None:
            self.lines.append(lead + text)
            return
        from .approver import fitted
        self.lines += fitted(lead, text, self.width)

    def field(self, label: str, value: Any) -> None:
        self.line(_('{0}: {1}').format(label, shown(value)))

    def head(self, title: str) -> None:
        self.lines += ['', title]

    def another(self, text: str) -> None:
        """A line of another's text, every space of it kept, after the margin in each row it takes."""
        rows = [text]
        if self.width is not None:
            from .approver import cells
            rows = cells(text.expandtabs(8), max(NARROWEST, self.width) - len(MARGIN) - 1)
        self.lines += [(MARGIN + row).rstrip() for row in rows]

    def write(self) -> None:
        self.output.tell(clean('\n'.join(self.lines)) + '\n')
        self.lines = []


def draw(page: Page, whole: dict, text: bool) -> None:
    """A skill of a preview whole (`skills/preview`), with an update's parts first; `text`, with its `SKILL.md`."""
    from ..skills.words import check_words, note_words, short_commit, source_words
    from .history import size_text
    updates = whole.get('updates')
    if updates is not None:
        # Translators: {0} is the name of a skill, {1} and {2} are commits.
        page.line(_('An update of {0}, from {1} to {2}').format(
            visible_line(whole['name']), short_commit(updates['from']), short_commit(whole['source']['commit'])))
        if updates['changedHere']:
            page.line(_('You changed this skill on this computer since it was installed. An update replaces your changes; the '
                        'one there is moved to the trash.'))
        _changes(page, whole)
        _lines(page, updates)
        page.lines.append('')
    page.field(_('Name'), whole['name'])
    page.field(_('Description'), whole['description'])
    page.field(_('Comes from'), source_words(whole['source']))
    if whole['folder']:
        page.field(_('Folder'), whole['folder'])
    page.field(_('Files'), _('{0} ({1})').format(whole['fileCount'], size_text(sum(file['size'] for file in whole['files']))))
    if whole['hasScripts']:
        page.line(_('It has scripts, and they may not run.') if updates is None or not updates['scriptsAllowed'] else
                  _('Its scripts may run now. An update switches that off.'))
    page.head(_('What the Check Found'))
    page.line(check_words(), INDENT)
    _findings(page, whole, None if updates is None else updates['findingsBefore'])
    if whole['addresses']:
        page.head(_('Addresses It Names'))
        for each in whole['addresses']:
            page.line(_('{0} ({1})').format(visible_line(each['address']), visible_line(each['file'])), INDENT)
    if updates is None:
        _changes(page, whole)
    if whole['warnings']:
        page.head(_('Warnings'))
        for note in whole['warnings']:
            page.line(shown(note_words(SimpleNamespace(**note))), INDENT)
    if text:
        page.head('SKILL.md')
        for line in visible(whole['text']).removesuffix('\n').split('\n'):
            page.another(line)


def draw_written(page: Page, shown_: dict, arguments: dict) -> bool:
    """A skill an agent wrote, whole, for the question whether it is installed (`approver`), in the order the window's card has:
    `shown_`, what the question keeps of it, the texts by its call's `arguments`. False, with nothing said, where they are not
    a skill's."""
    from ..skills.making import runs, skill_text
    from ..skills.words import check_words, written_changes, written_lines
    name, description, body, files = (arguments.get(key) for key in ('name', 'description', 'body', 'files'))
    files = files or []
    if not all(isinstance(text, str) for text in (name, description, body)) or not isinstance(files, list) or not all(
            isinstance(file, dict) and isinstance(file.get('path'), str) and isinstance(file.get('text'), str) for file in files):
        return False
    page.field(_('Name'), name)
    page.field(_('Description'), description)
    page.head(_('What Would Change'))
    for line in written_lines(shown_):
        page.line(visible_line(line), INDENT)
    for title, names in written_changes(shown_):
        page.line(_('{0}: {1}').format(title, ', '.join(map(visible_line, names))) if names else title, INDENT)
    page.head(_('What the Check Found'))
    page.line(check_words(), INDENT)
    _findings(page, shown_, None)
    if shown_['addresses']:
        page.head(_('Addresses It Names'))
        for each in shown_['addresses']:
            page.line(_('{0} ({1})').format(visible_line(each['address']), visible_line(each['file'])), INDENT)
        if shown_['moreAddresses']:
            page.line(_('and {0} more').format(shown_['moreAddresses']), INDENT)
    texts = [('SKILL.md', skill_text(str(name), str(description), str(body)))]
    for file in files:
        path = visible_line(file['path'])
        # Translators: {0} is the path of a file.
        texts.append((_('{0}, may be run by its own path').format(path) if runs(file) else path, file['text']))
    for title, text in texts:
        page.head(title)
        for line in visible(text).removesuffix('\n').split('\n'):
            page.another(line)
    return True


def _findings(page: Page, whole: dict, before: Optional[list]) -> None:
    """What the check found, the warnings first; with `before`, what it found of the one there, each that is new is said to be."""
    from ..skills.words import finding_words, told_by, where_words
    known = None if before is None else set(map(told_by, before))
    for finding in sorted(whole['findings'], key=lambda each: each['level'] != 'warning'):
        lead = BETWEEN.join(filter(None, (
            _('Warning') if finding['level'] == 'warning' else _('Note'),
            _('New') if known is not None and told_by(finding) not in known else '', where_words(finding))))
        page.line(shown(_('{0}: {1}').format(lead, finding_words(finding))), INDENT)
    if whole['moreFindings']:
        page.line(_('and {0} more').format(whole['moreFindings']), INDENT)
    if not whole['findings']:
        page.line(_('The check found none of the signs it looks for.'), INDENT)


def _changes(page: Page, whole: dict) -> None:
    """What installing it would change: the library's skill of its name, and those elsewhere it would hide."""
    from ..skills.words import place_words
    old = whole['replaces']
    updating = 'updates' in whole
    if old is None and not whole['hides']:
        return
    page.head(_('What Would Change'))
    for place in whole['hides']:
        page.line(_('It would hide the one in {0}.').format(visible_line(place_words(place))), INDENT)
    if old is None:
        return
    if not updating:
        page.line(_('It replaces the one in your library.'), INDENT)
        if old['changedSinceInstall']:
            page.line(_('The one in your library was changed since it was installed.'), INDENT)
    page.line(_('The one in your library is moved to the trash. It keeps its switch: it stays on.') if old['on'] else
              _('The one in your library is moved to the trash. It keeps its switch: it stays off.'), INDENT)
    if not old['compared']:
        page.line(_('Not every file of the two could be compared.'), INDENT)
    kinds = [(title, old[kind]) for title, kind in (
        (_('Files added'), 'added'), (_('Files removed'), 'removed'), (_('Files changed'), 'changed')) if old[kind]]
    for title, names in kinds:
        page.line(_('{0}: {1}').format(title, ', '.join(map(visible_line, names))), INDENT)
    if old['more']:
        page.line(_('and {0} more').format(old['more']), INDENT)
    if not kinds and old['compared']:
        page.line(_('Its files are the same.'), INDENT)


def _lines(page: Page, updates: dict) -> None:
    """What an update changes of `SKILL.md`, line by line."""
    page.head(_('SKILL.md, Line by Line'))
    if updates['lines'] is None:
        page.line(_('The texts are too long to compare line by line. The whole of the new one is below.'), INDENT)
    elif not updates['lines']:
        page.line(_('No line of it differs.'), INDENT)
    for line in updates['lines'] or ():
        if 'skipped' in line:
            page.line(ngettext('⋯ {0} line that is the same', '⋯ {0} lines that are the same', line['skipped']).format(
                line['skipped']), INDENT)
        page.another(SIGNS[line['kind']] + visible(line['text']))
    if updates['more']:
        page.line(ngettext('{0} more line is not shown here.', '{0} more lines are not shown here.', updates['more']).format(
            updates['more']), INDENT)


def _rest(page: Page, made: dict, left: list) -> None:
    """After the skills: those not offered with why, what was passed over, and what is left of GitHub's hour."""
    from ..skills.words import fault_words, hour_words
    if made['refused'] or made['more']:
        page.head(_('Not Offered'))
        for each in made['refused']:
            page.line(shown(_('{0}: {1}').format(each['folder'] or made['name'],
                                                 fault_words(each['reason']['code'], each['reason']['facts']))), INDENT)
        if made['more']:
            page.line(ngettext('{0} more skill was found than Tureen offers at once.',
                               '{0} more skills were found than Tureen offers at once.', made['more']).format(made['more']), INDENT)
    left = [*left, *made['left']]
    under = []
    if left:
        names = ', '.join(map(visible_line, left[:LEFT_NAMED]))
        more = max(0, len(left) - LEFT_NAMED) + made['moreLeft']
        # Translators: {0} is the names of files that were not taken from an archive, as .DS_Store.
        under.append(_('Left out: {0}.').format(_('{0} and {1} more').format(names, more) if more else names))
    under.append(hour_words(made.get('github')))
    for index, words in enumerate(filter(None, under)):
        if not index:
            page.lines.append('')
        page.line(words)


# What was given.

def source_of(output, given: str, said: Optional[str]) -> Optional[str]:
    """Which of `FROM` a SOURCE is (`said`, what `--from` says): what begins as a path does is one and nothing else, and so is what is
    there under that name; anything else is an address on GitHub. None once it has been said that it is none of these."""
    from ..skills import github_address, unpacking
    from ..skills.words import fault_words
    kind = said
    if kind is None:
        path = os.path.expanduser(given)
        if given.startswith(('./', '../', '/', '~')) or given in ('', '.', '..') or os.path.exists(path):
            kind = FOLDER if os.path.isdir(path) else ZIP
    if kind is not None and kind != GITHUB:
        return kind
    try:
        github_address.parse(given)
    except unpacking.Refused as refused:
        words = visible(fault_words(refused.note.code, refused.note.facts))
        output.say(words if said else _('There is no file or folder {0} here. {1}').format(visible_line(given), words))
        return None
    return GITHUB


def packed(output, given: str, kind: str) -> Optional[tuple]:
    """(the zip's bytes, what was left out of it, its name) of a file or a folder of this computer; None once what is wrong has been
    said."""
    from ..skills import packing
    from ..skills.words import fault_words
    path = os.path.expanduser(given)
    name = (os.path.basename(os.path.abspath(path)) or '/').encode('utf-8', 'replace').decode('utf-8')
    if kind == FOLDER:
        try:
            data, left = packing.pack(path)
        except packing.NotPacked as exc:
            output.say(visible(fault_words(exc.code, exc.facts)))
            return None
        return data, left, name
    file = files.read(path, output, packing.BYTES_MOST, whole=False)
    if file is None:
        return None
    if len(file.data) > packing.BYTES_MOST:
        output.say(fault_words('archive_too_large', {}))
        return None
    return file.data, [], name


def known(service, make: Callable[[Any], Any]) -> Callable[[Any], Any]:
    """`make`, a call that names skills of the library, for `Service.call`: a name it has not is a wrong use, as in every other of
    these commands."""
    from ..engine.errors import SkillNotFoundError
    from .service import Failed

    def made(engine: Any) -> Any:
        try:
            return make(engine)
        except SkillNotFoundError as error:
            service.output.say(visible(str(error)))
            raise Failed(statuses.USAGE) from error
    return made


def written(service, make: Callable[[Any], Any]) -> Any:
    """`service.call(make)` for a call that changes the library: where it was not answered, that it may have been made all the
    same is said too."""
    from ..engine.client import CallTimedOut
    from ..engine.connection import ConnectionClosed
    from .service import Failed
    try:
        return service.call(make)
    except Failed as failure:
        if isinstance(failure.__cause__, (CallTimedOut, ConnectionClosed)):
            service.output.say(_('It may have been done all the same: tureen skills list shows what the library holds.'))
        raise


# What is at work, and its end.

class Held:
    """What a command has at the engine until it ends: the job it waits for, whose words are shown as it goes, and the preview it
    reviews."""

    def __init__(self, service: Any):
        self.service, self.output = service, service.output
        self.jobs, self.shown = Jobs(service), Progress(service.output)
        self.jobs.before_saying = self.shown.end
        self.id: Optional[str] = None  # the preview's
        self.fetching: Optional[str] = None  # the job that makes one
        self.said = False  # what became of it was said

    def job(self, make: Callable[[Any], Any], previews: bool = False) -> dict:
        """The job `make(engine)` begins once it has ended, `previews` where it makes a preview; `Failed`, once it was said
        why, for one that did not complete."""
        from .service import Failed
        with _kept() as fired:
            began = self.jobs.start(make)['jobId']
            self.fetching = began if previews else None
        if fired:
            raise files.Interrupted(fired[0])
        ended = self.jobs.wait(began, lambda job: self.shown.words(visible_line(job['status'])) if job.get('status') else None)
        self.shown.end()
        if ended['state'] != COMPLETED:
            self.output.say(visible(words_of(ended)))
            raise Failed(statuses.REFUSED if ended.get('errorData') else statuses.FAILED)
        if previews:
            self.id = ended['result']['id']
        return ended

    def stopped(self, number: int, words: str) -> int:
        """End the job at work after the signal `number`, and say that nothing was done, in `words`; the status."""
        if self.jobs.working:
            status, _completed = self.jobs.stop(number)
            if self.jobs.hurried:
                return status
        self.shown.end()
        if not self.said:
            with contextlib.suppress(OSError):
                self.output.say(words)
        return 128 + number

    def let_go(self) -> None:
        """Discard the preview, one its job had made as it was stopped among them."""
        with _kept():
            if self.id is None and self.fetching is not None and not self.jobs.hurried:
                job = _looked(self.service, lambda engine: engine.get_job({'id': self.fetching}, CANCEL_SECONDS))
                if job is not UNKNOWN:
                    self.id = ((job or {}).get('result') or {}).get('id')
            if self.id is not None:
                _looked(self.service, lambda engine: engine.discard_skills({'id': self.id}, CANCEL_SECONDS))
                self.id = None


def ended_whole(service, work: Callable[[Held], int], words: str) -> int:
    """`work(held)`'s status, however it ends: a signal stops what is at work and is said with `words`, and what is held is let
    go."""
    held = Held(service)
    try:
        with files.interruptible():
            return work(held)
    except files.Interrupted as stop:
        return held.stopped(stop.number, words)
    finally:
        held.shown.end()
        held.let_go()


# add and update

def add_skills(arguments, service) -> int:
    kind = source_of(service.output, arguments.source, arguments.source_kind)
    if kind is None:
        return statuses.USAGE
    return ended_whole(service, lambda held: _add(held, arguments, kind), _('Nothing was installed.'))


def _add(held: Held, arguments, kind: str) -> int:
    from ..artifact_ids import parse_artifact_url
    service = held.service
    left: list = []
    if kind == GITHUB:
        held.job(lambda engine: engine.fetch_skills({'address': arguments.source}), previews=True)
        made = service.call(lambda engine: engine.preview_skill({'id': held.id}))
    else:
        found = packed(held.output, arguments.source, kind)
        if found is None:
            return statuses.USAGE
        data, left, name = found
        url = files.upload(service, files.File(arguments.source, data, 'application/zip'))
        artifact = parse_artifact_url(url)
        made = service.call(lambda engine: engine.unpack_skills({'artifact': artifact, 'name': name, 'kind': kind}))
        held.id = made['id'] if made['skills'] else None  # else there is nothing the engine holds
    names = [skill['name'] for skill in made['skills']]
    wanted = list(dict.fromkeys(arguments.skills or names))
    missing = [name for name in wanted if name not in names]
    if missing and names:
        held.output.say(_('There is no skill named {0} in {1}. It offers: {2}').format(
            ', '.join(map(visible_line, missing)), visible_line(made['name']), ', '.join(map(visible_line, names))))
        return statuses.USAGE
    return _reviewed(held, arguments, made, [skill for skill in made['skills'] if skill['name'] in wanted], left)


def update_skill(arguments, service) -> int:
    def work(held: Held) -> int:
        held.job(known(service, lambda engine: engine.fetch_skills({'update': arguments.name})), previews=True)
        made = service.call(lambda engine: engine.preview_skill({'id': held.id}))
        return _reviewed(held, arguments, made, made['skills'], [])
    return ended_whole(service, work, _('Nothing was installed.'))


def _reviewed(held: Held, arguments, made: dict, chosen: list, left: list) -> int:
    """Print the review of the skills `chosen` of a preview, ask, and install them; the status."""
    service, output = held.service, held.output
    page, wholes = Page(output), []
    for index, skill in enumerate(chosen):
        whole = service.call(lambda engine, name=skill['name']: engine.preview_skill({'id': held.id, 'name': name}))
        wholes.append(whole)
        if index:
            page.lines.append('')
        draw(page, whole, not arguments.no_text)
        page.write()
    _rest(page, made, left)
    if page.lines:
        page.write()
    if not chosen:
        output.say(_('Nothing was installed.'))
        return statuses.REFUSED
    status = _may(output, arguments, wholes, made.get('update', False))
    if status != statuses.OK:
        output.say(_('Nothing was installed.'))
        return status
    return _install(held, arguments, wholes)


def _may(output, arguments, wholes: list, updating: bool) -> int:
    """Whether what was reviewed is to be installed, as a status: `OK` for yes, and for no the command's own, with why said."""
    from ..skills.words import named
    names = [visible_line(whole['name']) for whole in wholes]
    warned = [name for name, whole in zip(names, wholes) if any(each['level'] == 'warning' for each in whole['findings'])]
    replaced = [name for name, whole in zip(names, wholes) if whole['replaces'] is not None]
    changed = updating and bool(wholes[0]['updates']['changedHere'])
    if arguments.yes:
        if warned:
            output.say(_('--yes does not install a skill the check warns of: {0}.').format(named(warned)))
            return statuses.REFUSED
        if changed and not arguments.replace:
            output.say(_('{0} was changed on this computer since it was installed: say --replace too to have the update replace '
                         'it.').format(names[0]))
            return statuses.REFUSED
        if replaced and not updating and not arguments.replace:
            output.say(_('Your library already has {0}: say --replace too to have it replaced.').format(named(replaced)))
            return statuses.REFUSED
        return statuses.OK
    items = [(f'{PROGRAM}: ', words) for words in (
        named(names, len(names)) if len(names) > 1 else '',
        '' if updating or not replaced else _('It replaces the one in your library.') if len(names) == 1 else
        _('Replaced in your library: {0}.').format(named(replaced, len(replaced))),
        _('It was changed on this computer since it was installed.') if changed else '') if words]
    answer = asked(output, items, _question(names, len(warned), updating))
    if answer is None:
        output.say(_('There is nobody to ask: say --yes to install without asking.'))
        return statuses.USAGE
    return statuses.OK if answer else statuses.FAILED


def _question(names: list, warned: int, updating: bool) -> str:
    if updating:
        # Translators: a question; {0} is the name of a skill.
        return (_('The check warns of {0}. Update anyway?') if warned else _('Update {0}?')).format(names[0])
    if len(names) == 1:
        # Translators: a question; {0} is the name of a skill.
        return (_('The check warns of {0}. Install anyway?') if warned else _('Install {0}?')).format(names[0])
    if warned:
        # Translators: a question; {0} is how many skills of {1} have warnings.
        return ngettext('Install these {1} skills? {0} has warnings. Install anyway?',
                        'Install these {1} skills? {0} have warnings. Install anyway?', warned).format(warned, len(names))
    return ngettext('Install this {0} skill?', 'Install these {0} skills?', len(names)).format(len(names))


def _install(held: Held, arguments, wholes: list) -> int:
    """Install what was agreed to and say what became of each, those installed first; the status."""
    service, output = held.service, held.output
    skills = [{'name': whole['name'], **({'replace': True} if whole['replaces'] is not None else {})} for whole in wholes]
    with _kept() as fired:
        made = written(service, lambda engine: engine.install_skills({'id': held.id, 'skills': skills}))
        held.said = True
        if not made['held']:
            held.id = None  # it went with its last skill
        if arguments.json:
            output.json(made)
        else:
            for each in made['installed']:
                for line in _installed(each):
                    output.answer(line)
        output.flush()
        for each in made['failed']:
            output.say(visible(_('{0}: {1}').format(each['name'], each['message'])))
    if fired:
        return 128 + fired[0]
    return statuses.REFUSED if made['failed'] else statuses.OK


def _installed(each: dict) -> list:
    """What is said of a skill that was installed."""
    from .skills import place_said
    skill, name = each['skill'], visible_line(each['skill']['name'])
    made = [(_('{0} was installed.') if skill['on'] else
             _('{0} was installed. It is off, as the one it replaced was.')).format(name)]
    if skill['hiddenBy'] is not None:
        made.append(_('It is hidden by the skill of the same name in {0}.').format(place_said(skill['hiddenBy'])))
    if skill['hasScripts'] and not skill['scriptsAllowed']:
        made.append(_('It has scripts, and they may not run.') + ' ' + _('The Skill Manager, in Tureen’s window, lets them.'))
    if each['old'] == 'deleted':
        made.append(_('The old {0} could not be moved to the trash and was deleted.').format(name))
    if each.get('message'):
        made.append(shown(each['message']))
    return made


# remove

def remove_skill(arguments, service) -> int:
    from .skills import no_skill
    output = service.output
    rows = [skill for skill in service.call(lambda engine: engine.list_skills())['skills']
            if skill['place'] == LIBRARY and skill['name'] == arguments.name]
    if not rows:
        no_skill(service, SimpleNamespace(name=arguments.name, place=LIBRARY))
        return statuses.USAGE
    if len(rows) > 1:
        output.say(_('Tureen’s library holds several folders of a skill named {0}: {1}. Remove the one you mean in the Skill '
                     'Manager.').format(visible_line(arguments.name), ', '.join(visible_line(row['folder']) for row in rows)))
        return statuses.USAGE
    return ended_whole(service, lambda held: _remove(held, arguments, rows[0]), _('Nothing was removed.'))


def _remove(held: Held, arguments, skill: dict) -> int:
    output, name, folder = held.output, visible_line(skill['name']), visible_line(skill['folder'])

    def no(status: int) -> int:
        output.say(_('Nothing was removed.'))
        return status
    if not arguments.yes:
        # Translators: {0} is a folder.
        answer = asked(output, [(f'{PROGRAM}: ', _('The folder {0} leaves Tureen’s library, and no run is offered the '
                                                   'skill.').format(folder))], _('Move {0} to the trash?').format(name))
        if answer is None:
            output.say(_('There is nobody to ask: say --yes to remove it without asking.'))
            return no(statuses.USAGE)
        if not answer:
            return no(statuses.FAILED)
    params = {'place': LIBRARY, 'name': skill['name'], 'folder': skill['folder']}
    made, refused = _taken_out(held, arguments, params)
    if made is None and not arguments.delete:
        answer = asked(output, [(f'{PROGRAM}: ', words) for words in (
            shown(refused), _('The folder {0} is deleted with all it holds. This cannot be undone.').format(folder))],
                       _('{0} could not be moved to the trash. Delete it for good?').format(name))
        if answer is None:
            output.say(shown(refused))
            output.say(_('Say --delete to delete it for good where the trash does not take it.'))
            return no(statuses.REFUSED)
        if not answer:
            return no(statuses.FAILED)
    if made is None:
        _taken_out(held, arguments, {**params, 'delete': True})
    return statuses.OK


def _taken_out(held: Held, arguments, params: dict) -> tuple:
    """(`skills/remove`'s answer, said; '') or, where the trash refused, (None, its words)."""
    from ..engine.errors import SkillRefusedError
    service, output = held.service, held.output

    def call(engine: Any) -> Any:
        try:
            return engine.remove_skill(params), ''
        except SkillRefusedError as error:
            if (error.data or {}).get('reason') != 'noTrash' or params.get('delete'):
                raise
            return None, str(error)
    with _kept() as fired:
        made, refused = written(service, known(service, call))
        if made is not None:
            held.said = True
            if arguments.json:
                output.json(made)
            else:
                output.answer((_('The link {0} was removed. The folder it led to is as it was.') if made.get('link') else
                               _('{0} was removed.')).format(visible_line(params['name'])))
            output.flush()
    if fired:
        raise files.Interrupted(fired[0])
    return made, refused


# check

def check_skills(arguments, service) -> int:
    names = list(dict.fromkeys(arguments.names))

    def work(held: Held) -> int:
        began = time.time()
        found = held.job(known(service, lambda engine: engine.check_skills({'names': names} if names else {})))['result']
        rows = [skill for skill in service.call(lambda engine: engine.list_skills())['skills']
                if skill['place'] == LIBRARY and (skill['source'] or {}).get('kind') == 'github' and (
                    not names or skill['name'] in names)]
        _checked(service, arguments, found, rows, began)
        held.said = True
        return statuses.OK
    return ended_whole(service, work, _('The check was stopped. What was found by then is kept.'))


def _checked(service, arguments, found: dict, rows: list, began: float) -> None:
    """Print what a check for updates found: its job's result, and how each skill stands. One not asked about this time says what is
    known of it from before, and when that was."""
    from ..skills.words import checked_words, hour_words, moment_words, pinned, update_state_words
    output = service.output
    if arguments.json:
        output.json({'result': found, 'skills': [{'name': row['name'], 'update': row['update']} for row in rows]})
        return

    def standing(row: dict) -> str:
        words, update = update_state_words(row), row['update']
        return words if pinned(row['source']) or update is None or update['checked'] >= began else \
            BETWEEN.join((words, _('Last checked: {0}.').format(moment_words(update['checked']))))
    if rows:
        output.table([_('Name'), _('State')], [[visible_line(row['name']), visible_line(standing(row))] for row in rows])
    output.flush()
    if not rows:
        output.say(_('No skill of Tureen’s library came from GitHub, so none was asked about.'))
        return
    output.say(visible(checked_words(found)))
    if found['notAsked'] and found.get('github'):
        output.say(hour_words(found['github']))


# search

def search_skills(arguments, service) -> int:
    from ..skills.words import sent_words
    output = service.output
    page = 1 if arguments.page is None else arguments.page
    if not 1 <= page <= PAGES_MOST:
        output.say(_('--page is a number from 1 to {0}.').format(PAGES_MOST))
        return statuses.USAGE
    output.say(sent_words())
    found = service.call(lambda engine: engine.search_skillsmp({
        'q': ' '.join(arguments.words), 'sort': arguments.sort, 'page': page}))
    if arguments.json:
        output.json(found)
    else:
        _results(output, found['results'])
    output.flush()
    _after(output, found, page)
    return statuses.OK


def _results(output, results: list) -> None:
    """The results: a row a line in a pipe, a block each on a terminal, whose last line is the address as `add` takes it, never cut, and
    quoted where a shell would take it for something else."""
    from ..skills.words import result_words
    from .output import wrap
    if not output.terminal:
        output.table([], [[visible_line(each['name']), shown(each.get('author')), each.get('stars'), each.get('updated'),
                           visible_line(each.get('address')), shown(each.get('description'))] for each in results])
        return
    width = max(NARROWEST, output.width() - len(INDENT))
    for index, each in enumerate(results):
        if index:
            output.answer()
        output.answer(visible_line(each['name']))
        for words in filter(None, (shown(result_words(each)), shown(each.get('description')))):
            for line in wrap(words, width):
                output.answer(INDENT + line)
        output.answer(INDENT + (shlex.quote(visible_line(each['address'])) if 'address' in each else
                                _('It has no address on GitHub that Tureen can fetch from.')))


def _after(output, found: dict, page: int) -> None:
    """What is said after the results: how the search went, how many are left of the day, and that there are more."""
    from ..skills.words import dropped_words, left_words
    for words in (
            _('The keyring is locked: this search went without the token.') if found.get('without') else '',
            _('SkillsMP found nothing for these words.') if not found['results'] and not found['dropped'] else '',
            dropped_words(found['dropped']), left_words(found.get('left')),
            # Translators: --page is an option, written as it is; {0} is a number.
            _('There are more: --page {0}').format(page + 1) if found['more'] and page < PAGES_MOST else ''):
        if words:
            output.say(words)
