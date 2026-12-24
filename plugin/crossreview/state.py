"""Private, transactional consent state shared across controller processes."""

from contextlib import contextmanager
from dataclasses import dataclass, replace
import os
import fcntl
from pathlib import Path
import sqlite3
import stat
from threading import Event
from uuid import uuid4

from .contracts import Blocked
from .provider import Destination, personal_destination

_READ = ("review", "investigation")
_EDIT = ("implementation",)
_EDIT_PREFIX = "implementation-v1/"
_POLICY = "balanced-v1"
CONSENT_TIMEOUT = 90


@dataclass(frozen=True)
class Grant:
    repo: str
    dest: Destination
    decision: str
    generation: int
    edit_generation: int | None = None


@dataclass(frozen=True)
class Challenge:
    repo: str
    dest: Destination
    assignment: str
    generation: int
    token: str
    project: str = ""
    target: str = ""
    scopes: tuple[str, ...] = _READ
    legacy_restriction: str | None = None
    upgrade: bool = False
    retain_editing: bool = False
    edit_generation: int | None = None

    def token_prefix(self):
        # Older clients can change the edit generation without knowing about an
        # upgrade. Bind the permissions shown to the human to the stored token.
        mode = "edit" if self.retain_editing or "implementation" in self.scopes else "read"
        scopes = "+".join(self.scopes)
        return f"{_POLICY}/{mode}/{self.edit_generation}/{self.upgrade}/{self.retain_editing}/{scopes}/"


_SCHEMA = """
CREATE TABLE IF NOT EXISTS repositories (
    repo TEXT PRIMARY KEY, generation INTEGER NOT NULL, disabled INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS decisions (
    repo TEXT, provider TEXT, account TEXT, model TEXT,
    decision TEXT NOT NULL, token TEXT, assignment TEXT, previous TEXT,
    PRIMARY KEY (repo, provider, account, model)
);
CREATE TABLE IF NOT EXISTS cancelled (
    repo TEXT, provider TEXT, account TEXT, model TEXT, assignment TEXT,
    PRIMARY KEY (repo, provider, account, model, assignment)
);
"""


