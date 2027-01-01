"""Measure what brillQ Ledger promises, with payments of real models, instalments of real contracts, a bank as judge, a
second verifier and scenarios in which something goes wrong.

    pip install -e . -r validation/requirements.txt
    python validation/run.py            measure, print the tables and write results.json
    python validation/run.py --check    measure again and fail when a figure is not the one in results.json

Needs Linux, git and Node.js 22.13 or newer. The scenarios of failure are also measured in PostgreSQL when
BRILLQ_LEDGER_POSTGRES holds the address of a server, and with effect-ledger when this may run as root. Otherwise these
figures are taken over from results.json, and the output says so.
"""

from __future__ import annotations

import argparse
import json
import math
import multiprocessing
import os
import sys
import tempfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "src")]
# A killed process loses nothing that it has written, so files in memory serve as well as files on a disk.
if "TMPDIR" not in os.environ and os.access("/dev/shm", os.W_OK):
    tempfile.tempdir = "/dev/shm"

import crash  # noqa: E402
import failures  # noqa: E402
import parts  # noqa: E402
import tamper  # noqa: E402
import workload  # noqa: E402

ROUNDS, FREE_ROUNDS, CHUNK = 300, 200, 50
SEQUENCES, STEPS = 500, 50
FREELY = ("brillQ Ledger", "brillQ Ledger, the bank recognises the key", "brillQ Ledger, equal instalments")
ERRORS = ("paid more than once", "said to be paid, but was not", "said not to be paid, but was", "left open",
          "left open and never paid", "rounds over the limit")


def rounds(name: str, first: int, last: int, freely: bool) -> dict[str, int]:
    """Some rounds of the crash test. The second verifier reads the history of every ledger afterwards."""
    with tempfile.TemporaryDirectory() as folder:
        counts = crash.rounds(name, first, last, Path(folder), crash.at_once if freely else crash.in_turns)
        ledgers = sorted(Path(folder).glob("*/ledger.db"))
        if ledgers:
            second = tamper.SecondVerifier()
            counts["histories with the same head in both verifiers"] = sum(
                answer["ok"] and (answer["events"], answer["head"][:16]) == tamper.saved_head(file)
                for file in ledgers for answer in [second(file)])
            second.close()
    return counts


def edits() -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as folder:
        crash.rounds("brillQ Ledger", 1, 12, Path(folder), crash.in_turns)
        return tamper.measure(sorted(Path(folder).glob("*/ledger.db")), Path(folder))


def stalled() -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as folder:
        return {name: crash.stalled(Path(folder) / f"{known}.db", known)
                for name, known in (("the bank pays every time", False), ("the bank recognises the key", True))}


def gone_wrong(name: str) -> dict[str, dict[str, int]]:
    with tempfile.TemporaryDirectory() as folder:
        return failures.measure(name, Path(folder))


def sequences(cache: Path) -> dict[str, int]:
    os.environ["HYPOTHESIS_STORAGE_DIRECTORY"] = str(cache / "hypothesis")
    import model  # only here, because a process with less in memory starts others faster

    steps = model.compare(SEQUENCES, STEPS)
    print(f"Random sequences: {steps['steps']} steps, " + ", ".join(f"{steps[k]} {k}" for k in sorted(steps) if k != "steps"))
    return {"sequences": SEQUENCES, "steps in each at most": STEPS, "sequences with a difference": 0}


def in_parts(pool: ProcessPoolExecutor, cache: Path) -> dict[str, Any]:
    """Instalments of loans and payments of fines, with every key."""
    about = {name: parts.about(cache, name) for name in parts.SETS}  # downloads the data before the processes ask for them
    jobs = {(name, key): [pool.submit(parts.measure, cache, name, key, piece) for piece in range(parts.PIECES)]
            for name in parts.SETS for key in (*parts.KEYS, parts.APPROVAL)}
    figures: dict[str, Any] = {name: {**counts, "keys": {}} for name, counts in about.items()}
    for (name, key), pieces in jobs.items():
        table: dict[str, dict[str, int]] = {}
        for (asked, answer), count in sorted(sum((piece.result() for piece in pieces), Counter()).items()):
            table.setdefault(asked, {})[answer] = count
        figures[name]["keys"][key] = table
    return figures


def measure(cache: Path, processes: int) -> dict[str, Any]:
    pieces = [(name, first, freely) for freely, names, last in ((False, tuple(crash.SYSTEMS), ROUNDS), (True, FREELY, FREE_ROUNDS))
              for name in names for first in range(1, last, CHUNK)]
    with ProcessPoolExecutor(processes, mp_context=multiprocessing.get_context("spawn")) as pool:
        random_sequences, history, payments = pool.submit(sequences, cache), pool.submit(edits), pool.submit(workload.measure, cache)
        scenarios = {name: pool.submit(gone_wrong, name) for name in failures.SYSTEMS
                     if name != "effect-ledger" and ("PostgreSQL" not in name or "BRILLQ_LEDGER_POSTGRES" in os.environ)}
        if failures.can_jail():
            scenarios["effect-ledger"] = pool.submit(failures.in_a_jail, cache)
        jobs = [(name, freely, pool.submit(rounds, name, first, first + CHUNK - 1, freely)) for name, first, freely in pieces]
        instalments = in_parts(pool, cache)
        totals: dict[tuple[str, bool], Counter[str]] = {}
        for name, freely, job in jobs:
            totals.setdefault((name, freely), Counter()).update(job.result())
        free = {name: totals[name, True] for name in FREELY}
        for name, counts in free.items():
            print(f"{name}: {counts['killed']} processes killed at any moment in {counts['rounds']} rounds")
        return {
            "sources": [workload.SOURCE, parts.LOANS, parts.FINES, {"name": "Hypothesis", "url": "https://pypi.org/project/hypothesis/", "licence": "MPL-2.0",
                                          "version": (HERE / "requirements.txt").read_text().split("hypothesis==")[1].split()[0]}, failures.OTHER],
            "figures": {
                "payments of real models": payments.result(),
                "instalments and partial payments": instalments,
                "failures": {name: job.result() for name, job in scenarios.items()},
                "crash test": {name: dict(totals[name, False]) for name in crash.SYSTEMS},
                "crash test, all processes at once": {
                    name: {k: counts[k] for k in ("rounds", "invoices", *ERRORS, "paid with another amount than recorded",
                                                  "histories with the same head in both verifiers") if k in counts}
                    for name, counts in free.items()},
                "a worker sleeps longer than its lease": stalled(),
                "edits of the file": history.result(),
                "random sequences compared with a model": random_sequences.result()}}


