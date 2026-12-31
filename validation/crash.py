"""Kill processes in the middle of payments, then let the bank say what really happened.

Two worker processes share a list of invoices. They die by SIGKILL inside a transaction, just before the money moves or
just after it, and they are started again until everything is settled. The bank keeps a file of its own, which no other
part of the test writes to. At the end this file is compared with what each system believes.

    python validation/crash.py SYSTEM FIRST LAST FOLDER           one process at a time moves on, in an order set by the seed
    python validation/crash.py SYSTEM FIRST LAST FOLDER --free    all processes run at once and die at any moment

The seeds fix the figures of the first form. The second is for the systems with a ledger; its order is never the same.
"""

from __future__ import annotations

import json
import os
import random
import select
import signal
import sqlite3
import struct
import sys
import traceback
from collections import Counter
from collections.abc import Callable
from contextlib import suppress
from decimal import Decimal
from pathlib import Path
from typing import Any

from brillq_ledger import (
    Action,
    Budget,
    InvalidState,
    Ledger,
    LedgerError,
    OutcomeUnknown,
    Policy,
    Rule,
)

INVOICES, WORKERS, LEASE, PASSES, PARTS = 10, 2, 300.0, 60, 5
NOON = 1_767_182_400.0  # 31 December 2025, 12:00 UTC
# What happens to one call of the bank, and to one SQL statement of the system under test.
FATES = {"dies before paying": 0.08, "dies after paying": 0.08, "no answer, not paid": 0.04, "no answer, but paid": 0.04}
DECLINED, DIES_IN_SQL = 0.08, 0.004

connect = sqlite3.connect


class Declined(Exception):
    pass


class NoAnswer(Exception):
    pass


def die() -> None:
    os.kill(os.getpid(), signal.SIGKILL)


# ---------------------------------------------------------------------------------------------- one process

class Process:
    """What a process of the test knows: its time, and the pipes over which it waits for its turn."""

    def __init__(self) -> None:
        self.now, self.turns, self.reports = NOON, -1, -1

    def point(self, message: int = 255) -> None:
        """Stop here until it is this process's turn again."""
        if self.turns < 0:
            return
        os.write(self.reports, bytes([message]))
        turn = os.read(self.turns, 8)
        if not turn:
            os._exit(3)
        self.now = struct.unpack("<d", turn)[0]


me = Process()


def clock() -> float:
    return me.now


# ---------------------------------------------------------------------------------------------- the invoices and the bank

class Round:
    def __init__(self, seed: int, instalments: bool = False) -> None:
        rng = random.Random(f"round {seed}")
        self.seed = seed
        self.amounts = {f"INV-{seed}-{i}": Decimal(rng.randrange(1000, 20000)) / 100 for i in range(INVOICES)}
        if instalments:  # the parts of a contract are all alike
            names = list(self.amounts)
            self.amounts = {name: self.amounts[names[i - i % PARTS]] for i, name in enumerate(names)}
        self.declined = {invoice for invoice in self.amounts if rng.random() < DECLINED}
        # Most invoices fit into the daily limit, but not all of them.
        self.limit = (sum(self.amounts.values(), Decimal(0)) * Decimal(rng.randrange(60, 110)) / 100).quantize(Decimal(1))
        self.orders = [rng.sample(list(self.amounts), INVOICES) for _ in range(WORKERS)]


class Bank:
    """Pays every time it is asked. It recognises a repeated order only by its key, when it gets one."""

    def __init__(self, file: Path, round_: Round) -> None:
        self.file, self.round = file, round_
        file.touch()

    def _write(self, **line: str) -> None:
        handle = os.open(self.file, os.O_WRONLY | os.O_APPEND)
        os.write(handle, (json.dumps(line) + "\n").encode())
        os.fsync(handle)
        os.close(handle)

    def lines(self, kind: str) -> list[dict[str, str]]:
        return [line for line in map(json.loads, self.file.read_text().splitlines()) if kind in line]

    def has_paid(self, invoice: str) -> bool:
        return any(line["paid"] == invoice for line in self.lines("paid"))

    def pay(self, invoice: str, key: str = "", amount: Decimal | None = None) -> str:
        self._write(asked=invoice)
        attempt = sum(line["asked"] == invoice for line in self.lines("asked"))
        # The same call of the same invoice meets the same fate, whichever system makes it.
        chance = random.Random(f"{invoice} call {attempt}").random()
        fate = next((name for i, name in enumerate(FATES) if chance < sum(list(FATES.values())[:i + 1])), "")
        me.point()
        if invoice in self.round.declined:
            raise Declined("no such account")
        if fate == "dies before paying":
            die()
        if fate == "no answer, not paid":
            raise NoAnswer
        if not key or all(line["key"] != key for line in self.lines("paid")):
            self._write(paid=invoice, amount=str(self.round.amounts[invoice] if amount is None else amount), key=key)
        me.point()
        if fate == "dies after paying":
            die()
        if fate == "no answer, but paid":
            raise NoAnswer
        return "paid"


