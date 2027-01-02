"""The plan document (step 14, WP-330): a plan as prose, in Markdown, one for each session, which the person reads; and
`write_plan`, the tool of an agent's loop's own by which the run's first agent writes it. No widgets.

**The document** is kept in Tureen's store, every version numbered from 1 in its session and kept with the run that wrote
it (`RunStore.write_plan_document`, its bounds `run_store.MOST_DOCUMENT_BYTES` and `MOST_DOCUMENT_VERSIONS`). The
session's document is the newest version whose run is current, as the session's checklist is (`agent.plan`): one whose
turn was edited or made again since stays kept, and is not the newest. No file of it is in the working folder.
`sessions/planDocument` gives it.

**The tool is the loop's own,** placed as `update_plan` is: a placeholder under the source `agents`, never offered to an
outside MCP client, whose call ends in words (`placeholder`), and the live one put in its place each stretch
(`agent.loop`). **One switch** turns on both: a run that has `update_plan` on has this too, settled as its set of tools is
made (`presets.with_document`), so no list of tools that is stored names it. The first agent alone has it: a sub-agent is
never offered it (`Tool.withheld`), and its call ends in words that say whose the document is (`PARENTS`). A recipe's run and
a chat have neither.

**Its call** takes one of two forms (`changed`): `content`, the whole document; or `old_text` and `new_text`, one passage of
the newest version replaced, found exactly once, character for character (none of the leeway of `edit`). The text is
cleaned as outside text (`plan.cleaned`), and so are both parts of a passage, so that a passage copied from what the model
wrote is found. What fits neither form, a document over the bound or one a passage leaves empty is the call's error, in
words, and nothing is written. An empty `content` clears the document (WP-334): a version with no text is kept, the model
reads `CLEARED`, and the session has no document until one is written again; with none to clear, the call's error
says so. The calls of one reply run one after another (`Tool.in_turn`), each on what the one before wrote. The
model reads the version's number (`KEPT`) and nothing of the text. After it stand the faults of the Mermaid diagrams that are
new in the version or changed in it (`diagram_faults`, WP-398), checked once the version is kept, which it is whatever they
are. The same text written again in one run makes no version,
and reads the same, so that a loop of it is seen (`agent.stuck`).

**Nothing is replaced or cleared that the agent was not given whole** (WP-477, `agent.own_plan`): a whole text, or an empty one, in place of such a version is the call's error, in words that say how
to read it, and `new`, true, is the word that begins a new plan all the same. One passage is changed as ever. The model is told nothing more of it; the activity says which version was taken the place of
so (`replaces`), and the person can restore that.

**Written as an activity** of the type `planDocument`, one id for the session's document, so that each stands in place of
the one before: `{version, size, title, callId}`, never the text. `title` is the document's first heading, or its first
line (`run_words.plan_title`).

**Never asked about, never counted,** as `update_plan` is (`Tool.unasked`, the fact `tools.types.PLAN`): it runs while the
run plans and past a limit, and a deny rule refuses it.

**Given to a later run** (WP-334): the session's document, approved or not, follows the checklist in the run's
`events.PLAN_GIVEN` (`noted`), or stands there alone: its text once, where that stands in the conversation no more, else a line that it does (WP-477, `agent.own_note`,
`agent.loop.AgentKind._give_plan`); one whose checklist is completed is named in one line (`finished`). The event's `document` is `{version, title, start}`,
`start` where the document's words begin in `content`, `sent` where they are not its whole text, and `finished` where they are that line; and `end` where they end, where
the session's named diagrams follow them (`agent.draw_diagram.noted`). A sub-agent started with
`plan_document` has it so after its task and its own first plan, or one section of it (`plan_section`). A summary's record keeps
`{version, title, content}` (`kept`), with `sent` as a note, whose words follow its own."""
from typing import Any, Callable, Optional

from ..engine import events as ev
from ..run_store import MOST_DOCUMENT_BYTES, DocumentTooLarge, fitted_document
from ..run_words import PLAN_FROM_ANSWER, TITLE_CHARS, plan_title as title_of, write_plan_title
from ..settings_registry import DEFAULT_LATER_TASK
from ..tools.types import PLAN, PLAN_GIVEN, READ, Tool, ToolContext, ToolError, ToolResult
from . import diagram_faults, own_plan, owner as owners
from .plan import cleaned, replaced
from .presets import WRITE_PLAN

