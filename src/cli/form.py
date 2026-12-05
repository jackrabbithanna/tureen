"""An outside MCP server's question on the terminal (step 6, WP-159): the form a `tureen:elicitation` interrupt
carries (`tools.questions`), each field asked for in turn and its line read as the field's kind says. The approver
asks (`approver.Terminal`); this module says what each field is, and reads what was typed into the value the form
wants. Everything from the server (titles, descriptions, choices, defaults) is cleaned and kept to one line by the
approver's rules (`approver.one_line`)."""
from gettext import gettext as _
import math
from typing import Any

# A field left empty: Enter alone on a field that is not required, with no default.
SKIP = object()
TRUE_WORDS = ('y', 'yes', 'true', '1')
FALSE_WORDS = ('n', 'no', 'false', '0')


def choices(field: dict) -> list:
    """A choice field's choices: (value, title), in the server's order; [] for any other field."""
    if field.get('type') == 'array':
        items = field.get('items') or {}
        if 'anyOf' in items:
            return [(each['const'], each.get('title') or each['const']) for each in items['anyOf']]
        return [(value, value) for value in items.get('enum') or ()]
    if 'oneOf' in field:
        return [(each['const'], each.get('title') or each['const']) for each in field['oneOf']]
    if 'enum' in field:
        names = field.get('enumNames') or field['enum']
        return list(zip(field['enum'], names))
    return []


def kind_words(field: dict) -> str:
    """What a field takes, in words."""
    kind = field.get('type')
    if kind == 'array':
        return _('any of the choices, by number, separated by commas')
    if choices(field):
        return _('one of the choices, by number')
    if kind == 'integer':
        return _('a whole number')
    if kind == 'number':
        return _('a number')
    if kind == 'boolean':
        return _('yes or no')
    if field.get('format'):
        return _('text ({0})').format(field['format'])
    return _('text')


def value_of(text: str, field: dict, required: bool) -> tuple:
    """(the value `text` gives the field, None), `SKIP` for a field left out; or (None, why not, in words)."""
    text = text.strip()
    if not text:
        if 'default' in field:
            return field['default'], None
        return (None, _('This field is required.')) if required else (SKIP, None)
    kind = field.get('type')
    offered = choices(field)
    if offered:
        picked = []
        for part in text.split(',') if kind == 'array' else [text]:
            part = part.strip()
            if part.isdigit() and 1 <= int(part) <= len(offered):
                picked.append(offered[int(part) - 1][0])
            elif part in [value for value, _title in offered]:
                picked.append(part)
            else:
                return None, _('Choose by the numbers shown.')
        return (picked if kind == 'array' else picked[0]), None
    if kind == 'boolean':
        if text.lower() in TRUE_WORDS:
            return True, None
        if text.lower() in FALSE_WORDS:
            return False, None
        return None, _('Answer yes or no.')
    if kind in ('integer', 'number'):
        try:
            number: Any = int(text) if kind == 'integer' else float(text)
        except ValueError:
            return None, _('That is not a whole number.') if kind == 'integer' else _('That is not a number.')
        if not math.isfinite(number):
            return None, _('That is not a number.')
        return number, None
    return text, None


__all__ = ['SKIP', 'choices', 'kind_words', 'value_of']
