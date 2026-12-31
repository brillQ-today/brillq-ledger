"""Random sequences of calls, compared with a small model of what the README promises.

Hypothesis invents the sequences: proposals, decisions of people, runs that take their time while other things happen,
crashes, answers that never come, a used key with other data, and a clock that jumps. After every step the ledger must be
in the state of the model.
"""

from __future__ import annotations

import queue
import tempfile
import threading
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar

from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import (
    RuleBasedStateMachine,
    initialize,
    invariant,
    precondition,
    rule,
    run_state_machine_as_test,
)

from brillq_ledger import Budget, Ledger, OutcomeUnknown, Policy, Rule

LEASE, DEADLINE, NEVER = 300, 3600, datetime(1, 1, 1, tzinfo=timezone.utc)
MEMORY = 900  # a service that forgets a key after a quarter of an hour
POLICY = Policy(
    [Rule("deny", action="pay", min_amount=1000), Rule("allow", action="pay", max_amount=100), Rule("approve", action="pay"),
     Rule("allow", action="mail")],
    [Budget(limit=250, currency="EUR", action="pay", period="day"),
     Budget(limit=600, currency="EUR", action="pay", agent="ann", period="month"),
     Budget(max_count=2, action="mail", period="day", on_exceed="approve")],
    approval_ttl=DEADLINE)


# A request: tool, agent, amount, the type in which the amount arrives, an argument, idempotent, a key of its own.
KIND = st.sampled_from([int, float, Decimal, str])
AMOUNT = st.sampled_from([0, 40, 100, 101, 150, 250, 999, 1000])
REQUEST = st.tuples(st.sampled_from(["pay", "pay", "pay", "mail", "other"]), st.sampled_from(["ann", "bob"]),
                    AMOUNT, KIND, st.integers(0, 1), st.sampled_from([False, False, True, MEMORY]),
                    st.sampled_from(["", "", "", "k1", "k2"]))
MUST_MATCH = st.sampled_from([None, None, "amount", "n", "*"])
# Which action: a place in the list, and whether to choose only among those with which the call can do something.
CHOICE = st.tuples(st.integers(0, 11), st.sampled_from([True, True, True, True, False]))
ENDING = st.sampled_from(["works", "works", "fails", "does not answer", "crashes", "goes on"])


class Refused(Exception):
    """The model does not allow the call. The text is the name of the error that the ledger should raise."""


@dataclass
class Action:
    """One action in the model."""

    name: str
    agent: str
    amount: int
    n: int
    idempotent: bool | int
    status: str = "pending"
    since: datetime = NEVER  # when it took its room in the budgets
    deadline: float = 0
    lease: float = 0
    attempts: int = 0
    doubt: bool = False  # an earlier run may have taken effect
    first: float = float("inf")  # when it was first sent to the service
    undone: bool = False  # a person has found out that the last run did nothing

    def other(self, asked: Action, must_match: str | None) -> bool:
        """Does a request say something else than this one, in what has to be the same?"""
        if must_match is None:
            return False
        return (self.name != asked.name or (must_match in ("amount", "*") and self.amount != asked.amount)
                or (must_match in ("n", "*") and self.n != asked.n))