NAME = WRITE_PLAN
# The activity's type, and its id: one for the session's document (`run_words.PLAN_DOCUMENT`).
TYPE = 'planDocument'
# What a version kept from an answer says it is from (`keep_answer`).
ANSWER = PLAN_FROM_ANSWER
# Words a model reads, in English.
DESCRIPTION = ('Write the plan document the person reads, in Markdown: the goal, what you found, the approach and why, '
               'what will change, how it will be checked, what is still open. Write one when the user asks for a plan, or '
               'before large work that needs one; a small task gets none. Give the whole as content. To change a part, '
               'give old_text and new_text and do not send the whole again. The document is the plan; the checklist of '
               'update_plan is for tracking the work as it goes, where that helps. A fenced mermaid block is drawn as a '
               'diagram for the person.')
INPUT = {
    'type': 'object',
    'properties': {
        'content': {'type': 'string', 'description': 'The whole document; empty clears it.'},
        'old_text': {'type': 'string', 'description': 'One exact passage of the newest version, found in it once.'},
        'new_text': {'type': 'string', 'description': 'What takes its place.'},
        'new': {'type': 'boolean', 'description': 'Replace a plan you were not given whole.'}},
    'additionalProperties': False,
}
KEPT = 'The plan document is kept as version {0}.'
CLEARED = 'The plan document is cleared.'
MEND = 'Mend each with old_text and new_text.'
PARENTS = ('The plan document is written by the agent that started you, and you cannot change it. Say in your answer what '
           'it should say.')
FORMS = ('Give either content, the whole document, or old_text and new_text, one passage to replace, and not both; new goes with content.')
EMPTY = 'The plan document would be empty, so nothing was written. To clear it, give empty content.'
NONE_TO_CLEAR = 'There is no plan document to clear, so nothing was written.'
NONE_YET = 'There is no plan document yet: write the whole of it first, with content.'
MISSING = ('old_text was not found in the plan document. Copy it exactly from the newest version, every space and line '
           'break included, with more of the lines around it, or give the whole document as content.')
TWICE = ('old_text appears {0} times in the plan document (at lines {1}), and it must appear exactly once. Add more of the '
         'lines around the place to old_text, and the same lines to new_text.')
# What a later run is told of the document (WP-334), before its text, and `NAMED` where it is not given whole (`agent.own_note`); which version the
# person approved, in its place there; the line for one whose checklist is completed; and what ends the note: what to do
# by whether the task is part of the plan, adds to it, or changes it (WP-417), the default of a setting (WP-430).
NAMED = 'The session\'s plan document, version {0}, written in an earlier run{1}'
GIVEN = NAMED + ':'
APPROVED = ', approved by the person'
APPROVED_OTHER = ' (the person approved version {0}, not this one)'
FINISHED = NAMED + ', is "{2}"; the steps of its checklist are all completed. {3}'
NOT_THIS = DEFAULT_LATER_TASK
# The same in the note of a summary, and to a sub-agent.
SUMMARISED_NAMED = 'The session\'s plan document, version {0}, as it stood before this summary{1}'
SUMMARISED = SUMMARISED_NAMED + ':'
STARTED = ('The session\'s plan document, version {0}, follows. It is the plan of the agent that started you: you cannot change '
           'it.')
STARTED_NAMED = 'The session\'s plan document, version {0}, which is the plan of the agent that started you and which you cannot change'
# The same where the spawn named one section of it (WP-477).
SECTION = ('The section {1} of the session\'s plan document, version {0}, follows. The document is the plan of the agent that started you: you cannot '
           'change it.')
SECTION_NAMED = 'The section {1} of the session\'s plan document, version {0}, the plan of the agent that started you'


def placeholder() -> str:
    """What a call of the placeholder says (`write_plan` outside an agent's run)."""
    return f'{NAME} is a tool of an agent\'s run alone; it cannot be called here.'


def changed(args: dict, seen: Callable[[dict], bool] = lambda _newest: True) -> Callable[[Optional[dict]], str]:
    """What makes the next version's text of the newest one (`RunStore.write_plan_document`'s `make`) by a call's
    arguments. ToolError, in words a model reads, from it or from what it gives, for a call that does not fit; and `own_plan.Unseen` from what it gives where the
    call would take the place of a version the agent was not given whole (`seen`) and does not say that it begins a new plan (`new`)."""
    whole, passage, new_plan = 'content' in args, 'old_text' in args or 'new_text' in args, args.get('new') is True
    if whole == passage or passage and (new_plan or not ('old_text' in args and 'new_text' in args)):
        raise ToolError(FORMS)
    content, old, new = (cleaned(args.get(name, '')) for name in ('content', 'old_text', 'new_text'))
    if passage and not old:
        raise ToolError('old_text is empty: give the exact passage to replace.')
    if passage and old == new:
        raise ToolError('old_text and new_text are the same, so nothing would change.')

    def made(newest: Optional[dict]) -> str:
        if passage and newest is None:
            raise ToolError(NONE_YET)
        text = replaced(newest['text'], old, new, MISSING, TWICE) if newest is not None and passage else content
        if newest is not None and not passage and not new_plan and text != newest['text'] and not seen(newest):
            raise own_plan.Unseen(newest['version'], newest['text'])
        if text.strip():
            return text
        if passage:
            raise ToolError(EMPTY)
        if newest is None:
            raise ToolError(NONE_TO_CLEAR)
        return ''
    return made


