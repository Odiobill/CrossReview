"""Synthetic offline assignment fixtures."""
from dataclasses import replace
from pathlib import Path

from crossreview.contracts import Assignment, Host, Json, parse


def wire(kind: str) -> Json:
    args = {'kind': kind, 'purpose': 'Assess synthetic changes', 'origin': 'user',
            'target_mode': 'committed', 'base': 'a' * 40, 'head': 'b' * 40,
            'criteria': ['Correctness'], 'context_paths': ['src/example.py'],
            'deliverable': 'Evidence and verdict'}
    if kind in ('task', 'fix', 'branch', 'document'):
        args.update(origin='workflow', run='run-1', gate=kind, round=0)
    roles = {
        'task': ('brief', 'constraints', 'report', 'cumulative_review'),
        'fix': ('fix_report',),
        'branch': ('plan', 'spec', 'prior_resolutions', 'deferred_findings'),
        'document': ('document', 'constraints', 'rubric'),
    }
    if kind in roles:
        args['artifacts'] = {role: f'reviews/{role}.md' for role in roles[kind]}
    if kind == 'fix':
        args.update(prior_findings=[{'id': 'F1', 'severity': 'major',
                                     'claim': 'Synthetic finding', 'evidence': 'src/example.py:1'}],
                    selected_ids=['F1'])
    return args


def case(kind: str) -> Assignment:
    return parse('delegate' if kind == 'delegate' else 'review', wire(kind),
                 Host(Path('/repo'), 'request-1', 'main', False))


def edit_wire() -> Json:
    return dict(kind='implement', origin='user', target_mode='working', purpose='Update file',
                deliverable='Edited text', criteria=['Check the result'], task_id='task-1',
                write_paths=['file.txt'])


def implementation(**overrides) -> Assignment:
    return replace(parse('delegate', edit_wire(), Host(Path('/repo'), None, 'main', False)), **overrides)
