"""Policies: which actions run on their own, which need a person, which are refused."""

from __future__ import annotations

import fnmatch
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

ALLOW = "allow"
APPROVE = "approve"
DENY = "deny"
DECISIONS = (ALLOW, APPROVE, DENY)


def _dec(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    return value if isinstance(value, Decimal) else Decimal(str(value))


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
    min_amount: Decimal | None = None
    max_amount: Decimal | None = None
    currency: str | None = None
    name: str = ""
    when: Callable[[Request], bool] | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if self.decision not in DECISIONS:
            raise ValueError(f"decision must be one of {DECISIONS}, got {self.decision!r}")
        self.min_amount = _dec(self.min_amount)
        self.max_amount = _dec(self.max_amount)

    def matches(self, req: Request) -> bool:
        if not fnmatch.fnmatchcase(req.action, self.action):
            return False
        if not fnmatch.fnmatchcase(req.agent, self.agent):
            return False
        if self.category is not None and req.category != self.category:
            return False
        if self.currency is not None and req.currency != self.currency:
            return False
        if self.min_amount is not None and (req.amount is None or req.amount < self.min_amount):
            return False
        if self.max_amount is not None and (req.amount is None or req.amount > self.max_amount):
            return False
        return self.when is None or bool(self.when(req))

    def label(self) -> str:
        return self.name or f"{self.decision} {self.action}"


@dataclass
class Budget:
    """A spending limit, a count limit, or both, for a period.

    ``period`` is ``"day"``, ``"week"``, ``"month"`` or ``"total"``, counted in UTC.
    ``on_exceed`` is ``"deny"`` or ``"approve"`` (a person may still allow it).
    """

    limit: Decimal | None = None
    period: str = "day"
    currency: str | None = None
    max_count: int | None = None
    action: str = "*"
    agent: str = "*"
    category: str | None = None
    on_exceed: str = DENY
    name: str = ""

    def __post_init__(self) -> None:
        self.limit = _dec(self.limit)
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
        return not (self.limit is not None and self.currency is not None and req.currency != self.currency)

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


@dataclass
class Policy:
    rules: list[Rule] = field(default_factory=list)
    budgets: list[Budget] = field(default_factory=list)
    default: str = APPROVE
    approval_ttl: float | None = 24 * 3600

    def decide(self, req: Request) -> tuple[str, str]:
        for rule in self.rules:
            if rule.matches(req):
                return rule.decision, rule.label()
        return self.default, "default"

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Policy:
        return cls(
            rules=[Rule(**rule) for rule in data.get("rules", [])],
            budgets=[Budget(**budget) for budget in data.get("budgets", [])],
            default=data.get("default", APPROVE),
            approval_ttl=data.get("approval_ttl", 24 * 3600),
        )

    @classmethod
    def from_json(cls, text: str) -> Policy:
        return cls.from_dict(json.loads(text))
