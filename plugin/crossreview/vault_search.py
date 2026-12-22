"""Bounded recall from adopted collections, independent of navigation indexes."""

import hashlib
import os
import re

from .contracts import Blocked, Json
from .vault_catalog import View, _check
from .vault_notes import freshness, parse_note
from .vault_paths import _identity, _load_at, _parent, directory_id, load

MAX_ENTRIES = 2000
MAX_BYTES = 8 * 1024 * 1024
_ACTIVE = ('current', 'revalidate')
_PUBLIC = ('collection', 'name', 'path', 'title', 'description', 'status', 'freshness', 'digest')


def _name(name: str) -> bool:
    try:
        name.encode('utf-8')
    except UnicodeEncodeError:
        return False
    return (name.endswith('.md') and not name.startswith('.') and '/' not in name
            and name.casefold() not in ('index.md', 'log.md'))


def _record(collection, name, raw, note, now):
    fields = note.fields
    return dict(collection=collection, name=name, path=f'{collection}/{name}',
                title=fields.get('title', name[:-3]), description=fields.get('description', ''),
                status=fields.get('status', 'stable'), freshness=freshness(note, now),
                digest=hashlib.sha256(raw).hexdigest(), tags=fields.get('tags', []), body=note.body)


def scan(view: View, collections: list[str], now: str) -> tuple[list[Json], bool]:
    """Return classified candidates, including inactive statuses for maintenance.

    Records contain public metadata plus internal tags and body. Callers must
    filter freshness to current/revalidate before exposing routine results.
    Unsupported documents are omitted. An incomplete scan cannot establish
    the absence of a subject or provide an exhaustive listing.
    """
    records = []
    incomplete = False
    entries = total = 0
    for collection in sorted(set(collections)):
        _check(view.cancel)
        if collection not in view.collections:
            raise Blocked('adoption_required')
        parent_id = view.parents[collection]
        try:
            with _parent(view.root, [*collection.split('/'), '']) as (fd, path):
                if _identity(path, fd) != parent_id:
                    raise Blocked('collection_changed')
                with os.scandir(fd) as listing:
                    for entry in listing:
                        _check(view.cancel)
                        entries += 1
                        if entries > MAX_ENTRIES:
                            incomplete = True
                            break
                        if not _name(entry.name) or entry.is_dir(follow_symlinks=False):
                            continue
                        if total >= MAX_BYTES:
                            incomplete = True
                            break
                        remaining = MAX_BYTES - total
                        try:
                            raw, _ = _load_at(fd, entry.name, max_bytes=remaining)
                        except (Blocked, OSError):
                            # A failure may occur after reading. Reserve the entire
                            # possible read before attempting another file.
                            total += min(remaining, 128 * 1024)
                            incomplete = True
                            continue
                        total += len(raw)
                        try:
                            note = parse_note(raw)
                        except Blocked:
                            continue
                        records.append(_record(collection, entry.name, raw, note, now))
                if directory_id(path) != parent_id:
                    raise Blocked('collection_changed')
        except OSError as exc:
            raise Blocked('collection_changed') from exc
        if entries > MAX_ENTRIES or (incomplete and total >= MAX_BYTES):
            break
    for collection in collections:
        with _parent(view.root, [*collection.split('/'), '']) as (fd, path):
            if _identity(path, fd) != view.parents[collection] or directory_id(path) != view.parents[collection]:
                raise Blocked('collection_changed')
    return records, incomplete


def _public(record):
    return {key: record[key] for key in _PUBLIC}


def search(view: View, args: Json, now: str) -> Json:
    if view.target:
        collections = [view.target]
    elif args.get('scope') == 'all':
        collections = list(view.collections)
    else:
        collections = [name for name in ('personal', 'shared', view.project) if name in view.collections]
    records, incomplete = scan(view, collections, now)
    query = args['query'].strip().casefold()
    terms = set(re.findall(r'\w+', query)) or {query}
    matches = []
    for record in records:
        if record['freshness'] not in _ACTIVE:
            continue
        title = record['title'].casefold()
        fields = [title, ' '.join(record['tags']).casefold(), record['description'].casefold(), record['body'].casefold()]
        hits = [sum(term in field for term in terms) for field in fields]
        if not any(hits):
            continue
        rank = (title == query, record['collection'] == view.project, *hits)
        matches.append((tuple(-int(value) for value in rank), record['path'], _public(record)))
    matches.sort(key=lambda hit: hit[:2])
    return dict(generation=view.generation, matches=[item[2] for item in matches[:5]], incomplete=incomplete)


def read(view: View, args: Json, now: str) -> Json:
    collection = args['collection']
    name = args['name']
    if collection not in view.collections or (view.target and view.target != collection):
        raise Blocked('adoption_required')
    if not _name(name):
        raise Blocked('unsafe-vault-path')
    relative = f'{collection}/{name}'
    _check(view.cancel)
    raw = load(view.root, relative, view.parents[collection])
    try:
        note = parse_note(raw)
    except Blocked:
        if not args.get('inspect'):
            raise Blocked('note_unavailable') from None
        try:
            body = raw.decode('utf-8')
        except UnicodeError as exc:
            raise Blocked('unclassified') from exc
        if '\x00' in body:
            raise Blocked('unclassified')
        return dict(generation=view.generation, collection=collection, name=name, path=relative,
                    status='unclassified', freshness='unclassified', digest=hashlib.sha256(raw).hexdigest(), body=body)
    record = _record(collection, name, raw, note, now)
    if record['freshness'] not in _ACTIVE and not args.get('inspect'):
        raise Blocked('note_unavailable')
    return dict(_public(record), generation=view.generation, body=record['body'], tags=record['tags'])
