"""Policies: which actions run on their own, which need a person, which are refused."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timedelta, timezone, tzinfo
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

ALLOW = "allow"
APPROVE = "approve"
DENY = "deny"
DECISIONS = (ALLOW, APPROVE, DENY)
PERIODS = {"day": "today", "week": "this week", "month": "this month", "total": "in total"}
Amount = Decimal | int | float | str
# An amount has at most so many digits before the point and so many after it. Sums of such amounts are exact.
DIGITS = 30


def shown(value: Any) -> str:
    """A value for a message, cut where it is longer than a line can say."""
    try:
        text = repr(value)
    except Exception:
        text = f"<{type(value).__name__}>"
    return text if len(text) <= 60 else text[:57] + "..."


def sized(number: Decimal) -> bool:
    """Whether an amount is of a size that money has, and not one that an agent made up to break the sums."""
    exponent = number.as_tuple().exponent
    return number.is_finite() and number.adjusted() < DIGITS and isinstance(exponent, int) and exponent >= -DIGITS


def whole(number: int) -> Decimal:
    """A whole number as a decimal, and one beyond all measure as the nearest that is: where Python comes without the C
    library for decimals, a number of thousands of digits cannot be converted."""
    return Decimal(max(-10**DIGITS, min(number, 10**DIGITS)))


def to_decimal(value: Amount | None) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (Decimal, int, float, str)):
        raise TypeError(f"an amount in the policy must be a number, got {type(value).__name__}: {shown(value)}")
    try:
        number = value if isinstance(value, Decimal) else whole(value) if isinstance(value, int) else Decimal(str(value).strip())
    except InvalidOperation:
        raise ValueError(f"an amount in the policy must be a number, got {shown(value)}") from None
    if not number.is_finite():
        raise ValueError(f"an amount in the policy must be a number, got {shown(value)}")
    if not sized(number):
        raise ValueError(f"an amount in the policy has at most {DIGITS} digits before the point and {DIGITS} after it, got {shown(value)}")
    return number


def fits(name: str, given: str) -> bool:
    """Whether a name is the one that a rule or a budget gives. Every character there means itself, apart from ``*``,
    which stands for any characters or none: ``search_*``, or ``*`` alone for every name."""
    first, *parts = given.split("*")
    if not parts:
        return name == given
    last, place = parts.pop(), len(first)
    if not (name.startswith(first) and name[place:].endswith(last)):
        return False
    for part in parts:  # where a part fits for the first time, it leaves the most room for those after it
        found = name.find(part, place, len(name) - len(last))
        if found < 0:
            return False
        place = found + len(part)
    return True


def _check_texts(owner: str, values: Mapping[str, Any], *texts: str) -> None:
    """The fields of a rule or a budget that hold a text. What is wrong there is an error at once: a rule for a name that
    no action can have would never apply, and nobody would hear of it. (The name of a rule becomes the reason of an
    action, and PostgreSQL stores no NUL character.)"""
    for name in ("action", "agent", "category", "currency", "name", *texts):
        value = values[name]
        if value is None and name in ("category", "currency"):
            continue
        if not isinstance(value, str):
            raise TypeError(f"{name} of a {owner} must be a text, got {type(value).__name__}: {shown(value)}")
        if "\0" in value:
            raise ValueError(f"{name} of a {owner} must not contain a NUL character, got {shown(value)}")
        if name in ("action", "agent", "category", "currency") and not value.strip():
            raise ValueError(f"{name} of a {owner} must not be empty; leave it out where it does not matter")
    if "*" in (values["currency"] or ""):
        raise ValueError(f"currency of a {owner} is one currency, got {shown(values['currency'])}; leave it out for every currency")


def _zone(name: str) -> tzinfo:
    if name == "UTC":  # known everywhere, also where no data on time zones are installed
        return timezone.utc
    try:
        return ZoneInfo(name)
    except (LookupError, ValueError, OSError):
        raise ValueError(f"unknown time zone {name!r}; it is a name such as Europe/Warsaw, and Windows needs the package tzdata for it") from None


def _seconds(name: str, value: float) -> None:
    """A time that is none is an error at once, and not in the middle of a decision."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value < float("inf"):
        raise ValueError(f"{name} must be a number of seconds, got {shown(value)}")


