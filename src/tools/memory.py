"""The notes an agent keeps between sessions (step 17, WP-374): `remember` keeps one, or gives one new words, `recall`
finds among them, and `forget` deletes one. Of a source of their own (`registry.MEMORY`), an agent's run's alone: never a
chat's, a recipe's, an outside MCP client's nor that of an agent one started (`types.NEVER_OUTSIDE`). A sub-agent has
`recall` alone; a run with memory off (`agent.notes.is_on`) none of the three.

**Which notes a run may read** (`folder_of`, `readable`): those of the granted folder that holds its working folder, the
deepest where they nest, by its real path, and those for every folder; with no working folder the latter alone. A note
of any other folder, above or beside, is not there: the words are those for a note there is not.

**Each note kept, changed or forgotten is asked about** (`Risk.keeps`, `policy`): a later session is sent it unseen. No
setting, rule or `--yes` lifts that. "For this run" covers more new notes of the same place alone; new words for a note
there is, and a forgetting, are asked about one at a time (`Risk.always_ask`), whatever was answered before. The question shows
the words whole, with the old ones of a note changed or forgotten (`Preview`'s fact `note`), and `run` changes only a note
that still reads as it did then. What can be told before a question is: words that are empty, too long or hold a
character a person would not see, a place that is full, a note there is not.

Words a model reads are English and not translated. Nothing here imports the engine."""
import json
import time
from dataclasses import dataclass
from gettext import gettext as _
from typing import Any, Optional

from ..notes_store import AGENT, CHARACTERS, MOST, TooMany
from . import paths
from .tureen import list_bytes
from .types import FORGET, READ, RECALL, REMEMBER, WRITE, Keeps, Preview, Risk, Tool, ToolContext, ToolError, ToolResult

FOLDER, EVERYWHERE = 'folder', 'everywhere'
NOT_HERE = 'There is no note #{id} here.'
CHANGED = 'Note #{id} was changed meanwhile, so nothing was done. Use recall to read it, then try again.'


def folder_of(request: dict, store: Any) -> Optional[str]:
    """The real path of the granted folder that holds the working folder of the run whose record is `request`, the
    deepest where they nest, one granted for the run alone among them; None for a run with none. `store` is the granted
    folders' (`AgentFolderDatabase`)."""
    folder = request.get('folder')
    if not isinstance(folder, str) or not folder:
        return None
    try:
        working = paths.resolve(folder)
    except paths.PathError:
        return None
    grants = paths.with_run_grants(store.grants() if store is not None else (), request.get('runGrants'))
    return max((grant.path for grant in grants if paths.within(working, grant.path)), key=len, default=None)


def readable(notes: Any, folder: Optional[str]) -> list:
    """The notes a run of the granted folder `folder` (None: none) may read (see the module): that folder's, the newest
    first, then those for every folder, the newest first."""
    return [*(notes.of(folder) if folder is not None else ()), *notes.of(None)]


def day(note: dict) -> str:
    """The day a note's words were written, as a model and a person read it."""
    return time.strftime('%Y-%m-%d', time.localtime(note['changed_at']))


class WordsRefused(ToolError):
    """Words a note may not have (`words_of`): `reason`, 'hidden', 'empty' or 'long', and what it is about, the hidden
    character's code or how many characters there are, for a page to say in the person's language."""

    def __init__(self, words: str, reason: str, about: Any = None):
        super().__init__(words)
        self.reason, self.about = reason, about


def holding(notes: list, query: str) -> list:
    """Those of `notes` that hold every word of `query`, case aside."""
    words = query.casefold().split()
    return [note for note in notes if all(word in note['words'].casefold() for word in words)]


def words_of(text: str) -> str:
    """A note's words as they are kept, on one line; WordsRefused for words that may not be."""
    from ..agent.recipe import hidden  # loaded only where there is a note to look at
    found = hidden(text, letters=True)
    if found is not None:
        raise WordsRefused(f'The note holds a hidden character, U+{ord(found):04X}. Leave it out.', 'hidden',
                           f'{ord(found):04X}')
    words = ' '.join(text.split())
    if not words:
        raise WordsRefused('The note is empty: say what is to be kept.', 'empty')
    if len(words) > CHARACTERS:
        raise WordsRefused(f'The note has {len(words)} characters, and a note may have {CHARACTERS}. Say it shorter.', 'long',
                           len(words))
    return words


