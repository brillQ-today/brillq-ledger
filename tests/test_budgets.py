"""Limits: what runs in a period, and what may still run in it, never come to more than the limit together."""

import contextlib
import multiprocessing
import random
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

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
    ApprovalRequired,
    Budget,
    BudgetExceeded,
    InDoubt,
    Ledger,
    LedgerError,
    NoEffect,
    Policy,
    Rule,
)
from brillq_ledger.cli import main

HOUR, DAY = 3600, 24 * 3600


def at(text, zone="UTC"):
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc if zone == "UTC" else ZoneInfo(zone)).timestamp()


def euros(limit=100, decision="allow", **about):
    return Policy([Rule(decision, "pay")], [Budget(limit, currency="EUR", action="pay", **about)], approval_ttl=None)


def night(policy, lease=300):
    """A ledger ten minutes before the midnight between two days, and what the bank has paid."""
    clock, paid = Clock(), []
    clock.now = at("2027-01-04T23:50:00")
    return Ledger(policy=policy, clock=clock, lease=lease), clock, paid


def ask(ledger, number, amount=80, **about):
    return ledger.propose("pay", {"invoice": number}, amount=amount, currency="EUR", **about)


def use(ledger, number=0):
    row = ledger.budgets()[number]
    return row["spent"], row["reserved"], row["left"]


def per_day(ledger):
    """What the ledger says about each day."""
    sums = Counter()
    for action in ledger.history(status=SUCCEEDED, limit=-1):
        sums[datetime.fromtimestamp(action.finished_at, timezone.utc).day] += action.amount
    return dict(sums)


def test_a_reservation_of_yesterday_takes_its_room_today():
    """80 EUR reserved before midnight and 80 EUR asked for after it, with a limit of 100 EUR a day."""
    ledger, clock, paid = night(euros())
    first = ask(ledger, 1)
    clock.now += 20 * 60
    second = ask(ledger, 2)
    assert (first.status, second.status) == (APPROVED, REJECTED) and "would be exceeded" in second.reason
    assert use(ledger) == ("0", "80", "20")
    ledger.drain({"pay": lambda act: paid.append(act.amount)})
    assert paid == [80] and use(ledger) == ("80", "0", "20")
    clock.now += DAY
    assert use(ledger) == ("0", "0", "100") and ask(ledger, 3, 100).status == APPROVED


# Every way to a run on the next day. Each function brings a payment of 80 EUR into some state before midnight and returns
# what would run it after midnight.

def approved_before(ledger, clock, pay):
    action = ask(ledger, 1)
    ledger.approve(action.id, by="anna")
    return lambda: ledger.execute(action.id, pay)


def approved_after(ledger, clock, pay):
    action = ask(ledger, 1)
    return lambda: (ledger.approve(action.id, by="anna"), ledger.execute(action.id, pay))


def drained(ledger, clock, pay):
    ledger.approve(ask(ledger, 1).id, by="anna")
    return lambda: ledger.drain({"pay": pay})


def tried_again(ledger, clock, pay):
    def closed(act):
        raise NoEffect("the bank is closed")

    action = ask(ledger, 1)
    ledger.approve(action.id, by="anna")
    with pytest.raises(NoEffect):
        ledger.execute(action.id, closed)
    return lambda: ledger.execute(action.id, pay, retry_failed=True)


def not_done(ledger, clock, pay):
    action = ask(ledger, 1)
    ledger.approve(action.id, by="anna")
    with killed(ledger):
        ledger.execute(action.id, pay)
    clock.now += ledger.lease
    ledger.recover()
    ledger.resolve(action.id, "failed", by="anna")  # a person has looked: nothing was paid
    return lambda: ledger.run("pay", {"invoice": 1}, pay, amount=80, currency="EUR")


def repeated_by_key(ledger, clock, pay):
    action = ask(ledger, 1, idempotent=True)
    ledger.approve(action.id, by="anna")
    with killed(ledger):
        ledger.execute(action.id, pay)
    return lambda: ledger.execute(action.id, pay)


