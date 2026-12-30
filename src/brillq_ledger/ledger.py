"""The ledger: one SQLite file that records, decides, executes and audits agent actions."""

from __future__ import annotations

import functools
import hashlib
import inspect
import json
import re
import sqlite3
import threading
import time
import uuid
from collections.abc import Awaitable, Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from decimal import ROUND_CEILING, Decimal, InvalidOperation, localcontext
from pathlib import Path
from typing import Any

from .policy import ALLOW, APPROVE, DENY, Budget, Policy, Request, to_decimal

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
    in_doubt INTEGER NOT NULL DEFAULT 0,
    result TEXT,
    error TEXT,
    budget_state TEXT NOT NULL DEFAULT 'none',
    reserved_at REAL
);
CREATE INDEX IF NOT EXISTS actions_status ON actions(status);
CREATE INDEX IF NOT EXISTS actions_reserved
    ON actions(budget_state, reserved_at, agent, action, category, currency, amount);
CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    action_id TEXT NOT NULL,
    event TEXT NOT NULL,
    status TEXT NOT NULL,
    actor TEXT NOT NULL,
    at REAL NOT NULL,
    data TEXT NOT NULL,
    state_hash TEXT NOT NULL,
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
    in_doubt: bool = False

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["amount"] = None if self.amount is None else str(self.amount)
        return data


_ADDRESS = re.compile(r" at 0x[0-9A-Fa-f]+>")


def _encode(value: Any) -> Any:
    """JSON form of an argument that JSON has no type for; it must be the same every time."""
    if isinstance(value, (set, frozenset)):
        return sorted(value, key=_canonical)
    text = str(value)
    if _ADDRESS.search(text):
        raise TypeError(f"an argument of type {type(value).__name__} cannot be recorded: its text differs "
                        "from run to run, so a repeated request would not be recognised")
    return text


def _canonical(value: Any, default: Callable[[Any], Any] = _encode) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=default, separators=(",", ":"))


def _storable(value: Any) -> str:
    """JSON text of a result. The action has already run, so this never fails."""
    try:
        text = _canonical(value, default=str)
    except Exception:
        try:
            text = _canonical(repr(value))
        except Exception:
            text = _canonical(f"<{type(value).__name__}>")
    return text.encode("utf-8", "replace").decode("utf-8")


def _message(error: BaseException) -> str:
    try:
        text = str(error)
    except Exception:
        text = "no message"
    return text.encode("utf-8", "replace").decode("utf-8")


def _amount(value: Decimal | float | str | int | None) -> Decimal | None:
    if value is None:
        return None
    try:
        amount = Decimal(str(value).strip())
    except InvalidOperation:
        raise ValueError(f"amount must be a number, got {value!r}") from None
    if not amount.is_finite() or amount < 0:
        raise ValueError(f"amount must be zero or more, got {value!r}")
    if -1 < amount.adjusted() < 30 and amount == amount.to_integral_value():
        return Decimal(f"{amount:f}")
    return amount


