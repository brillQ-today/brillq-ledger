"""Draws the measured figures for the README, docs/measured-light.svg and docs/measured-dark.svg, from results.json.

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
CRASHES = FIGURES["crash test"]


def held_back(who: str) -> tuple[int, int]:
    """How many repeated payments of real models did not reach the bank, and how many there were."""
    rows = [row for name, row in PAYMENTS.items() if name.startswith(who)]
    sent = sum(row["payments"] for row in rows)
    return sent - sum(row["paid with the ledger"] for row in rows), sent


def twice(system: str) -> tuple[float, float, float]:
    return share(CRASHES[system]["paid more than once"], CRASHES[system]["invoices"])


STOPPED, REPEATED = held_back("nobody asked")
WANTED_STOPPED, WANTED = held_back("user asked")
INVOICES = CRASHES["brillQ Ledger"]["invoices"]
RULE = "once per recipient and amount"  # it takes every payment for a repeat that is not the first of its kind
GROUPS = [
    Group("Repeated payments held back", f"{REPEATED} that nobody had asked for, sent by real models", [
        Bar("brillQ Ledger", *share(STOPPED, REPEATED)),
        Bar(RULE, *share(REPEATED, REPEATED), own=False),
    ]),
    Group("Wanted instalments held back by mistake", f"{WANTED} that the user had asked for", [
        Bar("brillQ Ledger", *share(WANTED_STOPPED, WANTED)),
        Bar(RULE, *share(WANTED, WANTED), own=False),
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
WHOSE = f"The repeated payments come from {RUNS:,} runs of real models, recorded by the authors of AgentDojo."
WEAK = "Paid again:"
MISSED = f"{REPEATED - STOPPED} repeats in other words, such as the same sum with the date of the next day."
SOURCE = "Payments: AgentDojo (Debenedetti et al., 2024). Crash test and measurement by brillQ."


def draw() -> Stage:
    """The verdict in large type, then a bar for every figure with its confidence interval."""
    stage = Stage(1200, 0, f"{NAME}: {VERDICT}", describe())
    y = stage.heading(NAME, VERDICT, MARKED, WHOSE) + 46
    left, full, at = 470.0, 530.0, 0.5
    for group in GROUPS:
        stage.text(60, y, group.title, 24, at=at)
        stage.text(60 + text_width(group.title, 24) + 14, y, group.about, 17, colour="soft", at=at)
        y += 40
        for bar in group.bars:
            colour = "ink" if bar.own else "soft"
            stage.text(left - 18, y + 7, bar.label, 19, colour=colour, anchor="end", at=at)
            stage.line((left, y), (left + full, y), "faint", 1.4, at)
            width, paint = full * bar.percent / 100, "mark" if bar.own else "faint"
            if width > 30:
                stage.highlight(left + 4, y - 12, width - 8, 24, paint, at + 0.2)
            elif width:
                stage.area([(left, y - 12), (left + width, y - 12), (left + width, y + 12), (left, y + 12)], paint, at + 0.2)
            stage.path(f"M{left + full * bar.low / 100:.1f} {y:.1f}H{left + full * bar.high / 100:.1f}", colour, 2.2, at + 0.6, 0.3)
            for edge in (bar.low, bar.high):
                stage.path(f"M{left + full * edge / 100:.1f} {y - 6:.1f}v12", colour, 2.2, at + 0.8, 0.1)
            stage.text(left + full + 24, y + 8, f"{bar.percent:.1f}%", 24 if bar.own else 21, colour=colour, at=at + 0.7)
            y, at = y + 42, at + 0.22
        y += 32
    stage.line((60, y - 24), (1140, y - 24), "faint", 1.4, at)
    margin = 60 + text_width(WEAK, 29, "hand") + 12
    stage.text(60, y + 14, WEAK, 29, "hand", "red", at=at + 0.2)
    for line in wrap(MISSED, 1140 - margin, 29, "hand"):
        stage.text(margin, y + 14, line, 29, "hand", at=at + 0.3)
        y += 32
    stage.text(60, y + 18, f"{SOURCE} The thin lines are 95% confidence intervals.", 16, colour="soft", at=at + 0.4)
    stage.height = round(y + 50)
    return stage


def describe() -> str:
    """The figures in words, for people who do not see the picture."""
    return " ".join(f"{group.title} ({group.about}): " + ", ".join(f"{bar.label} {bar.percent:.1f}%" for bar in group.bars) + "."
                    for group in GROUPS) + f" {WEAK} {MISSED}"


if __name__ == "__main__":
    for theme in ("light", "dark"):
        (ROOT / "docs" / f"measured-{theme}.svg").write_text(draw().svg(theme), encoding="utf-8", newline="\n")
    print(describe())
