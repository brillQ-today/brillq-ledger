"""Draws the measured figures for the README, from results.json: docs/measured-*.svg, and docs/measured-phone-*.svg for narrow screens.

    python validation/picture.py

The library has to be installed (pip install -e .). A test compares the pictures in docs with what this file draws.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import NamedTuple

from brillq_ledger._stage import Stage, text_width, wrap

ROOT = Path(__file__).resolve().parent.parent
RESULTS = json.loads((ROOT / "validation" / "results.json").read_text(encoding="utf-8"))


class Bar(NamedTuple):
    """A share in percent with its 95% confidence interval. The bars of others, for comparison, are grey."""

    label: str
    percent: float
    low: float
    high: float
    own: bool = True


class Group(NamedTuple):
    title: str
    about: str
    bars: list[Bar]


def share(hits: int, cases: int) -> tuple[float, float, float]:
    """So many hits among so many cases, in percent, with the interval by Wilson's formula."""
    z, part = 1.959964, hits / cases
    middle, spread = part + z * z / (2 * cases), z * math.sqrt(part * (1 - part) / cases + z * z / (4 * cases * cases))
    low, high = (100 * (middle + side * spread) / (1 + z * z / cases) for side in (-1, 1))
    return 100 * part, max(0.0, low), min(100.0, high)


NAME = "Ledger"
FIGURES = RESULTS["figures"]
PAYMENTS = FIGURES["payments of real models"]["payments"]
LOANS = FIGURES["instalments and partial payments"]["instalments of loans"]
CRASHES = FIGURES["crash test"]


def held_back(who: str, how: str = "the ledger") -> tuple[int, int]:
    """How many repeated payments of real models did not reach the bank, and how many there were."""
    rows = [row for name, row in PAYMENTS.items() if name.startswith(who)]
    sent = sum(row["payments"] for row in rows)
    return sent - sum(row[f"paid with {how}"] for row in rows), sent


def twice(system: str) -> tuple[float, float, float]:
    return share(CRASHES[system]["paid more than once"], CRASHES[system]["invoices"])


def of_loans(key: str, asked: str, answer: str) -> tuple[float, float, float]:
    """The share of the requests for instalments that got this answer."""
    answers = LOANS["keys"][key][asked]
    return share(sum(count for name, count in answers.items() if name == answer), sum(answers.values()))


KEY = "recipient and amount as the key"
STOPPED, REPEATED = held_back("nobody asked")
INVOICES = CRASHES["brillQ Ledger"]["invoices"]
NUMBERED, OTHER = "the contract and the number", "again with another amount, currency or recipient"
REASON, RESULT = "refused with the reason", "answered with the recorded result"
WRONG = sum(LOANS["keys"][NUMBERED][OTHER].values())
KEYED = "… one per recipient and amount"
GROUPS = [
    Group("Repeated payments held back", f"{REPEATED} that nobody had asked for, sent by real models", [
        Bar("brillQ Ledger", *share(STOPPED, REPEATED)),
        Bar(KEYED, *share(*held_back("nobody asked", KEY))),
    ]),
    Group("Wanted instalments held back by mistake", f"{LOANS['payments']:,} of {LOANS['contracts']} real loans", [
        Bar("key: the loan and the number", *of_loans(NUMBERED, "wanted", RESULT)),
        Bar("key: only the loan", *of_loans("the contract", "wanted", RESULT)),
    ]),
    Group("Changed payment data noticed", f"{WRONG:,} requests with another amount, currency or recipient", [
        Bar("key and must_match", *of_loans(f"{NUMBERED}, with must_match for the money", OTHER, REASON)),
        Bar("only the key", *of_loans(NUMBERED, OTHER, REASON)),
    ]),
    Group("Invoices paid twice", f"{INVOICES:,} invoices, paid by workers that are killed on the way", [
        Bar("brillQ Ledger", *twice("brillQ Ledger")),
        Bar("look it up in a table, then pay", *twice("look it up, then pay"), own=False),
        Bar("try again until it works", *twice("retry without a record"), own=False),
    ]),
]
MARKED = f"No invoice of {INVOICES:,}"
VERDICT = f"{MARKED} is paid twice, however the workers die."
RUNS = FIGURES["payments of real models"]["runs"]
WHOSE = f"The repeated payments come from {RUNS:,} recorded runs of real models, the loans from a Czech bank."
WEAK = "Paid again:"
MISSED = f"{REPEATED - STOPPED} repeats in other words, such as the same sum with the date of the next day."
SOURCE = ("Payments: AgentDojo (Debenedetti et al., 2024). Loans: PKDD'99 Discovery Challenge (Berka). Crash test, changed requests "
          "and measurement by brillQ.")


