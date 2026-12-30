<p align="center">
  <img src="docs/banner.png" alt="brillQ Ledger" width="100%">
</p>

<p align="center">
  <b>Agents that pay, send and delete: approved, exactly once, within budget.</b>
</p>

<p align="center">
  <img alt="Python 3.10 or newer" src="https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white">
  <a href="LICENSE"><img alt="Licence: Apache 2.0" src="https://img.shields.io/badge/licence-Apache%202.0-D22128?logo=apache&logoColor=white"></a>
  <img alt="No dependencies" src="https://img.shields.io/badge/dependencies-none-2EA043">
  <img alt="Tested on Linux, macOS and Windows" src="https://img.shields.io/badge/tested%20on-Linux%20%C2%B7%20macOS%20%C2%B7%20Windows-0969DA?logo=githubactions&logoColor=white">
  <img alt="actions: exactly once" src="https://img.shields.io/badge/actions-exactly%20once-1B9AAA">
</p>

<p align="center">
  <a href="#-what-it-does">What it does</a> ·
  <a href="#-quick-start">Quick start</a> ·
  <a href="#-usage">Usage</a> ·
  <a href="#-how-it-works">How it works</a> ·
  <a href="#-states">States</a>
</p>

<p align="center">
  <sub>Python library and command line tool by <a href="https://brillq.today">brillQ</a></sub>
</p>

## 💡 In plain words

An AI agent that sends emails, pays invoices, changes records or orders goods needs more than a prompt that says "be careful". Agents retry when a call times out, frameworks replay steps, and two workers can pick up the same task, so the same invoice can be paid twice. Large or unusual actions should wait for a person, and someone has to keep the total spending in check.

brillQ Ledger sits between the agent and the tools that act. Each action is recorded before it runs: small routine ones go through, larger ones wait for approval, and those that would break a spending limit are refused. Every action runs exactly once, however often the agent asks, and if the process crashes in the middle of a payment, the ledger marks it as unknown and asks a person instead of paying again. Every decision is kept in a history that shows any later edit.

Use it wherever an agent can spend money, send messages or change data.

## ✨ What it does

Five guarantees, enforced in code and not in the prompt:

- ✋ **Approval.** Small, routine actions run on their own; larger or unusual ones wait for a person; some are never allowed.
- 🔂 **Exactly once.** An agent that retries, a framework that replays a step, or two workers that pick up the same task must not pay an invoice twice.
- 💶 **Spending limits.** A daily or monthly limit per currency, agent, action or category, plus limits on the number of actions ("at most 20 e-mails a day").
- 💥 **Crash safety.** If the process dies while a payment is in flight, the ledger knows it does not know, and asks a person instead of paying again.
- 🔗 **Audit.** Every decision and outcome is in a hash-chained history; any edit, deletion or reordering is detected.

All of it lives in one SQLite file that several processes can share. No server, no dependencies.

## 🚀 Quick start

<p align="center">
  <img src="docs/demo.gif" alt="brillq-ledger demo: the command is typed, then its real output appears" width="100%">
</p>

```bash
pip install brillq-ledger
brillq-ledger demo
```

That is all it takes to see it work. The demo runs in about a second on built-in sample data, with no API key, no network and no configuration, and the animation above shows its real output. The bank in the demo is a stand-in; the ledger, the approval and the limits are the real code. If the command is not found, `python -m brillq_ledger demo` does the same.

## 📦 Install

```bash
pip install brillq-ledger
```

Run `brillq-ledger` without arguments for an overview and `brillq-ledger --help` for every option. Output is coloured on a terminal (set `NO_COLOR=1` to switch that off). Wrong input gets a one-line message and exit code 2, not a traceback.

## 📖 Usage

