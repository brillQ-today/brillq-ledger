"""Cases at the edge: a busy database, a transaction that ended by itself, budgets for one agent or category,
and pictures of long or bare histories."""

import sqlite3
import threading

import pytest
from test_report import check

from brillq_ledger import ActionRejected, Budget, Ledger, LedgerError, Policy, Rule, visual


class Busy:
    """A database connection that is busy for the first calls."""

    def __init__(self, times, message="database is locked"):
        self.times, self.message, self.asked = times, message, 0

    def execute(self, statement):
        self.asked += 1
        if self.asked <= self.times:
            raise sqlite3.OperationalError(self.message)


def opening(connection):
    ledger = Ledger.__new__(Ledger)
    ledger._conn = connection
    ledger._enable_wal()
    return connection.asked


def test_opening_waits_while_another_process_holds_the_database(monkeypatch):
    assert opening(Busy(3)) == 4
    with pytest.raises(sqlite3.OperationalError, match="disk"):
        opening(Busy(1, "disk I/O error"))
    from brillq_ledger import ledger as module

    moments = iter([0.0, 10.0, 29.0, 31.0])
    monkeypatch.setattr(module.time, "monotonic", lambda: next(moments))
    monkeypatch.setattr(module.time, "sleep", lambda seconds: None)
    with pytest.raises(sqlite3.OperationalError, match="locked"):  # after half a minute it gives up
        opening(Busy(10**6))


def test_a_file_that_another_program_holds_is_not_called_damaged(tmp_path):
    path = tmp_path / "ledger.db"
    with Ledger(path) as ledger:
        ledger.propose("note", {})
    other = sqlite3.connect(path)
    other.execute("PRAGMA journal_mode=DELETE")  # as a copying program or a repair tool would leave it
    ledger = Ledger.__new__(Ledger)
    ledger._lock, ledger._conn = threading.RLock(), sqlite3.connect(path, timeout=0, isolation_level=None)
    ledger._conn.row_factory = sqlite3.Row
    assert ledger.verify()[0]
    other.execute("BEGIN EXCLUSIVE")
    with pytest.raises(sqlite3.OperationalError, match="locked"):  # busy, not damaged
        ledger.verify()
    other.close()
    ledger.close()


def test_an_error_keeps_its_name_when_the_transaction_is_already_over(tmp_path):
    with Ledger(tmp_path / "ledger.db") as ledger:
        with pytest.raises(LookupError, match="the real reason"), ledger._tx() as db:
            db.execute("ROLLBACK")  # what SQLite does by itself when the disk is full
            raise LookupError("the real reason")
        assert ledger.propose("note", {}).status == "pending" and ledger.verify()[0]  # and it still works


def test_budgets_for_one_agent_or_one_category(tmp_path):
    policy = Policy(rules=[Rule("allow")], budgets=[
        Budget(limit=100, period="total", agent="intern-*", name="interns"),
        Budget(limit=50, period="total", category="travel", name="travel")])
    with Ledger(tmp_path / "ledger.db", policy) as ledger:
        def pay(number, amount, **about):
            return ledger.run("pay", {"invoice": number}, lambda invoice: "paid", amount=amount, **about)

        assert pay(1, 500, agent="manager", category="office") == "paid"  # no budget speaks of this one
        assert pay(2, 90, agent="intern-7", category="office") == "paid"
        with pytest.raises(ActionRejected, match="interns"):
            pay(3, 20, agent="intern-8", category="office")
        assert pay(4, 40, agent="manager", category="travel") == "paid"
        with pytest.raises(ActionRejected, match="travel"):
            pay(5, 20, agent="manager", category="travel")
        spent = {row["budget"]: str(row["spent"]) for row in ledger.budgets()}
    assert spent == {"interns": "90", "travel": "40"}


def both(path):
    with Ledger(path) as ledger:
        stage, html = visual.draw(ledger), visual.report(ledger)
    check(stage, html)
    return stage.svg("light"), html


def test_a_change_far_back_in_a_long_history_is_still_shown(tmp_path):
    path = tmp_path / "ledger.db"
    with Ledger(path, Policy(rules=[Rule("allow")])) as ledger:
        for number in range(40):
            ledger.run("notify", {"ticket": f"T-{number:03}"}, lambda ticket: "sent")
    picture, html = both(path)
    assert "T-039" in picture and "T-003" not in picture and "Budgets" not in html
    raw = sqlite3.connect(path)
    raw.execute("UPDATE events SET data = replace(data, 'T-003', 'T-999') WHERE data LIKE '%T-003%'")
    raw.commit()
    raw.close()
    picture, _ = both(path)
    assert "The history was altered" in picture and "T-003" in picture and "T-039" not in picture


def test_a_ledger_without_a_policy_asks_a_person(tmp_path):
    with Ledger(tmp_path / "ledger.db") as ledger, pytest.raises(LedgerError):
        ledger.run("pay", {"to": "acme"}, lambda to: "paid", amount=5)
