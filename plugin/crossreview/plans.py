"""Private, immutable plan authorizations on exact Git checkouts."""

from dataclasses import asdict, dataclass, replace
from hashlib import sha256
import json
from pathlib import Path
import stat
from time import time
from unicodedata import normalize
from uuid import uuid4

from .contracts import Blocked, implementation_path
from .provider import Destination, personal_destination
from .repository import Repo, checkout_identity, git, resolve
from .screen import screen_metadata
from .state import CONSENT_TIMEOUT, Challenge, Grant, Store


@dataclass(frozen=True)
class PlanTerms:
    name: str
    scope: str
    completion: str
    document: str | None = None


@dataclass(frozen=True)
class PlanTarget:
    root: str
    worktree_id: str
    root_dev: int
    root_ino: int
    admin_dev: int
    admin_ino: int
    ref: str | None
    head: str

    def require_match(self, current: 'PlanTarget') -> None:
        if replace(self, head=current.head) != current:
            raise Blocked('plan_checkout_changed')
        try:
            git(Path(self.root), 'merge-base', '--is-ancestor', self.head, current.head)
        except Blocked as exc:
            raise Blocked('plan_ancestry_unverified') from exc


def _document(root: Path, name: str) -> None:
    screen_metadata(name, 512, path=True)
    implementation_path(name)
    path = root
    try:
        for component in Path(name).parts:
            path = path / component
            if path.is_symlink():
                raise Blocked('unsafe_plan_document')
        if not stat.S_ISREG(path.lstat().st_mode):
            raise Blocked('unsafe_plan_document')
    except OSError as exc:
        raise Blocked('plan_document_unavailable') from exc


def target(repo: Repo, terms: PlanTerms) -> PlanTarget:
    if not isinstance(terms, PlanTerms):
        raise Blocked('invalid_plan_terms')
    screen_metadata(terms.name, 128)
    screen_metadata(terms.scope, 1024)
    screen_metadata(terms.completion, 512)
    if terms.document is not None:
        _document(repo.root, terms.document)
    root, admin, ref = checkout_identity(repo)
    if ref is not None:
        screen_metadata(ref, 512)
    screen_metadata(str(repo.root), 4096)
    return PlanTarget(str(repo.root), repo.worktree_id, root.st_dev, root.st_ino,
                      admin.st_dev, admin.st_ino, ref, repo.head)


@dataclass(frozen=True, kw_only=True)
class PlanChallenge(Challenge):
    terms: PlanTerms
    checkout: PlanTarget
    policy: str


def _digest(data) -> str:
    return sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def _normalized(name: str) -> str:
    return ' '.join(normalize('NFKC', name).casefold().split())


