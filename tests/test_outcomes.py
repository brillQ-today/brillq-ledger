"""How a run ends: an exception says nothing about whether the action took effect, unless it is declared to."""

import contextlib
import pickle
import sqlite3
import threading
import time
import types

import pytest
from test_key_conflicts import Clock, fails, killed

from brillq_ledger import (
    APPROVED,
    EXECUTING,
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
    NotRecorded,
    OutcomeUnknown,
    Policy,
    Rule,
)

POLICY = Policy([Rule("allow")], [Budget(100, currency="EUR", period="total")])


class CardDeclined(Exception):
    pass


def start(ledger, way, tool, **about):
    """The same payment, started in one of the four ways that the library knows."""
    if way == "guard":
        return ledger.guard("pay", amount="amount", currency="EUR", **about)(lambda to, amount: tool(None))("acme", 40)
    if way == "run":
        return ledger.run("pay", {"to": "acme", "amount": 40}, tool, amount=40, currency="EUR", **about)
    action = ledger.propose("pay", {"to": "acme", "amount": 40}, amount=40, currency="EUR")
    if way == "execute":
        return ledger.execute(action.id, tool, **about)
    (_, result), = ledger.drain({"pay": tool}, **about)
    if isinstance(result, Exception):
        raise result
    return result


WAYS = ["guard", "run", "execute", "drain"]


@pytest.mark.parametrize("error", [ConnectionError("reset by the other side"), TimeoutError("no answer in 60 s"), ValueError("no JSON"), KeyError("id"),
                                   CardDeclined("declined"), OutcomeUnknown("HTTP 502")], ids=lambda error: type(error).__name__)
@pytest.mark.parametrize("way", WAYS)
def test_any_exception_leaves_the_action_in_doubt(way, error):
    ledger, calls = Ledger(policy=POLICY), []

    def tool(_):
        calls.append(1)
        raise error

    with pytest.raises(InDoubt, match=r"may or may not have taken effect .* Do not repeat it in any form\. Tell the user") as doubt:
        start(ledger, way, tool)
    action, = ledger.history()
    assert doubt.value.__cause__ is error and doubt.value.action == action and str(error) in str(doubt.value)
    assert (action.status, action.budget_state) == (UNKNOWN, "reserved") and ledger.budgets()[0]["left"] == "60"
    for again in ("guard", "run", "execute"):
        with pytest.raises(InDoubt):
            start(ledger, again, tool, retry_failed=True)
    with pytest.raises(InDoubt):
        ledger.execute(action.id, tool)
    assert len(calls) == 1 and ledger.verify()[0]


@pytest.mark.parametrize(("error", "declared"), [
    (NoEffect("no such account"), {}), (CardDeclined("declined"), {"no_effect": CardDeclined}),
    (CardDeclined("declined"), {"no_effect": (KeyError, CardDeclined)}), (ConnectionRefusedError("closed"), {"no_effect": [ConnectionError]}),
])
@pytest.mark.parametrize("way", WAYS)
def test_an_exception_that_says_so_means_that_nothing_happened(way, error, declared):
    ledger, calls = Ledger(policy=POLICY), []

    def tool(_):
        calls.append(1)
        if len(calls) < 3:
            raise error
        return "paid"

    with pytest.raises(type(error), match=str(error)):
        start(ledger, way, tool, **declared)
    action, = ledger.history()
    assert (action.status, action.budget_state) == (FAILED, "released") and str(error) in action.error and ledger.budgets()[0]["left"] == "100"
    with pytest.raises(InvalidState, match=str(error)):  # the same call does not knock on a closed door
        ledger.execute(action.id, tool, **declared)
    with pytest.raises(type(error)):
        ledger.execute(action.id, tool, retry_failed=True, **declared)
    assert ledger.execute(action.id, tool, retry_failed=True, **declared) == "paid"
    assert len(calls) == 3 and ledger.budgets()[0]["spent"] == "40" and ledger.verify()[0]


