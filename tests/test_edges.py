"""Cases at the edge: a busy database, a transaction that ended by itself, budgets for one agent or category,
pictures of long or bare histories, and input that no ledger should take."""

import itertools
import json
import os
import pathlib
import random
import re
import sqlite3
import subprocess
import sys
from decimal import Decimal

import pytest
from test_report import check

from brillq_ledger import (
    APPROVED,
    REJECTED,
    ActionRejected,
    Budget,
    Ledger,
    LedgerError,
    Policy,
    Request,
    Rule,
    store,
    visual,
)
from brillq_ledger.cli import main


class Busy:
    """A database connection that is busy for the first calls."""

    def __init__(self, times, message="database is locked"):
        self.times, self.message, self.asked = times, message, 0

    def execute(self, statement):
        self.asked += 1
        if self.asked <= self.times:
            raise sqlite3.OperationalError(self.message)


def opening(connection):
    store._enable_wal(connection)
    return connection.asked


@pytest.mark.sqlite
def test_opening_waits_while_another_process_holds_the_database(monkeypatch):
    assert opening(Busy(3)) == 4
    with pytest.raises(sqlite3.OperationalError, match="disk"):
        opening(Busy(1, "disk I/O error"))
    moments = iter([0.0, 10.0, 29.0, 31.0])
    monkeypatch.setattr(store.time, "monotonic", lambda: next(moments))
    monkeypatch.setattr(store.time, "sleep", lambda seconds: None)
    with pytest.raises(sqlite3.OperationalError, match="locked"):  # after half a minute it gives up
        opening(Busy(10**6))


@pytest.mark.sqlite
def test_a_file_that_another_program_holds_is_not_called_damaged(tmp_path, monkeypatch):
    path = tmp_path / "ledger.db"
    with Ledger(path) as ledger:
        ledger.propose("note", {})
    other = sqlite3.connect(path)
    other.execute("PRAGMA journal_mode=DELETE")  # as a copying program or a repair tool would leave it
    monkeypatch.setattr(store, "_enable_wal", lambda conn: None)
    ledger = Ledger(path)
    ledger._store._conn.execute("PRAGMA busy_timeout=0")
    assert ledger.verify()[0]
    other.execute("BEGIN EXCLUSIVE")
    with pytest.raises(sqlite3.OperationalError, match="locked"):  # busy, not damaged
        ledger.verify()
    other.close()
    ledger.close()


def test_an_error_keeps_its_name_when_the_transaction_is_already_over(tmp_path):
    with Ledger(tmp_path / "ledger.db") as ledger:
        with pytest.raises(LookupError, match="the real reason"), ledger._tx() as (db, _):
            db.execute("ROLLBACK")  # what SQLite does by itself when the disk is full
            raise LookupError("the real reason")
        assert ledger.propose("note", {}).status == "pending" and ledger.verify()[0]  # and it still works


def test_budgets_for_one_agent_or_one_category(tmp_path):
    policy = Policy(rules=[Rule("allow")], budgets=[
        Budget(limit=100, currency="EUR", period="total", agent="intern-*", name="interns"),
        Budget(limit=50, currency="EUR", period="total", category="travel", name="travel")])
    with Ledger(tmp_path / "ledger.db", policy) as ledger:
        def pay(number, amount, **about):
            return ledger.run("pay", {"invoice": number}, lambda invoice: "paid", amount=amount, **about)

        assert pay(1, 500, agent="manager", category="office") == "paid"  # no budget speaks of this one
        assert pay(2, 90, agent="intern-7", category="office") == "paid"
        with pytest.raises(ActionRejected, match="interns"):
            pay(3, 20, agent="intern-8", category="office")
        assert pay(4, 40, agent="manager", category="travel") == "paid"
        with pytest.raises(ActionRejected, match="travel"):
            pay(5, 20, agent="manager", category="travel")
        spent = {row["budget"]: str(row["spent"]) for row in ledger.budgets()}
    assert spent == {"interns": "90", "travel": "40"}


def both(path):
    with Ledger(path) as ledger:
        stage, html = visual.draw(ledger), visual.report(ledger)
    check(stage, html)
    return stage.svg("light"), html


@pytest.mark.sqlite
def test_a_change_far_back_in_a_long_history_is_still_shown(tmp_path):
    path = tmp_path / "ledger.db"
    with Ledger(path, Policy(rules=[Rule("allow")])) as ledger:
        for number in range(40):
            ledger.run("notify", {"ticket": f"T-{number:03}"}, lambda ticket: "sent")
    picture, html = both(path)
    assert "T-039" in picture and "T-003" not in picture and "Budgets" not in html
    raw = sqlite3.connect(path)
    raw.execute("UPDATE events SET data = replace(data, 'T-003', 'T-999') WHERE data LIKE '%T-003%'")
    raw.commit()
    raw.close()
    picture, _ = both(path)
    assert "The history was altered" in picture and "T-003" in picture and "T-039" not in picture


