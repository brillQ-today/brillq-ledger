"""The same action in other words: while nobody knows how it ended, its look-alike waits for a person. So does one that comes
soon after a success, when the policy holds repeats back."""

import contextlib
import json
import multiprocessing
import random
import threading
from collections import Counter
from datetime import date, datetime

import pytest
from test_key_conflicts import Clock, fails, killed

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
    InDoubt,
    InvalidState,
    KeyConflict,
    Ledger,
    LedgerError,
    NoEffect,
    Policy,
    Rule,
    visual,
)
from brillq_ledger import ledger as module
from brillq_ledger.cli import main

ALLOW = Policy(default="allow")
HOUR = 3600
HOLD = Policy(default="allow", approval_ttl=None, hold_repeats_within=HOUR)
LOST = fails(ConnectionError("the connection broke after the payment"))


def payments(path=":memory:", policy=ALLOW, answer=LOST, clock=None, **about):
    """A tool without a key. The bank does what it is asked, and then ``answer`` decides what the tool hears."""
    ledger, bank = Ledger(path, policy, clock=clock or Clock(), lease=60), []

    @ledger.guard(amount="amount", currency="EUR", **about)
    def pay(to, amount, note=""):
        bank.append((to, amount, note))
        answer()
        return f"paid {note}"

    return ledger, pay, bank


def only(ledger, *states):
    return [action for action in ledger.history(limit=-1, oldest_first=True) if action.status in states]


def test_the_simulation_of_a_lost_answer():
    """The bank has paid and its confirmation is lost. The agent asks again a hundred times, each time with another note."""
    ledger, pay, bank = payments()
    with pytest.raises(InDoubt):
        pay("acme", 40, "first")
    for number in range(100):
        with pytest.raises(ApprovalRequired, match=r"it may repeat action .*, whose outcome is unknown"):
            pay("acme", 40, f"try {number}")
    assert bank == [("acme", 40, "first")] and len(only(ledger, PENDING)) == 100 and ledger.verify()[0]


WITH_AMOUNT = [  # what is in doubt, what is asked for, and whether a person is asked
    (dict(to="acme", amount=40, currency="EUR", note="a"), dict(to="acme", amount=40, currency="EUR", note="b"), True),
    (dict(to="acme", amount=40, currency="EUR"), dict(to="ACME Ltd", amount="40.00", currency=" eur "), True),
    (dict(to="acme", amount=40, currency="EUR"), dict(to="globex", amount=40, currency="EUR"), True),  # perhaps another one. Better ask
    (dict(to="acme", amount=40, currency="EUR"), dict(to="acme", amount=40), True),  # the currency is missing
    (dict(to="acme", amount=40, currency="EUR"), dict(to="acme", amount=41, currency="EUR"), False),
    (dict(to="acme", amount=40, currency="EUR"), dict(to="acme", amount=40, currency="USD"), False),
    (dict(to="acme", amount=40), dict(to="acme", note="b"), True),  # the amount is missing, so an argument decides
    (dict(to="acme", note="a"), dict(to="globex", amount=40, note="b"), False),
]
WITHOUT_AMOUNT = [
    (dict(to="anna", text="a"), dict(to="anna", text="b"), True),
    (dict(to="anna", text="a"), dict(to="bob", text="a"), True),
    (dict(to="anna", text="a"), dict(to="bob", text="b"), False),
    (dict(to="anna", text="a", cc=None, note=""), dict(to="bob", text="b", cc=None, note=""), False),  # nothing in common but nothing
    (dict(to="anna", text="a"), dict(cc="anna", text="b"), False),  # the same word in another place
    (dict(order=7), dict(order=7.0), True),
    (dict(order=7), dict(order="7"), True),
    (dict(order=7), dict(order=8), False),
    (dict(lines=[{"item": "tea", "count": 2}]), dict(lines=[{"item": "tea", "count": 3}, {"item": "milk"}]), True),
    (dict(lines=[{"item": "tea", "count": 2}]), dict(lines=[{"item": "milk", "count": 3}]), False),
    (dict(lines=["tea", "milk"]), dict(lines=["milk", "tea"]), False),
    (dict(to="anna"), dict(to={"name": "anna"}), False),  # a word and something that holds it
    (dict(urgent=True), dict(urgent=1), False),  # a yes is not the number one
    ({}, {}, None),
]


@pytest.mark.parametrize(("first", "second", "asks"), WITH_AMOUNT + WITHOUT_AMOUNT)
@pytest.mark.parametrize("agent", ["the same agent", "another agent"])
def test_what_looks_like_a_repetition(first, second, asks, agent):
    """Same tool, same amount and currency. Where an amount is missing: one argument in common."""
    ledger, done = Ledger(policy=ALLOW), []

    def ask(about, agent, tool):
        facts = {name: about[name] for name in ("amount", "currency") if name in about}
        return ledger.run("act", {name: value for name, value in about.items() if name not in facts}, tool, agent=agent, **facts)

    with pytest.raises(InDoubt):
        ask(first, "the same agent", lambda act: LOST())
    if asks is None:  # a tool without arguments: the same agent makes the same request, another one has nothing in common with it
        asks = agent == "the same agent"
    with contextlib.suppress(ApprovalRequired, InDoubt):
        ask(second, agent, done.append)
    assert len(done) == (0 if asks else 1)
    assert ledger.run("another_act", first, lambda act: "done") == "done"  # another tool is another action


def test_what_nobody_said_is_nothing_in_common():
    """An argument that both calls leave at its default says nothing, and the same value given on purpose does not either."""
    ledger = Ledger(policy=ALLOW)
    sent = []

    @ledger.guard()
    def send(to, text, urgent=False, folder="sent", **more):
        sent.append(to)
        if to == "anna":
            LOST()

    with pytest.raises(InDoubt):
        send("anna", "first", lang="en")
    send("bob", "second", folder="sent")
    send("carol", "third", lang="de")
    with pytest.raises(ApprovalRequired):
        send("dave", "fourth", lang="en")  # what comes in **more is an argument like any other
    with pytest.raises(ApprovalRequired):
        send("anna", "fifth")
    assert sent == ["anna", "bob", "carol"]


