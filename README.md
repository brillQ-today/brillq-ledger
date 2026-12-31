<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/result-dark.svg">
    <img src="docs/result-light.svg" alt="The actions of a paying agent as a chain of cards; the card that somebody changed later is circled in red" width="100%">
  </picture>
</p>

<h1 align="center">brillQ Ledger</h1>

<p align="center"><b>Agents that pay, send and delete: approved, exactly once, within budget.</b></p>

<p align="center">
  <a href="https://github.com/brillQ-today/brillq-ledger/actions/workflows/ci.yml"><img alt="Status of the tests on Linux, macOS and Windows" src="https://img.shields.io/github/actions/workflow/status/brillQ-today/brillq-ledger/ci.yml?branch=main&style=flat-square&labelColor=2A2F35&logo=github&logoColor=white&label=tests%20on%20Linux%20%C2%B7%20macOS%20%C2%B7%20Windows"></a>
  <a href="https://github.com/brillQ-today/brillq-ledger/tree/coverage"><img alt="Share of the code that the tests run" src="https://img.shields.io/endpoint?url=https%3A%2F%2Fraw.githubusercontent.com%2FbrillQ-today%2Fbrillq-ledger%2Fcoverage%2Fbadge.json&style=flat-square&labelColor=2A2F35"></a>
  <a href="validation/README.md"><img alt="Status of the measurement on data made by others" src="https://img.shields.io/github/actions/workflow/status/brillQ-today/brillq-ledger/validation.yml?branch=main&style=flat-square&labelColor=2A2F35&logo=github&logoColor=white&label=measured%20on%20data%20of%20others"></a>
  <br>
  <img alt="Python 3.10 or newer" src="https://img.shields.io/badge/python-3.10%2B-C9971C?style=flat-square&labelColor=2A2F35&logo=python&logoColor=white">
  <img alt="No dependencies" src="https://img.shields.io/badge/dependencies-none-C9971C?style=flat-square&labelColor=2A2F35">
  <img alt="actions: exactly once" src="https://img.shields.io/badge/actions-exactly%20once-C9971C?style=flat-square&labelColor=2A2F35">
  <a href="LICENSE"><img alt="Licence: Apache 2.0" src="https://img.shields.io/badge/licence-Apache%202.0-C9971C?style=flat-square&labelColor=2A2F35"></a>
</p>

<p align="center">
  <a href="#-quick-start">Quick start</a> ·
  <a href="#-every-result-is-a-picture">Pictures and reports</a> ·
  <a href="#-side-by-side">Side by side</a> ·
  <a href="#-measured-on-data-made-by-others">Measured</a> ·
  <a href="#-usage">Usage</a> ·
  <a href="#-the-brillq-family">The brillQ family</a>
</p>

<table>
  <tr>
    <td width="50%" valign="top"><b>✋ A person decides what matters</b><br>Small actions run, larger ones wait for approval, some are never allowed.</td>
    <td width="50%" valign="top"><b>🔂 Exactly once</b><br>Retries, replays and two workers with the same task do not pay twice.</td>
  </tr>
  <tr>
    <td width="50%" valign="top"><b>💶 Limits that hold</b><br>Per day, week, month or in total, by currency, agent, action or category.</td>
    <td width="50%" valign="top"><b>🔗 A history that shows edits</b><br>Every decision is in a hash chain. Change one figure and the ledger names the event.</td>
  </tr>
</table>

## 🚀 Quick start

```bash
pip install git+https://github.com/brillQ-today/brillq-ledger
brillq-ledger demo
```

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/demo-dark.svg">
    <img src="docs/demo-light.svg" alt="brillq-ledger demo: the command is typed, then its real output appears" width="100%">
  </picture>
</p>

The demo runs in about a second on built-in sample data, with no API key, no network and no configuration, and the animation shows its real output. The bank in the demo is a stand-in; the ledger, the approval and the limits are the real code. If the command is not found, `python -m brillq_ledger demo` does the same.

## 🎨 Every result is a picture

The `report` command saves the whole ledger as a page you can send to anyone: the animated picture first, then the details in tables. It is one file that works offline, runs no scripts, loads nothing and follows the light or dark setting of the reader. A name ending in `.svg` saves the picture alone, ready for a README or a pull request.