# ---------------------------------------------------------------------------------------------- the systems

class WithLedger:
    """brillQ Ledger as its README describes it. A person looks at the statement of the bank when the ledger asks."""

    key_is_known, says_no_answer = False, True

    def __init__(self, folder: Path, round_: Round, bank: Bank) -> None:
        self.file, self.round, self.bank = folder / "ledger.db", round_, bank
        self.policy = Policy([Rule("approve", action="pay", min_amount=150), Rule("allow", action="pay")],
                             [Budget(limit=round_.limit, currency="EUR", action="pay", period="day")])
        self.asked: Counter[str] = Counter()

    def open(self) -> Ledger:
        return Ledger(self.file, self.policy, clock=clock, lease=LEASE)

    def invoice(self, action: Action) -> str:
        return str(action.args["invoice"])

    def work(self, index: int) -> None:
        ledger = self.open()

        def pay(action: Any) -> str:
            try:
                return self.bank.pay(action.args["invoice"], action.key if self.key_is_known else "")
            except NoAnswer as error:
                if self.says_no_answer:
                    raise OutcomeUnknown("the bank did not answer") from error
                raise

        for invoice in self.round.orders[index]:
            me.point()
            action = ledger.propose("pay", {"invoice": invoice}, agent="accounts", amount=self.round.amounts[invoice],
                                    currency="EUR", idempotent=self.key_is_known)
            me.point()
            # A person who has seen that the bank did not pay lets the payment run again.
            again = action.status == "failed" and ledger.events(action.id)[-1]["event"] == "resolved"
            with suppress(LedgerError, Declined, NoAnswer):
                ledger.execute(action.id, pay, retry_failed=again)

    def person(self) -> None:
        ledger = self.open()
        ledger.recover()
        for action in ledger.pending():
            me.point()
            try:
                ledger.approve(action.id, by="anna")
            except LedgerError:
                ledger.reject(action.id, by="anna", reason="over the limit")
        for action in ledger.history(status="unknown", limit=-1):
            if action.idempotent and action.attempts < 3:
                continue  # a worker runs it again by itself
            me.point()
            try:
                ledger.resolve(action.id, "succeeded" if self.bank.has_paid(self.invoice(action)) else "failed", by="anna")
            except InvalidState:
                if not action.idempotent:
                    raise  # otherwise a worker has run it again and settled it while the person was looking

    def settled(self) -> bool:
        with self.open() as ledger:
            actions = ledger.history(limit=-1)
            left = [a for a in actions if a.status not in ("succeeded", "rejected", "failed")]
            # Failed because a person said so: it is paid in the next pass, unless the limit has been used up since.
            spent = Decimal(ledger.budgets()[0]["spent"])
            paid = {self.invoice(a) for a in actions if a.status == "succeeded"}
            left += [a for a in actions if a.status == "failed" and self.invoice(a) not in paid and a.amount is not None
                     and [e for e in ledger.events(a.id) if e["event"] != "conflict"][-1]["event"] == "resolved"
                     and spent + a.amount <= self.round.limit]
            return len({self.invoice(a) for a in actions}) == INVOICES and not left

    def says(self) -> dict[str, str]:
        with self.open() as ledger:
            ok, why = ledger.verify()
            if not ok:
                raise AssertionError(why)
            words = {"succeeded": "paid", "failed": "not paid", "rejected": "not paid"}
            self.asked["a person looked at the statement"] = sum(e["event"] == "resolved" for e in ledger.events())
            said = {self.invoice(a): words.get(a.status, a.status) for a in ledger.history(limit=-1, oldest_first=True)}
            # An invoice may have come to nothing under one amount and be paid under another.
            return {**said, **{self.invoice(a): "paid" for a in ledger.history(status="succeeded", limit=-1)}}


class WithLedgerAndKey(WithLedger):
    """The same with a bank that recognises the key of an action, so that the ledger may run it again by itself."""

    key_is_known = True


class WithLedgerButPlainErrors(WithLedger):
    """The same with a tool that reports a missing answer as an ordinary error, not as OutcomeUnknown."""

    says_no_answer = False


