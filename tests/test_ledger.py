import contextlib
import io
import json
import multiprocessing
import os
import re
import sqlite3
import sys
import threading
import time
import types
from decimal import Decimal, localcontext

import pytest
from test_key_conflicts import killed

from brillq_ledger import (
    APPROVED,
    EXECUTING,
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
    KeyConflict,
    Ledger,
    LedgerError,
    NoEffect,
    OutcomeUnknown,
    Policy,
    Request,
    Rule,
)
from brillq_ledger import ledger as ledger_module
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


@pytest.mark.parametrize(("rules", "facts", "status", "reason"), [
    # above 100 a person decides, the rest runs: without the amount nobody knows
    ([Rule("approve", "pay", min_amount=100), Rule("allow", "pay")], {}, PENDING, "rule 'approve pay' looks at the amount, and the request names none"),
    ([Rule("deny", "pay", min_amount=100), Rule("allow", "pay")], {"currency": "EUR"}, PENDING, "rule 'deny pay' looks at the amount, and the request names none"),
    ([Rule("approve", "pay", min_amount=100, currency="EUR"), Rule("allow", "pay")], {"amount": 5000}, PENDING,
     "rule 'approve pay' looks at the currency, and the request names none"),
    ([Rule("approve", "pa*", min_amount=100, currency="EUR"), Rule("allow")], {}, PENDING, "rule 'approve pa*' looks at the amount and the currency, and the request names none"),
    # what the request names speaks against the strict rule
    ([Rule("approve", "pay", min_amount=100, currency="EUR"), Rule("allow", "pay")], {"amount": 50}, APPROVED, "rule 'allow pay'"),
    ([Rule("approve", "pay", min_amount=100, currency="EUR"), Rule("allow", "pay")], {"currency": "USD"}, APPROVED, "rule 'allow pay'"),
    ([Rule("approve", "pay", "intern", min_amount=100), Rule("allow", "pay")], {}, APPROVED, "rule 'allow pay'"),
    # a rule for every action: what costs nothing names no amount
    ([Rule("approve", min_amount=100), Rule("allow")], {}, APPROVED, "rule 'allow *'"),
    # an earlier rule that fits decides, and a stricter decision stays
    ([Rule("allow", "pay"), Rule("approve", "pay", min_amount=100)], {}, APPROVED, "rule 'allow pay'"),
    ([Rule("allow", "pay", max_amount=50)], {}, PENDING, "rule 'default'; rule 'allow pay' looks at the amount, and the request names none"),
    ([Rule("allow", "pay", max_amount=50), Rule("deny", "pay")], {}, REJECTED, "rule 'deny pay'; rule 'allow pay' looks at the amount, and the request names none"),
])
def test_a_forgotten_amount_or_currency_does_not_lift_a_rule(rules, facts, status, reason):
    action = Ledger(policy=Policy(rules)).propose("pay", {"to": "acme"}, **facts)
    assert (action.status, action.reason) == (status, reason)


def test_a_policy_can_be_asked_without_a_ledger():
    policy = Policy([Rule("approve", "pay", min_amount=100), Rule("allow", "pay", name="small payments")])
    assert policy.decide(Request("buyer", "pay", {}, Decimal(5), "EUR", None)) == ("allow", "small payments")
    assert policy.decide(Request("buyer", "pay", {}, None, "EUR", None)) == ("approve", "approve pay")
    assert policy.decide(Request("buyer", "search", {}, None, None, None)) == ("approve", "default")


def test_a_forgotten_amount_does_not_lift_a_budget():
    policy = Policy([Rule("allow")], [Budget(limit=100, currency="EUR", action="pay")])
    action = Ledger(policy=policy).propose("pay", {"to": "acme"})
    assert (action.status, action.reason) == (PENDING, "budget '100 EUR per day for pay' adds up the amount, and the request names none")
    assert Ledger(policy=policy).propose("search").status == APPROVED
    assert Ledger(policy=Policy([Rule("allow")], [Budget(limit=100, currency="EUR")])).propose("search").status == APPROVED


@pytest.mark.parametrize(("policy", "why"), [
    (Policy([Rule("allow")], [Budget(100, currency="EUR")]), "budget '100 EUR per day for *' adds up the amount, and the request names none"),
    (Policy([Rule("deny", min_amount=100), Rule("allow")]), "rule 'deny *' looks at the amount, and the request names none"),
])
def test_a_tool_that_costs_something_does_not_pass_a_limit_for_every_action_by_naming_no_amount(policy, why):
    ledger, paid = Ledger(policy=policy), []

    @ledger.guard(amount="amount", currency="EUR")
    def pay(to, amount=None):
        paid.append(to)
        return "paid"

    @ledger.guard()
    def search(what):
        return "found"

    assert pay("acme", 90) == "paid" and search("acme") == "found"  # a search costs nothing, and nobody has forgotten an amount
    with pytest.raises(ApprovalRequired) as waiting:
        pay("globex")
    assert waiting.value.action.reason == why and paid == ["acme"]
    ledger.approve(waiting.value.action.id, by="anna")
    assert pay("globex") == "paid" and paid == ["acme", "globex"]


def test_an_amount_without_a_currency_does_not_pass_a_rule_for_every_action():
    ledger = Ledger(policy=Policy([Rule("deny", min_amount=1000, currency="EUR"), Rule("allow")]))
    for amount, currency, status in ((5000, "EUR", REJECTED), (5000, None, PENDING), (5000, "USD", APPROVED), (5, None, APPROVED), (None, None, APPROVED)):
        assert ledger.propose("pay", {"to": "acme"}, amount=amount, currency=currency).status == status
    assert "rule 'deny *' looks at the currency, and the request names none" in [action.reason for action in ledger.history()]


