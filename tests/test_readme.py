"""The examples of the README and of the skill run as they are printed, and do what their comments say."""

import ast
import re
from pathlib import Path

import pytest

import brillq_ledger
from brillq_ledger import APPROVED, FAILED, PENDING, SUCCEEDED, InDoubt, Ledger, NoEffect

ROOT = Path(__file__).resolve().parent.parent


class Bank:
    """Stands in for the bank of the examples: it makes every transfer that it is asked for."""

    class Declined(Exception):
        pass

    def __init__(self):
        self.transfers = []

    def is_open(self):
        return True

    def transfer(self, supplier, amount, **about):
        self.transfers.append((supplier, amount))
        return {"transfer": len(self.transfers)}


def blocks(name):
    """The Python code of a document, without the indentation of a list."""
    found = re.findall(r"(?ms)^( *)```python\n(.*?)^ *```", (ROOT / name).read_text(encoding="utf-8"))
    return [re.sub(rf"(?m)^{indent}", "", code) for indent, code in found]


def run(code, names, bank):
    """Every statement of an example. What a comment next to a call says about the payment or an error has to be true."""
    for statement in ast.parse(code).body:
        said = code.splitlines()[statement.end_lineno - 1].partition("# ")[2]
        error, before = re.search(r"\b(ApprovalRequired|KeyConflict)\b", said), len(bank.transfers)
        part = compile(ast.Module([statement], []), "the example", "exec")
        if error:
            with pytest.raises(getattr(brillq_ledger, error[1])):
                exec(part, names)
        else:
            exec(part, names)
        if said and isinstance(statement, ast.Expr):
            paid = re.search(r"\bpaid\b|\bruns once\b", said) is not None
            assert len(bank.transfers) - before == paid, (ast.unparse(statement), said)


@pytest.fixture
def readme(tmp_path, monkeypatch):
    """The names that the examples of the README leave behind, one after the other, and the bank that they paid with."""
    monkeypatch.chdir(tmp_path)
    bank = Bank()
    names = {"bank": bank}
    for code in blocks("README.md"):
        if "postgresql://" not in code:
            if "drain(" in code:
                for action in names["ledger"].pending():
                    names["ledger"].approve(action.id, by="anna")
            run(code, names, bank)
    yield names
    names["ledger"].close()


def test_the_examples_of_the_readme_do_what_they_say(readme):
    ledger, bank = readme["ledger"], readme["bank"]
    assert bank.transfers == [("acme", 40), ("acme", 40), ("acme", 100), ("acme", 100), ("globex", 700)]
    assert [(action.action, action.status) for action in ledger.history()] == [("pay", SUCCEEDED)] * 5
    assert ledger.verify()[0]


def test_the_last_tool_of_the_readme_tells_what_is_certain_from_what_is_not(readme):
    ledger, bank, pay = readme["ledger"], readme["bank"], readme["pay"]
    bank.is_open = lambda: False
    with pytest.raises(NoEffect, match="the bank is closed"):
        pay("INV-1", "acme", 1)
    bank.is_open, keys = lambda: True, []

    def transfer(error):
        def fail(supplier, amount, idempotency_key, timeout):
            keys.append(idempotency_key)
            raise error
        return fail

    bank.transfer = transfer(bank.Declined("no money"))
    with pytest.raises(bank.Declined):
        pay("INV-2", "acme", 2)
    bank.transfer = transfer(TimeoutError())
    with pytest.raises(InDoubt):
        pay("INV-3", "acme", 3)
    unknown, declined, closed = ledger.history(limit=3)
    assert (closed.status, declined.status, unknown.status) == (FAILED, FAILED, "unknown")
    assert keys == [declined.key, unknown.key] and ledger.budgets()[0]["reserved"] == "3"


def test_the_example_with_a_server_opens_one_when_there_is_one(kept_in, tmp_path):
    """Without a server it is enough that the address is understood."""
    code, = (code for code in blocks("README.md") if "postgresql://" in code)
    address = re.search(r'"(postgresql://[^"]+)"', code)[1]
    assert code.count(address) == 1 and re.fullmatch(r"postgresql://\w+@[\w.]+/\w+", address)
    if kept_in is not str:
        names = {"Ledger": Ledger, "policy": brillq_ledger.Policy()}
        exec(code.replace(address, kept_in(tmp_path / "readme")), names)
        assert names["ledger"].propose("pay", amount=1).status == PENDING
        names["ledger"].close()


def test_the_tool_of_the_skill_is_guarded_as_it_says(kept_in):
    code, = blocks("skills/brillq-ledger/SKILL.md")
    policy = brillq_ledger.Policy([brillq_ledger.Rule("allow", action="refund", max_amount=50)])
    names = {"ledger": Ledger(policy=policy), "Declined": Bank.Declined}
    exec(code, names)
    refund = names["refund"]
    assert refund("A-1", "ann", 20) is None and refund("A-1", "ann", 20, note="again") is None
    with pytest.raises(brillq_ledger.KeyConflict, match="amount 30 instead of 20"):
        refund("A-1", "ann", 30)
    action, = names["ledger"].history()
    assert (action.status, action.attempts, action.currency) == (SUCCEEDED, 1, "EUR")
    assert names["ledger"].history(status=APPROVED) == []