def _currency(value: str | None) -> str | None:
    """``"eur"`` and ``"EUR"`` are one currency; an empty string is none."""
    return (value.strip().upper() or None) if value is not None else None


@dataclass(frozen=True)
class Request:
    """What a rule or budget looks at."""

    agent: str
    action: str
    args: Mapping[str, Any]
    amount: Decimal | None
    currency: str | None
    category: str | None
    priced: bool = False  # the tool says where its amount stands, so a missing one was forgotten


def _about(part: Rule | Budget, req: Request) -> bool:
    """Whether a rule or a budget is for this action, this agent and this category."""
    return fits(req.action, part.action) and fits(req.agent, part.agent) and (part.category is None or fits(req.category or "", part.category))


@dataclass
class Rule:
    """``decision`` applies to actions that match every given field. The first match wins.

    ``action``, ``agent`` and ``category`` are names. Only ``*`` stands for something else, any characters: ``search_*``.
    """

    decision: str
    action: str = "*"
    agent: str = "*"
    category: str | None = None
    min_amount: Amount | None = None
    max_amount: Amount | None = None
    currency: str | None = None
    name: str = ""
    when: Callable[[Request], bool] | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        _check_texts("rule", vars(self), "decision")
        if self.decision not in DECISIONS:
            raise ValueError(f"decision must be one of {DECISIONS}, got {self.decision!r}")
        if self.when is not None and not callable(self.when):
            raise TypeError(f"when of a rule must be a function of the request, got {type(self.when).__name__}: {shown(self.when)}")
        self.min_amount = low = to_decimal(self.min_amount)
        self.max_amount = high = to_decimal(self.max_amount)
        if low is not None and high is not None and low > high:
            raise ValueError(f"no amount fits a rule with min_amount {low} and max_amount {high}")

    def matches(self, req: Request) -> bool:
        return self._nothing_against(req) and not self.missing(req) and (self.when is None or bool(self.when(req)))

    def _nothing_against(self, req: Request) -> bool:
        """Whether all that the request names fits this rule."""
        if not _about(self, req):
            return False
        currency = _currency(req.currency)
        if self.currency is not None and currency is not None and currency != _currency(self.currency):
            return False
        low, high = to_decimal(self.min_amount), to_decimal(self.max_amount)
        return req.amount is None or ((low is None or req.amount >= low) and (high is None or req.amount <= high))

    def missing(self, req: Request) -> str:
        """What this rule looks at and the request does not name: the amount, the currency, both or nothing."""
        return " and ".join(what for what, asked, named in (
            ("the amount", self.min_amount is not None or self.max_amount is not None, req.amount is not None),
            ("the currency", _currency(self.currency) is not None, _currency(req.currency) is not None)) if asked and not named)

    def leaves_open(self, req: Request) -> bool:
        """Whether nobody can tell if this rule fits, because the request does not name what it looks at. A rule for
        every action means only those that cost something: a search names no amount, and nobody has forgotten one."""
        return (self.action != "*" or req.priced or req.amount is not None) and bool(self.missing(req)) and self._nothing_against(req)

    def label(self) -> str:
        return self.name or f"{self.decision} {self.action}"