def test_the_word_for_doubt_is_stronger_than_a_declaration():
    """A tool whose every exception means "nothing happened" can still say that it does not know, also through a tool inside."""
    ledger = Ledger(policy=POLICY)

    @ledger.guard(key="order")
    def pay(order):
        raise TimeoutError("no answer")

    def order(act):
        pay(act.args["order"])

    for number, tool in ((1, fails(OutcomeUnknown("HTTP 502"))), (2, None)):
        with pytest.raises(InDoubt):
            ledger.run("order", {"order": number}, order if tool is None else lambda act, tool=tool: tool(), key=str(number), no_effect=Exception)
    assert [(action.action, action.status) for action in ledger.history(oldest_first=True)] == [("order", UNKNOWN), ("order", UNKNOWN), ("pay", UNKNOWN)]


def test_a_tool_inside_another_one_that_has_to_wait():
    """The outer tool may have done something before, so its outcome is open too, unless it says otherwise."""
    ledger = Ledger(policy=Policy([Rule("approve", "pay"), Rule("allow")]))
    pay = ledger.guard("pay", key="order")(lambda order: "paid")
    with pytest.raises(InDoubt):
        ledger.guard("order", key="order")(lambda order: pay(order))(1)
    with pytest.raises(ApprovalRequired):
        ledger.guard("order", key="order", no_effect=ApprovalRequired)(lambda order: pay(order))(2)
    assert [action.status for action in ledger.history(oldest_first=True) if action.action == "order"] == [UNKNOWN, FAILED]


@pytest.mark.parametrize("wrong", [KeyboardInterrupt, "CardDeclined", CardDeclined("declined"), (ValueError, int), 5])
def test_only_exceptions_can_mean_that_nothing_happened(wrong):
    ledger = Ledger(policy=POLICY)
    action = ledger.propose("pay")
    for attempt in (lambda: ledger.guard(no_effect=wrong), lambda: ledger.run("pay", {}, lambda act: "paid", no_effect=wrong),
                    lambda: ledger.execute(action.id, lambda act: "paid", no_effect=wrong)):
        with pytest.raises(TypeError, match=r"no_effect names exceptions|not iterable"):
            attempt()
    assert ledger.get(action.id).attempts == 0 and len(ledger.history()) == 1


@pytest.mark.parametrize("stop", [KeyboardInterrupt(), SystemExit(1), "killed"], ids=["Ctrl+C", "exit", "killed"])
def test_a_program_that_is_stopped_leaves_the_same_question_however_it_is_stopped(stop):
    clock = Clock()
    ledger = Ledger(policy=POLICY, clock=clock)
    with killed(ledger) if stop == "killed" else pytest.raises(type(stop)):
        start(ledger, "guard", lambda _: fails(stop)())
    with pytest.raises(InDoubt):
        start(ledger, "guard", lambda _: "paid")
    clock.now += ledger.lease
    ledger.recover()
    action, = ledger.history()
    assert (action.status, action.budget_state, action.attempts) == (UNKNOWN, "reserved", 1)
    with pytest.raises(InDoubt):
        start(ledger, "guard", lambda _: "paid", no_effect=Exception, retry_failed=True)
    assert len(ledger.history()) == 1 and ledger.verify()[0]


def test_what_cannot_be_called_is_refused_before_the_action_starts():
    ledger = Ledger(policy=POLICY)
    action = ledger.propose("pay")
    for executor in (lambda: "paid", lambda act, bank: "paid"):
        for attempt in (lambda executor=executor: ledger.execute(action.id, executor), lambda executor=executor: ledger.run("pay", {}, executor)):
            with pytest.raises(TypeError, match="an executor is called with one argument, the action"):
                attempt()
    tool = ledger.guard("send")(lambda to: "sent")
    with pytest.raises(TypeError, match="missing a required argument: 'to'"):
        tool()
    assert ledger.get(action.id).status == APPROVED and len(ledger.history()) == 1
    assert ledger.execute(action.id, str).startswith("Action(")  # a built-in does not always say what it takes


# ---------------------------------------------------------------------------------------------- a run that ends late