def test_two_requests_with_keys_of_their_own_are_two_requests():
    ledger, bank = Ledger(policy=ALLOW), []

    def pay(invoice, amount):
        bank.append(invoice)
        if invoice == "INV-1":
            LOST()

    by_invoice = ledger.guard("pay", amount="amount", key="invoice")(pay)
    with pytest.raises(InDoubt):
        by_invoice("INV-1", 40)
    by_invoice("INV-2", 40)
    ledger.run("pay", {"invoice": "INV-3"}, lambda act: bank.append("INV-3"), amount=40, key="INV-3")
    with pytest.raises(ApprovalRequired):  # this one has no key, so nothing tells it apart
        ledger.guard("pay", amount="amount")(pay)("INV-4", 40)
    with pytest.raises(ApprovalRequired):  # here the key gives nothing
        by_invoice(None, 40)
    assert bank == ["INV-1", "INV-2", "INV-3"]


def test_one_key_alone_tells_nothing_apart():
    """A payment without a key is in doubt. A request with a key for its invoice may be the same one."""
    ledger, pay, bank = payments()
    with pytest.raises(InDoubt):
        pay("acme", 40, "INV-1, please")
    with pytest.raises(ApprovalRequired, match="whose outcome is unknown"):
        ledger.run("pay", {"invoice": "INV-1"}, bank.append, amount=40, currency="EUR", key="INV-1")
    assert bank == [("acme", 40, "INV-1, please")]


def test_a_repetition_is_held_in_every_way_to_ask(place):
    """With guard, run, propose and execute, after a restart, and while the first run has only just been cut off."""
    first, pay, bank = payments(place)
    with killed(first):
        pay("acme", 40, "first")
    first.close()
    clock = Clock()
    ledger, pay, bank = payments(place, clock=clock)
    with pytest.raises(ApprovalRequired, match="which has not ended yet"):
        pay("acme", 40, "a")
    clock.now += 60  # the lease is over, so the dead run is in doubt
    about = dict(amount=40, currency="EUR")
    with pytest.raises(ApprovalRequired, match="whose outcome is unknown"):
        ledger.run("pay", {"to": "acme", "note": "b"}, bank.append, **about)
    proposed = ledger.propose("pay", {"to": "acme", "note": "c"}, **about)
    assert proposed.status == PENDING and "whose outcome is unknown" in proposed.reason
    with pytest.raises(ApprovalRequired):
        ledger.execute(proposed.id, bank.append)
    assert ledger.drain({"pay": bank.append}) == [] and bank == [] and len(only(ledger, UNKNOWN)) == 1


def test_what_is_known_holds_nothing_up():
    """After a success or a failure that is certain, a request in other words is another request."""
    endings = [lambda: None, fails(NoEffect("the account is empty"))]
    _, pay, bank = payments(answer=lambda: endings.pop(0)() if endings else None)
    assert pay("acme", 40, "a") == "paid a"
    with pytest.raises(NoEffect):
        pay("acme", 40, "b")
    assert pay("acme", 40, "c") == "paid c" and len(bank) == 3


def in_doubt_and_held(**about):
    """One payment in doubt, and its look-alike that waits."""
    endings = [LOST]
    ledger, pay, bank = payments(answer=lambda: endings.pop(0)() if endings else None, **about)
    with pytest.raises(InDoubt):
        pay("acme", 40, "first")
    with pytest.raises(ApprovalRequired):
        pay("acme", 40, "second")
    first, second = ledger.history(oldest_first=True)
    bank.clear()
    return ledger, pay, bank, first, second


def test_a_person_settles_the_look_alike():
    ledger, pay, bank, _, second = in_doubt_and_held()
    ledger.approve(second.id, by="anna", note="two deliveries")
    assert pay("acme", 40, "second") == "paid second" and bank == [("acme", 40, "second")]

    ledger, pay, bank, _, second = in_doubt_and_held()
    ledger.reject(second.id, by="anna", reason="paid on Monday")
    with pytest.raises(ActionRejected, match="paid on Monday"):
        pay("acme", 40, "second")
    assert bank == []


def test_when_the_first_one_did_not_happen_the_look_alike_runs_and_the_first_one_waits():
    ledger, pay, bank, first, second = in_doubt_and_held()
    ledger.resolve(first.id, "failed", by="anna")
    assert ledger.get(second.id).status == PENDING  # nothing starts behind the back of the agent
    assert pay("acme", 40, "second") == "paid second"
    assert [event["event"] for event in ledger.events(second.id)] == ["proposed", "released", "started", "succeeded"]
    for _ in range(3):  # asked in the first words again: the other one has taken its place
        with pytest.raises(ApprovalRequired, match=f"it may repeat action {second.id}, which has been done"):
            pay("acme", 40, "first")
    assert bank == [("acme", 40, "second")] and ledger.verify()[0]
    ledger.approve(first.id, by="anna")  # unless a person wants both
    assert pay("acme", 40, "first") == "paid first" and ledger.get(first.id).attempts == 2


def test_when_the_first_one_did_not_happen_it_may_run_itself():
    ledger, pay, bank, first, second = in_doubt_and_held()
    ledger.resolve(first.id, "failed", by="anna")
    assert pay("acme", 40, "first") == "paid first"
    for _ in range(3):
        with pytest.raises(ApprovalRequired):  # now this one would be the second payment
            pay("acme", 40, "second")
    assert bank == [("acme", 40, "first")] and only(ledger, PENDING)[0].id == second.id


@pytest.mark.parametrize("state", [APPROVED, REJECTED])
def test_the_first_one_looks_at_what_a_person_said_to_the_look_alike(state):
    ledger, pay, bank, first, second = in_doubt_and_held()
    ledger.resolve(first.id, "failed", by="anna")
    if state == REJECTED:
        ledger.reject(second.id, by="anna")
        assert pay("acme", 40, "first") == "paid first"
        return
    ledger.approve(second.id, by="anna")
    with pytest.raises(ApprovalRequired, match="which is approved"):
        pay("acme", 40, "first")
    assert ledger.drain({"pay": lambda act: bank.append("by the worker")})[0][0].status == SUCCEEDED and bank == ["by the worker"]


def test_when_the_first_one_did_happen_the_look_alike_goes_on_waiting():
    ledger, pay, bank, first, _ = in_doubt_and_held()
    ledger.resolve(first.id, "succeeded", by="anna")
    for _ in range(3):
        with pytest.raises(ApprovalRequired):
            pay("acme", 40, "second")
    assert bank == [] and pay("acme", 40, "third") == "paid third"  # asked for after everything was known: another request