@dataclass
class Budget:
    """A spending limit, a count limit, or both, for a period.

    ``period`` is ``"day"``, ``"week"`` (from Monday), ``"month"`` or ``"total"``. It begins at midnight in ``timezone``,
    a name such as ``"Europe/Warsaw"``. What runs in a period and what may still run in it never exceed the limit together.
    ``on_exceed`` is ``"deny"`` or ``"approve"`` (a person may still allow it).
    A ``limit`` needs its ``currency``: amounts of different currencies are never added up. With a ``currency`` only
    actions in that currency count, and those that name no currency, so that a forgotten currency does not lift the limit.
    ``action``, ``agent`` and ``category`` are names. Only ``*`` stands for something else, any characters: ``pay_*``.
    """

    limit: Amount | None = None
    period: str = "day"
    currency: str | None = None
    max_count: int | None = None
    action: str = "*"
    agent: str = "*"
    category: str | None = None
    on_exceed: str = DENY
    name: str = ""
    timezone: str = "UTC"

    def __post_init__(self) -> None:
        _check_texts("budget", vars(self), "period", "on_exceed", "timezone")
        self.limit = to_decimal(self.limit)
        _zone(self.timezone)
        if self.max_count is not None and (isinstance(self.max_count, bool) or not isinstance(self.max_count, int)):
            raise TypeError(f"max_count of a budget must be a whole number, got {type(self.max_count).__name__}: {shown(self.max_count)}")
        if self.limit is None and self.max_count is None:
            raise ValueError("a budget needs a limit, a max_count or both")
        if self.period not in PERIODS:
            raise ValueError("period must be day, week, month or total")
        if self.on_exceed not in (DENY, APPROVE):
            raise ValueError("on_exceed must be deny or approve")
        if self.limit is not None and self.currency is None:
            raise ValueError(f"a budget with a limit needs its currency, for example Budget(limit={self.limit}, currency=\"EUR\"): "
                             "amounts of different currencies are never added up")

    def applies(self, req: Request) -> bool:
        if not _about(self, req):
            return False
        mine, asked = _currency(self.currency), _currency(req.currency)
        return mine is None or asked is None or asked == mine

    def leaves_open(self, req: Request) -> bool:
        """Whether this budget is about the action and cannot count it, because the request names no amount."""
        return (self.action != "*" or req.priced) and self.limit is not None and req.amount is None and self.applies(req)

    def period_start(self, now: float) -> float:
        if self.period == "total":
            return float("-inf")
        moment = datetime.fromtimestamp(now, tz=_zone(self.timezone))
        # Where the clocks change at midnight, a day may have two midnights or none. It begins with the first one (fold=0),
        # or at the moment to which the clocks jump.
        start = moment.replace(hour=0, minute=0, second=0, microsecond=0, fold=0)
        if self.period == "week":
            start -= timedelta(days=start.weekday())
        elif self.period == "month":
            start = start.replace(day=1)
        return start.timestamp()

    def label(self) -> str:
        if self.name:
            return self.name
        parts = []
        if self.limit is not None:
            parts.append(f"{self.limit} {self.currency or ''}".strip())
        if self.max_count is not None:
            parts.append(f"{self.max_count} action{'s' * (self.max_count != 1)}")
        return f"{' and '.join(parts)} per {self.period} for {self.action}"


def _plain(fields: Mapping[str, Any]) -> dict[str, Any]:
    return {k: str(v) if isinstance(v, Decimal) else v for k, v in fields.items() if v is not None}


