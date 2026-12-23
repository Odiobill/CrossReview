"""Private, transactional consent state shared across controller processes."""

from contextlib import contextmanager
from dataclasses import dataclass
import os
import fcntl
from pathlib import Path
import sqlite3
import stat
from threading import Event
from uuid import uuid4

from .contracts import Blocked
from .provider import Destination


@dataclass(frozen=True)
class Grant:
    repo: str
    dest: Destination
    decision: str
    generation: int


@dataclass(frozen=True)
class Challenge:
    repo: str
    dest: Destination
    assignment: str
    generation: int
    token: str
    project: str = ""
    target: str = ""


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
                    con.execute("CREATE TABLE IF NOT EXISTS vault_reservation ("
                                "singleton INTEGER PRIMARY KEY CHECK(singleton=1), repo TEXT NOT NULL)")
            finally:
                os.close(lock)
        except (OSError, sqlite3.Error) as exc:
            raise Blocked("state_unreadable") from exc

    @contextmanager
    def transaction(self):
        """Hold the write lock across a consent check and a receipt transition."""
        con = None
        try:
            _private(self.path.parent, True)
            info = _private(self.path)
            if (info.st_dev, info.st_ino) != self.identity:
                raise Blocked("state_unreadable")
            for suffix in ("-journal", "-wal", "-shm"):
                sidecar = Path(str(self.path) + suffix)
                if sidecar.exists() or sidecar.is_symlink():
                    _private(sidecar)
            con = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, isolation_level=None)
            con.execute("BEGIN IMMEDIATE")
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
            return repo, f"{dest.provider}/personal-v2", "", dest.model
        return repo, dest.provider, dest.account_key, dest.model

    @staticmethod
    def _repo(con, repo):
        return con.execute("SELECT generation, disabled FROM repositories WHERE repo=?", (repo,)).fetchone() or (0, 0)

    def _status(self, con, repo, dest):
        generation, disabled = self._repo(con, repo)
        row = con.execute(
            "SELECT decision FROM decisions WHERE repo=? AND provider=? AND account=? AND model=?",
            self._key(repo, dest),
        ).fetchone()
        if row is None and not disabled and dest.account_key is None:
            # Carry over restrictions from account-bound and narrow personal
            # consent. Neither granted access to the native profile and worktree.
            row = con.execute(
                "SELECT decision FROM decisions WHERE repo=? AND provider IN (?, ?) "
                "AND decision IN ('declined', 'awaiting') ORDER BY decision='declined' DESC LIMIT 1",
                (repo, dest.provider, f"{dest.provider}/personal-v1"),
            ).fetchone()
        return Grant(repo, dest, row[0] if row else ("disabled" if disabled else "missing"), generation)

    def status(self, repo: str, dest: Destination) -> Grant:
        with self.transaction() as con:
            return self._status(con, repo, dest)

    def offline_status(self, repo: str) -> str:
        with self.transaction() as con:
            if con.execute("SELECT 1 FROM decisions WHERE repo=?", (repo,)).fetchone():
                return "account_unverified"
            return "disabled" if self._repo(con, repo)[1] else "missing"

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

    def begin(self, repo: str, dest: Destination, assignment: str, manual: bool) -> Challenge | None:
        with self.transaction() as con:
            if self.vault_key(con) == repo:
                raise Blocked("vault_reserved")
            grant = self._status(con, repo, dest)
            key = self._key(repo, dest)
            if grant.decision == "enabled" or (not manual and grant.decision != "missing"):
                return None
            if not manual and con.execute(
                "SELECT 1 FROM cancelled WHERE repo=? AND provider=? AND account=? AND model=? AND assignment=?",
                (*key, assignment),
            ).fetchone():
                return None
            if not manual and dest.account_key is None and con.execute(
                "SELECT 1 FROM cancelled WHERE repo=? AND provider IN (?, ?) AND assignment=?",
                (repo, dest.provider, f"{dest.provider}/personal-v1", assignment),
            ).fetchone():
                return None
            previous = grant.decision
            if previous == "awaiting":
                pending = con.execute(
                    "SELECT previous FROM decisions WHERE repo=? AND provider=? AND account=? AND model=?",
                    key,
                ).fetchone()
                # A legacy pending form lives under its own key.
                previous = pending[0] if pending else "missing"
            token = uuid4().hex
            con.execute(
                "INSERT OR REPLACE INTO decisions VALUES (?, ?, ?, ?, 'awaiting', ?, ?, ?)",
                (*key, token, assignment, previous),
            )
            return Challenge(repo, dest, assignment, grant.generation, token)

    def decide(self, challenge: Challenge, answer: str, cancel: Event | None = None) -> Grant:
        if answer not in ("accept", "decline", "cancel"):
            raise Blocked("invalid_consent_answer")
        repo, dest = challenge.repo, challenge.dest
        with self.transaction() as con:
            grant = self._status(con, repo, dest)
            key = self._key(repo, dest)
            row = con.execute(
                "SELECT token, assignment, previous FROM decisions WHERE repo=? AND provider=? AND account=? AND model=?",
                key,
            ).fetchone()
            if (self.vault_key(con) == repo or grant.generation != challenge.generation or grant.decision != "awaiting"
                    or row is None or row[:2] != (challenge.token, challenge.assignment)):
                return Grant(repo, dest, "stale", challenge.generation)
            if cancel is not None and cancel.is_set():
                answer = "cancel"
            if answer == "cancel":
                if row[2] == "declined":
                    con.execute(
                        "UPDATE decisions SET decision='declined', token=NULL, assignment=NULL, previous=NULL "
                        "WHERE repo=? AND provider=? AND account=? AND model=?", key
                    )
                else:
                    con.execute("DELETE FROM decisions WHERE repo=? AND provider=? AND account=? AND model=?", key)
                con.execute("INSERT OR IGNORE INTO cancelled VALUES (?, ?, ?, ?, ?)", (*key, challenge.assignment))
            else:
                con.execute(
                    "UPDATE decisions SET decision=?, token=NULL, assignment=NULL, previous=NULL "
                    "WHERE repo=? AND provider=? AND account=? AND model=?",
                    ("enabled" if answer == "accept" else "declined", *key),
                )
            return self._status(con, repo, dest)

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
        return (self.vault_key(con) != grant.repo and grant.decision == "enabled"
                and self._status(con, grant.repo, grant.dest) == grant)

    def current(self, grant: Grant) -> bool:
        with self.transaction() as con:
            return self.current_in_transaction(con, grant)