def test_a_request_that_waits_names_the_one_that_has_taken_its_place():
    """Three requests for one payment. The first one did not happen, the second one did. Whoever decides on the third one has to
    read about the second, and not about the first."""
    ledger, pay, bank, first, second = in_doubt_and_held()
    with pytest.raises(ApprovalRequired, match=f"action {first.id}, whose outcome is unknown"):
        pay("acme", 40, "third")
    ledger.resolve(first.id, "failed", by="anna")
    assert pay("acme", 40, "second") == "paid second"
    for _ in range(3):
        with pytest.raises(ApprovalRequired, match=f"action {second.id}, which has been done"):
            pay("acme", 40, "third")
    third = only(ledger, PENDING)[0]
    assert third.reason == f"it may repeat action {second.id}, which has been done"
    assert [(event["event"], event["data"]["looks_like"]) for event in ledger.events(third.id)] == [("proposed", first.id), ("held", second.id)]
    assert bank == [("acme", 40, "second")] and ledger.verify()[0]


def test_a_conflict_that_was_noted_is_no_sign_of_a_repetition():
    """The payment of Monday was done before the doubt. That somebody asks for it with other data does not make it a new one."""
    ledger, pay, bank = payments(answer=lambda: LOST() if bank[-1][2] == "first" else None)
    monday = dict(amount=40, currency="EUR", key="monday", must_match="*")
    ledger.run("pay", {"to": "acme", "note": "monday"}, lambda act: "paid", **monday)
    with pytest.raises(InDoubt):
        pay("acme", 40, "first")
    with pytest.raises(ApprovalRequired):
        pay("acme", 40, "second")
    with pytest.raises(KeyConflict):
        ledger.run("pay", {"to": "globex", "note": "monday"}, bank.append, **monday)
    ledger.resolve(only(ledger, UNKNOWN)[0].id, "failed", by="anna")
    assert pay("acme", 40, "second") == "paid second"


def test_a_failure_is_not_tried_again_beside_a_look_alike_in_doubt():
    endings = [fails(NoEffect("the account is empty")), LOST]
    ledger, pay, bank = payments(answer=lambda: endings.pop(0)() if endings else None, retry_failed=True)
    with pytest.raises(NoEffect):
        pay("acme", 40, "first")
    with pytest.raises(InDoubt):
        pay("acme", 40, "second")
    first, second = ledger.history(oldest_first=True)
    for attempt in (lambda: pay("acme", 40, "first"), lambda: ledger.execute(first.id, bank.append, retry_failed=True)):
        with pytest.raises(ApprovalRequired, match=f"it may repeat action {second.id}, whose outcome is unknown"):
            attempt()
    assert [event["event"] for event in ledger.events(first.id)] == ["proposed", "started", "failed", "held"]
    assert ledger.get(first.id).status == PENDING and ledger.get(first.id).expires_at is not None and len(bank) == 2
    ledger.resolve(second.id, "failed", by="anna")
    assert pay("acme", 40, "first") == "paid first" and ledger.events(first.id)[-3]["event"] == "released" and ledger.verify()[0]


def test_nobody_waits_for_ever():
    clock = Clock()
    ledger, pay, _, _, second = in_doubt_and_held(clock=clock, policy=Policy(default="allow", approval_ttl=3600))
    clock.now += 3601
    with pytest.raises(ActionRejected, match="no decision before the deadline"):
        pay("acme", 40, "second")
    assert ledger.get(second.id).status == EXPIRED


def test_the_policy_goes_first():
    """What is refused stays refused, and what needs a person anyway says why this one needs a closer look."""
    endings = [LOST]
    rules = [Rule("deny", "pay", when=lambda req: req.args["note"] == "never"), Rule("approve", "pay", when=lambda req: req.args["note"] == "please"), Rule("allow")]
    ledger, pay, bank = payments(policy=Policy(rules), answer=lambda: endings.pop(0)() if endings else None)
    with pytest.raises(InDoubt):
        pay("acme", 40, "first")
    with pytest.raises(ActionRejected):
        pay("acme", 40, "never")
    with pytest.raises(ApprovalRequired, match=r"rule 'approve pay'; it may repeat action .*, whose outcome is unknown"):
        pay("acme", 40, "please")
    ledger.resolve(ledger.history(oldest_first=True)[0].id, "failed", by="anna")
    with pytest.raises(ApprovalRequired):  # the rule still wants a person
        pay("acme", 40, "please")
    assert len(bank) == 1


@pytest.mark.parametrize("policy", [ALLOW, HOLD], ids=["a success holds nothing back", "a success holds repeats back"])
def test_a_tool_that_calls_itself_does_not_repeat_itself(policy):
    ledger, moves = Ledger(policy=policy), []

    @ledger.guard()
    def tidy(folder, deep=True):
        moves.append(folder)
        if folder == "a":
            tidy("a/b")
            ledger.run("tidy", {"folder": "a", "again": 1}, lambda act: moves.append("inner"))

    tidy("a")
    assert moves == ["a", "a/b", "inner"]


def test_a_request_waits_for_a_running_look_alike_and_then_goes_on(monkeypatch):
    """Two payments of the same sum at the same moment, without a key: one after the other, and no person is asked."""
    monkeypatch.setattr(module, "PATIENCE", 3600)
    started, answer, waited, results = threading.Event(), threading.Event(), [], []
    ledger = Ledger(policy=ALLOW)

    @ledger.guard(amount="amount")
    def pay(to, amount):
        started.set()
        assert answer.wait(60)
        return f"paid {to}"

    def first():
        results.append(pay("acme", 40))

    thread = threading.Thread(target=first)
    thread.start()
    assert started.wait(60)

    def sleep(seconds):  # the second request has found the first one running. Only now the bank answers
        waited.append(seconds)
        answer.set()
        thread.join(60)

    monkeypatch.setattr(module.time, "sleep", sleep)
    assert pay("globex", 40) == "paid globex" and results == ["paid acme"] and len(waited) == 1
    assert [action.status for action in ledger.history()] == [SUCCEEDED] * 2 and [e["event"] for e in ledger.events()].count("proposed") == 2


def test_a_request_that_waited_for_a_run_without_an_answer_needs_a_person(monkeypatch):
    monkeypatch.setattr(module, "PATIENCE", 3600)
    ledger, pay, bank = payments()
    with killed(ledger):
        pay("acme", 40, "first")

    def sleep(_):  # while the second request waits, the first worker turns out to be dead
        ledger.clock.now += 60

    monkeypatch.setattr(module.time, "sleep", sleep)
    with pytest.raises(ApprovalRequired, match="whose outcome is unknown"):
        pay("acme", 40, "second")
    assert bank == []


