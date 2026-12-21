"""A question of the agent's to the person (step 12, WP-290, points 48 and 52): `ask_user`, a tool of an agent's loop's
own, by which the orchestrator asks one to four questions, each with two to four options, and the person picks one or
writes an answer of their own. No widgets.

**The tool is the loop's own,** placed as `update_plan` is (`agent.plan`): a placeholder registered under the source
`agents` (`tools.registry.AGENTS`), never offered to an outside MCP client, whose call (`tureen tools call ask_user`)
ends in words; and the live one (`AskUser` with the run's context), put in its place each stretch by the loop for the
run's first agent alone (`agent.loop`): a sub-agent never has it (it says what it needs in its answer, and its parent
asks), nor a recipe's run, nor a chat. It is on in a new session (`presets.Preset.own`).

**Its input** (`checked`): `questions`, one to `MOST_QUESTIONS`, each `{question, options, recommended?}`: `question`
1 to `QUESTION_CHARS` characters once stripped; `options`, `FEWEST_OPTIONS` to `MOST_OPTIONS`, each `{label,
description}`, a label 1 to `LABEL_CHARS` characters and no two alike in a question, a description 1 to
`DESCRIPTION_CHARS`; `recommended`, the label of one of them. Held by these words and not by the schema's validator,
as the plan's bounds are; what does not fit is the call's error, in words that say which bound, and nothing is asked.

**The run stops on one question for the call:** the tool gives back `types.Asking` (`question`): a `tureen:question` of
the executor's that names the call (`tools.executor`), its facts under `KEY` (`{questions: [{question, options,
recommended?}]}`, the recommended option by its index), its answer `{answers: [{label} or {words}]}`, one for each
question in order (`response_schema`). Nothing is held: the next stretch runs the call again with the answer
(`ToolContext.reply`), from the log alone. **Never asked about itself** (`Tool.unasked`) and **not counted toward
Maximum tool calls** (its result's facts marked `types.ASKED`). While the run plans first it runs: it changes nothing.

**The result** the model reads (`result`): answered, `ANSWERED` and `{answers: [{question, picked} or {question,
written}]}`; with nobody to ask, no answer in `approval.wait_seconds`, or the question closed without one, why
(`NOBODY_WORDS`, `LATE_WORDS`, `UNANSWERED_WORDS`), `TAKE` and `{answers: [{question, take}]}`, the option to take for
each: the one it recommended, else the first. Stop on the card stops the run."""
from gettext import gettext as _, ngettext
from typing import Any, Optional

from ..engine import events as ev
from ..tools.types import ASKED, READ, Asking, Tool, ToolContext, ToolError, ToolResult
from .plan import cleaned
from .plan_first import LATE, NOBODY, missing
from .presets import ASK

NAME = ASK
# Tureen's member on the question, under which its facts are kept.
KEY = 'askUser'
MOST_QUESTIONS = 4
FEWEST_OPTIONS, MOST_OPTIONS = 2, 4
QUESTION_CHARS = 300
LABEL_CHARS = 60
DESCRIPTION_CHARS = 200
# The most characters of an answer of the person's own words.
WORDS_CHARS = 2000
# Words a model reads, in English: the description as the design gives it (point 52); the rest proposed by the
# builder (WP-290).
DESCRIPTION = ('Ask the person one to four questions when a choice is theirs to make and reading cannot answer it. Give '
               'each two to four options, each a few words and a line on what follows from it, and mark the one you '
               'recommend. The person picks one or writes an answer of their own. If nobody answers, take the option '
               'you recommended and say in your answer that you did.')
ANSWERED = 'The person answered.'
NOBODY_WORDS = 'Nobody could be asked.'
LATE_WORDS = 'Nobody answered in time.'
UNANSWERED_WORDS = 'The question was closed without an answer.'
TAKE = ('Take the option you recommended for each question, or the first where you recommended none, and say in your '
        'answer that you did.')
