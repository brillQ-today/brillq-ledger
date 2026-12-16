import json
import sqlite3
import threading
from decimal import Decimal

import pytest

from brillq_ledger import (
    APPROVED,
    EXPIRED,
    FAILED,
    PENDING,
    REJECTED,
    SUCCEEDED,
    UNKNOWN,
    ActionRejected,
    ApprovalRequired,
    Budget,
    BudgetExceeded,
    InDoubt,
    InvalidState,
    Ledger,
    OutcomeUnknown,
    Policy,
    Rule,
)
from brillq_ledger.cli import main

DAY = 24 * 3600


class Clock:
    def __init__(self, start=1_700_000_000.0):
        self.now = start

    def __call__(self):
        return self.now


def payments_policy(**budget):
    return Policy(
        rules=[
            Rule("deny", action="pay", min_amount=10_000, name="never above 10000"),
            Rule("allow", action="pay", max_amount=100, name="small payments"),
            Rule("approve", action="pay", name="larger payments"),
            Rule("allow", action="search*"),
        ],
        budgets=[Budget(limit=Decimal(250), currency="EUR", action="pay", **budget)],
    )


def test_rules_decide_and_default_needs_a_person():
    ledger = Ledger(policy=payments_policy())
    assert ledger.propose("pay", {"to": "a"}, amount=50, currency="EUR").status == APPROVED
    assert ledger.propose("pay", {"to": "b"}, amount=500, currency="EUR").status == PENDING
    assert ledger.propose("pay", {"to": "c"}, amount=20_000, currency="EUR").status == REJECTED
    assert ledger.propose("search_web", {"q": "x"}).status == APPROVED
    unknown = ledger.propose("delete_repo", {"name": "prod"})
    assert unknown.status == PENDING and unknown.rule == "default"


def test_same_request_returns_the_same_record():
    ledger = Ledger(policy=payments_policy())
    first = ledger.propose("pay", {"to": "a", "amount": 50}, amount=50, currency="EUR")
    again = ledger.propose("pay", {"amount": 50, "to": "a"}, amount=50, currency="EUR")
    assert first.id == again.id
    keyed = ledger.propose("pay", {"to": "z"}, amount=1, currency="EUR", key="invoice-17")
    assert ledger.propose("pay", {"to": "other"}, amount=1, currency="EUR", key="invoice-17").id == keyed.id
    assert ledger.get("invoice-17").id == keyed.id


def test_spending_limit_per_day_resets_next_day():
    clock = Clock()
    ledger = Ledger(policy=payments_policy(), clock=clock)
    assert ledger.propose("pay", {"n": 1}, amount=100, currency="EUR").status == APPROVED
    assert ledger.propose("pay", {"n": 2}, amount=100, currency="EUR").status == APPROVED
    over = ledger.propose("pay", {"n": 3}, amount=100, currency="EUR")
    assert over.status == REJECTED and "budget" in over.reason
    assert ledger.propose("pay", {"n": 4}, amount=10, currency="USD").status == APPROVED
    clock.now += DAY
    assert ledger.propose("pay", {"n": 5}, amount=100, currency="EUR").status == APPROVED
    assert ledger.budgets()[0]["spent"] == "100"


def test_budget_can_send_to_a_person_and_count_limits():
    policy = Policy(rules=[Rule("allow", action="send_email")],
                    budgets=[Budget(max_count=2, action="send_email", on_exceed="approve")])
    ledger = Ledger(policy=policy)
    assert [ledger.propose("send_email", {"to": i}).status for i in range(3)] == [APPROVED, APPROVED, PENDING]


def test_approval_rechecks_budget_and_allows_override():
    ledger = Ledger(policy=payments_policy())
    big = ledger.propose("pay", {"to": "x"}, amount=200, currency="EUR")
    ledger.propose("pay", {"to": "y"}, amount=90, currency="EUR")
    with pytest.raises(BudgetExceeded):
        ledger.approve(big.id, by="anna")
    approved = ledger.approve(big.id, by="anna", note="urgent supplier", override_budget=True)
    assert approved.status == APPROVED and approved.decided_by == "anna"
    with pytest.raises(InvalidState):
        ledger.approve(big.id, by="anna")