def late_run(meanwhile):
    """A payment that is still running after its lease. ``meanwhile`` is what happens before it ends."""
    clock = Clock()
    ledger = Ledger(policy=POLICY, clock=clock, lease=60)
    action = ledger.propose("pay", amount=40, currency="EUR")

    def slow(ending):
        def tool(act):
            clock.now += 60
            ledger.recover()
            meanwhile(ledger, action.id)
            return ending()
        return tool

    return ledger, action.id, slow


def resolved(outcome):
    return lambda ledger, action: ledger.resolve(action, outcome, by="anna", result="seen on the statement" if outcome == "succeeded" else None)


def run_again(ending, dead=False):
    def meanwhile(ledger, action):
        ledger.resolve(action, "failed", by="anna")
        with killed(ledger) if dead else contextlib.suppress(InDoubt, NoEffect):
            ledger.execute(action, lambda act: ending(), retry_failed=True)
    return meanwhile


PAID, NOTHING, LOST = lambda: "paid", fails(NoEffect("closed")), fails(TimeoutError("no answer"))
SPENT, OPEN, FREE = (SUCCEEDED, "spent"), (UNKNOWN, "reserved"), (FAILED, "released")


@pytest.mark.parametrize(("meanwhile", "paid", "nothing", "lost"), [
    (lambda ledger, action: None, SPENT, FREE, OPEN),
    (resolved("failed"), SPENT, FREE, OPEN),  # the person was wrong, or the run has done it after they looked
    (resolved("succeeded"), SPENT, SPENT, SPENT),
    (run_again(PAID), SPENT, SPENT, SPENT),
    (run_again(NOTHING), SPENT, FREE, OPEN),
    (run_again(LOST), SPENT, OPEN, OPEN),
    (run_again(PAID, dead=True), SPENT, (EXECUTING, "reserved"), (EXECUTING, "reserved")),
], ids=["nothing", "a person says failed", "a person says done", "done by another run", "another run without effect", "another run in doubt", "another run goes on"])
def test_what_counts_when_a_run_ends_after_its_lease(meanwhile, paid, nothing, lost):
    for ending, expected in ((PAID, paid), (NOTHING, nothing), (LOST, lost)):
        ledger, action, slow = late_run(meanwhile)
        known = None
        try:
            known = ledger.execute(action, slow(ending))
        except (InDoubt, NoEffect) as error:
            assert isinstance(error, InDoubt) == (expected[0] in (UNKNOWN, EXECUTING))
        after = ledger.get(action)
        assert (after.status, after.budget_state) == expected and ledger.verify()[0]
        if ending is PAID or expected == SPENT:
            assert known == (after.result if ending is not PAID else "paid")


def test_the_failure_of_a_later_run_does_not_settle_an_earlier_one_in_doubt():
    """The first run ends without an answer while the second one goes on. That the second one failed says nothing about the first."""
    clock = Clock()
    ledger = Ledger(policy=POLICY, clock=clock, lease=60)
    action = ledger.propose("pay", amount=40, currency="EUR", idempotent=True)
    first = []

    def second(act):
        with pytest.raises(InDoubt):
            first.append("lost")
            ledger._perform(runs[0], lambda act: LOST(), (NoEffect,))
        raise NoEffect("the bank is closed")

    runs = [ledger._patiently(lambda db, now, patient: ledger._claim(db, now, ledger._load(db, action.id), False, patient))]
    clock.now += 60
    with pytest.raises(InDoubt, match="an earlier run may have taken effect"):
        ledger.execute(action.id, second)
    assert (ledger.get(action.id).status, ledger.get(action.id).budget_state) == (UNKNOWN, "reserved")
    assert [event["event"] for event in ledger.events()][-2:] == ["late_outcome_unknown", "failed"]


