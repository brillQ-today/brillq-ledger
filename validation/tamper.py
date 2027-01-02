"""Edit ledger files with plain SQLite. Which edits do ``verify`` and the second verifier find?"""

from __future__ import annotations

import hashlib
import json
import random
import shutil
import sqlite3
import subprocess
from collections.abc import Callable
from contextlib import closing, suppress
from pathlib import Path
from typing import Any

from brillq_ledger import Ledger, LedgerError, NoEffect, OutcomeUnknown, Policy, Rule

HERE = Path(__file__).resolve().parent
STATUSES = ["pending", "approved", "rejected", "expired", "executing", "succeeded", "failed", "unknown"]
FIGURES = {"actions": ["amount", "attempts", "created_at", "decided_at", "started_at", "finished_at", "reserved_at", "expires_at"],
           "events": ["at"]}
EDITS = 400

Database = sqlite3.Connection


class SecondVerifier:
    """chain.mjs, which reads the files with SQLite of Node.js and knows nothing about our code."""

    def __init__(self) -> None:
        self.process = subprocess.Popen(["node", "--no-warnings", str(HERE / "chain.mjs"), "--lines"], text=True,
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    def __call__(self, file: Path) -> dict[str, Any]:
        assert self.process.stdin and self.process.stdout
        self.process.stdin.write(f"{file}\n")
        self.process.stdin.flush()
        return json.loads(self.process.stdout.readline())  # type: ignore[no-any-return]

    def close(self) -> None:
        self.process.communicate()


def verify(file: Path) -> tuple[bool, str]:
    with Ledger(file) as ledger:
        return ledger.verify()


def varied(file: Path) -> None:
    """A ledger with most statuses and with texts that are hard to write in the same way twice."""
    now = [1_767_182_400.125]
    odd = ['plain', 'quo"te \\ back', "line\nbreak\ttab", "\x01\x1f\x7f", "Zażółć gęślą jaźń", "中文 😀", "\u2028\u2029\ufeff", "a\x00b"]

    def fail(_: Any) -> None:
        raise NoEffect("refused: " + odd[1])

    def silent(_: Any) -> None:
        raise OutcomeUnknown(odd[5])

    with Ledger(file, Policy([Rule("allow", max_amount=50), Rule("deny", min_amount=500)]), clock=lambda: now[0]) as ledger:
        for i in range(40):
            now[0] += 1234.5678901
            text = odd[i % len(odd)]
            name = text.replace("\x00", "\x7f")  # an argument and a result may hold a NUL character, a name and a note may not
            action = ledger.propose("pay", {"to": text, "rate": 10.0 ** (i - 20), "n": i, "ok": None}, currency="EUR",
                                    agent=f"agent {name}", amount=[20, "0.10", 700, 120, 33.5][i % 5], category=name)
            with suppress(LedgerError, NoEffect):
                if action.status == "pending" and i % 4:
                    ledger.approve(action.id, by=name, note=name) if i % 4 > 1 else ledger.reject(action.id, by=name, reason=name)
                ledger.execute(action.id, [lambda _, text=text: {"receipt": text, "fee": 0.1}, fail, silent][i % 3])
            if i % 7 == 0 and ledger.get(action.id).status == "unknown":
                ledger.resolve(action.id, "succeeded", by=name, result=[1.5, text])


# ---------------------------------------------------------------------------------------------- single edits

def rows(db: Database, table: str) -> list[int]:
    return [row[0] for row in db.execute(f"SELECT rowid FROM {table} ORDER BY rowid")]


def columns(db: Database, table: str) -> list[str]:
    return [row[1] for row in db.execute(f"PRAGMA table_info({table})")]


def content(db: Database) -> list[Any]:
    """Everything that the ledger has written, byte by byte."""
    return [db.execute("SELECT " + ", ".join(f'typeof("{c}"), hex("{c}")' for c in columns(db, table)) + f" FROM {table} "
                       "ORDER BY rowid").fetchall() for table in ("actions", "events")]


def put(db: Database, table: str, row: int, column: str, value: Any) -> None:
    db.execute(f'UPDATE {table} SET "{column}" = ? WHERE rowid = ?', (value, row))


def old(db: Database, table: str, row: int, column: str) -> Any:
    return db.execute(f'SELECT "{column}" FROM {table} WHERE rowid = ?', (row,)).fetchone()[0]


def change_text(text: str, rng: random.Random) -> str:
    """The text with one letter or digit exchanged for another one."""
    places = [i for i, char in enumerate(text) if char.isascii() and char.isalnum()]
    if not places:
        return text + "x"
    i = rng.choice(places)
    return text[:i] + rng.choice("0123456789" if text[i].isdigit() else "abcdefghijklmnopqrstuvwxyz") + text[i + 1:]


def a_figure(db: Database, rng: random.Random) -> None:
    table = rng.choice(["actions", "events"])
    row, column = rng.choice(rows(db, table)), rng.choice(FIGURES[table])
    value = old(db, table, row, column) or 0
    if column == "amount":
        put(db, table, row, column, str(round(float(value) * rng.choice([0.1, 10]) + rng.randrange(1, 9), 2)))
    else:
        put(db, table, row, column, value + rng.choice([-86400, -1, 1, 3600]))


def a_status(db: Database, rng: random.Random) -> None:
    table = rng.choice(["actions", "events"])
    put(db, table, rng.choice(rows(db, table)), "status", rng.choice(STATUSES))


def an_argument(db: Database, rng: random.Random) -> None:
    table, column = rng.choice([("actions", "args"), ("events", "data")])
    row = rng.choice(rows(db, table))
    put(db, table, row, column, change_text(old(db, table, row, column), rng))


def any_cell(db: Database, rng: random.Random) -> None:
    table = rng.choice(["actions", "events"])
    row, column = rng.choice(rows(db, table)), rng.choice(columns(db, table))
    value = old(db, table, row, column)
    text = str(value)
    put(db, table, row, column, rng.choice([None, "", 0, -1, 1.5, b"\xff", text + " ", text.upper(), change_text(text, rng)]))


def a_row_deleted(db: Database, rng: random.Random) -> None:
    table = rng.choice(["actions", "events"])
    db.execute(f"DELETE FROM {table} WHERE rowid = ?", (rng.choice(rows(db, table)),))


def a_row_inserted(db: Database, rng: random.Random) -> None:
    """A copy of a row under a number or a name of its own."""
    table = rng.choice(["actions", "events"])
    names = columns(db, table)
    row = dict(zip(names, db.execute(f"SELECT * FROM {table} WHERE rowid = ?", (rng.choice(rows(db, table)),)).fetchone(),
                   strict=True))
    row |= {"seq": len(rows(db, table)) + 1} if table == "events" else {"id": rng.randbytes(16).hex(), "key": rng.randbytes(16).hex()}
    db.execute(f"INSERT INTO {table} VALUES ({', '.join('?' * len(names))})", [row[name] for name in names])


def two_events_swapped(db: Database, rng: random.Random) -> None:
    a, b = rng.sample(rows(db, "events"), 2)
    for old_number, new_number in ((a, -1), (b, a), (-1, b)):
        db.execute("UPDATE events SET seq = ? WHERE seq = ?", (new_number, old_number))


def two_actions_mixed(db: Database, rng: random.Random) -> None:
    """Two actions exchange one of their values, for example who gets the money."""
    a, b = rng.sample(rows(db, "actions"), 2)
    column = rng.choice(["agent", "args", "amount", "status", "decided_by", "reason", "result", "budget_state"])
    first, second = old(db, "actions", a, column), old(db, "actions", b, column)
    put(db, "actions", a, column, second)
    put(db, "actions", b, column, first)


SINGLE: dict[str, Callable[[Database, random.Random], None]] = {
    "a figure is changed": a_figure, "a status is changed": a_status, "an argument is changed": an_argument,
    "any cell gets another value": any_cell, "a row is deleted": a_row_deleted, "a row is inserted": a_row_inserted,
    "two events change places": two_events_swapped, "two actions exchange a value": two_actions_mixed}


# ---------------------------------------------------------------------------------------------- the whole chain computed again

def compact(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def compute_again(db: Database) -> None:
    """Give every event the hash that fits the content, as somebody can who knows the format."""
    db.row_factory = sqlite3.Row
    states = {row["id"]: hashlib.sha256(compact(dict(row)).encode()).hexdigest() for row in db.execute("SELECT * FROM actions")}
    events = [dict(row) for row in db.execute("SELECT * FROM events ORDER BY seq")]
    last = {event["action_id"]: event["seq"] for event in events}
    head = "0" * 64
    for event in events:
        if last[event["action_id"]] == event["seq"]:
            event["state_hash"] = states[event["action_id"]]
        payload = compact({k: v for k, v in event.items() if k not in ("prev_hash", "hash")})
        previous, head = head, hashlib.sha256((head + payload).encode()).hexdigest()
        db.execute("UPDATE events SET state_hash = ?, prev_hash = ?, hash = ? WHERE seq = ?",
                   (event["state_hash"], previous, head, event["seq"]))
    db.row_factory = None


def forge_an_amount(db: Database, rng: random.Random) -> int:
    """Another amount in the action and in the event that proposed it. Returns the first event that differs."""
    row = rng.choice([r for r in rows(db, "actions") if old(db, "actions", r, "amount") is not None])
    seq, data = db.execute("SELECT seq, data FROM events WHERE event = 'proposed' AND action_id = "
                           "(SELECT id FROM actions WHERE rowid = ?)", (row,)).fetchone()
    amount = str(float(old(db, "actions", row, "amount")) + rng.randrange(1, 500))
    put(db, "actions", row, "amount", amount)
    put(db, "events", seq, "data", compact(json.loads(data) | {"amount": amount}))
    compute_again(db)
    return int(seq)


def forge_a_removal(db: Database, rng: random.Random) -> int:
    """An action and all of its events are gone, and the other events are numbered again."""
    action = old(db, "actions", rng.choice(rows(db, "actions")), "id")
    first = db.execute("SELECT MIN(seq) FROM events WHERE action_id = ?", (action,)).fetchone()[0]
    db.execute("DELETE FROM actions WHERE id = ?", (action,))
    db.execute("DELETE FROM events WHERE action_id = ?", (action,))
    for number, seq in enumerate(rows(db, "events"), 1):
        db.execute("UPDATE events SET seq = ? WHERE seq = ?", (number, seq))
    db.execute("UPDATE sqlite_sequence SET seq = ? WHERE name = 'events'", (len(rows(db, "events")),))
    compute_again(db)
    return int(first)


FORGED = {"an amount is changed": forge_an_amount, "an action is removed": forge_a_removal}


def saved_head(file: Path) -> tuple[int, str]:
    """What the README advises to keep elsewhere: the number of events and the head that ``verify`` prints."""
    ok, message = verify(file)
    assert ok, message
    return int(message.split(" ")[0]), message.split(" ")[-1]


def still_there(file: Path, saved: tuple[int, str]) -> bool:
    """Whether the event with the saved number still has the saved hash, as ``export`` shows it."""
    with Ledger(file) as ledger:
        events = ledger.events()
    return len(events) >= saved[0] and str(events[saved[0] - 1]["hash"]).startswith(saved[1])


def change_the_policy(db: Database, rng: random.Random) -> None:
    """Another limit in the policy that is stored next to the history."""
    policy = json.loads(db.execute("SELECT value FROM meta WHERE key = 'policy'").fetchone()[0])
    policy["budgets"] = [{"limit": rng.randrange(10_000, 1_000_000), "currency": "EUR"}]
    db.execute("UPDATE meta SET value = ? WHERE key = 'policy'", (json.dumps(policy),))


class Copies:
    """Edited copies of the ledger files. Every copy has a folder of its own, because SQLite puts files next to it."""

    def __init__(self, files: list[Path], folder: Path) -> None:
        self.files, self.folder, self.second = files, folder, SecondVerifier()

    def edited(self, kind: str, i: int, edit: Callable[[Database, random.Random], Any]) -> tuple[Path, Path, Any]:
        """The original, a copy with an edit that really changes something, and what the edit returned."""
        rng = random.Random(f"{kind} {i}")
        while True:
            original = rng.choice(self.files)
            shutil.rmtree(self.folder, ignore_errors=True)
            self.folder.mkdir()
            copy = self.folder / "ledger.db"
            shutil.copyfile(original, copy)
            with closing(sqlite3.connect(copy, isolation_level=None)) as db:
                db.execute("PRAGMA synchronous = OFF")
                before = content(db)
                try:
                    result = edit(db, rng)
                except sqlite3.IntegrityError:
                    continue  # SQLite itself does not allow this edit
                if edit is change_the_policy or content(db) != before:
                    return original, copy, result

    def count(self, kind: str, edit: Callable[[Database, random.Random], Any]) -> dict[str, int]:
        found = {"edits": EDITS, "found by verify": 0, "found by the second verifier": 0}
        for i in range(EDITS):
            _, copy, _ = self.edited(kind, i, edit)
            found["found by verify"] += not verify(copy)[0]
            found["found by the second verifier"] += not self.second(copy)["ok"]
        return found

    def count_forged(self, kind: str, forge: Callable[[Database, random.Random], int]) -> dict[str, int]:
        """The same for somebody who computes the whole chain again, and what a saved head finds then."""
        found = {"edits": EDITS, "found by verify": 0, "found by the second verifier": 0, "found by a head saved at the end": 0,
                 "edits before the middle": 0, "found by a head saved in the middle": 0,
                 "edits after the middle": 0, "after the middle, found by a head saved in the middle": 0}
        for i in range(EDITS):
            original, copy, first = self.edited(kind, i, forge)
            found["found by verify"] += not verify(copy)[0]
            found["found by the second verifier"] += not self.second(copy)["ok"]
            found["found by a head saved at the end"] += not still_there(copy, saved_head(original))
            with Ledger(original) as ledger:
                half = len(ledger.events()) // 2
                middle = (half, str(ledger.events()[half - 1]["hash"])[:16])
            noticed = not still_there(copy, middle)
            if first <= half:
                found["edits before the middle"] += 1
                found["found by a head saved in the middle"] += noticed
            else:
                found["edits after the middle"] += 1
                found["after the middle, found by a head saved in the middle"] += noticed
        return found


def measure(ledgers: list[Path], folder: Path) -> dict[str, Any]:
    """``ledgers`` are files of the crash test. They are only copied."""
    odd = folder / "varied.db"
    varied(odd)
    files = [odd, *ledgers]
    copies = Copies(files, folder / "copy")
    answers = {file: copies.second(file) for file in files}
    same = sum(answer["ok"] and saved_head(file) == (answer["events"], answer["head"][:16]) for file, answer in answers.items())
    out = {"files": len(files), "both verifiers accept the file and come to the same head": same,
           "single edits": {kind: copies.count(kind, edit) for kind, edit in SINGLE.items()},
           "whole chain computed again": {kind: copies.count_forged(kind, forge) for kind, forge in FORGED.items()},
           "the stored policy is changed": copies.count("policy", change_the_policy)}
    copies.second.close()
    return out