def test_reject_and_expire():
    clock = Clock()
    ledger = Ledger(policy=payments_policy(), clock=clock)
    one = ledger.propose("pay", {"to": 1}, amount=500, currency="EUR")
    two = ledger.propose("pay", {"to": 2}, amount=600, currency="EUR")
    assert ledger.reject(one.id, by="anna", reason="unknown supplier").status == REJECTED
    clock.now += 2 * DAY
    assert [a.id for a in ledger.expire()] == [two.id]
    assert ledger.get(two.id).status == EXPIRED
    with pytest.raises(ActionRejected):
        ledger.execute(two.id, lambda a: "x")


def test_execute_runs_exactly_once_and_returns_stored_result():
    ledger = Ledger(policy=payments_policy())
    calls = []
    action = ledger.propose("pay", {"to": "a"}, amount=10, currency="EUR")

    def pay(act):
        calls.append(act.args["to"])
        return {"payment_id": "p-1"}

    assert ledger.execute(action.id, pay) == {"payment_id": "p-1"}
    assert ledger.execute(action.id, pay) == {"payment_id": "p-1"}
    assert calls == ["a"]
    assert ledger.get(action.id).budget_state == "spent"


def test_failure_releases_budget_and_can_be_retried():
    ledger = Ledger(policy=payments_policy())
    action = ledger.propose("pay", {"to": "a"}, amount=100, currency="EUR")

    def broken(act):
        raise ConnectionError("bank down")

    with pytest.raises(ConnectionError):
        ledger.execute(action.id, broken)
    failed = ledger.get(action.id)
    assert failed.status == FAILED and failed.budget_state == "released"
    with pytest.raises(InvalidState):
        ledger.execute(action.id, lambda a: "ok")
    assert ledger.execute(action.id, lambda a: "ok", retry_failed=True) == "ok"
    assert ledger.get(action.id).attempts == 2


def test_crash_during_execution_needs_a_person_unless_idempotent():
    clock = Clock()
    ledger = Ledger(policy=payments_policy(), clock=clock, lease=60)
    action = ledger.propose("pay", {"to": "a"}, amount=10, currency="EUR")

    def crash(act):
        raise KeyboardInterrupt  # the process dies while the payment is in flight

    with pytest.raises(KeyboardInterrupt):
        ledger.execute(action.id, crash)
    with pytest.raises(InDoubt):
        ledger.execute(action.id, lambda a: "again")
    clock.now += 120
    assert [a.id for a in ledger.recover()] == [action.id]
    with pytest.raises(InDoubt):
        ledger.execute(action.id, lambda a: "again")
    resolved = ledger.resolve(action.id, "succeeded", by="anna", result={"checked": "bank statement"})
    assert resolved.status == SUCCEEDED and resolved.budget_state == "spent"

    safe = ledger.propose("pay", {"to": "b"}, amount=10, currency="EUR", idempotent=True)
    with pytest.raises(KeyboardInterrupt):
        ledger.execute(safe.id, crash)
    clock.now += 120
    ledger.recover()
    assert ledger.execute(safe.id, lambda a: f"sent with key {a.key[:6]}").startswith("sent with key")


def test_outcome_unknown_from_executor():
    ledger = Ledger(policy=payments_policy())
    action = ledger.propose("pay", {"to": "a"}, amount=10, currency="EUR")

    def timeout(act):
        raise OutcomeUnknown("timeout after the request was sent")

    with pytest.raises(InDoubt):
        ledger.execute(action.id, timeout)
    assert ledger.get(action.id).status == UNKNOWN