class WritePlan(Tool):
    """`write_plan`: the placeholder with no context, the live tool with the context of the agent whose loop it is in;
    a sub-agent's is withheld from it, and refuses its call."""
    name = NAME
    description = DESCRIPTION
    input_schema = INPUT
    read_only = True
    unasked = True
    as_written = True
    in_turn = True

    def __init__(self, context: Any = None):
        self.context = context
        self.title = write_plan_title()
        self.withheld = context is not None and owners.of(context) is not None

    def _refusal(self) -> Optional[str]:
        return placeholder() if self.context is None else PARENTS if self.withheld else None

    def risk(self, args, ctx: ToolContext):
        refusal = self._refusal()
        if refusal is not None:
            raise ToolError(refusal)
        return READ

    def run(self, args, ctx: ToolContext, cancel) -> ToolResult:
        facts: dict = {PLAN: True}
        refusal = self._refusal()
        if refusal is not None:
            return ToolResult(error=refusal, facts=facts)
        looks = own_plan.seen_by(ctx)
        texts: list = []
        was: Optional[dict] = None

        def seen(newest: dict) -> bool:
            return own_plan.has(looks, own_plan.SESSION, newest['version'], newest['text'])
        try:
            make = changed(args, seen)

            def kept(newest: Optional[dict]) -> str:
                nonlocal was
                was = newest
                texts.append(make(newest))
                return texts[-1]
            row, written = self.context.write_plan_document(kept)
        except ToolError as exc:
            return ToolResult(error=str(exc), facts=facts)
        except own_plan.Unseen as exc:
            words, held = own_plan.document_unseen(self.context, ctx, exc)
            return ToolResult(error=words, facts={**facts, **held})
        except DocumentTooLarge as exc:
            return ToolResult(error=f'The plan document would be {exc.size} bytes long; it may have at most '
                                    f'{MOST_DOCUMENT_BYTES}. Nothing was written: make it shorter.', facts=facts)
        before, text = was['text'] if was is not None else '', texts[-1]
        gave = own_plan.wrote(own_plan.SESSION, row['version'], text, was['version'] if was is not None else None, before, 'content' in args)
        own_plan.keep(ctx, gave)
        facts[PLAN_GIVEN] = gave
        if written:
            unread = was is not None and 'content' in args and text != before and not seen(was)
            self.context.emit(ev.activity_snapshot(TYPE, TYPE, {
                'version': row['version'], 'size': row['size'], 'title': title_of(text), 'callId': ctx.call_id,
                **({'replaces': was['version']} if was is not None and unread else {})}))
        if not row['size']:
            return ToolResult(summary=CLEARED, facts=facts)
        check = getattr(self.context, 'check_diagram', None)
        named, others = getattr(self.context, 'named_diagrams', None), getattr(self.context, 'project_diagram_names', list)
        faults = diagram_faults.words(
            text, before, check, MEND, cancel,
            named=(lambda: [*(row['name'] for row in named()), *others()]) if named is not None else None) if check is not None else ''
        return ToolResult(summary='\n\n'.join(part for part in (KEPT.format(row['version']), faults) if part), facts=facts)


def keep_answer(context: Any, text: str, unread: bool = False) -> Optional[int]:
    """A planning run's answer kept as the next version of the session's plan document, where its model wrote none
    (WP-331, `agent.plan_first`): its number, or None for an answer that says nothing. Cut to the bound, never refused.
    Its activity has no call and says where it is from (`from`: `ANSWER`), so that nobody reads that the model wrote it; and, where the agent had not been given all of
    the document it takes the place of (`unread`), which version that is (`replaces`)."""
    text = fitted_document(text)
    if not text.strip():
        return None
    was: list = []

    def made(newest: Optional[dict]) -> str:
        was[:] = [newest['version']] if newest is not None else []
        return text
    row, written = context.write_plan_document(made)
    if written:
        context.emit(ev.activity_snapshot(TYPE, TYPE, {'version': row['version'], 'size': row['size'],
                                                       'title': title_of(text), 'callId': None, 'from': ANSWER,
                                                       **({'replaces': was[0]} if unread and was else {})}))
    return row['version']


