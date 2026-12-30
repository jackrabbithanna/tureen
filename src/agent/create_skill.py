"""A skill the agent writes (step 13, WP-312): `create_skill`, a tool of an agent's loop's own, by which the orchestrator puts a
skill of its own making into Tureen's library: a name, a description, the body, and text files beside it. No widgets.

**Always asked about, once or no.** Its risk is a write marked `always_ask`, which the policy asks about before any setting,
rule, `--yes` or earlier answer is read, and with nobody to ask refuses; a run that plans first refuses it as any write. The
arguments are its own text (`Tool.as_written`): the card shows them as the log has them, and that is what is installed.

**Who has it.** It is registered as a placeholder under the source `agents` (`tools.registry.AGENTS`), which a typed call
(`tureen tools call create_skill`) reaches and which refuses in words; the loop puts the live one in its place for the run's
first agent, where the run is offered skills and its model calls tools (`agent.loop`). It is in the one default (`presets.AGENT`),
and the person may switch it off. Never a sub-agent's, a recipe's, a chat's or an outside client's, nor in a run of an agent such
a client started, whatever the agent names (`tools.types.NEVER_OUTSIDE`).

**Before the question** (`before_check`) the arguments are checked (`skills.making`) and the skill is unpacked, read and checked
by the engine (`engine.skill_making`), which lets go of it at once. What cannot be installed ends the call as an error in words,
with nothing asked. The question's facts are under `KEY`: what the check found, the files' hash, what it would replace or hide,
bounded; the texts are the arguments'. Where it has scripts the question has one box, `SCRIPTS`, never ticked for the person.

**At a yes** (`run`) it is made again and installed, only where it is what was shown. Nothing of it is ever run here."""
from gettext import gettext as _
from typing import Any, Optional

from ..engine.errors import EngineError
from ..hidden_text import visible_line
from ..run_words import CREATE_SKILL_KEY, SCRIPTS_BOX, create_skill_title
from ..tools.types import WRITE, Preview, Risk, Tool, ToolContext, ToolError, ToolResult
from .presets import CREATE_SKILL

NAME = CREATE_SKILL
# Tureen's member on the question, under which its facts are kept, and its box.
KEY, SCRIPTS = CREATE_SKILL_KEY, SCRIPTS_BOX
# Words a model reads, in English.
DESCRIPTION = (
    'Write a skill into the person\'s library of skills: instructions a later run reads when its task calls for them. Use it '
    'when the person asks for a skill, or agrees to one. The person is shown the whole skill and asked every time; it is '
    'installed only when they say yes. It changes only skills made here, and only with replace: true. The new skill is in the '
    'list of skills from the next run, not this one. What you write is kept as it is: a handle in braces is not replaced.')
INPUT = {
    'type': 'object',
    'properties': {
        'name': {'type': 'string', 'description': 'Lowercase letters, digits and hyphens, at most 64, as in tidy-notes.'},
        'description': {'type': 'string', 'description': 'What the skill does and when to use it, on one line, at most 1,024 '
                                                         'characters: a later run picks the skill by this alone.'},
        'body': {'type': 'string', 'description': 'The instructions, in Markdown. No header: Tureen makes it of the name and '
                                                  'the description.'},
        'files': {
            'type': 'array', 'description': 'Text files beside SKILL.md, at most 32, 256 KiB each and 1 MiB in all.',
            'items': {
                'type': 'object',
                'properties': {
                    'path': {'type': 'string', 'description': 'Inside the skill\'s folder, as in scripts/check.py or '
                                                              'references/format.md.'},
                    'text': {'type': 'string', 'description': 'The whole file.'},
                    'executable': {'type': 'boolean', 'description': 'True for a script that is run by its own path.'}},
                'required': ['path', 'text'], 'additionalProperties': False}},
        'replace': {'type': 'boolean', 'description': 'True to replace a skill of this name that was made in Tureen.'}},
    'required': ['name', 'description', 'body'],
    'additionalProperties': False,
}
DECLINED = 'The person declined.'
# The most of what the check found that the result repeats, and of one line of it.
NOTED_MOST = 10
NOTED_CHARS = 300
NOT_ASKED = 'The question did not show the skill, so it was not installed.'


def placeholder() -> str:
    """What a call of the placeholder says (`create_skill` outside an agent's run)."""
    return f'{NAME} is a tool of an agent\'s run alone; it cannot be called here.'


def boxes(facts: dict) -> tuple:
    """The question's boxes: whether its scripts may run, where it has any."""
    return ({'id': SCRIPTS, 'label': _('Its scripts may run'),
             'detail': _('A run that has loaded this skill may then run them. You can decide this later in the Skill '
                         'Manager.')},) if facts['hasScripts'] else ()


