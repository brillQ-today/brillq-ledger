"""Command line interface for people who approve and audit agent actions."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from ._console import echo, report_option, run_cli, save_report
from .ledger import Action, Ledger, LedgerError
from .policy import Policy


def _time(value: float | None) -> str:
    if value is None:
        return "-"
    return datetime.fromtimestamp(value, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _visible(text: str) -> str:
    """Text from an agent on one line, with control and direction characters written out, so it cannot pose as output."""
    return "".join(c if c.isprintable() else c.encode("unicode_escape").decode("ascii") for c in text)


def _line(action: Action) -> str:
    amount = f" {action.amount} {action.currency or ''}".rstrip() if action.amount is not None else ""
    return _visible(f"{action.id}  {action.status:<10} {action.agent}: {action.action}{amount}  ({_time(action.created_at)})")


def _show(action: Action) -> str:
    lines = [_line(action), f"  arguments: {json.dumps(action.args, ensure_ascii=False)}",
             f"  decision: {action.reason or '-'} by {action.decided_by or '-'} at {_time(action.decided_at)}"]
    if action.attempts:
        lines.append(f"  runs: {action.attempts}, finished {_time(action.finished_at)}")
    if action.error:
        lines.append(f"  error: {action.error}")
    if action.result is not None:
        lines.append(f"  result: {json.dumps(action.result, ensure_ascii=False)[:300]}")
    return "\n".join(_visible(line) for line in lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="brillq-ledger",
                                     description="Review, approve and audit actions of AI agents.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--db", default="ledger.db", help="ledger file (default: ledger.db)")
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
    reject = sub.add_parser("reject", help="reject a pending or approved action")
    reject.add_argument("id")
    reject.add_argument("--by", required=True)
    reject.add_argument("--reason", default="")
    history = sub.add_parser("history", help="recent actions")
    history.add_argument("--agent")
    history.add_argument("--status")
    history.add_argument("--limit", type=int, default=50)
    sub.add_parser("budgets", help="use of every budget in the stored policy")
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
    if args.command != "set-policy" and not Path(args.db).exists():
        raise FileNotFoundError(2, "No such file or directory", args.db)
    try:
        if args.command == "set-policy":
            with open(args.file, encoding="utf-8") as handle:
                Ledger(args.db, Policy.from_json(handle.read())).close()
            echo("policy stored")
            return 0
        with Ledger(args.db) as ledger:
            return _run(ledger, args)
    except LedgerError as error:
        echo(f"brillq-ledger: {error}", file=sys.stderr)
        return 1


def _run(ledger: Ledger, args: argparse.Namespace) -> int:
    def emit(actions: list[Action]) -> None:
        if args.json:
            echo(json.dumps([a.to_dict() for a in actions], indent=2, ensure_ascii=False))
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
            echo(json.dumps({**action.to_dict(), "events": ledger.events(action.id)}, indent=2, ensure_ascii=False))
        else:
            echo(_show(action))
            for event in ledger.events(action.id):
                echo(_visible(f"  {_time(event['at'])}  {event['event']:<16} {event['actor']}"))
    elif command == "approve":
        emit([ledger.approve(args.id, args.by, args.note, override_budget=args.override_budget)])
    elif command == "reject":
        emit([ledger.reject(args.id, args.by, args.reason)])
    elif command == "history":
        emit(ledger.history(agent=args.agent, status=args.status, limit=args.limit))
    elif command == "budgets":
        rows = ledger.budgets()
        if args.json:
            echo(json.dumps(rows, indent=2))
            return 0
        for row in rows:
            money = f"{row['spent']} of {row['limit']} {row['currency'] or ''}".rstrip() if row["limit"] is not None else ""
            count = f"{row['count']} of {row['max_count']} actions" if row["max_count"] is not None else ""
            echo(f"{row['budget']}: {', '.join(p for p in (money, count) if p)} this {row['period']}")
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
    elif command == "export":
        for event in ledger.events():
            echo(json.dumps(event, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    """Entry point: welcome screen without arguments, the demo, and messages instead of tracebacks."""
    from . import demo

    return run_cli(_main, "brillq-ledger", argv, intro=demo.intro, demo=demo.run)


if __name__ == "__main__":
    raise SystemExit(main())
