"""`tureen decide --state TEXT --question NAME=TYPE[:CHOICES] … [--criteria NAME=TEXT …] [--image FILE …]`: a run
of kind `tool` of `decide` (`approver.run`; the call the person typed, so it is not asked about, on a paid host too).
Its answers are printed one a line, `name: answer`, in the order the questions were given; with `--json`, the run's
events.

A question is `NAME=TYPE`, the type one of `TYPES`: `noul` (yes or no, answered with the probability of yes) and
`box` (a region of an image) take nothing more; `choice` and `score` take their choices after a colon, parted by
commas (`tone=choice:calm,angry`, `urgency=score:low,middle,high`). `--criteria NAME=TEXT` says what is asked of the
question NAME, of any type: the question's `criteria` in the tool's arguments, which the run sends as its
instructions; some hosts refuse a `noul` question without it. The text is all after the first `=`, stripped; it may
hold `=` and `:`. Anything else is bad arguments, said in words, with nothing sent: a question or criteria that do not
read, a question given twice, criteria given twice for one question or for a question no `--question` gives.

**The model:** `--host` and `--model`, or `--role` (`model_options`); with none of them, none is named and the tool
uses its own role, `judge`, and that role's binding. A role with no binding is the tool's error, in its words: the
role is not bound to a model this run may use, and a model is to be named instead (status 1). With `--project`, the
project's model for decisions is named (`in_project`).

**Images** (`--image`, at most `IMAGES`) are read by the command and sent as bytes (`files`), each named in the
arguments as `{"ref": "attachment#k"}`."""
import json
from gettext import gettext as _
from typing import Optional

from . import files, in_project, model_options, options, statuses
from .output import flat

TYPES = ('noul', 'choice', 'score', 'box')
# What a question's type takes after its colon: the choices of `choice`, the levels of `score`.
CHOOSING = ('choice', 'score')
# The most images a call takes (`tools.tureen.IMAGES`), and levels a score has (`tools.tureen.DECIDE`).
IMAGES = 8
LEVELS = 10


def add(commands):
    decide = commands.add_parser('decide', help=_('Ask a decision model questions about a text'),
                                 description=_('Ask a decision model questions about a text, and images if given, '
                                               'and print each answer on a line of its own.'))
    decide.add_argument('--state', required=True, metavar=_('TEXT'), help=_('What the questions are asked about'))
    decide.add_argument('--question', dest='questions', action='append', required=True,
                        metavar=_('NAME=TYPE[:CHOICES]'),
                        help=_('A question: its name and its type, noul, choice, score or box; a choice or a score '
                               'takes its choices after a colon, parted by commas. May be given more than once'))
    decide.add_argument('--criteria', dest='criteria', action='append', default=[], metavar=_('NAME=TEXT'),
                        help=_('What is asked of the question named NAME, of any type; some hosts refuse a noul '
                               'question without it. May be given more than once'))
    decide.add_argument('--image', dest='images', action='append', default=[], metavar=_('FILE'),
                        help=_('An image the questions are also about. May be given more than once'))
    model_options.add(decide)
    in_project.add(decide)
    options.add(decide)
    decide.set_defaults(run=run_decide)


def question(text: str, output) -> Optional[tuple]:
    """(name, the question as `decide` takes it) from `NAME=TYPE[:CHOICES]`; None once what is wrong has been
    said."""
    name, equals, rest = text.partition('=')
    name = name.strip()
    if not equals or not name:
        output.say(_('A question is NAME=TYPE, such as fits=noul or tone=choice:calm,angry, not “{0}”.').format(text))
        return None
    kind, colon, given = rest.partition(':')
    kind = kind.strip()
    if kind not in TYPES:
        output.say(_('A question’s type is noul, choice, score or box, not “{0}”.').format(kind))
        return None
    if kind not in CHOOSING:
        if colon:
            output.say(_('A question of type {0} takes no choices: “{1}”.').format(kind, text))
            return None
        return name, {'type': kind}
    choices = [choice.strip() for choice in given.split(',')] if colon else []
    if not choices or not all(choices):
        output.say(_('A question of type {0} takes its choices after a colon, parted by commas, such as '
                     '{1}={0}:low,high.').format(kind, name))
        return None
    if kind == 'choice':
        return name, {'type': kind, 'options': [{'name': choice} for choice in choices]}
    if len(choices) > LEVELS:
        output.say(_('A score takes at most {0} levels.').format(LEVELS))
        return None
    return name, {'type': kind, 'levels': choices}