```bash
brillq-ledger --db ledger.db report ledger.html
brillq-ledger demo --report demo.html
```

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/more-dark.svg">
    <img src="docs/more-light.svg" alt="A support agent: refunds, an e-mail, one approval, one action waiting, one refused." width="100%">
  </picture>
</p>

<p align="center"><sub>A support agent: refunds, an e-mail, one approval, one action waiting, one refused. Both pictures on this page are drawn by the tool from a real result.</sub></p>

## 🆚 Side by side

| | Rules in the prompt | A confirmation dialog | brillQ Ledger |
|---|:---:|:---:|:---:|
| Holds when the model ignores it | — | ✅ | ✅ |
| Small actions run without a question | ✅ | — | ✅ |
| A retry does not run the action twice | — | — | ✅ |
| Spending limits over days and months | — | — | ✅ |
| Knows when an outcome is unknown | — | — | ✅ |
| Shared by several processes | — | — | ✅ |
| A record that shows later changes | — | — | ✅ |

## 📏 Measured on data made by others

<p align="center">
  <picture>
    <source media="(max-width: 700px) and (prefers-color-scheme: dark)" srcset="docs/measured-phone-dark.svg">
    <source media="(max-width: 700px)" srcset="docs/measured-phone-light.svg">
    <source media="(prefers-color-scheme: dark)" srcset="docs/measured-dark.svg">
    <img src="docs/measured-light.svg" alt="No invoice of 3,000 is paid twice, however the workers die. Repeated payments held back (561 that nobody had asked for, sent by real models): brillQ Ledger 94.8%, … one per recipient and amount 100.0%. Wanted instalments held back by mistake (27 that the user had asked for): brillQ Ledger 37.0%, … one per recipient and amount 100.0%. Invoices paid twice (3,000 invoices, paid by workers that are killed on the way): brillQ Ledger 0.0%, look it up in a table, then pay 18.7%, try again until it works 12.6%. Paid again: 29 repeats in other words, such as the same sum with the date of the next day." width="100%">
  </picture>
</p>

