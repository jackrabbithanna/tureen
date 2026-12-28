"""Named diagrams (step 20, WP-401): a Mermaid diagram an agent draws under a name, whose versions the person compares; and
`draw_diagram`, the tool of an agent's loop's own that writes, reads and removes one. No widgets.

**A diagram** is the session's, kept in Tureen's store with every version (`diagram_store`, its bounds there), by the rules of
the plan document (`agent.plan_document`): numbered, kept with the run that wrote it, superseded with that run's turn.
`sessions/diagrams` and `sessions/diagram` give them.

**The tool is the loop's own,** placed as `write_plan` is: a placeholder under the source `agents`, whose call ends in words
(`placeholder`), and the live one put in its place each stretch (`agent.loop`), under the plan's one switch
(`presets.with_document`). Unlike `write_plan` a sub-agent has it too: what it draws is its parent's session's, kept with its
id and name (`agent.owner`). A recipe's run and a chat have none.

**Its call** has a `name` and one of three forms (`asked`): `source`, the whole diagram, with a `title` where it is new; `old_text`
and `new_text`, one passage of the newest version replaced, found exactly once (`plan.replaced`); or nothing more, which reads:
the title, the version's number and the source, or its first part and a handle to the whole where one result has no room for it.
An empty `source` removes the diagram: a version with no source is kept, and the name is free. What fits no form, or a bound, is
the call's error, in words, and nothing is written. The text is cleaned as outside text (`plan.cleaned`). The calls of one reply run one after another (`Tool.in_turn`).

**The version is kept whether or not it can be drawn**; a fault is said after its number (`diagram_faults.of_one`). The same
source and title written again in one run make no version, and read the same.

**Written as an activity** of the type `namedDiagram`, one id for each name, so that each stands in place of the one before:
`{name, title, version, size, callId}`, and `by`, `{id, name?}`, where a sub-agent drew it; never the source.

**Never asked about, never counted,** as `update_plan` is (`Tool.unasked`, the fact `tools.types.PLAN`): it runs while the run
plans, and a deny rule refuses it.

**A later run is told** which diagrams there are, not their sources (`noted`): a paragraph at the end of its
`events.PLAN_GIVEN`, whose `diagrams` lists them. A summary's record keeps the same words (`kept`)."""
import re
from typing import Any, Callable, List, Optional

from ..engine import events as ev
from ..diagram_store import MOST_BYTES, MOST_CHARACTERS, MOST_DIAGRAMS, SourceTooLong, TooManyDiagrams
from ..run_words import NAMED_DIAGRAM, TITLE_CHARS, draw_diagram_title
from ..tools.types import PLAN, READ, Tool, ToolContext, ToolError, ToolResult, how_to_read, result_bytes
from . import diagram_faults, owner as owners
from .plan import cleaned, replaced
from .presets import DRAW_DIAGRAM

NAME = DRAW_DIAGRAM
# The activity's type (`run_words.NAMED_DIAGRAM`); its id is `diagram-<the name>`.
TYPE = NAMED_DIAGRAM
NAME_MOST = 64
# What is kept free of one result for the words around a source that is cut, in bytes.
AROUND = 1024
_NAME = re.compile(r'[a-z][a-z0-9-]*')
# Words a model reads, in English.
DESCRIPTION = ('Draw a Mermaid diagram under a name. Use it for a diagram that will be revised over the work: each version is '
               'kept, for the person to compare. A diagram used once goes in a fenced mermaid block instead. Three forms: '
               'name and source, with a title for a new one, write it whole; name, old_text and new_text replace one passage '
               'of its newest version; name alone reads it. An empty source removes it. The plan document shows it by its '
               'name: a fenced block of the language diagram whose one line is the name.')
INPUT = {
    'type': 'object',
    'properties': {
        'name': {'type': 'string', 'description': f'Lower-case letters, digits and hyphens, at most {NAME_MOST}, beginning '
                                                  'with a letter, such as request-flow.'},
        'source': {'type': 'string', 'description': 'The whole diagram in Mermaid, without a fence; empty removes it.'},
        'title': {'type': 'string', 'description': 'One line the person reads. It stays as it was unless given.'},
        'old_text': {'type': 'string', 'description': 'One exact passage of the newest version, found in it once.'},
        'new_text': {'type': 'string', 'description': 'What takes its place.'}},
    'required': ['name'],
    'additionalProperties': False,
}
KEPT = 'Diagram {0} is kept as version {1}.'
REMOVED = 'Diagram {0} is removed.'
READ_OUT = 'Diagram {0}, version {1}, "{2}":'
MEND = 'Mend it with old_text and new_text.'
NAME_FORM = ('A diagram\'s name has only lower-case letters, digits and hyphens, begins with a letter and is at most '
             f'{NAME_MOST} characters long, such as request-flow.')