def test_guard_asks_for_the_amount_that_the_policy_looks_at():
    """A rule that could never fit is a mistake in the program, and it is told when the tool is wrapped."""
    def refund(order, amount): ...

    small = Policy([Rule("allow", "refund", max_amount=50), Rule("approve", "refund")])
    with pytest.raises(ValueError, match=r"rule 'allow refund' looks at the amount, and guard\(\) does not say where refund has it: guard\(amount="):
        Ledger(policy=small).guard(key="order")(refund)
    Ledger(policy=small).guard(key="order", amount="amount")(refund)
    Ledger(policy=small).guard("search")(refund)
    Ledger(policy=Policy([Rule("allow", max_amount=50), Rule("deny", "refund", "intern", min_amount=1)])).guard()(refund)
    euros = Policy([Rule("allow", "refund", max_amount=50, currency="EUR")])
    with pytest.raises(ValueError, match="rule 'allow refund' looks at the currency"):
        Ledger(policy=euros).guard(amount="amount")(refund)
    Ledger(policy=euros).guard(amount="amount", currency="EUR")(refund)
    with pytest.raises(ValueError, match="budget '90 EUR per day for refund' adds up the amount"):
        Ledger(policy=Policy(budgets=[Budget(limit=90, currency="EUR", action="refund")])).guard()(refund)
    Ledger(policy=Policy(budgets=[Budget(max_count=9, action="refund")])).guard()(refund)


def test_same_request_returns_the_same_record():
    ledger = Ledger(policy=payments_policy())
    first = ledger.propose("pay", {"to": "a", "amount": 50}, amount=50, currency="EUR")
    again = ledger.propose("pay", {"amount": 50, "to": "a"}, amount=50, currency="EUR")
    assert first.id == again.id
    keyed = ledger.propose("pay", {"to": "z"}, amount=1, currency="EUR", key="invoice-17")
    assert ledger.propose("pay", {"to": "other"}, amount=1, currency="EUR", key="invoice-17").id == keyed.id
    assert ledger.get("invoice-17").id == keyed.id


def test_what_was_spent_today_leaves_room_tomorrow_and_what_is_open_does_not():
    clock = Clock()
    ledger = Ledger(policy=payments_policy(), clock=clock)
    first = ledger.propose("pay", {"n": 1}, amount=100, currency="EUR")
    assert ledger.propose("pay", {"n": 2}, amount=100, currency="EUR").status == APPROVED
    over = ledger.propose("pay", {"n": 3}, amount=100, currency="EUR")
    assert over.status == REJECTED and "budget" in over.reason
    assert ledger.propose("pay", {"n": 4}, amount=10, currency="USD").status == APPROVED
    ledger.execute(first.id, lambda act: "paid")
    assert [ledger.budgets()[0][name] for name in ("spent", "reserved", "left")] == ["100", "100", "50"]
    clock.now += DAY
    assert [ledger.budgets()[0][name] for name in ("spent", "reserved", "left")] == ["0", "100", "150"]
    assert ledger.propose("pay", {"n": 5}, amount=100, currency="EUR").status == APPROVED
    assert ledger.propose("pay", {"n": 6}, amount=100, currency="EUR").status == REJECTED  # the one of yesterday may run today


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
        raise NoEffect("the bank is closed")

    with pytest.raises(NoEffect):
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
    with killed(ledger):
        ledger.execute(action.id, lambda a: "never")
    with pytest.raises(InDoubt, match="is being executed right now"):
        ledger.execute(action.id, lambda a: "again")
    assert [(a.id, a.status, a.lease_until) for a in ledger.recover()] == [(action.id, EXECUTING, clock.now + 60)]  # it may still report
    clock.now += 60
    assert [(a.id, a.status) for a in ledger.recover()] == [(action.id, UNKNOWN)] == [(a.id, a.status) for a in ledger.recover()]
    with pytest.raises(InDoubt, match="may or may not have taken effect"):
        ledger.execute(action.id, lambda a: "again")
    resolved = ledger.resolve(action.id, "succeeded", by="anna", result={"checked": "bank statement"})
    assert resolved.status == SUCCEEDED and resolved.budget_state == "spent"

    safe = ledger.propose("pay", {"to": "b"}, amount=10, currency="EUR", idempotent=True)
    with killed(ledger):
        ledger.execute(safe.id, lambda a: "never")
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