@pytest.mark.parametrize("other_first", [True, False])
@pytest.mark.parametrize("way", [approved_before, approved_after, drained, tried_again, not_done, repeated_by_key])
def test_every_way_to_a_run_after_midnight_keeps_the_limit_of_that_day(way, other_first):
    ledger, clock, paid = night(euros(decision="approve"))

    def pay(act):
        paid.append(act.amount)
        return "paid"

    def another():
        action = ask(ledger, 2)
        ledger.approve(action.id, by="anna")
        ledger.execute(action.id, pay)

    run = way(ledger, clock, pay)
    clock.now += 20 * 60
    refused = []
    for attempt in (another, run) if other_first else (run, another):
        try:
            attempt()
        except (BudgetExceeded, ApprovalRequired) as error:  # the second one: the other payment looks like its repetition
            refused.append(error)
    assert paid == [80] and len(refused) == 1
    assert use(ledger) == ("80", "0", "20") and ledger.verify()[0]


def test_what_nobody_decided_in_time_takes_no_room():
    clock = Clock()
    ledger = Ledger(policy=Policy([Rule("approve", "pay", max_amount=80), Rule("allow", "pay")], [Budget(100, currency="EUR", action="pay")], approval_ttl=DAY), clock=clock)
    waiting = ask(ledger, 1)
    clock.now += DAY + 1
    assert use(ledger) == ("0", "0", "100")
    assert [action.id for action in ledger.expire()] == [waiting.id] and ledger.get(waiting.id).status == EXPIRED
    assert ask(ledger, 2, 100).status == APPROVED


def test_an_approved_action_that_never_runs_gives_its_room_back_when_it_is_rejected():
    ledger, clock, _ = night(euros(decision="approve"))
    first = ask(ledger, 1)
    ledger.approve(first.id, by="anna")
    clock.now += 30 * DAY
    second = ask(ledger, 2)
    with pytest.raises(BudgetExceeded):
        ledger.approve(second.id, by="anna")
    ledger.reject(first.id, by="anna", reason="no longer wanted")
    assert use(ledger) == ("0", "0", "100") and ledger.approve(second.id, by="anna").status == APPROVED


def test_a_run_over_midnight_counts_on_both_days():
    """As open while it runs, and then as spent on the day on which it ended."""
    ledger, clock, _ = night(euros(), lease=HOUR)
    seen = []

    def slow(act):
        seen.append(use(ledger))
        clock.now += 20 * 60
        seen.append(use(ledger))

    ledger.execute(ask(ledger, 1).id, slow)
    assert seen == [("0", "80", "20")] * 2 and use(ledger) == ("80", "0", "20")
    clock.now -= 20 * 60
    assert ask(ledger, 2).status == REJECTED


@pytest.mark.parametrize("ending", ["no answer", "killed"])
def test_a_run_that_a_person_settles_days_later_counts_for_its_own_day(ending):
    ledger, clock, _ = night(euros())

    def pay(act):
        raise TimeoutError("no answer")

    action = ask(ledger, 1)
    with killed(ledger) if ending == "killed" else pytest.raises(InDoubt):
        ledger.execute(action.id, pay)
    ended = clock.now if ending == "no answer" else clock.now + ledger.lease  # a dead process has worked until its lease ended, at most
    for _ in range(3):
        clock.now += DAY
        ledger.recover()
        assert use(ledger) == ("0", "80", "20") and ask(ledger, clock.now).status == REJECTED
    settled = ledger.resolve(action.id, "succeeded", by="anna")
    assert (settled.status, settled.finished_at) == (SUCCEEDED, ended) and ledger.events(action.id)[-1]["at"] == clock.now
    assert use(ledger) == ("0", "0", "100")
    clock.now = at("2027-01-04T23:59:00")
    assert use(ledger) == ("80", "0", "20")


