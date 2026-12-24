"""Durable, metadata-only assignment reservations."""

from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
import fcntl
import hashlib
import json
import os
import sqlite3
from pathlib import Path
import time
from uuid import uuid4

from .contracts import Assignment, Blocked, Host, Outcome, validate_implementation
from .provider import Destination
from .repository import Repo
from .screen import Package
from .state import Grant, Store, _private

_ROWS = ("SELECT receipts.*, edit_generation, worktree_id FROM receipts "
         "LEFT JOIN edit_receipts USING(id) ")


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _edit_keys(repo, job):
    validate_implementation(job)
    if job.kind != 'implement' or job.worktree_id not in (None, repo.worktree_id):
        raise Blocked('invalid_implementation')
    fields = asdict(job)
    fields['worktree_id'] = repo.worktree_id
    for name in ('write_paths', 'include_existing', 'context_paths'):
        fields[name] = sorted(fields[name])
    return _digest(('implementation-v1', repo.key, job.task_id)), _digest(fields)


def _process(pid):
    try:
        # Linux process start time prevents PID reuse from reviving an owner.
        fields = Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()
        if fields[0] == 'Z':
            return None
        return (Path('/proc/sys/kernel/random/boot_id').read_text().strip(), fields[19])
    except FileNotFoundError:
        return None


@dataclass(frozen=True)
class Claim:
    id: str
    state: str
    generation: int
    owner: bool
    token: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class Receipt:
    id: str
    repo: str
    identity: str
    scope: str
    package: str
    criteria: str
    revision: str
    destination: str
    paths: tuple[str, ...]
    provider: str
    generation: int
    created: float
    updated: float
    state: str
    route: str | None
    report_digest: str | None
    worktree_id: str | None = None

    @property
    def kind(self):
        return 'implement' if self.worktree_id is not None else None

    @property
    def possible_changes(self):
        # Even a reserved owner may have launched the CLI before a crash.
        return self.kind == 'implement'