FORMS = ('Give name with source, the whole diagram, and with title where it is new; or name with old_text and new_text, one '
         'passage to replace; or name alone, to read it.')
NO_TITLE = 'Diagram {0} is new, so give its title too: one line the person reads. Nothing was written.'
NONE = 'There is no diagram named {0}. {1}'
NAMED = 'The session\'s diagrams are: {0}.'
NONE_AT_ALL = 'The session has no named diagram.'
EMPTY = 'The diagram would be empty, so nothing was written. To remove it, give an empty source.'
TOO_LONG = (f'The source would be {{0}} characters and {{1}} bytes long; it may have at most {MOST_CHARACTERS} characters and '
            f'{MOST_BYTES} bytes. Nothing was written: make it shorter.')
TOO_MANY = (f'The session has {MOST_DIAGRAMS} named diagrams, the most it may have, so nothing was written. Revise one of them, or '
            'remove one with an empty source.')
MISSING = ('old_text was not found in the diagram. Copy it exactly from the newest version, every space and line break '
           'included, with more of the lines around it, or give the whole diagram as source. The name alone reads it.')
TWICE = ('old_text appears {0} times in the diagram (at lines {1}), and it must appear exactly once. Add more of the lines '
         'around the place to old_text, and the same lines to new_text.')
# What a later run, and a run whose earlier work was summarised, is told of the session's diagrams, a line for each after it.
GIVEN = ('The session has these named diagrams. To revise one, read it first with draw_diagram and its name alone:')
LISTED = '- {0}, version {1}: {2}'


def placeholder() -> str:
    """What a call of the placeholder says (`draw_diagram` outside an agent's run)."""
    return f'{NAME} is a tool of an agent\'s run alone; it cannot be called here.'


def activity_id(name: str) -> str:
    return f'diagram-{name}'


def is_name(name: Any) -> bool:
    """Whether a value has the form of a diagram's name."""
    return isinstance(name, str) and len(name) <= NAME_MOST and _NAME.fullmatch(name) is not None


def title_line(text: str) -> str:
    """A title as it is kept: one line, cleaned, cut to `TITLE_CHARS` characters."""
    said = ' '.join(cleaned(text).split())
    return said if len(said) <= TITLE_CHARS else said[:TITLE_CHARS - 1].rstrip() + '…'


def asked(args: dict, none: Callable[[], str]) -> Optional[Callable[[Optional[dict]], tuple]]:
    """What makes the next version's (title, source) of the newest one (`NamedDiagramDatabase.write`'s `make`) by a call's
    arguments; None for the form that reads. `none()` gives the words for a name the session does not have. ToolError, in words a
    model reads, from it or from what it gives, for a call that does not fit."""
    if not is_name(args.get('name')):
        raise ToolError(NAME_FORM)
    whole, passage, titled = 'source' in args, 'old_text' in args or 'new_text' in args, 'title' in args
    if not whole and not passage and not titled:
        return None
    if whole == passage or passage and (titled or not ('old_text' in args and 'new_text' in args)):
        raise ToolError(FORMS)
    source, old, new = (cleaned(args.get(key, '')) for key in ('source', 'old_text', 'new_text'))
    title = title_line(args.get('title', ''))
    if passage and not old:
        raise ToolError('old_text is empty: give the exact passage to replace.')
    if passage and old == new:
        raise ToolError('old_text and new_text are the same, so nothing would change.')

    def made(newest: Optional[dict]) -> tuple:
        if passage:
            if newest is None:
                raise ToolError(none())
            text = replaced(newest['source'], old, new, MISSING, TWICE)
            if not text.strip():
                raise ToolError(EMPTY)
            return newest['title'], text
        if newest is None:
            if not source.strip():
                raise ToolError(none())
            if not title:
                raise ToolError(NO_TITLE.format(args['name']))
            return title, source
        return (title or newest['title'], source) if source.strip() else (newest['title'], '')
    return made