def test_a_clock_that_was_set_back_moves_nothing_into_a_day_without_room():
    """The limit of the first day is used up. An action that got its room on the second day does not count for the first
    one, whatever the clock says while it runs."""
    ledger, clock, paid = night(euros())
    ledger.execute(ask(ledger, 1, 100).id, lambda act: paid.append(act.amount))
    clock.now += 20 * 60
    action = ask(ledger, 2, 100)
    clock.now -= 15 * 60
    ledger.execute(action.id, lambda act: paid.append(act.amount))
    assert paid == [100, 100] and per_day(ledger) == {4: 100, 5: 100}
    assert ask(ledger, 3, 1).status == REJECTED


def test_a_run_never_ends_before_it_began():
    """It was approved on the first day and begins on the second one. Then the clock is set back over midnight."""
    ledger, clock, _ = night(euros())
    action = ask(ledger, 1)
    clock.now += 20 * 60

    def pay(act):
        clock.now -= 20 * 60

    ledger.execute(action.id, pay)
    done = ledger.get(action.id)
    assert done.finished_at == done.started_at and per_day(ledger) == {5: 80}


@pytest.mark.parametrize("ending", ["paid", "no answer"])
def test_the_late_end_of_an_earlier_run_counts_for_a_day_that_had_room_for_it(ending):
    """A person says too early that the first run did nothing, and another payment takes its room. The action gets room on the
    next day and runs again. Then the clock is set back, and the first run ends."""
    ledger, clock, _ = night(euros(), lease=60)
    action = ask(ledger, 1)
    first = ledger._patiently(lambda db, now, patient: ledger._claim(db, now, ledger._load(db, action.id), False, patient))
    clock.now += 60
    ledger.recover()
    ledger.resolve(action.id, "failed", by="anna")
    ledger.execute(ask(ledger, 2, 100).id, lambda act: "paid")
    clock.now += 20 * 60

    def second(act):
        clock.now -= 15 * 60
        with contextlib.suppress(InDoubt):
            ledger._perform(first, lambda act: "paid" if ending == "paid" else fails(TimeoutError("no answer"))(), (NoEffect,))
        raise NoEffect("the bank is closed")

    with contextlib.suppress(InDoubt):
        ledger.execute(action.id, second, retry_failed=True)
    if ending == "no answer":
        ledger.resolve(action.id, "succeeded", by="anna")
    assert per_day(ledger) == {4: 100, 5: 80} and ledger.verify()[0]


def test_a_person_may_go_past_a_limit_and_the_budget_says_so():
    ledger, _, _ = night(euros(decision="approve"))
    for number in (1, 2):
        ledger.approve(ask(ledger, number).id, by="anna", override_budget=number == 2)
    assert use(ledger) == ("0", "160", "0")
    assert [event["data"]["override_budget"] for event in ledger.events() if event["event"] == "approved"] == [False, True]


def test_actions_are_counted_like_money():
    clock = Clock()
    clock.now = at("2027-01-31T23:00:00", "Europe/Warsaw")
    policy = Policy([Rule("allow")], [Budget(max_count=3, action="send", timezone="Europe/Warsaw", period="month"), Budget(9, currency="EUR", max_count=4, period="total")])
    ledger = Ledger(policy=policy, clock=clock)
    actions = [ledger.propose("send", {"to": n}) for n in range(4)]
    assert [action.status for action in actions] == [APPROVED] * 3 + [REJECTED]
    for action in actions[:2]:
        ledger.execute(action.id, lambda act: "sent")
    clock.now += 2 * HOUR
    month, total = ledger.budgets()
    assert [month[name] for name in ("count", "reserved_count", "left_count", "max_count", "limit", "left")] == [0, 1, 2, 3, None, None]
    assert [total[name] for name in ("count", "reserved_count", "left_count", "max_count", "limit", "left")] == [2, 1, 1, 4, "9", "9"]
    assert ledger.propose("send", {"to": 5}).status == APPROVED and ledger.propose("send", {"to": 6}).status == REJECTED