@dataclass(frozen=True)
class _Asked:
    """What a call was checked as: the note's place (None: every folder), its new words, and the note as it is."""
    folder: Optional[str]
    words: Optional[str] = None
    note: Optional[dict] = None


class _Memory(Tool):
    """What the three tools share."""
    as_written = True
    in_turn = True  # a reply's calls run one after another: each sees what the one before it kept

    def __init__(self, app: Any, notes: Any, runs: Any, folders: Any):
        self.app, self.notes, self.runs, self.folders = app, notes, runs, folders

    def _place(self, ctx: ToolContext) -> Optional[str]:
        """The run's folder (`folder_of`); ToolError where the call is no agent's run's."""
        run = self.runs.get_run(ctx.run_id) if ctx.run_id is not None else None
        if ctx.profile == 'mcp' or run is None or run['kind'] != 'agent':
            raise ToolError(f'{self.name} is a tool for an agent at work: it cannot be called by itself.')
        return folder_of(run['request'], self.folders)

    def _here(self, note_id: int, folder: Optional[str]) -> dict:
        """The note of this id where the run may read it; else ToolError, in the same words whatever the reason."""
        found = self.notes.get(note_id)
        if found is None or found['folder'] is not None and found['folder'] != folder:
            raise ToolError(NOT_HERE.format(id=note_id))
        return found

    def _asked(self, asked: _Asked) -> Risk:
        """Asked about; one that changes or deletes a note there is, each time."""
        return Risk(WRITE, always_ask=asked.note is not None, carried=asked,
                    keeps=Keeps(asked.folder or EVERYWHERE, asked.folder or 'every folder'))

    def _shown(self, asked: _Asked, message: str) -> Preview:
        """The question: the note's place and its words, whole, as they are and as they would be."""
        fact: dict = {'folder': asked.folder}
        if asked.note is not None:
            fact.update(id=asked.note['id'], was=asked.note['words'])
        if asked.words is not None:
            fact['words'] = asked.words
        return Preview({'note': fact}, message=message)

    @staticmethod
    def _as_asked(asked: _Asked, ctx: ToolContext) -> bool:
        """Whether the note still reads as the question a person answered showed it; True where nobody was asked."""
        shown = (ctx.answered or {}).get('note')
        return not isinstance(shown, dict) or asked.note is None or shown.get('was') == asked.note['words']


class Remember(_Memory):
    """Keeps a note, or gives one new words."""
    name = REMEMBER
    description = ('Keep a short note for later sessions. Save what will matter in another session and is not already in the '
                   'files; never a key, a password or anything secret. A note permits nothing. The user is asked.')
    input_schema = {
        'type': 'object',
        'properties': {
            'note': {'type': 'string', 'minLength': 1, 'description': f'At most {CHARACTERS} characters.'},
            'scope': {'enum': [FOLDER, EVERYWHERE],
                      'description': 'Who is sent it: sessions in this folder, the default where there is one, or in every '
                                     'folder.'},
            'id': {'type': 'integer', 'minimum': 1, 'description': 'A note to give these words instead; its scope stays.'}},
        'required': ['note'],
        'additionalProperties': False,
    }

    def __init__(self, app: Any, notes: Any, runs: Any, folders: Any):
        super().__init__(app, notes, runs, folders)
        self.title = _('Save Note')

    def risk(self, args, ctx):
        here, words = self._place(ctx), words_of(args['note'])
        scope = args.get('scope')
        if 'id' in args:
            note = self._here(args['id'], here)
            if scope is not None and scope != (EVERYWHERE if note['folder'] is None else FOLDER):
                raise ToolError(f'The scope of note #{note["id"]} stays as it is: forget it and keep a new one instead.')
            return self._asked(_Asked(note['folder'], words, note))
        if scope == FOLDER and here is None:
            raise ToolError('This run works in no folder: a note can only be kept with the scope everywhere.')
        place = None if scope == EVERYWHERE else here
        if len(self.notes.of(place)) >= MOST:
            raise ToolError(self._full(place))
        return self._asked(_Asked(place, words))

    @staticmethod
    def _full(place: Optional[str]) -> str:
        return (f'There are {MOST} notes {"for this folder" if place is not None else "for every folder"} already, the most '
                f'there may be: forget one first.')

    def preview(self, args, ctx, risk):
        return self._shown(risk.carried, _('Allow the agent to save this note for later sessions?')
                           if risk.carried.note is None else _('Allow the agent to change this note?'))

    def run(self, args, ctx, cancel):
        asked, engine = ctx.risk.carried, self.app.engine
        by = (AGENT, ctx.agent, ctx.session_id, ctx.run_id)
        if asked.note is None:
            try:
                kept = engine.write(lambda: self.notes.add(asked.words, asked.folder, *by))
            except TooMany:
                return ToolResult(error=self._full(asked.folder))
            return ToolResult(summary=f'Kept as note #{kept["id"]} for {"this" if asked.folder is not None else "every"} '
                                      'folder. Later sessions are sent it.', facts=self._saved(kept))
        note_id = asked.note['id']
        kept = engine.write(lambda: self.notes.change(note_id, asked.note['words'], asked.words, *by)) \
            if self._as_asked(asked, ctx) else None
        if kept is None:
            return ToolResult(error=CHANGED.format(id=note_id))
        return ToolResult(summary=f'Note #{note_id} has the new words. Later sessions are sent them.', facts=self._saved(kept))

    @staticmethod
    def _saved(kept: dict) -> dict:
        """What the record keeps of a note saved, for the window to offer to forget it while it still reads so (WP-375); no
        model reads it."""
        return {'note': {'id': kept['id'], 'words': kept['words']}}


