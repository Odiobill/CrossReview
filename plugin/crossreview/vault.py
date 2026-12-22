"""Local vault actions coordinated under the private catalog lock."""

from datetime import datetime, timezone
from hashlib import sha256
import re
from threading import Event
import unicodedata

from .contracts import Blocked, Host, Json
from .receipts import Ledger
from .screen import _screen_strings, _text
from .state import Store
from .vault_catalog import Catalog, View
from .vault_contract import validate
from .vault_index import listing
from .vault_notes import parse_note, render_note
from .vault_paths import load, publish
from .vault_search import read, scan, search


def _normalized(value: str) -> str:
    return ' '.join(unicodedata.normalize('NFC', value.casefold()).split())


def _check_subject(view, collection, args, now, previous=None):
    records, incomplete = scan(view, [collection], now)
    if incomplete:
        raise Blocked('incomplete_scan')
    titles = {_normalized(args['fields']['title'])} if 'title' in args['fields'] else set()
    name = _normalized(args['name'])
    if previous is not None:
        titles.add(_normalized(previous.fields.get('title', args['name'][:-3])))
        records = [record for record in records if record['name'] != args['name']]
    matches = [record for record in records if _normalized(record['title']) in titles
               or _normalized(record['name']) == name]
    if not matches:
        return None
    if previous is not None or len(matches) != 1 or matches[0]['status'] != 'deprecated':
        raise Blocked('conflict')
    record = matches[0]
    return dict(generation=view.generation, outcome='retired_match', path=record['path'],
                digest=record['digest'], collection=collection, name=record['name'])


def _render(previous, args, now):
    data = render_note(previous, args, now)
    if len(data) > 128 * 1024:
        raise Blocked('note_too_large')
    _text(data)
    return data


class Vault:
    def __init__(self, store: Store, ledger: Ledger, cancel: Event | None = None):
        self.catalog = Catalog(store, ledger, cancel)

    def connected(self) -> bool:
        return self.catalog.connected()

    def execute(self, host: Host, args: Json, cancel: Event | None = None) -> Json:
        if host.role == 'child':
            raise Blocked('child_controller')
        args = validate(args)
        action = args['action']
        if action not in ('read', 'search', 'save', 'retire'):
            return self.catalog.manage(host, args, cancel)
        now = datetime.now(timezone.utc).isoformat()
        created = None
        if action == 'save':
            _screen_strings(args)
            if args['expected'] == 'absent':
                # Reject invalid proposals before access can create a collection.
                created = _render(None, args, now)
        result = None
        try:
            with self.catalog.access(host, args, cancel) as view:
                if action == 'search':
                    return search(view, args, now)
                if action == 'read':
                    return read(view, args, now)
                result = self._save(view, args, now, created)
        except Blocked as exc:
            # The final access check can observe cancellation after publication.
            if exc.code != 'cancelled' or result is None or 'listing' not in result:
                raise
        return result

    def _save(self, view: View, args: Json, now: str, created: bytes | None) -> Json:
        collection = view.target
        if not collection or collection not in view.collections:
            raise Blocked('adoption_required')
        path = f"{collection}/{args['name']}"
        parent = view.parents[collection]
        expected = args['expected']
        if created is not None:
            match = _check_subject(view, collection, args, now)
            if match:
                return match
            data = created
            outcome = 'created'
        else:
            raw = load(view.root, path, parent)
            if sha256(raw).hexdigest() != expected:
                raise Blocked('conflict')
            previous = parse_note(raw)
            if args['action'] == 'retire':
                outcome = 'retired'
            elif previous.fields.get('status') == 'deprecated':
                basis = args.get('evidence')
                prior = re.findall(r'^Basis \(\d{4}-\d\d-\d\d\): (.*)$', previous.body, re.M)
                if not basis or any(_normalized(basis) == _normalized(item) for item in prior):
                    raise Blocked('new_evidence_required')
                _check_subject(view, collection, args, now, previous)
                outcome = 'relearned'
            else:
                outcome = 'updated'
            data = _render(previous, args, now)
            if data == raw:
                outcome = 'unchanged'
        if outcome != 'unchanged':
            publish(view.root, path, data, expected, parent, view.cancel)
        try:
            status = listing(view, collection, now, write=True)
            if status in ('current', 'repaired'):
                self.catalog.mark_listed(view, collection)
        except (Blocked, OSError):
            status = 'repair_needed'
        return dict(generation=view.generation, path=path, digest=sha256(data).hexdigest(),
                    outcome=outcome, listing=status)