class Model:
    def __init__(self) -> None:
        self.now = datetime(2026, 1, 30, 22, 0, tzinfo=timezone.utc).timestamp()
        self.actions: dict[str, Action] = {}

    @property
    def today(self) -> datetime:
        return datetime.fromtimestamp(self.now, timezone.utc)

    def use(self) -> tuple[int, int, int]:
        """Paid today, paid by ann this month, mails today."""
        day = self.today.replace(hour=0, minute=0, second=0, microsecond=0)
        # An action takes room from the moment it is allowed until it is certain that it did not happen.
        counted = [a for a in self.actions.values() if a.status in ("approved", "executing", "unknown", "succeeded")]
        return (sum(a.amount for a in counted if a.name == "pay" and a.since >= day),
                sum(a.amount for a in counted if a.name == "pay" and a.agent == "ann" and a.since >= day.replace(day=1)),
                sum(1 for a in counted if a.name == "mail" and a.since >= day))

    def full(self, action: Action) -> bool:
        day, month, mails = self.use()
        if action.name == "mail":
            return mails + 1 > 2
        return action.name == "pay" and (day + action.amount > 250 or (action.agent == "ann" and month + action.amount > 600))

    def expire(self, key: str) -> None:
        action = self.actions[key]
        if action.status == "pending" and self.now > action.deadline:
            action.status = "expired"

    def propose(self, key: str, action: Action, must_match: str | None = None, runs: bool = False) -> None:
        """``runs``: the caller goes on to run it. What a person has found not done may then be done after all."""
        if key in self.actions:
            self.expire(key)
            known = self.actions[key]
            if known.other(action, must_match):
                raise Refused("KeyConflict")
            if runs and known.status == "failed" and known.undone and not known.other(action, "*"):
                if self.full(known):
                    raise Refused("BudgetExceeded")
                known.status, known.since = "approved", self.today
            return
        if action.name == "pay" and action.amount >= 1000:
            action.status = "rejected"
        elif action.name == "mail" or (action.name == "pay" and action.amount <= 100):
            action.status = "approved" if not self.full(action) else "pending" if action.name == "mail" else "rejected"
        action.deadline = self.now + DEADLINE
        action.since = self.today
        self.actions[key] = action

    def approve(self, key: str, override: bool) -> None:
        self.expire(key)
        action = self.actions[key]
        if action.status != "pending":
            raise Refused("InvalidState")
        if self.full(action) and not override:
            raise Refused("BudgetExceeded")
        action.status, action.since = "approved", self.today

    def reject(self, key: str) -> None:
        action = self.actions[key]
        if action.status not in ("pending", "approved"):
            raise Refused("InvalidState")
        action.status = "rejected"

    def start(self, key: str, retry: bool, asked: Action | None = None) -> None:
        """An action may run when it is approved, or again when nothing can have happened before. A caller who brings the
        data of the action has to bring the recorded ones."""
        self.expire(key)
        action = self.actions[key]
        if action.status == "succeeded":
            return  # its result is given back
        if asked is not None and action.status in ("pending", "rejected", "expired"):
            raise Refused("ApprovalRequired" if action.status == "pending" else "ActionRejected")
        if action.status == "executing":
            if self.now < action.lease:
                raise Refused("InDoubt")
            action.status = "unknown"
        # The key still has to be known to the service when the next run ends.
        remembered = action.idempotent is True or (action.idempotent and self.now + LEASE <= action.first + action.idempotent)
        again = (action.status == "failed" and retry) or (action.status == "unknown" and remembered)
        if action.status != "approved" and not again:
            raise Refused({"unknown": "InDoubt", "failed": "InvalidState", "pending": "ApprovalRequired"}.get(
                action.status, "ActionRejected"))
        if asked is not None and action.other(asked, "*"):
            raise Refused("KeyConflict")
        if action.status == "failed":
            if self.full(action):
                raise Refused("BudgetExceeded")
            action.since = self.today
        action.doubt, action.first = action.status == "unknown", min(action.first, self.now)
        action.status, action.lease, action.attempts = "executing", self.now + LEASE, action.attempts + 1

    def finish(self, key: str, attempt: int, doubt: bool, how: str) -> None:
        action = self.actions[key]
        still_open = action.status in ("executing", "unknown") and action.attempts == attempt
        if how == "works" and action.status != "succeeded":
            # A payment that went through is a fact. It takes the room it had, or would have had, in the budgets.
            action.status = "succeeded"
        elif how == "fails" and still_open and not doubt:
            action.status, action.undone = "failed", False
        elif how in ("fails", "does not answer") and still_open:
            action.status = "unknown"

    def resolve(self, key: str, outcome: str) -> None:
        action = self.actions[key]
        if action.status not in ("unknown", "executing"):
            raise Refused("InvalidState")
        action.status, action.undone = outcome, outcome == "failed"

    def recover(self) -> None:
        for action in self.actions.values():
            if action.status == "executing" and self.now > action.lease:
                action.status = "unknown"


class Run(threading.Thread):
    """A call that runs an action, with a tool that waits until the test says how it ends."""

    def __init__(self, call: Callable[[Callable[[Any], str]], Any]) -> None:
        super().__init__(daemon=True)
        self.call = call
        self.orders: queue.SimpleQueue[str] = queue.SimpleQueue()
        self.stopped = threading.Semaphore(0)
        self.began, self.error = False, ""

    def tool(self, _: Any) -> str:
        self.began = True
        self.stopped.release()
        how = self.orders.get()
        if how == "fails":
            raise ValueError("refused")
        if how == "does not answer":
            raise OutcomeUnknown("no answer")
        if how == "crashes":
            raise SystemExit
        return "done"

    def run(self) -> None:
        try:
            self.call(self.tool)
        except BaseException as error:
            self.error = type(error).__name__
        self.stopped.release()

    def begin(self) -> None:
        self.start()
        self.stopped.acquire()

    def end(self, how: str) -> None:
        self.orders.put(how)
        self.stopped.acquire()
        self.join()


