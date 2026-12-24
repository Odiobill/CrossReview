"""Assignment contract at the model-facing service boundary."""

from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Any
import re

Json = dict[str, Any]


class Blocked(Exception):
    def __init__(self, code: str, paths: tuple[str, ...] = ()):
        self.paths = paths
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class Host:
    primary: Path
    request_id: str | None
    role: str | None
    local_only: bool


@dataclass(frozen=True)
class Finding:
    id: str
    severity: str
    claim: str
    evidence: str


@dataclass(frozen=True)
class Assignment:
    kind: str
    purpose: str
    origin: str
    worktree_id: str | None
    target_mode: str
    base: str | None
    head: str | None
    context_paths: tuple[str, ...]
    criteria: tuple[str, ...]
    prior_findings: tuple[Finding, ...]
    selected_ids: tuple[str, ...]
    deliverable: str
    run: str | None = None
    gate: str | None = None
    round: int | None = None
    external_only: bool = False
    untracked_paths: tuple[str, ...] = ()
    artifact_paths: tuple[str, ...] = ()
    artifacts: tuple[tuple[str, str], ...] = ()
    task_id: str | None = None
    plan: str | None = None
    write_paths: tuple[str, ...] = ()
    include_existing: tuple[str, ...] = ()


@dataclass(frozen=True)
class Outcome:
    state: str
    route: str
    decision: str | None
    evidence: tuple[Finding, ...]
    limitations: tuple[str, ...]
    receipt_id: str | None
    details: Json | None = None
    text: str | None = None
    sources: tuple[str, ...] = ()
    metadata: Json | None = None


WORKFLOW_FIELDS = ('run', 'gate', 'round')
REVIEW_KINDS = ('ordinary', 'document', 'task', 'fix', 'branch')
TEXT = {'type': 'string', 'minLength': 1}
TEXT_ARRAY = {'type': 'array', 'items': TEXT}
FINDING = {'type': 'object', 'additionalProperties': False,
           'properties': {key: TEXT for key in ('id', 'severity', 'claim', 'evidence')},
           'required': ['id', 'severity', 'claim', 'evidence']}


EDIT_FIELDS = dict(task_id=TEXT, plan=TEXT, write_paths=TEXT_ARRAY, include_existing=TEXT_ARRAY)
EDIT_UNUSED = dict(base=None, head=None, run=None, gate=None, round=None,
                   prior_findings=(), selected_ids=(), untracked_paths=(), artifact_paths=(), artifacts=())


def read_fields(job: Assignment) -> Json:
    """Preserve legacy prompt bytes and receipt fingerprints."""
    if job.kind == 'implement':
        raise Blocked('invalid_implementation')
    result = asdict(job)
    for name in EDIT_FIELDS:
        del result[name]
    return result


def schemas() -> Json:
    common = {
        'purpose': TEXT, 'origin': {'enum': ['user', 'workflow']},
        'worktree_id': TEXT, 'target_mode': {'enum': ['committed', 'working', 'draft']},
        'base': TEXT, 'head': TEXT, 'context_paths': TEXT_ARRAY,
        'criteria': TEXT_ARRAY, 'prior_findings': {'type': 'array', 'items': FINDING},
        'selected_ids': TEXT_ARRAY, 'deliverable': TEXT,
        'run': TEXT, 'gate': TEXT,
        'round': {'type': 'integer', 'minimum': 0,
                  'description': 'Required with run and gate for workflow reviews. '
                                 'Use 0 for the initial review and the correction round for rechecks.'},
        'external_only': {'type': 'boolean'}, 'untracked_paths': TEXT_ARRAY,
        'artifact_paths': TEXT_ARRAY,
        'artifacts': {'type': 'object', 'additionalProperties': False, 'required': [],
                      'properties': {role: TEXT for role in ('brief', 'constraints', 'report',
                          'cumulative_review', 'fix_report', 'plan', 'spec', 'prior_resolutions',
                          'deferred_findings', 'document', 'rubric')}},
    }
    result = {tool: {'type': 'object', 'additionalProperties': False,
                   'required': ['kind', 'purpose', 'origin', 'target_mode', 'deliverable'],
                   'properties': dict(common, kind={'enum': list(kinds)})}
            for tool, kinds in [('review', REVIEW_KINDS), ('delegate', ('delegate', 'implement'))]}
    result['delegate']['properties'].update(EDIT_FIELDS, origin={'enum': ['user', 'controller']})
    return result


def _validate(value: Any, schema: Json) -> None:
    if 'enum' in schema:
        if value not in schema['enum']:
            raise Blocked('invalid_arguments')
        return
    kind = schema['type']
    if kind == 'string':
        valid = isinstance(value, str) and bool(value.strip())
    elif kind == 'boolean':
        valid = type(value) is bool
    elif kind == 'integer':
        valid = type(value) is int and value >= schema['minimum']
    elif kind == 'array':
        valid = isinstance(value, list)
        if valid:
            for item in value:
                _validate(item, schema['items'])
    else:
        properties = schema['properties']
        valid = (isinstance(value, dict) and set(value) <= set(properties)
                 and set(schema['required']) <= set(value))
        if valid:
            for key, item in value.items():
                _validate(item, properties[key])
    if not valid:
        raise Blocked('invalid_arguments')