class Recall(_Memory):
    """Finds the notes that hold every word asked for."""
    name = RECALL
    description = ('Find kept notes: those that hold every word of query, newest first. Each was true when it was written '
                   'and may not be now.')
    input_schema = {
        'type': 'object',
        'properties': {'query': {'type': 'string', 'minLength': 1}},
        'required': ['query'],
        'additionalProperties': False,
    }
    read_only = True

    def __init__(self, app: Any, notes: Any, runs: Any, folders: Any):
        super().__init__(app, notes, runs, folders)
        self.title = _('Find Notes')

    def risk(self, args, ctx):
        return Risk(READ, unasked=True, carried=_Asked(self._place(ctx)))

    def run(self, args, ctx, cancel):
        found = sorted(holding(readable(self.notes, ctx.risk.carried.folder), args['query']),
                       key=lambda note: (note['changed_at'], note['id']), reverse=True)
        room, given = list_bytes(ctx) - len('{"notes":[],"more":000}'), []
        for note in found:
            entry = {'id': note['id'], 'day': day(note), 'scope': EVERYWHERE if note['folder'] is None else FOLDER,
                     'note': note['words']}
            room -= len(json.dumps(entry, ensure_ascii=False, separators=(',', ':')).encode('utf-8')) + 1
            if room < 0:
                break
            given.append(entry)
        if not found:
            return ToolResult(summary='No note here holds all of these words.', structured={'notes': []})
        more = len(found) - len(given)
        said = f'{len(found)} {"note holds" if len(found) == 1 else "notes hold"} these words' + (
            f'; the newest {len(given)} are given. Use more words to find the others.' if more else '.')
        return ToolResult(summary=said, structured={'notes': given, **({'more': more} if more else {})})


class Forget(_Memory):
    """Deletes a note."""
    name = FORGET
    description = 'Delete a kept note that is wrong or no longer of use. The user is asked.'
    input_schema = {
        'type': 'object',
        'properties': {'id': {'type': 'integer', 'minimum': 1}},
        'required': ['id'],
        'additionalProperties': False,
    }

    def __init__(self, app: Any, notes: Any, runs: Any, folders: Any):
        super().__init__(app, notes, runs, folders)
        self.title = _('Forget Note')

    def risk(self, args, ctx):
        note = self._here(args['id'], self._place(ctx))
        return self._asked(_Asked(note['folder'], None, note))

    def preview(self, args, ctx, risk):
        return self._shown(risk.carried, _('Allow the agent to forget this note?'))

    def run(self, args, ctx, cancel):
        asked = ctx.risk.carried
        note_id = asked.note['id']
        if not self._as_asked(asked, ctx) or not self.app.engine.write(
                lambda: self.notes.forget(note_id, asked.note['words'])):
            return ToolResult(error=CHANGED.format(id=note_id))
        return ToolResult(summary=f'Note #{note_id} is forgotten.')


def memory_tools(app: Any) -> list:
    """The three over the application's context, to register under `registry.MEMORY`."""
    db = app.storage.db
    return [tool(app, db.notes, db.runs, db.folders) for tool in (Remember, Recall, Forget)]
