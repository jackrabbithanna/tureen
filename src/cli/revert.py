"""`tureen revert SESSION`: what the file tools changed in a run, put back from a terminal (step 17, WP-377), as the changes'
window puts it back.

The changes of the newest run of the session that has some not put back, or of the run `--run` names; `--file` those of one file
alone. The engine says first what would be put back (`changes/revert` with `dryRun`), and the person is asked on the terminal:
how many files, which are left and why, and what putting back does not do (`change_words.revert_words`). `--yes` asks nothing;
with neither it nor a terminal, nothing is put back. Then each file is put back by a call of its own, so that one changed
meanwhile leaves the others as asked.

**A file that changed since** the run changed it is named and left as it is. With `--anyway` it is put back too, losing what
changed since, which is asked about once more at a terminal. While a run of the session works or waits for an answer nothing is
put back, as in the window. It ends with 0 where everything asked was put back, and with `FAILED` where something was left.

The daemon refuses the call to a command an agent runs, whatever it passes (`calls.OWN_ACCESS`), which ends with
`statuses.REFUSED`."""
from gettext import gettext as _, ngettext
from typing import Any, List

from . import statuses

# The most files the question names; those past them are counted.
NAMED = 30


def add(commands):
    revert = commands.add_parser('revert', help=_('Put back the files a run changed'),
                                 description=_('Put back what the file tools changed in the newest run of a session that '
                                               'has changes left, once asked. What commands or git changed is not put '
                                               'back, and folders that were made stay. tureen history changes lists the '
                                               'files.'))
    revert.add_argument('session', metavar=_('SESSION'), help=_('The session’s id, as tureen history list gives it'))
    revert.add_argument('--run', dest='run_id', metavar=_('ID'),
                        help=_('Put back the changes of this run, as tureen history changes names it'))
    revert.add_argument('--file', metavar=_('PATH'), help=_('Put back this file alone'))
    revert.add_argument('--yes', action='store_true', help=_('Put back without asking'))
    revert.add_argument('--anyway', action='store_true',
                        help=_('Also put back files that changed since, losing what changed since'))
    revert.set_defaults(run=put_back)


def _paths(given: str, service: Any) -> tuple:
    """A file as a change may name it: as it was typed, and resolved, as Tureen sees it and as it is."""
    from .. import flatpak
    from . import folders
    views = folders.views(service)
    real = folders.resolved(given, views)
    return given, real, flatpak.to_seen(real, views)


def _each(changes: list) -> List[str]:
    return list(dict.fromkeys(change['path'] for change in changes))


def put_back(arguments: Any, service: Any) -> int:
    from ..change_words import more_words, outcome_words, revert_words
    from ..engine import records as rec
    from .changes import run_line, run_of, standing, tasks_of
    from .history import _session
    from .output import INDENT, PROGRAM, visible_line
    from .skill_imports import asked
    output, session_id = service.output, arguments.session
    if _session(service, session_id) is None:
        return statuses.USAGE
    run_id = arguments.run_id
    if run_id is not None and run_of(service, session_id, run_id) is None:
        return statuses.USAGE
    left = standing(service, session_id)
    if run_id is None and left:
        run_id = left[-1]['runId']
    left = [change for change in left if change['runId'] == run_id]
    if arguments.file is not None and left:
        if not arguments.file or '\0' in arguments.file:
            output.say(_('A file is a path that is not empty.'))
            return statuses.USAGE
        wanted = _paths(arguments.file, service)
        left = [change for change in left if change['path'] in wanted]
        if not left:
            output.say(_('The run has no change of {0} to put back.').format(visible_line(arguments.file)))
            return statuses.USAGE
    scope = {'runId': run_id} if run_id is not None else {'contextId': session_id}
    if arguments.file is not None and left:
        scope['path'] = left[0]['path']
    # Asked even where nothing is left: a command an agent runs is told that it may not, and nothing else.
    looked = service.call(lambda engine: engine.revert_changes({**scope, 'dryRun': True}))
    if not left:
        output.say(_('This session has no change to put back.') if arguments.run_id is None else
                   _('This run has no change to put back.'))
        return statuses.FAILED
    if any(task['status']['state'] not in rec.TERMINAL for task in tasks_of(service, session_id)):
        output.say(_('A run of this session is working or waiting for an answer. Its changes can be put back once it has '
                     'ended.'))
        return statuses.REFUSED
    since = _each(looked['changedSince'])
    refused = {change['path']: change['reason'] for change in looked['refused']}
    paths = {change['id']: change['path'] for change in left}
    able = [path for path in dict.fromkeys(paths[each] for each in looked['reverted'] if each in paths) if path not in since]
    lead = f'{PROGRAM}: '
    kept = [_('{0}: {1}').format(visible_line(path), outcome_words(reason)) for path, reason in refused.items()]
    if since and not arguments.anyway:
        kept += [_('{0} changed after the run changed it, and is left as it is. --anyway puts it back too.').format(
            visible_line(path)) for path in since]
    if not able and not (since and arguments.anyway):
        for words in kept:
            output.say(words)
        output.say(_('Nothing was put back.'))
        return statuses.FAILED
    if not arguments.yes:
        items = [(lead, run_line(service, run_id))]
        if able:
            items.append((INDENT, ngettext('{0} file is put back as it was before the run.',
                                           '{0} files are put back as they were before the run.', len(able)).format(len(able))))
            items += [(2 * INDENT, visible_line(path)) for path in able[:NAMED]]
            if len(able) > NAMED:
                items.append((2 * INDENT, more_words(len(able) - NAMED)))
        items += [(INDENT, words) for words in kept]
        items.append((INDENT, revert_words()))
        answer = asked(output, items, _('Put back?')) if able else True
        if answer and since and arguments.anyway:
            over = items if not able else [(lead, revert_words())]
            answer = asked(output, [*over, *((INDENT, _('{0} changed after the run changed it.').format(visible_line(path)))
                                             for path in since)], _('Put back anyway, and lose what changed since?'))
            if answer is False and able:
                left_so = [_('{0} is left as it is.').format(visible_line(path)) for path in since]
                for words in left_so:
                    output.say(words)
                since, answer, kept = [], True, [*kept, *left_so]
        if answer is None:
            output.say(_('There is nobody to ask: say --yes to put the changes back without asking.'))
        if not answer:
            output.say(_('Nothing was put back.'))
            return statuses.REFUSED if answer is None else statuses.FAILED
    else:
        for words in kept:
            output.say(words)
    whole = not kept
    given: dict = {}
    for change in looked['changedSince']:
        given.setdefault(change['path'], []).append(change['id'])
    for path in [*able, *(since if arguments.anyway else ())]:
        params = {'runId': run_id, 'path': path, **({'forced': given[path]} if path in given else {})}
        answered = service.call(lambda engine: engine.revert_changes(params))
        done = bool(answered['reverted']) and not answered['changedSince'] and not answered['refused']
        if done:
            output.answer(_('Put back: {0}').format(visible_line(path)))
            output.flush()
            continue
        whole = False
        if answered['changedSince']:
            output.say(_('{0} changed after the run changed it, and is left as it is. --anyway puts it back too.').format(
                visible_line(path)))
        for reason in dict.fromkeys(each['reason'] for each in answered['refused']):
            output.say(_('{0}: {1}').format(visible_line(path), outcome_words(reason)))
    return statuses.OK if whole else statuses.FAILED
