"""A key that comes again: what must be the same, what an approval is good for, and what the service behind the tool knows."""

import contextlib
import json
import sqlite3
import threading
from decimal import Decimal

import pytest
from test_report import check

from brillq_ledger import (
    APPROVED,
    EXECUTING,
    EXPIRED,
    FAILED,
    PENDING,
    REJECTED,
    SUCCEEDED,
    UNKNOWN,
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
    Rule,
    visual,
)
from brillq_ledger.cli import main

ALLOW = Policy(default="allow")
MONEY = ("supplier", "amount", "currency")


class Clock:
    now = 1_700_000_000.0

    def __call__(self):
        return self.now


def shop(policy=ALLOW, answer=None, clock=None, path=":memory:", **about):
    """A ledger, a guarded tool that pays invoices, and what the bank was asked to do."""
    ledger = Ledger(path, policy, clock=clock or Clock(), lease=60)
    bank = []

    @ledger.guard(agent="buyer", amount="amount", currency="currency", key="invoice", **about)
    def pay(invoice, supplier="acme", amount=40, currency="EUR", date="2027-01-04"):
        bank.append((supplier, amount, currency, date))
        if answer is not None:
            answer()
        return f"paid {amount} {currency} to {supplier}"

    return ledger, pay, bank


def fails(error):
    def answer():
        raise error
    return answer


