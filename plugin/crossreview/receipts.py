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
from .plans import Plans
from .provider import Destination
from .repository import Repo
from .screen import Package, screen_metadata
from .state import Grant, Store, _private

_ROWS = ("SELECT receipts.*, edit_generation, worktree_id, plan_id, task_id, write_paths FROM receipts "
         "LEFT JOIN edit_receipts USING(id) LEFT JOIN plan_tasks USING(id) ")
_PAGE = 10
_ACTIVE_PAGE = 5
# MCP sends structured JSON plus an escaped text copy (at most 3x combined).
# Leave room in the 16 MiB frame for task and plan metadata and the envelope.
_PAGE_PATH_BYTES = 4 * 1024 * 1024


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _grant(row):
    dest = Destination(row['provider'], row['account'], row['model'])
    return Grant(row['repo'], dest, 'enabled', row['generation'], row['edit_generation'])


def _edit_keys(con, repo, job):
    validate_implementation(job)
    if job.kind != 'implement' or job.worktree_id not in (None, repo.worktree_id):
        raise Blocked('invalid_implementation')
    fields = asdict(job)
    fields['worktree_id'] = repo.worktree_id
    for name in ('write_paths', 'include_existing', 'context_paths'):
        fields[name] = sorted(fields[name])
    scope = _digest(fields)
    legacy = _digest(('implementation-v1', repo.key, job.task_id))
    # Free-text labels only have meaning for v1 recovery. Issued IDs keep
    # their own namespace even after the grant has closed.
    if job.plan is not None and con.execute("SELECT 1 FROM plans WHERE repo=? AND id=?",
                                            (repo.key, job.plan)).fetchone():
        # An older client could have used the ID verbatim. Recover an exact
        # v1 match without treating unrelated v1 tasks as part of this plan.
        if con.execute("SELECT 1 FROM receipts WHERE repo=? AND identity=? AND scope=?",
                       (repo.key, legacy, scope)).fetchone():
            return legacy, scope
        return _digest(('implementation-plan', repo.key, job.plan, job.task_id)), scope
    return legacy, scope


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
        self.plans = Plans(store)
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
            con.execute("""CREATE TABLE IF NOT EXISTS plan_tasks (
                id TEXT PRIMARY KEY, plan_id TEXT NOT NULL, task_id TEXT NOT NULL, write_paths TEXT NOT NULL,
                UNIQUE(plan_id, task_id)
            )""")
            con.execute("CREATE INDEX IF NOT EXISTS task_history ON plan_tasks(plan_id)")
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
            # An edit's outcome can be durable before its owner releases the checkout.
            if row['token'] and row['process'] != json.dumps(_process(row['pid'])):
                con.execute("UPDATE receipts SET token=NULL WHERE id=?", (row['id'],))
            return row['state']
        # A released edit is final even after its controller exits normally.
        if row['state'] == 'revoked' and row['edit_generation'] is not None and row['token'] is None:
            return 'revoked'
        grant = _grant(row)
        if row['process'] != json.dumps(_process(row['pid'])):
            state = 'interrupted'
        elif row['state'] == 'revoked':
            return 'revoked'
        else:
            if row['plan_id'] is not None:
                try:
                    self.plans.require_active(con, row['plan_id'], grant)
                    return row['state']
                except Blocked:
                    pass
            elif self.store.current_in_transaction(con, grant):
                return row['state']
            state = 'revoked'
        # Keep a live revoked owner visible to vault exclusion until release.
        token = row['token'] if state == 'revoked' else None
        con.execute("UPDATE receipts SET state=?, updated=?, token=? WHERE id=?",
                    (state, time.time(), token, row['id']))
        return state

    def _owners(self, con, repo, plan_id=None):
        condition = "WHERE repo=? AND token IS NOT NULL"
        args = (repo,)
        if plan_id is not None:
            condition += " AND plan_id=?"
            args += (plan_id,)
        for row in con.execute(_ROWS + condition, args).fetchall():
            self._recover(con, row)
        return con.execute(_ROWS + condition + " LIMIT 1", args).fetchone() is not None

    def external_active(self, con: sqlite3.Connection, repo: str) -> bool:
        factory = con.row_factory
        try:
            con.row_factory = sqlite3.Row
            return self._owners(con, repo)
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
        identity = alternate = ''
        if job.origin == 'workflow':
            identity = _digest(('workflow', job.run, job.gate, job.round))
        elif host.request_id:
            identity = _digest(('request', host.request_id))
            if job.kind == 'delegate':
                # Investigations can share a turn with a user review. Switching
                # origin on the same delegation must still recover its receipt.
                alternate = _digest(('investigation', host.request_id))
                if job.origin == 'controller':
                    identity, alternate = alternate, identity
        destination = _digest(asdict(grant.dest))
        with self.store.transaction(exclusive=package is None and cancelled is not None) as con:
            con.row_factory = sqlite3.Row
            if self.store.vault_key(con) == grant.repo:
                raise Blocked("vault_reserved")
            current = self.store.current_in_transaction(con, grant)
            rows = con.execute(_ROWS + "WHERE repo=? AND (identity=? OR scope=?) ORDER BY scope=? DESC, created",
                               (grant.repo, identity, scope, scope)).fetchall()
            for row in rows:
                state = self._recover(con, row)
                same = bool(identity and row['identity'] == identity)
                ambiguous = row['scope'] == scope and (not identity or not row['identity']
                                                       or row['identity'] == alternate)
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
        with self.store.transaction() as con:
            identity, scope = _edit_keys(con, repo, job)
            return self._existing_edit(con, repo, identity, scope)

    def claim_edit(self, grant: Grant, repo: Repo, job: Assignment, package: Package,
                   fingerprint: str) -> Claim:
        with self.store.transaction() as con:
            identity, scope = _edit_keys(con, repo, job)
            prior = self._existing_edit(con, repo, identity, scope)
            if prior is not None:
                return prior
            if package is None:
                raise Blocked('invalid_implementation')
            if (grant.repo != repo.key or grant.edit_generation is None
                    or not self.store.current_in_transaction(con, grant)):
                return Claim('', 'revoked', grant.generation, False)
            if job.plan is not None:
                screen_metadata(job.task_id, 256)
                for path in job.write_paths:
                    screen_metadata(path, 4096, path=True)
                self.plans.require_current(con, repo, job.plan, grant)
            claim = self._insert(con, grant, job, package, fingerprint, identity, scope,
                                 _digest((None, repo.head)), _digest(asdict(grant.dest)))
            con.execute("INSERT INTO edit_receipts VALUES (?, ?, ?)",
                        (claim.id, grant.edit_generation, repo.worktree_id))
            if job.plan is not None:
                con.execute("INSERT INTO plan_tasks VALUES (?, ?, ?, ?)",
                            (claim.id, job.plan, job.task_id, json.dumps(sorted(job.write_paths))))
            return claim

    def advance(self, claim: Claim, expected: str, target: str, *,
                cancelled: Callable[[], bool] | None = None) -> bool:
        allowed = {'reserved': {'submitted', 'native', 'interrupted', 'revoked'},
                   'submitted': {'native', 'uncertain', 'interrupted', 'revoked'}}
        if target not in allowed.get(expected, set()):
            return False
        return self._transition(claim, expected, target, 'native' if target == 'native' else None,
                                cancelled=cancelled)

    def _transition(self, claim, expected, target, route, report_digest=None, *,
                    cancelled=None, checkout_current=None):
        if not claim.owner or not claim.token:
            return False
        check_cancel = target in ('submitted', 'complete', 'native') and cancelled is not None
        with self.store.transaction(exclusive=check_cancel or target == 'complete') as con:
            con.row_factory = sqlite3.Row
            row = con.execute(_ROWS + "WHERE id=?", (claim.id,)).fetchone()
            if row is None or row['token'] != claim.token or row['generation'] != claim.generation:
                return False
            state = self._recover(con, row)
            if state != expected and not (state == 'revoked' and target in ('native', 'interrupted')):
                return False
            repo = None
            if row['plan_id'] is not None and target in ('submitted', 'complete'):
                try:
                    repo = self.plans.require_registered(con, row['plan_id'], _grant(row))
                except Blocked:
                    return False
                # Descendants are eligible for a new handoff, never a change to this one.
                if _digest((None, repo.head)) != row['revision']:
                    return False
            if target == 'complete' and checkout_current is not None and not checkout_current(repo):
                return False
            if check_cancel and cancelled():
                return False
            retain = target == 'submitted' or row['edit_generation'] is not None
            cursor = con.execute("UPDATE receipts SET state=?, route=?, updated=?, token=?, report_digest=? WHERE id=?",
                                 (target, route, time.time(), claim.token if retain else None,
                                  report_digest, claim.id))
            return cursor.rowcount == 1

    def finish(self, claim: Claim, outcome: Outcome, *,
               cancelled: Callable[[], bool] | None = None,
               checkout_current: Callable[[Repo | None], bool] | None = None) -> bool:
        if outcome.state not in ('complete', 'uncertain', 'interrupted', 'revoked'):
            return False
        if outcome.receipt_id not in (None, claim.id):
            return False
        return self._transition(claim, 'submitted', outcome.state,
                                'external' if outcome.state == 'complete' else None,
                                (outcome.metadata or {}).get('report_digest'), cancelled=cancelled,
                                checkout_current=checkout_current)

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

    @contextmanager
    def _plan_transaction(self, repo, *, exclusive=False):
        with self.store.transaction(exclusive=exclusive) as con:
            con.row_factory = sqlite3.Row
            if self.store.vault_key(con) == repo.key:
                raise Blocked('vault_reserved')
            yield con, self.plans.invalidate(con, repo.key)

    @staticmethod
    def _plan(con, repo, plan_id):
        if not isinstance(plan_id, str) or not plan_id.isascii() or len(plan_id) > 64:
            raise Blocked('unknown_plan')
        row = con.execute("SELECT * FROM plans WHERE repo=? AND id=?", (repo.key, plan_id)).fetchone()
        if row is None:
            raise Blocked('unknown_plan')
        return row

    def close_plan(self, repo: Repo, plan_id: str, action: str, *,
                   cancelled: Callable[[], bool] | None = None) -> dict:
        if action not in ('complete_plan', 'revoke_plan'):
            raise Blocked('invalid_plan_action')
        complete = action == 'complete_plan'
        with self._plan_transaction(repo, exclusive=complete and cancelled is not None) as (con, edit):
            row = self._plan(con, repo, plan_id)
            if row['state'] == 'active':
                if complete and self._owners(con, repo.key, plan_id):
                    raise Blocked('writer_busy')
                if complete and cancelled is not None and cancelled():
                    raise Blocked('cancelled')
                state = 'completed' if complete else 'revoked'
                con.execute("UPDATE plans SET state=?, closed=? WHERE id=? AND state='active'",
                            (state, time.time(), plan_id))
                if state == 'revoked':
                    self._owners(con, repo.key, plan_id)
                row = self._plan(con, repo, plan_id)
            return self.plans.describe(con, row, edit, {})

    @staticmethod
    def _anchor(con, repo, plan_id, cursor):
        # IDs are opaque and immutable. Resolve the page boundary only within
        # the requested history, so a new reservation cannot shift the page.
        if cursor is None:
            return None
        if not isinstance(cursor, str) or not cursor.isascii() or len(cursor) > 64:
            raise Blocked('invalid_cursor')
        if plan_id is None:
            row = con.execute("SELECT rowid FROM plans WHERE repo=? AND id=?", (repo.key, cursor)).fetchone()
        else:
            row = con.execute("SELECT rowid FROM plan_tasks WHERE plan_id=? AND id=?", (plan_id, cursor)).fetchone()
        if row is None:
            raise Blocked('invalid_cursor')
        return row[0]

    def _task(self, con, row, *, compact=False):
        state = self._recover(con, row)
        task = dict(task_id=row['task_id'], receipt_id=row['id'], state=state,
                    created=row['created'], updated=row['updated'])
        if state != row['state']:
            task['updated'], = con.execute("SELECT updated FROM receipts WHERE id=?", (row['id'],)).fetchone()
        if not compact:
            task['write_paths'] = json.loads(row['write_paths'])
        return task

    def _summary(self, con, row, edit, inspections, *, compact=False):
        info = self.plans.describe(con, row, edit, inspections, compact=compact)
        latest = con.execute(_ROWS + "WHERE plan_id=? ORDER BY plan_tasks.rowid DESC LIMIT 1",
                             (row['id'],)).fetchone()
        info['last_task'] = self._task(con, latest, compact=True) if latest else None
        return info

    def active_plans(self, repo: Repo) -> dict:
        def active(con):
            return con.execute("SELECT * FROM plans WHERE repo=? AND state='active' ORDER BY rowid DESC LIMIT ?",
                               (repo.key, _ACTIVE_PAGE + 1)).fetchall()

        with self._plan_transaction(repo) as (con, _):
            page = active(con)[:_ACTIVE_PAGE]
        inspections = self.plans.inspect_targets(repo, page)
        with self._plan_transaction(repo) as (con, edit):
            rows = active(con)
            return dict(active_plans=[self._summary(con, row, edit, inspections, compact=True)
                                      for row in rows[:_ACTIVE_PAGE]],
                        active_plans_truncated=len(rows) > _ACTIVE_PAGE)

    def plan_status(self, repo: Repo, plan_id: str | None = None, cursor: str | None = None) -> dict:
        # Freeze the page of immutable IDs, but refresh all mutable lifecycle
        # and receipt state after inspection so concurrent withdrawals win.
        with self._plan_transaction(repo) as (con, _):
            if plan_id is None:
                anchor = self._anchor(con, repo, None, cursor)
                page = con.execute("SELECT * FROM plans WHERE repo=? AND (? IS NULL OR rowid<?) "
                                   "ORDER BY rowid DESC LIMIT ?", (repo.key, anchor, anchor, _PAGE + 1)).fetchall()
            else:
                page = [self._plan(con, repo, plan_id)]
                anchor = self._anchor(con, repo, plan_id, cursor)
        inspections = self.plans.inspect_targets(repo, page[:_PAGE])
        with self._plan_transaction(repo) as (con, edit):
            if plan_id is None:
                plans = [self._summary(con, self._plan(con, repo, row['id']), edit, inspections)
                         for row in page[:_PAGE]]
                return dict(plans=plans, next_cursor=page[_PAGE - 1]['id'] if len(page) > _PAGE else None)
            plan = self._plan(con, repo, plan_id)
            rows = con.execute(_ROWS + "WHERE plan_id=? AND (? IS NULL OR plan_tasks.rowid<?) "
                               "ORDER BY plan_tasks.rowid DESC LIMIT ?",
                               (plan_id, anchor, anchor, _PAGE + 1))
            tasks = []
            remaining = _PAGE_PATH_BYTES
            next_cursor = None
            for row in rows:
                # Stored with json.dumps' ASCII escaping. Always include a whole first task.
                size = len(row['write_paths'])
                if tasks and (len(tasks) == _PAGE or size > remaining):
                    next_cursor = tasks[-1]['receipt_id']
                    break
                tasks.append(self._task(con, row))
                remaining -= size
            return dict(self.plans.describe(con, plan, edit, inspections),
                        tasks=tasks, next_cursor=next_cursor)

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
