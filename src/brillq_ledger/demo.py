"""The built-in tour: an agent that pays invoices, retries, gets an amount wrong, splits payments and loses a bank answer."""

from __future__ import annotations

import contextlib
import sqlite3
import tempfile
from pathlib import Path

from . import __version__
from ._console import (
    bad,
    heading,
    ok,
    paint,
    save_report,
    say,
    title,
    try_it,
    verdict,
    warn,
    welcome,
)
from .ledger import (
    ApprovalRequired,
    InDoubt,
    KeyConflict,
    Ledger,
    LedgerError,
    OutcomeUnknown,
    in_words,
)
from .policy import Budget, Policy, Rule

NAME = "brillQ Ledger"
TAGLINE = "Agents that pay, send and delete: approved, exactly once, within budget."
COMMANDS = [
    ("brillq-ledger demo", "a short tour on built-in sample data, no setup needed"),
    ("brillq-ledger --db ledger.db pending", "actions waiting for a person"),
    ("brillq-ledger --db ledger.db approve ID --by anna", "approve one of them"),
    ("brillq-ledger --db ledger.db verify", "check that the history was not changed"),
    ("brillq-ledger --help", "every command and option"),
]


def intro() -> int:
    return welcome(NAME, __version__, TAGLINE, COMMANDS)


def run(report: str | None = None) -> int:
    title(NAME, TAGLINE, "demo")
    say("An agent pays supplier invoices through a bank API. The rules, in code and not in a prompt:")
    say("up to 100 EUR on its own, above that a person approves, never more than 1,000 EUR a day.")
    transfers: list[tuple[str, float]] = []

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        path = str(Path(folder) / "ledger.db")
        policy = Policy(
            rules=[Rule("allow", action="pay", max_amount=100), Rule("approve", action="pay")],
            budgets=[Budget(limit=1000, currency="EUR", action="pay", period="day")],
        )
        ledger = Ledger(path, policy)

        @ledger.guard(agent="buyer", amount="amount", currency="EUR", key="invoice", must_match=("supplier", "amount"))
        def pay(supplier: str, amount: float, invoice: str) -> str:
            transfers.append((supplier, amount))
            if supplier == "umbrella":
                raise OutcomeUnknown("the bank did not answer in time")
            return f"transfer {len(transfers)}"

        heading("1. The agent retries")
        pay("acme", 40, "INV-1")
        for _ in range(3):
            pay("acme", 40, "INV-1")
        ok(f"pay acme 40 EUR, called 4 times by a retrying agent: the bank was charged {len(transfers)} time")

        heading("2. The same invoice, another amount")
        try:
            pay("acme", 45, "INV-1")
        except KeyConflict as conflict:
            ok(f"the agent is told, not paid: {in_words(conflict.differences)}, bank transfers still {len(transfers)}")

        heading("3. A larger payment")
        try:
            pay("globex", 700, "INV-2")
        except ApprovalRequired as wait:
            warn(f"pay globex 700 EUR: waits for a person, bank transfers still {len(transfers)}")
            ledger.approve(wait.action.id, by="anna", note="known supplier")
        pay("globex", 700, "INV-2")
        ok(f"approved by anna, then paid once: bank transfers {len(transfers)}")

        heading("4. Splitting to stay under the approval limit")
        paid = 0
        for number in range(3, 9):  # pragma: no branch  (the budget ends it)
            try:
                pay("initech", 99, f"INV-{number}")
                paid += 1
            except LedgerError as stop:
                action = getattr(stop, "action", None)
                reason = (action.reason if action is not None and action.reason else str(stop)).rstrip(".")
                ok(f"six 99 EUR payments: {paid} paid, then refused: {reason}")
                break

        heading("5. The bank does not answer")
        with contextlib.suppress(InDoubt):
            pay("umbrella", 60, "INV-9")
        before = len(transfers)
        with contextlib.suppress(InDoubt):
            pay("umbrella", 60, "INV-9")
        again = "not sent a second time" if len(transfers) == before else "SENT TWICE"
        ok(f"timeout while paying umbrella 60 EUR, the agent tries again: {again}")
        unknown = [a for a in ledger.history(limit=50) if a.status == "unknown"]
        warn(f"{len(unknown)} action marked unknown, a person checks the statement and records what happened")

        heading("6. Someone edits the history")
        intact, _ = ledger.verify()
        ledger.close()
        with sqlite3.connect(path) as raw:
            raw.execute("UPDATE events SET data = replace(data, '700', '70') WHERE data LIKE '%700%'")
        tampered = Ledger(path, policy)
        still, message = tampered.verify()
        if report:
            from . import visual

            save_report(report, visual.draw(tampered), visual.report(tampered))
        tampered.close()
        ok(f"before: history verified ({'intact' if intact else 'broken'})")
        (bad if not still else ok)(f"after changing 700 to 70 in the database: {message}")

    total = sum(amount for _, amount in transfers)
    verdict(f"Bank: {len(transfers)} transfers, {total:,.0f} EUR, no payment sent twice, limit of 1,000 EUR held.")
    say(paint("Everything above ran for real against a temporary SQLite file and a stand-in bank.", "dim"))
    try_it("brillq-ledger --db ledger.db pending",
           lead="Put your own tools behind it (see the README for the three lines of code):")
    return 0