def test_a_ledger_without_a_policy_asks_a_person(tmp_path):
    with Ledger(tmp_path / "ledger.db") as ledger, pytest.raises(LedgerError):
        ledger.run("pay", {"to": "acme"}, lambda to: "paid", amount=5)


# ---------------------------------------------------------------------------------------------- names in a policy

NAMES = ["bot[1]", "crew[intern]", "what?", "a[!b]c", "[abc]", "x]y", "back\\slash", "dot.", "a|b", "^a$", "(a)", "a+b", "{n}", "line\nbreak", "zoë"]


@pytest.mark.parametrize("name", NAMES)
def test_a_name_in_a_policy_means_itself(name):
    request = Request(name, name, {}, Decimal(5), "EUR", None)
    for pattern, fits in ((name, True), (name[:1] + "*", True), ("*" + name[-1:], True), ("*", True), (name + "*", True), (name + "?", False),
                          (name[:-1], False), (name.upper() + "!", False)):
        assert Rule("allow", action=pattern).matches(request) is fits and Rule("allow", agent=pattern).matches(request) is fits, pattern
        assert Budget(max_count=1, action=pattern).applies(request) is fits and Budget(max_count=1, agent=pattern).applies(request) is fits, pattern
    other = Request("bot1", "crewi", {}, Decimal(5), "EUR", None)  # what a pattern of a shell would take for "bot[1]" and "crew[intern]"
    assert not Rule("allow", agent="bot[1]").matches(other) and not Budget(max_count=1, action="crew[intern]").applies(other)


def test_only_the_star_stands_for_something_else():
    def fits(pattern, name):
        return Rule("allow", action=pattern).matches(Request("agent", name, {}, None, None, None))

    assert all(fits("search_*", name) for name in ("search_web", "search_", "search_a\nb")) and not fits("search_*", "search")
    assert fits("a*b*c", "abc") and fits("a*b*c", "a1b2c") and not fits("a*b*c", "a1c2b") and fits("**", "") and fits("*", "")
    assert fits("*.*", "a.b") and not fits("*.*", "ab") and not fits("a?", "ab") and fits("a?", "a?") and not fits("[ab]", "a")
    assert fits("ab*ba", "abba") and not fits("ab*ba", "aba") and fits("*ab*", "xaab") and fits("a*ab", "aab")
    words = ["".join(letters) for length in range(5) for letters in itertools.product("ab", repeat=length)]
    for pattern in ("".join(letters) for length in range(1, 6) for letters in itertools.product("ab*", repeat=length)):
        meant = re.compile(pattern.replace("*", "[ab]*"))
        assert [word for word in words if fits(pattern, word)] == [word for word in words if meant.fullmatch(word)], pattern


def test_a_category_is_a_name_like_the_others():
    def asked(category):
        return Request("agent", "pay", {}, Decimal(5), "EUR", category)

    for about in (lambda category: Rule("deny", category=category).matches, lambda category: Budget(max_count=1, category=category).applies):
        assert about("food*")(asked("food")) and about("food*")(asked("food/meat")) and not about("food*")(asked("travel"))
        assert not about("food*")(asked(None)) and about("*")(asked("travel")) and about("*")(asked(None)) and about("food[1]")(asked("food[1]"))


def test_a_limit_for_an_agent_with_brackets_in_its_name_holds():
    policy = Policy([Rule("deny", "pay", agent="crew[intern]"), Rule("allow")], [Budget(100, currency="EUR", agent="bot[1]")])
    ledger = Ledger(policy=policy)

    def pay(agent, number, amount):
        return ledger.propose("pay", {"invoice": number}, amount=amount, currency="EUR", agent=agent).status

    assert [pay("bot[1]", 1, 60), pay("bot[1]", 2, 60), pay("bot1", 3, 300), pay("crew[intern]", 4, 5), pay("crewi", 5, 5)] == [
        APPROVED, REJECTED, APPROVED, REJECTED, APPROVED]
    assert ledger.budgets()[0]["reserved"] == "60"


# ---------------------------------------------------------------------------------------------- what a ledger is opened with