def test_guard_decorator_and_drain():
    ledger = Ledger(policy=payments_policy())
    sent = []

    @ledger.guard(agent="buyer", amount="amount", currency="EUR")
    def pay(to: str, amount: float) -> str:
        sent.append((to, amount))
        return f"paid {amount} to {to}"

    assert pay("acme", 40) == "paid 40 to acme"
    assert pay(to="acme", amount=40) == "paid 40 to acme"
    with pytest.raises(ApprovalRequired) as waiting:
        pay("globex", 700)
    assert "waits for approval" in str(waiting.value) and "700" in str(waiting.value)
    ledger.approve(waiting.value.action.id, by="anna", override_budget=True)
    done = ledger.drain({"pay": lambda act: pay.__wrapped__(**act.args)})
    assert [result for _, result in done] == ["paid 700 to globex"]
    assert sent == [("acme", 40), ("globex", 700)]


def test_two_processes_share_one_file(tmp_path):
    path = tmp_path / "ledger.db"
    policy = Policy(rules=[Rule("allow", action="*")])
    a, b = Ledger(path, policy), Ledger(path)
    ids = []
    barrier = threading.Barrier(2)

    def propose(ledger):
        barrier.wait()
        ids.append(ledger.propose("charge", {"order": 1}).id)

    threads = [threading.Thread(target=propose, args=(x,)) for x in (a, b)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(set(ids)) == 1
    runs = []
    gate = threading.Event()

    def slow(act):
        runs.append(1)
        gate.wait(2)
        return "charged"

    outcomes = []

    def execute(ledger):
        try:
            outcomes.append(ledger.execute(ids[0], slow))
        except InDoubt as error:
            outcomes.append(type(error).__name__)

    first = threading.Thread(target=execute, args=(a,))
    first.start()
    while not runs:
        pass
    execute(b)
    gate.set()
    first.join()
    assert runs == [1] and sorted(outcomes) == ["InDoubt", "charged"]
    assert b.policy.rules[0].action == "*"


def test_history_is_tamper_evident(tmp_path):
    path = tmp_path / "ledger.db"
    ledger = Ledger(path, payments_policy())
    action = ledger.propose("pay", {"to": "a"}, amount=10, currency="EUR")
    ledger.execute(action.id, lambda a: "ok")
    assert ledger.verify()[0]
    original = ledger.events()[0]["actor"]
    raw = sqlite3.connect(path)
    raw.execute("UPDATE events SET actor = 'mallory' WHERE seq = 1")
    raw.commit()
    ok, message = ledger.verify()
    assert not ok and "changed" in message
    raw.execute("UPDATE events SET actor = ? WHERE seq = 1", (original,))
    raw.commit()
    assert ledger.verify()[0]
    raw.execute("UPDATE actions SET status = 'rejected'")
    raw.commit()
    ok, message = ledger.verify()
    assert not ok and "without a matching event" in message
    raw.execute("DELETE FROM events WHERE seq = 2")
    raw.commit()
    assert "missing" in ledger.verify()[1]


def test_cli(tmp_path, capsys):
    db = str(tmp_path / "ledger.db")
    policy_file = tmp_path / "policy.json"
    policy_file.write_text(json.dumps({
        "rules": [{"decision": "allow", "action": "pay", "max_amount": "100"}],
        "budgets": [{"limit": "500", "currency": "EUR", "action": "pay", "period": "month"}],
    }), encoding="utf-8")
    assert main(["--db", db, "set-policy", str(policy_file)]) == 0
    ledger = Ledger(db)
    small = ledger.propose("pay", {"to": "a"}, amount=80, currency="EUR")
    big = ledger.propose("pay", {"to": "b"}, amount=300, currency="EUR")
    ledger.close()
    capsys.readouterr()
    assert main(["--db", db, "pending"]) == 0
    assert big.id in capsys.readouterr().out
    assert main(["--db", db, "approve", big.id, "--by", "anna"]) == 0
    assert main(["--db", db, "budgets"]) == 0
    assert "380 of 500 EUR" in capsys.readouterr().out
    assert main(["--db", db, "show", small.id]) == 0
    assert main(["--db", db, "verify"]) == 0
    assert "chain intact" in capsys.readouterr().out
    assert main(["--db", db, "approve", big.id, "--by", "anna"]) == 1
    assert main(["--db", db, "export"]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert json.loads(lines[-1])["event"] == "approved"
