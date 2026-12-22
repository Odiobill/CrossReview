"""Private per-user vault selection, project bindings and collection decisions."""

from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import ctypes
import fcntl
import os
from pathlib import Path
import re
import secrets
import sqlite3
from threading import Event
from typing import Iterator

from .contracts import Blocked, Host, Json
from .receipts import Ledger
from .repository import git_identity
from .state import Store, _private
from .vault_contract import validate
from .vault_paths import Root, _DIRECTORY, _identity, _nested, _parent, directory_id, identify


@dataclass(frozen=True)
class View:
    root: Root
    generation: int
    project: str | None
    collections: dict[str, bool]
    target: str | None
    parents: dict[str, str]
    cancel: Event | None = None
    established: frozenset[str] = frozenset()


def _check(cancel):
    if cancel is not None and cancel.is_set():
        raise Blocked('cancelled')


def _writable(generation, cancel):
    _check(cancel)
    if generation >= 2**53 - 1:
        raise Blocked('generation_exhausted')


def _source(host):
    try:
        return git_identity(host.primary)
    except Blocked:
        return None, None


def _pin(host, root):
    if identify(root.path, host.primary) != root:
        raise Blocked('vault_changed')


@contextmanager
def _directory(parent, name):
    fd = os.open(name, _DIRECTORY, dir_fd=parent)
    try:
        _nested(fd)
        yield fd
    finally:
        os.close(fd)


def _observe(root, name):
    """Match the actual opened directory to the named path."""
    try:
        with _parent(root, [*name.split('/'), '']) as (fd, path):
            identity = _identity(path, fd)
            if identity != directory_id(path):
                raise Blocked('collection_changed')
            return identity
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise Blocked('unsafe-vault-path') from exc


def _discover(root, issues, cancel):
    found = {}

    def visit(parent, name, relative):
        _check(cancel)
        try:
            with _directory(parent, name) as fd:
                path = root.path / relative
                identity = _identity(path, fd)
                if identity != directory_id(path):
                    raise Blocked('collection_changed')
                found[relative] = identity
        except FileNotFoundError:
            pass
        except (OSError, Blocked):
            issues.append('unsafe-vault-path')

    with _parent(root, ['']) as (fd, _):
        for name in ('personal', 'shared'):
            visit(fd, name, name)
        try:
            with _directory(fd, 'projects') as projects:
                for name in sorted(os.listdir(projects)):
                    _check(cancel)
                    relative = 'projects/' + name
                    try:
                        validate(dict(action='bind', collection=relative, generation=0))
                    except Blocked:
                        continue
                    visit(projects, name, relative)
        except FileNotFoundError:
            pass
        except (OSError, Blocked):
            _check(cancel)
            issues.append('unsafe-vault-path')
    return found