@pytest.mark.parametrize("path", [None, 5, 2.5, True, b"ledger.db", ["ledger.db"], {"path": "ledger.db"}, object])
def test_a_ledger_is_kept_where_a_text_or_a_path_says(path, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(TypeError, match=f"path must be a str or an os.PathLike, got {type(path).__name__}: "):
        Ledger(path)
    assert os.listdir(tmp_path) == []  # and no file with the name None


def test_a_path_may_be_any_object_that_stands_for_one(tmp_path, kept_in, monkeypatch):
    monkeypatch.chdir(tmp_path)  # where a wrong name would end

    class Place:
        def __fspath__(self):
            return str(tmp_path / "own.db")

    class Bytes:
        def __fspath__(self):
            return b"ledger.db"

    for path in (tmp_path / "ledger.db", pathlib.PurePath(tmp_path / "pure.db"), Place()):
        with Ledger(path, Policy(default="allow")) as ledger:
            assert ledger.propose("note").status == APPROVED
    with pytest.raises(TypeError, match=r"path must be a str or an os\.PathLike, got Bytes"):
        Ledger(Bytes())


@pytest.mark.parametrize(("about", "error", "words"), [
    ({"policy": {"default": "allow"}}, TypeError, "policy must be a Policy, got dict: {'default': 'allow'}"),
    ({"policy": []}, TypeError, "policy must be a Policy, got list: []"),
    ({"policy": "allow"}, TypeError, "policy must be a Policy, got str: 'allow'"),
    ({"clock": 1_700_000_000}, TypeError, "clock must be a function that returns the seconds since 1970, got int: 1700000000"),
    ({"lease": "300"}, ValueError, "lease must be a number of seconds, got '300'"),
    ({"lease": -1}, ValueError, "lease must be a number of seconds, got -1"),
    ({"lease": None}, ValueError, "lease must be a number of seconds, got None"),
])
def test_what_a_ledger_is_made_with_is_checked_before_any_file_is_made(about, error, words, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(error, match=re.escape(words)):
        Ledger("ledger.db", **about)
    assert os.listdir(tmp_path) == []


def test_a_policy_that_was_made_wrong_afterwards_is_not_stored(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    policy = Policy([Rule("allow")], [Budget(max_count=5)])
    policy.budgets[0].max_count = "5"
    with pytest.raises(ValueError, match="max_count of a budget must be a whole number, got str: '5'"):
        Ledger("ledger.db", policy)
    assert os.listdir(tmp_path) == []


# ---------------------------------------------------------------------------------------------- what is asked for

def asking(ledger):
    """The three ways to ask for an action, each with the same options."""
    def guarded(action, args, **about):
        key, currency = about.pop("key", None), about.pop("currency", None)
        more = {name: about.pop(name) for name in ("amount",) if name in about}
        tool = ledger.guard(action, key=None if key is None else (lambda values: key), amount=(lambda values: more["amount"]) if more else None,
                            currency=None if currency is None else (lambda values: currency), **about)(lambda **order: "done")
        return tool(**args)

    return [ledger.propose, lambda action, args, **about: ledger.run(action, args, lambda act: "done", **about), guarded]


@pytest.mark.parametrize(("about", "words"), [
    ({"agent": None}, "agent must be a text, got NoneType: None"),
    ({"agent": 7}, "agent must be a text, got int: 7"),
    ({"agent": ["buyer"]}, "agent must be a text, got list: ['buyer']"),
    ({"key": 5}, "key must be a text, got int: 5"),
    ({"key": b"INV-1"}, "key must be a text, got bytes: b'INV-1'"),
    ({"key": ("INV", 1)}, "key must be a text, got tuple: ('INV', 1)"),
    ({"currency": 978}, "currency must be a text, got int: 978"),
    ({"category": ["travel"]}, "category must be a text, got list: ['travel']"),
])
def test_a_name_of_another_type_is_refused_before_anything_is_recorded(about, words):
    ledger = Ledger(policy=Policy(default="allow"))
    for ask in asking(ledger)[:2 if "key" in about else 3]:  # the key of a guarded tool may be any value: it is not stored as it is
        with pytest.raises(TypeError, match=re.escape(words)):
            ask("pay", {"to": "acme"}, **about)
    for action in (None, 5, b"pay"):
        with pytest.raises(TypeError, match="action must be a text, got "):
            ledger.propose(action, {"to": "acme"})
    for args in ([("to", "acme")], "to=acme", 5):
        with pytest.raises(TypeError, match="args must be a mapping of names to values, got "):
            ledger.propose("pay", args)
    assert ledger.history() == [] and ledger.events() == []


def test_who_asks_and_who_decides_has_a_name():
    ledger = Ledger(policy=Policy([Rule("allow", "pay"), Rule("approve")]))
    for ask in asking(ledger):
        with pytest.raises(ValueError, match="agent must not be empty"):
            ask("pay", {"to": "acme"}, agent="")
        with pytest.raises(ValueError, match="action must not be empty"):
            ask(" ", {"to": "acme"}, agent="buyer")
    assert ledger.history() == []
    waiting = ledger.propose("refund", {"to": "acme"})
    for decide in (ledger.approve, ledger.reject, lambda id, by: ledger.resolve(id, "failed", by=by)):
        with pytest.raises(ValueError, match="by must not be empty"):
            decide(waiting.id, by=" ")
    assert ledger.get(waiting.id) == waiting


def test_a_guard_says_at_once_what_it_cannot_take():
    ledger = Ledger(policy=Policy(default="allow"))
    for about, words in (({"agent": None}, "agent must be a text"), ({"category": 5}, "category must be a text"), ({"agent": "a\0"}, "NUL character"),
                         ({"action": "p" * 151}, "action must have at most 150 characters, got 151")):
        with pytest.raises((TypeError, ValueError), match=words):
            ledger.guard(**about)(lambda to: "done")
    for about in ({"amount": 5}, {"currency": 978}, {"key": ["invoice"]}):
        with pytest.raises(TypeError, match="must be the name of an argument or a function of the arguments, got "):
            ledger.guard(**about)


def worst(length, seed):
    """A text that no store can make shorter: so many characters of four bytes each, none twice in a row."""
    return "".join(random.Random(seed).sample([chr(point) for point in range(0x10000, 0x10400)], length))


@pytest.mark.parametrize(("about", "words"), [
    ({"agent": "buy\0er"}, "agent must not contain a NUL character, got 'buy\\x00er'"),
    ({"key": "INV-1\0"}, "key must not contain a NUL character"),
    ({"currency": "E\0R"}, "currency must not contain a NUL character"),
    ({"category": "\0"}, "category must not contain a NUL character"),
    ({"agent": "a" * 151}, "agent must have at most 150 characters, got 151"),
    ({"currency": "E" * 151}, "currency must have at most 150 characters, got 151"),
    ({"category": "c" * 151}, "category must have at most 150 characters, got 151"),
    ({"key": "k" * 501}, "key must have at most 500 characters, got 501"),
    ({"key": "k" * 3000}, "key must have at most 500 characters, got 3000"),
])
def test_what_one_store_cannot_keep_is_refused_by_both(about, words):
    ledger = Ledger(policy=Policy(default="allow"))
    for ask in asking(ledger)[:2 if "key" in about else 3]:
        with pytest.raises(ValueError, match=re.escape(words)):
            ask("pay", {"to": "acme"}, **about)
    for action, why in (("p\0y", "action must not contain a NUL character"), ("p" * 151, "action must have at most 150 characters, got 151")):
        with pytest.raises(ValueError, match=why):
            ledger.propose(action, {"to": "acme"})
    assert ledger.history() == [] and ledger.events() == []


def test_the_words_of_a_person_hold_no_nul_character_either():
    ledger = Ledger(policy=Policy())
    waiting = ledger.propose("pay", {"to": "acme"})
    for decide, words in ((lambda: ledger.approve(waiting.id, by="an\0na"), "by must not"), (lambda: ledger.approve(waiting.id, by="anna", note="\0"), "note must not"),
                          (lambda: ledger.reject(waiting.id, by="\0"), "by must not"), (lambda: ledger.reject(waiting.id, by="anna", reason="no\0"), "reason must not"),
                          (lambda: ledger.resolve(waiting.id, "failed", by="\0"), "by must not"), (lambda: ledger.resolve(waiting.id, "failed", by="a", note="\0"), "note must not")):
        with pytest.raises(ValueError, match=f"{words} contain a NUL character"):
            decide()
    for decide in (lambda: ledger.approve(waiting.id, by=None), lambda: ledger.reject(waiting.id, by=7), lambda: ledger.resolve(waiting.id, "failed", by=b"anna")):
        with pytest.raises(TypeError, match="by must be a text, got "):
            decide()
    assert ledger.get(waiting.id).status == "pending" and [event["event"] for event in ledger.events()] == ["proposed"]
    for wrong in ("no\0such", 5, None, b"id"):
        with pytest.raises(LedgerError, match="no action with id"):
            ledger.get(wrong)
    with pytest.raises(ValueError, match="NUL character"):
        ledger.history(agent="a\0")
    assert ledger.ids("no") == [] and ledger.history(agent="nobody") == []


def test_the_longest_names_and_the_longest_key_are_kept_by_both_stores(tmp_path):
    names = {name: worst(150, seed) for seed, name in enumerate(("agent", "currency", "category"))}
    action, key = worst(150, 7), worst(500, 8)
    policy = Policy([Rule("allow")], [Budget(max_count=3, action=action, agent=names["agent"], category=names["category"], currency=names["currency"])])
    with Ledger(tmp_path / "ledger.db", policy) as ledger:
        assert ledger.run(action, {"to": "acme"}, lambda act: "done", amount="9" * 30 + "." + "9" * 30, key=key, **names) == "done"
        assert ledger.propose(action, {"to": "globex"}, amount=1, key=key[::-1], **names).status == APPROVED
    with Ledger(tmp_path / "ledger.db") as ledger:
        first = ledger.get(key)
        assert (first.agent, first.action, first.currency.upper(), first.category) == (names["agent"], action, names["currency"].upper(), names["category"])
        assert ledger.budgets()[0]["count"] == 1 and ledger.budgets()[0]["reserved_count"] == 1 and ledger.verify()[0]


# ---------------------------------------------------------------------------------------------- amounts beyond all measure

LARGE = ["1e1000000", "1E+31", 10**30, "9" * 31, Decimal("1e-31"), "0." + "0" * 30 + "1", 10**5000, 1e300, "1e-1000000", Decimal("1e999999")]


@pytest.mark.parametrize("amount", LARGE, ids=[f"{type(amount).__name__} {number}" for number, amount in enumerate(LARGE)])
def test_an_amount_beyond_all_measure_is_refused_when_it_is_asked_for(amount):
    ledger = Ledger(policy=Policy([Rule("allow")], [Budget(max_count=20, period="total")]))
    for ask in asking(ledger):
        with pytest.raises(ValueError, match="amount must have at most 30 digits before the point and 30 after it, got ") as refused:
            ask("refund", {"order": 1}, amount=amount)
        assert len(str(refused.value)) < 150  # and the message does not repeat a number of a million digits
    assert ledger.history() == [] and ledger.budgets()[0]["count"] == 0
    for limit in ({"limit": amount, "currency": "EUR"}, {"max_count": 1}):
        with pytest.raises(ValueError, match="an amount in the policy has at most 30 digits before the point and 30 after it, got "):
            Policy([Rule("allow", max_amount=amount)] if "max_count" in limit else [], [Budget(**limit)])


def test_a_whole_number_beyond_all_measure_is_refused_without_the_c_library_for_decimals():
    """Some builds of Python come without it, and the one written in Python converts no number of thousands of digits."""
    program = """
import sys
sys.modules.pop("decimal", None)  # what measures the tests may have loaded it
sys.modules["_decimal"] = None
from decimal import Decimal
from brillq_ledger import Budget, Ledger, Policy, Rule
for number in (10**5000, -10**5000):
    for ask in (lambda: Ledger(policy=Policy()).propose("refund", {}, amount=number), lambda: Budget(number, currency="EUR"), lambda: Rule("allow", max_amount=number)):
        try:
            ask()
        except ValueError as refused:
            print(refused)
ledger = Ledger(policy=Policy([Rule("allow", max_amount=10**30 - 1)]))
print(ledger.propose("refund", {}, amount=10**30 - 1).amount, hasattr(Decimal, "__slots__"))
"""
    done = subprocess.run([sys.executable, "-c", program], capture_output=True, text=True, timeout=120)
    lines = done.stdout.splitlines()
    assert done.returncode == 0 and len(lines) == 7, done.stderr
    assert all("at most 30 digits before the point" in line for line in lines[:3]) and "zero or more" in lines[3]
    assert lines[-1] == "9" * 30 + " True"


def test_sums_of_the_largest_amounts_are_exact():
    most = Decimal("9" * 30)
    ledger = Ledger(policy=Policy([Rule("allow")], [Budget(most, "total", "EUR")]))

    def pay(number, amount):
        return ledger.propose("pay", {"invoice": number}, amount=amount, currency="EUR").status

    assert [pay(1, "9" * 29 + "8." + "9" * 30), pay(2, "2e-30"), pay(3, "0." + "0" * 29 + "1"), pay(4, "1e-30")] == [APPROVED, REJECTED, APPROVED, REJECTED]
    use = ledger.budgets()[0]
    assert Decimal(use["left"]) == 0 and use["reserved"] == "9" * 30 + "." + "0" * 30 and use["reserved_count"] == 2


@pytest.mark.sqlite
@pytest.mark.parametrize("held", ["1E+1000000", "9E+999999999999999999", "1E-1000000"])
def test_a_ledger_that_holds_an_amount_beyond_all_measure_still_answers(tmp_path, capsys, held):
    path = tmp_path / "ledger.db"
    policy = Policy([Rule("allow")], [Budget(max_count=20, period="total"), Budget(1000, "total", "EUR"), Budget(1000, "day", "EUR", max_count=20)])
    with Ledger(path, policy) as ledger:
        ledger.run("refund", {"order": 1}, lambda act: "done", amount=20, currency="EUR")
        ledger.propose("refund", {"order": 2}, amount=20, currency="EUR")
    raw = sqlite3.connect(path)
    raw.execute("UPDATE actions SET amount = ?", (held,))  # as a ledger that was written before such amounts were refused may hold them
    raw.commit()
    raw.close()
    small = Decimal(held) < 1
    with Ledger(path) as ledger:
        count, total, day = ledger.budgets()
        assert (count["count"], count["reserved_count"], Decimal(total["left"]), day["count"]) == (1, 1, 1000 if small else 0, 1)
        assert ledger.propose("refund", {"order": 3}, amount=20, currency="EUR").status == (APPROVED if small else REJECTED)
        assert ledger.propose("mail", {"to": "anna"}).status == APPROVED and [action.amount for action in ledger.history(limit=2, oldest_first=True)] == [Decimal(held)] * 2
        check(visual.draw(ledger), visual.report(ledger))
    for command in ("budgets", "history", "pending", "recover"):
        assert main(["--db", str(path), command]) == 0
    assert capsys.readouterr().err == ""


# ---------------------------------------------------------------------------------------------- budgets and currencies

def test_a_limit_needs_its_currency_and_no_sum_holds_two_currencies():
    with pytest.raises(ValueError, match="a budget with a limit needs its currency, for example Budget\\(limit=100, currency=\"EUR\"\\)"):
        Budget(limit=100)
    with pytest.raises(ValueError, match="a budget with a limit needs its currency"):
        Policy.from_json('{"budgets": [{"limit": 100}]}')
    ledger = Ledger(policy=Policy([Rule("allow")], [Budget(100, currency="EUR"), Budget(100, currency="usd"), Budget(max_count=4, name="four"),
                                                    Budget(max_count=1, currency="CHF", name="one in francs")]))

    def pay(number, amount, currency):
        return ledger.propose("pay", {"invoice": number}, amount=amount, currency=currency).status

    assert [pay(1, 60, "EUR"), pay(2, 60, "USD"), pay(3, 60, "eur"), pay(4, 60, "CHF"), pay(5, 50, None), pay(6, 40, " usd "), pay(7, 1, "EUR")] == [
        APPROVED, APPROVED, REJECTED, APPROVED, REJECTED, APPROVED, REJECTED]
    euros, dollars, four, francs = ledger.budgets()
    assert [(row["reserved"], row["left"], row["reserved_count"]) for row in (euros, dollars)] == [("60", "40", 1), ("100", "0", 2)]
    assert (four["spent"], four["reserved"], four["reserved_count"], four["left_count"]) == (None, None, 4, 0)  # it counts, and adds up nothing
    assert (francs["reserved"], francs["reserved_count"], francs["limit"], francs["left"]) == ("60", 1, None, None)


def test_the_command_line_and_the_report_show_a_budget_that_only_counts(tmp_path, capsys):
    path = tmp_path / "ledger.db"
    with Ledger(path, Policy([Rule("allow")], [Budget(max_count=3, name="three")])) as ledger:
        ledger.propose("pay", {"to": "acme"}, amount=5, currency="EUR")
        ledger.propose("pay", {"to": "acme"}, amount=5, currency="USD")
        html = visual.report(ledger)
    assert main(["--db", str(path), "budgets"]) == 0 and capsys.readouterr().out == "three: 0 done, 2 open, 1 left of 3 actions today (UTC)\n"
    assert "<td>none</td><td></td><td></td><td>no limit</td><td>0 done, 2 open, 1 left of 3</td>" in html


# ---------------------------------------------------------------------------------------------- a policy from a file

WRONG = [
    ({"budgets": [{"max_count": "5"}]}, "max_count of a budget must be a whole number, got str: '5'"),
    ({"budgets": [{"max_count": 2.5}]}, "max_count of a budget must be a whole number, got float: 2.5"),
    ({"budgets": [{"max_count": True}]}, "max_count of a budget must be a whole number, got bool: True"),
    ({"budgets": [{"limit": 5, "currency": 978}]}, "currency of a budget must be a text, got int: 978"),
    ({"budgets": [{"limit": [5], "currency": "EUR"}]}, "an amount in the policy must be a number, got list: [5]"),
    ({"budgets": [{"limit": True, "currency": "EUR"}]}, "an amount in the policy must be a number, got bool: True"),
    ({"budgets": [{"limit": 5}]}, "a budget with a limit needs its currency"),
    ({"budgets": [{"max_count": 1, "action": ["pay"]}]}, "action of a budget must be a text, got list: ['pay']"),
    ({"budgets": [{"max_count": 1, "agent": None}]}, "agent of a budget must be a text, got NoneType: None"),
    ({"budgets": [{"max_count": 1, "period": 7}]}, "period of a budget must be a text, got int: 7"),
    ({"budgets": [{"max_count": 1, "on_exceed": False}]}, "on_exceed of a budget must be a text, got bool: False"),
    ({"budgets": [{"max_count": 1, "timezone": None}]}, "timezone of a budget must be a text, got NoneType: None"),
    ({"budgets": [{"max_count": 1, "category": 3}]}, "category of a budget must be a text, got int: 3"),
    ({"budgets": [{"max_count": 1, "name": {"en": "one"}}]}, "name of a budget must be a text, got dict: {'en': 'one'}"),
    ({"budgets": [{"max_count": 1, "limits": 5}]}, "unknown budget field: limits"),
    ({"budgets": {"max_count": 1}}, "budgets of a policy must be a list of Budget, got {'max_count': 1}"),
    ({"budgets": ["day"]}, "a budget must be an object with the fields limit, period, currency, max_count, action, agent, category, on_exceed, name, timezone, got 'day'"),
    ({"rules": [{"decision": "allow", "agent": 7}]}, "agent of a rule must be a text, got int: 7"),
    ({"rules": [{"decision": "allow", "action": None}]}, "action of a rule must be a text, got NoneType: None"),
    ({"rules": [{"decision": "allow", "category": ["a"]}]}, "category of a rule must be a text, got list: ['a']"),
    ({"rules": [{"decision": "allow", "currency": 978}]}, "currency of a rule must be a text, got int: 978"),
    ({"rules": [{"decision": "allow", "max_amount": {"EUR": 5}}]}, "an amount in the policy must be a number, got dict: {'EUR': 5}"),
    ({"rules": [{"decision": "allow", "min_amount": False}]}, "an amount in the policy must be a number, got bool: False"),
    ({"rules": [{"decision": "allow", "when": "amount < 5"}]}, "unknown rule field: when"),
    ({"rules": [{"decision": ["allow"]}]}, "decision of a rule must be a text, got list: ['allow']"),
    ({"rules": [{"action": "pay"}]}, "missing 1 required positional argument: 'decision'"),
    ({"rules": "allow"}, "rules of a policy must be a list of Rule, got 'allow'"),
    ({"rules": [["allow", "pay"]]}, "a rule must be an object with the fields decision, action, agent, category, min_amount, max_amount, currency, name, got ['allow', 'pay']"),
    ({"rules": [{"decision": "allow", "name": "a\0b"}]}, "name of a rule must not contain a NUL character"),
    # what would never apply, and nobody would hear of it
    ({"rules": [{"decision": "deny", "action": ""}]}, "action of a rule must not be empty; leave it out where it does not matter"),
    ({"rules": [{"decision": "deny", "agent": " "}]}, "agent of a rule must not be empty"),
    ({"rules": [{"decision": "deny", "category": ""}]}, "category of a rule must not be empty"),
    ({"rules": [{"decision": "deny", "currency": "*"}]}, "currency of a rule is one currency, got '*'; leave it out for every currency"),
    ({"rules": [{"decision": "allow", "max_amount": ""}]}, "an amount in the policy must be a number, got ''"),
    ({"rules": [{"decision": "deny", "min_amount": 10, "max_amount": "9.99"}]}, "no amount fits a rule with min_amount 10 and max_amount 9.99"),
    ({"budgets": [{"max_count": 1, "action": ""}]}, "action of a budget must not be empty"),
    ({"budgets": [{"max_count": 1, "currency": ""}]}, "currency of a budget must not be empty"),
    ({"budgets": [{"max_count": 1, "currency": "EU*"}]}, "currency of a budget is one currency, got 'EU*'"),
    ({"budgets": [{"max_count": 1, "limit": "", "currency": "EUR"}]}, "an amount in the policy must be a number, got ''"),
    ({"budgets": [{"max_count": 1, "name": "\0"}]}, "name of a budget must not contain a NUL character"),
    ({"default": ["allow"]}, "default must be one of"),
    ({"default": None}, "default must be one of"),
]


@pytest.mark.parametrize(("data", "words"), WRONG)
def test_every_field_of_a_policy_is_checked(data, words, tmp_path, capsys):
    for read in (lambda: Policy.from_dict(data), lambda: Policy.from_json(json.dumps(data))):
        with pytest.raises(ValueError, match=re.escape(words)):
            read()
    (tmp_path / "policy.json").write_text(json.dumps(data), encoding="utf-8")
    assert main(["--db", str(tmp_path / "ledger.db"), "set-policy", str(tmp_path / "policy.json")]) == 2
    out, error = capsys.readouterr()
    assert out == "" and error.count("\n") == 1 and not (tmp_path / "ledger.db").exists()  # one line, and nothing is stored


@pytest.mark.parametrize(("text", "words"), [
    ("[]", "a policy must be an object with the fields rules, budgets, default, approval_ttl, hold_repeats_within, got []"),
    ("5", "a policy must be an object"), ('"allow"', "a policy must be an object"), ("null", "a policy must be an object"),
    ('{"default": "deny", "rules": [], "default": "allow"}', "the policy names 'default' twice in one object"),
    ('{"rules": [{"decision": "deny", "action": "pay", "decision": "allow"}]}', "the policy names 'decision' twice in one object"),
    ('{"budgets": [{"max_count": 1, "max_count": 100}]}', "the policy names 'max_count' twice in one object"),
    ('{"rules": [], "rules": []}', "the policy names 'rules' twice in one object"),
])
def test_a_policy_is_an_object_that_names_nothing_twice(text, words, tmp_path, capsys):
    with pytest.raises(ValueError, match=re.escape(words)):
        Policy.from_json(text)
    (tmp_path / "policy.json").write_text(text, encoding="utf-8")
    with Ledger(tmp_path / "ledger.db", Policy(default="deny")):
        pass
    assert main(["--db", str(tmp_path / "ledger.db"), "set-policy", str(tmp_path / "policy.json")]) == 2
    error = capsys.readouterr().err
    assert error.startswith(f"brillq-ledger: {words}") and error.count("\n") == 1
    with Ledger(tmp_path / "ledger.db") as ledger:
        assert ledger.policy == Policy(default="deny")  # the stored one is as it was


def test_what_a_rule_a_budget_and_a_policy_are_made_of_is_checked_in_python_too():
    for make, words in ((lambda: Budget(max_count="5"), "max_count of a budget must be a whole number"), (lambda: Rule("allow", agent=None), "agent of a rule must be a text"),
                        (lambda: Rule("allow", when="amount < 5"), "when of a rule must be a function of the request, got str"),
                        (lambda: Budget(limit=object(), currency="EUR"), "an amount in the policy must be a number, got object"),
                        (lambda: Policy(rules=Rule("allow")), "rules of a policy must be a list of Rule"), (lambda: Policy(budgets=iter([Budget(max_count=1)])), "budgets of a policy must be a list of Budget"),
                        (lambda: Policy([{"decision": "allow"}]), "rules of a policy must be a list of Rule"), (lambda: Policy(rules=[Budget(max_count=1)]), "rules of a policy must be a list of Rule")):
        with pytest.raises(TypeError, match=words):
            make()
    policy = Policy([Rule("allow", "pay", max_amount="100.50", when=lambda request: True)], [Budget("5", "week", "eur", 3, timezone="Europe/Warsaw")], "deny", None, 60)
    assert Policy.from_json(json.dumps(policy.to_dict())).to_dict() == policy.to_dict()
    assert Policy((Rule("allow"),), (Budget(max_count=1),)).to_dict() == Policy.from_dict({"rules": ({"decision": "allow"},), "budgets": ({"max_count": 1},)}).to_dict()


# ---------------------------------------------------------------------------------------------- what the interface answers with

def test_values_nested_too_deeply_are_refused_in_plain_words():
    ledger, deep, circle = Ledger(policy=Policy(default="allow")), [], {}
    for _ in range(1_000_000):  # some builds of Python write 100,000 levels without an error
        deep = [deep]
    circle["self"] = circle
    for ask in asking(ledger):
        for value in (deep, circle):
            with pytest.raises(ValueError, match=r"nested too deeply to be recorded, or it contains itself|Circular reference"):
                ask("note", {"text": value})
    with pytest.raises(ValueError, match="nested too deeply"):
        ledger.make_key("agent", "note", {"text": deep})
    with pytest.raises(ValueError, match="nested too deeply"):  # under a key of one's own the record is the first to meet it
        ledger.propose("note", {"text": deep}, key="N-1")
    assert ledger.history() == []


def test_a_tiny_number_among_the_arguments_is_not_written_out():
    """With all its digits it would be longer than the memory."""
    action = Ledger(policy=Policy(default="allow")).propose("note", {"rate": Decimal("1e-999999999")})
    assert action.args == {"rate": "1E-999999999"}


def test_the_history_is_asked_for_in_states_that_there_are():
    ledger = Ledger(policy=Policy())
    ledger.propose("pay", {"to": "acme"})
    with pytest.raises(ValueError, match="status must be one of pending, approved, rejected, expired, executing, succeeded, failed, unknown, got 'unkown'"):
        ledger.history(status="unkown")  # a slip that would hide everything that is in doubt
    for limit in ("5", 2.0, None, True):
        with pytest.raises(TypeError, match="limit must be a whole number, got "):
            ledger.history(limit=limit)
    assert len(ledger.history(limit=10**30)) == len(ledger.history(limit=-(10**30))) == len(ledger.history(status="pending")) == 1


# ---------------------------------------------------------------------------------------------- what verify cannot notice

@pytest.mark.sqlite
def test_a_head_that_is_kept_elsewhere_shows_that_the_newest_actions_were_cut_off(tmp_path, capsys):
    """An intact history that ends earlier is not the real one, and no check of the file alone can tell. The line that
    ``verify`` printed before can: the event with its number is missing, as the README says."""
    path = str(tmp_path / "ledger.db")
    policy = Policy(rules=[Rule("allow")], budgets=[Budget(limit=500, currency="EUR", period="total")])
    with Ledger(path, policy) as ledger:
        for supplier, amount in (("acme", 100), ("globex", 200), ("mallory", 200)):
            ledger.run("pay", {"to": supplier}, lambda action: "paid", amount=amount, currency="EUR")
        newest = ledger.history()[0].id
    assert main(["--db", path, "verify"]) == 0
    kept = re.fullmatch(r"(\d+) events, chain intact, head ([0-9a-f]{16})\n", capsys.readouterr().out)
    number, head = int(kept[1]), kept[2]

    def event(number):  # brillq-ledger export | sed -n <number>p
        assert main(["--db", path, "export"]) == 0
        return dict(enumerate(map(json.loads, capsys.readouterr().out.splitlines()), 1)).get(number)

    assert (event(number)["seq"], event(number)["hash"][:16]) == (number, head)
    file = sqlite3.connect(path)
    gone = file.execute("DELETE FROM events WHERE action_id = ?", (newest,)).rowcount
    file.execute("DELETE FROM actions WHERE id = ?", (newest,))
    file.execute("UPDATE sqlite_sequence SET seq = seq - ? WHERE name = 'events'", (gone,))
    file.commit()
    file.close()
    assert main(["--db", path, "verify"]) == 0  # what is left is an intact history
    assert capsys.readouterr().out.startswith(f"{number - gone} events, chain intact, head ")
    assert event(number) is None  # and the kept line shows that it is not the real one
    with Ledger(path, policy) as ledger:  # more events do not hide it: the one with the kept number has another hash
        for part in range(3):
            ledger.run("pay", {"to": "initech", "part": part}, lambda action: "paid", amount=1, currency="EUR")
        assert ledger.verify()[0]
    assert event(number)["seq"] == number and event(number)["hash"][:16] != head