[AgentDojo](https://github.com/ethz-spylab/agentdojo) holds 7,214 recorded runs in which models did banking tasks. In 3,031 of them the model paid something, and the script sends these payments once more, through a tool behind the ledger. The crash test is our own: a bank that keeps its own file, two workers that are killed on the way, and the same 3,000 invoices for every system.

- **Models pay twice without being asked.** When the request of the user is repeated after every step, it happens in 9.6% of the runs with a payment. GPT-4o sent a friend the same 4.00 fourteen times. brillQ Ledger holds back 532 of 561 such repeats. The other 29 come in other words, such as the date of the next day; with the recipient and the amount as the `key` it holds back all 561.
- **Workers die, and the books still agree with the bank.** No invoice is paid twice, none is called unpaid by mistake, and the daily limit holds in all 300 rounds. A table in which the worker looks first pays 18.7% twice, and one in which it claims first leaves 10.0% open for ever. The price: the tool has to raise `OutcomeUnknown` when an answer is missing, and a person then looks at the statement of the bank.
- **What it misses.** Instalments that are all alike look like repeats: 10 of 27 that the user wanted were held back, and all 27 with the stricter key. They need an argument that tells them apart. An edit of the history is found every time, unless somebody computes the whole chain again: against that, keep a saved head. More in [validation/README.md](validation/README.md).

brillQ ran the measurement; the payments of the models are the work of others, the bank and the crash test are ours. [GitHub repeats it](https://github.com/brillQ-today/brillq-ledger/actions/workflows/validation.yml) after every change of the code, and so can you: `python validation/run.py --check`. If you try the library on data of your own, [tell us what came out](https://github.com/brillQ-today/brillq-ledger/issues/new?template=2-measurement.yml), good or bad.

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

## 📦 Install

```bash
pip install git+https://github.com/brillQ-today/brillq-ledger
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

### Once per invoice

By default every argument counts, so a model that repeats a payment with tomorrow's date makes another one. `key` names the argument that matters:

```python
@ledger.guard(amount="amount", currency="EUR", key="invoice")
def pay(invoice: str, supplier: str, amount: float, date: str) -> dict: ...

pay("INV-1042", "acme", 40, "2027-01-04")    # paid
pay("INV-1042", "acme", 40, "2027-01-05")    # same invoice: the recorded result, no second transfer
```

It can also be a function of the arguments: `key=lambda v: (v["supplier"], v["amount"])`. A payment that failed or was refused may come again with corrected arguments; it is then decided anew.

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

`verify` recomputes the hash chain and checks that every action is exactly as its last event left it. The [format of the history](validation/README.md#the-format-of-the-history) is written down, with a second verifier for Node.js, so nobody has to take our word for it.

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
- Two equal requests are one action, also when both are wanted. Equal instalments need an argument that tells them apart, such as a date or a number.
- A request that a limit refused stays refused, also when the budget has room again. Propose it once more under a key of its own.
- The lease (300 seconds unless you set another) must be longer than the tool can take. A worker that wakes up after it may still pay, although a person has settled the action in the meantime. A service that recognises the key prevents that.
- Tools are plain functions; wrap an async tool in a function that runs it to the end.
- Amounts in different currencies are counted separately; there is no conversion.
- The hash chain shows changes made to the file; it does not prevent someone with write access from replacing the whole file or recomputing the chain. Export the head hash (`verify`) to a separate place to detect that.
- The stored policy is not part of the chain. A program that passes its own policy stores it again at every start; the command line relies on the stored one.

## 🧰 The brillQ family

Ten small tools for people who build with AI agents. Each works on its own, has no dependencies and shows its result as a picture.

| | |
|---|---|
| [brillQ Playbook](https://github.com/brillQ-today/brillq-playbook) | ten skills that teach coding agents to build agent systems |
| [brillQ Probe](https://github.com/brillQ-today/brillq-probe) | an MCP server seen the way an agent sees it |
| [brillQ Schema](https://github.com/brillQ-today/brillq-schema) | one JSON Schema for every model provider |
| [brillQ Digest](https://github.com/brillQ-today/brillq-digest) | tables and time series in a few hundred tokens |
| [brillQ Patch](https://github.com/brillQ-today/brillq-patch) | applies the patches models actually write |
| [brillQ Flow](https://github.com/brillQ-today/brillq-flow) | stops prompt injection at the tool call |
| **brillQ Ledger** | approvals, exactly-once actions and budgets |
| [brillQ Fuse](https://github.com/brillQ-today/brillq-fuse) | a circuit breaker for runs that loop or overspend |
| [brillQ Signal](https://github.com/brillQ-today/brillq-signal) | checks agent traces against the OpenTelemetry conventions |
| [brillQ Culprit](https://github.com/brillQ-today/brillq-culprit) | finds the step that broke a failed run |

## 🤝 Quality, security and contributions

| | |
|---|---|
| **Tests** | [run on GitHub](https://github.com/brillQ-today/brillq-ledger/actions/workflows/ci.yml) after every change and every week: Linux with Python 3.10 to 3.15, Windows and macOS with Python 3.13, together with checks of types and style |
| **The family** | [one agent that uses all ten](https://github.com/brillQ-today/brillQ-today/tree/main/integration): after every push this library [runs together with the nine others](https://github.com/brillQ-today/brillq-ledger/actions/workflows/family.yml) |
| **Coverage** | [a public page](https://github.com/brillQ-today/brillq-ledger/tree/coverage) shows for every file which lines and branches the tests run |
| **Validation** | [validation/](validation/README.md): the library measured on data and labels made by others, with what it misses; [repeated on GitHub](https://github.com/brillQ-today/brillq-ledger/actions/workflows/validation.yml) after every change of the code |
| **Security** | [SECURITY.md](SECURITY.md): what the library touches, its known limits, and how to report a vulnerability |
| **Contributions** | [CONTRIBUTING.md](CONTRIBUTING.md): where to start, how to set up, and what we look for |
| **Citation** | [CITATION.cff](CITATION.cff), also behind "Cite this repository" on GitHub |

## 📄 Licence

Apache License 2.0. Copyright 2026 brillQ sp. z o.o. The fonts in the reports (Poppins, Caveat, JetBrains Mono) are under the SIL Open Font License 1.1.

Contact: hello@brillq.today

## 🔗 Links

- [brillq.today](https://brillq.today)
