"""The ledger: one SQLite file that records, decides, executes and audits agent actions."""

from __future__ import annotations

import functools
import hashlib
import inspect
import json
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from .policy import ALLOW, APPROVE, DENY, Budget, Policy, Request

PENDING = "pending"
APPROVED = "approved"
REJECTED = "rejected"
EXPIRED = "expired"
EXECUTING = "executing"
SUCCEEDED = "succeeded"
FAILED = "failed"
UNKNOWN = "unknown"

SCHEMA = """
CREATE TABLE IF NOT EXISTS actions (
    id TEXT PRIMARY KEY,
    key TEXT UNIQUE NOT NULL,
    agent TEXT NOT NULL,
    action TEXT NOT NULL,
    args TEXT NOT NULL,
    amount TEXT,
    currency TEXT,
    category TEXT,
    idempotent INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    rule TEXT,
    reason TEXT,
    created_at REAL NOT NULL,
    decided_at REAL,
    decided_by TEXT,
    expires_at REAL,
    started_at REAL,
    finished_at REAL,
    lease_until REAL,
    attempts INTEGER NOT NULL DEFAULT 0,
    result TEXT,
    error TEXT,
    budget_state TEXT NOT NULL DEFAULT 'none',
    reserved_at REAL
);
CREATE INDEX IF NOT EXISTS actions_status ON actions(status);
CREATE INDEX IF NOT EXISTS actions_reserved ON actions(budget_state, reserved_at);
CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    action_id TEXT NOT NULL,
    event TEXT NOT NULL,
    status TEXT NOT NULL,
    actor TEXT NOT NULL,
    at REAL NOT NULL,
    data TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
GENESIS = "0" * 64


class LedgerError(Exception):
    """Base class for ledger errors."""


class ActionRejected(LedgerError):
    def __init__(self, action: Action) -> None:
        super().__init__(f"Action {action.action} ({action.id}) was {action.status}: {action.reason or 'no reason given'}.")
        self.action = action


class ApprovalRequired(LedgerError):
    def __init__(self, action: Action) -> None:
        amount = f" for {action.amount} {action.currency or ''}".rstrip() if action.amount is not None else ""
        super().__init__(
            f"Action {action.action}{amount} (id {action.id}) waits for approval by a person "
            f"({action.reason}). Tell the user and do not retry; it runs after approval."
        )
        self.action = action


class BudgetExceeded(LedgerError):
    pass


class InDoubt(LedgerError):
    """The action may or may not have taken effect; a person must resolve it."""


class InvalidState(LedgerError):
    pass


class OutcomeUnknown(Exception):
    """Raise from an executor when it cannot tell whether the action took effect."""


@dataclass
class Action:
    id: str
    key: str
    agent: str
    action: str
    args: dict[str, Any]
    amount: Decimal | None
    currency: str | None
    category: str | None
    idempotent: bool
    status: str
    rule: str | None
    reason: str | None
    created_at: float
    decided_at: float | None
    decided_by: str | None
    expires_at: float | None
    started_at: float | None
    finished_at: float | None
    lease_until: float | None
    attempts: int
    result: Any
    error: str | None
    budget_state: str
    reserved_at: float | None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["amount"] = None if self.amount is None else str(self.amount)
        return data


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str, separators=(",", ":"))


def _row_to_action(row: sqlite3.Row) -> Action:
    data = dict(row)
    data["args"] = json.loads(data["args"])
    data["amount"] = None if data["amount"] is None else Decimal(data["amount"])
    data["idempotent"] = bool(data["idempotent"])
    data["result"] = None if data["result"] is None else json.loads(data["result"])
    return Action(**data)


class Ledger:
    """Records every action an agent wants to take, decides it, runs it at most once, audits it.

    ``path`` is a SQLite file (or ``":memory:"``). Several processes may share
    one file. ``policy`` decides which actions run on their own, which wait for
    a person and which are refused, and holds the spending limits.
    """

    def __init__(
        self,
        path: str | Path = ":memory:",
        policy: Policy | None = None,
        *,
        clock: Callable[[], float] = time.time,
        lease: float = 300.0,
    ) -> None:
        self.path = str(path)
        self.clock = clock
        self.lease = lease
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, timeout=30, isolation_level=None, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        if self.path != ":memory:":
            self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA busy_timeout=30000")
        self._conn.executescript(SCHEMA)
        self.policy = policy or self._stored_policy() or Policy()
        if policy is not None:
            self._store_policy(policy)

    # ------------------------------------------------------------------ plumbing

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> Ledger:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("COMMIT")

    def _store_policy(self, policy: Policy) -> None:
        if any(rule.when is not None for rule in policy.rules):
            return
        data = {
            "rules": [{k: (str(v) if isinstance(v, Decimal) else v) for k, v in asdict(rule).items()
                       if k != "when" and v is not None} for rule in policy.rules],
            "budgets": [{k: (str(v) if isinstance(v, Decimal) else v) for k, v in asdict(budget).items()
                         if v is not None} for budget in policy.budgets],
            "default": policy.default,
            "approval_ttl": policy.approval_ttl,
        }
        with self._tx() as db:
            db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('policy', ?)", (json.dumps(data),))

    def _stored_policy(self) -> Policy | None:
        row = self._conn.execute("SELECT value FROM meta WHERE key = 'policy'").fetchone()
        return Policy.from_json(row["value"]) if row else None

    def _event(self, db: sqlite3.Connection, action_id: str, event: str, status: str, actor: str,
               data: Mapping[str, Any] | None = None) -> None:
        row = db.execute("SELECT seq, hash FROM events ORDER BY seq DESC LIMIT 1").fetchone()
        prev = row["hash"] if row else GENESIS
        seq = (row["seq"] if row else 0) + 1
        at = self.clock()
        payload = _canonical({"seq": seq, "action_id": action_id, "event": event, "status": status,
                              "actor": actor, "at": at, "data": data or {}})
        digest = hashlib.sha256((prev + payload).encode("utf-8")).hexdigest()
        db.execute(
            "INSERT INTO events(seq, action_id, event, status, actor, at, data, prev_hash, hash) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (seq, action_id, event, status, actor, at, _canonical(data or {}), prev, digest),
        )

    def _load(self, db: sqlite3.Connection, action_id: str) -> Action:
        row = db.execute("SELECT * FROM actions WHERE id = ? OR key = ?", (action_id, action_id)).fetchone()
        if row is None:
            raise LedgerError(f"no action with id {action_id}")
        return _row_to_action(row)

    def _set(self, db: sqlite3.Connection, action_id: str, **fields: Any) -> None:
        names = ", ".join(f"{name} = ?" for name in fields)
        db.execute(f"UPDATE actions SET {names} WHERE id = ?", (*fields.values(), action_id))

    # ------------------------------------------------------------------ budgets

    def _usage(self, db: sqlite3.Connection, budget: Budget, now: float) -> tuple[Decimal, int]:
        start = budget.period_start(now)
        rows = db.execute(
            "SELECT agent, action, args, amount, currency, category FROM actions "
            "WHERE budget_state IN ('reserved', 'spent') AND reserved_at >= ?",
            (start if start != float("-inf") else -1e300,),
        ).fetchall()
        total = Decimal(0)
        count = 0
        for row in rows:
            req = Request(row["agent"], row["action"], {}, None if row["amount"] is None else Decimal(row["amount"]),
                          row["currency"], row["category"])
            if not budget.applies(req):
                continue
            count += 1
            if req.amount is not None and (budget.currency is None or req.currency == budget.currency):
                total += req.amount
        return total, count

    def _exceeded(self, db: sqlite3.Connection, req: Request, now: float) -> list[Budget]:
        over = []
        for budget in self.policy.budgets:
            if not budget.applies(req):
                continue
            total, count = self._usage(db, budget, now)
            if (budget.limit is not None and req.amount is not None and total + req.amount > budget.limit) or (budget.max_count is not None and count + 1 > budget.max_count):
                over.append(budget)
        return over

    def budgets(self) -> list[dict[str, Any]]:
        """Current use of every budget in the policy."""
        out = []
        now = self.clock()
        with self._lock:
            for budget in self.policy.budgets:
                total, count = self._usage(self._conn, budget, now)
                out.append({
                    "budget": budget.label(), "period": budget.period,
                    "spent": str(total), "limit": None if budget.limit is None else str(budget.limit),
                    "currency": budget.currency, "count": count, "max_count": budget.max_count,
                })
        return out

    # ------------------------------------------------------------------ proposing and deciding

    @staticmethod
    def make_key(agent: str, action: str, args: Mapping[str, Any]) -> str:
        return hashlib.sha256(_canonical([agent, action, args]).encode("utf-8")).hexdigest()[:32]

    def propose(
        self,
        action: str,
        args: Mapping[str, Any] | None = None,
        *,
        agent: str = "agent",
        amount: Decimal | float | str | int | None = None,
        currency: str | None = None,
        category: str | None = None,
        key: str | None = None,
        idempotent: bool = False,
    ) -> Action:
        """Record an action an agent wants to take and decide it by the policy.

        The same ``key`` (by default derived from agent, action and arguments)
        always returns the same record, so an agent that repeats itself cannot
        create a second payment or a second e-mail.
        """
        args = dict(args or {})
        amount_dec = None if amount is None else Decimal(str(amount))
        key = key or self.make_key(agent, action, args)
        req = Request(agent, action, args, amount_dec, currency, category)
        with self._tx() as db:
            existing = db.execute("SELECT * FROM actions WHERE key = ?", (key,)).fetchone()
            if existing is not None:
                return _row_to_action(existing)
            now = self.clock()
            decision, rule = self.policy.decide(req)
            reason = f"rule '{rule}'"
            if decision == ALLOW:
                over = self._exceeded(db, req, now)
                if over:
                    decision = DENY if any(b.on_exceed == DENY for b in over) else APPROVE
                    reason = "budget '" + "', '".join(b.label() for b in over) + "' would be exceeded"
            status = {ALLOW: APPROVED, APPROVE: PENDING, DENY: REJECTED}[decision]
            action_id = uuid.uuid4().hex
            expires = now + self.policy.approval_ttl if status == PENDING and self.policy.approval_ttl else None
            db.execute(
                "INSERT INTO actions(id, key, agent, action, args, amount, currency, category, idempotent, "
                "status, rule, reason, created_at, decided_at, decided_by, expires_at, budget_state, reserved_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (action_id, key, agent, action, _canonical(args), None if amount_dec is None else str(amount_dec),
                 currency, category, int(idempotent), status, rule, reason, now,
                 now if status != PENDING else None, "policy" if status != PENDING else None, expires,
                 "reserved" if status == APPROVED else "none", now if status == APPROVED else None),
            )
            self._event(db, action_id, "proposed", status, agent,
                        {"action": action, "args": args, "amount": None if amount_dec is None else str(amount_dec),
                         "currency": currency, "category": category, "decision": decision, "reason": reason})
            return self._load(db, action_id)

    def approve(self, action_id: str, by: str, note: str = "", *, override_budget: bool = False) -> Action:
        """A person approves a pending action. Budgets are checked again at this moment."""
        with self._tx() as db:
            action = self._load(db, action_id)
            if action.status != PENDING:
                raise InvalidState(f"action {action.id} is {action.status}, not pending")
            now = self.clock()
            if action.expires_at is not None and now > action.expires_at:
                self._set(db, action.id, status=EXPIRED, decided_at=now, decided_by="policy",
                          reason="approval came after the deadline")
                self._event(db, action.id, "expired", EXPIRED, "policy", {})
                raise InvalidState(f"action {action.id} expired before approval")
            req = Request(action.agent, action.action, action.args, action.amount, action.currency, action.category)
            over = self._exceeded(db, req, now)
            if over and not override_budget:
                raise BudgetExceeded(
                    "approving would exceed budget '" + "', '".join(b.label() for b in over)
                    + "'; approve with override_budget=True to allow it anyway"
                )
            self._set(db, action.id, status=APPROVED, decided_at=now, decided_by=by,
                      reason=note or action.reason, budget_state="reserved", reserved_at=now)
            self._event(db, action.id, "approved", APPROVED, by,
                        {"note": note, "override_budget": bool(over and override_budget)})
            return self._load(db, action.id)

    def reject(self, action_id: str, by: str, reason: str = "") -> Action:
        with self._tx() as db:
            action = self._load(db, action_id)
            if action.status not in (PENDING, APPROVED):
                raise InvalidState(f"action {action.id} is {action.status} and cannot be rejected")
            now = self.clock()
            budget = "released" if action.budget_state == "reserved" else action.budget_state
            self._set(db, action.id, status=REJECTED, decided_at=now, decided_by=by, reason=reason,
                      budget_state=budget)
            self._event(db, action.id, "rejected", REJECTED, by, {"reason": reason})
            return self._load(db, action.id)

    def expire(self) -> list[Action]:
        """Mark pending actions whose approval deadline passed as expired."""
        with self._tx() as db:
            now = self.clock()
            rows = db.execute("SELECT id FROM actions WHERE status = ? AND expires_at IS NOT NULL AND expires_at < ?",
                              (PENDING, now)).fetchall()
            for row in rows:
                self._set(db, row["id"], status=EXPIRED, decided_at=now, decided_by="policy",
                          reason="no decision before the deadline")
                self._event(db, row["id"], "expired", EXPIRED, "policy", {})
            return [self._load(db, row["id"]) for row in rows]

    # ------------------------------------------------------------------ executing

    def execute(self, action_id: str, executor: Callable[[Action], Any], *, retry_failed: bool = False) -> Any:
        """Run an approved action at most once and record the outcome.

        A succeeded action returns its stored result without running again. An
        action whose earlier run was interrupted is ``unknown`` and runs again
        only if it was proposed as ``idempotent`` (the executor passes
        ``action.key`` to a service that removes duplicates); otherwise
        :class:`InDoubt` is raised until a person calls :meth:`resolve`.
        Raise :class:`OutcomeUnknown` from the executor when it cannot tell
        whether the action took effect.
        """
        with self._tx() as db:
            action = self._load(db, action_id)
            now = self.clock()
            if action.status == SUCCEEDED:
                return action.result
            if action.status == EXECUTING:
                if action.lease_until is not None and now < action.lease_until:
                    raise InDoubt(f"action {action.id} is being executed right now")
                self._set(db, action.id, status=UNKNOWN, error="execution was interrupted")
                self._event(db, action.id, "interrupted", UNKNOWN, "ledger", {})
                action = self._load(db, action.id)
            if action.status == UNKNOWN and not action.idempotent:
                raise InDoubt(f"action {action.id} may already have taken effect; resolve it first")
            if action.status == FAILED and not retry_failed:
                raise InvalidState(f"action {action.id} failed: {action.error}")
            if action.status == PENDING:
                raise ApprovalRequired(action)
            if action.status in (REJECTED, EXPIRED):
                raise ActionRejected(action)
            if action.status == FAILED:
                req = Request(action.agent, action.action, action.args, action.amount, action.currency, action.category)
                if self._exceeded(db, req, now):
                    raise BudgetExceeded(f"retrying action {action.id} would exceed a budget")
                self._set(db, action.id, budget_state="reserved", reserved_at=now)
            self._set(db, action.id, status=EXECUTING, started_at=now, lease_until=now + self.lease,
                      attempts=action.attempts + 1, error=None)
            self._event(db, action.id, "started", EXECUTING, "executor", {"attempt": action.attempts + 1})
            action = self._load(db, action.id)
        try:
            result = executor(action)
        except OutcomeUnknown as error:
            with self._tx() as db:
                self._set(db, action.id, status=UNKNOWN, error=str(error), finished_at=self.clock())
                self._event(db, action.id, "outcome_unknown", UNKNOWN, "executor", {"error": str(error)})
            raise InDoubt(f"action {action.id} may or may not have taken effect: {error}") from error
        except Exception as error:
            with self._tx() as db:
                self._set(db, action.id, status=FAILED, error=f"{type(error).__name__}: {error}",
                          finished_at=self.clock(), budget_state="released")
                self._event(db, action.id, "failed", FAILED, "executor", {"error": f"{type(error).__name__}: {error}"})
            raise
        with self._tx() as db:
            self._set(db, action.id, status=SUCCEEDED, result=_canonical(result), finished_at=self.clock(),
                      budget_state="spent", lease_until=None)
            self._event(db, action.id, "succeeded", SUCCEEDED, "executor", {})
        return json.loads(_canonical(result))

    def resolve(self, action_id: str, outcome: str, by: str, *, result: Any = None, note: str = "") -> Action:
        """A person states what really happened to an ``unknown`` or stuck action."""
        if outcome not in (SUCCEEDED, FAILED):
            raise ValueError("outcome must be 'succeeded' or 'failed'")
        with self._tx() as db:
            action = self._load(db, action_id)
            if action.status not in (UNKNOWN, EXECUTING):
                raise InvalidState(f"action {action.id} is {action.status}; only unknown actions are resolved")
            budget = "spent" if outcome == SUCCEEDED else "released"
            self._set(db, action.id, status=outcome, finished_at=self.clock(), budget_state=budget,
                      result=_canonical(result) if result is not None else action.result and _canonical(action.result),
                      lease_until=None)
            self._event(db, action.id, "resolved", outcome, by, {"note": note})
            return self._load(db, action.id)

    def recover(self) -> list[Action]:
        """After a crash: actions left executing past their lease become ``unknown``."""
        with self._tx() as db:
            now = self.clock()
            rows = db.execute("SELECT id FROM actions WHERE status = ? AND lease_until < ?", (EXECUTING, now)).fetchall()
            for row in rows:
                self._set(db, row["id"], status=UNKNOWN, error="execution was interrupted")
                self._event(db, row["id"], "interrupted", UNKNOWN, "ledger", {})
            return [self._load(db, row["id"]) for row in rows]

    def run(self, action: str, args: Mapping[str, Any] | None, executor: Callable[[Action], Any], **propose: Any) -> Any:
        """Propose and, if allowed, execute in one call. Raises ApprovalRequired or ActionRejected otherwise."""
        record = self.propose(action, args, **propose)
        if record.status in (PENDING,):
            raise ApprovalRequired(record)
        if record.status in (REJECTED, EXPIRED):
            raise ActionRejected(record)
        return self.execute(record.id, executor)

    def drain(self, handlers: Mapping[str, Callable[[Action], Any]]) -> list[tuple[Action, Any]]:
        """Execute every approved action that has a handler, for example after people approved them."""
        with self._lock:
            rows = self._conn.execute("SELECT id, action FROM actions WHERE status = ? ORDER BY created_at",
                                      (APPROVED,)).fetchall()
        done = []
        for row in rows:
            handler = handlers.get(row["action"])
            if handler is None:
                continue
            try:
                result = self.execute(row["id"], handler)
            except Exception as error:
                result = error
            done.append((self.get(row["id"]), result))
        return done

    def guard(self, action: str | None = None, *, agent: str = "agent", amount: str | Callable[[dict], Any] | None = None,
              currency: str | Callable[[dict], Any] | None = None, category: str | None = None,
              idempotent: bool = False) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        """Decorator for a tool function: every call goes through the ledger.

        ``amount`` and ``currency`` name an argument of the tool (or are
        functions of its arguments). When the policy needs a person, the call
        raises :class:`ApprovalRequired` with a message for the agent.
        """

        def pick_amount(values: dict) -> Any:
            if callable(amount):
                return amount(values)
            return values.get(amount) if isinstance(amount, str) else None

        def pick_currency(values: dict) -> Any:
            if callable(currency):
                return currency(values)
            return values.get(currency, currency) if isinstance(currency, str) else None

        def decorate(fn: Callable[..., Any]) -> Callable[..., Any]:
            name = action or fn.__name__
            signature = inspect.signature(fn)

            @functools.wraps(fn)
            def wrapper(*args: Any, **kwargs: Any) -> Any:
                bound = signature.bind(*args, **kwargs)
                bound.apply_defaults()
                values = dict(bound.arguments)
                return self.run(
                    name, values, lambda act: fn(**act.args), agent=agent,
                    amount=pick_amount(values), currency=pick_currency(values),
                    category=category, idempotent=idempotent,
                )

            return wrapper

        return decorate

    # ------------------------------------------------------------------ reading

    def get(self, action_id: str) -> Action:
        with self._lock:
            return self._load(self._conn, action_id)

    def pending(self) -> list[Action]:
        return self.history(status=PENDING, limit=1000, oldest_first=True)

    def history(self, *, agent: str | None = None, status: str | None = None, limit: int = 100,
                oldest_first: bool = False) -> list[Action]:
        query = "SELECT * FROM actions WHERE 1 = 1"
        params: list[Any] = []
        if agent:
            query += " AND agent = ?"
            params.append(agent)
        if status:
            query += " AND status = ?"
            params.append(status)
        query += f" ORDER BY created_at {'ASC' if oldest_first else 'DESC'} LIMIT ?"
        params.append(limit)
        with self._lock:
            return [_row_to_action(row) for row in self._conn.execute(query, params).fetchall()]

    def events(self, action_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if action_id:
                action = self._load(self._conn, action_id)
                rows = self._conn.execute("SELECT * FROM events WHERE action_id = ? ORDER BY seq", (action.id,))
            else:
                rows = self._conn.execute("SELECT * FROM events ORDER BY seq")
            return [{**dict(row), "data": json.loads(row["data"])} for row in rows.fetchall()]

    def verify(self) -> tuple[bool, str]:
        """Check the hash chain of the history and that every action matches its last event."""
        prev = GENESIS
        expected_seq = 1
        last_status: dict[str, str] = {}
        with self._lock:
            rows = self._conn.execute("SELECT * FROM events ORDER BY seq").fetchall()
            actions = {row["id"]: row["status"] for row in self._conn.execute("SELECT id, status FROM actions")}
        for row in rows:
            if row["seq"] != expected_seq:
                return False, f"event {expected_seq} is missing"
            if row["prev_hash"] != prev:
                return False, f"event {row['seq']} does not follow the previous event"
            payload = _canonical({"seq": row["seq"], "action_id": row["action_id"], "event": row["event"],
                                  "status": row["status"], "actor": row["actor"], "at": row["at"],
                                  "data": json.loads(row["data"])})
            digest = hashlib.sha256((prev + payload).encode("utf-8")).hexdigest()
            if digest != row["hash"]:
                return False, f"event {row['seq']} was changed"
            prev = digest
            expected_seq += 1
            last_status[row["action_id"]] = row["status"]
        for action_id, status in actions.items():
            if last_status.get(action_id) != status:
                return False, f"action {action_id} has status {status} without a matching event"
        return True, f"{len(rows)} events, chain intact, head {prev[:16]}"
