"""Random sequences of calls, compared with a small model of what the README promises.

Hypothesis invents the sequences: proposals, decisions of people, runs that take their time while other things happen,
crashes, answers that never come, a used key with other data, requests that look alike, policies that hold repeats back for
some time or not at all, and a clock that jumps. After every step the ledger must be in the state of the model.
"""

from __future__ import annotations

import queue
import tempfile
import threading
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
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

import brillq_ledger.ledger
from brillq_ledger import Budget, Ledger, NoEffect, OutcomeUnknown, Policy, Rule

brillq_ledger.ledger.PATIENCE = 0.0  # a request that may repeat a running action does not wait for its end here
LEASE, DEADLINE = 300, 3600
MEMORY = 900  # a service that forgets a key after a quarter of an hour
HOLD = st.sampled_from([0, 900, 7200])  # for how long after a success the policy holds repeats back
POLICY = Policy(
    [Rule("deny", action="pay", min_amount=1000), Rule("allow", action="pay", max_amount=100), Rule("approve", action="pay"),
     Rule("allow", action="mail")],
    [Budget(limit=250, currency="EUR", action="pay", period="day"),
     Budget(limit=600, currency="EUR", action="pay", agent="ann", period="month"),
     Budget(max_count=2, action="mail", period="day", on_exceed="approve")],
    approval_ttl=DEADLINE)


# A request: tool, agent, amount, the type in which the amount arrives, an argument, idempotent, a key of its own.
KIND = st.sampled_from([int, float, Decimal, str])
AMOUNT = st.sampled_from([None, 0, 40, 40, 100, 101, 150, 250, 999, 1000])
REQUEST = st.tuples(st.sampled_from(["pay", "pay", "pay", "mail", "other"]), st.sampled_from(["ann", "bob"]),
                    AMOUNT, KIND, st.integers(0, 1), st.sampled_from([False, False, True, MEMORY]),
                    st.sampled_from(["", "", "", "k1", "k2"]))
MUST_MATCH = st.sampled_from([None, None, "amount", "n", "*"])
# Which action: a place in the list, and whether to choose only among those with which the call can do something, or among
# those that wait because they may repeat another one.
CHOICE = st.tuples(st.integers(0, 11), st.sampled_from(["likely", "likely", "likely", "held", "any"]))
ENDING = st.sampled_from(["works", "works", "does nothing", "fails", "does not answer", "crashes", "goes on"])
OPEN = ("approved", "executing", "unknown")


class Refused(Exception):
    """The model does not allow the call. The text is the name of the error that the ledger should raise."""


@dataclass
class Action:
    """One action in the model."""

    name: str
    agent: str
    amount: int | None
    n: int
    idempotent: bool | int
    own: bool = False  # it has a key of its own
    status: str = "pending"
    held: Action | None = None  # the action for which alone it waits, because it may repeat that one
    allowed: bool = False  # a person has approved it, and it has not failed since
    undone: bool = False  # a person has found out that the last run did nothing
    doubt: bool = False  # an earlier run may have taken effect
    attempts: int = 0
    # Times of the clock: when it was asked for, took its room in the budgets, began to run, ended, and was first sent to the service.
    created: float = 0
    reserved: float = 0
    began: float = 0
    ended: float = 0
    first: float = float("inf")
    latest: float = 0  # of everything that has happened to it
    deadline: float = 0
    lease: float = 0
    # The order in which things happened, whatever the clock says.
    asked: int = 0
    waits: int = 0  # since when it waits
    approved: int = 0  # by a person, for the last time
    started: int = 0
    done: int = 0
    touched: int = 0
    conflicts: set[Any] = field(default_factory=set)

    def other(self, asked: Action, must_match: str | None) -> dict[str, Any]:
        """What a request says differently, of all that has to be the same."""
        names = {None: ["name"], "amount": ["name", "amount"], "n": ["name", "n"], "*": ["name", "amount", "n"]}[must_match]
        return {name: getattr(asked, name) for name in names if getattr(asked, name) != getattr(self, name)}

    def like(self, other: Action) -> bool:
        """May one of the two be the other one in other words?"""
        if self.name != other.name or (self.own and other.own):
            return False
        return self.n == other.n if None in (self.amount, other.amount) else self.amount == other.amount

    def closely_like(self, other: Action) -> bool:
        """The same amount is not enough. An argument that only says the amount again is nothing more in common."""
        return self.like(other) and self.n == other.n and (None in (self.amount, other.amount) or self.n != self.amount)