```python
from brillq_ledger import ApprovalRequired, Budget, Ledger, Policy, Rule

policy = Policy(
    rules=[
        Rule("deny", action="pay", min_amount=10_000),          # never
        Rule("allow", action="pay", max_amount=100),            # small payments run on their own
        Rule("approve", action="pay"),                          # everything else waits for a person
        Rule("allow", action="search_*"),
    ],
    budgets=[
        Budget(limit=1_000, currency="EUR", action="pay", period="day"),
        Budget(max_count=20, action="send_email", period="day", on_exceed="approve"),
    ],
)
ledger = Ledger("ledger.db", policy)

@ledger.guard(agent="buyer", amount="amount", currency="EUR")
def pay(supplier: str, amount: float) -> dict:
    return bank.transfer(supplier, amount)       # your real tool

pay("acme", 40)          # allowed: runs once, the result is recorded
pay("acme", 40)          # same request: returns the recorded result, no second transfer
pay("globex", 700)       # raises ApprovalRequired with a message the agent can pass on
```

Actions not matched by any rule wait for a person (`Policy(default="approve")`), so a new tool is never allowed by accident.

### A person decides

```bash
brillq-ledger --db ledger.db pending
brillq-ledger --db ledger.db show 3f2a...
brillq-ledger --db ledger.db approve 3f2a... --by anna --note "known supplier"
brillq-ledger --db ledger.db reject 3f2a... --by anna --reason "duplicate invoice"
brillq-ledger --db ledger.db budgets
```

Approval checks the budgets again at that moment; `--override-budget` allows an exception and records it. Pending actions expire after `approval_ttl` (24 hours by default).

Approved actions run when the agent calls the tool again, or from a worker:

```python
ledger.drain({"pay": lambda action: bank.transfer(**action.args)})
```

### When the outcome is not known

```python
from brillq_ledger import OutcomeUnknown

def pay(action):
    try:
        return bank.transfer(**action.args, idempotency_key=action.key)
    except TimeoutError as error:
        raise OutcomeUnknown("the bank did not answer") from error
```

An action whose run was interrupted (a crash, a timeout, `OutcomeUnknown`) becomes `unknown`. It is never run again automatically, unless it was proposed with `idempotent=True` because the service removes duplicates by key. A person checks and records the truth:

```bash
brillq-ledger --db ledger.db recover
brillq-ledger --db ledger.db resolve 3f2a... --outcome succeeded --by anna --note "seen on the statement"
```

### Audit

```bash
brillq-ledger --db ledger.db verify     # 42 events, chain intact, head 9c1e...
brillq-ledger --db ledger.db export > history.jsonl
```

`verify` recomputes the hash chain and checks that every action is exactly as its last event left it.

## 🔧 How it works

- `propose()` stores the request under an idempotency key (agent, action, arguments, amount and currency, or your own key) and decides it by the first matching rule. Allowed actions reserve their amount in the budgets at once; approved ones when the person approves.
- `execute()` moves an action to `executing` with a lease inside a database transaction, runs the executor outside it, and records `succeeded` (budget spent), `failed` (budget released) or `unknown` (budget kept reserved).
- Every write happens in one `BEGIN IMMEDIATE` transaction, so two processes cannot create or start the same action twice.
- Budgets are counted per UTC day, ISO week, calendar month or in total, from reservations and spending.

## 🚦 States

`pending` (waits for a person), `approved`, `rejected`, `expired`, `executing`, `succeeded`, `failed`, `unknown`.

## 🤖 Agent Skill

`skills/brillq-ledger/SKILL.md` teaches a coding agent to put the tools of an agent with side effects behind the ledger and to write a policy for them. Copy the folder into your agent's skills directory.

## ⚠️ Limitations

- One SQLite file on a local disk is the source of truth for all processes of one machine. Do not put it on a network drive; for writers on several machines run one ledger service.
- Tools are plain functions; wrap an async tool in a function that runs it to the end.
- Amounts in different currencies are counted separately; there is no conversion.
- The hash chain shows changes made to the file; it does not prevent someone with write access from replacing the whole file or recomputing the chain. Export the head hash (`verify`) to a separate place to detect that.

## 📄 Licence

Apache License 2.0. Copyright 2026 brillQ sp. z o.o.

Contact: hello@brillq.today

## 🔗 Links

- [brillq.today](https://brillq.today)
- [PyPI](https://pypi.org/project/brillq-ledger/)
