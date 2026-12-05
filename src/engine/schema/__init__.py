"""AG-UI 1.0's schema, vendored beside this module, and the check the daemon makes on every event it writes.

Not for a client's receive path: a reader follows AG-UI's tolerant rules, which a strict check would break.
Each validator is built once, for one definition, with the schema's references inlined, and kept. `jsonschema` is
imported at the first check, so that a client, which builds no event, does not load it with `events`.
"""
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

PATH = Path(__file__).with_name('schema.json')
LICENSE = Path(__file__).with_name('LICENSE')


class SchemaViolation(ValueError):
    """A value that AG-UI's schema refuses. `path` is where in the value the fault is."""

    def __init__(self, message, path=(), definition=None):
        super().__init__(message)
        self.path = tuple(path)
        self.definition = definition


class InvalidEvent(SchemaViolation):
    """An event that AG-UI's schema refuses: a fault in whoever built it."""


@lru_cache(maxsize=None)
def schema() -> dict:
    with PATH.open(encoding='utf-8') as file:
        return json.load(file)


@lru_cache(maxsize=None)
def _registry():
    from referencing import Registry, Resource
    from referencing.jsonschema import DRAFT202012
    loaded = schema()
    return Registry().with_resource(loaded['$id'], Resource.from_contents(loaded, default_specification=DRAFT202012))


def _inlined(value, defs, within=()):
    """`value` with each `$ref` to a definition replaced by that definition, so no reference is looked up while
    checking. In draft 2020-12 a `$ref` beside other keywords applies in place, as `allOf` does."""
    if isinstance(value, list):
        return [_inlined(item, defs, within) for item in value]
    if not isinstance(value, dict):
        return value
    rest = {key: _inlined(item, defs, within) for key, item in value.items() if key not in ('$ref', '$anchor')}
    if '$ref' not in value:
        return rest
    if not value['$ref'].startswith('#/$defs/'):
        raise ValueError(f"Only the schema's own definitions are inlined, not {value['$ref']}")
    name = value['$ref'].rsplit('/', 1)[-1]
    if name in within:
        raise ValueError(f'The schema refers to {name} inside itself')
    target = _inlined(defs[name], defs, (*within, name))
    return {**rest, 'allOf': [*rest.get('allOf', ()), target]} if rest else target


@lru_cache(maxsize=None)
def validator(definition: str):
    """A validator for one of the schema's definitions, such as `ToolMessage`, with its references inlined."""
    from jsonschema import Draft202012Validator
    defs = schema()['$defs']
    if definition not in defs:
        raise KeyError(definition)
    return Draft202012Validator(_inlined(defs[definition], defs, (definition,)))


@lru_cache(maxsize=None)
def reference_validator(definition: str):
    """The same check made through the schema's own references: slower, and the one the inlined form must match."""
    from jsonschema import Draft202012Validator
    loaded = schema()
    if definition not in loaded['$defs']:
        raise KeyError(definition)
    return Draft202012Validator({'$ref': f"{loaded['$id']}#/$defs/{definition}"}, registry=_registry())


@lru_cache(maxsize=None)
def event_definitions() -> dict:
    """Each event type's definition, from the members of `Event`."""
    defs = schema()['$defs']
    found = {}
    for member in defs['Event']['oneOf']:
        name = member['$ref'].rsplit('/', 1)[-1]
        found[defs[name]['properties']['type']['const']] = name
    return found


def _where(path):
    return '/'.join(str(step) for step in path) or '(top)'


def validate(value: Any, definition: str, error=SchemaViolation):
    """Check a value against one definition; return it, or raise `error` naming the first fault and its path."""
    from jsonschema.exceptions import best_match
    fault = best_match(validator(definition).iter_errors(value))
    if fault is not None:
        path = tuple(fault.absolute_path)
        raise error(f'{definition} at {_where(path)}: {fault.message}', path, definition)
    return value


def validate_event(event: Any):
    """Check an AG-UI event against the schema's definition for its type; return it, or raise `InvalidEvent`."""
    if not isinstance(event, dict):
        raise InvalidEvent('An AG-UI event is a JSON object', (), 'Event')
    definition = event_definitions().get(event.get('type'))
    if definition is None:
        raise InvalidEvent(f"Event at type: {event.get('type')!r} is not an AG-UI event type", ('type',), 'Event')
    return validate(event, definition, InvalidEvent)