class Model:
    hold = 0

    def __init__(self) -> None:
        self.now = datetime(2026, 1, 30, 22, 0, tzinfo=timezone.utc).timestamp()
        self.actions: dict[str, Action] = {}
        self.steps = 0

    def note(self, action: Action, **changes: Any) -> int:
        """Something happens to an action. Returns its place in the order of all that happened."""
        self.steps += 1
        vars(action).update(changes, touched=self.steps, latest=max(action.latest, self.now))
        return self.steps

    # ------------------------------------------------------------------ the limits

    def use(self) -> list[tuple[int, int]]:
        """Of every budget: what ran in its period, and what is open and may still run."""
        day = datetime.fromtimestamp(self.now, timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)

        def of(name: str, start: datetime, agents: tuple[str, ...] = ("ann", "bob")) -> tuple[int, int]:
            mine = [(a, 1 if name == "mail" else a.amount or 0) for a in self.actions.values() if a.name == name and a.agent in agents]
            return (sum(size for a, size in mine if a.status == "succeeded" and a.ended >= start.timestamp()),
                    sum(size for a, size in mine if a.status in OPEN))

        return [of("pay", day), of("pay", day.replace(day=1), ("ann",)), of("mail", day)]

    def full(self, action: Action) -> bool:
        day, month, mails = map(sum, self.use())
        if action.name == "mail":
            return mails + 1 > 2
        return action.name == "pay" and action.amount is not None and (
            day + action.amount > 250 or (action.agent == "ann" and month + action.amount > 600))

    def end(self, action: Action, moment: float, run: Action | None = None) -> float:
        """A run does not end before it began, nor before the action got its room, whatever a clock says."""
        return max(moment, *(time for a in (action, run or action) for time in (a.began, a.reserved)))

    # ------------------------------------------------------------------ decisions

    def rules(self, action: Action) -> str:
        """What the policy says, before anybody looks for an action that looks alike."""
        if action.name == "pay" and action.amount is not None and action.amount >= 1000:
            return "rejected"
        if action.name == "other" or (action.name == "pay" and (action.amount is None or action.amount > 100)):
            return "pending"
        return "approved" if not self.full(action) else "pending" if action.name == "mail" else "rejected"

    def twin(self, action: Action, later: Callable[[Action], bool] = lambda other: False) -> Action | None:
        """The action that this one may repeat: one that was done not long before this one was asked for, or since, when the
        policy holds repeats back, and when no person who knew of it has approved this one. Otherwise one that runs or whose
        outcome is unknown, or one that is approved or done and that ``later`` chooses."""
        others = [other for other in self.actions.values() if other is not action and action.like(other)]
        for other in others:
            if self.hold and other.status == "succeeded" and other.closely_like(action) and (
                    other.ended > action.created - self.hold and other.done > action.approved):
                return other
        for status in ("unknown", "succeeded", "executing", "approved"):
            for other in others:
                if other.status == status and (status in ("unknown", "executing") or later(other)):
                    if status == "executing" and self.now >= other.lease:
                        self.interrupt(other)
                    return other
        return None

    def since(self, action: Action) -> Callable[[Action], bool]:
        """Which others have taken the place of this one? After a run: those that were asked for since it started. Before:
        those to which something has happened since this one began to wait."""
        return lambda other: other.asked > action.started if action.attempts else other.touched > action.waits

    def look_again(self, action: Action) -> None:
        """What waits only because it may repeat another action is decided anew when it is asked for again."""
        if action.status == "pending" and action.held and (verdict := self.rules(action)) != "rejected":
            twin = self.twin(action, self.since(action))
            if verdict == "approved" and twin is None:
                self.note(action, status="approved", held=None, allowed=False, reserved=self.now)
            elif verdict == "approved" and twin is not action.held:
                self.note(action, held=twin)

    def conflict(self, action: Action, asked: Action, must_match: str | None) -> None:
        if differences := action.other(asked, must_match):
            if (said := (asked.agent, *differences.items())) not in action.conflicts:
                action.conflicts.add(said)
                action.latest = max(action.latest, self.now)
            raise Refused("KeyConflict")

    def expire(self, key: str) -> None:
        action = self.actions[key]
        if action.status == "pending" and self.now > action.deadline:
            self.note(action, status="expired")

    def propose(self, key: str, action: Action, must_match: str | None = None, runs: bool = False) -> None:
        """``runs``: the caller goes on to run it."""
        if key in self.actions:
            self.expire(key)
            self.conflict(self.actions[key], action, must_match)
            if not runs:
                self.look_again(self.actions[key])
            return
        verdict, action.created = self.rules(action), self.now
        twin = self.twin(action) if verdict != "rejected" else None
        action.asked = action.waits = self.note(action, status="pending" if twin else verdict, held=twin if verdict == "approved" else None,
                                                deadline=self.now + DEADLINE, reserved=self.now)
        self.actions[key] = action

    def approve(self, key: str, override: bool) -> None:
        self.expire(key)
        action = self.actions[key]
        if action.status != "pending":
            raise Refused("InvalidState")
        if self.full(action) and not override:
            raise Refused("BudgetExceeded")
        action.approved = self.note(action, status="approved", allowed=True, reserved=self.now)

    def reject(self, key: str) -> None:
        if self.actions[key].status not in ("pending", "approved"):
            raise Refused("InvalidState")
        self.note(self.actions[key], status="rejected")

    # ------------------------------------------------------------------ runs

    def start(self, key: str, retry: bool, asked: Action | None = None) -> None:
        """An action may run when it is approved, or again when nothing can have happened before. A caller who brings the
        data of the action has to bring the recorded ones."""
        self.expire(key)
        action = self.actions[key]
        if action.status == "succeeded":
            return  # its result is given back
        if action.status == "executing":
            if self.now < action.lease:
                raise Refused("InDoubt")
            self.interrupt(action)
        # The key still has to be known to the service when the next run ends, and the clock has to be able to tell.
        remembered = action.idempotent is True or (
            action.idempotent and action.latest <= self.now <= action.first + action.idempotent - LEASE)
        if action.status == "unknown" and not remembered:
            raise Refused("InDoubt")
        if asked is None or not action.other(asked, "*"):
            self.look_again(action)
        if action.status == "pending":
            raise Refused("ApprovalRequired")
        if action.status in ("rejected", "expired"):
            raise Refused("ActionRejected")
        if action.status == "failed" and not retry and not (action.undone and asked is not None):
            raise Refused("InvalidState")
        if asked is not None:
            self.conflict(action, asked, "*")
        if action.status == "failed" or (self.hold and not action.allowed):
            twin = self.twin(action, *([self.since(action)] if action.status == "failed" and action.undone else []))
            if twin and action.status == "unknown":
                raise Refused("InDoubt")
            if twin:
                action.waits = self.note(action, status="pending", held=twin, deadline=self.now + DEADLINE)
                raise Refused("ApprovalRequired")
        if action.status == "failed":
            if self.full(action):
                raise Refused("BudgetExceeded")
            action.reserved = self.now
        action.started = self.note(action, status="executing", doubt=action.status == "unknown", attempts=action.attempts + 1,
                                   began=self.now, first=min(action.first, self.now), lease=self.now + LEASE)

    def finish(self, key: str, run: Action, how: str) -> None:
        """A run ends. ``run`` is the action as it was when this run began."""
        action, ended = self.actions[key], self.end(self.actions[key], self.now, run)
        latest = action.attempts == run.attempts
        if action.status == "succeeded":
            self.note(action)
        elif how == "works":  # a payment that went through is a fact
            action.done = self.note(action, status="succeeded", ended=ended)
        elif how == "does nothing":
            if not latest or action.status not in ("executing", "unknown"):
                self.note(action)
            elif action.doubt:
                self.note(action, status="unknown")
            else:
                self.note(action, status="failed", undone=False, allowed=False)
        elif action.status == "executing" and not latest:  # nobody knows what this run did, and a later one goes on
            self.note(action, doubt=True, ended=ended)
        else:
            self.note(action, status="unknown", ended=ended)

    def interrupt(self, action: Action) -> None:
        self.note(action, status="unknown", ended=self.end(action, min(action.lease, self.now)))

    def resolve(self, key: str, outcome: str) -> None:
        action = self.actions[key]
        if action.status not in ("unknown", "executing"):
            raise Refused("InvalidState")
        if action.status == "executing":
            action.ended = self.end(action, min(action.lease, self.now))
        action.done = self.note(action, status=outcome, undone=outcome == "failed", allowed=False)

    def recover(self) -> None:
        for action in self.actions.values():
            if action.status == "executing" and self.now >= action.lease:
                self.interrupt(action)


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
        if how == "does nothing":
            raise NoEffect("refused")
        if how == "fails":
            raise ValueError("an answer that nobody can read")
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
        self.ledger: Ledger
        self.others: list[Ledger] = []
        self.ids: dict[str, str] = {}
        self.requests: dict[str, tuple[Any, ...]] = {}
        self.runs: list[tuple[str, Run, Action]] = []  # with the action of the model when the run began
        # What the tool has done, kept apart from the model: may the action take effect once more?
        self.may_run: dict[str, bool] = {}

    def open(self) -> Ledger:
        return Ledger(Path(self.folder.name) / "ledger.db", replace(POLICY, hold_repeats_within=self.model.hold), clock=lambda: self.model.now, lease=LEASE)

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

    def pick(self, choice: tuple[int, str], *likely: str) -> str:
        known = self.model.actions
        held = [key for key in self.ids if choice[1] == "held" and known[key].status == "pending" and known[key].held]
        fitting = held or [key for key in self.ids if choice[1] != "any" and known[key].status in likely] or list(self.ids)
        return fitting[choice[0] % len(fitting)]

    @initialize(requests=st.lists(REQUEST, min_size=2, max_size=5), hold=HOLD)
    def first(self, requests: list[tuple[Any, ...]], hold: int) -> None:
        self.model.hold = hold
        self.ledger = self.open()
        for request in requests:
            self.request(*request)

    @rule(request=REQUEST)
    def propose(self, request: tuple[Any, ...]) -> None:
        self.request(*request)

    @rule(choice=CHOICE, kind=KIND, must_match=MUST_MATCH)
    def propose_again(self, choice: tuple[int, str], kind: type, must_match: str | None) -> None:
        name, agent, amount, _, n, idempotent, own_key = self.requests[self.pick(choice, "pending", "succeeded", "failed")]
        self.request(name, agent, amount, kind, n, idempotent, own_key, must_match)

    @rule(choice=CHOICE, agent=st.sampled_from(["ann", "bob"]), kind=KIND, n=st.integers(0, 1))
    def propose_in_other_words(self, choice: tuple[int, str], agent: str, kind: type, n: int) -> None:
        """What an agent does that has got no answer."""
        name, _, amount, _, _, idempotent, _ = self.requests[self.pick(choice, "unknown", "executing")]
        self.request(name, agent, amount, kind, n, idempotent, "")

    @rule(request=REQUEST, key=st.sampled_from(["k1", "k2"]), must_match=MUST_MATCH)
    def propose_under_a_used_key(self, request: tuple[Any, ...], key: str, must_match: str | None) -> None:
        self.request(*request[:-1], key, must_match)

    def request(self, name: str, agent: str, amount: int | None, kind: type, n: int, idempotent: bool | int, own_key: str,
                must_match: str | None = None) -> None:
        key = own_key or f"{name} {agent} {amount} {n}"
        if key not in self.ids and len(self.ids) == 12:
            return

        def propose() -> None:
            action = self.ledger.propose(name, {"n": n}, agent=agent, amount=None if amount is None else kind(amount), currency="EUR",
                                         key=own_key or None, idempotent=idempotent, must_match=must_match)
            assert self.ids.setdefault(key, action.id) == action.id, "the same request got a second record"

        self.same(propose, lambda: self.model.propose(key, Action(name, agent, amount, n, idempotent, bool(own_key)), must_match))
        self.requests.setdefault(key, (name, agent, amount, kind, n, idempotent, own_key))
        self.may_run.setdefault(key, True)

    @rule(choice=CHOICE, override=st.sampled_from([False, False, True]))
    def approve(self, choice: tuple[int, str], override: bool) -> None:
        key = self.pick(choice, "pending")
        self.same(lambda: self.ledger.approve(self.ids[key], "eve", override_budget=override),
                  lambda: self.model.approve(key, override))

    @rule(choice=CHOICE)
    def reject(self, choice: tuple[int, str]) -> None:
        key = self.pick(choice, "pending", "approved")
        self.same(lambda: self.ledger.reject(self.ids[key], "eve"), lambda: self.model.reject(key))

    @rule(choice=CHOICE, retry=st.booleans(), how=ENDING)
    def execute(self, choice: tuple[int, str], retry: bool, how: str) -> None:
        before = len(self.runs)
        self.start(choice, retry)
        if len(self.runs) > before and how != "goes on":
            self.finish((before, "last"), how)

    @rule(choice=CHOICE, retry=st.booleans())
    def start(self, choice: tuple[int, str], retry: bool) -> None:
        key = self.pick(choice, "approved", "executing", "unknown", "failed")
        self.begin(key, lambda tool: self.ledger.execute(self.ids[key], tool, retry_failed=retry), lambda: self.model.start(key, retry))

    @rule(choice=CHOICE, amount=st.one_of(st.just("the same"), AMOUNT), kind=KIND, n=st.sampled_from([None, None, 0, 1]),
          must_match=MUST_MATCH, how=ENDING)
    def call_again(self, choice: tuple[int, str], amount: Any, kind: type, n: int | None, must_match: str | None, how: str) -> None:
        """What a guarded tool does: the request comes with the code that carries it out, sometimes with other data."""
        key = self.pick(choice, "approved", "approved", "unknown", "failed")
        name, agent, recorded, _, old, idempotent, _ = self.requests[key]
        asked = Action(name, agent, recorded if amount == "the same" else amount, old if n is None else n, idempotent)
        ledger_key = self.ledger.get(self.ids[key]).key

        def expected() -> None:
            self.model.propose(key, asked, must_match, runs=True)
            self.model.start(key, False, asked)

        before = len(self.runs)
        self.begin(key, lambda tool: self.ledger.run(name, {"n": asked.n}, tool, agent=agent, currency="EUR", key=ledger_key,
                                                     amount=None if asked.amount is None else kind(asked.amount), must_match=must_match), expected)
        if len(self.runs) > before:
            assert (asked.amount, asked.n) == (recorded, old), "it ran with other data than the recorded ones"
            if how != "goes on":
                self.finish((before, "last"), how)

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
        self.runs.append((key, run, replace(self.model.actions[key])))

    @precondition(lambda self: self.runs)
    @rule(choice=CHOICE, how=ENDING.filter(lambda how: how != "goes on"))
    def finish(self, choice: tuple[int, str], how: str) -> None:
        key, run, began = self.runs.pop(choice[0] % len(self.runs))
        self.model.finish(key, began, how)
        run.end(how)
        status = self.model.actions[key].status
        if how == "does nothing" and status == "failed":
            self.may_run[key] = True
        # What the caller hears: the result, that nothing happened, or that nobody knows.
        heard = "SystemExit" if how == "crashes" else "" if status == "succeeded" else "InDoubt" if status in ("unknown", "executing") else "NoEffect"
        assert run.error == heard, f"the caller hears {run.error or 'the result'}, the model says {heard or 'the result'}"

    @rule(choice=CHOICE, outcome=st.sampled_from(["succeeded", "failed"]), everything=st.booleans())
    def resolve(self, choice: tuple[int, str], outcome: str, everything: bool) -> None:
        """A person settles one action, or all that are in doubt."""
        for key in [key for key in self.ids if self.model.actions[key].status == "unknown"] if everything else [
                self.pick(choice, "unknown", "executing")]:
            self.same(lambda key=key: self.ledger.resolve(self.ids[key], outcome, "eve"),  # type: ignore[misc]
                      lambda key=key: self.model.resolve(key, outcome))  # type: ignore[misc]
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
            if expected.status == "pending" and expected.held:
                name = next(self.ids[key] for key, other in self.model.actions.items() if other is expected.held)
                assert f"it may repeat action {name}, " in (action.reason or ""), f"{key} waits because of another action"
        assert self.model.use() == [(b["count"], b["reserved_count"]) if b["max_count"] else (Decimal(b["spent"]), Decimal(b["reserved"]))
                                    for b in self.ledger.budgets()]
        assert self.ledger.verify()[0]

    def teardown(self) -> None:
        for _, run, _ in self.runs:
            run.end("crashes")
        Machine.counts.update(event["event"] + (" as a possible repetition" if "looks_like" in event["data"] else "") for event in self.ledger.events())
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