def answer_gave(history, document: Optional[dict]) -> Optional[dict]:
    """What the answer a plan's question is asked about gave of the document `document`, the version of it that was approved or sent back (`own_plan.whole`): all of it where that
    was kept from the answer (`keep_answer`), by the run's log `history`; else None, since then a call wrote it, whose result says so."""
    if document is None:
        return None
    wrote = next((event['content'] for _sequence, event in reversed(history)
                  if event.get('type') == ev.ACTIVITY_SNAPSHOT and event.get('activityType') == TYPE and owners.mine(event)
                  and isinstance(event.get('content'), dict) and event['content'].get('version') == document['version']), None)
    return own_plan.whole(own_plan.SESSION, document['version'], document['text']) if (wrote or {}).get('from') == ANSWER else None


def approval_words(version: int, approval: Optional[dict]) -> str:
    """What a note says of the person's approval (`run_store.plan_approval`'s mark) beside the version it gives; '' where
    none was given, or it names no version."""
    approved = approval.get('version') if isinstance(approval, dict) else None
    if approved is None:
        return ''
    return APPROVED if approved == version else APPROVED_OTHER.format(approved)


def noted(value: Optional[dict], document: dict, given: Any, last: str = '') -> dict:
    """An `events.PLAN_GIVEN`'s value with the document `document` (a row of the store) after what it gives already
    (`value`, the checklist's; None for none): what the note has of it (`given`, an `own_note.Given`), and `last` after that, at the end of its `content`. Beside the document's
    version, title and place there, how it is given (`sent`), where it is not whole, and what a line rests on (`restsOn`); and among what the note gives, what that gives."""
    before = f'{value["content"]}\n\n' if value is not None else ''
    facts: dict = {'version': document['version'], 'title': title_of(document['text']), 'start': len(before)}
    if given.sent is not None:
        facts['sent'] = given.sent
    if given.rests:
        facts['restsOn'] = list(given.rests)
    gave = [*(value or {}).get(PLAN_GIVEN, ()), *([given.facts] if given.facts is not None else [])]
    return {**(value or {}), 'document': facts, **({PLAN_GIVEN: gave} if gave else {}), 'content': before + given.words + (f'\n\n{last}' if last else '')}


def finished(value: Optional[dict], document: dict, held: str, approval: Optional[dict], last: str) -> dict:
    """The same for a document whose checklist is completed: one line with its title and `held`, the words that name its handle; and `last`."""
    before = f'{value["content"]}\n\n' if value is not None else ''
    version, title = document['version'], title_of(document['text'])
    words = FINISHED.format(version, approval_words(version, approval), title, held) + (f' {last}' if last else '')
    return {**(value or {}), 'document': {'version': version, 'title': title, 'start': len(before), 'finished': True}, 'content': before + words}


def words_in(value: dict) -> Optional[dict]:
    """The document an `events.PLAN_GIVEN`'s value gives, as a summary's record keeps it with the same words; None for
    none."""
    facts = value.get('document')
    if not isinstance(facts, dict):
        return None
    return {'version': facts['version'], 'title': facts['title'], 'content': value['content'][facts['start']:facts.get('end')]}


def kept(document: dict, words: str, sent: Optional[str] = None) -> dict:
    """The document `document` as a summary's record keeps it (`agent.summary`), with its `words`, which begin with `SUMMARISED` or `SUMMARISED_NAMED`, and how they give it where that is not
    whole (`sent`, as in a note's)."""
    return {'version': document['version'], 'title': title_of(document['text']), 'content': words, **({'sent': sent} if sent is not None else {})}


def newest(history, through: int) -> Optional[dict]:
    """The content of the newest activity of a version the run's first agent wrote in a run's log (`history`, (sequence,
    event)), at or before the sequence `through`; its `size` is 0 where that cleared the document. None for none."""
    return next((event['content'] for sequence, event in reversed(history)
                 if sequence <= through and event.get('type') == ev.ACTIVITY_SNAPSHOT and event.get('activityType') == TYPE
                 and owners.mine(event) and isinstance(event.get('content'), dict)), None)


def document_tools() -> list:
    """The placeholder, to register under `tools.registry.AGENTS`."""
    return [WritePlan()]


__all__ = ['ANSWER', 'APPROVED', 'APPROVED_OTHER', 'CLEARED', 'DESCRIPTION', 'EMPTY', 'FINISHED', 'FORMS', 'GIVEN', 'INPUT',
           'KEPT', 'MEND', 'MISSING', 'NAME', 'NAMED', 'NONE_TO_CLEAR', 'NONE_YET', 'NOT_THIS', 'PARENTS', 'SECTION', 'SECTION_NAMED', 'STARTED', 'STARTED_NAMED', 'SUMMARISED',
           'SUMMARISED_NAMED', 'TITLE_CHARS', 'TWICE', 'TYPE', 'WritePlan', 'answer_gave', 'approval_words', 'changed', 'document_tools', 'finished', 'keep_answer', 'kept',
           'newest', 'noted', 'placeholder', 'title_of', 'words_in']