def test_the_command_line_shows_what_is_spent_reserved_and_left(tmp_path, capsys):
    policy = Policy([Rule("allow")], [Budget(max_count=3, action="send", timezone="Europe/Warsaw", period="month"),
                                      Budget(9, currency="EUR", max_count=4, period="total"), Budget("2.5", currency="EUR", action="pay", period="week", name="coffee")])
    with Ledger(tmp_path / "ledger.db", policy) as ledger:
        ledger.propose("send", {"to": "anna"})
        ledger.run("pay", {"to": "acme"}, lambda act: "paid", amount="1.50", currency="EUR")
        ledger.propose("pay", {"to": "globex"}, amount=1, currency="EUR")
    assert main(["--db", str(tmp_path / "ledger.db"), "budgets"]) == 0
    month, total, week = capsys.readouterr().out.splitlines()
    assert month == "3 actions per month for send: 0 done, 1 open, 2 left of 3 actions this month (Europe/Warsaw)"
    assert total == "9 EUR and 4 actions per total for *: 1.50 spent, 1 reserved, 6.50 left of 9 EUR; 1 done, 2 open, 1 left of 4 actions in total"
    assert week.startswith("coffee: ") and week.endswith(" left of 2.5 EUR this week (UTC)")


# ---------------------------------------------------------------------------------------------- the calendar

PERIODS = [  # The first moment of a period, in the time of the zone. Days on which clocks change are in the past: who knows the next ones?
    ("day", "2027-01-05T00:00:00", "UTC"), ("day", "2028-02-29T00:00:00", "UTC"), ("day", "2027-01-01T00:00:00", "UTC"),
    ("week", "2026-12-28T00:00:00", "UTC"), ("week", "2027-01-04T00:00:00", "UTC"), ("week", "2024-12-30T00:00:00", "UTC"),
    ("month", "2027-02-01T00:00:00", "UTC"), ("month", "2027-03-01T00:00:00", "UTC"), ("month", "2028-03-01T00:00:00", "UTC"),
    ("month", "2027-05-01T00:00:00", "UTC"), ("month", "2027-01-01T00:00:00", "UTC"),
    ("day", "2027-01-05T00:00:00", "Europe/Warsaw"), ("week", "2027-01-04T00:00:00", "Europe/Warsaw"), ("month", "2027-01-01T00:00:00", "Asia/Kolkata"),
    ("day", "2024-03-31T00:00:00", "Europe/Warsaw"), ("day", "2024-04-01T00:00:00", "Europe/Warsaw"),  # a day of 23 hours
    ("day", "2024-10-27T00:00:00", "Europe/Warsaw"), ("day", "2024-10-28T00:00:00", "Europe/Warsaw"),  # a day of 25 hours
    ("week", "2024-04-01T00:00:00", "Europe/Warsaw"), ("month", "2024-04-01T00:00:00", "Europe/Warsaw"), ("month", "2024-11-01T00:00:00", "America/New_York"),
    ("day", "2019-03-10T01:00:00", "America/Havana"),  # the clocks jump from midnight to one
    ("day", "2019-11-03T00:00:00", "America/Havana"),  # and back from one to midnight, so this day has two midnights
]


@pytest.mark.parametrize(("period", "start", "zone"), PERIODS)
def test_a_period_begins_at_midnight_in_its_time_zone(period, start, zone):
    first = at(start, zone)
    budget = Budget(100, period, "EUR", timezone=zone)
    assert {budget.period_start(first + hours * HOUR) for hours in (0, 0.5, 1.5, 2)} == {first} and budget.period_start(first - 0.001) < first

    clock = Clock()
    clock.now = first - 1
    ledger = Ledger(policy=euros(period=period, timezone=zone), clock=clock)
    ledger.execute(ask(ledger, 1, 100).id, lambda act: "paid")
    assert use(ledger) == ("100", "0", "0") and ask(ledger, 2, 1).status == REJECTED
    clock.now = first
    assert use(ledger) == ("0", "0", "100")
    ledger.execute(ask(ledger, 3, 100).id, lambda act: "paid")
    clock.now = budget.period_start(first + (23 if period == "day" else 6 * 24) * HOUR - 1) + (22 if period == "day" else 6 * 24) * HOUR
    assert use(ledger) == ("100", "0", "0") and ask(ledger, 4, 1).status == REJECTED


