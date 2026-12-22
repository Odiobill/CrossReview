"""Bounded wire requests for the local vault tool.

Search defaults to current scope, adoption to bind=False and read to inspect=False.
Other optional fields remain absent, including generation on an initial search.
"""

from copy import deepcopy
from datetime import date
import re
import unicodedata
from typing import Any

from .contracts import Blocked, Json


def _text(limit: int, *, multiline: bool = False, empty: bool = False) -> Json:
    return {'type': 'string', 'minLength': 0 if empty else 1, 'maxLength': limit,
            'description': f'Maximum {limit} UTF-8 bytes.' + (' Single line.' if not multiline else ''),
            **({} if multiline else {'pattern': r'^[^\r\n\x00-\x1f\x7f\u0085\u2028\u2029]*$'})}


def _object(properties: Json, required: tuple[str, ...] = ()) -> Json:
    return {'type': 'object', 'additionalProperties': False, 'properties': properties,
            'required': list(required)}


_DIGEST = {'type': 'string', 'pattern': '^[0-9a-f]{64}$'}
_COMPONENT = r'[^./\\\x00-\x1f\x7f][^/\\\x00-\x1f\x7f]*'
_COLLECTION = {'type': 'string', 'pattern': rf'^(personal|shared|projects/{_COMPONENT})$'}
_FIELDS = _object({'type': _text(80), 'title': _text(256), 'description': _text(1024),
                   'tags': {'type': 'array', 'maxItems': 16, 'items': _text(64)},
                   'status': {'enum': ['stable', 'draft']},
                   'stale_after': {'type': 'string', 'pattern': r'^\d{4}-\d{2}-\d{2}$'}})
_BODY = _text(128 * 1024, multiline=True, empty=True)
_CREATE_BODY = _text(128 * 1024, multiline=True)
_PROPERTIES = {
    'generation': {'type': 'integer', 'minimum': 0, 'maximum': 2**53 - 1},
    'path': {'type': 'string', 'pattern': r'^/[^\x00]*$'},
    'collection': {'type': 'string', 'pattern': rf'^(current|personal|shared|projects/{_COMPONENT})$'},
    'identity': _DIGEST,
    'listing': {'type': 'boolean'},
    'bind': {'type': 'boolean', 'default': False},
    'query': _text(256),
    'scope': {'type': 'string', 'pattern': rf'^(current|all|personal|shared|projects/{_COMPONENT})$', 'default': 'current'},
    'name': {'type': 'string', 'pattern': rf'^{_COMPONENT}\.md$',
             'description': 'Exact note filename with lowercase .md suffix, for example staging.md.'},
    'inspect': {'type': 'boolean', 'default': False},
    'expected': {'type': 'string', 'pattern': r'^(absent|[0-9a-f]{64})$'},
    'fields': _FIELDS,
    'body': _BODY,
    'edit': _object({'old': _text(128 * 1024, multiline=True), 'new': _BODY}, ('old', 'new')),
    'evidence': _text(1024),
}
# Required and optional wire fields by action (generation is included where required).
_ACTIONS = {
    'status': ((), ()),
    'connect': (('generation', 'path'), ()),
    'disconnect': (('generation',), ()),
    'adopt': (('generation', 'collection', 'identity', 'listing'), ('bind',)),
    'detach': (('generation', 'collection', 'identity'), ()),
    'bind': (('generation', 'collection'), ()),
    'search': (('query',), ('generation', 'scope')),
    'read': (('generation', 'collection', 'name'), ('inspect',)),
    'retire': (('generation', 'collection', 'name', 'expected'), ()),
    'save': (('generation', 'collection', 'name', 'expected', 'fields'), ('body', 'edit', 'evidence')),
}
SCHEMA: Json = _object(dict(_PROPERTIES, action={'enum': list(_ACTIONS)}), ('action',))
def _action_schema(action: str, required: tuple[str, ...], optional: tuple[str, ...]) -> Json:
    properties = {key: _PROPERTIES[key] for key in required + optional}
    properties['action'] = {'enum': [action]}
    if 'collection' in properties and action != 'save':
        properties['collection'] = _COLLECTION
    if action == 'bind':
        properties['collection'] = {'type': 'string', 'pattern': rf'^projects/{_COMPONENT}$'}
    if action == 'retire':
        properties['expected'] = _DIGEST
    schema = _object(properties, ('action',) + required)
    if action == 'save':
        schema['if'] = {'properties': {'expected': {'enum': ['absent']}}}
        schema['then'] = {'required': ['body', 'evidence'], 'not': {'required': ['edit']},
                          'properties': {'body': _CREATE_BODY,
                                         'fields': {**_FIELDS, 'required': ['type', 'title', 'description']}}}
        schema['else'] = {'not': {'required': ['body']}}
    if action == 'adopt':
        schema['if'] = {'required': ['bind'], 'properties': {'bind': {'const': True}}}
        schema['then'] = {'properties': {'collection': {'type': 'string', 'pattern': rf'^projects/{_COMPONENT}$'}}}
    return schema