def _reference(value: str) -> None:
    if (not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_./-]*', value)
            or '..' in value or '//' in value or value.endswith(('/', '.'))):
        raise Blocked('invalid_reference')


def _path(value: str) -> None:
    path = PurePosixPath(value)
    if (path.is_absolute() or '..' in path.parts or path == PurePosixPath('.')
            or '\x00' in value or '\\' in value):
        raise Blocked('invalid_path')


def implementation_path(name: str) -> None:
    path = PurePosixPath(name)
    if (not path.parts or path.is_absolute() or str(path) != name or '\\' in name
            or any(part == '..' or part.lower() == '.git' for part in path.parts)
            or any(c in '*?[]' or ord(c) < 32 or ord(c) == 127 for c in name)):
        raise Blocked('invalid_implementation')


def validate_implementation(job: Assignment) -> None:
    if job.kind != 'implement':
        if (job.task_id is not None or job.plan is not None
                or job.write_paths != () or job.include_existing != ()):
            raise Blocked('invalid_implementation')
        return
    if (job.origin != 'user' or job.target_mode != 'working' or job.external_only is not True
            or any(getattr(job, key) != default for key, default in EDIT_UNUSED.items())
            or not job.write_paths or not job.criteria):
        raise Blocked('invalid_implementation')
    groups = (job.criteria, job.write_paths, job.context_paths, job.include_existing)
    if not all(isinstance(group, tuple) for group in groups):
        raise Blocked('invalid_implementation')
    optional = [item for item in (job.plan, job.worktree_id) if item is not None]
    for group in ((job.task_id, job.purpose, job.deliverable), optional, *groups):
        for value in group:
            if not isinstance(value, str) or not value.strip() or re.search(r'[\ud800-\udfff]', value):
                raise Blocked('invalid_implementation')
    selected = set(job.write_paths + job.context_paths)
    if (len(selected) != len(job.write_paths) + len(job.context_paths)
            or len(set(job.include_existing)) != len(job.include_existing)
            or not set(job.include_existing) <= set(job.write_paths)):
        raise Blocked('invalid_implementation')
    for name in selected:
        implementation_path(name)
        if any(str(parent) in selected for parent in PurePosixPath(name).parents):
            raise Blocked('invalid_implementation')


def validate_origin(job: Assignment, host: Host) -> None:
    if job.origin == 'controller':
        if (host.role not in (None, 'main') or job.kind != 'delegate'
                or job.target_mode not in ('working', 'committed')
                or any(getattr(job, key) is not None for key in WORKFLOW_FIELDS)):
            raise Blocked('restricted_controller')
    elif job.origin == 'workflow':
        if job.kind not in REVIEW_KINDS:
            raise Blocked('explicit_request_required')
        if any(getattr(job, key) is None for key in WORKFLOW_FIELDS):
            raise Blocked('workflow_identity_required')
    elif job.origin != 'user':
        raise Blocked('invalid_arguments')


def parse(tool: str, args: Json, host: Host) -> Assignment:
    if host.local_only or host.role == 'child':
        raise Blocked('local_only' if host.local_only else 'child_controller')
    schema = schemas().get(tool)
    if schema is None:
        raise Blocked('invalid_tool')
    _validate(args, schema)
    editing = args['kind'] == 'implement'
    if editing:
        if host.role not in (None, 'main') or any(key in args for key in EDIT_UNUSED):
            raise Blocked('invalid_implementation')
    elif args.keys() & EDIT_FIELDS.keys():
        raise Blocked('invalid_implementation')
    origin = args['origin']
    for key in ('base', 'head'):
        if key in args:
            _reference(args[key])
    for key in ('context_paths', 'untracked_paths', 'artifact_paths'):
        for path in args.get(key, []):
            _path(path)
    artifacts = tuple(sorted(args.get('artifacts', {}).items()))
    for _, path in artifacts:
        _path(path)
    findings = tuple(Finding(**item) for item in args.get('prior_findings', []))
    selected = tuple(args.get('selected_ids', []))
    finding_ids = {item.id for item in findings}
    if len(finding_ids) != len(findings) or len(set(selected)) != len(selected) or not set(selected) <= finding_ids:
        raise Blocked('invalid_findings')
    job = Assignment(args['kind'], args['purpose'], origin, args.get('worktree_id'),
                      args['target_mode'], args.get('base'), args.get('head'),
                      tuple(args.get('context_paths', [])), tuple(args.get('criteria', [])),
                      findings, selected, args['deliverable'], args.get('run'), args.get('gate'),
                      args.get('round'), args.get('external_only', editing),
                      tuple(args.get('untracked_paths', [])), tuple(args.get('artifact_paths', [])), artifacts,
                      args.get('task_id'), args.get('plan'), tuple(args.get('write_paths', [])),
                      tuple(args.get('include_existing', [])))
    validate_implementation(job)
    validate_origin(job, host)
    return job