class WithInstalments(WithLedger):
    """Two contracts are paid in five equal instalments each, through a guarded tool. For some instalments the second worker
    has an old copy of the contract, with another amount. What the bank gets has to be what the ledger says."""

    def __init__(self, folder: Path, round_: Round, bank: Bank) -> None:
        super().__init__(folder, round_, bank)
        rng = random.Random(f"old copies {round_.seed}")
        self.old = {invoice: amount + 10 for invoice, amount in round_.amounts.items() if rng.random() < 0.3}

    def invoice(self, action: Action) -> str:
        return f"INV-{self.round.seed}-{action.args['contract'] * PARTS + action.args['part'] - 1}"

    def work(self, index: int) -> None:
        ledger = self.open()

        @ledger.guard(agent=f"worker {index}", amount="amount", currency="EUR", key=lambda asked: (asked["contract"], asked["part"]),
                      must_match=("amount", "currency"))
        def pay(contract: int, part: int, amount: Decimal) -> str:
            try:
                return self.bank.pay(self.invoice(ledger.running), amount=amount)
            except NoAnswer as error:
                raise OutcomeUnknown("the bank did not answer") from error

        for invoice in self.round.orders[index]:
            me.point()
            contract, part = divmod(list(self.round.amounts).index(invoice), PARTS)
            amount = self.old.get(invoice, self.round.amounts[invoice]) if index else self.round.amounts[invoice]
            with suppress(LedgerError, Declined):
                pay(contract, part + 1, amount)

    def says(self) -> dict[str, str]:
        said = super().says()
        with self.open() as ledger:
            recorded = {self.invoice(a): a.amount for a in ledger.history(status="succeeded", limit=-1)}
            self.asked["requests with another amount, refused"] = sum(e["event"] == "conflict" for e in ledger.events())
        self.asked["paid with another amount than recorded"] = sum(
            recorded.get(line["paid"]) != Decimal(line["amount"]) for line in self.bank.lines("paid"))
        return said


class Table:
    """A table of payments in SQLite, as it is often written by hand."""

    def __init__(self, folder: Path, round_: Round, bank: Bank) -> None:
        self.file, self.round, self.bank = folder / "table.db", round_, bank
        self.asked: Counter[str] = Counter()
        with self.open() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE payments (invoice TEXT PRIMARY KEY, amount INTEGER, state TEXT)")

    def open(self) -> sqlite3.Connection:
        return sqlite3.connect(self.file, timeout=30, isolation_level=None)

    def full(self, db: sqlite3.Connection, invoice: str) -> bool:
        spent = db.execute("SELECT COALESCE(SUM(amount), 0) FROM payments WHERE state IN ('started', 'paid')").fetchone()[0]
        return bool(spent + self.cents(invoice) > self.round.limit * 100)

    def cents(self, invoice: str) -> int:
        return int(self.round.amounts[invoice] * 100)

    def person(self) -> None:
        pass

    def rows(self) -> dict[str, str]:
        with self.open() as db:
            return dict(db.execute("SELECT invoice, state FROM payments"))

    def settled(self) -> bool:
        return len(self.rows()) == INVOICES

    def says(self) -> dict[str, str]:
        return {invoice: {"paid": "paid", "started": "open"}.get(state, "not paid") for invoice, state in self.rows().items()}


class LookUpThenPay(Table):
    def work(self, index: int) -> None:
        db = self.open()
        for invoice in self.round.orders[index]:
            me.point()
            if db.execute("SELECT 1 FROM payments WHERE invoice = ?", (invoice,)).fetchone():
                continue
            state = "over the limit"
            if not self.full(db, invoice):
                me.point()
                try:
                    self.bank.pay(invoice)
                    state = "paid"
                except Declined:
                    state = "declined"
                except NoAnswer:
                    continue  # try again in the next pass
            db.execute("INSERT OR IGNORE INTO payments VALUES (?, ?, ?)", (invoice, self.cents(invoice), state))


class ClaimThenPay(Table):
    def work(self, index: int) -> None:
        db = self.open()
        for invoice in self.round.orders[index]:
            me.point()
            db.execute("BEGIN IMMEDIATE")
            state = "over the limit" if self.full(db, invoice) else "started"
            fresh = db.execute("INSERT OR IGNORE INTO payments VALUES (?, ?, ?)", (invoice, self.cents(invoice), state)).rowcount
            db.execute("COMMIT")
            if not fresh or state != "started":
                continue
            me.point()
            with suppress(NoAnswer):
                try:
                    self.bank.pay(invoice)
                    state = "paid"
                except Declined:
                    state = "declined"
                db.execute("UPDATE payments SET state = ? WHERE invoice = ?", (state, invoice))