def questions(given: list, output) -> Optional[dict]:
    """The questions `--question` gives, by name, in order; None once what is wrong has been said."""
    made: dict = {}
    for text in given:
        found = question(text, output)
        if found is None:
            return None
        if found[0] in made:
            output.say(_('The question {0} is given twice.').format(found[0]))
            return None
        made[found[0]] = found[1]
    return made


def criteria(given: list, asked: dict, output) -> bool:
    """Puts what each `--criteria NAME=TEXT` asks into its question in `asked`, as `criteria`; False once what is
    wrong has been said."""
    named = set()
    for text in given:
        name, equals, words = text.partition('=')
        name, words = name.strip(), words.strip()
        if not equals or not name or not words:
            output.say(_('Criteria are NAME=TEXT, the name of a question and what is asked of it, not “{0}”.')
                       .format(text))
            return False
        if name not in asked:
            output.say(_('No --question gives the question {0} that --criteria names.').format(name))
            return False
        if name in named:
            output.say(_('The criteria of the question {0} are given twice.').format(name))
            return False
        named.add(name)
        asked[name]['criteria'] = words
    return True


def run_decide(arguments, service) -> int:
    output = service.output
    chosen = options.read(arguments, output)
    if chosen is None:
        return statuses.USAGE
    asked = questions(arguments.questions, output)
    if asked is None or not criteria(arguments.criteria, asked, output):
        return statuses.USAGE
    if len(arguments.images) > IMAGES:
        output.say(_('At most {0} images may be given.').format(IMAGES))
        return statuses.USAGE
    images = [files.read(path, output) for path in arguments.images]
    if None in images:
        return statuses.USAGE
    place, project = in_project.read(arguments, service), None
    model = model_options.read(arguments, service, default=False)
    if model is None:
        return statuses.USAGE
    if place is not None:
        given, project = in_project.taken(service, place, 'decision', in_project.named_model(arguments))
        if given.model is not None:
            model = model_options.Chosen(given.model.host_id, given.model.model, host_id=True)
    from ..engine import records as rec
    from . import approver
    given = {'state': arguments.state, 'questions': asked, **model.arguments()}
    if images:
        given['images'] = files.refs(len(images))
    try:
        record = rec.request_record('tool', name='decide', arguments=given, yes=list(chosen.yes) or None)
    except rec.InvalidRecord as error:
        output.say(_('The call cannot be made: {0}').format(error))
        return statuses.USAGE
    try:
        with files.interruptible():
            parts = [rec.text_part('decide'), *files.send(service, images)]
    except files.Interrupted as stopped:
        return 128 + stopped.number
    return approver.run(service, record, parts, chosen, answer=lambda result: answers(result, list(asked)),
                        project=project)


def value_text(answer) -> str:
    """An answer in words: the probability of yes, the choice, the score or the box; or that it was refused, missing
    or did not fit, with what the model gave as compact JSON."""
    if not isinstance(answer, dict):
        return ''
    words = {'refusal': _('refused'), 'missing': _('not answered'), 'invalid': _('not a valid answer')}
    kind = answer.get('type')
    if kind in words:
        extra = answer.get('extra')
        return f'{words[kind]}: {_compact(extra)}' if extra else words[kind]
    value = answer.get('answer')
    if isinstance(value, bool) or value is None:
        return json.dumps(value)
    if isinstance(value, float):
        return f'{value:.2f}'
    if isinstance(value, (dict, list)):
        return _compact(value)
    return str(value)


def _compact(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def answers(result, order: list) -> str:
    """The text printed for a decision's result: a line a question, `name: answer`, the questions asked first in
    their order; each on one line whatever it holds (`flat`), which the runner cleans for a terminal."""
    found = ((result.get('structured') if isinstance(result, dict) else None) or {}).get('answers')
    if not isinstance(found, dict) or not found:
        return ''
    names = [name for name in order if name in found] + [name for name in found if name not in order]
    return ''.join(f'{flat(name)}: {flat(value_text(found[name]))}\n' for name in names)