class DrawDiagram(Tool):
    """`draw_diagram`: the placeholder with no context, the live tool with the context of the agent whose loop it is in, the
    run's first or a sub-agent."""
    name = NAME
    description = DESCRIPTION
    input_schema = INPUT
    read_only = True
    unasked = True
    as_written = True
    in_turn = True

    def __init__(self, context: Any = None):
        self.context = context
        self.title = draw_diagram_title()

    def risk(self, args, ctx: ToolContext):
        if self.context is None:
            raise ToolError(placeholder())
        return READ

    def _none(self, name: str) -> str:
        """The words for a name the session does not have, with those it has."""
        names = sorted(row['name'] for row in self.context.named_diagrams())
        return NONE.format(name, NAMED.format(', '.join(names)) if names else NONE_AT_ALL)

    def run(self, args, ctx: ToolContext, cancel) -> ToolResult:
        facts = {PLAN: True}
        if self.context is None:
            return ToolResult(error=placeholder(), facts=facts)
        name = args.get('name', '')
        kept: list = []
        try:
            # Read before the write's transaction, which its words would otherwise be asked within.
            none = self._none(name) if is_name(name) and self.context.named_diagram(name) is None else NONE.format(name, '')
            make = asked(args, lambda: none.rstrip())
            if make is None:
                return self._read(name, none, facts, ctx)

            def write(newest: Optional[dict]) -> tuple:
                kept.append(make(newest))
                return kept[-1]
            who = owners.of(self.context), owners.name_of(self.context)
            row, written = self.context.write_diagram(name, write, *who)
        except ToolError as exc:
            return ToolResult(error=str(exc), facts=facts)
        except SourceTooLong as exc:
            return ToolResult(error=TOO_LONG.format(exc.characters, exc.size), facts=facts)
        except TooManyDiagrams:
            return ToolResult(error=TOO_MANY, facts=facts)
        if written:
            by = {'by': {'id': who[0], **({'name': who[1]} if who[1] else {})}} if who[0] is not None else {}
            self.context.emit(ev.activity_snapshot(activity_id(name), TYPE, {
                'name': name, 'title': row['title'], 'version': row['version'], 'size': row['size'],
                'callId': ctx.call_id, **by}))
        if not row['size']:
            return ToolResult(summary=REMOVED.format(name), facts=facts)
        fault = diagram_faults.of_one(kept[-1][1], self.context.check_diagram, MEND, cancel)
        return ToolResult(summary='\n\n'.join(part for part in (KEPT.format(name, row['version']), fault) if part), facts=facts)

    def _read(self, name: str, none: str, facts: dict, ctx: ToolContext) -> ToolResult:
        found = self.context.named_diagram(name)
        if found is None:
            return ToolResult(error=none.rstrip(), facts=facts)
        source, handle = found['source'], None
        head = READ_OUT.format(name, found['version'], found['title'])
        room = max(result_bytes(ctx) - AROUND, AROUND)
        if len(source.encode('utf-8')) > room and ctx.store_artifact is not None:
            from ..tools.tureen import page_cut  # asked for here: it loads what the loop has no other need of
            handle = ctx.store_artifact('text', text=source)
            cut = page_cut(source, len(source), room)
            source = (f'{cut}\n… (cut here, after {len(cut)} of {len(source)} characters; the whole is {handle}) '
                      f'{how_to_read(handle, ctx, offset=len(cut))}')
        return ToolResult(artifact=handle, summary=f'{head}\n\n{source}', facts=facts)


def listed_words(diagrams: List[dict]) -> str:
    """The paragraph that says which diagrams the session has (`diagrams`, rows of the store)."""
    return '\n'.join([GIVEN, *(LISTED.format(row['name'], row['version'], row['title']) for row in diagrams)])


def _facts(diagrams: List[dict]) -> list:
    return [{key: row[key] for key in ('name', 'title', 'version')} for row in diagrams]


def noted(value: Optional[dict], diagrams: List[dict]) -> Optional[dict]:
    """A later run's `events.PLAN_GIVEN`'s value with the session's `diagrams` after what it gives already (`value`; None for
    nothing): their facts, and their words at the end of its `content`. As it was for no diagram."""
    if not diagrams:
        return value
    made = dict(value or {})
    if 'document' in made:
        made['document'] = {**made['document'], 'end': len(made['content'])}
    before = f'{made["content"]}\n\n' if made else ''
    return {**made, 'diagrams': _facts(diagrams), 'content': before + listed_words(diagrams)}


def kept(diagrams: List[dict]) -> Optional[dict]:
    """The session's diagrams as a summary's record keeps them; None for none."""
    return {'diagrams': _facts(diagrams), 'content': listed_words(diagrams)} if diagrams else None


def diagram_tools() -> list:
    """The placeholder, to register under `tools.registry.AGENTS`."""
    return [DrawDiagram()]


__all__ = ['DESCRIPTION', 'DrawDiagram', 'EMPTY', 'FORMS', 'GIVEN', 'INPUT', 'KEPT', 'LISTED', 'MEND', 'MISSING', 'NAME',
           'NAMED', 'NAME_FORM', 'NONE', 'NONE_AT_ALL', 'NO_TITLE', 'READ_OUT', 'REMOVED', 'TOO_LONG', 'TOO_MANY', 'TWICE',
           'TYPE', 'activity_id', 'asked', 'diagram_tools', 'is_name', 'kept', 'listed_words', 'noted', 'placeholder',
           'title_line']