def test_what_was_asked_for_before_the_doubt_is_not_held():
    """Five deliveries, five payments of the same sum, all asked for while everything was in order."""
    ledger = Ledger(policy=ALLOW)
    for number in range(5):
        ledger.propose("pay", {"delivery": number}, amount=40, currency="EUR")
    results = ledger.drain({"pay": lambda act: LOST() if act.args["delivery"] == 1 else "paid"})
    assert [action.status for action, _ in results] == [SUCCEEDED, UNKNOWN, SUCCEEDED, SUCCEEDED, SUCCEEDED]
    assert ledger.propose("pay", {"delivery": 5}, amount=40, currency="EUR").status == PENDING


def test_the_first_action_in_doubt_is_named_also_when_the_clock_was_set_back():
    """Two payments were started and never heard of again. The order in which they were asked for counts, and not the time."""
    clock, about = Clock(), dict(amount=40, currency="EUR")
    ledger = Ledger(policy=ALLOW, clock=clock, lease=60)
    first = ledger.propose("pay", {"to": "acme", "note": "a"}, **about)
    clock.now -= 3600
    second = ledger.propose("pay", {"to": "acme", "note": "b"}, **about)
    for action in (first, second):
        with killed(ledger):
            ledger.execute(action.id, lambda act: "paid")
        clock.now += 40
    third = ledger.propose("pay", {"to": "acme", "note": "c"}, **about)  # the lease of the first one is over
    assert third.status == PENDING and f"action {first.id}, whose outcome is unknown" in third.reason


def test_a_failure_that_a_person_found_is_told_from_one_that_the_tool_reported():
    ledger, pay, _, first, second = in_doubt_and_held()
    ledger.resolve(first.id, "failed", by="anna")
    with pytest.raises(InvalidState):  # whoever names the action has to say that it may run again
        ledger.execute(first.id, lambda act: "paid")
    ledger.reject(second.id, by="anna")
    with pytest.raises(NoEffect):
        ledger.execute(first.id, lambda act: fails(NoEffect("the account is empty"))(), retry_failed=True)
    with pytest.raises(InvalidState, match="the account is empty"):
        pay("acme", 40, "first")
    assert ledger.get(first.id).status == FAILED