class Machine(RuleBasedStateMachine):
    counts: ClassVar[Counter[str]] = Counter()

    def __init__(self) -> None:
        super().__init__()
        self.model = Model()
        self.folder = tempfile.TemporaryDirectory()
        self.ledger = self.open()
        self.others: list[Ledger] = []
        self.ids: dict[str, str] = {}
        self.requests: dict[str, tuple[Any, ...]] = {}
        self.runs: list[tuple[str, Run, int, bool]] = []  # with the attempt and the doubt that the model knows
        # What the tool has done, kept apart from the model: may the action take effect once more?
        self.may_run: dict[str, bool] = {}

    def open(self) -> Ledger:
        return Ledger(Path(self.folder.name) / "ledger.db", POLICY, clock=lambda: self.model.now, lease=LEASE)

    def same(self, call: Any, expected: Any) -> None:
        """Both answer, or both refuse with the same error."""
        try:
            expected()
            word = ""
        except Refused as refused:
            word = str(refused)
        try:
            call()
            said = ""
        except Exception as error:
            said = type(error).__name__
        assert said == word, f"the ledger says {said or 'yes'}, the model says {word or 'yes'}"

    def pick(self, choice: tuple[int, bool], *likely: str) -> str:
        fitting = [key for key in self.ids if choice[1] and self.model.actions[key].status in likely] or list(self.ids)
        return fitting[choice[0] % len(fitting)]

    @initialize(requests=st.lists(REQUEST, min_size=2, max_size=5))
    def first(self, requests: list[tuple[Any, ...]]) -> None:
        for request in requests:
            self.request(*request)

    @rule(request=REQUEST)
    def propose(self, request: tuple[Any, ...]) -> None:
        self.request(*request)

    @rule(choice=CHOICE, kind=KIND, must_match=MUST_MATCH)
    def propose_again(self, choice: tuple[int, bool], kind: type, must_match: str | None) -> None:
        name, agent, amount, _, n, idempotent, own_key = self.requests[self.pick(choice, "pending", "succeeded", "failed")]
        self.request(name, agent, amount, kind, n, idempotent, own_key, must_match)

    @rule(request=REQUEST, key=st.sampled_from(["k1", "k2"]), must_match=MUST_MATCH)
    def propose_under_a_used_key(self, request: tuple[Any, ...], key: str, must_match: str | None) -> None:
        self.request(*request[:-1], key, must_match)

    def request(self, name: str, agent: str, amount: int, kind: type, n: int, idempotent: bool | int, own_key: str,
                must_match: str | None = None) -> None:
        key = own_key or f"{name} {agent} {amount} {n}"
        if key not in self.ids and len(self.ids) == 12:
            return

        def propose() -> None:
            action = self.ledger.propose(name, {"n": n}, agent=agent, amount=kind(amount), currency="EUR", key=own_key or None,
                                         idempotent=idempotent, must_match=must_match)
            assert self.ids.setdefault(key, action.id) == action.id, "the same request got a second record"

        self.same(propose, lambda: self.model.propose(key, Action(name, agent, amount, n, idempotent), must_match))
        self.requests.setdefault(key, (name, agent, amount, kind, n, idempotent, own_key))
        self.may_run.setdefault(key, True)

    @rule(choice=CHOICE, override=st.sampled_from([False, False, True]))
    def approve(self, choice: tuple[int, bool], override: bool) -> None:
        key = self.pick(choice, "pending")
        self.same(lambda: self.ledger.approve(self.ids[key], "eve", override_budget=override),
                  lambda: self.model.approve(key, override))

    @rule(choice=CHOICE)
    def reject(self, choice: tuple[int, bool]) -> None:
        key = self.pick(choice, "pending", "approved")
        self.same(lambda: self.ledger.reject(self.ids[key], "eve"), lambda: self.model.reject(key))

    @rule(choice=CHOICE, retry=st.booleans(), how=ENDING)
    def execute(self, choice: tuple[int, bool], retry: bool, how: str) -> None:
        before = len(self.runs)
        self.start(choice, retry)
        if len(self.runs) > before and how != "goes on":
            self.finish((before, True), how)

    @rule(choice=CHOICE, retry=st.booleans())
    def start(self, choice: tuple[int, bool], retry: bool) -> None:
        key = self.pick(choice, "approved", "executing", "unknown", "failed")
        self.begin(key, lambda tool: self.ledger.execute(self.ids[key], tool, retry_failed=retry), lambda: self.model.start(key, retry))

    @rule(choice=CHOICE, amount=st.one_of(st.none(), AMOUNT), kind=KIND, n=st.sampled_from([None, None, 0, 1]), must_match=MUST_MATCH,
          how=ENDING)
    def call_again(self, choice: tuple[int, bool], amount: int | None, kind: type, n: int | None, must_match: str | None, how: str) -> None:
        """What a guarded tool does: the request comes with the code that carries it out, sometimes with other data."""
        key = self.pick(choice, "approved", "approved", "unknown", "failed")
        name, agent, recorded, _, old, idempotent, _ = self.requests[key]
        asked = Action(name, agent, recorded if amount is None else amount, old if n is None else n, idempotent)
        ledger_key = self.ledger.get(self.ids[key]).key

        def expected() -> None:
            self.model.propose(key, asked, must_match, runs=True)
            self.model.start(key, False, asked)

        before = len(self.runs)
        self.begin(key, lambda tool: self.ledger.run(name, {"n": asked.n}, tool, agent=agent, amount=kind(asked.amount), currency="EUR",
                                                     key=ledger_key, must_match=must_match), expected)
        if len(self.runs) > before:
            assert (asked.amount, asked.n) == (recorded, old), "it ran with other data than the recorded ones"
            if how != "goes on":
                self.finish((before, True), how)

    def begin(self, key: str, call: Callable[[Callable[[Any], str]], Any], expected: Callable[[], None]) -> None:
        """Start a run in the ledger and in the model."""
        run = Run(call)
        run.begin()
        done = self.model.actions[key].status == "succeeded"
        try:
            expected()
        except Refused as refused:
            assert not run.began and run.error == str(refused), f"{run.error or 'it ran'}, but the model says {refused}"
            return
        if done:
            assert not run.began and not run.error, "a finished action must return its result and not run again"
            return
        assert run.began, f"it did not run: {run.error}"
        assert self.may_run[key] or self.model.actions[key].idempotent, "it ran although an earlier run may have worked"
        self.may_run[key] = False
        self.runs.append((key, run, self.model.actions[key].attempts, self.model.actions[key].doubt))

    @precondition(lambda self: self.runs)
    @rule(choice=CHOICE, how=ENDING.filter(lambda how: how != "goes on"))
    def finish(self, choice: tuple[int, bool], how: str) -> None:
        key, run, attempt, doubt = self.runs.pop(choice[0] % len(self.runs))
        self.model.finish(key, attempt, doubt, how)
        run.end(how)
        if how == "fails" and self.model.actions[key].status == "failed":
            self.may_run[key] = True

    @rule(choice=CHOICE, outcome=st.sampled_from(["succeeded", "failed"]))
    def resolve(self, choice: tuple[int, bool], outcome: str) -> None:
        key = self.pick(choice, "unknown", "executing")
        self.same(lambda: self.ledger.resolve(self.ids[key], outcome, "eve"), lambda: self.model.resolve(key, outcome))
        if self.model.actions[key].status == "failed":
            self.may_run[key] = True

    @rule(what=st.sampled_from(["recover", "recover", "expire", "another process"]))
    def look_after(self, what: str) -> None:
        if what == "recover":
            self.model.recover()
            self.ledger.recover()
        elif what == "expire":
            for key in self.model.actions:
                self.model.expire(key)
            self.ledger.expire()
        else:  # go on with a second connection; runs that have started keep the first one
            self.others.append(self.ledger)
            self.ledger = self.open()

    @rule(seconds=st.sampled_from([-60, LEASE - 1, LEASE, LEASE + 1, LEASE + 1, LEASE + 1, DEADLINE + 1, 86400]))
    def wait(self, seconds: int) -> None:
        self.model.now += seconds

    @invariant()
    def same_state(self) -> None:
        Machine.counts["steps"] += 1
        actions = {action.id: action for action in self.ledger.history(limit=-1)}
        assert len(actions) == len(self.model.actions)
        for key, expected in self.model.actions.items():
            action = actions[self.ids[key]]
            assert (action.status, action.attempts) == (expected.status, expected.attempts), key
        assert self.model.use() == tuple(Decimal(b["count"] if b["max_count"] else b["spent"]) for b in self.ledger.budgets())
        assert self.ledger.verify()[0]

    def teardown(self) -> None:
        for _, run, _, _ in self.runs:
            run.end("crashes")
        Machine.counts.update(event["event"] for event in self.ledger.events())
        for ledger in [*self.others, self.ledger]:
            ledger.close()
        self.folder.cleanup()


def compare(sequences: int, steps: int) -> Counter[str]:
    """Raises an AssertionError with the shortest sequence that Hypothesis finds when ledger and model differ."""
    Machine.counts.clear()
    run_state_machine_as_test(Machine, settings=settings(
        max_examples=sequences, stateful_step_count=steps, derandomize=True, database=None, deadline=None,
        suppress_health_check=list(HealthCheck)))
    return Machine.counts
