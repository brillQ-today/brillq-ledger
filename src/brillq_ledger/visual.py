"""The picture and the report of a ledger: every action, who decided, what was spent, and whether the history holds."""

from __future__ import annotations

import json
import re
from decimal import MAX_EMAX, Decimal, Overflow, localcontext
from typing import Any

from ._stage import Stage, cell, grid, page, section, text_width
from .ledger import Action, Ledger, asked_in, more_about
from .policy import PERIODS

_STAMP = {"succeeded": ("done once", "green"), "pending": ("waits for you", "goldtext"), "approved": ("approved", "goldtext"),
          "rejected": ("refused", "red"), "denied": ("refused", "red"), "failed": ("failed", "red"), "unknown": ("outcome unknown", "red"),
          "executing": ("running", "goldtext"), "expired": ("expired", "soft")}
_CALM = {"succeeded", "approved", "pending", "executing"}


def _sum(action: Action) -> str:
    return f"{action.amount:,} {action.currency or ''}".strip() if action.amount is not None else ""


def _about(action: Action) -> str:
    values = [str(v) for k, v in action.args.items() if isinstance(v, str)]
    return ", ".join(values) or json.dumps(action.args, ensure_ascii=False)


def _refused(events: list[dict[str, Any]]) -> dict[str, tuple[str, str]]:
    """For every action that was asked for again with other data: what the last such request said, long and short."""
    out = {}
    for event in events:
        asked = asked_in(event)
        if asked:
            name = "amount" if "amount" in asked else next(iter(asked))
            new = asked[name][1]
            figure = isinstance(new, str) and re.fullmatch(r"\d+(\.\d+)?", new)
            out[event["action_id"]] = (f"not {Decimal(new):,}" if figure else f"not {new}", f"other {name}")
    return out


def _broken_event(message: str) -> int | None:
    found = re.search(r"event (\d+)", message)
    return int(found.group(1)) if found else None