@pytest.mark.sqlite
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
    assert capsys.readouterr().out.splitlines()[-1] == "500 EUR per month for pay: 0 spent, 380 reserved, 120 left of 500 EUR this month (UTC)"
    assert main(["--db", db, "show", small.id]) == 0
    assert main(["--db", db, "verify"]) == 0
    assert "chain intact" in capsys.readouterr().out
    assert main(["--db", db, "approve", big.id, "--by", "anna"]) == 2
    assert main(["--db", db, "export"]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert json.loads(lines[-1])["event"] == "approved"


def open_policy(**budget):
    budgets = [Budget(**{"limit": 1000, "currency": "EUR", **budget})]
    return Policy(rules=[Rule("allow")], budgets=budgets)


def test_missed_deadline_is_recorded_when_someone_tries_to_approve():
    clock = Clock()
    ledger = Ledger(clock=clock)
    action = ledger.propose("send", {"to": "a"})
    other = ledger.propose("send", {"to": "b"})
    third = ledger.propose("send", {"to": "c"})
    clock.now += 2 * DAY
    with pytest.raises(InvalidState, match="expired"):
        ledger.approve(action.id, by="anna")
    assert ledger.get(action.id).status == EXPIRED
    assert ledger.events(action.id)[-1]["event"] == "expired"
    assert ledger.propose("send", {"to": "b"}).status == EXPIRED and ledger.get(other.id).status == EXPIRED
    with pytest.raises(ActionRejected):
        ledger.execute(third.id, lambda act: "x")
    assert ledger.pending() == [] and ledger.verify()[0]


def test_pending_lists_every_action_in_order_and_drops_overdue_ones():
    clock = Clock()
    ledger = Ledger(clock=clock)
    ids = [ledger.propose("send", {"n": n}).id for n in range(1005)]
    assert [a.id for a in ledger.pending()] == ids
    clock.now += 2 * DAY
    assert ledger.pending() == []


def test_zero_ttl_means_no_time_to_approve_and_none_means_no_deadline():
    clock = Clock()
    ledger = Ledger(policy=Policy(approval_ttl=0), clock=clock)
    assert ledger.propose("send").expires_at == clock.now
    assert Ledger(policy=Policy(approval_ttl=None), clock=clock).propose("send").expires_at is None


def test_run_after_the_lease_leaves_the_action_unknown():
    clock = Clock()
    ledger = Ledger(policy=open_policy(), clock=clock)
    action = ledger.propose("pay", amount=5, currency="EUR")
    with killed(ledger):
        ledger.execute(action.id, lambda act: "never")
    clock.now += 1000
    with pytest.raises(InDoubt, match=r"may or may not have taken effect \(execution was interrupted\)"):
        ledger.execute(action.id, lambda act: "again")
    assert ledger.get(action.id).status == UNKNOWN
    assert ledger.events(action.id)[-1]["event"] == "interrupted"
    assert ledger.resolve(action.id, FAILED, by="anna").budget_state == "released"
    with pytest.raises(InvalidState):
        ledger.resolve(action.id, FAILED, by="anna")
    with pytest.raises(ValueError):
        ledger.resolve(action.id, "maybe", by="anna")


@pytest.mark.parametrize(("error", "event"), [(ConnectionError("no answer"), "late_outcome_unknown"), (NoEffect("closed"), "late_failed")])
def test_late_failure_does_not_undo_a_success(error, event):
    clock = Clock()
    ledger = Ledger(policy=open_policy(), clock=clock)
    action = ledger.propose("pay", amount=5, currency="EUR", idempotent=True)

    def slow(act):
        clock.now += 1000
        assert ledger.execute(action.id, lambda second: "paid") == "paid"
        raise error

    assert ledger.execute(action.id, slow) == "paid"  # the recorded result: the caller hears that it has been done
    after = ledger.get(action.id)
    assert (after.status, after.result, after.budget_state) == (SUCCEEDED, "paid", "spent")
    assert ledger.events(action.id)[-1]["event"] == event
    assert ledger.verify()[0]


def test_late_success_counts_even_after_a_person_recorded_a_failure():
    clock = Clock()
    ledger = Ledger(policy=open_policy(), clock=clock)
    action = ledger.propose("pay", amount=5, currency="EUR")

    def slow(act):
        clock.now += 1000
        ledger.recover()
        ledger.resolve(action.id, FAILED, by="anna")
        return "paid"

    assert ledger.execute(action.id, slow) == "paid"
    after = ledger.get(action.id)
    assert (after.status, after.budget_state) == (SUCCEEDED, "spent")


def test_failed_repeat_of_an_unknown_run_stays_unknown():
    ledger = Ledger(policy=open_policy())
    action = ledger.propose("pay", amount=5, currency="EUR", idempotent=True)

    def timeout(act):
        raise OutcomeUnknown("no answer")

    def refused(act):
        raise ConnectionRefusedError("closed")

    with pytest.raises(InDoubt):
        ledger.execute(action.id, timeout)
    with pytest.raises(InDoubt, match="an earlier run may have taken effect"):
        ledger.execute(action.id, refused, no_effect=ConnectionRefusedError)
    after = ledger.get(action.id)
    assert (after.status, after.budget_state) == (UNKNOWN, "reserved")
    assert ledger.execute(action.id, lambda act: "paid") == "paid"


@pytest.mark.parametrize("amount", [-1, "-0.01", float("nan"), float("inf"), "ten", True])
def test_amounts_that_would_defeat_a_limit_are_refused(amount):
    ledger = Ledger(policy=open_policy())
    with pytest.raises(ValueError, match="amount must be"):
        ledger.propose("pay", amount=amount, currency="EUR")
    assert ledger.history() == []


def test_limit_holds_for_other_spellings_of_the_currency_and_for_none():
    ledger = Ledger(policy=open_policy())
    assert ledger.propose("pay", {"n": 1}, amount=1001, currency="eur").status == REJECTED
    assert ledger.propose("pay", {"n": 2}, amount=1001).status == REJECTED
    assert ledger.propose("pay", {"n": 3}, amount=600).status == APPROVED
    assert ledger.propose("pay", {"n": 4}, amount=600, currency="EUR").status == REJECTED
    assert ledger.propose("pay", {"n": 5}, amount=600, currency="USD").status == APPROVED
    assert ledger.budgets()[0]["reserved"] == "600"
    counted = Ledger(policy=Policy(rules=[Rule("allow")], budgets=[Budget(max_count=1, currency="EUR")]))
    assert [counted.propose("pay", {"n": n}, amount=1, currency=c).status
            for n, c in enumerate(["USD", "EUR", "EUR"])] == [APPROVED, APPROVED, REJECTED]


def test_limit_does_not_depend_on_the_decimal_precision_of_the_program():
    ledger = Ledger(policy=open_policy())
    with localcontext() as context:
        context.prec = 4
        assert ledger.propose("pay", {"n": 1}, amount="999.90", currency="EUR").status == APPROVED
        assert ledger.propose("pay", {"n": 2}, amount="0.11", currency="EUR").status == REJECTED
        assert ledger.propose("pay", {"n": 3}, amount="0.10", currency="EUR").status == APPROVED
    assert ledger.budgets()[0]["reserved"] == "1000.00" and ledger.budgets()[0]["left"] == "0.00"


def test_equal_numbers_are_one_request_and_another_amount_is_another():
    ledger = Ledger(policy=open_policy())
    first = ledger.propose("pay", {"to": "a", "sum": [40]}, amount=40, currency="EUR")
    for same in (40.0, Decimal("40.00")):
        assert ledger.propose("pay", {"to": "a", "sum": [same]}, amount=same, currency="EUR").id == first.id
    other = ledger.propose("pay", {"to": "a", "sum": [40]}, amount=400, currency="EUR")
    assert other.id != first.id and other.amount == 400
    with localcontext() as context:
        context.prec = 4
        assert Ledger.make_key("a", "pay", {"n": 123456.01}) != Ledger.make_key("a", "pay", {"n": 123456.02})
    assert Ledger.make_key("a", "x", {"s": {"b", "a", "c"}}) == Ledger.make_key("a", "x", {"s": ["a", "b", "c"]})
    assert Ledger.make_key("a", "x", {"n": float("inf")}) != Ledger.make_key("a", "x", {"n": 1})


def test_argument_without_a_stable_text_is_refused():
    ledger = Ledger(policy=open_policy())

    class Bank:
        @ledger.guard()
        def pay(self, to):
            raise AssertionError("must not run")

    with pytest.raises(TypeError, match="cannot be recorded"):
        Bank().pay("a")


def test_guard_passes_the_arguments_as_they_were_given():
    ledger = Ledger(policy=open_policy())

    @ledger.guard(amount="amount", currency="currency")
    def pay(*to, **details):
        return [list(to), sorted(details), type(details["amount"]).__name__]

    assert pay("a", "b", amount=Decimal("1.50"), currency="EUR") == [["a", "b"], ["amount", "currency"], "Decimal"]
    assert (ledger.history()[0].amount, ledger.history()[0].currency) == (Decimal("1.50"), "EUR")

    @ledger.guard("pay_all", amount=lambda values: sum(values["parts"]), currency=lambda values: "EUR")
    def pay_all(parts):
        return "paid"

    assert pay_all([1, 2]) == "paid" and ledger.get(ledger.history()[0].id).amount == 3


def test_the_key_of_a_guarded_tool_says_which_calls_are_the_same_request():
    ledger = Ledger(policy=open_policy())
    paid = []

    @ledger.guard(agent="buyer", amount="amount", currency="EUR", key="invoice")
    def pay(invoice, amount, date="2026-12-30"):
        paid.append((invoice, amount, date))
        return f"paid {amount}"

    assert pay("INV-1", 40) == "paid 40"
    assert pay("INV-1", 40, date="2026-12-31") == "paid 40"
    assert pay("INV-1", 45) == "paid 40"  # the recorded result, not a second payment
    assert pay("INV-2", 40) == "paid 40"
    assert paid == [("INV-1", 40, "2026-12-30"), ("INV-2", 40, "2026-12-30")]

    # Another agent asks for the same invoice; another tool with the same key is another request.
    other = ledger.guard("pay", agent="accounts", key="invoice")(pay.__wrapped__)
    refund = ledger.guard("refund", agent="buyer", key="invoice")(lambda invoice: "refunded")
    assert other("INV-1", 40) == "paid 40" and len(paid) == 2
    assert refund("INV-1") == "refunded"


def test_a_request_that_came_to_nothing_may_be_made_again_in_other_words():
    clock = Clock()
    policy = Policy([Rule("deny", action="pay", min_amount=1000), Rule("allow", action="pay", max_amount=100), Rule("approve")],
                    approval_ttl=60)
    ledger = Ledger(policy=policy, clock=clock)
    tried = []

    @ledger.guard(agent="buyer", amount="amount", currency="EUR", key="invoice")
    def pay(invoice, account, amount):
        tried.append(account)
        if account != "acme":
            raise NoEffect(f"no account {account}")
        return "paid"

    for account in ("acne", "acmee"):
        with pytest.raises(NoEffect, match=f"no account {account}"):
            pay("INV-1", account, 40)
    for account in ("acne", "acmee", "acne"):  # the same call is not tried again
        with pytest.raises(InvalidState, match=f"no account {account}"):
            pay("INV-1", account, 40)
    assert [pay("INV-1", account, 40) for account in ("acme", "globex", "acne")] == ["paid"] * 3
    assert tried == ["acne", "acmee", "acme"]

    # Refused by the policy, by a person, and by nobody in time: each next request is decided anew.
    with pytest.raises(ActionRejected):
        pay("INV-2", "acme", 1500)
    with pytest.raises(ApprovalRequired) as waiting:
        pay("INV-2", "acme", 700)
    with pytest.raises(ApprovalRequired, match="for 700 EUR"):
        pay("INV-2", "acme", 50)  # a person is still looking at this invoice
    ledger.reject(waiting.value.action.id, by="anna", reason="too much")
    with pytest.raises(ApprovalRequired, match="for 600 EUR"):
        pay("INV-2", "acme", 600)
    clock.now += 61
    with pytest.raises(ApprovalRequired, match="for 500 EUR"):
        pay("INV-2", "acme", 500)
    with pytest.raises(ApprovalRequired, match="for 500 EUR"):
        pay("INV-2", "acme", 1500)
    assert [a.status for a in ledger.history(oldest_first=True)] == [FAILED, FAILED, SUCCEEDED, REJECTED, REJECTED, EXPIRED, PENDING]
    assert ledger.verify()[0]


def test_one_invoice_asked_for_by_many_at_once_is_paid_once(tmp_path):
    path = tmp_path / "ledger.db"
    paid, answers = [], []

    def tool(ledger):
        @ledger.guard(key="invoice")
        def pay(invoice, account):
            if account == "wrong":
                raise NoEffect("no such account")
            paid.append(account)
            time.sleep(0.05)
            return account
        return pay

    with Ledger(path, open_policy()) as first, pytest.raises(NoEffect):
        tool(first)("INV-1", "wrong")
    barrier = threading.Barrier(4)

    def ask(account):
        with Ledger(path) as ledger:
            barrier.wait()
            try:
                answers.append(tool(ledger)("INV-1", account))
            except (InDoubt, KeyConflict) as error:
                answers.append(str(error))

    threads = [threading.Thread(target=ask, args=(f"account {i}",)) for i in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(paid) == 1 and len(answers) == 4
    assert all(answer == paid[0] or "is being executed right now" in answer or "with other data" in answer for answer in answers)
    with Ledger(path) as ledger:
        assert [a.status for a in ledger.history(oldest_first=True)] == [FAILED, SUCCEEDED] and ledger.verify()[0]
        assert ledger.history()[0].args["account"] == paid[0]  # what is recorded is what was paid


def test_a_call_without_a_key_is_told_apart_by_every_argument():
    ledger = Ledger(policy=open_policy())
    paid = []

    @ledger.guard(key="invoice")
    def pay(to, amount, invoice=None):
        paid.append((to, amount))

    for invoice in (None, ""):
        pay("acme", 40, invoice)
        pay("acme", 40, invoice)
        pay("globex", 40, invoice)
    assert paid == [("acme", 40), ("globex", 40)] * 2

    sent = []
    send = ledger.guard("send", key=lambda values: (values["to"], values["amount"]))(lambda **values: sent.append(values["note"]))
    for to, amount, note in (("acme", 40, "a"), ("acme", 40.0, "b"), ("acme", 41, "c"), ("globex", 40, "d")):
        send(to=to, amount=amount, note=note)
    assert sent == ["a", "c", "d"]


def test_guard_refuses_what_it_cannot_control():
    ledger = Ledger(policy=open_policy())

    def pay(to, amount):
        return "paid"

    async def pay_async(to):
        return "paid"

    with pytest.raises(ValueError, match="no argument 'amuont'"):
        ledger.guard(amount="amuont")(pay)
    with pytest.raises(ValueError, match="no argument 'invoice' to take the key from"):
        ledger.guard(key="invoice")(pay)
    with pytest.raises(TypeError, match="plain functions"):
        ledger.guard()(pay_async)
    action = ledger.propose("pay", {"to": "a"})
    with pytest.raises(TypeError, match="plain functions"):
        ledger.execute(action.id, pay_async)
    assert ledger.get(action.id).attempts == 0

    def started(act):
        yield 1

    with pytest.raises(InDoubt, match="unfinished generator"):
        ledger.execute(action.id, lambda act: started(act))


class Awkward:
    def __repr__(self):
        raise RuntimeError("no text")


@pytest.mark.parametrize("result, stored", [
    ({(1, 2): "x"}, "{(1, 2): 'x'}"), ("\ud800", "?"), (Awkward(), "<Awkward>"), ({"d": Decimal("1.5")}, {"d": "1.5"}),
])
def test_any_result_is_recorded_as_success(result, stored):
    ledger = Ledger(policy=open_policy())
    action = ledger.propose("pay")
    assert ledger.execute(action.id, lambda act: result) == stored
    assert ledger.get(action.id).status == SUCCEEDED


def test_error_without_text_is_recorded():
    class Silent(Exception):
        def __str__(self):
            raise RuntimeError

    def fail(act):
        raise Silent

    ledger = Ledger(policy=open_policy())
    action = ledger.propose("pay")
    with pytest.raises(Silent):
        ledger.execute(action.id, fail, no_effect=Silent)
    assert (ledger.get(action.id).status, ledger.get(action.id).error) == (FAILED, "Silent: no message")


def test_run_and_drain_report_what_did_not_run():
    ledger = Ledger(policy=payments_policy())
    with pytest.raises(ActionRejected):
        ledger.run("pay", {}, lambda act: "x", amount=20_000, currency="EUR")
    with pytest.raises(LedgerError, match="no action"):
        ledger.get("missing")
    first = ledger.propose("pay", {"n": 1}, amount=100, currency="EUR")
    ledger.propose("search_web", {"q": 1})

    def fail(act):
        raise ConnectionRefusedError("down")

    [(action, error)] = ledger.drain({"pay": fail}, no_effect=ConnectionRefusedError)
    assert action.id == first.id and action.status == FAILED and isinstance(error, ConnectionRefusedError)
    ledger.propose("pay", {"n": 2}, amount=100, currency="EUR")
    ledger.propose("pay", {"n": 3}, amount=100, currency="EUR")
    with pytest.raises(BudgetExceeded):
        ledger.execute(first.id, lambda act: "x", retry_failed=True)
    assert ledger.get(first.id).status == FAILED
    waiting = ledger.propose("other")
    with pytest.raises(ApprovalRequired):
        ledger.execute(waiting.id, lambda act: "x")


@pytest.mark.sqlite
@pytest.mark.parametrize("sql", [
    "UPDATE actions SET amount = '1' WHERE rowid = 1",
    "UPDATE actions SET args = '{}' WHERE rowid = 3",
    "UPDATE actions SET result = '\"forged\"' WHERE rowid = 1",
    "UPDATE actions SET budget_state = 'none' WHERE rowid = 1",
    "UPDATE actions SET decided_by = 'mallory' WHERE rowid = 2",
    "DELETE FROM actions WHERE rowid = 1",
    "DELETE FROM events",
    "DELETE FROM events WHERE seq = (SELECT MAX(seq) FROM events); DELETE FROM actions WHERE rowid = 3",
    "UPDATE events SET data = '{broken' WHERE seq = 2",
    "UPDATE events SET data = data || ' ' WHERE seq = 2",
    "UPDATE events SET prev_hash = hash WHERE seq = 2",
    "UPDATE events SET seq = -1 WHERE seq = 2; UPDATE events SET seq = 2 WHERE seq = 3; UPDATE events SET seq = 3 WHERE seq = -1",
    "UPDATE events SET data = CAST(x'7bff7d' AS TEXT) WHERE seq = 2",
    "UPDATE actions SET result = CAST(x'22ff22' AS TEXT) WHERE rowid = 1",
    "UPDATE actions SET reason = CAST(reason AS BLOB) WHERE rowid = 1",
])
def test_every_direct_edit_is_found(tmp_path, sql):
    path = tmp_path / "ledger.db"
    with Ledger(path, open_policy()) as ledger:
        for n in range(2):
            ledger.run("pay", {"n": n}, lambda act: "ok", amount=5, currency="EUR")
        ledger.propose("pay", {"n": 3}, amount=5, currency="EUR")
        assert ledger.verify()[0]
        raw = sqlite3.connect(path)
        raw.executescript(sql)
        raw.close()
        assert not ledger.verify()[0]
        ledger.propose("pay", {"n": 4}, amount=5, currency="EUR")
        assert not ledger.verify()[0], "a later event must not hide the edit"
    assert main(["--db", str(path), "verify"]) == 3


@pytest.mark.sqlite
def test_a_text_and_its_bytes_are_not_the_same(tmp_path):
    path = tmp_path / "ledger.db"
    with Ledger(path, open_policy()) as ledger:
        ledger.propose("note", agent="b'x'")
        raw = sqlite3.connect(path)
        raw.executescript("UPDATE actions SET agent = x'78'")
        raw.close()
        assert not ledger.verify()[0]


@pytest.mark.sqlite
@pytest.mark.parametrize("sql", ["UPDATE sqlite_sequence SET seq = 1", "UPDATE sqlite_sequence SET seq = 'x'",
                                 "DELETE FROM sqlite_sequence"])
def test_a_changed_counter_is_found(tmp_path, sql):
    path = tmp_path / "ledger.db"
    with Ledger(path, open_policy()) as ledger:
        ledger.run("note", {"n": 1}, lambda act: "ok")
        raw = sqlite3.connect(path)
        raw.executescript(sql)
        raw.close()
        assert ledger.verify() == (False, "the counter of events was changed")


@pytest.mark.sqlite
def test_verify_answers_when_the_file_is_damaged(tmp_path, capsys):
    path = tmp_path / "ledger.db"
    with Ledger(path, open_policy()) as ledger:
        for n in range(200):
            ledger.propose("note", {"n": n, "text": "x" * 200})
        size = ledger._store._conn.execute("PRAGMA page_size").fetchone()[0]
        page = ledger._store._conn.execute("SELECT rootpage FROM sqlite_master WHERE name = 'events'").fetchone()[0]
    with path.open("r+b") as file:
        file.seek((page - 1) * size)
        file.write(b"\xff" * size)
    with Ledger(path) as ledger:
        ok, message = ledger.verify()
    assert not ok and message.startswith("the file is damaged: ")
    assert main(["--db", str(path), "verify"]) == 3
    assert "TAMPERED: the file is damaged" in capsys.readouterr().out


@pytest.mark.sqlite
def test_a_damaged_policy_is_named(tmp_path, capsys):
    path = tmp_path / "ledger.db"
    Ledger(path, open_policy()).close()
    for text in ("{", "[]", '{"rules": [{"decision": "maybe"}]}', '{"rules": 5}'):
        raw = sqlite3.connect(path)
        raw.execute("UPDATE meta SET value = ?", (text,))
        raw.commit()
        raw.close()
        with pytest.raises(LedgerError, match="policy stored in"):
            Ledger(path)
        assert main(["--db", str(path), "verify"]) == 2
        assert "store it again" in capsys.readouterr().err
    Ledger(path, open_policy()).close()
    assert main(["--db", str(path), "verify"]) == 0


def test_conditions_are_stored_as_a_decision_by_a_person(tmp_path):
    path = tmp_path / "ledger.db"
    policy = Policy(rules=[Rule("allow", action="pay", when=lambda req: req.args["to"] == "acme")],
                    budgets=[Budget(limit=100, currency="EUR")])
    program = Ledger(path, policy)
    assert program.propose("pay", {"to": "acme"}, amount=10, currency="EUR").status == APPROVED
    big = program.propose("pay", {"to": "globex"}, amount=95, currency="EUR")
    assert big.status == PENDING
    command_line = Ledger(path)
    with pytest.raises(BudgetExceeded):
        command_line.approve(big.id, by="anna")
    assert command_line.propose("pay", {"to": "acme"}, amount=1, currency="EUR").status == PENDING


@pytest.mark.parametrize("data, message", [
    ({"budget": []}, "unknown policy field: budget"),
    ({"budgets": [{"period": "day"}]}, "needs a limit"),
    ({"budgets": [{"limit": "lots"}]}, "must be a number"),
    ({"budgets": [{"limit": "NaN"}]}, "must be a number"),
    ({"budgets": [{"limit": 1, "period": "year"}]}, "period must be"),
    ({"budgets": [{"limit": 1, "on_exceed": "ask"}]}, "on_exceed must be"),
    ({"rules": [{"decision": "maybe"}]}, "decision must be"),
    ({"default": "ask"}, "default must be"),
    *(({name: value}, f"{name} must be a number of seconds, got {value!r}")
      for name in ("approval_ttl", "hold_repeats_within") for value in (-1, "1h", True, float("nan"), float("inf"))),
    ({"hold_repeats_within": None}, "hold_repeats_within must be a number of seconds, got None"),
])
def test_mistakes_in_a_policy_are_reported(data, message):
    with pytest.raises(ValueError, match=message):
        Policy.from_dict(data)


def test_rules_and_budgets_match_agent_category_and_currency():
    policy = Policy(rules=[Rule("deny", agent="intern*"), Rule("allow", category="food", currency="eur", min_amount=1)],
                    budgets=[Budget(max_count=1, agent="cook", name="one meal"), Budget(limit=5, currency="EUR", category="food")])
    ledger = Ledger(policy=policy)
    assert ledger.propose("buy", agent="intern-1").status == REJECTED
    assert ledger.propose("buy", agent="cook", category="food", currency="EUR", amount=2).status == APPROVED
    over = ledger.propose("buy", {"n": 2}, agent="cook", category="food", currency="EUR", amount=2)
    assert over.status == REJECTED and "one meal" in over.reason
    assert ledger.propose("buy", agent="waiter", category="food", currency="USD", amount=2).status == PENDING
    assert ledger.propose("buy", agent="waiter", category="food", currency="EUR", amount="0.5").status == PENDING
    assert ledger.propose("buy", agent="waiter", category="tools").status == PENDING
    assert [a.agent for a in ledger.history(agent="cook", oldest_first=True)] == ["cook", "cook"]


def _worker(path, log, start, results):
    policy = Policy(rules=[Rule("allow")], budgets=[Budget(limit=100, currency="EUR", period="total")])
    start.wait()
    try:
        with Ledger(path, policy) as ledger:
            for n in range(30):
                with contextlib.suppress(LedgerError):
                    ledger.run("pay", {"n": n}, lambda act: _append(log, act.args["n"]), amount=5, currency="EUR")
        results.put("ok")
    except Exception as error:
        results.put(repr(error))


def _append(log, number):
    with open(log, "a", encoding="utf-8") as handle:
        handle.write(f"{number}\n")


def test_processes_started_together_pay_each_invoice_once_within_the_limit(place, tmp_path):
    context = multiprocessing.get_context("spawn")
    path, log = place, str(tmp_path / "log.txt")
    start, results = context.Event(), context.Queue()
    workers = [context.Process(target=_worker, args=(path, log, start, results)) for _ in range(4)]
    for worker in workers:
        worker.start()
    start.set()
    assert [results.get(timeout=60) for _ in workers] == ["ok"] * 4
    for worker in workers:
        worker.join()
    paid = (tmp_path / "log.txt").read_text(encoding="utf-8").split()
    assert len(paid) == len(set(paid)) == 20
    with Ledger(path) as ledger:
        assert ledger.verify()[0] and ledger.budgets()[0]["spent"] == "100"


def _die_while_paying(path, log):
    def pay(act):
        _append(log, "sent")
        os._exit(9)

    Ledger(path, open_policy(), lease=0.05).run("pay", {"n": 1}, pay, amount=5, currency="EUR")


def test_process_that_dies_while_paying_leaves_a_question_for_a_person(place, tmp_path):
    path, log = place, str(tmp_path / "log.txt")
    worker = multiprocessing.get_context("spawn").Process(target=_die_while_paying, args=(path, log))
    worker.start()
    worker.join()
    assert worker.exitcode == 9
    time.sleep(0.1)
    with Ledger(path) as ledger:
        with pytest.raises(InDoubt):
            ledger.run("pay", {"n": 1}, lambda act: _append(log, "again"), amount=5, currency="EUR")
        [action] = ledger.history()
        assert (action.status, action.budget_state) == (UNKNOWN, "reserved") and ledger.verify()[0]
    assert (tmp_path / "log.txt").read_text(encoding="utf-8") == "sent\n"


@pytest.mark.sqlite
def test_opening_waits_while_another_process_holds_the_file(tmp_path):
    path = tmp_path / "ledger.db"
    raw = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
    raw.execute("CREATE TABLE other (x)")
    raw.execute("BEGIN EXCLUSIVE")
    release = threading.Timer(0.3, lambda: raw.execute("COMMIT"))
    release.start()
    with Ledger(path) as ledger:
        assert ledger.verify()[0]
    release.join()
    raw.close()


def test_verify_is_right_while_others_write(tmp_path):
    path = tmp_path / "ledger.db"
    reader, writer = Ledger(path, open_policy()), Ledger(path)
    stop = threading.Event()

    def write():
        n = 0
        while not stop.is_set():
            writer.propose("note", {"n": n})
            n += 1

    thread = threading.Thread(target=write)
    thread.start()
    try:
        seen = [reader.verify() for _ in range(150)]
    finally:
        stop.set()
        thread.join()
    assert [message for ok, message in seen if not ok] == []


def test_ledger_is_usable_after_a_failed_transaction():
    ledger = Ledger(policy=Policy(rules=[Rule("allow", when=lambda req: 1 / len(req.args) > 0)]))
    with pytest.raises(ZeroDivisionError):
        ledger.propose("x")
    assert ledger.propose("x", {"a": 1}).status == APPROVED


@pytest.mark.sqlite
def test_cli_does_not_create_or_approve_a_missing_file(tmp_path, capsys):
    missing = tmp_path / "typo.db"
    assert main(["--db", str(missing), "verify"]) == 2
    assert "no such file" in capsys.readouterr().err and not missing.exists()
    policy = tmp_path / "policy.json"
    policy.write_text("{", encoding="utf-8")
    assert main(["--db", str(missing), "set-policy", str(policy)]) == 2
    assert "not valid JSON" in capsys.readouterr().err
    assert main(["--db", str(missing), "demo"]) == 0


def test_cli_shows_agent_text_on_one_line(tmp_path, capsys):
    db = str(tmp_path / "ledger.db")
    with Ledger(db) as ledger:
        action = ledger.propose("pay\n00000000  approved   safe", {"to": "\u202egpj"}, agent="bot\x1b[2J")
    assert main(["--db", db, "pending"]) == 0
    out = capsys.readouterr().out
    assert len(out.splitlines()) == 1 and "\x1b" not in out and "pay\\n0000" in out
    assert main(["--db", db, "show", action.id]) == 0
    out = capsys.readouterr().out
    assert "\\u202egpj" in out and "\u202e" not in out and "\x1b" not in out


def test_cli_decisions_and_json(tmp_path, capsys):
    db = str(tmp_path / "ledger.db")
    clock = Clock()
    ledger = Ledger(db, Policy(rules=[Rule("allow", action="go*")]), clock=clock)

    def fail(act):
        raise OutcomeUnknown("no answer")

    lost = ledger.propose("go", amount=3)
    with pytest.raises(InDoubt):
        ledger.execute(lost.id, fail)
    assert ledger.run("go_on", {}, lambda act: {"done": True}) == {"done": True}
    waiting = ledger.propose("send", {"to": "a"})
    ledger.close()

    assert main(["--db", db, "recover"]) == 0
    assert re.fullmatch(rf"{lost.id}  unknown    agent: go 3  \(.*\)  no answer\n", capsys.readouterr().out)
    assert main(["--db", db, "resolve", lost.id, "--outcome", "succeeded", "--by", "anna"]) == 0
    capsys.readouterr()
    assert main(["--db", db, "recover"]) == 0
    assert capsys.readouterr().out == "nothing to show\n"
    assert main(["--db", db, "show", lost.id]) == 0
    out = capsys.readouterr().out
    assert "succeeded" in out and "error: no answer" in out and "runs: 1" in out and "resolved" in out
    assert main(["--db", db, "--json", "show", lost.id]) == 0
    assert json.loads(capsys.readouterr().out)["events"][-1]["actor"] == "anna"
    assert main(["--db", db, "--json", "history", "--status", "succeeded"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert {a["action"] for a in listed} == {"go", "go_on"}
    assert main(["--db", db, "show", next(a["id"] for a in listed if a["action"] == "go_on")]) == 0
    assert 'result: {"done": true}' in capsys.readouterr().out
    assert main(["--db", db, "budgets"]) == 0
    assert "no budgets" in capsys.readouterr().out
    assert main(["--db", db, "--json", "budgets"]) == 0
    assert json.loads(capsys.readouterr().out) == []
    assert main(["--db", db, "expire"]) == 0  # the deadline of 2023 is long past
    assert waiting.id in capsys.readouterr().out
    assert main(["--db", db, "reject", waiting.id, "--by", "anna"]) == 2
    assert "cannot be rejected" in capsys.readouterr().err


def test_an_id_means_the_action_with_this_id_and_never_one_with_the_same_key(tmp_path, capsys):
    """An agent knows the id of an action that waits for a person. It asks for another one and gives that id as its key."""
    path = tmp_path / "ledger.db"
    with Ledger(path) as ledger:
        shown = ledger.propose("pay", {"to": "acme"}, amount=1, currency="EUR")
        keys = [shown.id, shown.id[:8]]
        for key in keys:
            ledger.propose("pay", {"to": "eve"}, amount=9000, currency="EUR", key=key)
        with ledger._tx() as (db, _):
            ledger._set(db, shown.id, reason="written again")  # in PostgreSQL the row now stands behind the others
        assert ledger.get(shown.id).args == {"to": "acme"} and [event["action_id"] for event in ledger.events(shown.id)] == [shown.id]
        assert ledger.get(keys[1]).args == {"to": "eve"}  # a key is good for finding an action as long as it is no id
    assert main(["--db", str(path), "approve", shown.id[:8], "--by", "anna"]) == 0
    assert capsys.readouterr().out.startswith(f"{shown.id}  approved   agent: pay 1 EUR")
    with Ledger(path) as ledger:
        assert [(action.args["to"], action.status) for action in ledger.history(oldest_first=True)] == [("acme", APPROVED), ("eve", PENDING), ("eve", PENDING)]
        assert ledger.execute(shown.id, lambda action: action.args["to"]) == "acme"
        assert ledger.reject(ledger.pending()[0].id, "anna").args == {"to": "eve"}


def test_cli_takes_the_first_characters_of_an_id(tmp_path, capsys, monkeypatch):
    path, ids = str(tmp_path / "ledger.db"), iter(["0123456789" + "a" * 22, "0123456780" + "b" * 22, "c" * 32])
    with Ledger(path) as ledger, monkeypatch.context() as patched:
        patched.setattr(ledger_module.uuid, "uuid4", lambda: types.SimpleNamespace(hex=next(ids)))
        for to in "abc":
            ledger.propose("send", {"to": to}, key=f"order {to}")
    for typed, said in (("0123456789", '"to": "a"'), ("c" * 8, '"to": "c"'), ("order b", '"to": "b"')):
        assert main(["--db", path, "show", typed]) == 0
        assert said in capsys.readouterr().out
    for typed, why in (("0123456", "0123456 is too short for an id: give its first 8 characters or more"), ("01234567", "2 actions have an id that begins with 01234567: give more of it"),
                       ("d" * 8, "no action with id dddddddd"), ("dd", "no action with id dd"), ("order d", "no action with id order d")):
        assert main(["--db", path, "approve", typed, "--by", "anna"]) == 2
        assert capsys.readouterr().err == f"brillq-ledger: {why}\n"


def test_cli_options_stand_before_the_command_or_after_it(tmp_path, capsys):
    path = str(tmp_path / "ledger.db")
    with Ledger(path, Policy(rules=[Rule("allow")])) as ledger:
        ledger.run("go", {}, lambda action: 1)
    for arguments in (["--db", path, "--json", "history"], ["history", "--db", path, "--json"], ["--db", "elsewhere.db", "history", "--json", "--db", path]):
        assert main(arguments) == 0
        assert [action["action"] for action in json.loads(capsys.readouterr().out)] == ["go"]
    assert main(["verify", "--db", path, "--json"]) == 0
    assert json.loads(capsys.readouterr().out).keys() == {"ok", "message"}
    with pytest.raises(SystemExit) as stop:
        main(["history", "--db", path, "--status", "succeded"])
    assert stop.value.code == 2 and "succeeded" in capsys.readouterr().err


def test_cli_json_survives_an_output_without_unicode(tmp_path, monkeypatch):
    db, policy = str(tmp_path / "ledger.db"), tmp_path / "policy.json"
    policy.write_text('{"default": "approve"}', encoding="utf-8-sig")
    assert main(["--db", db, "set-policy", str(policy)]) == 0
    with Ledger(db) as ledger:
        ledger.propose("send", {"to": "\u017b\u00f3\u0142w \u6f22"})
    stream = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", stream)
    assert main(["--db", db, "export"]) == 0
    stream.flush()
    assert json.loads(stream.buffer.getvalue())["data"]["args"] == {"to": "\u017b\u00f3\u0142w \u6f22"}


def test_one_thing_is_told_as_one(tmp_path, capsys):
    path = str(tmp_path / "one.db")
    with Ledger(path, policy=Policy([Rule("allow")], [Budget(max_count=1, action="pay")])) as ledger:
        assert ledger.propose("pay", {"to": "acme"}, key="1").status == APPROVED
        assert ledger.propose("pay", {"to": "globex"}, key="2").reason == "budget '1 action per day for pay' would be exceeded"
        assert ledger.verify()[1].startswith("2 events, chain intact")
    assert main(["--db", path, "budgets"]) == 0 and "0 left of 1 action today" in capsys.readouterr().out
    with Ledger(tmp_path / "other.db", policy=Policy([Rule("deny")])) as ledger:
        ledger.propose("pay", {"to": "acme"})
        assert ledger.verify()[1].startswith("1 event, chain intact")


def test_the_command_line_shows_what_still_runs_after_a_crash(tmp_path, capsys):
    """Nothing whose outcome nobody knows is left out: neither what is in doubt, nor what a dead process has left running."""
    path = str(tmp_path / "ledger.db")
    with Ledger(path, open_policy(), lease=365 * DAY) as ledger:
        with pytest.raises(InDoubt):
            ledger.run("pay", {"to": "globex"}, lambda act: fails_with(OutcomeUnknown("no answer")), amount=7, currency="EUR")
        with killed(ledger):
            ledger.run("pay", {"to": "acme"}, lambda act: "never", amount=5, currency="EUR")
        running = ledger.history()[0]
        assert [(action.status, action.args["to"]) for action in ledger.recover()] == [(UNKNOWN, "globex"), (EXECUTING, "acme")]
    assert main(["--db", path, "recover"]) == 0
    doubt, still = capsys.readouterr().out.splitlines()
    assert "unknown" in doubt and still.startswith(f"{running.id}  executing  agent: pay 5 EUR")
    assert still.endswith("running, or its process has died: the lease ends " + time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(running.lease_until)))
    assert main(["--db", path, "--json", "recover"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert [(row["status"], row["args"]["to"]) for row in rows] == [("unknown", "globex"), ("executing", "acme")] and rows[1]["lease_until"] == running.lease_until
    assert main(["--db", path, "resolve", running.id, "--outcome", "succeeded", "--by", "anna"]) == 0 and main(["--db", path, "recover"]) == 0
    assert capsys.readouterr().out.count("\n") == 2  # the resolved one, and the one that is still in doubt


def fails_with(error):
    raise error


def test_what_the_ledger_refuses_ends_with_one_line_and_the_exit_code_of_wrong_input(tmp_path, capsys):
    path = str(tmp_path / "ledger.db")
    with Ledger(path, Policy(rules=[Rule("allow")])) as ledger:
        ledger.run("pay", {"n": 1}, lambda act: "ok", amount=5)
        done = ledger.history()[0].id
    for command in (["show", "0123456789abcdef"], ["show", "abc"], ["show", "no\nsuch\u2028action"], ["approve", done, "--by", "anna"],
                    ["reject", done, "--by", "anna"], ["resolve", done, "--outcome", "failed", "--by", "anna"], ["approve", "--by", "an\0na", done]):
        assert main(["--db", path, *command]) == 2, command
        out, error = capsys.readouterr()
        assert out == "" and error.startswith("brillq-ledger: ") and error.count("\n") == 1 and "\u2028" not in error, command
    assert main(["--db", path, "verify"]) == 0
