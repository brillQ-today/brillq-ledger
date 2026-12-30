"""The picture and the report of this library, drawn from ordinary, empty, large and hostile data."""

import contextlib
import sqlite3

import pytest
from test_report import EVIL, check

from brillq_ledger import Budget, Ledger, LedgerError, Policy, Rule, visual
from brillq_ledger.cli import main

POLICY = Policy(rules=[Rule("allow", max_amount=100), Rule("approve")],
                budgets=[Budget(limit=1000, period="total"), Budget(limit=300, period="week", on_exceed="approve")])


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "ledger.db")


def fill(path, count, name="pay"):
    with Ledger(path, POLICY) as ledger:
        for number in range(count):
            with contextlib.suppress(LedgerError):
                ledger.run(name, {"invoice": number}, lambda invoice: "ok", amount=10 * number, agent="buyer")


def both(path):
    with Ledger(path) as ledger:
        stage, html = visual.draw(ledger), visual.report(ledger)
    check(stage, html)
    return stage.svg("light"), html


def test_actions_budgets_and_the_chain(path):
    fill(path, 13)
    picture, html = both(path)
    assert "the history is intact" in picture and "this week" in picture and "in total" in picture
    assert "waits for you" in picture and html.count("<tr>") > 13


def test_a_changed_event_is_circled(path):
    fill(path, 4)
    with sqlite3.connect(path) as raw:
        raw.execute("""UPDATE events SET data = replace(data, '"20"', '"2"') WHERE data LIKE '%"20"%'""")
    raw.close()
    picture, _ = both(path)
    assert "The history was altered" in picture


def test_an_empty_ledger_and_hostile_names(path, tmp_path):
    Ledger(path, POLICY).close()
    both(path)
    fill(str(tmp_path / "b.db"), 3, EVIL.replace("\ud800", ""))
    both(str(tmp_path / "b.db"))


def test_the_report_command(path, tmp_path, capsys):
    fill(path, 3)
    assert main(["--db", path, "report", str(tmp_path / "r.html")]) == 0
    assert "r.html" in capsys.readouterr().err
    assert "the history is intact" in (tmp_path / "r.html").read_text(encoding="utf-8")