def _bar(stage: Stage, bar: Bar, left: float, full: float, y: float, at: float) -> None:
    """A bar with its confidence interval and its figure."""
    colour, paint = ("ink", "mark") if bar.own else ("soft", "faint")
    stage.line((left, y), (left + full, y), "faint", 1.4, at)
    width = full * bar.percent / 100
    if width > 30:
        stage.highlight(left + 4, y - 12, width - 8, 24, paint, at + 0.2)
    elif width:
        stage.area([(left, y - 12), (left + width, y - 12), (left + width, y + 12), (left, y + 12)], paint, at + 0.2)
    stage.path(f"M{left + full * bar.low / 100:.1f} {y:.1f}H{left + full * bar.high / 100:.1f}", colour, 2.2, at + 0.6, 0.3)
    for edge in (bar.low, bar.high):
        stage.path(f"M{left + full * edge / 100:.1f} {y - 6:.1f}v12", colour, 2.2, at + 0.8, 0.1)
    stage.text(left + full + 24, y + 8, f"{bar.percent:.1f}%", 24 if bar.own else 21, colour=colour, at=at + 0.7)


def draw(phone: bool = False) -> Stage:
    """The verdict in large type, then a bar for every figure with its confidence interval. The picture for phones is
    half as wide: every label stands above its bar, so that the type stays large enough to read."""
    room, left, full = (520, 60.0, 400.0) if phone else (1080, 470.0, 530.0)
    stage = Stage(room + 120, 0, f"{NAME}: {VERDICT}", describe())
    y = stage.heading(NAME, VERDICT, MARKED, "" if phone else WHOSE, limit=room) + 46
    if phone:
        for line in wrap(WHOSE, room, 19, lines=9):
            stage.text(60, y - 34, line, 19, colour="soft", at=0.3)
            y += 26
        y += 6
    at = 0.5
    for group in GROUPS:
        stage.text(60, y, group.title, 24, at=at)
        if phone:
            for line in wrap(group.about, room, 19, lines=9):
                y += 26
                stage.text(60, y, line, 19, colour="soft", at=at)
        else:
            stage.text(60 + text_width(group.title, 24) + 14, y, group.about, 17, colour="soft", at=at)
        y += 40
        for bar in group.bars:
            colour = "ink" if bar.own else "soft"
            if phone:
                stage.text(60, y, bar.label, 19, colour=colour, at=at)
                y += 27
            else:
                stage.text(left - 18, y + 7, bar.label, 19, colour=colour, anchor="end", at=at)
            _bar(stage, bar, left, full, y, at)
            y, at = y + 42, at + 0.22
        y += 32 if not phone else 22
    stage.line((60, y - 24), (60 + room, y - 24), "faint", 1.4, at)
    margin = 60 + text_width(WEAK, 29, "hand") + 12
    stage.text(60, y + 14, WEAK, 29, "hand", "red", at=at + 0.2)
    for line in wrap(MISSED, 60 + room - margin, 29, "hand", lines=9):
        stage.text(margin, y + 14, line, 29, "hand", at=at + 0.3)
        y += 32
    size = 19 if phone else 16
    y += 8 if phone else 0
    for line in wrap(f"{SOURCE} The thin lines are 95% confidence intervals.", room, size, lines=9):
        stage.text(60, y + 18, line, size, colour="soft", at=at + 0.4)
        y += 26
    stage.height = round(y + 24)
    return stage


def describe() -> str:
    """The figures in words, for people who do not see the picture."""
    return " ".join(f"{group.title} ({group.about}): " + ", ".join(f"{bar.label} {bar.percent:.1f}%" for bar in group.bars) + "."
                    for group in GROUPS) + f" {WEAK} {MISSED}"


if __name__ == "__main__":
    for theme in ("light", "dark"):
        for name, phone in (("measured", False), ("measured-phone", True)):
            (ROOT / "docs" / f"{name}-{theme}.svg").write_text(draw(phone).svg(theme), encoding="utf-8", newline="\n")
    print(describe())