def _same_numbers(value: Any) -> Any:
    """The value with 40.0 and Decimal("40") written as 40, so that equal requests get equal keys."""
    if isinstance(value, (float, Decimal)):
        number = Decimal(str(value))
        if not number.is_finite() or number.adjusted() > 30:
            return value
        return int(number) if number == number.to_integral_value() else f"{number:f}".rstrip("0")
    if isinstance(value, Mapping):
        return {key: _same_numbers(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_same_numbers(item) for item in value]
    return value


def _needs_event_loop(fn: Callable[..., Any]) -> bool:
    return any(inspect.iscoroutinefunction(f) or inspect.isasyncgenfunction(f) or inspect.isgeneratorfunction(f)
               for f in (fn, type(fn).__call__))


def _refuse_async(fn: Callable[..., Any]) -> None:
    if _needs_event_loop(fn):
        raise TypeError("the ledger runs plain functions; wrap an async function or a generator in a function "
                        "that runs it to the end (for example with asyncio.run)")


def _request(action: Action) -> Request:
    return Request(action.agent, action.action, action.args, action.amount, action.currency, action.category)


def _state_hash(row: sqlite3.Row) -> str:
    return hashlib.sha256(_canonical(dict(row)).encode("utf-8")).hexdigest()


def _event_hash(prev: str, event: Mapping[str, Any]) -> str:
    fields = ("seq", "action_id", "event", "status", "actor", "at", "data", "state_hash")
    payload = _canonical({name: event[name] for name in fields})
    return hashlib.sha256((prev + payload).encode("utf-8")).hexdigest()


def _as_stored(raw: bytes) -> str | bytes:
    """A text of the database. Bytes that are no text stay bytes: the ledger never writes those."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw


def _has_bytes(row: sqlite3.Row) -> bool:
    return any(isinstance(value, bytes) for value in row)


def _row_to_action(row: sqlite3.Row) -> Action:
    data = dict(row)
    data["args"] = json.loads(data["args"])
    data["amount"] = None if data["amount"] is None else Decimal(data["amount"])
    data["idempotent"] = bool(data["idempotent"])
    data["in_doubt"] = bool(data["in_doubt"])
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
            self._enable_wal()
        self._conn.executescript(SCHEMA)
        self.policy = policy or self._stored_policy() or Policy()
        if policy is not None:
            self._store_policy(policy)

    # ------------------------------------------------------------------ plumbing

    def _enable_wal(self) -> None:
        # SQLite does not wait for other processes while it switches the journal mode.
        deadline = time.monotonic() + 30
        while True:
            try:
                self._conn.execute("PRAGMA journal_mode=WAL")
                return
            except sqlite3.OperationalError as error:
                if "locked" not in str(error) or time.monotonic() > deadline:
                    raise
                time.sleep(0.01)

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
                self._conn.execute("COMMIT")
            except BaseException:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise

    def _store_policy(self, policy: Policy) -> None:
        with self._tx() as db:
            db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('policy', ?)", (json.dumps(policy.to_dict()),))

    def _stored_policy(self) -> Policy | None:
        row = self._conn.execute("SELECT value FROM meta WHERE key = 'policy'").fetchone()
        try:
            return Policy.from_json(row["value"]) if row else None
        except (ValueError, TypeError, LookupError, AttributeError) as error:
            raise LedgerError(f"the policy stored in {self.path} cannot be read ({error}); store it again") from error

    def _event(self, db: sqlite3.Connection, action_id: str, event: str, status: str, actor: str,
               data: Mapping[str, Any] | None = None) -> None:
        """Append to the history. Call it after the action has its final state in this transaction."""
        last = db.execute("SELECT hash FROM events ORDER BY seq DESC LIMIT 1").fetchone()
        # The counter survives deleted rows, so a removed tail leaves a gap instead of being filled again.
        used = db.execute("SELECT seq FROM sqlite_sequence WHERE name = 'events'").fetchone()
        prev = last["hash"] if last else GENESIS
        row = db.execute("SELECT * FROM actions WHERE id = ?", (action_id,)).fetchone()
        record = {"seq": (used["seq"] if used else 0) + 1, "action_id": action_id, "event": event, "status": status,
                  "actor": actor, "at": self.clock(), "data": _canonical(data or {}), "state_hash": _state_hash(row),
                  "prev_hash": prev}
        record["hash"] = _event_hash(prev, record)
        db.execute(f"INSERT INTO events({', '.join(record)}) VALUES ({', '.join('?' * len(record))})",
                   tuple(record.values()))

    def _by_key(self, key: str) -> Action | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM actions WHERE key = ?", (key,)).fetchone()
        return None if row is None else _row_to_action(row)

    def _load(self, db: sqlite3.Connection, action_id: str) -> Action:
        row = db.execute("SELECT * FROM actions WHERE id = ? OR key = ?", (action_id, action_id)).fetchone()
        if row is None:
            raise LedgerError(f"no action with id {action_id}")
        return _row_to_action(row)

    def _set(self, db: sqlite3.Connection, action_id: str, **fields: Any) -> None:
        names = ", ".join(f"{name} = ?" for name in fields)
        db.execute(f"UPDATE actions SET {names} WHERE id = ?", (*fields.values(), action_id))

    def _overdue(self, action: Action, now: float) -> bool:
        return action.status == PENDING and action.expires_at is not None and now > action.expires_at

    def _expire(self, db: sqlite3.Connection, action_id: str, now: float) -> Action:
        self._set(db, action_id, status=EXPIRED, decided_at=now, decided_by="policy",
                  reason="no decision before the deadline")
        self._event(db, action_id, "expired", EXPIRED, "policy")
        return self._load(db, action_id)

    # ------------------------------------------------------------------ budgets

    def _usage(self, db: sqlite3.Connection, budget: Budget, now: float) -> tuple[Decimal, int]:
        start = budget.period_start(now)
        rows = db.execute(
            "SELECT agent, action, category, currency, amount, COUNT(*) AS n FROM actions "
            "WHERE budget_state IN ('reserved', 'spent') AND reserved_at >= ? "
            "GROUP BY agent, action, category, currency, amount",
            (start if start != float("-inf") else -1e300,),
        ).fetchall()
        total = Decimal(0)
        count = 0
        with localcontext() as context:
            context.prec, context.rounding = 100, ROUND_CEILING  # a limit is never missed by rounding
            for row in rows:
                amount = None if row["amount"] is None else Decimal(row["amount"])
                if budget.applies(Request(row["agent"], row["action"], {}, amount, row["currency"], row["category"])):
                    count += row["n"]
                    total += (amount or 0) * row["n"]
        return total, count

    def _exceeded(self, db: sqlite3.Connection, req: Request, now: float) -> list[Budget]:
        over = []
        for budget in self.policy.budgets:
            if not budget.applies(req):
                continue
            total, count = self._usage(db, budget, now)
            with localcontext() as context:
                context.prec, context.rounding = 100, ROUND_CEILING
                limit = to_decimal(budget.limit)
                money = limit is not None and req.amount is not None and total + req.amount > limit
            if money or (budget.max_count is not None and count + 1 > budget.max_count):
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
    def make_key(agent: str, action: str, args: Mapping[str, Any], amount: Decimal | float | str | int | None = None,
                 currency: str | None = None) -> str:
        """The key of a request. Equal numbers give equal keys, whether written as 40, 40.0 or Decimal("40")."""
        parts = [agent, action, args, _amount(amount), currency]
        return hashlib.sha256(_canonical(_same_numbers(parts)).encode("utf-8")).hexdigest()[:32]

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

        The same ``key`` (by default derived from agent, action, arguments,
        amount and currency) always returns the same record, so an agent that
        repeats itself cannot create a second payment or a second e-mail.
        """
        args = dict(args or {})
        amount_dec = _amount(amount)
        key = key or self.make_key(agent, action, args, amount_dec, currency)
        req = Request(agent, action, args, amount_dec, currency, category)
        with self._tx() as db:
            existing = db.execute("SELECT * FROM actions WHERE key = ?", (key,)).fetchone()
            now = self.clock()
            if existing is not None:
                known = _row_to_action(existing)
                return self._expire(db, known.id, now) if self._overdue(known, now) else known
            decision, rule = self.policy.decide(req)
            reason = f"rule '{rule}'"
            if decision == ALLOW:
                over = self._exceeded(db, req, now)
                if over:
                    decision = DENY if any(b.on_exceed == DENY for b in over) else APPROVE
                    reason = "budget '" + "', '".join(b.label() for b in over) + "' would be exceeded"
            status = {ALLOW: APPROVED, APPROVE: PENDING, DENY: REJECTED}[decision]
            action_id = uuid.uuid4().hex
            ttl = self.policy.approval_ttl
            expires = now + ttl if status == PENDING and ttl is not None else None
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
                         "currency": currency, "category": category, "key": key, "idempotent": idempotent,
                         "decision": decision, "reason": reason})
            return self._load(db, action_id)

    def _propose_once(self, same: Any, action: str, args: Mapping[str, Any], **request: Any) -> Action:
        """Propose what ``same`` stands for, unless it is already done or on its way.

        A request that came to nothing gives its place to one with other
        arguments. The key of the next one follows from the key of the last,
        so processes that ask at the same time still share one record.
        """
        if same is None or same == "":
            return self.propose(action, args, **request)
        self.expire()
        stored = json.loads(_canonical(args))
        key, tried = self.make_key("", action, {"key": same}), ""
        while (known := self._by_key(key)) is not None:
            if known.status not in (FAILED, REJECTED, EXPIRED):
                tried = ""
                break
            if known.args == stored:
                tried = key
            key = self.make_key("", action, {"key": same, "after": key})
        return self.propose(action, args, key=tried or key, **request)

    def approve(self, action_id: str, by: str, note: str = "", *, override_budget: bool = False) -> Action:
        """A person approves a pending action. Budgets are checked again at this moment."""
        with self._tx() as db:
            action = self._load(db, action_id)
            now = self.clock()
            overdue = self._overdue(action, now)
            if overdue:
                self._expire(db, action.id, now)
            else:
                self._approve(db, action, now, by, note, override_budget)
        if overdue:
            raise InvalidState(f"action {action.id} expired before approval")
        return self.get(action.id)

    def _approve(self, db: sqlite3.Connection, action: Action, now: float, by: str, note: str,
                 override_budget: bool) -> None:
        if action.status != PENDING:
            raise InvalidState(f"action {action.id} is {action.status}, not pending")
        over = self._exceeded(db, _request(action), now)
        if over and not override_budget:
            raise BudgetExceeded(
                "approving would exceed budget '" + "', '".join(b.label() for b in over)
                + "'; approve with override_budget=True to allow it anyway"
            )
        self._set(db, action.id, status=APPROVED, decided_at=now, decided_by=by,
                  reason=note or action.reason, budget_state="reserved", reserved_at=now)
        self._event(db, action.id, "approved", APPROVED, by,
                    {"note": note, "override_budget": bool(over and override_budget)})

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
            return [self._expire(db, row["id"], now) for row in rows]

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
        _refuse_async(executor)
        with self._tx() as db:
            action, refusal = self._claim(db, self._load(db, action_id), retry_failed)
        if refusal is not None:
            raise refusal
        if action.status == SUCCEEDED:
            return action.result
        try:
            result = executor(action)
            if isinstance(result, Awaitable) or inspect.isgenerator(result):
                raise OutcomeUnknown(f"the executor returned an unfinished {type(result).__name__}")
        except OutcomeUnknown as error:
            self._finish(action, UNKNOWN, "outcome_unknown", {"error": _message(error)}, error=_message(error))
            raise InDoubt(f"action {action.id} may or may not have taken effect: {_message(error)}") from error
        except Exception as error:
            text = f"{type(error).__name__}: {_message(error)}"
            self._finish(action, FAILED, "failed", {"error": text}, error=text, budget_state="released")
            raise
        stored = _storable(result)
        self._finish(action, SUCCEEDED, "succeeded", {}, result=stored, error=None, budget_state="spent",
                     lease_until=None)
        return json.loads(stored)

    def _claim(self, db: sqlite3.Connection, action: Action, retry_failed: bool) -> tuple[Action, LedgerError | None]:
        """Move the action to ``executing``, or say why it must not run. State found on the way is kept."""
        now = self.clock()
        if action.status == SUCCEEDED:
            return action, None
        if self._overdue(action, now):
            action = self._expire(db, action.id, now)
        if action.status == EXECUTING:
            if action.lease_until is not None and now < action.lease_until:
                return action, InDoubt(f"action {action.id} is being executed right now")
            action = self._interrupt(db, action.id)
        if action.status == UNKNOWN and not action.idempotent:
            return action, InDoubt(f"action {action.id} may already have taken effect; resolve it first")
        if action.status == FAILED and not retry_failed:
            return action, InvalidState(f"action {action.id} failed: {action.error}")
        if action.status == PENDING:
            return action, ApprovalRequired(action)
        if action.status in (REJECTED, EXPIRED):
            return action, ActionRejected(action)
        if action.status == FAILED:
            if self._exceeded(db, _request(action), now):
                return action, BudgetExceeded(f"retrying action {action.id} would exceed a budget")
            self._set(db, action.id, budget_state="reserved", reserved_at=now)
        in_doubt = action.status == UNKNOWN
        self._set(db, action.id, status=EXECUTING, started_at=now, lease_until=now + self.lease,
                  attempts=action.attempts + 1, in_doubt=int(in_doubt), error=None)
        self._event(db, action.id, "started", EXECUTING, "executor", {"attempt": action.attempts + 1})
        return self._load(db, action.id), None

    def _finish(self, run: Action, status: str, event: str, data: Mapping[str, Any], **fields: Any) -> None:
        """Record how a run ended, unless a later run or a person has settled the action in the meantime.

        A success is a fact and always counts. A failure counts only for the
        run that is still open, and it does not settle an action whose earlier
        run may have taken effect.
        """
        with self._tx() as db:
            current = self._load(db, run.id)
            is_open = current.status in (EXECUTING, UNKNOWN) and current.attempts == run.attempts
            if current.status == SUCCEEDED or (status != SUCCEEDED and not is_open):
                self._event(db, run.id, f"late_{event}", current.status, "executor", data)
                return
            if status == FAILED and run.in_doubt:
                status = UNKNOWN
                fields.pop("budget_state")
            self._set(db, run.id, status=status, finished_at=self.clock(), **fields)
            self._event(db, run.id, event, status, "executor", data)

    def _interrupt(self, db: sqlite3.Connection, action_id: str) -> Action:
        self._set(db, action_id, status=UNKNOWN, error="execution was interrupted")
        self._event(db, action_id, "interrupted", UNKNOWN, "ledger")
        return self._load(db, action_id)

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
                      result=_storable(result) if result is not None else action.result and _storable(action.result),
                      lease_until=None)
            self._event(db, action.id, "resolved", outcome, by, {"note": note})
            return self._load(db, action.id)

    def recover(self) -> list[Action]:
        """After a crash: actions left executing past their lease become ``unknown``."""
        with self._tx() as db:
            now = self.clock()
            rows = db.execute("SELECT id FROM actions WHERE status = ? AND lease_until < ?", (EXECUTING, now)).fetchall()
            return [self._interrupt(db, row["id"]) for row in rows]

    def run(self, action: str, args: Mapping[str, Any] | None, executor: Callable[[Action], Any], **propose: Any) -> Any:
        """Propose and, if allowed, execute in one call. Raises ApprovalRequired or ActionRejected otherwise."""
        return self._run(self.propose(action, args, **propose), executor)

    def _run(self, record: Action, executor: Callable[[Action], Any]) -> Any:
        if record.status == PENDING:
            raise ApprovalRequired(record)
        if record.status in (REJECTED, EXPIRED):
            raise ActionRejected(record)
        return self.execute(record.id, executor)

    def drain(self, handlers: Mapping[str, Callable[[Action], Any]]) -> list[tuple[Action, Any]]:
        """Execute every approved action that has a handler, for example after people approved them."""
        with self._lock:
            rows = self._conn.execute("SELECT id, action FROM actions WHERE status = ? ORDER BY created_at, rowid",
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

    def guard(self, action: str | None = None, *, agent: str = "agent", amount: str | Callable[[dict[str, Any]], Any] | None = None,
              currency: str | Callable[[dict[str, Any]], Any] | None = None, category: str | None = None,
              key: str | Callable[[dict[str, Any]], Any] | None = None,
              idempotent: bool = False) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        """Decorator for a tool function: every call goes through the ledger.

        ``amount``, ``currency`` and ``key`` name an argument of the tool (or
        are functions of its arguments). ``key`` says which calls are the same
        request: with ``key="invoice"`` an invoice is paid once, whatever the
        other arguments say and whichever agent asks. A request that failed or
        was refused may come again with other arguments and is then decided
        anew. Without a key, or when it gives nothing, every argument counts.

        When the policy needs a person, the call raises
        :class:`ApprovalRequired` with a message for the agent.
        """

        def pick_amount(values: dict[str, Any]) -> Any:
            if callable(amount):
                return amount(values)
            return values.get(amount) if isinstance(amount, str) else None

        def pick_currency(values: dict[str, Any]) -> Any:
            if callable(currency):
                return currency(values)
            return values.get(currency, currency) if isinstance(currency, str) else None

        def pick_key(values: dict[str, Any]) -> Any:
            return key(values) if callable(key) else values.get(key) if key is not None else None

        def decorate(fn: Callable[..., Any]) -> Callable[..., Any]:
            name = action or fn.__name__
            _refuse_async(fn)
            signature = inspect.signature(fn)
            extra = next((p.name for p in signature.parameters.values() if p.kind is p.VAR_KEYWORD), None)
            for what, argument in (("amount", amount), ("key", key)):
                if isinstance(argument, str) and argument not in signature.parameters and extra is None:
                    raise ValueError(f"{name} has no argument {argument!r} to take the {what} from")

            @functools.wraps(fn)
            def wrapper(*args: Any, **kwargs: Any) -> Any:
                bound = signature.bind(*args, **kwargs)
                bound.apply_defaults()
                recorded = dict(bound.arguments)
                values = {**recorded, **recorded[extra]} if extra is not None else recorded
                record = self._propose_once(
                    pick_key(values), name, recorded, agent=agent, amount=pick_amount(values),
                    currency=pick_currency(values), category=category, idempotent=idempotent,
                )
                return self._run(record, lambda act: fn(*bound.args, **bound.kwargs))

            return wrapper

        return decorate

    # ------------------------------------------------------------------ reading

    def get(self, action_id: str) -> Action:
        with self._lock:
            return self._load(self._conn, action_id)

    def pending(self) -> list[Action]:
        """Every action that waits for a person, oldest first. Overdue ones are marked expired."""
        self.expire()
        return self.history(status=PENDING, limit=-1, oldest_first=True)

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
        order = "ASC" if oldest_first else "DESC"
        query += f" ORDER BY created_at {order}, rowid {order} LIMIT ?"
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

    def _snapshot(self) -> tuple[list[sqlite3.Row], dict[str, sqlite3.Row], Any]:
        """All events, all actions and the counter of events at one moment, while other processes keep writing."""
        with self._lock:
            self._conn.text_factory = _as_stored
            try:
                self._conn.execute("BEGIN")
                try:
                    events = self._conn.execute("SELECT * FROM events ORDER BY seq").fetchall()
                    actions = {row["id"]: row for row in self._conn.execute("SELECT * FROM actions")}
                    used = self._conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'events'").fetchone()
                finally:
                    self._conn.execute("COMMIT")
            finally:
                self._conn.text_factory = str
        return events, actions, used["seq"] if used else 0

    def verify(self) -> tuple[bool, str]:
        """Check the hash chain of the history and that every action is as its last event left it."""
        try:
            events, actions, counted = self._snapshot()
        except sqlite3.DatabaseError as error:
            if "locked" in str(error):
                raise
            return False, f"the file is damaged: {error}"
        prev = GENESIS
        last: dict[str, sqlite3.Row] = {}
        for expected_seq, event in enumerate(events, 1):
            if event["seq"] != expected_seq:
                return False, f"event {expected_seq} is missing"
            if event["prev_hash"] != prev:
                return False, f"event {event['seq']} does not follow the previous event"
            if _has_bytes(event) or _event_hash(prev, dict(event)) != event["hash"]:
                return False, f"event {event['seq']} was changed"
            prev = event["hash"]
            last[event["action_id"]] = event
        if counted != len(events):
            missing = isinstance(counted, int) and counted > len(events)
            return False, f"event {len(events) + 1} is missing" if missing else "the counter of events was changed"
        for action_id, row in actions.items():
            if action_id not in last or last[action_id]["status"] != row["status"]:
                return False, f"action {action_id} has status {row['status']} without a matching event"
            if _has_bytes(row) or last[action_id]["state_hash"] != _state_hash(row):
                return False, f"action {action_id} was changed without a matching event"
        for action_id in last:
            if action_id not in actions:
                return False, f"action {action_id} is missing"
        return True, f"{len(events)} events, chain intact, head {prev[:16]}"