INPUT = {
    'type': 'object',
    'properties': {
        'questions': {
            'type': 'array', 'description': 'One to four questions.',
            'items': {
                'type': 'object',
                'properties': {
                    'question': {'type': 'string', 'description': 'The question, whole.'},
                    'options': {
                        'type': 'array', 'description': 'Two to four options.',
                        'items': {'type': 'object',
                                  'properties': {'label': {'type': 'string', 'description': 'The option, in a few words.'},
                                                 'description': {'type': 'string',
                                                                 'description': 'A line on what follows from it.'}},
                                  'required': ['label', 'description'], 'additionalProperties': False}},
                    'recommended': {'type': 'string', 'description': 'The label of the option you recommend.'}},
                'required': ['question', 'options'], 'additionalProperties': False}}},
    'required': ['questions'],
    'additionalProperties': False,
}


def placeholder() -> str:
    """What a call of the placeholder says (`ask_user` outside an agent's run)."""
    return f'{NAME} is a tool of an agent\'s run alone; it cannot be called here.'


def _text(value: Any, what: str, most: int) -> str:
    """`value` stripped and cleaned: ToolError, in words, where it is no text, empty or over `most` characters."""
    if not isinstance(value, str) or not value.strip():
        raise ToolError(f'{what} has no text.')
    if len(value.strip()) > most:
        raise ToolError(f'{what} is {len(value.strip())} characters long; it may have at most {most}.')
    return cleaned(value.strip())


def checked(args: dict) -> list:
    """The questions of a call's arguments as the question keeps them (see the module), `recommended` the index of
    the option recommended, left out where none is: ToolError, in words that say which bound, for one that does not
    fit."""
    given = args.get('questions')
    if not isinstance(given, list) or not given:
        raise ToolError(f'questions is a list of one to {MOST_QUESTIONS} questions.')
    if len(given) > MOST_QUESTIONS:
        raise ToolError(f'There are {len(given)} questions; ask at most {MOST_QUESTIONS}.')
    made = []
    for number, asked in enumerate(given, 1):
        asked = asked if isinstance(asked, dict) else {}
        text = _text(asked.get('question'), f'Question {number}', QUESTION_CHARS)
        options = asked.get('options')
        if not isinstance(options, list) or not FEWEST_OPTIONS <= len(options) <= MOST_OPTIONS:
            count = len(options) if isinstance(options, list) else 0
            raise ToolError(f'Question {number} has {count} option{"" if count == 1 else "s"}; give it '
                            f'{FEWEST_OPTIONS} to {MOST_OPTIONS}.')
        shown: list = []
        for place, option in enumerate(options, 1):
            option = option if isinstance(option, dict) else {}
            what = f'option {place} of question {number}'
            label = _text(option.get('label'), f'The label of {what}', LABEL_CHARS)
            if any(each['label'] == label for each in shown):
                raise ToolError(f'Question {number} has two options labelled {label!r}; give each its own label.')
            shown.append({'label': label,
                          'description': _text(option.get('description'), f'The description of {what}',
                                               DESCRIPTION_CHARS)})
        made_one: dict = {'question': text, 'options': shown}
        recommended = asked.get('recommended')
        if recommended is not None:
            named = cleaned(recommended.strip()) if isinstance(recommended, str) else None
            index = next((place for place, each in enumerate(shown) if each['label'] == named), None)
            if index is None:
                raise ToolError(f'Question {number} recommends {recommended!r}, which is not the label of one of its '
                                'options.')
            made_one['recommended'] = index
        made.append(made_one)
    return made


def response_schema(questions: list) -> dict:
    """The answer's schema: `answers`, one for each question in order, the label of one of its options (`{label}`) or
    words of the person's own (`{words}`)."""
    def one(asked: dict) -> dict:
        return {'oneOf': [{'type': 'object', 'required': ['label'], 'additionalProperties': False,
                           'properties': {'label': {'enum': [option['label'] for option in asked['options']]}}},
                          {'type': 'object', 'required': ['words'], 'additionalProperties': False,
                           'properties': {'words': {'type': 'string', 'minLength': 1, 'maxLength': WORDS_CHARS}}}]}
    return {'type': 'object', 'required': ['answers'], 'additionalProperties': False,
            'properties': {'answers': {'type': 'array', 'minItems': len(questions), 'maxItems': len(questions),
                                       'prefixItems': [one(asked) for asked in questions], 'items': False}}}