@pytest.mark.parametrize(("month", "days"), [("2027-01", 31), ("2027-02", 28), ("2028-02", 29), ("2027-04", 30), ("2026-12", 31)])
def test_a_month_has_its_own_length(month, days):
    clock = Clock()
    clock.now = at(f"{month}-01T00:00:00")
    ledger = Ledger(policy=euros(period="month"), clock=clock)
    ledger.execute(ask(ledger, 1, 100).id, lambda act: "paid")
    free = []
    for day in range(2, 33):
        clock.now += DAY
        if use(ledger)[2] == "100":
            free.append(day)
    assert free[0] == days + 1


def test_a_total_never_begins_anew():
    ledger, clock, paid = night(euros(period="total"))
    ledger.execute(ask(ledger, 1).id, lambda act: paid.append(act.amount))
    clock.now += 4000 * DAY
    assert use(ledger) == ("80", "0", "20") and ask(ledger, 2).status == REJECTED and ask(ledger, 3, 20).status == APPROVED


def test_a_time_zone_that_nobody_knows_is_refused():
    for name in ("Europe/Warszawa", "../etc/passwd", ""):
        with pytest.raises(ValueError, match=r"unknown time zone .* Windows needs the package tzdata"):
            Budget(100, currency="EUR", timezone=name)
    policy = Policy.from_json('{"budgets": [{"limit": "5", "currency": "EUR", "timezone": "Europe/Warsaw"}]}')
    assert policy.budgets[0].timezone == "Europe/Warsaw" and policy.to_dict()["budgets"][0]["timezone"] == "Europe/Warsaw"


# ---------------------------------------------------------------------------------------------- any order of events

LIMITS = {"day": 100, "week": 250, "month": 600, "total": 1500}


def period_of(moment, period, zone):
    """Which period a moment belongs to, found in another way than the library does it."""
    local = datetime.fromtimestamp(moment, ZoneInfo(zone))
    return {"day": local.date(), "week": local.isocalendar()[:2], "month": (local.year, local.month), "total": None}[period]