def _create(root, name, cancel):
    """Publish an empty pinned directory without replacing an existing collection."""
    try:
        leaf = name.split('/')[-1]
        if '/' in name:
            with _parent(root, ['']) as (fd, _):
                _check(cancel)
                try:
                    os.mkdir('projects', 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
        with _parent(root, name.split('/')) as (fd, _):
            _check(cancel)
            # Identity checks start at open. We trust the random staging name
            # between mkdir and open. Leave it on failure because a replacement
            # could race any stat followed by rmdir.
            temporary = ('.crossreview-' + secrets.token_hex(16)).encode()
            os.mkdir(temporary, 0o700, dir_fd=fd)
            with _directory(fd, temporary) as child:
                owned = os.fstat(child)

                def still_owned(entry):
                    return os.path.samestat(owned, os.stat(entry, dir_fd=fd, follow_symlinks=False))

                def require_empty(entry):
                    # Btrfs can give a stale first scan on a descriptor opened
                    # before a write. Reopen the pinned inode for each check.
                    with _directory(child, '.') as fresh, os.scandir(fresh) as entries:
                        if next(entries, None) is not None or not still_owned(entry):
                            raise Blocked('collection_changed')

                identity = _identity(root.path / name, child)
                rename = getattr(ctypes.CDLL(None), 'renameat2', None)
                if rename is None:
                    raise Blocked('unsafe-vault-path')
                _check(cancel)
                require_empty(temporary)
                if rename(fd, temporary, fd, os.fsencode(leaf), 1):
                    raise Blocked('collection_changed')
                # External writes after this last check are unsynchronized.
                require_empty(leaf)
                return identity
    except OSError as exc:
        raise Blocked('collection_changed') from exc


class Catalog:
    def __init__(self, store: Store, ledger: Ledger, cancel: Event | None = None):
        self.store = store
        self.ledger = ledger
        self.lock = store.path.with_name(store.path.name + '.vault.lock')
        with self._locked(cancel), store.transaction() as con:
            con.execute('CREATE TABLE IF NOT EXISTS vault_catalog ('
                        'singleton INTEGER PRIMARY KEY CHECK(singleton=1), generation INTEGER NOT NULL, '
                        'path TEXT, repo TEXT, identity TEXT)')
            con.execute('INSERT OR IGNORE INTO vault_catalog VALUES (1, ?, NULL, NULL, NULL)',
                        (secrets.randbits(48),))
            con.execute('CREATE TABLE IF NOT EXISTS vault_bindings ('
                        'vault TEXT, source TEXT, name TEXT, PRIMARY KEY(vault, source))')
            con.execute('CREATE TABLE IF NOT EXISTS vault_collections ('
                        'vault TEXT, name TEXT, identity TEXT, managed INTEGER, listing INTEGER, '
                        'PRIMARY KEY(vault, name))')

    @contextmanager
    def _locked(self, cancel):
        _check(cancel)
        acquired = False
        waiter = cancel or Event()
        try:
            _private(self.lock.parent, True)
            fd = os.open(self.lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, 'r+b'):
                _private(self.lock)
                while True:
                    try:
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        waiter.wait(.05)
                        _check(cancel)
                _check(cancel)
                if not os.path.samestat(os.fstat(fd), _private(self.lock)):
                    raise Blocked('state_unreadable')
                acquired = True
                yield
        except OSError as exc:
            if acquired:
                raise
            raise Blocked('state_unreadable') from exc

    def _state(self, args):
        with self.store.transaction() as con:
            gen, path, key, identity = con.execute(
                'SELECT generation, path, repo, identity FROM vault_catalog').fetchone()
            independent = args['action'] in ('status', 'search')
            if args.get('generation', gen if independent else None) != gen:
                raise Blocked('stale_generation')
            if self.store.vault_key(con) != key:
                raise Blocked('state_unreadable')
            return gen, Root(Path(path), key, identity) if path else None

    @staticmethod
    def connected_hint(store: Store) -> bool:
        """Best-effort startup snapshot, without waiting for the vault lock."""
        try:
            _private(store.path.parent, True)
            info = _private(store.path)
            if (info.st_dev, info.st_ino) != store.identity:
                return False
            for suffix in ('-journal', '-wal', '-shm'):
                sidecar = Path(str(store.path) + suffix)
                if sidecar.exists() or sidecar.is_symlink():
                    _private(sidecar)
            with closing(sqlite3.connect(store.path.as_uri() + '?mode=ro', uri=True, timeout=0)) as con:
                row = con.execute('SELECT repo FROM vault_catalog WHERE singleton=1').fetchone()
                return bool(row and row[0] and row[0] == store.vault_key(con))
        except (Blocked, OSError, sqlite3.Error):
            return False

    def connected(self) -> bool:
        with self._locked(None):
            return self._state(dict(action='status'))[1] is not None

    def _records(self, root):
        vault = root.key + ':' + root.identity
        with self.store.transaction() as con:
            bindings = dict(con.execute('SELECT source, name FROM vault_bindings WHERE vault=?', (vault,)))
            rows = con.execute('SELECT name, identity, managed, listing FROM vault_collections WHERE vault=?',
                               (vault,))
            decisions = {name: (identity, bool(managed), listing)
                         for name, identity, managed, listing in rows}
        return vault, bindings, decisions

    def _status(self, host, gen, root, cancel):
        result = dict(connected=root is not None, generation=gen, root=str(root.path) if root else None,
                      project=None, managed={}, unadopted={}, declined={}, issues=[])
        if root is None:
            return result
        _, bindings, decisions = self._records(root)
        result['project'] = bindings.get(_source(host)[1])
        try:
            _pin(host, root)
            found = _discover(root, result['issues'], cancel)
            _pin(host, root)
        except (Blocked, OSError):
            _check(cancel)
            result['issues'].append('vault_changed')
            return result
        for name, identity in found.items():
            previous, managed, _ = decisions.get(name, (None, False, False))
            group = 'unadopted' if previous != identity else 'managed' if managed else 'declined'
            result[group][name] = identity
        for name, (identity, managed, _) in decisions.items():
            if managed and found.get(name) != identity:
                result['issues'].append('collection_changed')
        # Only check listings for identities observed as adopted under this lock.
        from .vault_index import listing
        parents = result['managed']
        collections = {name: bool(decisions[name][2]) for name in parents}
        established = frozenset(name for name in parents if decisions[name][2] == 2)
        view = View(root, gen, result['project'], collections, None, parents, cancel, established)
        now = datetime.now(timezone.utc).isoformat()
        for name, enabled in collections.items():
            if not enabled:
                continue
            try:
                status = listing(view, name, now, write=False)
            except (Blocked, OSError):
                _check(cancel)
                status = 'repair_needed'
            if status == 'repair_needed':
                result['issues'].append(status)
        _check(cancel)
        return result

    def _connect(self, host, gen, root, cancel):
        _writable(gen, cancel)
        key = root.key if root else None
        with self.store.transaction() as con:
            _check(cancel)
            if key and self.ledger.external_active(con, key):
                raise Blocked('vault_external_active')
            _check(cancel)
            self.store.reserve_vault(con, key)
            if root:
                _pin(host, root)
            _check(cancel)
            con.execute('UPDATE vault_catalog SET generation=?, path=?, repo=?, identity=?',
                        (gen + 1, str(root.path) if root else None, key, root.identity if root else None))
            _check(cancel)

    def _update(self, host, root, gen, vault, name, identity, decision, source, cancel):
        _writable(gen, cancel)
        with self.store.transaction() as con:
            if decision is not None:
                _check(cancel)
                con.execute('INSERT OR REPLACE INTO vault_collections VALUES (?, ?, ?, ?, ?)',
                            (vault, name, *decision))
            if source:
                _check(cancel)
                con.execute('INSERT OR REPLACE INTO vault_bindings VALUES (?, ?, ?)', (vault, source, name))
            _check(cancel)
            con.execute('UPDATE vault_catalog SET generation=?', (gen + 1,))
            _pin(host, root)
            if source and _source(host)[1] != source:
                raise Blocked('project_changed')
            if _observe(root, name) != identity:
                raise Blocked('collection_changed')
            _check(cancel)

    def manage(self, host: Host, args: Json, cancel: Event | None = None) -> Json:
        with self._locked(cancel):
            gen, root = self._state(args)
            action = args['action']
            if action == 'status':
                return self._status(host, gen, root, cancel)
            if action in ('connect', 'disconnect'):
                selected = identify(Path(args['path']), host.primary) if action == 'connect' else None
                private = self.store.path.parent
                if selected and (selected.path.is_relative_to(private) or private.is_relative_to(selected.path)):
                    raise Blocked('unsafe-vault-path')
                if selected != root:
                    self._connect(host, gen, selected, cancel)
            else:
                if root is None:
                    raise Blocked('disconnected')
                _pin(host, root)
                vault, bindings, decisions = self._records(root)
                name = args['collection']
                identity = _observe(root, name)
                decision = source = None
                if action in ('adopt', 'detach'):
                    if identity != args['identity']:
                        raise Blocked('collection_changed')
                    enabled = action == 'adopt' and args.get('listing', False)
                    previous = decisions.get(name)
                    mode = previous[2] if enabled and previous and previous[:2] == (identity, True) and previous[2] else int(enabled)
                    proposed = (identity, action == 'adopt', mode)
                    if proposed != decisions.get(name):
                        decision = proposed
                if action == 'bind' or args.get('bind'):
                    source = _source(host)[1]
                    if not source:
                        raise Blocked('project_required')
                    if bindings.get(source) == name:
                        source = None
                if decision or source:
                    self._update(host, root, gen, vault, name, identity, decision, source, cancel)
            return self._status(host, *self._state(dict(action='status')), cancel)

    def view(self, host: Host, args: Json, cancel: Event | None = None) -> View:
        """Resolve current permissions while the caller owns the catalog lock."""
        return self._resolve(host, args, cancel)[0]

    def _resolve(self, host, args, cancel):
        _check(cancel)
        gen, root = self._state(args)
        if root is None:
            raise Blocked('disconnected')
        _pin(host, root)
        if args['action'] in ('save', 'retire'):
            _writable(gen, cancel)
        checkout, source = _source(host)
        vault, bindings, decisions = self._records(root)
        project = bindings.get(source)
        target = args.get('collection', args.get('scope'))
        bind = None
        if args['action'] == 'search':
            if target in ('current', 'all'):
                target = None
        elif target == 'current':
            if project is None:
                if checkout is None:
                    raise Blocked('project_required')
                slug = re.sub('[^a-z0-9]+', '-', checkout.name.lower()).strip('-')
                project = 'projects/' + slug
                if not slug or project in bindings.values() or project in decisions or _observe(root, project):
                    raise Blocked('project_required')
                bind = source
            target = project
        if target and target not in decisions and args['action'] == 'save' and args.get('expected') == 'absent':
            if _observe(root, target):
                raise Blocked('adoption_required')
            _writable(gen, cancel)
            identity = _create(root, target, cancel)
            decisions[target] = (identity, True, True)
            self._update(host, root, gen, vault, target, identity, decisions[target], bind, cancel)
            gen += 1
        collections, parents, established = {}, {}, set()
        for name, (identity, managed, listing) in decisions.items():
            _check(cancel)
            if managed:
                try:
                    if identity == _observe(root, name):
                        collections[name] = bool(listing)
                        if listing == 2:
                            established.add(name)
                        parents[name] = identity
                except Blocked:
                    continue
        if target and target not in collections:
            raise Blocked('adoption_required')
        _check(cancel)
        return View(root, gen, project, collections, target, parents, cancel, frozenset(established)), source

    def mark_listed(self, view: View, collection: str) -> None:
        """Record ownership after successful listing, under the caller's lock."""
        _check(view.cancel)
        _, root = self._state(dict(action='status', generation=view.generation))
        if root != view.root or not view.collections.get(collection):
            raise Blocked('collection_changed')
        identity = view.parents[collection]
        if _observe(root, collection) != identity:
            raise Blocked('collection_changed')
        vault = root.key + ':' + root.identity
        with self.store.transaction() as con:
            _check(view.cancel)
            result = con.execute(
                'UPDATE vault_collections SET listing=2 WHERE vault=? AND name=? AND identity=? '
                'AND managed=1 AND listing IN (1, 2)', (vault, collection, identity))
            if result.rowcount != 1 or _observe(root, collection) != identity:
                raise Blocked('collection_changed')
            _check(view.cancel)

    @contextmanager
    def access(self, host: Host, args: Json, cancel: Event | None = None) -> Iterator[View]:
        with self._locked(cancel):
            view, source = self._resolve(host, args, cancel)
            if _source(host)[1] != source:
                raise Blocked('project_changed')
            _check(cancel)
            yield view
            _check(cancel)
            _, root = self._state(dict(action='status', generation=view.generation))
            if root != view.root:
                raise Blocked('vault_changed')
            _pin(host, root)
            if _source(host)[1] != source:
                raise Blocked('project_changed')
            for name, identity in view.parents.items():
                if _observe(root, name) != identity:
                    raise Blocked('collection_changed')
            _check(cancel)