class Plans:
    def __init__(self, store: Store):
        self.store = store
        with store.transaction() as con:
            con.execute("""CREATE TABLE IF NOT EXISTS plans (
                id TEXT PRIMARY KEY, repo TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL,
                policy TEXT NOT NULL, generation INTEGER NOT NULL, edit_generation INTEGER NOT NULL,
                name_key TEXT NOT NULL, terms TEXT NOT NULL, target TEXT NOT NULL,
                created REAL NOT NULL, state TEXT NOT NULL, closed REAL
            )""")
            con.execute("CREATE UNIQUE INDEX IF NOT EXISTS active_plan ON plans(repo, name_key) "
                        "WHERE state='active'")
            con.execute("CREATE INDEX IF NOT EXISTS plan_history ON plans(repo)")
            con.execute("""CREATE TABLE IF NOT EXISTS plan_requests (
                repo TEXT, request TEXT, name_key TEXT, signature TEXT, state TEXT, plan_id TEXT,
                binding TEXT, token TEXT, expires REAL, generation INTEGER, edit_generation INTEGER,
                PRIMARY KEY (repo, request)
            )""")

    def invalidate(self, con, repo: str) -> Grant:
        """Observe changes by older clients too. Never invalidate against caller-supplied generations."""
        dest = personal_destination()
        edit = self.store.edit_in_transaction(con, repo, dest)
        policy = self.store.profile_in_transaction(con, repo, dest)['policy']
        now = time()
        con.execute("UPDATE plans SET state='invalidated', closed=? WHERE repo=? AND state='active' "
                    "AND (generation<>? OR edit_generation<>? OR policy<>? OR provider<>? OR model<>?)",
                    (now, repo, edit.generation, edit.edit_generation, policy, dest.provider, dest.model))
        stale = con.execute("SELECT token FROM plan_requests WHERE repo=? AND token IS NOT NULL "
                            "AND (expires<=? OR generation<>? OR edit_generation<>?)",
                            (repo, now, edit.generation, edit.edit_generation)).fetchall()
        for (token,) in stale:
            self.store.restore_in_transaction(con, repo, token)
            con.execute("UPDATE plan_requests SET state='stale', token=NULL WHERE repo=? AND token=?",
                        (repo, token))
        return edit

    def require_active(self, con, plan_id: str, grant: Grant) -> None:
        """Check persisted authority only, including for recovery after a checkout disappears."""
        if (grant.edit_generation is None or grant.dest != personal_destination()
                or not self.store.current_in_transaction(con, grant)):
            raise Blocked('authorization_withdrawn')
        policy = self.store.profile_in_transaction(con, grant.repo, grant.dest)['policy']
        if not con.execute("SELECT 1 FROM plans WHERE id=? AND repo=? AND state='active' "
                           "AND provider=? AND model=? AND policy=? AND generation=? AND edit_generation=?",
                           (plan_id, grant.repo, grant.dest.provider, grant.dest.model, policy,
                            grant.generation, grant.edit_generation)).fetchone():
            raise Blocked('plan_inactive')

    def _binding(self, con, plan_id, grant):
        self.require_active(con, plan_id, grant)
        return con.execute("SELECT terms, target FROM plans WHERE id=?", (plan_id,)).fetchone()

    def edit_grant(self, repo: Repo, plan_id: str, dest: Destination) -> Grant:
        """Check immutable terms outside the write lock, then confirm live authority."""
        with self.store.transaction() as con:
            grant = self.store.edit_in_transaction(con, repo.key, dest)
            terms, checkout = self._binding(con, plan_id, grant)
        self._match(repo, grant.repo, terms, checkout)
        with self.store.transaction() as con:
            self.require_active(con, plan_id, grant)
        return grant

    def require_current(self, con, repo: Repo, plan_id: str, grant: Grant) -> None:
        terms, checkout = self._binding(con, plan_id, grant)
        self._match(repo, grant.repo, terms, checkout)

    @staticmethod
    def _match(repo, key, terms, checkout):
        if repo.key != key:
            raise Blocked('plan_checkout_changed')
        approved = PlanTarget(**json.loads(checkout))
        approved.require_match(target(repo, PlanTerms(**json.loads(terms))))

    def require_registered(self, con, plan_id: str, grant: Grant) -> Repo:
        """Re-resolve the issued target inside a receipt transition."""
        terms, raw = self._binding(con, plan_id, grant)
        approved = PlanTarget(**json.loads(raw))
        repo = resolve(Path(approved.root), approved.worktree_id)
        self._match(repo, grant.repo, terms, raw)
        return repo

    def inspect_targets(self, repo: Repo, rows) -> dict[str, str | None]:
        """Inspect immutable bindings outside SQLite. Share Git resolution only within this page."""
        selected = {}
        reasons = {}
        for row in rows:
            if row['state'] != 'active':
                continue
            worktree = json.loads(row['target'])['worktree_id']
            if worktree not in selected:
                try:
                    selected[worktree] = resolve(repo.root, worktree)
                except Blocked as exc:
                    selected[worktree] = exc.code
            checkout = selected[worktree]
            if isinstance(checkout, str):
                reasons[row['id']] = checkout
                continue
            try:
                self._match(checkout, repo.key, row['terms'], row['target'])
                reasons[row['id']] = None
            except Blocked as exc:
                reasons[row['id']] = exc.code
        return reasons

    def describe(self, con, row, edit: Grant, inspections, *, compact=False) -> dict:
        """Recheck stored authority after Git inspection. Newly listed grants need a fresh inspection."""
        terms = json.loads(row['terms'])
        checkout = json.loads(row['target'])
        state = row['state']
        reason = state
        if state == 'active':
            try:
                self.require_active(con, row['id'], edit)
                reason = inspections.get(row['id'], 'plan_status_changed')
            except Blocked as exc:
                reason = exc.code
        detail = dict(plan_id=row['id'], state=state, created=row['created'], closed=row['closed'],
                      applicable=reason is None, reason=reason, name=terms['name'])
        if compact:
            target_fields = ('root', 'worktree_id', 'ref', 'head')
            return dict(detail, completion=terms['completion'], target={k: checkout[k] for k in target_fields})
        return dict(detail, terms=terms, target=checkout)

    def begin(self, repo, dest, terms, checkout, project, request_id):
        screen_metadata(request_id, 256)
        screen_metadata(project, 4096)
        if dest != personal_destination():
            raise Blocked('personal_destination_required')
        key = repo.key
        request = 'plan/' + _digest(request_id)
        name = _normalized(terms.name)
        # Descendant commits can reuse a grant. A pending form binds its exact starting commit below.
        signature = _digest((asdict(terms), asdict(replace(checkout, head=''))))
        with self.store.transaction() as con:
            if self.store.vault_key(con) == key:
                raise Blocked('vault_reserved')
            edit = self.invalidate(con, key)
            previous = con.execute("SELECT signature, state, plan_id FROM plan_requests "
                                   "WHERE repo=? AND request=?", (key, request)).fetchone()
            if previous:
                fingerprint, state, plan_id = previous
                if signature != fingerprint:
                    raise Blocked('plan_request_conflict')
                if not plan_id:
                    return dict(state=state)
                if not con.execute("SELECT 1 FROM plans WHERE id=? AND state='active'", (plan_id,)).fetchone():
                    return dict(state='stale')
                self.require_current(con, repo, plan_id, edit)
                return dict(state='active', plan_id=plan_id)

            active = con.execute("SELECT id, terms FROM plans WHERE repo=? AND name_key=? AND state='active'",
                                 (key, name)).fetchone()
            if active:
                plan_id, approved = active
                if terms != PlanTerms(**json.loads(approved)):
                    raise Blocked('plan_name_conflict')
                self.require_current(con, repo, plan_id, edit)
                con.execute("INSERT INTO plan_requests (repo, request, name_key, signature, state, plan_id) "
                            "VALUES (?, ?, ?, ?, 'active', ?)", (key, request, name, signature, plan_id))
                return dict(state='active', plan_id=plan_id)

            def suppress_overlap():
                # Only the other request owns a pending form. Consume this ID now
                # so a replay cannot open a new form after the other one closes.
                con.execute("INSERT INTO plan_requests (repo, request, name_key, signature, state) "
                            "VALUES (?, ?, ?, ?, 'stale')", (key, request, name, signature))
                return dict(state='awaiting')

            if con.execute("SELECT 1 FROM plan_requests WHERE repo=? AND name_key=? AND token IS NOT NULL",
                           (key, name)).fetchone():
                return suppress_overlap()
            prerequisite = self.store.begin_in_transaction(con, key, dest, request, False, implementation=True)
            if isinstance(prerequisite, Grant):
                if prerequisite.decision == 'awaiting':
                    return suppress_overlap()
                if not self.store.current_in_transaction(con, prerequisite):
                    raise Blocked('explicit_enable_required')
                prerequisite = Challenge(key, dest, request, edit.generation, uuid4().hex,
                                         scopes=(), edit_generation=edit.edit_generation)
            policy = self.store.profile_in_transaction(con, key, dest)['policy']
            challenge = PlanChallenge(**vars(replace(prerequisite, project=project, target=checkout.root)),
                                      terms=terms, checkout=checkout, policy=policy)
            con.execute("INSERT INTO plan_requests VALUES (?, ?, ?, ?, 'awaiting', NULL, ?, ?, ?, ?, ?)",
                        (key, request, name, signature, _digest(asdict(challenge)), challenge.token,
                         time() + CONSENT_TIMEOUT, edit.generation, edit.edit_generation))
            return challenge

    def decide(self, challenge, answer, cancel, verify):
        key, request = challenge.repo, challenge.assignment
        with self.store.transaction(exclusive=True) as con:
            row = con.execute("SELECT expires FROM plan_requests WHERE repo=? AND request=? "
                              "AND token=? AND binding=? AND state='awaiting'",
                              (key, request, challenge.token, _digest(asdict(challenge)))).fetchone()
            if not row:
                return dict(state='stale')
            state = {'decline': 'declined', 'form_unavailable': 'form_unavailable',
                     'timeout': 'form_unavailable', 'cancel': 'cancelled'}.get(answer, 'stale')
            policy = self.store.profile_in_transaction(con, key, challenge.dest)['policy']
            if (answer == 'accept' and not cancel.is_set() and row[0] > time()
                    and policy == challenge.policy and verify()):
                edit = self.store.edit_in_transaction(con, key, challenge.dest)
                if challenge.scopes:
                    edit = self.store.decide_in_transaction(con, challenge, 'accept', cancel, for_plan=True)
                if (edit.generation == challenge.generation and edit.edit_generation == challenge.edit_generation
                        and self.store.current_in_transaction(con, edit)):
                    plan_id = 'pl_' + uuid4().hex
                    con.execute("INSERT INTO plans VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', NULL)",
                                (plan_id, key, edit.dest.provider, edit.dest.model, challenge.policy,
                                 edit.generation, edit.edit_generation, _normalized(challenge.terms.name),
                                 json.dumps(asdict(challenge.terms)), json.dumps(asdict(challenge.checkout)), time()))
                    con.execute("UPDATE plan_requests SET state='active', plan_id=?, token=NULL "
                                "WHERE repo=? AND request=?", (plan_id, key, request))
                    if cancel.is_set() or row[0] <= time():
                        raise Blocked('plan_cancelled')
                    return dict(state='active', plan_id=plan_id)
            # A plan refusal never changes the repository decision or its suppression rules.
            self.store.restore_in_transaction(con, key, challenge.token)
            if cancel.is_set():
                state = 'cancelled'
            con.execute("UPDATE plan_requests SET state=?, token=NULL WHERE repo=? AND request=?",
                        (state, key, request))
            return dict(state=state)
