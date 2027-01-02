"""The ledger: records, decides, executes and audits the actions of agents."""

from __future__ import annotations

import functools
import hashlib
import inspect
import json
import os
import re
import sqlite3
import threading
import time
import uuid
from collections.abc import Awaitable, Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass, field, fields
from decimal import MAX_EMAX, ROUND_CEILING, Decimal, InvalidOperation, Overflow, localcontext
from typing import Any, NamedTuple

from .policy import (
    ALLOW,
    APPROVE,
    DENY,
    DIGITS,
    Budget,
    Policy,
    Request,
    _currency,
    _seconds,
    shown,
    sized,
    to_decimal,
    whole,
)
from .store import LedgerError, Store, open_store

PENDING = "pending"
APPROVED = "approved"
REJECTED = "rejected"
EXPIRED = "expired"
EXECUTING = "executing"
SUCCEEDED = "succeeded"
FAILED = "failed"
UNKNOWN = "unknown"
STATES = (PENDING, APPROVED, REJECTED, EXPIRED, EXECUTING, SUCCEEDED, FAILED, UNKNOWN)
CAME_TO_NOTHING = (FAILED, REJECTED, EXPIRED)
GENESIS = "0" * 64
# The longest name of an agent, an action, a category or a currency, and the longest key of one's own, in characters.
# PostgreSQL keeps them in an index, whose rows take four such names of four bytes a character and no more. So SQLite
# takes no more either. A name of a tool with 128 characters, as MCP allows, fits with some words before it.
NAME, KEY = 150, 500
# How many seconds a request waits for the end of a running action that it may repeat, before it waits for a person.
PATIENCE = 10.0
# The seconds between the attempts to record how a run ended, while the ledger cannot be reached, and the seconds after
# which the last attempt has ended.
PAUSES = (0.1, 0.3, 1.0, 3.0, 9.0, 17.0)
RECORDING = 30.0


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
    """The action may or may not have taken effect, and a person has to resolve it, or it is still running."""

    def __init__(self, action: Action, text: str) -> None:
        super().__init__(f"Action {action.action} (id {action.id}) {text}")
        self.action = action


class NotRecorded(InDoubt):
    """The action has ended, but the ledger could not be told, because it was out of reach for about half a minute.

    ``outcome`` is ``"succeeded"`` or ``"failed"``, ``result`` what the tool returned. In the ledger the action is still
    running, and later its outcome is unknown: record the truth with :meth:`Ledger.resolve` when the ledger is back.
    """

    def __init__(self, action: Action, outcome: str, result: Any, cause: BaseException) -> None:
        super().__init__(action, f"{'took effect' if outcome == SUCCEEDED else 'did not take effect'}, but the ledger could not record it "
                                 f"({type(cause).__name__}: {_message(cause)}). Do not repeat it in any form. Tell the user: a person has to record it.")
        self.outcome = outcome
        self.result = result


class InvalidState(LedgerError):
    pass


class KeyConflict(LedgerError):
    """A request came again under the key of a recorded one, but with other data. Nothing was done.

    ``action`` is the recorded request. ``differences`` holds, for every name, what was recorded and what is asked.
    """

    def __init__(self, action: Action, differences: dict[str, tuple[Any, Any]]) -> None:
        super().__init__(
            f"Action {action.action} (id {action.id}, {action.status}) is recorded under the same key with other data: "
            f"this request says {in_words(differences)}. Nothing was done. Tell the user. To go on with the recorded "
            "request, repeat it with its data; another one needs a key of its own."
        )
        self.action = action
        self.differences = differences


class OutcomeUnknown(Exception):
    """Raise it in a tool to say in your words that nobody can tell whether the action took effect. Every other exception
    means the same, unless it is declared to mean that nothing has happened."""


class NoEffect(Exception):
    """Raise it in a tool when it is certain that nothing has happened, for example because the card was declined. The
    action is then ``failed``, it takes no room in the budgets, and it may come again."""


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
    idempotent: bool | int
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
    if getattr(value, "shape", ()):  # an array of NumPy, a table of pandas
        raise TypeError(f"an argument of type {type(value).__name__} cannot be recorded: its text leaves out rows and digits, "
                        "so nobody would see them. Use lists of numbers and texts")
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
    """The text of an error, in a form that every database stores."""
    try:
        text = str(error)
    except Exception:
        text = "no message"
    return text.replace("\0", "\\0").encode("utf-8", "replace").decode("utf-8")


def _amount(value: Decimal | float | str | int | None) -> Decimal | None:
    if value is None:
        return None
    try:
        amount = value if isinstance(value, Decimal) else whole(value) if type(value) is int else Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise ValueError(f"amount must be a number, got {shown(value)}") from None
    if not amount.is_finite() or amount < 0:
        raise ValueError(f"amount must be zero or more, got {shown(value)}")
    if not sized(amount):  # sums of larger ones would not be exact, and one beyond all measure would stop every sum
        raise ValueError(f"amount must have at most {DIGITS} digits before the point and {DIGITS} after it, got {shown(value)}")
    if amount.adjusted() > -1 and amount == amount.to_integral_value():
        return Decimal(f"{amount:f}")
    return amount


def _check_text(what: str, value: Any, longest: int | None = None, needed: bool = True) -> None:
    """A text that both stores keep as it is. What one of them refuses is an error in both, before anything is recorded."""
    if value is None and not needed:
        return
    if not isinstance(value, str):
        raise TypeError(f"{what} must be a text, got {type(value).__name__}: {shown(value)}")
    if needed and not value.strip():
        raise ValueError(f"{what} must not be empty")
    if "\0" in value:
        raise ValueError(f"{what} must not contain a NUL character, got {shown(value)}")
    if longest is not None and len(value) > longest:
        raise ValueError(f"{what} must have at most {longest} characters, got {len(value)}")


def _requested(agent: str, action: str, args: Mapping[str, Any] | None, amount: Decimal | float | str | int | None,
               currency: str | None, category: str | None, priced: bool = False) -> Request:
    """What is asked for. A name of a wrong type, or one that a store cannot keep, is an error before anything is recorded."""
    for what, value, needed in (("action", action, True), ("agent", agent, True), ("currency", currency, False), ("category", category, False)):
        _check_text(what, value, NAME, needed)
    if args is not None and not (isinstance(args, Mapping) and all(isinstance(name, str) for name in args)):
        raise TypeError(f"args must be a mapping of names to values, got {type(args).__name__}: {shown(args)}")
    return Request(agent, action, dict(args or {}), _amount(amount), currency, category, priced)


@contextmanager
def _sums() -> Iterator[None]:
    """Sums of amounts. A limit is never missed by rounding, and an amount beyond all measure in a file stops no answer."""
    with localcontext() as context:
        context.prec, context.rounding, context.Emax = 100, ROUND_CEILING, MAX_EMAX
        context.traps[Overflow] = False
        yield


def _is_amount(value: Any, amount: Decimal | None) -> bool:
    try:
        return _amount(value) == amount
    except ValueError:
        return False


_DATE = re.compile(r"(\d{4}([-/.])\d\d?\2\d\d?|\d\d?([-/.])\d\d?\3\d{4})([T ][\d:.+Z-]+)?")


def _says_little(value: Any) -> bool:
    """A yes or no, or a date. Requests have it in common although they are for different people."""
    return isinstance(value, bool) or (isinstance(value, str) and _DATE.fullmatch(value) is not None)