@contextlib.contextmanager
def killed(ledger):
    """The process is killed as soon as an action has started: the tool does not act, and the ledger hears nothing more."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ledger, "_perform", lambda *_: fails(SystemError("killed"))())
        with pytest.raises(SystemError):
            yield


OTHER = [({"amount": 45}, "amount 45 instead of 40"),
         ({"currency": "USD"}, 'currency "USD" instead of "EUR"'),
         ({"supplier": "globex"}, 'supplier "globex" instead of "acme"'),
         ({"amount": "0.40", "supplier": "globex"}, 'amount 0.40 instead of 40, supplier "globex" instead of "acme"')]


@pytest.mark.parametrize(("other", "words"), OTHER)
def test_other_data_under_a_used_key_are_a_conflict(other, words):
    ledger, pay, bank = shop(must_match=MONEY)
    assert pay("INV-1") == "paid 40 EUR to acme"
    with pytest.raises(KeyConflict) as conflict:
        pay("INV-1", **other)
    assert f"this request says {words}. Nothing was done." in str(conflict.value)
    assert conflict.value.action.id == ledger.history()[0].id and set(conflict.value.differences) == set(other)
    assert pay("INV-1") == "paid 40 EUR to acme"  # the recorded request still has its result
    assert bank == [("acme", 40, "EUR", "2027-01-04")] and len(ledger.history()) == 1

    event = ledger.events()[-1]
    assert (event["event"], event["status"], event["actor"]) == ("conflict", SUCCEEDED, "buyer")
    assert set(event["data"]["differences"]) == set(other) and ledger.verify()[0]


@pytest.mark.parametrize("same", [{"date": "2027-01-05"}, {"amount": 40.0}, {"amount": Decimal("40.00")}, {"amount": "40"},
                                  {"amount": "40.000"}, {"currency": "eur"}, {"currency": " EUR "}])
def test_the_same_data_in_other_words_are_no_conflict(same):
    ledger, pay, bank = shop(must_match=MONEY)
    assert [pay("INV-1"), pay("INV-1", **same)] == ["paid 40 EUR to acme"] * 2
    assert len(bank) == 1 and [e["event"] for e in ledger.events()] == ["proposed", "started", "succeeded"]


def test_every_argument_can_be_made_to_count():
    _, pay, bank = shop(must_match="*")
    pay("INV-1", amount=Decimal("40.10"))
    assert pay("INV-1", amount=40.1) == pay("INV-1", amount="40.1") == "paid 40.10 EUR to acme"
    with pytest.raises(KeyConflict, match='date "2027-01-05" instead of "2027-01-04"'):
        pay("INV-1", amount=40.1, date="2027-01-05")
    assert len(bank) == 1


def first_request(state):
    """One request in the given state, and the tool that made it."""
    clock = Clock()
    policy = Policy([Rule("deny", currency="XXX"), Rule("approve", min_amount=100), Rule("allow")], approval_ttl=600)
    answer = {FAILED: fails(NoEffect("no such account")), UNKNOWN: fails(OutcomeUnknown("no answer"))}.get(state)
    ledger, pay, bank = shop(policy, answer, clock, must_match=MONEY)
    amount = 700 if state in (PENDING, APPROVED, REJECTED, EXPIRED) else 40
    with killed(ledger) if state == EXECUTING else contextlib.suppress(NoEffect, LedgerError):
        pay("INV-1", amount=amount)
    action = ledger.history()[0]
    if state == APPROVED:
        ledger.approve(action.id, by="anna")
    elif state == REJECTED:
        ledger.reject(action.id, by="anna")
    elif state == EXPIRED:
        clock.now += 601
        ledger.expire()
    assert ledger.get(action.id).status == state
    return ledger, pay, bank, amount


@pytest.mark.parametrize("state", [PENDING, APPROVED, EXECUTING, UNKNOWN, SUCCEEDED])
def test_a_conflict_is_found_whatever_became_of_the_first_request(state):
    ledger, pay, bank, amount = first_request(state)
    before = len(bank)
    with pytest.raises(KeyConflict, match=f"{state}\\) is recorded .* amount 41 instead of {amount}"):
        pay("INV-1", amount=41)
    assert len(bank) == before and [a.status for a in ledger.history()] == [state] and ledger.verify()[0]


@pytest.mark.parametrize("state", [FAILED, REJECTED, EXPIRED])
def test_after_a_request_that_came_to_nothing_other_data_are_decided_anew(state):
    ledger, pay, bank, _ = first_request(state)
    before = len(bank)
    with contextlib.suppress(NoEffect):  # the account is still wrong
        pay("INV-1", amount=41)
    assert len(bank) == before + 1 and [a.amount for a in ledger.history(oldest_first=True)][1:] == [41]


@pytest.mark.parametrize("must_match", [None, MONEY, "*"])
@pytest.mark.parametrize("other", [{"amount": 900}, {"currency": "USD"}, {"supplier": "globex"}, {"date": "2027-01-05"},
                                   {"supplier": "globex", "amount": 900}])
def test_an_approval_is_good_for_exactly_what_the_person_saw(must_match, other):
    ledger, pay, bank = shop(Policy(), must_match=must_match)
    with pytest.raises(ApprovalRequired) as waiting:
        pay("INV-1", amount=700)
    ledger.approve(waiting.value.action.id, by="anna")
    with pytest.raises(KeyConflict, match="approved\\) is recorded under the same key with other data"):
        pay("INV-1", **{"amount": 700, **other})
    assert bank == [] and ledger.get(waiting.value.action.id).status == APPROVED
    assert pay("INV-1", amount=700.0) == "paid 700.0 EUR to acme"
    assert bank == [("acme", 700.0, "EUR", "2027-01-04")] and ledger.verify()[0]


def test_what_was_allowed_and_has_not_run_starts_only_with_its_own_data():
    ledger = Ledger(policy=ALLOW)
    allowed = ledger.propose("pay", {"to": "acme"}, amount=40, key="INV-1")
    assert allowed.status == APPROVED
    with pytest.raises(KeyConflict, match='to "globex" instead of "acme"'):
        ledger.run("pay", {"to": "globex"}, lambda act: "paid globex", amount=40, key="INV-1")
    assert ledger.run("pay", {"to": "acme"}, lambda act: "paid acme", amount=40, key="INV-1") == "paid acme"
    assert ledger.get(allowed.id).status == SUCCEEDED and len(ledger.history()) == 1


def test_a_repetition_for_a_service_that_knows_the_key_has_the_same_data():
    answers = [fails(OutcomeUnknown("no answer")), lambda: None]
    ledger, pay, bank = shop(answer=lambda: answers.pop(0)(), idempotent=True)
    with pytest.raises(InDoubt):
        pay("INV-1")
    with pytest.raises(KeyConflict, match="amount 45 instead of 40"):
        pay("INV-1", amount=45)
    assert pay("INV-1") == "paid 40 EUR to acme" and len(bank) == 2 and ledger.history()[0].attempts == 2


def test_run_starts_only_what_was_recorded():
    ledger = Ledger(policy=Policy())

    def ask(amount, **about):
        return ledger.run("pay", {"invoice": "INV-1"}, lambda action: f"paid {amount}", amount=amount, currency="EUR", key="INV-1", **about)

    with pytest.raises(ApprovalRequired) as waiting:
        ask(700)
    ledger.approve(waiting.value.action.id, by="anna")
    with pytest.raises(KeyConflict, match="amount 900 instead of 700"):
        ask(900)
    assert ask(700) == ask(900) == "paid 700"  # it has run: without must_match the recorded result comes back
    with pytest.raises(KeyConflict):
        ask(900, must_match="amount")


def test_another_tool_does_not_run_under_the_same_key():
    ledger = Ledger(policy=Policy())
    refund = ledger.propose("refund", {"order": 7}, category="shop", key="7")
    ledger.approve(refund.id, by="anna")

    def ask(action, category="shop", **about):
        return ledger.run(action, {"order": 7}, lambda run: f"{action} done", category=category, key="7", **about)

    with pytest.raises(KeyConflict, match=r'says action "delete" instead of "refund"\. Nothing was done'):
        ask("delete")
    with pytest.raises(KeyConflict, match='says category "house" instead of "shop"'):
        ask("refund", "house")
    assert ask("refund") == "refund done"
    with pytest.raises(KeyConflict, match='says action "delete" instead of "refund"'):
        ledger.propose("delete", {"order": 7}, key="7", must_match="order")


@pytest.mark.parametrize("must_match", [None, MONEY])
def test_what_the_bank_gets_is_what_the_ledger_says_when_many_ask_at_once(tmp_path, must_match):
    path, paid = tmp_path / "ledger.db", []
    Ledger(path, ALLOW).close()
    barrier = threading.Barrier(4)

    def ask(number):
        with Ledger(path) as ledger:
            @ledger.guard(amount="amount", currency="EUR", key="invoice", must_match=must_match)
            def pay(invoice, supplier, amount):
                paid.append((invoice, supplier, amount))

            for invoice in range(25):
                barrier.wait()
                with contextlib.suppress(InDoubt, KeyConflict):
                    pay(invoice, f"supplier {number}", 10 + number)

    threads = [threading.Thread(target=ask, args=(number,)) for number in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    with Ledger(path) as ledger:
        records = [(a.args["invoice"], a.args["supplier"], int(a.amount)) for a in ledger.history(limit=-1) if a.status == SUCCEEDED]
        waiting = [a for a in ledger.history(limit=-1) if a.status == APPROVED]
        assert sorted(paid) == sorted(records) and len(records) + len(waiting) == 25 and ledger.verify()[0]


def test_names_that_would_compare_nothing_are_refused():
    ledger = Ledger(policy=ALLOW)

    def pay(invoice, amount):
        raise AssertionError("never called")

    with pytest.raises(ValueError, match="pay has no argument 'suplier' that must match"):
        ledger.guard(key="invoice", must_match=("amount", "suplier"))(pay)
    with pytest.raises(ValueError, match="pay has no argument 'currency' that must match"):
        ledger.guard(key="invoice", must_match="currency")(pay)
    with pytest.raises(ValueError, match="must_match needs a key"):
        ledger.guard(must_match="amount")(pay)
    with pytest.raises(ValueError, match="must_match names 'supplier', but this request for pay has no such argument"):
        ledger.propose("pay", {"amount": 40}, key="INV-1", must_match=("amount", "supplier"))
    assert ledger.history() == []


def test_proposals_and_tools_of_every_shape_are_compared():
    ledger = Ledger(policy=ALLOW)
    first = ledger.propose("pay", {"to": "acme", "parts": [1, {"b": 2.0}], "urgent": True}, amount=40, key="k", must_match="*")
    again = {"to": "acme", "parts": (1.0, {"b": 2}), "urgent": True}
    assert ledger.propose("pay", again, amount="40.0", key="k", must_match="*").id == first.id
    for other in ({"parts": [1, {"b": 3}]}, {"parts": [1]}, {"parts": [1, {"c": 2}]}, {"parts": "1"}, {"urgent": 1}, {"to": None}, {"note": "x"}):
        with pytest.raises(KeyConflict, match=f"says {next(iter(other))} "):
            ledger.propose("pay", {**again, **other}, amount=40, key="k", must_match="*")
    with pytest.raises(KeyConflict, match="amount null instead of 40, currency \"EUR\" instead of null"):
        ledger.propose("pay", again, currency="EUR", key="k", must_match=("amount", "currency"))

    @ledger.guard("order", amount=lambda values: sum(values["prices"]), currency="EUR", key="number", must_match=("amount", "shop"))
    def order(number, **details):
        return "ordered"

    assert order(1, prices=[1, 2], shop="a") == order(1, prices=[2, 1], shop="a") == "ordered"
    with pytest.raises(KeyConflict, match="amount 4 instead of 3, shop \"b\" instead of \"a\""):
        order(1, prices=[4], shop="b")
    with pytest.raises(ValueError, match="must_match names 'shop'"):
        order(2, prices=[4])

    @ledger.guard("charge", amount="total", currency="money", key="number", must_match=("total", "money"))
    def charge(number, total, money):
        return "charged"

    assert charge(1, "40.00", "EUR") == charge(1, 40, "eur") == "charged"
    with pytest.raises(KeyConflict, match=r'amount 41 instead of 40\.00, currency "USD" instead of "EUR"'):
        charge(1, 41, "USD")


def test_a_conflict_is_noted_once_for_each_agent():
    ledger, pay, _ = shop(must_match="amount")
    other = ledger.guard("pay", agent="accounts", amount="amount", key="invoice", must_match="amount")(pay.__wrapped__)
    pay("INV-1")
    for tool, amount in ((pay, 45), (pay, 45), (other, 45), (pay, 46), (pay, 45)):
        with pytest.raises(KeyConflict):
            tool("INV-1", amount=amount)
    noted = [(e["actor"], e["data"]["differences"]["amount"]) for e in ledger.events() if e["event"] == "conflict"]
    assert noted == [("buyer", ["40", "45"]), ("accounts", ["40", "45"]), ("buyer", ["40", "46"])] and ledger.verify()[0]


# ---------------------------------------------------------------------------------------------- the service behind the tool

def test_a_guarded_tool_finds_the_key_for_the_service():
    ledger = Ledger(policy=ALLOW)
    keys = []

    @ledger.guard(key="order")
    def ship(order):
        keys.append(("ship", ledger.running.key))

    @ledger.guard(key="invoice")
    def pay(invoice):
        keys.append(("pay", ledger.running.key))
        ship(invoice)
        keys.append(("pay", ledger.running.key))
        if invoice == 2:
            raise NoEffect("no such invoice")

    pay(1)
    with pytest.raises(NoEffect):
        pay(2)
    for i in (0, 3):  # the inner tool has its own key, and the outer one has its key back afterwards
        assert keys[i] == keys[i + 2] and keys[i][1] != keys[i + 1][1]
    assert {key for _, key in keys} == {action.key for action in ledger.history()}
    with pytest.raises(LedgerError, match="no action is running in this thread"):
        _ = ledger.running


def test_a_service_that_forgets_its_keys_is_not_asked_again_too_late():
    clock = Clock()
    answers = [fails(OutcomeUnknown("no answer"))] * 3
    ledger, pay, bank = shop(answer=lambda: answers.pop(0)(), clock=clock, idempotent=3600)
    for wait in (0, 1800, 1740):  # the last run, too, may take as long as its lease of 60 seconds
        clock.now += wait
        with pytest.raises(InDoubt, match="may or may not have taken effect"):
            pay("INV-1")
    clock.now += 1
    with pytest.raises(InDoubt, match="Do not repeat it in any form"):
        pay("INV-1")
    assert len(bank) == 3 and ledger.history()[0].idempotent == 3600 and ledger.events()[0]["data"]["idempotent"] == 3600
    json.dumps(ledger.history()[0].to_dict())


@pytest.mark.parametrize("wrong", [-1, 0.5, 1.5, float("inf"), float("nan")])
def test_a_time_that_makes_no_sense_is_refused(wrong):
    with pytest.raises(ValueError, match="number of seconds for which the service remembers a key"):
        Ledger(policy=ALLOW).propose("pay", idempotent=wrong)


def test_what_a_person_found_not_done_is_done_by_the_next_call():
    policy = Policy([Rule("allow")], [Budget(limit=100, currency="EUR", period="total")])
    answers = [fails(OutcomeUnknown("no answer")), fails(NoEffect("no such account"))]
    ledger, pay, bank = shop(policy, lambda: answers and answers.pop(0)(), must_match=MONEY)
    with pytest.raises(InDoubt):
        pay("INV-1")
    action = ledger.history()[0]
    ledger.resolve(action.id, "failed", by="anna", note="the bank never got it")
    with pytest.raises(InvalidState, match="failed"):  # a caller who names the action has to say that it may run again
        ledger.execute(action.id, lambda act: "paid")
    assert ledger.propose("pay", {"n": 1}, amount=90, currency="EUR").status == APPROVED
    with pytest.raises(BudgetExceeded):
        pay("INV-1")
    ledger.reject(ledger.history()[0].id, by="anna")
    with pytest.raises(NoEffect, match="no such account"):
        pay("INV-1")
    with pytest.raises(InvalidState, match="no such account"):  # an ordinary failure is not tried again with the same data
        pay("INV-1")
    assert pay("INV-1", supplier="globex") == "paid 40 EUR to globex"
    assert [entry[0] for entry in bank] == ["acme", "acme", "globex"]
    assert [a.status for a in ledger.history(oldest_first=True)] == [FAILED, REJECTED, SUCCEEDED] and ledger.verify()[0]


def test_of_two_calls_after_a_person_only_one_runs():
    answers = [fails(OutcomeUnknown("no answer"))]
    ledger, pay, bank = shop(answer=lambda: answers and answers.pop(0)())
    with pytest.raises(InDoubt):
        pay("INV-1")
    ledger.resolve(ledger.history()[0].id, "failed", by="anna")  # a person has looked: it did not happen
    bank.clear()
    assert pay("INV-1", supplier="globex") == pay("INV-1") == "paid 40 EUR to globex" and len(bank) == 1
    assert [e["event"] for e in ledger.events()][-4:] == ["resolved", "proposed", "started", "succeeded"]


def test_many_who_come_back_after_a_person_pay_once(tmp_path):
    path, count = tmp_path / "ledger.db", 20
    with Ledger(path, ALLOW) as ledger:
        for invoice in range(count):
            with pytest.raises(InDoubt):
                ledger.guard("pay", amount="amount", currency="EUR", key="invoice")(
                    lambda invoice, amount: fails(OutcomeUnknown("no answer"))())(invoice, 10)
        for action in ledger.history(limit=-1):
            ledger.resolve(action.id, "failed", by="anna")
    paid, barrier = [], threading.Barrier(4)

    def ask(number):
        with Ledger(path) as ledger:
            @ledger.guard(amount="amount", currency="EUR", key="invoice")
            def pay(invoice, amount):
                paid.append((invoice, amount))

            for invoice in range(count):
                barrier.wait()
                with contextlib.suppress(LedgerError):
                    pay(invoice, 10 + number // 2)  # two of them ask for the recorded amount

    threads = [threading.Thread(target=ask, args=(number,)) for number in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    with Ledger(path) as ledger:
        done = [(a.args["invoice"], int(a.amount)) for a in ledger.history(status=SUCCEEDED, limit=-1)]
        assert sorted(paid) == sorted(done) and len({invoice for invoice, _ in paid}) == len(paid) and ledger.verify()[0]


def test_a_failure_that_passes_may_be_tried_again():
    policy = Policy([Rule("allow")], [Budget(limit=100, currency="EUR", period="total")])
    answers = [fails(NoEffect("the account is empty")), fails(ConnectionRefusedError("closed until nine"))]
    ledger, pay, bank = shop(policy, lambda: answers and answers.pop(0)(), must_match=MONEY, retry_failed=True, no_effect=ConnectionRefusedError)
    for reason in ("the account is empty", "closed until nine"):
        with pytest.raises((NoEffect, ConnectionRefusedError), match=reason):
            pay("INV-1")
    assert [pay("INV-1"), pay("INV-1")] == ["paid 40 EUR to acme"] * 2 and len(bank) == 3
    action, = ledger.history()
    assert (action.status, action.attempts) == (SUCCEEDED, 3) and ledger.verify()[0]
    assert [e["event"] for e in ledger.events()] == ["proposed", *["started", "failed"] * 2, "started", "succeeded"]


def test_another_try_needs_room_in_the_budget_and_never_follows_an_unknown_outcome():
    policy = Policy([Rule("allow")], [Budget(limit=100, currency="EUR", period="total")])
    answers = [fails(NoEffect("the account is empty")), lambda: None, fails(OutcomeUnknown("no answer"))]
    ledger, pay, bank = shop(policy, lambda: answers.pop(0)(), retry_failed=True)
    with pytest.raises(NoEffect):
        pay("INV-1", amount=60)
    pay("INV-2", amount=50)
    with pytest.raises(BudgetExceeded):
        pay("INV-1", amount=60)
    for _ in range(2):
        with pytest.raises(InDoubt):
            pay("INV-3", amount=50)
    assert [entry[1] for entry in bank] == [60, 50, 50]

    tries = []
    for reason in ("first", "second"):
        with pytest.raises(ValueError, match=reason):
            ledger.run("send", {"to": "anna"}, lambda act, reason=reason: tries.append(act.id) or fails(ValueError(reason))(),
                       retry_failed=True, no_effect=ValueError)
    with pytest.raises(InvalidState, match="second"):
        ledger.run("send", {"to": "anna"}, lambda act: tries.append(act.id))
    assert len(tries) == 2 and len(set(tries)) == 1


def test_a_failed_request_is_not_repeated_beside_the_one_that_took_its_place():
    ledger = Ledger(policy=ALLOW)
    bank = []

    @ledger.guard(key="invoice")
    def pay(invoice, account):
        if account == "acne":
            raise NoEffect("no such account")
        bank.append(account)

    with pytest.raises(NoEffect):
        pay("INV-1", "acne")
    pay("INV-1", "acme")
    first, second = ledger.history(oldest_first=True)
    assert ledger.events(second.id)[0]["data"]["after"] == first.id and "after" not in ledger.events(first.id)[0]["data"]
    with pytest.raises(InvalidState, match=f"{first.id} does not run: action {second.id} under the same key is succeeded"):
        ledger.execute(first.id, lambda act: bank.append("again"), retry_failed=True)
    assert bank == ["acme"]

    with pytest.raises(NoEffect):
        pay("INV-2", "acne")
    failed = ledger.history()[0]
    assert ledger.execute(failed.id, lambda act: "by hand", retry_failed=True) == "by hand"  # nothing has taken its place


def test_a_late_success_stops_the_request_that_has_taken_its_place():
    clock = Clock()
    ledger = Ledger(policy=Policy(), clock=clock, lease=60)
    bank = []

    @ledger.guard(amount="amount", key="invoice")
    def pay(invoice, amount):
        if not bank:  # this worker sleeps for longer than its lease; meanwhile a person sees no payment, and the amount is corrected
            clock.now += 61
            ledger.recover()
            ledger.resolve(ledger.running.id, "failed", by="anna")
            with pytest.raises(ApprovalRequired):
                pay("INV-1", 45)
            ledger.approve(ledger.pending()[0].id, by="anna")
        bank.append(amount)
        return f"paid {amount}"

    with pytest.raises(ApprovalRequired) as waiting:
        pay("INV-1", 40)
    ledger.approve(waiting.value.action.id, by="anna")
    assert pay("INV-1", 40) == "paid 40"
    assert [(a.amount, a.status) for a in ledger.history()] == [(45, APPROVED), (40, SUCCEEDED)]
    assert pay("INV-1", 45) == "paid 40"
    (corrected, error), = ledger.drain({"pay": lambda act: bank.append(act.amount)})
    assert isinstance(error, InvalidState) and corrected.amount == 45 and bank == [40]


@pytest.mark.sqlite
def test_a_damaged_history_does_not_hold_up_a_call(tmp_path):
    path = tmp_path / "ledger.db"
    ledger, pay, bank = shop(Policy(), path=path)
    for invoice in ("INV-1", "INV-2", "INV-3"):
        with pytest.raises(ApprovalRequired) as waiting:
            pay(invoice)
        ledger.approve(waiting.value.action.id, by="anna")
    circle, no_object, gone = (action.id for action in ledger.history(oldest_first=True))
    with sqlite3.connect(path) as db:
        for action, data in ((circle, f'{{"after": "{circle}"}}'), (no_object, "[1]")):
            db.execute("UPDATE events SET data = ? WHERE event = 'proposed' AND action_id = ?", (data, action))
        db.execute("DELETE FROM events WHERE event = 'proposed' AND action_id = ?", (gone,))
    assert [pay(f"INV-{n}") for n in (1, 2, 3)] == ["paid 40 EUR to acme"] * 3 and len(bank) == 3 and not ledger.verify()[0]


def test_run_does_what_a_person_found_not_done():
    ledger = Ledger(policy=ALLOW)
    with pytest.raises(InDoubt):
        ledger.run("pay", {"to": "acme"}, lambda act: fails(OutcomeUnknown("no answer"))())
    ledger.resolve(ledger.history()[0].id, "failed", by="anna")
    assert ledger.run("pay", {"to": "acme"}, lambda act: "paid") == "paid" and len(ledger.history()) == 1
    with pytest.raises(TypeError, match="amout"):  # a misspelt option must not go unnoticed
        ledger.run("pay", {"to": "acme"}, lambda act: "paid", amout=900)


# ---------------------------------------------------------------------------------------------- what people see

def test_people_see_what_was_asked_for(tmp_path, capsys):
    path = tmp_path / "ledger.db"
    ledger, pay, _ = shop(path=path, must_match=MONEY)
    pay("INV-1")
    pay("INV-2", amount=60)
    pay("INV-3", amount=1234567)
    for invoice, other in (("INV-1", {"amount": 45}), ("INV-1", {"supplier": "globex\x1b[2J" + "x" * 90}),
                           ("INV-2", {"amount": 61, "supplier": "globex"}), ("INV-3", {"amount": 7654321})):
        with pytest.raises(KeyConflict):
            pay(invoice, **other)
    mail = ledger.guard("send_a_long_letter", key="to", must_match="text")(lambda to, text: None)
    mail("anna", "yes")
    with pytest.raises(KeyConflict):
        mail("anna", "no")
    first = ledger.history(oldest_first=True)[0].id
    picture, page = visual.draw(ledger), visual.report(ledger)
    check(picture, page)
    for words in ("other supplier", "not 61", "not 7,654,321", "not no"):
        assert f">{words}</text>" in picture.svg("light")
    assert "conflict: asked for amount 45 instead of 40" in page
    ledger.close()

    assert main(["--db", str(path), "show", first]) == 0
    said = capsys.readouterr().out
    assert "conflict         buyer: asked for amount 45 instead of 40\n" in said and "\x1b" not in said


@pytest.mark.sqlite
def test_a_damaged_conflict_does_not_stop_the_report(tmp_path, capsys):
    path = tmp_path / "ledger.db"
    ledger, pay, _ = shop(path=path, must_match=MONEY)
    pay("INV-1")
    with pytest.raises(KeyConflict):
        pay("INV-1", amount=45)
    ledger.close()
    for data in ("[]", '{"differences": 1}', '{"differences": {"amount": [1]}}', '{"differences": {}}'):
        with sqlite3.connect(path) as db:
            db.execute("UPDATE events SET data = ? WHERE event = 'conflict'", (data,))
        assert main(["--db", str(path), "report", str(tmp_path / "ledger.html")]) == 0
        assert main(["--db", str(path), "verify"]) == 3
    capsys.readouterr()