def test_a_clock_that_was_set_back_does_not_make_a_service_remember_longer():
    """The service knows a key for an hour. When the clock cannot tell how long ago the first run was, nobody repeats it."""
    clock = Clock()
    ledger = Ledger(policy=POLICY, clock=clock, lease=60)
    action = ledger.propose("pay", idempotent=3600)
    with pytest.raises(InDoubt, match="It may be repeated with exactly the same data"):
        ledger.execute(action.id, lambda act: LOST())
    clock.now -= 7200
    with pytest.raises(InDoubt, match="Do not repeat it in any form"):
        ledger.execute(action.id, lambda act: "paid")
    clock.now += 7200
    assert ledger.execute(action.id, lambda act: "paid") == "paid"


# ---------------------------------------------------------------------------------------------- a ledger out of reach

def cut_off(ledger, monkeypatch, times, stored=False):
    """The next transactions cannot be stored. Or they are, and only the answer of the database is lost."""
    commit, left = ledger._store._commit, [times]

    def broken():
        if left[0]:
            left[0] -= 1
            if stored:
                commit()
            raise OSError("the database is gone")
        commit()

    monkeypatch.setattr(ledger._store, "_commit", broken)


@pytest.mark.parametrize("stored", [False, True], ids=["not stored", "stored, and the answer lost"])
@pytest.mark.parametrize(("ending", "expected"), [(PAID, SPENT), (NOTHING, FREE)], ids=["paid", "no effect"])
def test_an_outcome_that_is_certain_is_recorded_as_soon_as_the_ledger_is_back(monkeypatch, ending, expected, stored):
    ledger = Ledger(policy=POLICY)

    def tool(_):
        cut_off(ledger, monkeypatch, 2, stored)
        return ending()

    try:
        assert start(ledger, "guard", tool) == "paid"
    except NoEffect:
        assert ending is NOTHING
    action, = ledger.history()
    assert (action.status, action.budget_state) == expected and ledger.verify()[0]
    assert [event["event"] for event in ledger.events()] == ["proposed", "started", expected[0]]  # and it is recorded once


@pytest.mark.parametrize(("ending", "outcome", "words"), [(lambda: {"id": 7}, "succeeded", "took effect"), (NOTHING, "failed", "did not take effect")])
@pytest.mark.parametrize("way", WAYS)
def test_a_success_that_cannot_be_recorded_is_told_to_the_caller(monkeypatch, way, ending, outcome, words):
    clock = Clock()
    ledger = Ledger(policy=POLICY, clock=clock)

    def tool(_):
        cut_off(ledger, monkeypatch, 3)
        return ending()

    with pytest.raises(NotRecorded, match=f"{words}, but the ledger could not record it .the database is gone|{words}, but") as told:
        start(ledger, way, tool)
    assert told.value.outcome == outcome and told.value.result == ({"id": 7} if outcome == "succeeded" else None)
    action, = ledger.history()
    assert action.status == EXECUTING and told.value.action.id == action.id
    for _ in range(2):
        with pytest.raises(InDoubt):
            start(ledger, "guard", lambda _: "paid again")
        clock.now += ledger.lease
    assert ledger.resolve(action.id, outcome, by="anna", result=told.value.result).status == outcome and ledger.verify()[0]


def test_a_worker_stops_at_an_outcome_that_only_it_knows(monkeypatch):
    """In a list of results it would be easy to miss."""
    ledger, paid = Ledger(policy=POLICY), []
    for number in range(2):
        ledger.propose("pay", {"invoice": number}, amount=1, currency="EUR")

    def pay(action):
        cut_off(ledger, monkeypatch, 3)
        paid.append(action.args["invoice"])
        return "paid"

    with pytest.raises(NotRecorded) as told:
        ledger.drain({"pay": pay})
    assert paid == [0] and (told.value.outcome, told.value.result) == ("succeeded", "paid")
    assert [action.status for action in ledger.history(oldest_first=True)] == [EXECUTING, APPROVED]