def question(questions: list) -> Asking:
    """What the call gives back the first time it runs: its question (see the module)."""
    count = len(questions)
    message = ngettext('The agent asks a question.', 'The agent asks {0} questions.', count).format(count)
    return Asking(message, response_schema(questions), {KEY: {'questions': questions}})


def asked(item: dict) -> Optional[dict]:
    """The question's facts on an interrupt (`{questions}`), or None for another."""
    ours = (item.get('metadata') or {}).get(ev.TUREEN) or {}
    found = ours.get(KEY)
    return found if isinstance(found, dict) and isinstance(found.get('questions'), list) else None


def answers(questions: list, payload: Any) -> Optional[list]:
    """Each question's answer in a payload that fits (`response_schema`): `{question, picked}` for an option's label,
    `{question, written}` for words of the person's own, stripped; None where the payload is no such answer."""
    given = payload.get('answers') if isinstance(payload, dict) else None
    if not isinstance(given, list) or len(given) != len(questions):
        return None
    made = []
    for asked_one, answer in zip(questions, given):
        answer = answer if isinstance(answer, dict) else {}
        words = answer.get('words')
        if isinstance(words, str) and words.strip():
            made.append({'question': asked_one['question'], 'written': cleaned(words.strip()[:WORDS_CHARS])})
        elif answer.get('label') in [option['label'] for option in asked_one['options']]:
            made.append({'question': asked_one['question'], 'picked': answer['label']})
        else:
            return None
    return made


def taken(asked_one: dict) -> str:
    """The label of the option to take where nobody answered: the one recommended, else the first."""
    index = asked_one.get('recommended')
    options = asked_one['options']
    return options[index if isinstance(index, int) and 0 <= index < len(options) else 0]['label']


def result(questions: list, reply: dict) -> ToolResult:
    """The call's result once it is run again with its answer (`ToolContext.reply`, see the module)."""
    facts = {ASKED: True}
    item, entry = reply.get('asked'), reply.get('entry')
    if item is not None:
        payload = entry.get('payload') if isinstance(entry, dict) and entry.get('status') == ev.RESOLVED else None
        found = answers(questions, payload)
        if found is not None:
            return ToolResult(summary=ANSWERED, structured={'answers': found}, facts=facts)
    why = NOBODY if item is None else missing(item, entry)
    words = NOBODY_WORDS if why == NOBODY else LATE_WORDS if why == LATE else UNANSWERED_WORDS
    return ToolResult(summary=f'{words} {TAKE}',
                      structured={'answers': [{'question': each['question'], 'take': taken(each)}
                                              for each in questions]},
                      facts=facts)


class AskUser(Tool):
    """`ask_user`: the placeholder with no context, the live tool with the run's (see the module)."""
    name = NAME
    description = DESCRIPTION
    input_schema = INPUT
    read_only = True
    unasked = True

    def __init__(self, context: Any = None):
        self.context = context
        self.title = _('Ask a Question')

    def risk(self, args, ctx: ToolContext):
        if self.context is None:
            raise ToolError(placeholder())
        return READ

    def run(self, args, ctx: ToolContext, cancel) -> Any:
        facts = {ASKED: True}
        if self.context is None:
            return ToolResult(error=placeholder(), facts=facts)
        try:
            questions = checked(args)
        except ToolError as exc:
            return ToolResult(error=str(exc), facts=facts)
        if ctx.reply is None:
            return question(questions)
        return result(questions, ctx.reply)


def ask_tools() -> list:
    """The placeholder, to register under `tools.registry.AGENTS`."""
    return [AskUser()]


__all__ = ['ANSWERED', 'AskUser', 'DESCRIPTION', 'DESCRIPTION_CHARS', 'FEWEST_OPTIONS', 'INPUT', 'KEY', 'LABEL_CHARS',
           'LATE_WORDS', 'MOST_OPTIONS', 'MOST_QUESTIONS', 'NAME', 'NOBODY_WORDS', 'QUESTION_CHARS', 'TAKE',
           'UNANSWERED_WORDS', 'WORDS_CHARS', 'answers', 'ask_tools', 'asked', 'checked', 'placeholder', 'question',
           'response_schema', 'result', 'taken']
