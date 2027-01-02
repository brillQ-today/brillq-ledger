"""Command line interface for people who approve and audit agent actions."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import __version__
from ._console import echo, report_option, run_cli, save_report
from .ledger import EXECUTING, PENDING, Action, Ledger, more_about
from .policy import PERIODS, Policy
from .store import LedgerError, open_store


def _time(value: float | None) -> str:
    if value is None:
        return "-"
    return datetime.fromtimestamp(value, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _dump(data: object, indent: int | None = 2) -> str:
    """JSON text that stays intact when the output, for example a Windows code page, cannot show every character."""
    encoding = (getattr(sys.stdout, "encoding", None) or "").lower()
    return json.dumps(data, indent=indent, ensure_ascii="utf" not in encoding)


def _visible(text: str) -> str:
    """Text from an agent on one line, with control and direction characters written out, so it cannot pose as output."""
    return "".join(c if c.isprintable() else c.encode("unicode_escape").decode("ascii") for c in text)


def _line(action: Action) -> str:
    """One action. What waits for a person also says why: it may be the repetition of another one."""
    amount = f" {action.amount} {action.currency or ''}".rstrip() if action.amount is not None else ""
    why = f"  {action.reason}" if action.status == PENDING else ""
    return _visible(f"{action.id}  {action.status:<10} {action.agent}: {action.action}{amount}  ({_time(action.created_at)}){why}")


def _show(action: Action) -> str:
    lines = [_line(action), f"  arguments: {json.dumps(action.args, ensure_ascii=False)}",
             f"  decision: {action.reason or '-'} by {action.decided_by or '-'} at {_time(action.decided_at)}"]
    if action.attempts:
        lines.append(f"  runs: {action.attempts}, " + (f"started {_time(action.started_at)}" if action.status == EXECUTING
                                                       else f"finished {_time(action.finished_at)}"))
    if action.error:
        lines.append(f"  error: {action.error}")
    if action.result is not None:
        lines.append(f"  result: {json.dumps(action.result, ensure_ascii=False)[:300]}")
    return "\n".join(_visible(line) for line in lines)


def _use(row: Mapping[str, Any]) -> str:
    """How a budget stands: what ran in its period, what is open and may still run, and what is left."""
    parts = []
    if row["limit"] is not None:
        parts.append(f"{row['spent']} spent, {row['reserved']} reserved, {row['left']} left of {row['limit']} {row['currency'] or ''}".rstrip())
    if row["max_count"] is not None:
        parts.append(f"{row['count']} done, {row['reserved_count']} open, {row['left_count']} left of {row['max_count']} action{'s' * (row['max_count'] != 1)}")
    zone = "" if row["period"] == "total" else f" ({row['timezone']})"
    return f"{'; '.join(parts)} {PERIODS[row['period']]}{zone}"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="brillq-ledger",
                                     description="Review, approve and audit actions of AI agents.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--db", default="ledger.db",
                        help="ledger file (default: ledger.db), or the address of a ledger in PostgreSQL: postgresql://user@host/database")
    parser.add_argument("--json", action="store_true", help="print JSON")
    sub = parser.add_subparsers(dest="command", required=True)
    report_option(sub.add_parser("demo", help="a short tour on built-in sample data, no setup needed"))
    sub.add_parser("pending", help="actions waiting for approval")
    show = sub.add_parser("show", help="one action and its history")
    show.add_argument("id")
    approve = sub.add_parser("approve", help="approve a pending action")
    approve.add_argument("id")
    approve.add_argument("--by", required=True)
    approve.add_argument("--note", default="")
    approve.add_argument("--override-budget", action="store_true")
    reject = sub.add_parser("reject", help="reject a pending action, or take back an approved one that has not run")
    reject.add_argument("id")
    reject.add_argument("--by", required=True)
    reject.add_argument("--reason", default="")
    history = sub.add_parser("history", help="recent actions")
    history.add_argument("--agent")
    history.add_argument("--status")
    history.add_argument("--limit", type=int, default=50)
    sub.add_parser("budgets", help="every budget of the stored policy: spent, reserved and left")
    policy = sub.add_parser("set-policy", help="store a policy from a JSON file")
    policy.add_argument("file")
    sub.add_parser("recover", help="mark actions interrupted by a crash as unknown")
    resolve = sub.add_parser("resolve", help="record what really happened to an unknown action")
    resolve.add_argument("id")
    resolve.add_argument("--outcome", choices=["succeeded", "failed"], required=True)
    resolve.add_argument("--by", required=True)
    resolve.add_argument("--note", default="")
    sub.add_parser("expire", help="expire pending actions past their deadline")
    report = sub.add_parser("report", help="save the ledger as a picture and a readable report")
    report.add_argument("file", nargs="?", default="ledger-report.html",
                        help="file to write: .html (default: ledger-report.html), or .svg for the picture alone")
    sub.add_parser("verify", help="check that the history was not changed")
    sub.add_parser("export", help="print the full history as JSON Lines")
    return parser


def _main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "demo":
        from . import demo

        return demo.run(args.report)
    try:
        if args.command == "set-policy":
            policy = Policy.from_dict(json.loads(Path(args.file).read_bytes()))
            Ledger(args.db, policy).close()
            echo("policy stored")
            return 0
        open_store(args.db, create=False).close()  # a mistyped name is an error, not an empty ledger
        with Ledger(args.db) as ledger:
            return _run(ledger, args)
    except LedgerError as error:
        echo(f"brillq-ledger: {error}", file=sys.stderr)
        return 1


def _run(ledger: Ledger, args: argparse.Namespace) -> int:
    def emit(actions: list[Action]) -> None:
        if args.json:
            echo(_dump([a.to_dict() for a in actions]))
        elif not actions:
            echo("nothing to show")
        else:
            for action in actions:
                echo(_line(action))

    command = args.command
    if command == "pending":
        emit(ledger.pending())
    elif command == "show":
        action = ledger.get(args.id)
        if args.json:
            echo(_dump({**action.to_dict(), "events": ledger.events(action.id)}))
        else:
            echo(_show(action))
            for event in ledger.events(action.id):
                more = more_about(event)
                echo(_visible(f"  {_time(event['at'])}  {event['event']:<16} {event['actor']}" + (f": {more}" if more else "")))
    elif command == "approve":
        emit([ledger.approve(args.id, args.by, args.note, override_budget=args.override_budget)])
    elif command == "reject":
        emit([ledger.reject(args.id, args.by, args.reason)])
    elif command == "history":
        emit(ledger.history(agent=args.agent, status=args.status, limit=args.limit))
    elif command == "budgets":
        rows = ledger.budgets()
        if args.json:
            echo(_dump(rows))
            return 0
        for row in rows:
            echo(f"{row['budget']}: {_use(row)}")
        if not rows:
            echo("the stored policy has no budgets")
    elif command == "recover":
        emit(ledger.recover())
    elif command == "resolve":
        emit([ledger.resolve(args.id, args.outcome, args.by, note=args.note)])
    elif command == "expire":
        emit(ledger.expire())
    elif command == "verify":
        ok, message = ledger.verify()
        echo(message if ok else f"TAMPERED: {message}")
        return 0 if ok else 3
    elif command == "report":
        from . import visual

        save_report(args.file, visual.draw(ledger), visual.report(ledger))
    else:  # export
        for event in ledger.events():
            echo(_dump(event, indent=None))
    return 0


def main(argv: list[str] | None = None) -> int:
    """Entry point: welcome screen without arguments, the demo, and messages instead of tracebacks."""
    from . import demo

    return run_cli(_main, "brillq-ledger", argv, intro=demo.intro, demo=demo.run)