@pytest.mark.parametrize(("blocked", "attempts"), [(True, 1), (False, 7)], ids=["every attempt waits as long as it may", "every attempt fails at once"])
def test_recording_an_outcome_has_one_deadline_for_all_attempts(monkeypatch, blocked, attempts):
    """Half a minute in all, and not half a minute for each of seven attempts and the pauses between them."""
    from brillq_ledger import ledger as module
    from brillq_ledger import store

    now, waits = [1000.0], []
    monkeypatch.setattr(module, "PAUSES", (0.1, 0.3, 1.0, 3.0, 9.0, 17.0))
    clock = types.SimpleNamespace(time=time.time, monotonic=lambda: now[0], sleep=lambda seconds: now.__setitem__(0, now[0] + seconds))
    monkeypatch.setattr(module, "time", clock)
    monkeypatch.setattr(store, "time", clock)
    ledger = Ledger(policy=POLICY)

    def locked():  # another program holds the ledger: the store waits as long as it may and gives up
        waits.append(ledger._store.patience)
        now[0] += waits[-1] if blocked else 0
        raise sqlite3.OperationalError("database is locked")

    def tool(_):
        monkeypatch.setattr(ledger._store, "_commit", locked)
        return "paid"

    with pytest.raises(NotRecorded, match="database is locked") as told:
        start(ledger, "guard", tool)
    assert (told.value.outcome, told.value.result) == ("succeeded", "paid") and len(waits) == attempts
    assert now[0] - 1000 == pytest.approx(module.RECORDING)
    assert waits == pytest.approx([30.0] if blocked else [30.0, 29.9, 29.6, 28.6, 25.6, 16.6, 0.1])  # none waits beyond the deadline
    assert ledger._store.patience == 30.0  # and whoever writes next waits as long as ever


@pytest.mark.sqlite
def test_a_hurried_transaction_waits_for_a_lock_no_longer_than_it_may(tmp_path, monkeypatch):
    from brillq_ledger import store

    with Ledger(tmp_path / "ledger.db", POLICY) as ledger:
        def waiting():
            with ledger._tx() as (db, _):
                return db.execute("PRAGMA busy_timeout").fetchone()[0]

        monkeypatch.setattr(store, "time", types.SimpleNamespace(monotonic=lambda: 1000.0))
        assert waiting() == 30_000
        for end, milliseconds in ((1000.25, 250), (1007, 7000), (1100, 30_000), (995, 100)):
            with ledger._store.hurried(end):
                assert waiting() == milliseconds
            assert waiting() == 30_000


def test_a_hurried_transaction_does_not_wait_for_the_other_threads_either():
    """Every one of them may wait half a minute for its turn, and a payment that was made waits behind them."""
    ledger, holds, go = Ledger(policy=POLICY), threading.Event(), threading.Event()

    def busy():
        with ledger._tx():
            holds.set()
            go.wait(60)

    other = threading.Thread(target=busy)
    other.start()
    holds.wait(60)
    try:
        with pytest.raises(TimeoutError, match="other threads of this program keep the ledger busy"), ledger._store.hurried(time.monotonic()):
            pytest.fail("the other thread still holds the ledger")  # pragma: no cover
    finally:
        go.set()
        other.join()
    with ledger._store.hurried(time.monotonic() + 60):
        assert ledger.history() == []


def test_an_outcome_in_doubt_needs_no_record():
    """When the answer of the bank and the ledger are lost together, the action stays as it was: running, and then unknown."""
    with pytest.MonkeyPatch.context() as patch:
        ledger = Ledger(policy=POLICY)

        def tool(_):
            cut_off(ledger, patch, 1)
            raise TimeoutError("no answer")

        with pytest.raises(InDoubt, match="TimeoutError: no answer"):
            start(ledger, "guard", tool)
    assert ledger.history()[0].status == EXECUTING


def test_a_ledger_that_was_closed_is_not_waited_for(monkeypatch):
    from brillq_ledger import ledger as module

    monkeypatch.setattr(module, "PAUSES", (10**6,))
    ledger = Ledger(policy=POLICY)
    with pytest.raises(NotRecorded, match="LedgerError: the ledger is closed"):
        start(ledger, "guard", lambda _: ledger.close() or "paid")
    with pytest.raises(LedgerError, match="the ledger is closed"):
        ledger.history()