@dataclass
class Policy:
    """The rules, the limits, and what applies where no rule fits.

    An action waits for a person for ``approval_ttl`` seconds, or without an end when it is ``None``.

    With ``hold_repeats_within`` a request also waits for a person when one like it was done within so many seconds
    before: by the same tool, with the same amount and currency and one more argument in common, such as the recipient.
    A default, a date and a yes or no do not count. Where an amount is missing, one argument in common is enough. An
    action that only the policy has approved is looked at again right before it starts. With 0 an action that was done
    holds nothing back.
    """

    rules: list[Rule] = field(default_factory=list)
    budgets: list[Budget] = field(default_factory=list)
    default: str = APPROVE
    approval_ttl: float | None = 24 * 3600
    hold_repeats_within: float = 0

    def __post_init__(self) -> None:
        for name, kind in (("rules", Rule), ("budgets", Budget)):
            held = getattr(self, name)
            if not isinstance(held, (list, tuple)) or not all(isinstance(each, kind) for each in held):
                raise TypeError(f"{name} of a policy must be a list of {kind.__name__}, got {shown(held)}")
        if not isinstance(self.default, str) or self.default not in DECISIONS:
            raise ValueError(f"default must be one of {DECISIONS}, got {self.default!r}")
        if self.approval_ttl is not None:
            _seconds("approval_ttl", self.approval_ttl)
        _seconds("hold_repeats_within", self.hold_repeats_within)

    def decide(self, req: Request) -> tuple[str, str]:
        """The decision and the name of the rule that it comes from."""
        return self.judge(req)[:2]

    def judge(self, req: Request) -> tuple[str, str, str]:
        """The decision, the name of the rule and the reason. The first rule that fits decides. But a stricter one
        before it may look at an amount or a currency that the request does not name; then a person decides, so that
        a forgotten amount does not lift a limit."""
        unclear = list[Rule]()
        for rule in self.rules:
            if rule.matches(req):
                decision, name = rule.decision, rule.label()
                break
            if rule.leaves_open(req):
                unclear.append(rule)
        else:
            decision, name = self.default, "default"
        if not unclear:
            return decision, name, f"rule '{name}'"
        cause = next((rule for rule in unclear if rule.decision != ALLOW), None) if decision == ALLOW else None
        hint = f"rule '{(cause or unclear[0]).label()}' looks at {(cause or unclear[0]).missing(req)}, and the request names none"
        return (APPROVE, cause.label(), hint) if cause else (decision, name, f"rule '{name}'; {hint}")

    def unsaid(self, action: str, agent: str, amount: bool, currency: bool) -> str:
        """What a wrapper for this very action has to name, because a rule or a budget for it looks at it."""
        named = Request(agent, action, {}, Decimal(0) if amount else None, "XXX" if currency else None, None)
        for rule in self.rules:
            if rule.action == action and fits(agent, rule.agent) and rule.missing(named):
                return f"rule '{rule.label()}' looks at {rule.missing(named)}"
        for budget in self.budgets:
            if budget.action == action and fits(agent, budget.agent) and budget.limit is not None and not amount:
                return f"budget '{budget.label()}' adds up the amount"
        return ""

    def to_dict(self) -> dict[str, Any]:
        """The policy as plain data. A rule with ``when`` becomes "a person decides", since code cannot be stored."""
        rules = []
        for rule in self.rules:
            data = _plain({**vars(rule), "when": None})
            if rule.when is not None:
                data.update(decision=APPROVE, name=f"{rule.label()} (condition known only to the program)")
            rules.append(data)
        return {"rules": rules, "budgets": [_plain(asdict(budget)) for budget in self.budgets],
                "default": self.default, "approval_ttl": self.approval_ttl, "hold_repeats_within": self.hold_repeats_within}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Policy:
        """The policy that :meth:`to_dict` has written. A field that is not known, or of a wrong type, is a ``ValueError``."""
        if isinstance(data, Mapping):
            data = {**data, **{name: [_made(kind, each) for each in data[name]] for name, kind in (("rules", Rule), ("budgets", Budget))
                               if isinstance(data.get(name), (list, tuple))}}
        policy: Policy = _made(cls, data)
        return policy

    @classmethod
    def from_json(cls, text: str | bytes) -> Policy:
        """The policy in a JSON text. A name that is written twice is an error: only one of the two would count."""
        return cls.from_dict(json.loads(text, object_pairs_hook=_once))


def _made(kind: type[Any], data: Any) -> Any:
    """A rule, a budget or a policy from data that a person has written. What is wrong there is wrong input."""
    owner, known = kind.__name__.lower(), [each.name for each in fields(kind) if each.name != "when"]  # code stands in no file
    if not isinstance(data, Mapping):
        raise ValueError(f"a {owner} must be an object with the fields {', '.join(known)}, got {shown(data)}")
    unknown = sorted(str(name) for name in data if name not in known)
    if unknown:
        raise ValueError(f"unknown {owner} field: {', '.join(unknown)}")
    try:
        return kind(**data)
    except TypeError as error:
        raise ValueError(str(error)) from None


def _once(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for name, value in pairs:
        if name in found:
            raise ValueError(f"the policy names {name!r} twice in one object")
        found[name] = value
    return found