class Ledger:
    def __init__(self, store: Store):
        self.store = store
        with store.transaction() as con:
            con.execute("""CREATE TABLE IF NOT EXISTS receipts (
                id TEXT PRIMARY KEY, repo TEXT, identity TEXT, scope TEXT,
                package TEXT, criteria TEXT, revision TEXT, destination TEXT,
                paths TEXT, provider TEXT, generation INTEGER, created REAL,
                updated REAL, state TEXT, route TEXT, account TEXT, model TEXT,
                pid INTEGER, process TEXT, token TEXT, report_digest TEXT, fingerprint TEXT
            )""")
            columns = {row[1] for row in con.execute('PRAGMA table_info(receipts)')}
            for column in ('report_digest', 'fingerprint'):
                if column not in columns:
                    con.execute(f'ALTER TABLE receipts ADD COLUMN {column} TEXT')

            # Keep the 0.1.6 positional receipt layout. Its fallback UPDATE
            # knows only the receipt ID and must never take over an edit.
            con.execute("""CREATE TABLE IF NOT EXISTS edit_receipts (
                id TEXT PRIMARY KEY, edit_generation INTEGER NOT NULL, worktree_id TEXT NOT NULL
            )""")
            con.execute("""CREATE TRIGGER IF NOT EXISTS no_edit_fallback
                BEFORE UPDATE OF state ON receipts
                WHEN NEW.state='native' AND EXISTS (SELECT 1 FROM edit_receipts WHERE id=OLD.id)
                BEGIN SELECT RAISE(IGNORE); END""")

    @contextmanager
    def writer(self, repo: Repo):
        """Hold one nonblocking lock per checkout through final observation."""
        path = self.store.path
        key = _digest((repo.key, repo.worktree_id))
        marker = path.with_name(f'{path.name}.writer-{key}')
        try:
            _private(path.parent, True)
            fd = os.open(marker, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        except OSError as exc:
            raise Blocked('state_unreadable') from exc
        try:
            try:
                _private(marker)
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise Blocked('writer_busy') from exc
            except OSError as exc:
                raise Blocked('state_unreadable') from exc
            yield
        finally:
            os.close(fd)

    def _recover(self, con, row):
        if row['state'] not in ('reserved', 'submitted', 'revoked'):
            return row['state']
        # A released edit is final even after its controller exits normally.
        if row['state'] == 'revoked' and row['edit_generation'] is not None and row['token'] is None:
            return 'revoked'
        grant = Grant(row['repo'], Destination(row['provider'], row['account'], row['model']),
                      'enabled', row['generation'], row['edit_generation'])
        if row['process'] != json.dumps(_process(row['pid'])):
            state = 'interrupted'
        elif row['state'] == 'revoked':
            return 'revoked'
        elif not self.store.current_in_transaction(con, grant):
            state = 'revoked'
        else:
            return row['state']
        # Keep a live revoked owner visible to vault exclusion until release.
        token = row['token'] if state == 'revoked' else None
        con.execute("UPDATE receipts SET state=?, updated=?, token=? WHERE id=?",
                    (state, time.time(), token, row['id']))
        return state

    def external_active(self, con: sqlite3.Connection, repo: str) -> bool:
        factory = con.row_factory
        try:
            con.row_factory = sqlite3.Row
            rows = con.execute(_ROWS + "WHERE repo=? AND token IS NOT NULL "
                               "AND state IN ('reserved', 'submitted', 'revoked')", (repo,)).fetchall()
            active = False
            for row in rows:
                if self._recover(con, row) in ('reserved', 'submitted', 'revoked'):
                    active = True
            return active
        finally:
            con.row_factory = factory

    def release(self, claim: Claim) -> None:
        if claim.owner and claim.token:
            with self.store.transaction() as con:
                con.execute("UPDATE receipts SET state=CASE WHEN state IN ('reserved', 'submitted') "
                            "THEN 'interrupted' ELSE state END, token=NULL, updated=? "
                            "WHERE id=? AND token=? AND generation=?",
                            (time.time(), claim.id, claim.token, claim.generation))

    def claim(self, grant: Grant, host: Host, job: Assignment, package: Package | None,
              *, fingerprint: str | None = None, cancelled: Callable[[], bool] | None = None) -> Claim:
        """A missing package requests only a native route before any disclosure."""
        if job.kind == 'implement':
            raise Blocked('invalid_implementation')
        scope = _digest((job.kind, job.worktree_id, job.target_mode,
                         sorted(set(job.context_paths)), sorted(set(job.artifact_paths)),
                         sorted(job.artifacts), sorted(set(job.untracked_paths))))
        stable = (('workflow', job.run, job.gate, job.round) if job.origin == 'workflow'
                  else ('request', host.request_id) if host.request_id else None)
        identity = _digest(stable) if stable else ''
        destination = _digest(asdict(grant.dest))
        with self.store.transaction(exclusive=package is None and cancelled is not None) as con:
            con.row_factory = sqlite3.Row
            if self.store.vault_key(con) == grant.repo:
                raise Blocked("vault_reserved")
            current = self.store.current_in_transaction(con, grant)
            rows = con.execute(_ROWS + "WHERE repo=? AND (identity=? OR scope=?) ORDER BY created",
                               (grant.repo, identity, scope)).fetchall()
            for row in rows:
                state = self._recover(con, row)
                same = bool(identity and row['identity'] == identity)
                ambiguous = row['scope'] == scope and (not identity or not row['identity'])
                if same or ambiguous:
                    # A local recovery uses the complete frozen inputs even if
                    # the external account or grant no longer exists.
                    local_match = (fingerprint and fingerprint == row['fingerprint']
                                   and state in ('interrupted', 'uncertain'))
                    external_match = (current and package is not None and row['package'] == package.digest
                                      and row['fingerprint'] == fingerprint
                                      and row['generation'] == grant.generation
                                      and row['destination'] == destination)
                    matched = row['scope'] == scope and (local_match or external_match)
                    return Claim(row['id'], state if matched else 'pending', row['generation'], False)
            if package is not None and not current:
                return Claim('', 'revoked', grant.generation, False)
            # Prompt is parsed only to hash frozen revision metadata; never persisted.
            try:
                prompt = json.loads(package.prompt) if package else asdict(job)
                revision = _digest((prompt.get('base'), prompt.get('head')))
            except (ValueError, AttributeError):
                revision = _digest((job.base, job.head))
            if package is None and cancelled is not None and cancelled():
                return Claim('', 'cancelled', grant.generation, False)
            return self._insert(con, grant, job, package, fingerprint, identity, scope, revision, destination)

    @staticmethod
    def _insert(con, grant, job, package, fingerprint, identity, scope, revision, destination):
        identifier, token = uuid4().hex, uuid4().hex
        now = time.time()
        con.execute("INSERT INTO receipts VALUES (" + ','.join('?' for _ in range(22)) + ")",
                    (identifier, grant.repo, identity, scope, package.digest if package else "",
                     _digest(job.criteria), revision, destination,
                     json.dumps(sorted(package.files.keys() | package.binary_changes.keys()) if package else []),
                     grant.dest.provider,
                     grant.generation, now, now, 'reserved' if package else 'native', None if package else 'native',
                     grant.dest.account_key, grant.dest.model, os.getpid(),
                     json.dumps(_process(os.getpid())), token if package else None, None, fingerprint))
        if package is None:
            return Claim(identifier, 'native', grant.generation, True)
        return Claim(identifier, 'reserved', grant.generation, True, token)

    def _existing_edit(self, con, repo, identity, scope):
        con.row_factory = sqlite3.Row
        if self.store.vault_key(con) == repo.key:
            raise Blocked('vault_reserved')
        row = con.execute(_ROWS + "WHERE repo=? AND identity=?", (repo.key, identity)).fetchone()
        if row is None:
            return None
        if row['scope'] != scope or row['worktree_id'] != repo.worktree_id:
            raise Blocked('task_conflict')
        return Claim(row['id'], self._recover(con, row), row['generation'], False)

    def lookup_edit(self, repo: Repo, job: Assignment) -> Claim | None:
        identity, scope = _edit_keys(repo, job)
        with self.store.transaction() as con:
            return self._existing_edit(con, repo, identity, scope)

    def claim_edit(self, grant: Grant, repo: Repo, job: Assignment, package: Package,
                   fingerprint: str) -> Claim:
        identity, scope = _edit_keys(repo, job)
        with self.store.transaction() as con:
            prior = self._existing_edit(con, repo, identity, scope)
            if prior is not None:
                return prior
            if package is None:
                raise Blocked('invalid_implementation')
            if (grant.repo != repo.key or grant.edit_generation is None
                    or not self.store.current_in_transaction(con, grant)):
                return Claim('', 'revoked', grant.generation, False)
            claim = self._insert(con, grant, job, package, fingerprint, identity, scope,
                                 _digest((None, repo.head)), _digest(asdict(grant.dest)))
            con.execute("INSERT INTO edit_receipts VALUES (?, ?, ?)",
                        (claim.id, grant.edit_generation, repo.worktree_id))
            return claim

    def advance(self, claim: Claim, expected: str, target: str, *,
                cancelled: Callable[[], bool] | None = None) -> bool:
        allowed = {'reserved': {'submitted', 'native', 'interrupted', 'revoked'},
                   'submitted': {'native', 'uncertain', 'interrupted', 'revoked'}}
        if target not in allowed.get(expected, set()):
            return False
        return self._transition(claim, expected, target, 'native' if target == 'native' else None,
                                cancelled=cancelled)

    def _transition(self, claim, expected, target, route, report_digest=None, *, cancelled=None):
        if not claim.owner or not claim.token:
            return False
        check_cancel = target in ('complete', 'native') and cancelled is not None
        with self.store.transaction(exclusive=check_cancel) as con:
            con.row_factory = sqlite3.Row
            row = con.execute(_ROWS + "WHERE id=?", (claim.id,)).fetchone()
            if row is None or row['token'] != claim.token or row['generation'] != claim.generation:
                return False
            state = self._recover(con, row)
            if state != expected and not (state == 'revoked' and target in ('native', 'interrupted')):
                return False
            if check_cancel and cancelled():
                return False
            cursor = con.execute("UPDATE receipts SET state=?, route=?, updated=?, token=?, report_digest=? WHERE id=?",
                                 (target, route, time.time(), claim.token if target == 'submitted' else None,
                                  report_digest, claim.id))
            return cursor.rowcount == 1

    def finish(self, claim: Claim, outcome: Outcome, *,
               cancelled: Callable[[], bool] | None = None) -> bool:
        if outcome.state not in ('complete', 'uncertain', 'interrupted', 'revoked'):
            return False
        if outcome.receipt_id not in (None, claim.id):
            return False
        return self._transition(claim, 'submitted', outcome.state,
                                'external' if outcome.state == 'complete' else None,
                                (outcome.metadata or {}).get('report_digest'), cancelled=cancelled)

    def take_native(self, claim: Claim, *, cancelled: Callable[[], bool] | None = None) -> bool:
        """Assign fallback once for a matching inactive interrupted receipt."""
        if claim.state not in ('interrupted', 'uncertain'):
            return False
        with self.store.transaction(exclusive=cancelled is not None) as con:
            if cancelled is not None and cancelled():
                return False
            cursor = con.execute("UPDATE receipts SET state='native', route='native', updated=? "
                                 "WHERE id=? AND generation=? AND state=? AND token IS NULL",
                                 (time.time(), claim.id, claim.generation, claim.state))
            return cursor.rowcount == 1

    def recent(self, repo: str) -> list[Receipt]:
        with self.store.transaction() as con:
            con.row_factory = sqlite3.Row
            result = []
            for row in con.execute(_ROWS + "WHERE repo=? ORDER BY created DESC", (repo,)):
                state = self._recover(con, row)
                values = {name: row[name] for name in Receipt.__dataclass_fields__}
                values['state'] = state
                values['paths'] = tuple(json.loads(row['paths']))
                result.append(Receipt(**values))
            return result