class RetryWithoutRecord:
    """Every worker has its own half of the invoices. After a crash it goes on with the first one not reported as done."""

    def __init__(self, folder: Path, round_: Round, bank: Bank) -> None:
        self.round, self.bank = round_, bank
        self.invoices = list(round_.amounts)
        self.done: set[int] = set()
        self.asked: Counter[str] = Counter()

    def work(self, index: int) -> None:
        for i, invoice in enumerate(self.invoices):
            while i % WORKERS == index and i not in self.done:
                me.point()
                try:
                    self.bank.pay(invoice)
                except Declined:
                    pass
                except NoAnswer:
                    continue
                me.point(i)
                break

    def person(self) -> None:
        pass

    def settled(self) -> bool:
        return len(self.done) == INVOICES

    def says(self) -> dict[str, str]:
        return {invoice: "not paid" if invoice in self.round.declined else "paid" for invoice in self.invoices}


SYSTEMS: dict[str, Callable[[Path, Round, Bank], Any]] = {
    "brillQ Ledger": WithLedger,
    "brillQ Ledger, the bank recognises the key": WithLedgerAndKey,
    "brillQ Ledger, a missing answer reported as an error": WithLedgerButPlainErrors,
    "brillQ Ledger, equal instalments": WithInstalments,
    "look it up, then pay": LookUpThenPay,
    "claim it, then pay": ClaimThenPay,
    "retry without a record": RetryWithoutRecord,
}


# ---------------------------------------------------------------------------------------------- processes and their turns

class Worker:
    """A process that has been started, seen from the test."""

    def __init__(self, task: Callable[[], None], name: str, now: float, *, in_turns: bool = True) -> None:
        turns, reports = os.pipe(), os.pipe()
        self.pid = os.fork()
        if self.pid == 0:
            code = 1
            try:
                me.now, me.turns, me.reports = now, turns[0] if in_turns else -1, reports[1]
                os.close(turns[1])
                os.close(reports[0])
                rng = random.Random(name)

                def statement(text: str) -> None:
                    if text.startswith(("BEGIN", "COMMIT", "SELECT", "INSERT", "UPDATE")) and rng.random() < DIES_IN_SQL:
                        die()

                def traced(*args: Any, **options: Any) -> sqlite3.Connection:
                    connection = connect(*args, **options)
                    connection.set_trace_callback(statement)
                    return connection

                sqlite3.connect = traced  # type: ignore[assignment]
                task()
                code = 0
            except BaseException:
                traceback.print_exc()
            finally:
                sys.stderr.flush()
                os._exit(code)
        os.close(turns[0])
        os.close(reports[1])
        self.turns, self.reports = turns[1], reports[0]
        self.killed = False

    def message(self) -> int | None:
        """Wait until the process stops at a point, or return None when it has ended."""
        data = os.read(self.reports, 1)
        if data:
            return data[0]
        self.close()
        return None

    def go(self, now: float) -> None:
        os.write(self.turns, struct.pack("<d", now))

    def close(self) -> None:
        _, status = os.waitpid(self.pid, 0)
        os.close(self.turns)
        os.close(self.reports)
        self.killed = os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGKILL
        if not self.killed and status:
            raise AssertionError(f"a worker ended with status {status}")


def in_turns(system: Any, tasks: list[Callable[[], None]], restarts: int, rng: random.Random, name: str, now: float,
             counts: Counter[str]) -> float:
    """Run the tasks at the same time, but let only one process move on at any moment: the order comes from ``rng``."""
    live: dict[int, Worker] = {}

    def start(i: int) -> None:
        counts["processes"] += 1
        live[i] = Worker(tasks[i], f"{name} {counts['processes']}", now)
        listen(i)

    def listen(i: int) -> None:
        nonlocal restarts
        message = live[i].message()
        if message is None:
            killed = live.pop(i).killed
            counts["killed"] += killed
            if killed and restarts:
                restarts -= 1
                start(i)
        elif message < 255:
            system.done.add(message)

    for i in range(len(tasks)):
        start(i)
    while live:
        i = rng.choice(sorted(live))
        now += rng.random()
        live[i].go(now)
        listen(i)
    return now