def test_a_person_sees_which_action_it_may_repeat(tmp_path, capsys):
    path = tmp_path / "ledger.db"
    ledger, pay, _ = payments(path)
    for note in ("first", "second"):
        with contextlib.suppress(InDoubt, ApprovalRequired):
            pay("acme", 40, note)
    first, second = ledger.history(oldest_first=True)
    assert f"may repeat {first.id}" in visual.report(ledger)
    ledger.close()
    assert main(["--db", str(path), "--json", "show", second.id]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["reason"] == f"it may repeat action {first.id}, whose outcome is unknown" and shown["events"][0]["data"]["looks_like"] == first.id
    assert main(["--db", str(path), "show", second.id]) == 0
    assert f"proposed         agent: may repeat {first.id}\n" in capsys.readouterr().out


# ---------------------------------------------------------------------------------------------- after a success

def held_back(path=":memory:", policy=HOLD, **about):
    """One payment is done, and the policy holds repeats back for an hour."""
    ledger, pay, bank = payments(path, policy, lambda: None, Clock(), **about)
    assert pay("acme", 40, "first") == "paid first"
    return ledger, pay, bank, ledger.history()[0]


def test_a_success_holds_repeats_back_only_when_the_policy_says_so():
    assert Policy().hold_repeats_within == 0
    _, pay, bank, _ = held_back(policy=ALLOW)
    assert pay("acme", 40, "second") == "paid second" and len(bank) == 2

    ledger, pay, bank, first = held_back()
    for number in range(100):
        with pytest.raises(ApprovalRequired, match=f"it may repeat action {first.id}, which has been done"):
            pay("acme", 40, f"try {number}")
    assert pay("acme", 40, "first") == "paid first"  # the same request has its result
    assert bank == [("acme", 40, "first")] and len(only(ledger, PENDING)) == 100 and ledger.verify()[0]


@pytest.mark.parametrize(("seconds", "asks"), [(0, True), (HOUR - 1, True), (HOUR, False), (-HOUR, True)])
def test_the_time_begins_with_the_end_of_the_run(seconds, asks):
    """A clock that was set back does not open the door: then a person is asked."""
    ledger, pay, bank = payments(policy=HOLD, answer=lambda: setattr(ledger.clock, "now", ledger.clock.now + 50))
    begun = ledger.clock.now
    pay("acme", 40, "first")
    assert ledger.history()[0].finished_at == begun + 50
    ledger.clock.now = begun + 50 + seconds
    third = ledger.propose("pay", {"to": "acme", "note": "third"}, **MORE)
    assert third.status == (PENDING if asks else APPROVED) and len(ledger.events(third.id)) == 1
    with contextlib.suppress(ApprovalRequired):
        pay("acme", 40, "second")
    assert len(bank) == (1 if asks else 2)


MORE = dict(amount=40, currency="EUR")
AFTER_A_SUCCESS = [  # what was done, what is asked for, and whether a person is asked
    (dict(to="acme", note="a", **MORE), dict(to="acme", note="b", **MORE), True),
    (dict(to="acme", note="a", **MORE), dict(to="globex", note="b", **MORE), False),  # the same sum for somebody else
    (dict(to="acme", note="a", **MORE), dict(to="globex", note="a", **MORE), True),
    (dict(to="acme", note="", cc=None, **MORE), dict(to="globex", note="", cc=None, **MORE), False),
    (dict(to="acme", **MORE), dict(to="acme", note="b", amount="40.00", currency=" eur "), True),
    (dict(to="acme", **MORE), dict(to="acme", note="b", amount=40), True),  # the currency is missing
    (dict(to="acme", **MORE), dict(to="acme", note="b", amount=41, currency="EUR"), False),
    (dict(to="acme", **MORE), dict(to="acme", note="b", amount=40, currency="USD"), False),
    # An argument that only says the amount or the currency again is not one more.
    (dict(to="acme", sum="40.00", unit="eur", **MORE), dict(to="globex", sum="40.00", unit="eur", **MORE), False),
    (dict(to="acme", sum=40, **MORE), dict(to="acme", sum=40, note="b", **MORE), True),
    (dict(order={"to": "acme", "sum": 40}, **MORE), dict(order={"to": "globex", "sum": 40}, **MORE), False),
    (dict(order={"to": "acme", "sum": 40}, **MORE), dict(order={"to": "acme", "sum": 40, "note": "b"}, **MORE), True),
    (dict(to="acme", part=3, **MORE), dict(to="globex", part=3, **MORE), True),
    # A date or a yes says nothing about whom a payment is for. Everything else might.
    *((dict(to="acme", when=when, express=True, **MORE), dict(to="globex", when=when, express=True, **MORE), False)
      for when in ("2027-01-04", "2027-01-04T12:00:00.5+01:00", "2027/1/4", "4.1.2027", "01/04/2027 12:00", date(2027, 1, 4), datetime(2027, 1, 4, 12))),
    *((dict(to="acme", about=about, **MORE), dict(to="globex", about=about, **MORE), True)
      for about in ("2027-01-04 rent", "INV-2027-01-04", "10.0.0.1", "555-1234", "2027-01", 20270104)),
    (dict(to="acme", when="2027-01-04", **MORE), dict(to="acme", when="2027-01-05", **MORE), True),
    (dict(when="2027-01-04", note="a"), dict(when="2027-01-04", note="b"), True),  # without an amount it may be all that there is
    (dict(to="acme", **MORE), dict(to="acme", note="b"), True),  # the amount is missing, so one argument is enough
    (dict(to="acme", note="a"), dict(to="globex", note="b", **MORE), False),
    *((first, second, asks) for first, second, asks in WITHOUT_AMOUNT if asks is not None)]


@pytest.mark.parametrize("way", ["run", "propose", "execute"])
@pytest.mark.parametrize(("first", "second", "asks"), AFTER_A_SUCCESS)
def test_what_looks_like_a_repetition_of_something_done(first, second, asks, way):
    """Same tool, same amount and currency, and one more argument in common. Where an amount is missing: one argument."""
    ledger, done = Ledger(policy=HOLD), []

    def about(request):
        facts = {name: request[name] for name in ("amount", "currency") if name in request}
        return ("act", {name: value for name, value in request.items() if name not in facts}), {"agent": f"agent {len(done)}", **facts}

    def ask(request):
        (action, args), facts = about(request)
        return ledger.propose(action, args, **facts)

    if way == "execute":  # both were allowed before one of them ran
        earlier, later = ask(first), ask(second)
        ledger.execute(earlier.id, done.append)
        with contextlib.suppress(ApprovalRequired):
            ledger.execute(later.id, done.append)
    else:
        ledger.execute(ask(first).id, done.append)
        if way == "run":
            (action, args), facts = about(second)
            with contextlib.suppress(ApprovalRequired):
                ledger.run(action, args, done.append, **facts)
        elif ask(second).status == APPROVED:
            done.append("it would run")
    assert len(done) == (1 if asks else 2)


def test_what_a_guarded_tool_has_in_common_with_itself():
    """guard() knows which arguments hold the amount and the currency, and which ones were left at their default."""
    ledger, bank = Ledger(policy=HOLD), []

    @ledger.guard(amount="total", currency="unit")
    def pay(to, total, unit="EUR", amount=1, way="transfer", **more):
        bank.append(to)

    @ledger.guard("pay", amount=lambda v: v["bill"]["sum"])
    def settle(to, bill, **more):
        bank.append(to)

    pay("acme", 40)
    pay("globex", 40, unit="EUR", way="transfer")  # a default that is given on purpose says nothing either
    pay("initech", 40, amount=7, way="card", lang="en")
    for about in (dict(amount=7), dict(way="card"), dict(lang="en")):  # here "amount" is the number of pieces
        with pytest.raises(ApprovalRequired):
            pay("umbrella", 40, **about)
    settle("umbrella", {"sum": 40, "no": 1}, lang="de")
    with pytest.raises(ApprovalRequired):
        settle("hooli", {"sum": 40, "no": 1})
    settle("hooli", {"sum": 40, "no": 2})
    assert bank == ["acme", "globex", "initech", "umbrella", "hooli"]
    for customer, total in ((70, 70), ("EUR", 80)):  # a number of a customer, and an account, and not the sum or the currency again
        pay(customer, total, way="card")
        with pytest.raises(ApprovalRequired):
            pay(customer, total, way="cash")


def test_a_tool_that_collects_its_arguments_is_compared_by_each_of_them():
    ledger = Ledger(policy=HOLD)

    @ledger.guard(amount="amount", currency="unit", key="no", must_match="*")
    def pay(**order):
        return f"paid {order['to']}"

    for name in ("acme", "globex"):  # they have only the sum in common
        assert pay(to=name, amount=40, unit="EUR", note=name) == f"paid {name}"
    with pytest.raises(ApprovalRequired):
        pay(to="acme", amount=40, unit="EUR", note="again")
    pay(to="initech", amount=40, unit="EUR", no="INV-1")
    with pytest.raises(KeyConflict) as conflict:
        pay(to="hooli", amount=40, unit="EUR", no="INV-1")
    assert conflict.value.differences == {"to": ("initech", "hooli")}


def test_two_keys_are_told_apart_after_a_success_as_well():
    ledger, _, bank, first = held_back()
    with pytest.raises(ApprovalRequired, match=first.id):  # one key alone tells nothing apart
        ledger.run("pay", {"to": "acme", "part": 1}, bank.append, **MORE, key="part 1")
    ledger.clock.now += HOUR
    for part in (2, 3):
        ledger.run("pay", {"to": "acme", "part": part}, lambda act: bank.append(act.args["part"]), **MORE, key=f"part {part}")
    assert bank == [("acme", 40, "first"), 2, 3]


def test_waiting_does_not_make_it_another_request():
    """It counts when the request was made, however often and however late somebody asks again."""
    ledger, pay, bank, first = held_back()
    with pytest.raises(ApprovalRequired):
        pay("acme", 40, "second")
    second = only(ledger, PENDING)[0]
    for _ in range(3):
        ledger.clock.now += HOUR
        for attempt in (lambda: pay("acme", 40, "second"), lambda: ledger.execute(second.id, bank.append)):
            with pytest.raises(ApprovalRequired, match=f"action {first.id}, which has been done"):
                attempt()
    assert len(bank) == 1 and [event["event"] for event in ledger.events(second.id)] == ["proposed"]
    assert pay("acme", 40, "third") == "paid third"  # asked for when the hour was over
    ledger.approve(second.id, by="anna")
    assert pay("acme", 40, "second") == "paid second"  # a person wants it, whatever was done since


def test_requests_that_were_all_allowed_before_the_first_one_ran():
    """Ten requests for one payment, each in its own words. The ledger looks again before each of them runs."""
    ledger = Ledger(policy=Policy(default="allow", budgets=[Budget(1000, currency="EUR")], hold_repeats_within=HOUR), clock=Clock())
    asked = [ledger.propose("pay", {"to": "acme", "note": number}, **MORE) for number in range(10)]
    assert {action.status for action in asked} == {APPROVED} and ledger.budgets()[0]["reserved"] == "400"
    first, second, *others = asked
    assert ledger.execute(first.id, lambda act: "paid") == "paid"
    for _ in range(3):
        with pytest.raises(ApprovalRequired, match=f"it may repeat action {first.id}, which has been done"):
            ledger.execute(second.id, lambda act: "paid")
    held = ledger.get(second.id)
    assert (held.status, held.decided_by, held.budget_state, held.expires_at) == (PENDING, None, "released", ledger.clock.now + 24 * HOUR)
    assert [event["event"] for event in ledger.events(second.id)] == ["proposed", "held"]
    results = ledger.drain({"pay": lambda act: "paid"})
    assert [action.id for action, _ in results] == [action.id for action in others] and {type(answer) for _, answer in results} == {ApprovalRequired}
    assert ledger.budgets()[0]["spent"] == "40" and ledger.budgets()[0]["reserved"] == "0" and ledger.verify()[0]


def test_an_answer_that_is_lost_stops_those_that_were_allowed_before():
    endings = [LOST]
    ledger, bank = Ledger(policy=HOLD, clock=Clock()), []

    def pay(action):
        bank.append(action.args["note"])
        if endings:
            endings.pop()()

    asked = [ledger.propose("pay", {"to": "acme", "note": number}, **MORE) for number in range(4)]
    results = [answer for _, answer in ledger.drain({"pay": pay})]
    assert [type(answer) for answer in results] == [InDoubt] + [ApprovalRequired] * 3 and bank == [0]
    assert all(f"action {asked[0].id}, whose outcome is unknown" in str(answer) for answer in results[1:])
    ledger.resolve(asked[0].id, "failed", by="anna")
    ledger.execute(asked[1].id, pay)  # the first one did not happen, so one of the others may
    assert [event["event"] for event in ledger.events(asked[1].id)] == ["proposed", "held", "released", "started", "succeeded"]
    for action in asked[2:]:
        with pytest.raises(ApprovalRequired, match=f"action {asked[1].id}, which has been done"):
            ledger.execute(action.id, pay)
    with pytest.raises(ApprovalRequired, match=f"action {asked[1].id}, which has been done"):
        ledger.execute(asked[0].id, pay, retry_failed=True)
    assert bank == [0, 1]


def test_a_request_that_was_allowed_before_takes_nobody_s_place():
    """The first payment did not happen, so the second one runs, although the others are still allowed as well."""
    ledger = Ledger(policy=HOLD, clock=Clock())
    first, second, *_ = [ledger.propose("pay", {"to": "acme", "note": number}, **MORE) for number in range(4)]
    with pytest.raises(InDoubt):
        ledger.execute(first.id, lambda act: LOST())
    with pytest.raises(ApprovalRequired, match=f"action {first.id}, whose outcome is unknown"):
        ledger.execute(second.id, lambda act: "paid")
    ledger.resolve(first.id, "failed", by="anna")
    assert ledger.execute(second.id, lambda act: "paid") == "paid"
    assert [type(answer) for _, answer in ledger.drain({"pay": lambda act: "paid"})] == [ApprovalRequired] * 2


def test_the_yes_of_a_person_ends_when_the_ledger_has_decided_anew():
    """Anna said yes, but the card was declined. Then the payment had to wait for another one, which did not happen either,
    and the ledger let it go. So it is the ledger again that looks before the start."""
    ledger, _, bank, _ = held_back()
    mine, other = (ledger.propose("pay", {"to": "acme", "note": note}, **MORE) for note in ("mine", "other"))
    for action, end, error in ((mine, fails(NoEffect("the card was declined")), NoEffect), (other, LOST, InDoubt)):
        ledger.approve(action.id, by="anna")
        with pytest.raises(error):
            ledger.execute(action.id, lambda act, end=end: end())
    with pytest.raises(ApprovalRequired, match=f"action {other.id}, whose outcome is unknown"):
        ledger.execute(mine.id, bank.append, retry_failed=True)
    ledger.resolve(other.id, "failed", by="anna")
    assert ledger.propose("pay", {"to": "acme", "note": "mine"}, **MORE).status == APPROVED
    last = ledger.propose("pay", {"to": "acme", "note": "last"}, **MORE)
    ledger.approve(last.id, by="anna")
    ledger.execute(last.id, lambda act: "paid")
    with pytest.raises(ApprovalRequired, match=f"action {last.id}, which has been done"):
        ledger.execute(mine.id, bank.append)
    assert len(bank) == 1


def test_equal_payments_to_others_go_out_after_each_other():
    ledger = Ledger(policy=HOLD)
    for name in ("acme", "globex", "initech"):
        ledger.propose("pay", {"to": name}, **MORE)
    assert [answer for _, answer in ledger.drain({"pay": lambda act: f"paid {act.args['to']}"})] == ["paid acme", "paid globex", "paid initech"]


@pytest.mark.parametrize("by", ["anna", "policy"])  # somebody may be called like that
def test_what_a_person_has_approved_runs(by):
    ledger, pay, bank, _ = held_back(policy=Policy([Rule("approve", agent="intern"), Rule("allow")], hold_repeats_within=HOUR))
    waits = ledger.propose("pay", {"to": "acme", "note": "second"}, agent="intern", **MORE)
    assert waits.status == PENDING and waits.reason.startswith("rule 'approve *'; it may repeat action ") and waits.reason.endswith("which has been done")
    ledger.approve(waits.id, by=by)
    with pytest.raises(ApprovalRequired):
        pay("acme", 40, "third")
    ledger.approve(only(ledger, PENDING)[0].id, by=by)
    assert pay("acme", 40, "third") == "paid third"
    assert [type(answer) for _, answer in ledger.drain({"pay": lambda act: bank.append("second")})] == [type(None)]
    assert bank == [("acme", 40, "first"), ("acme", 40, "third"), "second"]


def test_a_failure_is_not_tried_again_when_a_repetition_has_been_done():
    """The card is declined. The agent asks in other words, this time it works, and then it tries the first request again."""
    for policy, paid in ((ALLOW, 2), (HOLD, 1)):
        endings = [fails(NoEffect("the card was declined"))]
        ledger, pay, bank = payments(policy=policy, answer=lambda endings=endings: endings.pop()() if endings else None, retry_failed=True)
        with pytest.raises(NoEffect):
            pay("acme", 40, "first")
        bank.clear()
        pay("acme", 40, "second")
        with contextlib.suppress(ApprovalRequired):
            pay("acme", 40, "first")
        assert len(bank) == paid
    first, second = ledger.history(oldest_first=True)
    assert first.status == PENDING and first.reason == f"it may repeat action {second.id}, which has been done"


@pytest.mark.parametrize(("ending", "since"), [("declined", "done"), ("declined", "done, as a person found out"), ("lost", "")])
def test_a_person_who_said_yes_is_not_asked_again_about_what_was_done_before(ending, since):
    ledger, pay, bank, _ = held_back(retry_failed=True)
    with pytest.raises(ApprovalRequired):
        pay("acme", 40, "second")
    second = only(ledger, PENDING)[0]
    ledger.approve(second.id, by="anna")
    with pytest.raises((NoEffect, InDoubt)):
        ledger.execute(second.id, lambda act: fails(NoEffect("the card was declined"))() if ending == "declined" else LOST())
    if ending == "lost":
        ledger.resolve(second.id, "failed", by="anna")
    if since:  # but a payment that was made since is something else
        ledger.approve(ledger.propose("pay", {"to": "acme", "note": "third"}, **MORE).id, by="anna")
        third = ledger.drain({"pay": lambda act: "paid" if since == "done" else LOST()})[0][0]
        if third.status == UNKNOWN:
            ledger.resolve(third.id, "succeeded", by="anna")
        with pytest.raises(ApprovalRequired, match=f"action {third.id}, which has been done"):
            pay("acme", 40, "second")
        ledger.approve(second.id, by="anna")
    assert pay("acme", 40, "second") == "paid second" and bank == [("acme", 40, "first"), ("acme", 40, "second")]


@pytest.mark.parametrize("third_is", ["done", "in doubt"])
@pytest.mark.parametrize("declined", [True, False])
def test_a_failure_uses_up_the_yes_of_a_person(declined, third_is):
    """Anna has said yes to the second one, and its answer is lost. Then she says yes to a third one. The bank recognises a key,
    so the second one may run again. But not when it had failed before: her yes was for the run that failed."""
    done, failed = lambda: None, fails(NoEffect("the card was declined"))
    endings = [done, *[failed] * declined, LOST, done if third_is == "done" else LOST, done]
    ledger, pay, bank = payments(policy=HOLD, answer=lambda: endings.pop(0)(), idempotent=True, retry_failed=True)
    pay("acme", 40, "first")
    with pytest.raises(ApprovalRequired):
        pay("acme", 40, "second")
    ledger.approve(only(ledger, PENDING)[0].id, by="anna")
    if declined:
        with pytest.raises(NoEffect):
            pay("acme", 40, "second")
    with pytest.raises(InDoubt):
        pay("acme", 40, "second")
    with pytest.raises(ApprovalRequired):
        pay("acme", 40, "third")
    third = only(ledger, PENDING)[0]
    ledger.approve(third.id, by="anna")
    with contextlib.suppress(InDoubt):
        pay("acme", 40, "third")
    assert ledger.get(third.id).status == (SUCCEEDED if third_is == "done" else UNKNOWN)
    bank.clear()
    if declined:
        with pytest.raises(InDoubt, match=f"it may repeat action {third.id}, "):
            pay("acme", 40, "second")
    else:
        assert pay("acme", 40, "second") == "paid second"
    assert len(bank) == (0 if declined else 1) and ledger.verify()[0]


def test_a_payment_in_doubt_is_not_repeated_when_another_one_has_been_done():
    """The bank recognises a key, so the payment may be tried again. But a person has looked, and has approved its look-alike."""
    for policy, paid in ((ALLOW, ["second", "first"]), (HOLD, ["second"])):
        endings = [LOST]
        ledger, pay, bank = payments(policy=policy, answer=lambda endings=endings: endings.pop()() if endings else None, idempotent=True)
        for note in ("first", "second"):
            with pytest.raises((InDoubt, ApprovalRequired)):
                pay("acme", 40, note)
        bank.clear()
        first, second = ledger.history(oldest_first=True)
        ledger.approve(second.id, by="anna")
        pay("acme", 40, "second")
        with contextlib.suppress(InDoubt):
            pay("acme", 40, "first")
        assert [note for _, _, note in bank] == paid
    with pytest.raises(InDoubt, match=rf"the connection broke .*; it may repeat action {second.id}, which has been done\). Do not repeat it"):
        pay("acme", 40, "first")
    ledger.resolve(first.id, "failed", by="anna")
    with pytest.raises(ApprovalRequired, match=f"action {second.id}, which has been done"):
        pay("acme", 40, "first")
    assert ledger.verify()[0]


def test_a_request_that_waited_for_a_run_is_held_when_that_was_a_success(monkeypatch):
    monkeypatch.setattr(module, "PATIENCE", HOUR)
    ledger, pay, bank = payments(policy=HOLD, answer=lambda: None)
    with killed(ledger):
        pay("acme", 40, "first")
    first = ledger.history()[0]
    monkeypatch.setattr(module.time, "sleep", lambda _: ledger._tell(first, SUCCEEDED, None, '"paid"'))  # meanwhile it comes to its end
    with pytest.raises(ApprovalRequired, match=f"action {first.id}, which has been done"):
        pay("acme", 40, "second")
    assert bank == []


def test_the_option_is_kept_with_the_policy(place, tmp_path, capsys):
    """After a restart, for every program that opens the ledger without a policy, and when it comes from the command line."""
    held_back(place)[0].close()
    ledger, pay, bank = payments(place, None, lambda: None)
    assert ledger.policy.hold_repeats_within == HOUR
    with pytest.raises(ApprovalRequired, match="which has been done"):
        pay("acme", 40, "second")
    ledger.close()
    assert Policy.from_dict(HOLD.to_dict()) == HOLD and Policy.from_dict({}).hold_repeats_within == 0

    file = tmp_path / "policy.json"
    for seconds, paid in ((0, 1), (HOUR, 0)):
        file.write_text(json.dumps({"default": "allow", "hold_repeats_within": seconds}), encoding="utf-8")
        assert main(["--db", place, "set-policy", str(file)]) == 0
        ledger, pay, bank = payments(place, None, lambda: None)
        with contextlib.suppress(ApprovalRequired):
            pay("acme", 40, f"after {seconds}")
        assert len(bank) == paid
        ledger.close()
    file.write_text('{"hold_repeats_within": "1h"}', encoding="utf-8")
    capsys.readouterr()
    assert main(["--db", place, "set-policy", str(file)]) == 2
    assert "hold_repeats_within must be a number of seconds, got '1h'" in capsys.readouterr().err


def _pay_in_own_words(place, number, allowed, start, results):
    """One of several processes that all ask for the same payment, or that run what was allowed before."""
    try:
        with Ledger(place) as ledger:
            start.wait(60)
            try:
                if allowed:
                    ledger.execute(allowed[number], lambda act: "paid")
                else:
                    ledger.run("pay", {"to": "acme", "note": number}, lambda act: "paid", **MORE)
                results.put("paid")
            except ApprovalRequired:
                results.put("held")
    except BaseException as error:
        results.put(repr(error))


@pytest.mark.parametrize("before", [False, True], ids=["asked for at the same moment", "all allowed before"])
def test_processes_with_words_of_their_own_pay_once(place, before):
    with Ledger(place, HOLD) as ledger:
        allowed = [ledger.propose("pay", {"to": "acme", "note": number}, **MORE).id for number in range(4)] if before else []
    context = multiprocessing.get_context("spawn")
    start, results = context.Barrier(4), context.Queue()
    workers = [context.Process(target=_pay_in_own_words, args=(place, number, allowed, start, results)) for number in range(4)]
    for worker in workers:
        worker.start()
    assert sorted(results.get(timeout=120) for _ in workers) == ["held", "held", "held", "paid"]
    for worker in workers:
        worker.join()
    with Ledger(place) as ledger:
        assert len(only(ledger, SUCCEEDED)) == 1 and len(only(ledger, PENDING)) == 3 and ledger.verify()[0]


class Life:
    """A random life of a ledger that holds repeats back. Before the bank pays, it looks whether the ledger should have asked.
    It writes down what is ``wrong``: for the ledger an error in a tool would be one more unknown outcome."""

    def __init__(self, place, seed, back):
        self.place, self.rng, self.back, self.clock, self.ending = place, random.Random(seed), back, Clock(), ""
        self.ledger, self.paid, self.wrong = Ledger(place, HOLD, clock=self.clock, lease=60), set(), []

    def like(self, one, other):
        """Said in another way than in the library: the same sum and one more word in common, unless both have a key."""
        keys = [self.ledger.events(action.id)[0]["data"].get("own_key", False) for action in (one, other)]
        words = {*one.args.items()} & {*other.args.items()} - {("note", "")}
        return one.id != other.id and one.amount == other.amount and not all(keys), bool(words)

    def bank(self, action):
        events = self.ledger.events()
        mine = [event for event in events if event["action_id"] == action.id]
        yes = max((event["seq"] for event in mine if event["event"] == "approved"), default=0)
        wanted = yes and all(event["status"] != FAILED for event in mine if event["seq"] > yes)  # a person has allowed this run
        for other in self.ledger.history(limit=-1):
            same_sum, closely = self.like(action, other)
            if same_sum and other.status in (UNKNOWN, EXECUTING) and not wanted:
                self.wrong.append((action, "may repeat one in doubt", other))
            if same_sum and closely and other.status == SUCCEEDED and other.finished_at > action.created_at - HOUR:
                done = next(event["seq"] for event in reversed(events) if event["action_id"] == other.id and event["event"] in ("succeeded", "resolved"))
                if not wanted and yes < done:
                    self.wrong.append((action, "repeats one that was done", other))
        self.ending = self.rng.choice(["paid"] * 4 + ["declined", "declined", "lost", "lost before", "lost before", "killed"])
        self.clock.now += self.rng.choice([1, 30])
        if self.ending == "declined":
            raise NoEffect("the card was declined")
        if self.ending != "lost before":
            self.paid.add(action.id)
        if self.ending != "paid":
            raise TimeoutError("no answer")

    def step(self):
        def one(*states):
            found = [action for action in self.ledger.history(limit=-1) if action.status in states]
            return self.rng.choice(found) if found else None

        act = self.rng.choice(["propose"] * 5 + ["run"] * 2 + ["start"] * 4 + ["ask again", "settle", "settle", "drain", "approve", "reject", "time", "time", "restart"])
        if act in ("propose", "run"):
            ask = dict(args={"to": self.rng.choice(["acme", "globex"]), "note": self.rng.choice(["", *"abcdefgh"])}, amount=self.rng.choice([10, 20, 30, 40]),
                       agent=self.rng.choice(["ann", "bob"]), key=self.rng.choice([None, None, None, f"k{self.rng.randrange(20)}"]),
                       idempotent=self.rng.random() < 0.4)
            self.ledger.propose("pay", **ask) if act == "propose" else self.ledger.run("pay", executor=self.bank, retry_failed=True, **ask)
        elif act == "drain":
            self.ledger.drain({"pay": self.bank})
        elif act == "time":
            self.clock.now += self.rng.choice([60, 1000, HOUR, 2 * HOUR]) * (-1 if self.back and self.rng.random() < 0.4 else 1)
        elif act == "restart":
            self.ledger.close()
            self.ledger = Ledger(self.place, clock=self.clock, lease=60)
        elif act == "ask again":
            for action in only(self.ledger, PENDING):
                with contextlib.suppress(ApprovalRequired, InDoubt, NoEffect):
                    self.ledger.execute(action.id, self.bank)
        elif act == "start" and (action := one(APPROVED, FAILED, EXECUTING, UNKNOWN)):
            self.ledger.execute(action.id, self.bank, retry_failed=True)
        elif act == "approve" and (action := one(PENDING)):
            self.ledger.approve(action.id, by="anna")
        elif act == "reject" and (action := one(PENDING, APPROVED)):
            self.ledger.reject(action.id, by="anna")
        elif act == "settle" and (action := one(UNKNOWN)):
            self.ledger.resolve(action.id, "succeeded" if action.id in self.paid else "failed", by="anna")


@pytest.mark.parametrize("back", [False, True], ids=["the clock goes on", "the clock is also set back"])
def test_nothing_done_is_repeated_without_a_person_in_any_order_of_events(kept_in, tmp_path, back):
    happened, finish = Counter(), Ledger._finish
    for seed in range(8):
        life = Life(kept_in(tmp_path / f"{seed}.db"), seed, back)

        def unless_killed(ledger, run, outcome, error, result=None, life=life):
            if life.ending == "killed":
                raise OSError("a dead process writes nothing")
            return finish(ledger, run, outcome, error, result)

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(Ledger, "_finish", unless_killed)
            for _ in range(150):
                with contextlib.suppress(LedgerError, NoEffect):
                    life.step()
        happened.update(event["event"] for event in life.ledger.events())
        assert life.wrong == [] and life.ledger.verify()[0]
        life.ledger.close()
    assert {*happened} >= {"held", "released", "approved", "rejected", "succeeded", "failed", "resolved", "interrupted"} and happened["succeeded"] > 50
