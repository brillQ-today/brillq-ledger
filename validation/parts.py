"""Instalments of real loans and real payments in parts, sent through the ledger under different keys.

Every payment is asked for twice. The first request is the one that the contract wants. The second is what an agent that
repeats or confuses itself would send: in turn the same with the date of the next day, with the amount of another
contract, with another currency and, for the loans, with the recipient of another contract.
"""

from __future__ import annotations

import csv
import lzma
import struct
from collections import Counter
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from functools import cache
from pathlib import Path
from typing import Any

from workload import checkout

from brillq_ledger import ApprovalRequired, KeyConflict, Ledger, Policy

LOANS = {"name": "PKDD'99 Discovery Challenge, financial data (Berka)", "url": "https://github.com/zhouxu-ds/loan-default-prediction",
         "commit": "0e2351e8de14bab230cd9176678f103c8f05521c", "licence": "none named"}
FINES = {"name": "Road Traffic Fine Management Process (de Leoni & Mannhardt, 2015), in eventdataR",
         "url": "https://github.com/bupaverse/eventdataR", "commit": "b766ace34a580a37d930d285fef08f38c321d26f",
         "licence": "4TU General Terms of Use, the package MIT"}
MONEY = ("recipient", "amount", "currency")


@dataclass(frozen=True)
class Part:
    """One payment of a contract."""

    contract: str
    number: int
    recipient: str
    amount: float
    currency: str
    date: str


# ---------------------------------------------------------------------------------------------- the data

def month_after(start: date, months: int) -> date:
    years, month = divmod(start.month - 1 + months, 12)
    return date(start.year + years, month + 1, min(start.day, 28))


@cache
def loans(downloads: Path) -> list[Part]:
    """Every instalment of every loan. Amount and recipient are those of the standing order that pays the loan back."""
    folder = checkout(downloads / "loans", LOANS, "/data/loan.asc", "/data/order.asc") / "data"

    def rows(name: str) -> Iterator[dict[str, str]]:
        with (folder / name).open(encoding="ascii", newline="") as file:
            yield from csv.DictReader(file, delimiter=";")

    orders = {row["account_id"]: row for row in rows("order.asc") if row["k_symbol"] == "UVER"}
    parts = []
    for loan in rows("loan.asc"):
        order = orders[loan["account_id"]]
        start = datetime.strptime("19" + loan["date"], "%Y%m%d").date()
        parts += [Part(f"loan {loan['loan_id']}", number, f"{order['account_to']}/{order['bank_to']}", float(order["amount"]), "CZK",
                       month_after(start, number).isoformat()) for number in range(1, int(loan["duration"]) + 1)]
    return parts


@cache
def fines(downloads: Path) -> list[Part]:
    """Every payment of every fine that was paid, some of them in two or three parts. The data have no recipient."""
    folder = checkout(downloads / "fines", FINES, "/data/traffic_fines.rda") / "data"
    table = frame(folder / "traffic_fines.rda")
    paid: Counter[str] = Counter()
    parts = []
    for fine, activity, amount, at in zip(*(table[name] for name in ("case_id", "activity", "paymentamount", "timestamp")), strict=True):
        if activity == "Payment":
            paid[fine] += 1  # the amounts are given in tenths, the rows of a fine in the order of time
            parts.append(Part(f"fine {fine}", paid[fine], "the city", amount / 10, "EUR", datetime.fromtimestamp(at, UTC).date().isoformat()))
    return parts


def frame(file: Path) -> dict[str, list[Any]]:
    """The columns of the table in an R file: the few kinds of data that this one holds."""
    data = lzma.decompress(file.read_bytes())
    if data[:7] != b"RDX2\nX\n":
        raise ValueError(f"{file.name} is not in the format that this script reads")
    place, symbols = 19, []

    def numbers(kind: str, count: int = 1) -> list[Any]:
        nonlocal place
        form = f">{count}{kind}"
        place += struct.calcsize(form)
        return list(struct.unpack_from(form, data, place - struct.calcsize(form)))

    def item() -> Any:
        nonlocal place
        flags = numbers("i")[0]
        kind = flags & 255
        if kind == 254:  # nothing
            return None
        if kind == 255:  # a name that has come before
            return symbols[(flags >> 8) - 1]
        if kind == 1:  # a name
            symbols.append(item())
            return symbols[-1]
        if kind == 2:  # pairs of a name and a value
            pairs = {}
            while kind == 2:
                if flags & 512:
                    item()
                name = item() if flags & 1024 else ""
                pairs[name] = item()
                flags = numbers("i")[0]
                kind = flags & 255
            return pairs
        size = numbers("i")[0]
        if kind == 9:  # a text
            place += max(size, 0)
            return data[place - size:place].decode("utf-8") if size >= 0 else None
        if kind in (10, 13):
            values = numbers("i", size)
        elif kind == 14:
            values = numbers("d", size)
        elif kind in (16, 19):
            values = [item() for _ in range(size)]
        else:
            raise ValueError(f"{file.name} holds data of kind {kind}, which this script does not read")
        about = item() if flags & 512 else {}
        if "levels" in about:  # a word for every whole number
            values = [about["levels"][value - 1] if value > 0 else None for value in values]
        return dict(zip(about["names"], values, strict=True)) if kind == 19 else values

    columns: dict[str, list[Any]] = next(iter(item().values()))
    return columns