def at_once(system: Any, tasks: list[Callable[[], None]], restarts: int, rng: random.Random, name: str, now: float,
            counts: Counter[str]) -> float:
    """Run the tasks at the same time and kill one of them after a random time, again and again."""
    live: dict[int, Worker] = {}

    def start(i: int) -> None:
        counts["processes"] += 1
        live[i] = Worker(tasks[i], f"{name} {counts['processes']}", now, in_turns=False)

    for i in range(len(tasks)):
        start(i)
    while live:
        ended, _, _ = select.select([w.reports for w in live.values()], [], [], rng.uniform(0, 0.03) if restarts else None)
        for i in [i for i, w in live.items() if w.reports in ended]:
            live[i].message()
            killed = live.pop(i).killed
            counts["killed"] += killed
            if killed and restarts:
                restarts -= 1
                start(i)
        if live and not ended:
            os.kill(rng.choice(list(live.values())).pid, signal.SIGKILL)
    return now


def play(system: Any, rng: random.Random, name: str, move: Callable[..., float]) -> Counter[str]:
    """Run the system until everything is settled."""
    counts: Counter[str] = Counter()
    now = NOON
    workers = [lambda index=index: system.work(index) for index in range(WORKERS)]  # type: ignore[misc]
    for _ in range(PASSES):
        # In every other pass, more or less, a person works at the same time.
        now = move(system, [*workers, system.person] if rng.random() < 0.5 else workers, 3, rng, name, now, counts)
        now += LEASE + 1  # nobody is left, so every lease runs out
        now = move(system, [system.person], 20, rng, name, now, counts)
        me.now = now
        if system.settled():
            return counts
    raise AssertionError(f"round {name} is not settled")


def judge(round_: Round, bank: Bank, says: dict[str, str]) -> dict[str, int]:
    """Compare what a system believes with the file of the bank."""
    paid = Counter(line["paid"] for line in bank.lines("paid"))
    total = sum((Decimal(line["amount"]) for line in bank.lines("paid")), Decimal(0))
    word = {invoice: says.get(invoice, "never heard of it") for invoice in round_.amounts}
    return {
        "invoices": len(round_.amounts),
        "paid": len(paid),
        "paid more than once": sum(n > 1 for n in paid.values()),
        "said to be paid, but was not": sum(word[i] == "paid" and not paid[i] for i in word),
        "said not to be paid, but was": sum(word[i] == "not paid" and paid[i] > 0 for i in word),
        "left open": sum(w not in ("paid", "not paid") for w in word.values()),
        "left open and never paid": sum(word[i] not in ("paid", "not paid") and not paid[i] for i in word),
        "not paid, although accepted by the bank and within the limit": sum(
            not paid[i] and i not in round_.declined and total + round_.amounts[i] <= round_.limit for i in word),
        "rounds over the limit": int(total > round_.limit),
    }


def rounds(name: str, first: int, last: int, folder: Path, move: Callable[..., float]) -> dict[str, int]:
    total: Counter[str] = Counter()
    for seed in range(first, last + 1):
        place = folder / f"{list(SYSTEMS).index(name)}-{seed}"
        place.mkdir(parents=True)
        round_ = Round(seed, instalments=SYSTEMS[name] is WithInstalments)
        bank = Bank(place / "bank.jsonl", round_)
        system = SYSTEMS[name](place, round_, bank)
        counts = play(system, random.Random(f"turns {seed}"), str(seed), move)
        says = system.says()
        total.update({"rounds": 1, **counts, **judge(round_, bank, says), **system.asked})
    return dict(total)


def stalled(file: Path, key_is_known: bool) -> dict[str, Any]:
    """A worker sleeps for longer than its lease. A person sees no payment on the statement and lets it run again. Then
    the first worker wakes up and pays as well."""
    now, paid = NOON, []

    def bank(key: str) -> None:
        if not (key_is_known and key in paid):
            paid.append(key)

    with Ledger(file, Policy(default="allow"), clock=lambda: now, lease=LEASE) as ledger:
        action = ledger.propose("pay", {"invoice": "INV-1"}, amount=100, currency="EUR")

        def slow(run: Any) -> None:
            nonlocal now
            now += LEASE + 1
            ledger.recover()
            ledger.resolve(action.id, "failed", by="anna", note="not on the statement")
            ledger.execute(action.id, lambda again: bank(again.key), retry_failed=True)
            bank(run.key)

        ledger.execute(action.id, slow)
        return {"payments": len(paid), "history": [event["event"] for event in ledger.events()]}


if __name__ == "__main__":
    print(json.dumps(rounds(sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), Path(sys.argv[4]),
                            at_once if "--free" in sys.argv else in_turns)))