def _same_numbers(value: Any) -> Any:
    """The value with 40.0 and Decimal("40") written as 40, so that equal requests get equal keys."""
    if isinstance(value, (float, Decimal)):
        number = Decimal(str(value))
        if not number.is_finite() or not -330 < number.adjusted() <= 30:  # written out, it could be longer than the memory
            return value
        return int(number) if number == number.to_integral_value() else f"{number:f}".rstrip("0")
    if isinstance(value, Mapping):
        return {key: _same_numbers(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_same_numbers(item) for item in value]
    return value


def _recorded(value: Any) -> str:
    """A value as the ledger records it. Two values are the same when this text is: a tuple and the list of its items are,
    40 and 40.0 or "40" are not. (It is read back once, because a name that was a number is a text in the record, and
    then stands at another place.)"""
    return _canonical(json.loads(_canonical(value)))


def _alike(recorded: Any, asked: Any) -> bool:
    """May this be the recorded value in another form? 40, 40.0, "40" and Decimal("40") may. It makes two requests look
    alike, so that a person is asked; it never makes them the same."""
    if type(recorded) is type(asked) is str:
        return bool(recorded == asked)
    if _canonical(recorded) == _canonical(asked):
        return True
    if any(isinstance(value, bool) or not isinstance(value, (int, float, Decimal, str)) for value in (recorded, asked)):
        return False
    if isinstance(recorded, str) or isinstance(asked, str):
        return str(recorded) == str(asked)
    return Decimal(str(recorded)) == Decimal(str(asked))


def _in_common(recorded: Any, asked: Any, counts: Callable[[Any], bool]) -> bool:
    """Do two values of an argument say the same, or a part of them that stands at the same place?"""
    if isinstance(recorded, dict) and isinstance(asked, Mapping):
        return any(_in_common(value, asked[name], counts) for name, value in recorded.items() if name in asked)
    if isinstance(recorded, list) and isinstance(asked, (list, tuple)):
        return any(_in_common(value, new, counts) for value, new in zip(recorded, asked, strict=False))
    return recorded not in (None, "") and counts(recorded) and _alike(recorded, asked)


def in_words(differences: Mapping[str, Sequence[Any]]) -> str:
    """What a request says and what is recorded: ``amount 45 instead of 40``."""
    def short(value: Any, as_recorded: bool) -> str:
        text = _canonical(value) if as_recorded or not (isinstance(value, Decimal) or _is_figure(value)) else str(value)
        return text if len(text) <= 60 else text[:57] + "..."

    def told(name: str, old: Any, new: Any) -> str:
        if _canonical(old) == _canonical(new):  # the two differ all the same: one of them has no argument of this name
            return f"{name} {_canonical(new)} in one of the two and no {name} in the other"
        alike = short(old, False) == short(new, False)  # the text "700" in place of the number: only the record shows it
        return f"{name} {short(new, alike)} instead of {short(old, alike)}"

    return ", ".join(told(name, old, new) for name, (old, new) in differences.items())


def asked_in(event: Mapping[str, Any]) -> dict[str, Any]:
    """The differences that a ``conflict`` in the history holds. Empty for any other event, and for a damaged one."""
    found = _noted(event["data"], "differences")
    fits = isinstance(found, dict) and all(isinstance(pair, list) and len(pair) == 2 for pair in found.values())
    return found if fits and found else {}


def more_about(event: Mapping[str, Any]) -> str:
    """What a person should read next to the name of an event, if anything."""
    asked, before, like = asked_in(event), _noted(event["data"], "after"), _noted(event["data"], "looks_like")
    return ", ".join(filter(None, (f"asked for {in_words(asked)}" if asked else "", f"in place of {before}" if before else "",
                                   f"may repeat {like}" if like else "")))


def _noted(data: Any, name: str) -> Any:
    """A part of what an event has noted. None when it is not there, also in a damaged history."""
    return data.get(name) if isinstance(data, dict) else None


def _is_figure(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"\d+(\.\d+)?", value) is not None


def _needs_event_loop(fn: Callable[..., Any]) -> bool:
    return any(inspect.iscoroutinefunction(f) or inspect.isasyncgenfunction(f) or inspect.isgeneratorfunction(f)
               for f in (fn, type(fn).__call__))


def _refuse_async(fn: Callable[..., Any]) -> None:
    if _needs_event_loop(fn):
        raise TypeError("the ledger runs plain functions; wrap an async function or a generator in a function "
                        "that runs it to the end (for example with asyncio.run)")


def _takes_action(executor: Callable[..., Any]) -> None:
    """An executor that cannot be called would leave an action behind of which nobody knows whether it took effect."""
    _refuse_async(executor)
    try:
        inspect.signature(executor).bind(None)
    except ValueError:  # written in C, and it does not say what it takes
        return
    except TypeError as error:
        raise TypeError(f"an executor is called with one argument, the action: {error}") from None


NoEffects = type[Exception] | Iterable[type[Exception]]


def _certain(no_effect: NoEffects) -> tuple[type[Exception], ...]:
    """The exceptions that say that nothing has happened."""
    kinds = (no_effect,) if isinstance(no_effect, type) else tuple(no_effect)
    for kind in kinds:
        if not (isinstance(kind, type) and issubclass(kind, Exception)):
            raise TypeError(f"no_effect names exceptions, got {kind!r}")
    return (NoEffect, *kinds)


def _doubt(action: Action, cause: str | None, repeatable: bool) -> InDoubt:
    advice = ("It may be repeated with exactly the same data, because the service recognises it. In other words it would be another action."
              if repeatable else "Do not repeat it in any form. Tell the user: a person has to check what happened and record it.")
    return InDoubt(action, f"may or may not have taken effect ({cause}). {advice}")


def _likeness(twin: Action) -> str:
    return f"it may repeat action {twin.id}, " + {UNKNOWN: "whose outcome is unknown", EXECUTING: "which has not ended yet",
                                                  APPROVED: "which is approved", SUCCEEDED: "which has been done"}[twin.status]


def _defaults(signature: inspect.Signature) -> dict[str, str]:
    """What a tool takes for an argument that nobody gives, as the ledger records it."""
    known = {}
    for parameter in signature.parameters.values():
        if parameter.default is not parameter.empty:
            with suppress(TypeError, ValueError):  # a default that cannot be recorded is in no record either
                known[parameter.name] = _canonical(parameter.default)
    return known


def _request(action: Action) -> Request:
    return Request(action.agent, action.action, action.args, action.amount, action.currency, action.category)


def _names(names: str | Iterable[str] | None) -> tuple[str, ...]:
    return (names,) if isinstance(names, str) else tuple(names or ())


@dataclass(frozen=True)
class _Same:
    """Which data of a request have to be those that are recorded under its key, and which request is like another one."""

    names: tuple[str, ...] = ()
    amount: str | None = None  # the argument from which the ledger takes the amount
    currency: str | None = None
    extra: str | None = None  # the argument that collects the ones without a name
    defaults: Mapping[str, str] = field(default_factory=dict)  # what is recorded for an argument that nobody gives

    def by_name(self, args: Mapping[str, Any]) -> dict[str, Any]:
        """Every argument under its name. What a tool collects under one name (``**more``) stands beside its parameters,
        never in the place of one: a parameter means itself, whatever a caller names a keyword."""
        more = args.get(self.extra) if self.extra is not None else None
        return {**more, **args} if isinstance(more, Mapping) else dict(args)

    def _hidden(self, args: Mapping[str, Any]) -> str:
        """What a tool has collected under the name of one of its parameters. Only the collection itself shows that."""
        more = args.get(self.extra) if self.extra is not None else None
        return _recorded({name: value for name, value in more.items() if name in args} if isinstance(more, Mapping) else more)

    def check(self, req: Request) -> None:
        """A misspelt name would compare nothing, so it is an error."""
        for name in {*self.names} - {"*", "amount", "currency", *self.by_name(req.args)}:
            raise ValueError(f"must_match names {name!r}, but this request for {req.action} has no such argument")

    def differences(self, known: Action, req: Request, everything: bool = False) -> dict[str, tuple[Any, Any]]:
        """Where a request says something else than the recorded one: what is recorded, and what is asked.

        The name of the action is always compared, and so is what ``must_match`` names: the amount as a number, the
        currency without regard to case, every other argument as the ledger records it. With ``everything``, as before a
        start, all arguments are compared as they are recorded, and the record as a whole decides: the names only tell
        where the difference is.
        """
        old, new = self.by_name(known.args), self.by_name(req.args)
        own: dict[str, tuple[Any, Any]] = {
            "action": (known.action, req.action), "amount": (known.amount, req.amount),
            "currency": (known.currency, req.currency), "category": (known.category, req.category)}
        equal = {name: _currency(a) == _currency(b) if name == "currency" else a == b for name, (a, b) in own.items()}

        def repeats(name: str) -> bool:
            """Does an argument only say the amount or the currency of its request once more?"""
            said = old.get(name), new.get(name)
            return name in (self.amount, self.currency) or (name == "amount" and all(map(_is_amount, said, own[name]))) or (
                name == "currency" and all(isinstance(a, str) and _currency(a) == _currency(b) for a, b in zip(said, own[name], strict=True)))

        found = {} if equal["action"] else {"action": own["action"]}
        whole = everything or "*" in self.names
        for name in {*own, *old, *new} if whole else self.names:
            said = {self.amount: "amount", self.currency: "currency"}.get(name, name)
            if not equal.get(said, True):
                found[said] = own[said]
            elif (name in old or name in new) and (everything or not repeats(name)) and (
                    name not in old or name not in new or _recorded(old[name]) != _recorded(new[name])):
                found[name] = (old.get(name), new.get(name))
        if whole and self.extra in found and self._hidden(known.args) == self._hidden(req.args):
            del found[self.extra]  # every part of the collection that differs is told under its own name
        if everything and not found and _recorded(known.args) != _recorded(req.args):
            found["arguments"] = (known.args, req.args)  # the same values under the same names, at other places
        return dict(sorted(found.items()))

    def like(self, known: Any, req: Request, closely: bool = False) -> bool:
        """May the request be the one in this row in other words? It may with the same amount in the same currency. Where
        one of the two has no amount, it may when they have an argument in common, apart from defaults. ``closely`` asks
        for an argument next to the same amount as well: one that is more than a date, a yes or no, or the amount again."""
        money = known["amount"] is not None and req.amount is not None
        if money and Decimal(known["amount"]) != req.amount:
            return False
        currencies = {_currency(known["currency"]), _currency(req.currency)} - {None}
        if money and (len(currencies) > 1 or not closely):
            return len(currencies) < 2
        again = {self.extra, *((self.amount or "amount", self.currency or "currency") if money else ())}  # said elsewhere

        def counts(value: Any) -> bool:
            return not money or not (_says_little(value) or (self.amount is None and _is_amount(value, req.amount))
                                     or (self.currency is None and isinstance(value, str) and _currency(value) in currencies))

        old, new = self.by_name(json.loads(known["args"])), self.by_name(req.args)
        return any(name in new and name not in again and _in_common(value, new[name], counts) and _canonical(value) != self.defaults.get(name)
                   for name, value in old.items())


def _memory(idempotent: bool | float) -> int:
    """How long the service behind a tool remembers a key: 0 for not at all, 1 for ever, otherwise the seconds."""
    if idempotent not in (0, 1) and not 2 <= idempotent < float("inf"):
        raise ValueError("idempotent must be True, False or the number of seconds for which the service remembers a key, "
                         f"got {idempotent!r}")
    return int(idempotent)


COLUMNS = ", ".join(column.name for column in fields(Action))


class _Use(NamedTuple):
    """What is gone from a budget: the money and the number of actions that ran in its period, and of those that are open."""

    spent: Decimal
    done: int
    reserved: Decimal
    open: int


class _StillRunning(Exception):
    """An action that a request may repeat has not ended yet."""


def _state_hash(row: Any) -> str:
    return hashlib.sha256(_canonical(dict(row)).encode("utf-8")).hexdigest()


def _event_hash(prev: str, event: Mapping[str, Any]) -> str:
    fields = ("seq", "action_id", "event", "status", "actor", "at", "data", "state_hash")
    payload = _canonical({name: event[name] for name in fields})
    return hashlib.sha256((prev + payload).encode("utf-8")).hexdigest()


def _has_bytes(row: Any) -> bool:
    return any(isinstance(value, bytes) for value in dict(row).values())


def _row_to_action(row: Any) -> Action:
    data = dict(row)
    data["args"] = json.loads(data["args"])
    data["amount"] = None if data["amount"] is None else Decimal(data["amount"])
    data["idempotent"] = data["idempotent"] if data["idempotent"] > 1 else bool(data["idempotent"])
    data["in_doubt"] = bool(data["in_doubt"])
    data["result"] = None if data["result"] is None else json.loads(data["result"])
    return Action(**data)


class Ledger:
    """Records every action an agent wants to take, decides it, runs it at most once, audits it.

    ``path`` is a SQLite file (or ``":memory:"``), shared by the processes of one machine, or the address of a PostgreSQL
    database that several machines share: ``"postgresql://user@host/database"``. It is a ``str`` or an ``os.PathLike``;
    anything else, such as the ``None`` of a setting that nobody has set, is a ``TypeError``. ``policy`` decides which
    actions run on their own, which wait for a person and which are refused, and holds the spending limits.
    """

    def __init__(
        self,
        path: str | os.PathLike[str] = ":memory:",
        policy: Policy | None = None,
        *,
        clock: Callable[[], float] = time.time,
        lease: float = 300.0,
    ) -> None:
        place = os.fspath(path) if isinstance(path, (str, os.PathLike)) else None
        if not isinstance(place, str):
            raise TypeError("a ledger is kept in a file or at an address: path must be a str or an os.PathLike, "
                            f"got {type(path).__name__}: {shown(path)}")
        if policy is not None and not isinstance(policy, Policy):
            raise TypeError(f"policy must be a Policy, got {type(policy).__name__}: {shown(policy)}")
        if not callable(clock):
            raise TypeError(f"clock must be a function that returns the seconds since 1970, got {type(clock).__name__}: {shown(clock)}")
        _seconds("lease", lease)
        # A policy may have been changed after it was made. It is checked once more before it is stored.
        text = None if policy is None else json.dumps(Policy.from_dict(policy.to_dict()).to_dict())
        self._store = open_store(place)
        self.path = self._store.name
        self.clock = clock
        self.lease = lease
        self._here = threading.local()
        self.policy = policy or self._stored_policy() or Policy()
        if text is not None:
            with self._tx() as (db, _):
                db.execute("INSERT INTO meta(key, value) VALUES ('policy', ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value", (text,))

    # ------------------------------------------------------------------ plumbing

    def close(self) -> None:
        self._store.close()

    def __enter__(self) -> Ledger:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @contextmanager
    def _tx(self) -> Iterator[tuple[Store, float]]:
        """A transaction that writes, and its time: everything in it happens at the same moment."""
        with self._store.writing() as db:
            yield db, float(self.clock())

    def _stored_policy(self) -> Policy | None:
        with self._store.reading() as db:
            row = db.execute("SELECT value FROM meta WHERE key = 'policy'").fetchone()
        try:
            return Policy.from_json(row["value"]) if row else None
        except (ValueError, TypeError, LookupError, AttributeError) as error:
            raise LedgerError(f"the policy stored in {self.path} cannot be read ({error}); store it again") from error

    def _event(self, db: Store, now: float, action_id: str, event: str, status: str, actor: str,
               data: Mapping[str, Any] | None = None) -> None:
        """Append to the history. Call it after the action has its final state in this transaction."""
        last = db.execute("SELECT hash FROM events ORDER BY seq DESC LIMIT 1").fetchone()
        prev = last["hash"] if last else GENESIS
        row = db.execute(f"SELECT {COLUMNS} FROM actions WHERE id = ?", (action_id,)).fetchone()
        record = {"seq": db.counted() + 1, "action_id": action_id, "event": event, "status": status, "actor": actor, "at": now,
                  "data": _canonical(data or {}), "state_hash": _state_hash(row), "prev_hash": prev}
        record["hash"] = _event_hash(prev, record)
        self._insert(db, "events", record)
        db.count(record["seq"])

    def _insert(self, db: Store, table: str, row: Mapping[str, Any]) -> None:
        db.execute(f"INSERT INTO {table}({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))

    def _load(self, db: Store, action_id: str) -> Action:
        """The action with this id, or the one with this key. An id goes first: an agent may use the id of an action that
        waits for a person as the key of another one, and the yes of the person must not go there."""
        for name in ("id", "key") if isinstance(action_id, str) and "\0" not in action_id else ():
            row = db.execute(f"SELECT {COLUMNS} FROM actions WHERE {name} = ?", (action_id,)).fetchone()
            if row is not None:
                return _row_to_action(row)
        raise LedgerError(f"no action with id {action_id if isinstance(action_id, str) else shown(action_id)}")

    def _set(self, db: Store, action_id: str, **values: Any) -> None:
        names = ", ".join(f"{name} = ?" for name in values)
        db.execute(f"UPDATE actions SET {names} WHERE id = ?", (*values.values(), action_id))

    def _asked(self, db: Store, action_id: str) -> Any:
        """What the history has noted when the action was asked for."""
        row = db.execute("SELECT data FROM events WHERE action_id = ? AND event = 'proposed'", (action_id,)).fetchone()
        return json.loads(row["data"]) if row else None

    def _overdue(self, action: Action, now: float) -> bool:
        return action.status == PENDING and action.expires_at is not None and now > action.expires_at

    def _expire(self, db: Store, now: float, action_id: str) -> Action:
        self._set(db, action_id, status=EXPIRED, decided_at=now, decided_by="policy", reason="no decision before the deadline")
        self._event(db, now, action_id, "expired", EXPIRED, "policy")
        return self._load(db, action_id)

    def _deadline(self, now: float) -> float | None:
        """Until when a person has to decide."""
        return None if self.policy.approval_ttl is None else now + self.policy.approval_ttl

    # ------------------------------------------------------------------ budgets

    def _usage(self, db: Store, now: float, budget: Budget) -> _Use:
        """What ran in the period that holds this moment, and all that is open, whenever it was asked for: it may still run
        in this period. So at every moment the two together say what the period can come to. Money is added up only for
        a budget that names its currency: no sum holds amounts of two currencies."""
        about, adds = "budget_state, agent, action, category, currency, amount", _currency(budget.currency) is not None
        rows = db.execute(f"SELECT {about}, COUNT(*) AS n FROM actions WHERE budget_state = 'reserved' "
                          f"OR budget_state = 'spent' AND finished_at >= ? GROUP BY {about}", (max(budget.period_start(now), -1e300),)).fetchall()
        money, count = {"spent": Decimal(0), "reserved": Decimal(0)}, {"spent": 0, "reserved": 0}
        with _sums():
            for row in rows:
                if budget.applies(Request(row["agent"], row["action"], {}, None, row["currency"], row["category"])):
                    count[row["budget_state"]] += row["n"]
                    if adds and row["amount"] is not None:
                        money[row["budget_state"]] += Decimal(row["amount"]) * row["n"]
        return _Use(money["spent"], count["spent"], money["reserved"], count["reserved"])

    def _exceeded(self, db: Store, now: float, req: Request) -> list[Budget]:
        over = []
        for budget in self.policy.budgets:
            if not budget.applies(req):
                continue
            use = self._usage(db, now, budget)
            with _sums():
                limit = to_decimal(budget.limit)
                money = limit is not None and req.amount is not None and use.spent + use.reserved + req.amount > limit
            if money or (budget.max_count is not None and use.done + use.open + 1 > budget.max_count):
                over.append(budget)
        return over

    def budgets(self) -> list[dict[str, Any]]:
        """The use of every budget of the policy in the period that holds this moment.

        ``spent`` and ``count`` tell what ran in the period. ``reserved`` and ``reserved_count`` tell what is still open,
        whenever it was asked for: approved, running, or with an unknown outcome. ``left`` and ``left_count`` remain.
        The amounts are in the ``currency`` of the budget. A budget that names none only counts actions: its ``spent``
        and ``reserved`` are ``None``, because amounts of different currencies are never added up.
        """
        out = []
        with self._store.reading() as db:
            now = float(self.clock())
            for budget in self.policy.budgets:
                use, limit, adds = self._usage(db, now, budget), to_decimal(budget.limit), _currency(budget.currency) is not None
                with _sums():
                    left = None if limit is None else max(limit - use.spent - use.reserved, Decimal(0))
                out.append({
                    "budget": budget.label(), "period": budget.period, "timezone": budget.timezone, "currency": budget.currency,
                    "limit": None if limit is None else str(limit), "spent": str(use.spent) if adds else None,
                    "reserved": str(use.reserved) if adds else None, "left": None if left is None else str(left),
                    "max_count": budget.max_count, "count": use.done, "reserved_count": use.open,
                    "left_count": None if budget.max_count is None else max(budget.max_count - use.done - use.open, 0),
                })
        return out

    # ------------------------------------------------------------------ proposing and deciding

    @staticmethod
    def make_key(agent: str, action: str, args: Mapping[str, Any], amount: Decimal | float | str | int | None = None,
                 currency: str | None = None) -> str:
        """The key of a request. Equal numbers give equal keys, whether written as 40, 40.0 or Decimal("40"). The text "40"
        is not a number."""
        try:
            parts = _recorded(_same_numbers([agent, action, args, _amount(amount), currency]))
        except RecursionError:
            raise ValueError("an argument is nested too deeply to be recorded, or it contains itself") from None
        return hashlib.sha256(parts.encode("utf-8")).hexdigest()[:32]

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
        idempotent: bool | float = False,
        must_match: str | Iterable[str] | None = None,
    ) -> Action:
        """Record an action an agent wants to take and decide it by the policy.

        The same ``key`` (by default derived from agent, action, arguments,
        amount and currency) always returns the same record, so an agent that
        repeats itself cannot create a second payment or a second e-mail.

        ``must_match`` names the data that have to be the recorded ones when a
        key comes again: arguments, ``"amount"``, ``"currency"``, or ``"*"``
        for everything but the agent. Otherwise :class:`KeyConflict` is raised
        and noted in the history. Under a key of your own the action has to
        be the recorded one in any case. An argument is the recorded one
        when the ledger records the same text for it: a tuple and the list of
        its items are the same, 40 and 40.0 or ``"40"`` are not. The amount is
        compared as a number, the currency without regard to case.

        ``idempotent`` says that the service behind the tool removes duplicates
        by the key of the action: ``True``, or the number of seconds for which
        it remembers a key.

        While an action runs or its outcome is unknown, a request for the same
        action that may repeat it in other words waits for a person: one with
        the same amount and currency or, where an amount is missing, with an
        argument in common. For a while after a success the policy can hold
        repeats back as well (``hold_repeats_within``). Two requests that both
        have a key of their own are never taken for each other.
        """
        return self._ask(_requested(agent, action, args, amount, currency, category), key, idempotent, _Same(_names(must_match)))

    def _ask(self, req: Request, key: str | None, idempotent: bool | float, same: _Same, *, start: bool = False,
             replaces: bool = False, retry_failed: bool = False) -> Action:
        """The record of a request: a known one, or a new one that is decided at once. With ``start`` it is also taken for
        execution.

        With ``replaces`` a request that came to nothing gives its place to one with other data. Everything happens in one
        transaction. So of all the records that a key has had at most one is alive, also when many ask at the same time,
        and a program that dies leaves no action behind that was allowed and never started.
        """
        same.check(req)
        _check_text("key", key, KEY, needed=False)
        memory, own = _memory(idempotent), bool(key)
        name = self.make_key(req.agent, req.action, req.args, req.amount, req.currency)  # also an error for what cannot be recorded
        name = key or name

        def decide(db: Store, now: float, patient: bool) -> tuple[Action, LedgerError | None]:
            line = [self._expire(db, now, a.id) if self._overdue(a, now) else a for a in self._line(db, name)[:None if replaces else 1]]
            alive = [a for a in line if a.status not in CAME_TO_NOTHING]
            fitting = alive or [a for a in line if not replaces or not same.differences(a, req, everything=True)]
            if fitting:
                action = next((a for a in fitting if a.status == SUCCEEDED), fitting[-1])
                if (refusal := self._conflict(db, now, action, req, same.differences(action, req))) is not None:
                    return action, refusal
            else:
                action = self._record(db, now, req, name, own, memory, line, same, patient)
            if start:
                return self._claim(db, now, action, retry_failed, patient, same, req)
            return self._look_again(db, now, action, same, patient), None

        return self._patiently(decide)

    def _patiently(self, decide: Callable[[Store, float, bool], tuple[Action, LedgerError | None]]) -> Action:
        """Decide in one transaction. As long as an action runs that the request may repeat, nothing is decided and nothing
        recorded, until the patience is over: how that action ends may answer the question."""
        end = time.monotonic() + PATIENCE
        while True:
            try:
                with self._tx() as (db, now):
                    action, refusal = decide(db, now, time.monotonic() < end)
                break
            except _StillRunning:
                time.sleep(0.05)
        if refusal is not None:
            raise refusal
        return action

    def _line(self, db: Store, key: str) -> list[Action]:
        """The records that a key has had one after the other. Each took the place of one that came to nothing."""
        line = []
        while (row := db.execute(f"SELECT {COLUMNS} FROM actions WHERE key = ?", (key,)).fetchone()) is not None:
            line.append(_row_to_action(row))
            key = self._next_key(line[-1])
        return line

    def _next_key(self, action: Action) -> str:
        return self.make_key("", action.action, {"after": action.key})

    def _instead(self, db: Store, action: Action) -> Action | None:
        """Another record of the same key that is alive. Then this one must not start."""
        first, seen = action, {action.id}
        while (before := _noted(self._asked(db, first.id), "after")) is not None and before not in seen:
            seen.add(before)
            first = self._load(db, before)
        return next((a for a in self._line(db, first.key) if a.id != action.id and a.status not in CAME_TO_NOTHING), None)

    def _twin(self, db: Store, now: float, req: Request, own: bool, same: _Same, patient: bool, me: Action | None = None,
              later: str = "") -> Action | None:
        """An action that the request may repeat in other words, because it runs or nobody knows how it ended, or because it
        was done within the time for which the policy holds repeats back. With ``later``, which chooses events, also one
        that is approved or done and that has such an event. ``me`` is the record of the request, when it has one."""
        outer = {action.id for action in self._stack()}  # a tool that calls itself does not repeat itself

        def alike(which: str, *values: Any, closely: bool = False) -> Iterator[Action]:
            rows = db.execute(f"SELECT id, args, amount, currency FROM actions WHERE action = ? AND id <> ? AND ({which}) ORDER BY status DESC, rowid",
                              (req.action, me.id if me else "", *values)).fetchall()
            for row in rows:
                if row["id"] not in outer and same.like(row, req, closely) and not (own and _noted(self._asked(db, row["id"]), "own_key")):
                    yield self._load(db, row["id"])

        if self.policy.hold_repeats_within:
            done, asked = "budget_state = 'spent' AND finished_at > ?", me.created_at if me else now  # waiting does not make it another request
            if me and (yes := db.execute("SELECT MAX(seq) AS seq FROM events WHERE action_id = ? AND event = 'approved'", (me.id,)).fetchone()["seq"]):
                # Whoever approved it knew what had been done until then.
                done += f" AND id IN (SELECT action_id FROM events WHERE seq > {int(yes)} AND event IN ('succeeded', 'resolved'))"
            for other in alike(done, asked - self.policy.hold_repeats_within, closely=True):
                return other
        doubtful = "status IN ('executing', 'unknown')"
        if later:
            doubtful += f" OR status IN ('approved', 'succeeded') AND id IN (SELECT action_id FROM events WHERE {later})"
        for other in alike(doubtful):
            if other.status == EXECUTING:
                if self._lease_over(other, now):
                    return self._interrupt(db, now, other)
                if patient:
                    raise _StillRunning
            return other
        return None

    def _look_again(self, db: Store, now: float, action: Action, same: _Same, patient: bool) -> Action:
        """A request that waits only because it may repeat another action is decided anew when it comes again. It stays
        held as long as there is a doubt, and also when an action like it was approved or done since: then it is the
        repetition, and its reason names that one."""
        if action.status != PENDING:
            return action
        row = db.execute("SELECT data FROM events WHERE action_id = ? AND event IN ('proposed', 'held') ORDER BY seq DESC LIMIT 1",
                         (action.id,)).fetchone()
        before = _noted(json.loads(row["data"]), "looks_like") if row else None
        if before is None:
            return action
        own = bool(_noted(self._asked(db, action.id), "own_key"))
        decision, rule, reason, twin = self._decide(db, now, _request(action), own, same, patient, action, self._since(db, action))
        if decision != ALLOW:
            return action if twin in (None, before) else self._hold(db, now, action, reason, twin)
        self._set(db, action.id, status=APPROVED, rule=rule, reason=reason, decided_at=now, decided_by="policy",
                  budget_state="reserved", reserved_at=now)
        self._event(db, now, action.id, "released", APPROVED, "policy")
        return self._load(db, action.id)

    def _hold(self, db: Store, now: float, action: Action, reason: str, twin: str) -> Action:
        """Note which action this one may repeat. That is why it waits for a person."""
        self._set(db, action.id, reason=reason)
        self._event(db, now, action.id, "held", PENDING, "ledger", {"reason": reason, "looks_like": twin})
        return self._load(db, action.id)

    def _since(self, db: Store, action: Action) -> str:
        """Which events show that an action like this one has taken its place. For one that has run: that the other was
        asked for after the start. For one that never ran: everything that happened to the other after it began to wait."""
        if action.attempts:
            row = db.execute("SELECT MAX(seq) AS seq FROM events WHERE action_id = ? AND event = 'started'", (action.id,)).fetchone()
            return f"seq > {int(row['seq'] or 0)} AND event = 'proposed'"
        row = db.execute("SELECT MIN(seq) AS seq FROM events WHERE action_id = ? AND seq > (SELECT COALESCE(MAX(seq), 0) FROM events "
                         "WHERE action_id = ? AND status <> 'pending')", (action.id, action.id)).fetchone()
        return f"seq > {int(row['seq'] or 0)} AND event <> 'conflict'"

    def _person_approved(self, db: Store, action: Action) -> bool:
        """Has a person approved this action, and not the policy alone? A failure uses up the yes."""
        last = db.execute("SELECT event FROM events WHERE action_id = ? AND (event = 'approved' OR status = 'failed') ORDER BY seq DESC LIMIT 1",
                          (action.id,)).fetchone()
        return last is not None and bool(last["event"] == "approved")

    def _did_not_happen(self, db: Store, action: Action) -> bool:
        """Has a person recorded that the last run of this action took no effect?"""
        if action.status != FAILED:
            return False
        last = db.execute("SELECT event FROM events WHERE action_id = ? AND event IN ('failed', 'resolved') "
                          "ORDER BY seq DESC LIMIT 1", (action.id,)).fetchone()
        return last is not None and bool(last["event"] == "resolved")

    def _conflict(self, db: Store, now: float, known: Action, req: Request,
                  differences: dict[str, tuple[Any, Any]]) -> KeyConflict | None:
        """Note that other data came under a recorded key. An agent that asks again and again is noted once."""
        if not differences:
            return None
        data = {"differences": differences}
        noted = db.execute("SELECT 1 FROM events WHERE action_id = ? AND event = 'conflict' AND actor = ? AND data = ?",
                           (known.id, req.agent, _canonical(data))).fetchone()
        if noted is None:
            self._event(db, now, known.id, "conflict", known.status, req.agent, data)
        return KeyConflict(known, differences)

    def _decide(self, db: Store, now: float, req: Request, own: bool, same: _Same, patient: bool, me: Action | None = None,
                later: str = "") -> tuple[str, str, str, str | None]:
        """What the policy, the budgets and the actions in doubt say to a request: the decision, the rule and the reason.
        The last value names the action that alone stands in its way, because the request may repeat it."""
        decision, rule, reason = self.policy.judge(req)
        if decision == ALLOW:
            over = self._exceeded(db, now, req)
            unclear = next((b for b in self.policy.budgets if b.leaves_open(req)), None)
            if over:
                decision = DENY if any(b.on_exceed == DENY for b in over) else APPROVE
                reason = "budget '" + "', '".join(b.label() for b in over) + "' would be exceeded"
            elif unclear:
                decision, reason = APPROVE, f"budget '{unclear.label()}' adds up the amount, and the request names none"
        twin = None if decision == DENY else self._twin(db, now, req, own, same, patient and decision == ALLOW, me, later)
        if twin is None:
            return decision, rule, reason, None
        if decision == ALLOW:
            return APPROVE, rule, _likeness(twin), twin.id
        return decision, rule, f"{reason}; {_likeness(twin)}", None

    def _record(self, db: Store, now: float, req: Request, key: str, own: bool, memory: int, line: list[Action], same: _Same,
                patient: bool) -> Action:
        """Decide a request that has not been seen before, and store it. ``line`` holds those whose place it takes."""
        key = self._next_key(line[-1]) if line else key
        decision, rule, reason, like = self._decide(db, now, req, own, same, patient)
        status = {ALLOW: APPROVED, APPROVE: PENDING, DENY: REJECTED}[decision]
        action_id = uuid.uuid4().hex
        amount = None if req.amount is None else str(req.amount)
        self._insert(db, "actions", {
            "id": action_id, "key": key, "agent": req.agent, "action": req.action, "args": _canonical(req.args), "amount": amount,
            "currency": req.currency, "category": req.category, "idempotent": memory, "status": status, "rule": rule, "reason": reason,
            "created_at": now, "decided_at": None if status == PENDING else now, "decided_by": None if status == PENDING else "policy",
            "expires_at": self._deadline(now) if status == PENDING else None,
            "budget_state": "reserved" if status == APPROVED else "none", "reserved_at": now if status == APPROVED else None})
        self._event(db, now, action_id, "proposed", status, req.agent,
                    {"action": req.action, "args": req.args, "amount": amount, "currency": req.currency,
                     "category": req.category, "key": key, "idempotent": memory if memory > 1 else bool(memory),
                     "decision": decision, "reason": reason, **({"after": line[-1].id} if line else {}),
                     **({"own_key": True} if own else {}), **({"looks_like": like} if like else {})})
        return self._load(db, action_id)

    def approve(self, action_id: str, by: str, note: str = "", *, override_budget: bool = False) -> Action:
        """A person approves a pending action. Budgets are checked again at this moment."""
        _check_text("by", by)
        _check_text("note", note, needed=False)
        with self._tx() as (db, now):
            action = self._load(db, action_id)
            overdue = self._overdue(action, now)
            if overdue:
                self._expire(db, now, action.id)
            else:
                self._approve(db, now, action, by, note, override_budget)
        if overdue:
            raise InvalidState(f"action {action.id} expired before approval")
        return self.get(action.id)

    def _approve(self, db: Store, now: float, action: Action, by: str, note: str, override_budget: bool) -> None:
        if action.status != PENDING:
            raise InvalidState(f"action {action.id} is {action.status}, not pending")
        over = self._exceeded(db, now, _request(action))
        if over and not override_budget:
            raise BudgetExceeded(
                "approving would exceed budget '" + "', '".join(b.label() for b in over)
                + "'; approve with override_budget=True to allow it anyway"
            )
        self._set(db, action.id, status=APPROVED, decided_at=now, decided_by=by,
                  reason=note or action.reason, budget_state="reserved", reserved_at=now)
        self._event(db, now, action.id, "approved", APPROVED, by,
                    {"note": note, "override_budget": bool(over and override_budget)})

    def reject(self, action_id: str, by: str, reason: str = "") -> Action:
        """A person refuses a pending action, or takes back an approved one that has not run. Its room in the budgets is free again."""
        _check_text("by", by)
        _check_text("reason", reason, needed=False)
        with self._tx() as (db, now):
            action = self._load(db, action_id)
            if action.status not in (PENDING, APPROVED):
                raise InvalidState(f"action {action.id} is {action.status} and cannot be rejected")
            budget = "released" if action.budget_state == "reserved" else action.budget_state
            self._set(db, action.id, status=REJECTED, decided_at=now, decided_by=by, reason=reason, budget_state=budget)
            self._event(db, now, action.id, "rejected", REJECTED, by, {"reason": reason})
            return self._load(db, action.id)

    def expire(self) -> list[Action]:
        """Mark pending actions whose approval deadline passed as expired."""
        with self._tx() as (db, now):
            rows = db.execute("SELECT id FROM actions WHERE status = ? AND expires_at IS NOT NULL AND expires_at < ? "
                              "ORDER BY created_at, rowid", (PENDING, now)).fetchall()
            return [self._expire(db, now, row["id"]) for row in rows]

    # ------------------------------------------------------------------ executing

    def _stack(self) -> tuple[Action, ...]:
        """The actions that this thread is running. A tool may call another one."""
        return getattr(self._here, "actions", ())

    @property
    def running(self) -> Action:
        """The action that this thread is running. A guarded tool hands its ``key`` to a service that removes duplicates."""
        if not self._stack():
            raise LedgerError("no action is running in this thread")
        return self._stack()[-1]

    def execute(self, action_id: str, executor: Callable[[Action], Any], *, retry_failed: bool = False,
                no_effect: NoEffects = ()) -> Any:
        """Run an approved action at most once and record the outcome.

        A succeeded action returns its stored result without running again. An
        action whose outcome is not known raises :class:`InDoubt` until a
        person calls :meth:`resolve`. It runs again on its own only if it was
        proposed as ``idempotent`` (the executor passes ``action.key`` to a
        service that removes duplicates).

        With ``hold_repeats_within`` in the policy, an action that no person
        has approved, or that has failed since, is looked at again before it
        starts. It waits for a person when something like it has been done or
        is in doubt.

        An exception of the executor says nothing about whether the action took
        effect, so its outcome is then unknown. An executor that knows that
        nothing has happened raises :class:`NoEffect`, or ``no_effect`` names
        the exceptions that mean it. Only then the action has ``failed``: the
        exception comes through, the budget is free again, and
        ``retry_failed`` lets the action run once more.
        """
        _takes_action(executor)
        certain = _certain(no_effect)
        action = self._patiently(lambda db, now, patient: self._claim(db, now, self._load(db, action_id), retry_failed, patient))
        return self._perform(action, executor, certain)

    def _claim(self, db: Store, now: float, action: Action, retry_failed: bool, patient: bool, same: _Same = _Same(),
               req: Request | None = None) -> tuple[Action, LedgerError | None]:
        """Move the action to ``executing``, or say why it must not run. State found on the way is kept.

        ``req`` is the request of a caller who brings both the data and the tool. The action was decided with the recorded
        data, so it does not start for any other.
        """
        if action.status == SUCCEEDED:
            return action, None
        if self._overdue(action, now):
            action = self._expire(db, now, action.id)
        if action.status == EXECUTING:
            if not self._lease_over(action, now):
                return action, InDoubt(action, "is being executed right now. Do not repeat it, ask for its result later.")
            action = self._interrupt(db, now, action)
        if action.status == UNKNOWN and not self._may_repeat(db, now, action):
            return action, _doubt(action, action.error, False)
        if req is None or not same.differences(action, req, everything=True):
            action = self._look_again(db, now, action, same, patient)
        if action.status == PENDING:
            return action, ApprovalRequired(action)
        if action.status in (REJECTED, EXPIRED):
            return action, ActionRejected(action)
        refuted = self._did_not_happen(db, action)
        if action.status == FAILED and not retry_failed and not (refuted and req is not None):
            return action, InvalidState(f"action {action.id} failed: {action.error}")
        if req is not None:
            conflict = self._conflict(db, now, action, req, same.differences(action, req, everything=True))
            if conflict is not None:
                return action, conflict
        if (other := self._instead(db, action)) is not None:
            return action, InvalidState(f"action {action.id} does not run: action {other.id} under the same key is {other.status}")
        if action.status == FAILED or (self.policy.hold_repeats_within and not self._person_approved(db, action)):
            own = bool(_noted(self._asked(db, action.id), "own_key"))
            twin = self._twin(db, now, _request(action), own, same, patient, action, self._since(db, action) if refuted else "")
            if twin is not None and action.status == UNKNOWN:  # the service would recognise this one, but not the other
                return action, _doubt(action, f"{action.error}; {_likeness(twin)}", False)
            if twin is not None:
                self._set(db, action.id, status=PENDING, decided_at=None, decided_by=None, expires_at=self._deadline(now), budget_state="released")
                action = self._hold(db, now, action, _likeness(twin), twin.id)
                return action, ApprovalRequired(action)
        if action.status == FAILED:
            if self._exceeded(db, now, _request(action)):
                return action, BudgetExceeded(f"retrying action {action.id} would exceed a budget")
            self._set(db, action.id, budget_state="reserved", reserved_at=now)
        self._set(db, action.id, status=EXECUTING, started_at=now, lease_until=now + self.lease,
                  attempts=action.attempts + 1, in_doubt=int(action.status == UNKNOWN), error=None)
        self._event(db, now, action.id, "started", EXECUTING, "executor", {"attempt": action.attempts + 1})
        return self._load(db, action.id), None

    def _lease_over(self, action: Action, now: float) -> bool:
        return action.lease_until is None or now >= action.lease_until

    def _may_repeat(self, db: Store, now: float, action: Action) -> bool:
        """Will the service recognise the key of an action whose outcome is unknown, also at the end of another run?"""
        if action.idempotent is True or not action.idempotent:
            return bool(action.idempotent)
        times = db.execute("SELECT MIN(CASE WHEN event = 'started' THEN at END) AS first, MAX(at) AS latest FROM events WHERE action_id = ?",
                           (action.id,)).fetchone()
        # A clock that was set back cannot tell how long ago the first run was.
        return bool(times["latest"] <= now and now + self.lease <= times["first"] + action.idempotent)

    def _perform(self, action: Action, executor: Callable[[Action], Any], certain: tuple[type[Exception], ...]) -> Any:
        """Run an action that was taken for execution, and record how it ended."""
        if action.status == SUCCEEDED:
            return action.result
        outer = self._stack()
        self._here.actions = (*outer, action)
        try:
            result = executor(action)
            if isinstance(result, Awaitable) or inspect.isgenerator(result):
                raise OutcomeUnknown(f"the executor returned an unfinished {type(result).__name__}")
        except BaseException as error:
            text = _message(error) if isinstance(error, (OutcomeUnknown, NoEffect)) else f"{type(error).__name__}: {_message(error)}"
            if isinstance(error, certain) and not isinstance(error, (OutcomeUnknown, InDoubt)):
                known = self._tell(action, FAILED, text)
            else:
                known = action
                with suppress(Exception):  # without a record the action stays "executing", and that becomes "unknown"
                    known = self._finish(action, UNKNOWN, text)
            if not isinstance(error, Exception):
                raise
            if known.status == SUCCEEDED:  # another run or a person has recorded it in the meantime
                return known.result
            if known.status in (EXECUTING, UNKNOWN):
                raise _doubt(known, known.error or text, bool(known.idempotent)) from error
            raise
        finally:
            self._here.actions = outer
        stored = _storable(result)
        self._tell(action, SUCCEEDED, None, stored)
        return json.loads(stored)

    def _tell(self, run: Action, outcome: str, error: str | None, result: str | None = None) -> Action:
        """Record an outcome that is certain. The ledger may be out of reach for a moment, and that must not turn a payment
        that was made into one that nobody knows about. All attempts together have one deadline: none waits beyond it for
        others who write."""
        pauses, end = iter(PAUSES), time.monotonic() + RECORDING
        while True:
            try:
                with self._store.hurried(end):
                    return self._finish(run, outcome, error, result)
            except Exception as problem:
                left = end - time.monotonic()
                pause = None if isinstance(problem, LedgerError) or left <= 0 else next(pauses, None)  # a ledger that was closed stays closed
                if pause is None:
                    raise NotRecorded(run, outcome, None if result is None else json.loads(result), problem) from problem
                time.sleep(min(pause, left))

    def _finish(self, run: Action, outcome: str, error: str | None, result: str | None = None) -> Action:
        """Record how a run ended, unless a later run or a person has settled the action in the meantime.

        A success is a fact and always counts. A failure counts only for the run that is still open, and it does not settle
        an action whose earlier run may have taken effect. An unknown outcome puts the action in doubt again, also when a
        person has said before the end of the run that it failed.
        """
        event = {SUCCEEDED: "succeeded", FAILED: "failed", UNKNOWN: "outcome_unknown"}[outcome]
        data = {"attempt": run.attempts, **({} if error is None else {"error": error})}
        with self._tx() as (db, now):
            action = self._load(db, run.id)
            ends = db.execute("SELECT data FROM events WHERE action_id = ? AND event IN (?, ?)", (run.id, event, f"late_{event}"))
            if any(_noted(json.loads(row["data"]), "attempt") == run.attempts for row in ends.fetchall()):
                return action  # recorded before, when the answer of the database was lost
            latest = action.attempts == run.attempts
            doubled = outcome == UNKNOWN and action.status == EXECUTING and not latest
            if doubled:  # the later run goes on, and its failure will not settle the action
                self._set(db, run.id, in_doubt=1, finished_at=self._not_before(now, action))
            if action.status == SUCCEEDED or doubled or (outcome == FAILED and not (latest and action.status in (EXECUTING, UNKNOWN))):
                self._event(db, now, run.id, f"late_{event}", action.status, "executor", data)
                return self._load(db, run.id)
            if outcome == FAILED and action.in_doubt:  # it is the end of the earlier run that counts
                self._set(db, run.id, status=UNKNOWN, error=f"{error}; an earlier run may have taken effect")
            else:
                budget = {SUCCEEDED: "spent", FAILED: "released", UNKNOWN: "reserved"}[outcome]
                self._set(db, run.id, status=outcome, error=error, finished_at=self._not_before(now, run, action), budget_state=budget,
                          **({"result": result, "lease_until": None} if outcome == SUCCEEDED else {}))
            action = self._load(db, run.id)
            self._event(db, now, run.id, event, action.status, "executor", data)
            return action

    def _not_before(self, end: float, *states: Action) -> float:
        """The end of a run, which is never before its start, nor before the action got its room in the budgets. So a clock
        that was set back does not move it into a period in which there was no room."""
        return max(end, *(moment or end for action in states for moment in (action.started_at, action.reserved_at)))

    def _end(self, action: Action, now: float) -> float:
        """When the last run of an action ended. One that was interrupted is taken to have ended with its lease at the latest."""
        if action.status != EXECUTING and action.finished_at is not None:
            return action.finished_at
        return self._not_before(min(action.lease_until or now, now), action)

    def _interrupt(self, db: Store, now: float, action: Action) -> Action:
        self._set(db, action.id, status=UNKNOWN, error="execution was interrupted", finished_at=self._end(action, now))
        self._event(db, now, action.id, "interrupted", UNKNOWN, "ledger")
        return self._load(db, action.id)

    def resolve(self, action_id: str, outcome: str, by: str, *, result: Any = None, note: str = "") -> Action:
        """A person states what really happened to an ``unknown`` or stuck action.

        ``"succeeded"`` counts in the budgets for the day on which the action ran. ``"failed"`` means that it took no effect.
        The next call of the guarded tool with the same data then runs it again, unless it was asked for in other words since.
        """
        if outcome not in (SUCCEEDED, FAILED):
            raise ValueError("outcome must be 'succeeded' or 'failed'")
        _check_text("by", by)
        _check_text("note", note, needed=False)
        with self._tx() as (db, now):
            action = self._load(db, action_id)
            if action.status not in (UNKNOWN, EXECUTING):
                raise InvalidState(f"action {action.id} is {action.status}; only unknown actions are resolved")
            self._set(db, action.id, status=outcome, finished_at=self._end(action, now),
                      budget_state="spent" if outcome == SUCCEEDED else "released",
                      result=_storable(result) if result is not None else action.result and _storable(action.result),
                      lease_until=None)
            self._event(db, now, action.id, "resolved", outcome, by, {"note": note})
            return self._load(db, action.id)

    def recover(self) -> list[Action]:
        """Every action whose outcome nobody knows, oldest first. Look here after a crash.

        An action that was left ``executing`` past its lease becomes ``unknown``: look it up at the service and record the
        truth with :meth:`resolve`. One whose lease has not ended stays ``executing``. It still runs, or its process has
        died, and ``lease_until`` says from when on it is ``unknown`` as well.
        """
        with self._tx() as (db, now):
            rows = db.execute(f"SELECT {COLUMNS} FROM actions WHERE status IN (?, ?) ORDER BY created_at, rowid", (EXECUTING, UNKNOWN)).fetchall()
            return [self._interrupt(db, now, action) if action.status == EXECUTING and self._lease_over(action, now) else action
                    for action in map(_row_to_action, rows)]

    def run(
        self,
        action: str,
        args: Mapping[str, Any] | None,
        executor: Callable[[Action], Any],
        *,
        agent: str = "agent",
        amount: Decimal | float | str | int | None = None,
        currency: str | None = None,
        category: str | None = None,
        key: str | None = None,
        idempotent: bool | float = False,
        must_match: str | Iterable[str] | None = None,
        retry_failed: bool = False,
        no_effect: NoEffects = (),
    ) -> Any:
        """Propose and, if allowed, execute in one call. Raises ApprovalRequired or ActionRejected otherwise.

        Under a key of your own the action starts only with the recorded data, and a key that is recorded for another
        action raises :class:`KeyConflict`. The other options are those of :meth:`propose` and :meth:`execute`.
        """
        _takes_action(executor)
        certain = _certain(no_effect)
        req = _requested(agent, action, args, amount, currency, category)
        taken = self._ask(req, key, idempotent, _Same(_names(must_match)), start=True, retry_failed=retry_failed)
        return self._perform(taken, executor, certain)

    def drain(self, handlers: Mapping[str, Callable[[Action], Any]], *, no_effect: NoEffects = ()) -> list[tuple[Action, Any]]:
        """Execute every approved action that has a handler, for example after people approved them. ``no_effect`` is that of
        :meth:`execute`."""
        with self._store.reading() as db:
            rows = db.execute("SELECT id, action FROM actions WHERE status = ? ORDER BY created_at, rowid", (APPROVED,)).fetchall()
        done = []
        for row in rows:
            handler = handlers.get(row["action"])
            if handler is None:
                continue
            try:
                result = self.execute(row["id"], handler, no_effect=no_effect)
            except NotRecorded:  # nobody else knows how this action ended
                raise
            except Exception as error:
                result = error
            done.append((self.get(row["id"]), result))
        return done

    def guard(self, action: str | None = None, *, agent: str = "agent", amount: str | Callable[[dict[str, Any]], Any] | None = None,
              currency: str | Callable[[dict[str, Any]], Any] | None = None, category: str | None = None,
              key: str | Callable[[dict[str, Any]], Any] | None = None,
              must_match: str | Iterable[str] | None = None,
              idempotent: bool | float = False,
              retry_failed: bool = False,
              no_effect: NoEffects = ()) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        """Decorator for a tool function: every call goes through the ledger.

        ``amount``, ``currency`` and ``key`` name an argument of the tool (or
        are functions of its arguments); a ``currency`` that is no parameter
        of the tool is the currency itself, such as ``"EUR"``. Where a tool
        collects keywords (``**more``), all three may name a keyword. There
        only a currency in capitals is the currency itself, and a call with a
        keyword of that name is a ``ValueError``. A name that is both a
        parameter and a keyword means the parameter.

        ``key`` says which calls are the same request: with ``key="invoice"``
        an invoice is paid once, whatever the other arguments say and
        whichever agent asks. The name of the tool is part of the key, so two
        tools never share one. A request that failed or was refused may come
        again with other arguments and is then decided anew. Without a key,
        or when it gives nothing, every argument counts. When a rule or budget
        for this tool looks at an amount or a currency, leaving it out raises
        ``ValueError``. With ``amount`` a call that names none is one that
        has forgotten it: it waits for a person where any budget or rule,
        also one for every action, looks at the amount.

        ``must_match`` names the arguments that have to be the recorded ones
        when a key comes again, for example ``("supplier", "amount",
        "currency")``, or ``"*"`` for all. A call that says something else
        raises :class:`KeyConflict` instead of returning the result of another
        request. An action that still has to run, for example after an
        approval, starts only for exactly the recorded data, with or without
        ``must_match``.

        ``idempotent`` says that the service behind the tool removes duplicates
        by key: ``True``, or the number of seconds for which it remembers one.
        The tool finds the key in ``ledger.running.key``.

        When the tool raises an exception, nobody can tell whether it took
        effect: the call raises :class:`InDoubt`, and a person has to look.
        ``no_effect`` names the exceptions after which it is certain that
        nothing has happened, and the tool can raise :class:`NoEffect`. Such a
        call has failed. When it comes again, it raises :class:`InvalidState`
        with the reason, so an agent that repeats itself does not knock on a
        closed door. With ``retry_failed`` it runs once more, for failures that
        pass.

        When the policy needs a person, the call raises
        :class:`ApprovalRequired` with a message for the agent.
        """

        def pick_amount(values: dict[str, Any]) -> Any:
            if callable(amount):
                return amount(values)
            return values.get(amount) if isinstance(amount, str) else None

        def pick_currency(values: dict[str, Any], fixed: bool) -> Any:
            if callable(currency):
                return currency(values)
            return currency if fixed or currency is None else values.get(currency)

        def pick_key(values: dict[str, Any]) -> Any:
            return key(values) if callable(key) else values.get(key) if key is not None else None

        certain = _certain(no_effect)
        for what, how in (("amount", amount), ("currency", currency), ("key", key)):
            if how is not None and not isinstance(how, str) and not callable(how):
                raise TypeError(f"{what} must be the name of an argument or a function of the arguments, got {type(how).__name__}: {shown(how)}")

        def decorate(fn: Callable[..., Any]) -> Callable[..., Any]:
            name = action or fn.__name__
            _refuse_async(fn)
            _requested(agent, name, None, None, None, category)  # what is wrong here is wrong before the first call
            signature = inspect.signature(fn)
            extra = next((p.name for p in signature.parameters.values() if p.kind is p.VAR_KEYWORD), None)
            for what, argument in (("amount", amount), ("key", key)):
                if isinstance(argument, str) and argument not in signature.parameters and extra is None:
                    raise ValueError(f"{name} has no argument {argument!r} to take the {what} from")
            if unsaid := self.policy.unsaid(name, agent, amount is not None, currency is not None):
                raise ValueError(f"{unsaid}, and guard() does not say where {name} has it: "
                                 'guard(amount="<name of the argument>", currency="<name of the argument, or EUR>")')
            known = {*signature.parameters, "*", *(what for what, how in (("amount", amount), ("currency", currency)) if how is not None)}
            for argument in _names(must_match):
                if key is None:
                    raise ValueError("must_match needs a key: without one, a call with other data is another request")
                if argument not in known and extra is None:
                    raise ValueError(f"{name} has no argument {argument!r} that must match")
            # The currency itself, and not where to find it.
            fixed = isinstance(currency, str) and currency not in signature.parameters and (extra is None or currency == currency.upper())
            same = _Same(_names(must_match), amount if isinstance(amount, str) else None, currency if isinstance(currency, str) and not fixed else None,
                         extra, _defaults(signature))

            @functools.wraps(fn)
            def wrapper(*args: Any, **kwargs: Any) -> Any:
                bound = signature.bind(*args, **kwargs)
                bound.apply_defaults()
                recorded = dict(bound.arguments)
                values = same.by_name(recorded)
                if fixed and currency in values:
                    raise ValueError(f"{name} is guarded with the currency {currency!r}, and this call has a keyword of that name. To take "
                                     f"the currency from it, give guard() a function: currency=lambda values: values[{currency!r}]")
                req = _requested(agent, name, recorded, pick_amount(values), pick_currency(values, fixed), category, priced=amount is not None)
                about = pick_key(values)
                own = None if about is None or about == "" else self.make_key("", name, {"key": about})
                taken = self._ask(req, own, idempotent, same, start=True, replaces=own is not None, retry_failed=retry_failed)
                return self._perform(taken, lambda act: fn(*bound.args, **bound.kwargs), certain)

            return wrapper

        return decorate

    # ------------------------------------------------------------------ reading

    def get(self, action_id: str) -> Action:
        with self._store.reading() as db:
            return self._load(db, action_id)

    def ids(self, start: str) -> list[str]:
        """The ids that begin with these characters, for people who do not want to type a whole one."""
        _check_text("the beginning of an id", start)
        with self._store.reading() as db:
            return [row["id"] for row in db.execute("SELECT id FROM actions WHERE substr(id, 1, ?) = ?", (len(start), start)).fetchall()]

    def pending(self) -> list[Action]:
        """Every action that waits for a person, oldest first. Overdue ones are marked expired."""
        self.expire()
        return self.history(status=PENDING, limit=-1, oldest_first=True)

    def history(self, *, agent: str | None = None, status: str | None = None, limit: int = 100,
                oldest_first: bool = False) -> list[Action]:
        """The latest actions, newest first. A negative ``limit`` means all of them. ``status`` is one of the eight states."""
        _check_text("agent", agent, needed=False)
        if status is not None and status not in STATES:
            raise ValueError(f"status must be one of {', '.join(STATES)}, got {shown(status)}")
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise TypeError(f"limit must be a whole number, got {type(limit).__name__}: {shown(limit)}")
        query = f"SELECT {COLUMNS} FROM actions WHERE 1 = 1"
        params: list[Any] = []
        if agent:
            query += " AND agent = ?"
            params.append(agent)
        if status:
            query += " AND status = ?"
            params.append(status)
        order = "ASC" if oldest_first else "DESC"
        query += f" ORDER BY created_at {order}, rowid {order}"
        if limit >= 0:
            query += " LIMIT ?"
            params.append(min(limit, 2**62))  # more than a store can count means all as well
        with self._store.reading() as db:
            return [_row_to_action(row) for row in db.execute(query, params).fetchall()]

    def events(self, action_id: str | None = None) -> list[dict[str, Any]]:
        with self._store.reading() as db:
            if action_id:
                action = self._load(db, action_id)
                rows = db.execute("SELECT * FROM events WHERE action_id = ? ORDER BY seq", (action.id,))
            else:
                rows = db.execute("SELECT * FROM events ORDER BY seq")
            return [{**dict(row), "data": json.loads(row["data"])} for row in rows.fetchall()]

    def verify(self) -> tuple[bool, str]:
        """Check the hash chain of the history and that every action is as its last event left it."""
        try:
            events, rows, counted = self._store.snapshot(COLUMNS)
        except sqlite3.DatabaseError as error:
            if "locked" in str(error):
                raise
            return False, f"the file is damaged: {error}"
        actions = {row["id"]: row for row in rows}
        prev = GENESIS
        last: dict[str, Any] = {}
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
        return True, f"{len(events)} event{'s' * (len(events) != 1)}, chain intact, head {prev[:16]}"