def test_nothing_runs_when_the_start_cannot_be_recorded(monkeypatch):
    for stored in (False, True):
        ledger, calls = Ledger(policy=POLICY), []
        cut_off(ledger, monkeypatch, 1, stored)
        with pytest.raises(OSError, match="the database is gone"):
            start(ledger, "guard", calls.append)
        assert calls == [] and [action.status for action in ledger.history()] == [EXECUTING] * stored
        if stored:  # nobody can tell this from a worker that died, so a person is asked
            with pytest.raises(InDoubt):
                start(ledger, "guard", calls.append)
        else:
            start(ledger, "guard", calls.append)
        assert len(calls) == (0 if stored else 1)


# ---------------------------------------------------------------------------------------------- what is recorded, and errors that travel

def test_every_text_of_an_error_can_be_recorded():
    ledger = Ledger(policy=POLICY)
    for number, text in enumerate(("a\0b", "half a \ud800 pair", "żółć")):
        with pytest.raises(InDoubt):
            ledger.run("pay", {"n": number}, lambda act, text=text: fails(ValueError(text))(), key=str(number))
    assert [action.error for action in ledger.history(oldest_first=True)] == ["ValueError: a\\0b", "ValueError: half a ? pair", "ValueError: żółć"]
    assert ledger.run("read", {}, lambda act: "a\0b") == "a\0b" and ledger.verify()[0]


def test_the_errors_survive_the_way_out_of_a_worker():
    """A pool of processes sends an error as bytes. One that cannot be read back would stop the whole pool."""
    ledger = Ledger(policy=Policy([Rule("deny", "drop"), Rule("approve", "send"), Rule("allow")]))
    ledger.propose("pay", {"to": "acme"}, amount=5, key="k", must_match="*")
    found = []
    for attempt in (lambda: ledger.run("drop", {}, lambda act: None), lambda: ledger.run("send", {}, lambda act: None),
                    lambda: ledger.run("pay", {"to": "acme"}, lambda act: LOST()),
                    lambda: ledger.propose("pay", {"to": "globex"}, amount=5, key="k", must_match="*"),
                    lambda: ledger.get("nobody"), lambda: ledger.run("look", {}, lambda act: ledger.close())):
        with pytest.raises(LedgerError) as caught:
            attempt()
        again = pickle.loads(pickle.dumps(caught.value))
        assert type(again) is type(caught.value) and str(again) == str(caught.value) and vars(again) == vars(caught.value)
        found.append(type(again))
    assert found == [ActionRejected, ApprovalRequired, InDoubt, KeyConflict, LedgerError, NotRecorded]


def test_a_rule_may_read_the_ledger_and_not_write_to_it():
    asked = []

    def known(req):
        asked.append(len(ledger.history(status=SUCCEEDED)))
        return any(action.args["to"] == req.args["to"] for action in ledger.history(status=SUCCEEDED))

    ledger = Ledger(policy=Policy([Rule("allow", "pay", when=known), Rule("deny", "drop", when=lambda req: ledger.propose("note"))]))
    first = ledger.propose("pay", {"to": "acme"})
    assert first.status == PENDING
    ledger.approve(first.id, by="anna")
    ledger.execute(first.id, lambda act: "paid")
    assert ledger.propose("pay", {"to": "acme", "n": 2}).status == APPROVED and asked == [0, 1]
    with pytest.raises(LedgerError, match="a rule may read from it, but not write to it"):
        ledger.propose("drop")
    assert [action.action for action in ledger.history()] == ["pay", "pay"] and ledger.verify()[0]


def test_rejected_after_a_run_that_had_no_effect_stays_rejected():
    ledger = Ledger(policy=Policy())
    action = ledger.propose("pay", amount=40)
    ledger.approve(action.id, by="anna")
    with pytest.raises(NoEffect):
        ledger.execute(action.id, lambda act: NOTHING())
    with pytest.raises(InvalidState, match="cannot be rejected"):
        ledger.reject(action.id, by="anna")
    other = ledger.propose("pay", amount=41)
    assert ledger.reject(other.id, by="anna").status == REJECTED
    with pytest.raises(ActionRejected):
        ledger.execute(other.id, lambda act: "paid")