# ---------------------------------------------------------------------------------------------- the requests

def confused(parts: list[Part]) -> list[tuple[str, Part]]:
    """For every payment the request that comes after it. What is wrong in it is right for another contract."""
    kinds = ["date", "amount", "currency", *(["recipient"] if len({part.recipient for part in parts}) > 1 else [])]
    out = []
    for place, part in enumerate(parts):
        kind = kinds[place % len(kinds)]
        if kind == "date":
            other: Any = (date.fromisoformat(part.date) + timedelta(days=1)).isoformat()
        elif kind == "currency":
            other = "EUR" if part.currency == "CZK" else "CZK"
        else:
            after = (parts[(place + step) % len(parts)] for step in range(1, len(parts)))
            other = next(getattr(next_, kind) for next_ in after
                         if next_.contract != part.contract and getattr(next_, kind) != getattr(part, kind))
        out.append((kind, replace(part, **{kind: other})))
    return out


KEYS: dict[str, dict[str, Any]] = {
    "none, every argument counts": {},
    "the contract": {"key": "contract"},
    "the contract, with must_match for the money": {"key": "contract", "must_match": MONEY},
    "the contract, with must_match for everything": {"key": "contract", "must_match": "*"},
    "the contract and the number": {"key": lambda asked: (asked["contract"], asked["number"])},
    "the contract and the number, with must_match for the money": {
        "key": lambda asked: (asked["contract"], asked["number"]), "must_match": MONEY},
}


class Desk:
    """An agent's tool behind the ledger, and the bank that writes down what reaches it."""

    def __init__(self, policy: Policy, key: str) -> None:
        self.ledger = Ledger(policy=policy)
        self.bank: list[Part] = []

        @self.ledger.guard(agent="accounts", amount="amount", currency="currency", **KEYS[key])
        def pay(contract: str, number: int, recipient: str, amount: float, currency: str, date: str) -> str:
            self.bank.append(Part(contract, number, recipient, amount, currency, date))
            return f"paid {amount} {currency} to {recipient}"

        self.pay = pay

    def ask(self, part: Part) -> str:
        before = len(self.bank)
        try:
            self.pay(**vars(part))
        except KeyConflict:
            return "refused with the reason"
        return "paid" if len(self.bank) > before else "answered with the recorded result"

    def close(self) -> None:
        """What the bank was told has to be what the ledger says, for every payment."""
        said = [Part(**action.args) for action in self.ledger.history(status="succeeded", limit=-1, oldest_first=True)]
        if said != self.bank or not self.ledger.verify()[0]:
            raise AssertionError("the bank and the ledger do not agree")
        self.ledger.close()


def under_a_key(parts: list[Part], requests: list[tuple[str, Part]], key: str) -> Counter[tuple[str, str]]:
    """What becomes of the wanted payments and of the requests that follow them."""
    desk = Desk(Policy(default="allow"), key)
    answers: Counter[tuple[str, str]] = Counter()
    for part, (kind, again) in zip(parts, requests, strict=True):
        answers["wanted", desk.ask(part)] += 1
        answers["again with another date" if kind == "date" else "again with another amount, currency or recipient", desk.ask(again)] += 1
    desk.close()
    return answers


def after_an_approval(parts: list[Part], requests: list[tuple[str, Part]]) -> Counter[tuple[str, str]]:
    """A person approves every payment. The agent comes back with other data first, then with the approved ones."""
    desk = Desk(Policy(default="approve"), "the contract and the number")  # without must_match
    answers: Counter[tuple[str, str]] = Counter()
    for part, (_, other) in zip(parts, requests, strict=True):
        with suppress(ApprovalRequired):
            desk.pay(**vars(part))
        desk.ledger.approve(desk.ledger.pending()[0].id, by="anna")
        answers["with other data than the approved ones", desk.ask(other)] += 1
        answers["with the approved data", desk.ask(part)] += 1
    desk.close()
    return answers


SETS = {"instalments of loans": loans, "payments of fines": fines}
APPROVAL = "after an approval, the contract and the number as the key"
PIECES = 4


def about(downloads: Path, name: str) -> dict[str, int]:
    parts = SETS[name](downloads)
    of = Counter(part.contract for part in parts)
    first = {part.contract: part.amount for part in parts if part.number == 1}
    return {"contracts": len(of), "payments": len(parts), "contracts paid in parts": sum(n > 1 for n in of.values()),
            "later parts": len(parts) - len(of),
            "later parts with the amount of the first": sum(part.number > 1 and part.amount == first[part.contract] for part in parts)}


def measure(downloads: Path, name: str, key: str, piece: int) -> Counter[tuple[str, str]]:
    """One of the pieces into which the contracts are divided, so that several processes can share the work."""
    parts = SETS[name](downloads)
    contracts = list(dict.fromkeys(part.contract for part in parts))
    mine = {contract for place, contract in enumerate(contracts) if place % PIECES == piece}
    chosen = [(part, request) for part, request in zip(parts, confused(parts), strict=True) if part.contract in mine]
    work, requests = [part for part, _ in chosen], [request for _, request in chosen]
    return after_an_approval(work, requests) if key == APPROVAL else under_a_key(work, requests, key)
