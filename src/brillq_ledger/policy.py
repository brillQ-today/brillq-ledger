"""Policies: which actions run on their own, which need a person, which are refused."""

from __future__ import annotations

import fnmatch
import json
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

ALLOW = "allow"
APPROVE = "approve"
DENY = "deny"
DECISIONS = (ALLOW, APPROVE, DENY)
Amount = Decimal | int | float | str


def to_decimal(value: Amount | None) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        number = value if isinstance(value, Decimal) else Decimal(str(value))
    except InvalidOperation:
        raise ValueError(f"an amount in the policy must be a number, got {value!r}") from None
    if not number.is_finite():
        raise ValueError(f"an amount in the policy must be a number, got {value!r}")
    return number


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


@dataclass
class Rule:
    """``decision`` applies to actions that match every given field. The first match wins."""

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
        if self.decision not in DECISIONS:
            raise ValueError(f"decision must be one of {DECISIONS}, got {self.decision!r}")
        self.min_amount = to_decimal(self.min_amount)
        self.max_amount = to_decimal(self.max_amount)

    def matches(self, req: Request) -> bool:
        if not fnmatch.fnmatchcase(req.action, self.action):
            return False
        if not fnmatch.fnmatchcase(req.agent, self.agent):
            return False
        if self.category is not None and req.category != self.category:
            return False
        if self.currency is not None and _currency(req.currency) != _currency(self.currency):
            return False
        low, high = to_decimal(self.min_amount), to_decimal(self.max_amount)
        if low is not None and (req.amount is None or req.amount < low):
            return False
        if high is not None and (req.amount is None or req.amount > high):
            return False
        return self.when is None or bool(self.when(req))

    def label(self) -> str:
        return self.name or f"{self.decision} {self.action}"


@dataclass
class Budget:
    """A spending limit, a count limit, or both, for a period.

    ``period`` is ``"day"``, ``"week"``, ``"month"`` or ``"total"``, counted in UTC.
    ``on_exceed`` is ``"deny"`` or ``"approve"`` (a person may still allow it).
    With a ``currency`` only actions in that currency count, and those that name
    no currency, so that a forgotten currency does not lift the limit.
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

    def __post_init__(self) -> None:
        self.limit = to_decimal(self.limit)
        if self.limit is None and self.max_count is None:
            raise ValueError("a budget needs a limit, a max_count or both")
        if self.period not in ("day", "week", "month", "total"):
            raise ValueError("period must be day, week, month or total")
        if self.on_exceed not in (DENY, APPROVE):
            raise ValueError("on_exceed must be deny or approve")

    def applies(self, req: Request) -> bool:
        if not fnmatch.fnmatchcase(req.action, self.action):
            return False
        if not fnmatch.fnmatchcase(req.agent, self.agent):
            return False
        if self.category is not None and req.category != self.category:
            return False
        currency = _currency(req.currency)
        return self.currency is None or currency is None or currency == _currency(self.currency)

    def period_start(self, now: float) -> float:
        if self.period == "total":
            return float("-inf")
        moment = datetime.fromtimestamp(now, tz=timezone.utc)
        start = moment.replace(hour=0, minute=0, second=0, microsecond=0)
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
            parts.append(f"{self.max_count} actions")
        return f"{' and '.join(parts)} per {self.period} for {self.action}"


def _plain(fields: Mapping[str, Any]) -> dict[str, Any]:
    return {k: str(v) if isinstance(v, Decimal) else v for k, v in fields.items() if v is not None}


@dataclass
class Policy:
    rules: list[Rule] = field(default_factory=list)
    budgets: list[Budget] = field(default_factory=list)
    default: str = APPROVE
    approval_ttl: float | None = 24 * 3600

    def __post_init__(self) -> None:
        if self.default not in DECISIONS:
            raise ValueError(f"default must be one of {DECISIONS}, got {self.default!r}")

    def decide(self, req: Request) -> tuple[str, str]:
        for rule in self.rules:
            if rule.matches(req):
                return rule.decision, rule.label()
        return self.default, "default"

    def to_dict(self) -> dict[str, Any]:
        """The policy as plain data. A rule with ``when`` becomes "a person decides", since code cannot be stored."""
        rules = []
        for rule in self.rules:
            data = _plain({**vars(rule), "when": None})
            if rule.when is not None:
                data.update(decision=APPROVE, name=f"{rule.label()} (condition known only to the program)")
            rules.append(data)
        return {"rules": rules, "budgets": [_plain(asdict(budget)) for budget in self.budgets],
                "default": self.default, "approval_ttl": self.approval_ttl}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Policy:
        unknown = set(data) - {"rules", "budgets", "default", "approval_ttl"}
        if unknown:
            raise ValueError(f"unknown policy field: {', '.join(sorted(unknown))}")
        return cls(
            rules=[Rule(**rule) for rule in data.get("rules", [])],
            budgets=[Budget(**budget) for budget in data.get("budgets", [])],
            default=data.get("default", APPROVE),
            approval_ttl=data.get("approval_ttl", 24 * 3600),
        )

    @classmethod
    def from_json(cls, text: str) -> Policy:
        return cls.from_dict(json.loads(text))
