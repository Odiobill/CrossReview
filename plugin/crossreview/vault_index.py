"""Preserve manual navigation while regenerating a narrowly owned section."""

import hashlib
import re
from urllib.parse import quote

from .contracts import Blocked
from .vault_catalog import View, _check
from .vault_paths import _identity, _leaf, _load_at, _parent, directory_id, publish
from .vault_search import scan

_BEGIN = b'<!-- crossreview:begin -->'
_END = b'<!-- crossreview:end -->'
_MAX_BYTES = 512 * 1024


def _escaped(value: str) -> str:
    value = ' '.join(value.split())
    value = value.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
    return re.sub(r'([\\`*_{}\[\]()!#|])', r'\\\1', value)


def _owned_section(content: bytes) -> tuple[int, int] | None:
    """Locate only standalone ownership markers outside frontmatter and code."""
    lines = content.splitlines(keepends=True)
    in_frontmatter = bool(lines and lines[0].rstrip(b'\r\n') == b'---')
    fence = None
    in_comment = False
    markers = []
    offset = 0
    for index, raw in enumerate(lines):
        line = raw.rstrip(b'\r\n')
        marker = _BEGIN in line or _END in line
        if in_frontmatter:
            if marker:
                raise Blocked('conflict')
            if index and line in (b'---', b'...'):
                in_frontmatter = False
        elif fence:
            if marker:
                raise Blocked('conflict')
            if re.fullmatch(rb' {0,3}' + fence[:1] + rb'{'+ str(len(fence)).encode() + rb',}[ \t]*', line):
                fence = None
        elif marker:
            if in_comment or line not in (_BEGIN, _END):
                raise Blocked('conflict')
            markers.append((line, offset))
        else:
            opening = re.match(rb' {0,3}(`{3,}|~{3,})', line)
            if opening and not in_comment:
                fence = opening.group(1)
            else:
                for delimiter in re.findall(rb'<!--|-->', line):
                    in_comment = delimiter == b'<!--'
        offset += len(raw)

    if not markers:
        if in_frontmatter or fence or in_comment:
            raise Blocked('conflict')
        return None
    if [marker for marker, _ in markers] != [_BEGIN, _END]:
        raise Blocked('conflict')
    return markers[0][1], markers[1][1] + len(_END)


def listing(view: View, collection: str, now: str, *, write: bool) -> str:
    _check(view.cancel)
    if collection not in view.collections:
        raise Blocked('adoption_required')
    if not view.collections[collection]:
        return 'unmanaged'
    relative = collection + '/index.md'
    parent_id = view.parents[collection]
    try:
        with _parent(view.root, relative.split('/')) as (fd, parent):
            if _identity(parent, fd) != parent_id:
                raise Blocked('collection_changed')
            if _leaf(fd, 'index.md') is None:
                existing = None
            else:
                existing, _ = _load_at(fd, 'index.md')
            if directory_id(parent) != parent_id:
                raise Blocked('collection_changed')
    except OSError as exc:
        raise Blocked('collection_changed') from exc
    records, incomplete = scan(view, [collection], now)
    if incomplete:
        return 'repair_needed'
    lines = []
    for record in sorted(records, key=lambda record: record['path']):
        if record['freshness'] not in ('current', 'revalidate'):
            continue
        label = _escaped(record['title'])
        description = _escaped(record['description'])
        warning = ' (stale: revalidate)' if record['freshness'] == 'revalidate' else ''
        lines.append(f"- [{label}](./{quote(record['name'], safe='')}){warning}" +
                     (f' — {description}' if description else ''))
    section = _BEGIN + b'\n' + ''.join(line + '\n' for line in lines).encode('utf-8') + _END
    if existing is None:
        content = (b'---\nokf_version: "0.3"\ntitle: "Index"\n'
                   b'description: "Collection navigation"\n---\n\n' + section + b'\n')
        expected = 'absent'
    else:
        expected = hashlib.sha256(existing).hexdigest()
        owned = _owned_section(existing)
        if owned is not None:
            start, finish = owned
            content = existing[:start] + section + existing[finish:]
        elif collection not in view.established:
            separator = b'' if existing.endswith(b'\n') or not existing else b'\n'
            content = existing + separator + b'\n' + section + b'\n'
        else:
            raise Blocked('conflict')
    if len(content) > _MAX_BYTES:
        return 'repair_needed'
    if content == existing:
        return 'current'
    if not write:
        return 'repair_needed'
    publish(view.root, relative, content, expected, parent_id, view.cancel)
    return 'repaired'