SCHEMA['oneOf'] = [_action_schema(action, required, optional)
                   for action, (required, optional) in _ACTIONS.items()]


def _require(condition: bool) -> None:
    if not condition:
        raise Blocked('invalid_arguments')


def _validate(value: Any, schema: Json) -> None:
    if 'enum' in schema:
        _require(isinstance(value, str) and value in schema['enum'])
        return
    kind = schema['type']
    if kind == 'string':
        _require(isinstance(value, str))
        try:
            length = len(value.encode('utf-8'))
        except UnicodeError as exc:
            raise Blocked('invalid_arguments') from exc
        if 'minLength' in schema and schema['minLength']:
            _require(bool(value.strip()))
        if 'maxLength' in schema:
            _require(length <= schema['maxLength'])
        if 'pattern' in schema:
            _require(re.fullmatch(schema['pattern'], value) is not None)
        _require('\x00' not in value)
    elif kind == 'boolean':
        _require(type(value) is bool)
    elif kind == 'integer':
        _require(type(value) is int and schema['minimum'] <= value <= schema['maximum'])
    elif kind == 'array':
        _require(isinstance(value, list) and len(value) <= schema['maxItems'])
        for item in value:
            _validate(item, schema['items'])
    elif kind == 'object':
        _require(isinstance(value, dict) and set(value) <= set(schema['properties'])
                 and set(schema['required']) <= set(value))
        for key, item in value.items():
            _validate(item, schema['properties'][key])


def _component(value: str, *, require_nfc: bool = True) -> None:
    if require_nfc:
        _require(value == unicodedata.normalize('NFC', value))
    _require(value == value.strip()
             and all(not unicodedata.category(char).startswith('C') for char in value)
             and value not in ('.', '..'))


def validate(args: Json) -> Json:
    _validate(args, SCHEMA)
    action = args['action']
    required, optional = _ACTIONS[action]
    _require(set(required) <= set(args) - {'action'} <= set(required + optional))
    result = deepcopy(args)
    for key in optional:
        if 'default' in _PROPERTIES[key]:
            result.setdefault(key, _PROPERTIES[key]['default'])
    for key in ('collection', 'scope'):
        if key in result and result[key].startswith('projects/'):
            _component(result[key].split('/', 1)[1])
    if 'collection' in result and action != 'save':
        _validate(result['collection'], _COLLECTION)
    if action == 'bind' or (action == 'adopt' and result['bind']):
        _require(result['collection'].startswith('projects/'))
    if 'name' in result:
        # Existing names identify exact directory entries, even on non-NFC filesystems.
        _component(result['name'], require_nfc=result.get('expected') == 'absent')
        _require(result['name'].casefold() not in ('index.md', 'log.md'))
    if action == 'retire':
        _validate(result['expected'], _DIGEST)
    if action == 'save':
        fields = result['fields']
        if 'stale_after' in fields:
            try:
                date.fromisoformat(fields['stale_after'])
            except ValueError as exc:
                raise Blocked('invalid_arguments') from exc
        if result['expected'] == 'absent':
            _require({'type', 'title', 'description'} <= set(fields)
                     and 'body' in result and 'evidence' in result and 'edit' not in result)
            _validate(result['body'], _CREATE_BODY)
        else:
            _require('body' not in result)
    return result


def missing_filename_suffix(args: Any) -> bool:
    """Recognize a suffix-only validation failure without executing a repaired request."""
    if not isinstance(args, dict):
        return False
    name = args.get('name')
    if not isinstance(name, str) or name.endswith('.md'):
        return False
    stem = name[:-3] if name.lower().endswith('.md') else name
    if not stem or stem != stem.strip():
        return False
    try:
        validate(dict(args, name=stem + '.md'))
    except Blocked:
        return False
    return True