def wilson(found: int, n: int) -> str:
    """A share with its 95% confidence interval."""
    z = 1.959964
    p, d = found / n, 1 + z * z / n
    middle, half = (p + z * z / (2 * n)) / d, z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return f"{found}/{n} = {100 * p:.1f}% ({100 * max(0.0, middle - half):.1f} to {100 * min(1.0, middle + half):.1f})"


def table(figures: dict[str, Any]) -> str:
    real = figures["payments of real models"]
    lines = [f"Payments of real models: {real['runs']} runs, {real['runs with a payment']} with a payment"]
    lines += [f"  runs that paid twice without being asked, {name}: {wilson(*reversed(list(group.values())))}"
              for name, group in real["pipelines"].items()]
    lines += [f"  {name:46} {row['payments']:5} payments in {row['runs']:4} runs, paid with the ledger {row['paid with the ledger']}, "
              f"with recipient and amount as the key {row['paid with recipient and amount as the key']}, "
              f"with hold_repeats_within=3600 {row['paid with hold_repeats_within=3600']}"
              for name, row in real["payments"].items()]
    subjects = real["the subject of an earlier payment as the key, but another amount or recipient"]
    lines.append(f"  the subject of an earlier payment, another amount or recipient: {subjects['payments']} in {subjects['runs']} runs, "
                 f"answered with the recorded result {subjects['answered with the recorded result']}, "
                 f"with must_match refused with the reason {subjects['refused with the reason, with must_match']}")
    for name, group in figures["instalments and partial payments"].items():
        lines.append(f"{name.capitalize()}: {group['payments']} payments of {group['contracts']} contracts, "
                     f"{group['contracts paid in parts']} in parts")
        for key, asked in group["keys"].items():
            lines.append(f"  key: {key}")
            lines += [f"    {what:50} " + ", ".join(f"{answer} {count}" for answer, count in answers.items())
                      for what, answers in asked.items()]
    lines.append(failures.table(figures["failures"]))
    for title in ("crash test", "crash test, all processes at once"):
        for name, counts in figures[title].items():
            lines.append(f"{title.capitalize()}: {name}, {counts['rounds']} rounds")
            lines += [f"  {key:62} {wilson(counts[key], counts['rounds' if key.startswith('rounds') else 'invoices'])}"
                      for key in ERRORS]
            lines += [f"  {key:62} {counts[key]}" for key in ("not paid, although accepted by the bank and within the limit",
                      "a person looked at the statement", "requests with another amount, refused",
                      "paid with another amount than recorded") if key in counts]
    changed = figures["edits of the file"]
    lines.append(f"Edits of the file ({changed['files']} ledgers): found by verify, by the second verifier, of")
    for name, row in [*changed["single edits"].items(), *changed["whole chain computed again"].items(),
                      ("the stored policy is changed", changed["the stored policy is changed"])]:
        lines.append(f"  {name:32} {row['found by verify']:4} {row['found by the second verifier']:4} {row['edits']:4}"
                     + (f"   by a saved head {row['found by a head saved at the end']}" if "found by a head saved at the end" in row else ""))
    return "\n".join(lines)


def differences(old: Any, new: Any, path: str = "") -> list[str]:
    if isinstance(old, dict) and isinstance(new, dict):
        return [line for key in sorted({*old, *new}) for line in differences(old.get(key), new.get(key), f"{path}/{key}")]
    return [] if old == new else [f"{path}: stored {old!r}, measured {new!r}"]


def main() -> int:
    parser = argparse.ArgumentParser(description="Measure what brillQ Ledger promises.")
    parser.add_argument("--check", action="store_true", help="compare with results.json instead of writing it")
    parser.add_argument("--cache", type=Path, default=HERE / ".cache", help="folder for the downloads")
    parser.add_argument("--jobs", type=int, default=os.cpu_count() or 2, help="parts that run at the same time")
    options = parser.parse_args()
    results = json.loads(json.dumps(measure(options.cache.resolve(), options.jobs)))
    stored = HERE / "results.json"
    known = json.loads(stored.read_text(encoding="utf-8"))
    for name in failures.SYSTEMS.keys() - results["figures"]["failures"].keys():
        print(f"{name}: the scenarios of failure are not measured here, so their figures are those of results.json")
        results["figures"]["failures"][name] = known["figures"]["failures"][name]
    results["figures"]["failures"] = {name: results["figures"]["failures"][name] for name in failures.SYSTEMS}
    print(table(results["figures"]))
    if options.check:
        changed = differences(known, results)
        print("\n".join(["", *changed]) if changed else "\nAll figures are those in results.json.")
        return 1 if changed else 0
    stored.write_text(json.dumps(results, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
