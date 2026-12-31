"""What the file tools changed in a run or a session, in words (step 17, WP-377), from an answer of `changes/diff`: the one
wording of the line under a run in the timeline, of the changes' window (`widgets.changes_window`) and of the terminal's
`tureen history changes` and `tureen revert`. It compares nothing and draws nothing; a path or a name given to it is made
visible by the caller first."""
from gettext import gettext as _, ngettext, pgettext
from typing import List, Optional

# Why a file is not compared (`own.NOT_COMPARED`): one of a long answer, which is asked for by its own path.
ASK = 'answer'
# How a change put back went; those not put back have a reason (`file_changes.REASONS`, `own.CHANGE_REASONS`).
PUT_BACK = 'putBack'


def revert_words() -> str:
    """What putting back does not do, as every question of it says, in the window and at a terminal."""
    return _('Revert puts back what the file tools changed. It does not put back what commands or git changed, nor '
             'remove folders that were made.')


def outcome_words(reason: str) -> str:
    """How putting back one change went for its file, in words."""
    return {PUT_BACK: _('Reverted: the file is as it was before this change.'),
            'reverted': _('Not reverted again: it was reverted already.'),
            'lost': _('Not reverted: what the file held before was not kept.'),
            'protected': _('Not reverted: the file is in a protected place.'),
            'moved': _('Not reverted: its path now goes through a link.'),
            'kept': _('Not removed: the run made this file, and it has changed since, so it was kept.'),
            'failed': _('Not reverted: the file could not be written.')}.get(reason, reason)


def lines_words(added: int, removed: int) -> str:
    """How many lines were added and removed; '' for none."""
    parts = []
    if added:
        parts.append(ngettext('{0} line added', '{0} lines added', added).format(added))
    if removed and added:
        # Translators: after "3 lines added, ".
        parts.append(ngettext('{n} removed', '{n} removed', removed).format(n=removed))
    elif removed:
        parts.append(ngettext('{0} line removed', '{0} lines removed', removed).format(removed))
    return ', '.join(parts)


def others(answer: dict) -> int:
    """How many files commands, git or something else changed, those past the most kept with them."""
    outside = answer.get('outside') or {}
    return len(outside.get('paths') or ()) + (outside.get('more') or 0)


def totals_words(answer: dict) -> str:
    """What the changes come to, on one line: the files and their lines, then those that commands or git changed; '' where
    nothing is changed."""
    totals, more = answer.get('totals') or {}, others(answer)
    files, parts = totals.get('files') or 0, []
    if files:
        parts.append(ngettext('{n} file changed', '{n} files changed', files).format(n=files))
        parts.append(lines_words(totals.get('added') or 0, totals.get('removed') or 0))
        if more:
            # Translators: after "3 files changed, ".
            parts.append(ngettext('{n} more by commands or git', '{n} more by commands or git', more).format(n=more))
    elif more:
        parts.append(ngettext('{n} file changed by commands or git', '{n} files changed by commands or git',
                              more).format(n=more))
    return ', '.join(part for part in parts if part)


def counts(entry: dict) -> str:
    """A file's lines as signs and figures, `+12 −3`; '' where they were not counted."""
    if 'added' not in entry and 'removed' not in entry:
        return ''
    return f"+{entry.get('added') or 0} −{entry.get('removed') or 0}"


def state_words(entry: dict) -> str:
    """Whether the run made the file or changed it."""
    return _('Made') if entry.get('state') == 'made' else _('Changed')


def since_words(entry: dict) -> str:
    """What became of the file since its last change here; '' where it is as it was left."""
    if entry.get('gone'):
        return _('Removed since')
    return pgettext('file', 'Changed since') if entry.get('changedSince') else ''


def not_shown_words(entry: dict) -> str:
    """Why a file's lines are not shown; '' where they are."""
    reason = entry.get('notCompared')
    if reason is None:
        return '' if entry.get('diff') else _('What the file held before and what was written last are the same.')
    return {'binary': _('Not shown: not a text file'), 'large': _('Not shown: larger than 1 MiB'),
            'slow': _('Not shown: it took too long to compare'),
            'lost': _('Not shown: what it held is no longer kept'),
            'guarded': _('Not shown: the file may hold secrets')}.get(reason, _('Not shown: the changes are too many to '
                                                                                'compare at once'))


def outside_heading() -> str:
    return _('Changed by a command, by git or by something else')


def changed_by(answer: dict) -> dict:
    """The other session known to have changed each file, `{path: contextId}`: its file tool did while the run worked, which
    does not say that it alone did. A path that is not in it has nobody known."""
    return {each['path']: each['contextId'] for each in (answer.get('outside') or {}).get('changedBy') or ()}


def also_changed_words(title: Optional[str]) -> str:
    """The line of such a file, by the session's title as it is now; None for one that is gone."""
    return _('Also changed by “{session}”').format(session=title) if title else _('Also changed by another session')


def unknown_words(answer: dict, most: Optional[int] = None) -> str:
    """That nobody is known of the files with no such line, once for them all; '' where each has one. `most` is how many of
    the paths are listed, None for all: where none of those names a session, the words are of them all."""
    outside = answer.get('outside') or {}
    known = changed_by(answer)
    if not outside.get('more') and all(path in known for path in outside.get('paths') or ()):
        return ''
    if any(path in known for path in (outside.get('paths') or [])[:most]):
        return _('Where no session is named, Tureen cannot tell who changed the file.')
    return _('Tureen cannot tell who changed these files.')


def more_words(count: int) -> str:
    """How many files are not named, past those listed."""
    return ngettext('{n} more', '{n} more', count).format(n=count)


def outside_notes(answer: dict, session: bool) -> List[str]:
    """What cannot be said of what commands or git changed, in a run or in a `session`; none where nothing is to be said."""
    outside, notes = answer.get('outside') or {}, []
    if outside.get('unread'):
        notes.append(_('The git repository could not be read, or not in time: what commands or git changed there is not '
                       'known.'))
    if outside.get('followed') is False:
        notes.append(_('Commands ran in this session outside a git repository. What they changed is not followed.')
                     if session else _('Commands ran in this run. What they changed is not followed.'))
    return notes


def shortened(path: str, folder: Optional[str]) -> str:
    """A file's path from the working folder where it is in it, else whole."""
    base = (folder or '').rstrip('/') + '/'
    return path[len(base):] if folder and path.startswith(base) and len(path) > len(base) else path


__all__ = ['ASK', 'PUT_BACK', 'also_changed_words', 'changed_by', 'counts', 'lines_words', 'more_words', 'not_shown_words', 'others', 'outcome_words', 'outside_heading', 'outside_notes',
           'revert_words', 'shortened', 'since_words', 'state_words', 'totals_words', 'unknown_words']