class Life:
    """A random life of a ledger, and a bank that knows what really happened."""

    def __init__(self, seed, back):
        self.rng, self.back, self.clock, self.number = random.Random(seed), back, Clock(), 0
        self.zone = self.rng.choice(["Europe/Warsaw", "America/New_York", "Asia/Kolkata"])
        self.clock.now = at(self.rng.choice(["2026-12-28T20:00:00", "2024-03-29T20:00:00", "2028-02-27T20:00:00"]))
        self.ledger = Ledger(clock=self.clock, lease=600, policy=Policy(
            [Rule("allow", "pay", max_amount=40), Rule("approve", "pay")],
            [Budget(limit, period, "EUR", action="pay", timezone=self.zone) for period, limit in LIMITS.items()], approval_ttl=3 * DAY))
        self.effects = {}  # what the bank did for an action, and when

    def one(self, *states):
        found = [action for action in self.ledger.history(limit=-1) if action.status in states]
        return self.rng.choice(found) if found else None

    def pay(self, action):
        ending = self.rng.choice(["paid"] * 4 + ["nothing", "lost", "lost before", "killed", "killed before"])
        self.clock.now += self.rng.choice([1, 60, 500, 3000])  # also longer than the lease
        if self.rng.random() < 0.3:
            self.ledger.recover()
        if ending == "nothing":
            raise NoEffect("the bank is closed")
        if "before" not in ending:
            self.effects.setdefault(action.id, (self.clock.now, action.amount))  # this bank recognises a key
        if ending.startswith("killed"):
            raise SystemError("killed")
        if ending.startswith("lost"):
            raise TimeoutError("no answer")
        return "paid"

    def start(self, action, **about):
        finish = self.ledger._finish

        def unless_killed(run, outcome, error, result=None):
            if error == "SystemError: killed":
                raise OSError("a dead process writes nothing")
            return finish(run, outcome, error, result)

        self.ledger._finish = unless_killed
        with contextlib.suppress(LedgerError, NoEffect):
            self.ledger.execute(action.id, self.pay, **about)
        self.ledger._finish = finish

    def step(self):
        act = self.rng.choice(["ask"] * 4 + ["approve", "approve", "start", "start", "start", "again", "repeat", "reject", "settle", "time", "time"])
        if act == "ask":
            self.number += 1
            ask(self.ledger, self.number, self.rng.choice([10, 20, 40, 60, 90]), idempotent=self.rng.random() < 0.4)
        elif act == "time":
            self.clock.now += self.rng.choice([HOUR, 5 * HOUR, DAY, 2 * DAY]) * (-1 if self.back and self.rng.random() < 0.3 else 1)
            self.ledger.recover()
            self.ledger.expire()
        elif act == "approve" and (action := self.one(PENDING)):
            with contextlib.suppress(LedgerError):
                self.ledger.approve(action.id, by="anna")
        elif act == "reject" and (action := self.one(PENDING, APPROVED)):
            self.ledger.reject(action.id, by="anna")
        elif act == "start" and (action := self.one(APPROVED)):
            self.start(action)
        elif act == "again" and (action := self.one(FAILED)):
            self.start(action, retry_failed=True)
        elif act == "repeat" and (action := self.one(UNKNOWN, EXECUTING)):
            self.start(action)
        elif act == "settle" and (action := self.one(UNKNOWN)):
            self.ledger.resolve(action.id, "succeeded" if action.id in self.effects else "failed", by="anna")

    def check(self):
        for row, limit in zip(self.ledger.budgets(), LIMITS.values()):
            left = limit - Decimal(row["spent"]) - Decimal(row["reserved"])
            assert Decimal(row["left"]) == max(left, 0)
            assert self.back or left >= 0  # after the clock was set back, what ran "tomorrow" counts as well
        for period, limit in LIMITS.items():
            happened, recorded = Counter(), Counter()
            for moment, amount in self.effects.values():
                happened[period_of(moment, period, self.zone)] += amount
            for action in self.ledger.history(status=SUCCEEDED, limit=-1):
                recorded[period_of(action.finished_at, period, self.zone)] += action.amount
            assert max(recorded.values(), default=0) <= limit
            assert self.back or max(happened.values(), default=0) <= limit


@pytest.mark.parametrize("back", [False, True], ids=["the clock goes on", "the clock is also set back"])
@pytest.mark.parametrize("seed", range(8))
def test_no_period_sees_more_than_its_limit_in_any_order_of_events(seed, back):
    life = Life(seed, back)
    for _ in range(150):
        life.step()
        life.check()
    assert {event["event"] for event in life.ledger.events()} >= {"proposed", "started", "succeeded", "outcome_unknown"} and life.ledger.verify()[0]
    assert len({period_of(moment, "day", life.zone) for moment, _ in life.effects.values()}) >= 3


def _pay_over_many_days(place, number, hours, results):
    def clock():  # every look at it is an hour later, in all processes together
        with hours.get_lock():
            hours.value += 1
            return 1_800_000_000.0 + hours.value * HOUR

    try:
        with Ledger(place, euros(60), clock=clock) as ledger:
            for invoice in range(40):
                with contextlib.suppress(LedgerError):
                    ledger.run("pay", {"invoice": invoice, "worker": number}, lambda act: "paid", amount=20 + number, currency="EUR")
        results.put("ok")
    except Exception as error:
        results.put(repr(error))


def test_processes_that_work_over_many_days_keep_every_limit(place):
    context = multiprocessing.get_context("spawn")
    hours, results = context.Value("q", 0), context.Queue()
    workers = [context.Process(target=_pay_over_many_days, args=(place, number, hours, results)) for number in range(4)]
    for worker in workers:
        worker.start()
    assert [results.get(timeout=120) for _ in workers] == ["ok"] * 4
    for worker in workers:
        worker.join()
    with Ledger(place) as ledger:
        per_day = Counter()
        for action in ledger.history(status=SUCCEEDED, limit=-1):
            per_day[action.finished_at // DAY] += action.amount
        assert ledger.verify()[0] and len(per_day) >= 5 and max(per_day.values()) <= 60