def _private(path: Path, directory: bool = False) -> os.stat_result:
    info = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    mode = 0o700 if directory else 0o600
    if not kind(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != mode:
        raise Blocked("state_unreadable")
    if not directory and info.st_nlink != 1:
        raise Blocked("state_unreadable")
    return info


class Store:
    def __init__(self, path: Path):
        self.path = path.absolute()
        try:
            if self.path.parent.resolve() != self.path.parent:
                raise Blocked("state_unreadable")
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            _private(self.path.parent, True)
            marker = self.path.with_name(self.path.name + ".lock")
            lock = os.open(marker, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            try:
                _private(marker)
                fcntl.flock(lock, fcntl.LOCK_EX)
                initialized = os.read(lock, 1)
                if not initialized:
                    # Record initialization intent before creating the database.
                    # An interrupted initialization requires explicit recovery.
                    os.write(lock, b"1")
                    os.fsync(lock)
                    if self.path.exists() or self.path.is_symlink():
                        raise Blocked("state_unreadable")
                    fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
                    os.close(fd)
                info = _private(self.path)
                self.identity = (info.st_dev, info.st_ino)
                with self.transaction() as con:
                    if not initialized:
                        for statement in _SCHEMA.strip().split(";"):
                            if statement.strip():
                                con.execute(statement)
                    else:
                        con.execute("SELECT generation FROM repositories LIMIT 1")
                        con.execute("SELECT decision FROM decisions LIMIT 1")
                        con.execute("SELECT assignment FROM cancelled LIMIT 1")
                    con.execute("CREATE TABLE IF NOT EXISTS edit_generations ("
                                "repo TEXT PRIMARY KEY, generation INTEGER NOT NULL)")
                    con.execute("CREATE TABLE IF NOT EXISTS vault_reservation ("
                                "singleton INTEGER PRIMARY KEY CHECK(singleton=1), repo TEXT NOT NULL)")
            finally:
                os.close(lock)
        except (OSError, sqlite3.Error) as exc:
            raise Blocked("state_unreadable") from exc

    @contextmanager
    def transaction(self, *, exclusive: bool = False):
        """Hold the write lock across a consent check and a receipt transition."""
        con = None
        try:
            _private(self.path.parent, True)
            info = _private(self.path)
            if (info.st_dev, info.st_ino) != self.identity:
                raise Blocked("state_unreadable")
            for suffix in ("-journal", "-wal", "-shm"):
                sidecar = Path(str(self.path) + suffix)
                try:
                    _private(sidecar)
                except FileNotFoundError:
                    # A concurrent SQLite commit can remove the journal.
                    continue
            con = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, isolation_level=None)
            # With a rollback journal, IMMEDIATE can still wait for readers at
            # COMMIT. For cancellable decisions, wait before the final check.
            con.execute("BEGIN EXCLUSIVE" if exclusive else "BEGIN IMMEDIATE")
            yield con
            con.commit()
        except (OSError, sqlite3.Error) as exc:
            raise Blocked("state_unreadable") from exc
        finally:
            if con is not None:
                con.close()

    @staticmethod
    def _key(repo, dest):
        # SQLite NULLs neither compare equal nor enforce uniqueness in a composite key.
        if dest.account_key is None:
            return repo, f"{dest.provider}/personal-v3", "", dest.model
        return repo, dest.provider, dest.account_key, dest.model

    @staticmethod
    def _repo(con, repo):
        return con.execute("SELECT generation, disabled FROM repositories WHERE repo=?", (repo,)).fetchone() or (0, 0)

    @staticmethod
    def _legacy_restriction(con, repo, dest, assignment=None):
        # Carry over restrictions from all earlier consent scopes, never approvals.
        if dest.account_key is not None:
            return None
        keys = (repo, dest.provider, f"{dest.provider}/personal-v1", f"{dest.provider}/personal-v2")
        row = con.execute(
            "SELECT decision FROM decisions WHERE repo=? AND provider IN (?, ?, ?) "
            "AND decision IN ('declined', 'awaiting') ORDER BY decision='declined' DESC LIMIT 1", keys
        ).fetchone()
        if row:
            return row[0]
        if assignment is not None and con.execute(
            "SELECT 1 FROM cancelled WHERE repo=? AND provider IN (?, ?, ?) AND assignment=?",
            (*keys, assignment),
        ).fetchone():
            return "cancelled"
        return None

    def _status(self, con, repo, dest):
        generation, disabled = self._repo(con, repo)
        row = con.execute(
            "SELECT decision FROM decisions WHERE repo=? AND provider=? AND account=? AND model=?",
            self._key(repo, dest),
        ).fetchone()
        decision = row[0] if row else ("disabled" if disabled else self._legacy_restriction(con, repo, dest))
        return Grant(repo, dest, decision or "missing", generation)

    def status(self, repo: str, dest: Destination) -> Grant:
        with self.transaction() as con:
            return self._status(con, repo, dest)

    @classmethod
    def _edit_key(cls, repo, dest, generation):
        # A separate namespace keeps old positional inserts, disable and vault checks intact.
        _, provider, account, model = cls._key(repo, dest)
        return repo, f"{_EDIT_PREFIX}{generation}/{provider}", account, model

    def _edit_status(self, con, read):
        repo, dest = read.repo, read.dest
        revision = con.execute("SELECT generation FROM edit_generations WHERE repo=?", (repo,)).fetchone()
        row = con.execute(
            "SELECT decision FROM decisions WHERE repo=? AND provider=? AND account=? AND model=?",
            self._edit_key(repo, dest, read.generation),
        ).fetchone()
        decision = row[0] if row else ("disabled" if revision or self._repo(con, repo)[1] else "missing")
        if decision == "enabled" and (read.decision != "enabled" or dest != personal_destination()):
            decision = "disabled"
        return Grant(repo, dest, decision, read.generation, revision[0] if revision else 0)

    def edit_status(self, repo: str, dest: Destination) -> Grant:
        with self.transaction() as con:
            return self.edit_in_transaction(con, repo, dest)

    def edit_in_transaction(self, con, repo, dest):
        return self._edit_status(con, self._status(con, repo, dest))

    @classmethod
    def _policy_key(cls, read):
        # Companion rows share the existing token, cancellation and disable logic.
        repo, provider, account, model = cls._key(read.repo, read.dest)
        return repo, f"{_POLICY}/{read.generation}/{provider}", account, model

    def _policy_decision(self, con, read):
        row = con.execute(
            "SELECT decision FROM decisions WHERE repo=? AND provider=? AND account=? AND model=?",
            self._policy_key(read),
        ).fetchone()
        return row[0] if row else "missing"

    def _profile_state(self, con, read):
        if self.vault_key(con) == read.repo:
            return "disabled"
        if read.dest.account_key is not None:
            return "missing"
        decision = read.decision
        if decision == "enabled":
            decision = self._policy_decision(con, read)
            if decision == "enabled":
                return "active"
            if decision == "missing":
                return "upgrade_required"
        return decision if decision in ("missing", "declined", "awaiting") else "disabled"

    def profile_in_transaction(self, con, repo: str, dest: Destination) -> dict:
        read = self._status(con, repo, dest)
        state = self._profile_state(con, read)
        active = state == "active"
        return dict(policy=_POLICY, state=state, automatic_investigations=active,
                    editing_enabled=active and self._edit_status(con, read).decision == "enabled")

    def profile(self, repo: str, dest: Destination) -> dict:
        with self.transaction() as con:
            return self.profile_in_transaction(con, repo, dest)

    def _offline_status(self, con, repo):
        if con.execute("SELECT 1 FROM decisions WHERE repo=? AND provider NOT LIKE ?",
                       (repo, _EDIT_PREFIX + "%")).fetchone():
            return "account_unverified"
        return "disabled" if self._repo(con, repo)[1] else "missing"

    def offline_status(self, repo: str) -> str:
        with self.transaction() as con:
            return self._offline_status(con, repo)

    def decisions(self, repo: str, dest: Destination | None) -> tuple[str, str]:
        """Read both displayed grants from one repository generation."""
        with self.transaction() as con:
            return self.decisions_in_transaction(con, repo, dest)

    def decisions_in_transaction(self, con, repo, dest):
        personal = self._status(con, repo, personal_destination())
        if dest is None:
            read = self._offline_status(con, repo)
        elif dest == personal.dest:
            read = personal.decision
        else:
            read = self._status(con, repo, dest).decision
        return read, self._edit_status(con, personal).decision

    def effective_read_in_transaction(self, con, repo, dest):
        read = self._status(con, repo, dest)
        if dest.account_key is None and read.decision == "enabled":
            state = self._profile_state(con, read)
            if state != "active":
                return replace(read, decision=state)
        return read

    @staticmethod
    def vault_key(con: sqlite3.Connection) -> str | None:
        row = con.execute("SELECT repo FROM vault_reservation WHERE singleton=1").fetchone()
        return row[0] if row else None

    def reserve_vault(self, con: sqlite3.Connection, key: str | None) -> None:
        if key == self.vault_key(con):
            return
        if key is None:
            con.execute("DELETE FROM vault_reservation WHERE singleton=1")
            return
        if con.execute("SELECT 1 FROM decisions WHERE repo=? AND decision IN ('enabled', 'awaiting')", (key,)).fetchone():
            raise Blocked("vault_external_active")
        self._disable(con, key)
        con.execute("INSERT OR REPLACE INTO vault_reservation VALUES (1, ?)", (key,))

    @staticmethod
    def restore_in_transaction(con, repo, token):
        # Restore every scope of the pending form. Missing and disabled are implicit.
        con.execute("UPDATE decisions SET decision='declined', token=NULL, assignment=NULL, previous=NULL "
                    "WHERE repo=? AND token=? AND previous='declined'", (repo, token))
        con.execute("DELETE FROM decisions WHERE repo=? AND token=?", (repo, token))

    def begin(self, repo: str, dest: Destination, assignment: str, manual: bool,
              *, implementation: bool = False) -> Challenge | Grant | None:
        """For editing, return the effective decision when no form can open."""
        with self.transaction() as con:
            return self.begin_in_transaction(con, repo, dest, assignment, manual, implementation=implementation)

    def begin_in_transaction(self, con, repo, dest, assignment, manual, *, implementation=False,
                             allow_upgrade=True):
        if self.vault_key(con) == repo:
            raise Blocked("vault_reserved")
        if implementation and dest != personal_destination():
            raise Blocked("personal_destination_required")
        read = self._status(con, repo, dest)
        edit = self._edit_status(con, read)
        requested = []
        if dest.account_key is None:
            policy = self._policy_decision(con, read)
            if policy != "enabled":
                requested.append((self._policy_key(read), policy))
        upgrade = bool(requested) and read.decision == "enabled"
        if upgrade and not allow_upgrade:
            return None
        if read.decision != "enabled":
            requested.append((self._key(repo, dest), read.decision))
        scopes = _READ if requested else ()
        if implementation:
            if edit.decision != "enabled":
                requested.append((self._edit_key(repo, dest, read.generation), edit.decision))
            scopes += _EDIT
        if not requested:
            return edit if implementation else None
        legacy = self._legacy_restriction(con, repo, dest, assignment)
        if not manual and legacy:
            return replace(edit, decision=legacy) if implementation else None
        if not manual:
            for _, decision in requested:
                if decision != "missing":
                    return replace(edit, decision=decision) if implementation else None
            # An upgrade also covers retained decisions. Honor cancellations
            # recorded by clients that only knew the original scopes.
            keys = {key for key, _ in requested}
            if upgrade:
                keys.add(self._key(repo, dest))
                if implementation:
                    keys.add(self._edit_key(repo, dest, read.generation))
            if any(con.execute(
                "SELECT 1 FROM cancelled WHERE repo=? AND provider=? AND account=? AND model=? AND assignment=?",
                (*key, assignment),
            ).fetchone() for key in keys):
                return replace(edit, decision="cancelled") if implementation else None
        for key, decision in requested:
            if decision == "awaiting":
                pending = con.execute(
                    "SELECT token FROM decisions WHERE repo=? AND provider=? AND account=? AND model=?", key
                ).fetchone()
                if pending:
                    self.restore_in_transaction(con, repo, pending[0])
        challenge = Challenge(repo, dest, assignment, read.generation, "", scopes=scopes, legacy_restriction=legacy,
                              upgrade=upgrade, retain_editing=upgrade and edit.decision == "enabled",
                              edit_generation=edit.edit_generation if implementation or upgrade else None)
        token = challenge.token_prefix() + uuid4().hex
        for key, _ in requested:
            # A superseded form may have restored a prior refusal.
            con.execute(
                "INSERT OR REPLACE INTO decisions VALUES (?, ?, ?, ?, 'awaiting', ?, ?, "
                "(SELECT decision FROM decisions WHERE repo=? AND provider=? AND account=? AND model=?))",
                (*key, token, assignment, *key),
            )
        return replace(challenge, token=token)

    def decide(self, challenge: Challenge, answer: str, cancel: Event | None = None) -> Grant:
        with self.transaction(exclusive=cancel is not None and answer != "cancel") as con:
            return self.decide_in_transaction(con, challenge, answer, cancel)

    def decide_in_transaction(self, con, challenge, answer, cancel=None, *, for_plan=False):
        if challenge.assignment.startswith('plan/') != for_plan:
            raise Blocked("plan_decision_required")
        if answer not in ("accept", "decline", "cancel"):
            raise Blocked("invalid_consent_answer")
        repo, dest, token = challenge.repo, challenge.dest, challenge.token
        read = self._status(con, repo, dest)
        stale = Grant(repo, dest, "stale", challenge.generation)
        if (self.vault_key(con) == repo or read.generation != challenge.generation
                or challenge.scopes not in (_READ, _EDIT, _READ + _EDIT)
                or not token.startswith(challenge.token_prefix())):
            return stale
        keys = []
        if challenge.scopes != _EDIT:
            if dest.account_key is None:
                keys.append(self._policy_key(read))
            if not challenge.upgrade:
                keys.append(self._key(repo, dest))
        implementation = "implementation" in challenge.scopes
        if implementation and not challenge.retain_editing:
            keys.append(self._edit_key(repo, dest, read.generation))
        pending = con.execute(
            "SELECT repo, provider, account, model FROM decisions "
            "WHERE repo=? AND token=? AND assignment=? AND decision='awaiting'",
            (repo, token, challenge.assignment),
        ).fetchall()
        if not keys or set(map(tuple, pending)) != set(keys):
            return stale
        edit = self._edit_status(con, read)
        if ((challenge.scopes == _EDIT and self._profile_state(con, read) != "active")
                or (challenge.edit_generation is not None and challenge.edit_generation != edit.edit_generation)
                or (challenge.upgrade and (read.decision != "enabled"
                    or challenge.retain_editing != (edit.decision == "enabled")))
                or challenge.legacy_restriction != self._legacy_restriction(con, repo, dest, challenge.assignment)):
            self.restore_in_transaction(con, repo, token)
            return stale
        if cancel is not None and cancel.is_set():
            answer = "cancel"
        if answer == "accept":
            con.execute("UPDATE decisions SET decision='enabled', token=NULL, assignment=NULL, previous=NULL "
                        "WHERE repo=? AND token=?", (repo, token))
        else:
            self.restore_in_transaction(con, repo, token)
            # A combined refusal applies to editing only, preserving the read decision.
            if answer == "decline":
                con.execute("INSERT OR REPLACE INTO decisions VALUES (?, ?, ?, ?, 'declined', NULL, NULL, NULL)",
                            keys[-1])
            else:
                con.execute("INSERT OR IGNORE INTO cancelled VALUES (?, ?, ?, ?, ?)",
                            (*keys[-1], challenge.assignment))
        read = self._status(con, repo, dest)
        grant = self._edit_status(con, read) if implementation else read
        if challenge.upgrade and grant.decision == "enabled" and answer != "accept":
            return replace(grant, decision=self._profile_state(con, read))
        return grant

    def disable_implementation(self, repo: str) -> None:
        with self.transaction() as con:
            con.execute("INSERT INTO edit_generations VALUES (?, 1) "
                        "ON CONFLICT(repo) DO UPDATE SET generation=generation+1", (repo,))
            pattern = (repo, _EDIT_PREFIX + "%")
            pending = con.execute("SELECT DISTINCT token FROM decisions WHERE repo=? "
                                  "AND (provider LIKE ? OR token LIKE ?) AND decision='awaiting'",
                                  (*pattern, f"{_POLICY}/edit/%")).fetchall()
            for (token,) in pending:
                self.restore_in_transaction(con, repo, token)
            con.execute("DELETE FROM decisions WHERE repo=? AND provider LIKE ?", pattern)
            con.execute("DELETE FROM cancelled WHERE repo=? AND provider LIKE ?", pattern)

    def disable(self, repo: str) -> None:
        with self.transaction() as con:
            self._disable(con, repo)

    @staticmethod
    def _disable(con, repo):
        con.execute(
            "INSERT INTO repositories VALUES (?, 1, 1) "
            "ON CONFLICT(repo) DO UPDATE SET generation=generation+1, disabled=1",
            (repo,),
        )
        con.execute("DELETE FROM decisions WHERE repo=?", (repo,))
        con.execute("DELETE FROM cancelled WHERE repo=?", (repo,))

    def current_in_transaction(self, con, grant: Grant) -> bool:
        if self.vault_key(con) == grant.repo or grant.decision != "enabled":
            return False
        read = self._status(con, grant.repo, grant.dest)
        if grant.dest.account_key is None and self._profile_state(con, read) != "active":
            return False
        return (self._edit_status(con, read) if grant.edit_generation is not None else read) == grant

    def current(self, grant: Grant) -> bool:
        with self.transaction() as con:
            return self.current_in_transaction(con, grant)