def result_words(name: str, done: dict, shown: dict) -> str:
    """What the model reads of a skill installed (see `done`, one of `skills/install`'s)."""
    from ..skills.words import finding_words, where_words
    skill = done['skill']
    said = [f'The skill {name} is installed in Tureen\'s library, and on. It is in the list of skills from the next run, not this '
            'one.' if skill['on'] else
            f'The skill {name} is installed in Tureen\'s library, and off, as the one it replaced was. Once the person has switched '
            'it on, it is in the list of skills from the next run, not this one.']
    if skill['hasScripts']:
        said.append('Its scripts may run in a run that has loaded it.' if skill['scriptsAllowed'] else
                    'Its scripts may not run: the person did not allow them, and can in the Skill Manager.')
    if shown['findings']:
        said.append('The check noted:')
        for finding in shown['findings'][:NOTED_MOST]:
            line = visible_line('- ' + ': '.join(filter(None, (finding['code'], where_words(finding), finding_words(finding)))))
            said.append(line if len(line) <= NOTED_CHARS else line[:NOTED_CHARS - 1] + '…')
        more = shown['moreFindings'] + max(0, len(shown['findings']) - NOTED_MOST)
        if more:
            said.append(f'- and {more} more')
    return '\n'.join(said)


class CreateSkill(Tool):
    """`create_skill`: the placeholder with no engine, the live tool with the run's (see the module)."""
    name = NAME
    description = DESCRIPTION
    input_schema = INPUT
    as_written = True
    declined = DECLINED

    def __init__(self, engine: Any = None):
        self.engine = engine
        self.title = create_skill_title()

    def before_check(self, args: dict, ctx: ToolContext, cancel: Any) -> None:
        if self.engine is not None and not ctx.planning:
            self._looked(args, ctx)

    def _looked(self, args: dict, ctx: ToolContext) -> Any:
        """What the question shows of the skill, or the ToolError of one that cannot be installed: looked at once a round."""
        shared = ctx.shared if ctx.shared is not None else {}
        key = (NAME, ctx.call_id)
        if key not in shared:
            try:
                shared[key] = self.engine.look_at_made(self._made(args), args.get('replace') is True)
            except (ToolError, EngineError) as exc:
                shared[key] = ToolError(str(exc))
        return shared[key]

    @staticmethod
    def _made(args: dict) -> Any:
        from ..skills import making
        try:
            return making.checked(args)
        except making.NotMade as exc:
            raise ToolError(str(exc)) from None

    def risk(self, args: dict, ctx: ToolContext) -> Risk:
        if self.engine is None:
            raise ToolError(placeholder())
        if ctx.planning:  # refused, whatever it holds
            return Risk(WRITE, always_ask=True)
        looked = self._looked(args, ctx)
        if isinstance(looked, ToolError):
            raise ToolError(str(looked))
        return Risk(WRITE, always_ask=True, carried=looked)

    def preview(self, args: dict, ctx: ToolContext, risk: Risk) -> Optional[Preview]:
        facts = risk.carried
        if not isinstance(facts, dict):
            return None
        return Preview({KEY: facts}, message=_('Install the skill {0}, which the agent wrote, in Tureen’s library?').format(
            visible_line(args['name'])), boxes=boxes(facts))

    def run(self, args: dict, ctx: ToolContext, cancel: Any) -> ToolResult:
        shown = (ctx.answered or {}).get(KEY)
        if self.engine is None or not isinstance(shown, dict):
            return ToolResult(error=placeholder() if self.engine is None else NOT_ASKED)
        try:
            done = self.engine.install_made(self._made(args), shown, ctx.session_id, SCRIPTS in ctx.ticked)
        except (ToolError, EngineError) as exc:
            return ToolResult(error=str(exc))
        words = result_words(args['name'], done, shown)
        return ToolResult(summary=words if 'message' not in done else f'{words}\n{done["message"]}')


def create_tools() -> list:
    """The placeholder, to register under `tools.registry.AGENTS`."""
    return [CreateSkill()]


def listing() -> dict:
    """The tool as an agent's view lists it for a switch of its own."""
    return {'name': NAME, 'title': _('Create skills'),
            'description': _('The agent may write a new skill for your library. You are asked about each one.')}


__all__ = ['CreateSkill', 'DECLINED', 'DESCRIPTION', 'INPUT', 'KEY', 'NAME', 'NOT_ASKED', 'SCRIPTS', 'boxes', 'create_tools',
           'listing', 'placeholder', 'result_words']