def draw(ledger: Ledger) -> Stage:
    """Draw the actions as links of one chain. Where the history was altered, the chain is broken."""
    actions = sorted(ledger.history(limit=10_000), key=lambda a: a.created_at)
    events = ledger.events()
    intact, message = ledger.verify()
    broken = None if intact else _broken_event(message)
    culprit = next((e["action_id"] for e in events if e["seq"] == broken), None)
    done = sum(a.status == "succeeded" for a in actions)
    if intact:
        marked = "the history is intact"
        verdict = f"{len(actions)} action{'' if len(actions) == 1 else 's'}, {done} done exactly once, {marked}."
    else:
        marked = "The history was altered"
        verdict = f"{marked}, and the ledger knows where."
    shown = actions[-10:]
    if culprit and all(a.id != culprit for a in shown):
        place = next((i for i, a in enumerate(actions) if a.id == culprit), 0)
        shown = actions[max(0, place - 4) : place + 6]
    budgets = [b for b in ledger.budgets() if b["limit"]][:2]
    rows = max(1, (len(shown) + 4) // 5)
    stage = Stage(1200, 262 + 172 * rows + 74 * len(budgets), f"brillQ Ledger: {verdict}",
                  "The actions of the agents as links of a chain, with their status, and the budgets below.")
    top = stage.heading("Ledger", verdict, marked, message, "good" if intact else "bad") + 34
    wide, tall, step = 184.0, 118.0, 224.0
    places = {a.id: (60 + step * (n % 5), top + 172 * (n // 5)) for n, a in enumerate(shown)}
    refused = _refused(events)
    for number, action in enumerate(shown):
        x, y = places[action.id]
        at = 0.4 + number * 0.16
        hurt = action.id == culprit
        if number + 1 < len(shown):
            snapped = hurt or shown[number + 1].id == culprit
            if number % 5 < 4:
                _links(stage, x + wide + 3, y + tall / 2, step - wide - 6, snapped, at + 0.3)
            else:
                stage.path(f"M{x + wide / 2:.1f} {y + tall + 6:.1f}v18H{60 + wide / 2:.1f}v22", "red" if snapped else "gold", 3, at + 0.3, 0.6)
        stage.box(x, y, wide, tall, "red" if hurt else "ink", "redwash" if hurt else "card", at=at)
        stage.text(x + 14, y + 26, action.action, 17, at=at + 0.2, limit=wide - 28)
        stage.text(x + 14, y + 49, _about(action), 13, "mono", "soft", at=at + 0.2, limit=wide - 26)
        if action.amount is not None:
            stage.text(x + 14, y + 74, _sum(action), 18, at=at + 0.2, limit=wide - 28)
        if action.id in refused:  # beside the amount, or beside the name when there is more room
            beside = [(wide - 38 - text_width(_sum(action), 18), y + 76), (wide - 38 - text_width(action.action, 17), y + 27)]
            words, (room, line) = next(((words, place) for words in refused[action.id] for place in beside
                                        if text_width(words, 22, "hand") <= place[0]), (refused[action.id][1], max(beside)))
            stage.text(x + wide - 12, line, words, 22, "hand", "red", "end", at + 0.8, -4, max(40, room))
        word, colour = _STAMP.get(action.status, (action.status, "ink"))
        if action.status == "succeeded" and action.decided_by not in (None, "policy", action.agent):
            word = f"yes, {action.decided_by}"
        stage.text(x + wide - 12, y + tall - 12, word, 24, "hand", colour, "end", at + 0.5, -4, wide - 24)
        if hurt:
            stage.loop(x - 14, y - 12, wide + 28, tall + 24, "red", at + 1.2)
    if not shown:
        stage.note(60, top + 60, "nothing has happened yet", 30, at=0.6)
    y = top + 172 * rows + 6
    for budget in budgets:
        spent, reserved, limit = (Decimal(budget[name]) for name in ("spent", "reserved", "limit"))
        with localcontext() as context:  # an amount beyond all measure in the file does not stop the picture
            context.Emax, context.traps[Overflow] = MAX_EMAX, False
            shares = [float(part / limit) if limit else 1.0 for part in (spent, spent + reserved)]
        stage.text(60, y - 5 if reserved else y + 4, f"{spent:,} of {limit:,} {budget['currency'] or ''} {PERIODS[budget['period']]}", 17, at=1.4, limit=360)
        if reserved:
            stage.text(60, y + 15, f"{reserved:,} more reserved", 14, colour="goldtext", at=1.4, limit=360)
        stage.box(430, y - 14, 710, 24, "ink", "card", at=1.4)
        edges = [432.0, *(432 + 706 * min(1.0, share) for share in shares)]
        for start, end, colour in zip(edges, edges[1:], ("gold", "mark")):
            if end > start:
                stage.area([(start, y - 12), (end, y - 12), (end, y + 8), (start, y + 8)], colour if shares[1] <= 1 else "red", 1.9)
        stage.line((1140, y - 26), (1140, y + 22), "red", 3.4, 2.1)
        if shares[1] < 0.8:
            stage.note(1130, y + 38, "never past this line", 23, "red", 2.4, -1, "end")
        else:
            stage.note(1130, y - 24, f"{Decimal(budget['left']):,} left, and it stops here", 23, "red", 2.4, -1, "end")
        y += 74
    return stage


def _links(stage: Stage, x: float, y: float, space: float, snapped: bool, at: float) -> None:
    """Two chain links between neighbours; a snapped pair lies apart in red."""
    colour = "red" if snapped else "gold"
    size = space / 1.75
    for number in range(2):
        left = x + number * size * 0.72
        drop = (-7 if number == 0 else 8) if snapped else 0
        stage.path(f"M{left + size * 0.3:.1f} {y - 6 + drop:.1f}h{size * 0.4:.1f}a6 6 0 0 1 0 12h{-size * 0.4:.1f}a6 6 0 0 1 0 -12", colour, 3, at + number * 0.1, 0.4)


def report(ledger: Ledger) -> str:
    """The HTML report: the picture, the budgets, every action and the full history with its hashes."""
    actions = ledger.history(limit=10_000)
    events = ledger.events()
    intact, message = ledger.verify()
    broken = None if intact else _broken_event(message)
    facts: list[tuple[str, object]] = [("Actions", len(actions)), ("Done", sum(a.status == "succeeded" for a in actions)),
                                       ("Waiting", sum(a.status == "pending" for a in actions)),
                                       ("Outcome unknown", sum(a.status == "unknown" for a in actions)),
                                       ("History", "intact" if intact else "altered")]
    rows = [[cell(a.id, "code"), cell(a.agent), cell(a.action, "code"), cell(json.dumps(a.args, ensure_ascii=False)[:200], "code"), cell(_sum(a)),
             cell(a.status, "good" if a.status == "succeeded" else "warn" if a.status in _CALM else "bad"), cell(a.decided_by or ""), cell(a.reason or "")]
            for a in actions]
    history = [[cell(e["seq"], "bad" if e["seq"] == broken else ""), cell(": ".join(filter(None, [e["event"], more_about(e)]))),
                cell(e["action_id"], "code"), cell(e["actor"]),
                cell(str(e.get("hash", ""))[:16], "code"), cell("altered", "bad") if e["seq"] == broken else ""] for e in events]
    spending: list[dict[str, Any]] = ledger.budgets()
    sections = [section("Actions, latest first", grid(["Id", "Agent", "Action", "Arguments", "Amount", "Status", "Decided by", "Reason"], rows))]
    if spending:
        sections.append(section("Budgets", grid(["Budget", "Period", "Limit", "Spent", "Reserved", "Left", "Actions"], [
            [cell(b["budget"]), cell(b["period"] if b["period"] == "total" else f"{b['period']}, {b['timezone']}"), cell(b["limit"] or "none"),
             cell(b["spent"] or ""), cell(b["reserved"] or ""), cell(b["left"] or "no limit"),
             cell(f"{b['count']} done, {b['reserved_count']} open" + (f", {b['left_count']} left of {b['max_count']}" if b["max_count"] is not None else ""))]
            for b in spending])))
    sections.append(section("History", f"<p>{cell(message, 'good' if intact else 'bad')}</p>" + grid(["Event", "What", "Action", "Who", "Hash", ""], history)))
    return page(draw(ledger), facts, sections, "brillq-ledger")
