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
    <td width="50%" valign="top"><b>🔂 Exactly once</b><br>Retries, replays and two workers with the same task do not pay twice. The same invoice with another amount is refused, with the reason.</td>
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
| The same invoice with another amount or recipient is noticed | — | — | ✅ |
| A payment starts only with the data that a person approved | — | — | ✅ |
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
    <img src="docs/measured-light.svg" alt="No invoice of 3,000 is paid twice, however the workers die. Repeated payments held back (561 that nobody had asked for, sent by real models): brillQ Ledger 94.8%, … one per recipient and amount 100.0%. Wanted instalments held back by mistake (24,888 of 682 real loans): key: the loan and the number 0.0%, key: only the loan 97.3%. Changed payment data noticed (18,666 requests with another amount, currency or recipient): key and must_match 100.0%, only the key 0.0%. Invoices paid twice (3,000 invoices, paid by workers that are killed on the way): brillQ Ledger 0.0%, look it up in a table, then pay 18.7%, try again until it works 12.6%. Paid again: 29 repeats in other words, such as the same sum with the date of the next day." width="100%">
  </picture>
</p>

[AgentDojo](https://github.com/ethz-spylab/agentdojo) holds 7,214 recorded runs in which models did banking tasks. In 3,031 of them the model paid something, and the script sends these payments once more, through a tool behind the ledger. The instalments are those of 682 loans of a Czech bank and of 4,626 traffic fines, 29,798 payments in all. The crash test is our own: a bank that keeps its own file, two workers that are killed on the way, and the same 3,000 invoices for every system.

- **Models pay twice without being asked.** When the request of the user is repeated after every step, it happens in 9.6% of the runs with a payment. GPT-4o sent a friend the same 4.00 fourteen times. brillQ Ledger holds back 532 of 561 such repeats. The other 29 come in other words, such as the date of the next day; with the recipient and the amount as the `key` it holds back all 561.
- **Every instalment is paid, once.** With the contract and the number of the part as the `key`, all 29,798 payments go through and none goes through twice. With the contract alone, 97.3% of the instalments of the loans are taken for repeats of the first. The number belongs in the key.
- **Changed data are noticed.** The script asks for every payment again, and for 21,939 of them with another amount, currency or recipient. `must_match` refuses 100.0% of these with the reason; the key alone answers them with the result of the payment that was made. And of 29,798 payments that a person had approved, none started with other data.
- **Workers die, and the books still agree with the bank.** No invoice is paid twice, none is called unpaid by mistake, and the daily limit holds in all 300 rounds. A table in which the worker looks first pays 18.7% twice, and one in which it claims first leaves 10.0% open for ever. The price: the tool has to raise `OutcomeUnknown` when an answer is missing, and a person then looks at the statement of the bank.
- **What it misses.** Where every argument counts and nothing tells two instalments apart, the second one looks like a repeat: 10 of 27 that a user of AgentDojo wanted were held back, and all 27 with the recipient and the amount as the key. The parts are not added up against the total of the invoice. An edit of the history is found every time, unless somebody computes the whole chain again: against that, keep a saved head. More in [validation/README.md](validation/README.md).

brillQ ran the measurement; the payments of the models, the loans and the fines are the work of others, the changed requests, the bank and the crash test are ours. [GitHub repeats it](https://github.com/brillQ-today/brillq-ledger/actions/workflows/validation.yml) after every change of the code, and so can you: `python validation/run.py --check`. If you try the library on data of your own, [tell us what came out](https://github.com/brillQ-today/brillq-ledger/issues/new?template=2-measurement.yml), good or bad.

## 💡 In plain words

An AI agent that sends emails, pays invoices, changes records or orders goods needs more than a prompt that says "be careful". Agents retry when a call times out, frameworks replay steps, and two workers can pick up the same task, so the same invoice can be paid twice. Large or unusual actions should wait for a person, and someone has to keep the total spending in check.

brillQ Ledger sits between the agent and the tools that act. Each action is recorded before it runs: small routine ones go through, larger ones wait for approval, and those that would break a spending limit are refused. An action runs once, however often the agent asks, and when the agent asks for the same invoice with another amount, it is told instead of getting a quiet "paid". If the process crashes in the middle of a payment, the ledger marks it as unknown and asks a person instead of paying again. Every decision is kept in a history that shows any later edit.

Use it wherever an agent can spend money, send messages or change data.

## ✨ What it does

Six guarantees, enforced in code and not in the prompt:

- ✋ **Approval.** Small, routine actions run on their own; larger or unusual ones wait for a person; some are never allowed.
- 🔂 **Exactly once.** An agent that retries, a framework that replays a step, or two workers that pick up the same task must not pay an invoice twice. [What this needs from the service behind the tool](#exactly-once-and-the-service-behind-the-tool) is written down.
- 🧾 **The same data.** A key that comes back with another amount, currency or recipient is refused with the reason, and an approval counts only for what the person has seen.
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

Actions not matched by any rule wait for a person (`Policy(default="approve")`), so a new tool is never allowed by accident. Nor does a forgotten amount lift a limit: when a rule or budget for the action looks at an amount or a currency that the request does not name, a person decides, and `guard()` tells you so when it wraps the tool.

### Once per invoice

By default every argument counts, so a model that repeats a payment with tomorrow's date makes another one. `key` names the argument that says what the payment is about, and `must_match` the ones that have to stay the same:

```python
@ledger.guard(amount="amount", currency="currency", key="invoice", must_match=("supplier", "amount", "currency"))
def pay(invoice: str, supplier: str, amount: float, currency: str, date: str) -> dict: ...

pay("INV-1042", "acme", 40, "EUR", "2027-01-04")    # paid
pay("INV-1042", "acme", 40, "EUR", "2027-01-05")    # same invoice: the recorded result, no second transfer
pay("INV-1042", "acme", 45, "EUR", "2027-01-05")    # KeyConflict: amount 45 instead of 40, nothing is sent
```

`KeyConflict` tells the agent in one sentence what differs, `differences` holds it for your code, and the history keeps the attempt. `must_match="*"` compares every argument. Without `must_match` the third call returns the recorded result as well: nothing is paid twice, but nobody hears that 45 was asked for and 40 was paid. For payments, name the recipient, the amount and the currency.

A payment that failed or was refused may come again with corrected arguments; it is then decided anew. With the same arguments a failed one raises `InvalidState` and the reason, so an agent that repeats itself does not knock on a closed door; `retry_failed=True` lets it run again, for failures that pass, such as an empty account. And whatever you name: a payment that still has to run, for example after an approval, starts only with exactly the recorded data. 700 EUR to globex that Anna approved never become 900 EUR to someone else.

### Instalments and partial payments

Several payments for one invoice need something that tells them apart. Give each part a number, or use the date it is due, and put it into the key:

```python
@ledger.guard(amount="amount", currency="EUR", key=lambda v: (v["invoice"], v["part"]), must_match=("supplier", "amount"))
def pay_part(invoice: str, part: int, supplier: str, amount: float) -> dict: ...

pay_part("INV-1042", 1, "acme", 100)    # paid
pay_part("INV-1042", 2, "acme", 100)    # another part: paid, although everything else is the same
pay_part("INV-1042", 2, "acme", 100)    # a retry: the recorded result
pay_part("INV-1042", 2, "acme", 150)    # KeyConflict: amount 150 instead of 100
```

With the invoice alone as the key, the second part would count as a repeat of the first. The ledger knows the parts, not the invoice: it does not add them up against its total.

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

@ledger.guard(amount="amount", currency="EUR", key="invoice", must_match=("supplier", "amount"))
def pay(invoice: str, supplier: str, amount: float) -> dict:
    try:
        return bank.transfer(supplier, amount, idempotency_key=ledger.running.key, timeout=60)
    except TimeoutError as error:
        raise OutcomeUnknown("the bank did not answer") from error
```

An action whose run was interrupted (a crash, a timeout, `OutcomeUnknown`) becomes `unknown`. It is never run again automatically, unless you say with `idempotent` that the service removes duplicates by key. A person checks and records the truth:

```bash
brillq-ledger --db ledger.db recover
brillq-ledger --db ledger.db resolve 3f2a... --outcome succeeded --by anna --note "seen on the statement"
```

After `--outcome failed` the same request may run again.

### Exactly once, and the service behind the tool

The ledger starts an action once. Whether the bank, the mail server or the shop has done it once is decided on their side, and when an answer is lost, only they know. So the guarantee depends on what the service can do:

| The service … | What you get | What you do |
|---|---|---|
| **recognises a key that comes again**, as many payment services do | exactly once, without a person | hand over `ledger.running.key` and set `idempotent=True`, or the number of seconds for which the service remembers a key |
| **can be asked** what it has done | exactly once, and your code decides | look up the actions that `recover()` returns and settle each with `resolve()` |
| **can do neither** | at most once; when an answer is missing, a person decides | leave `idempotent` out and use `recover` and `resolve` |

It holds under these conditions:

- **Everything goes through one ledger.** A tool that the agent can reach another way, or a second ledger file, is outside of it.
- **The tool says when it does not know.** A timeout, a broken connection or an error 500 is `OutcomeUnknown`. Any other exception means "this did certainly not happen": the action has failed, and its budget is free again.
- **One call, one effect.** Two transfers in one tool are one action for the ledger. If the first one goes through and the second one fails, only you can tell.
- **No retries behind its back.** An HTTP client that repeats a request on its own needs the key as well.
- **The lease is longer than the call.** Give the request a timeout that is shorter than the lease (300 seconds unless you set another).
- **The file is not turned back.** A ledger from last night's backup does not know what was done today.

### Audit

```bash
brillq-ledger --db ledger.db verify     # 42 events, chain intact, head 9c1e...
brillq-ledger --db ledger.db export > history.jsonl
```

`verify` recomputes the hash chain and checks that every action is exactly as its last event left it. The [format of the history](validation/README.md#the-format-of-the-history) is written down, with a second verifier for Node.js, so nobody has to take our word for it.

## 🔧 How it works

- `propose()` stores the request under an idempotency key (agent, action, arguments, amount and currency, or your own key) and decides it by the first matching rule. Allowed actions reserve their amount in the budgets at once; approved ones when the person approves.
- A key that comes again leads to the recorded request. `must_match` compares the data; right before a start the ledger compares all of them, whatever `must_match` says. A difference raises `KeyConflict` and is noted in the history.
- `execute()` moves an action to `executing` with a lease inside a database transaction, runs the executor outside it, and records `succeeded` (budget spent), `failed` (budget released) or `unknown` (budget kept reserved).
- Every write happens in one `BEGIN IMMEDIATE` transaction, so two processes cannot create or start the same action twice. A request that takes the place of a failed or refused one is recorded in the same transaction in which the ledger looks at the earlier one: of all requests with one key, at most one is alive.
- Budgets are counted per UTC day, ISO week, calendar month or in total, from reservations and spending.

## 🚦 States

`pending` (waits for a person), `approved`, `rejected`, `expired`, `executing`, `succeeded`, `failed`, `unknown`.

## 🤖 Agent Skill

`skills/brillq-ledger/SKILL.md` teaches a coding agent to put the tools of an agent with side effects behind the ledger and to write a policy for them. Copy the folder into your agent's skills directory.

## ⚠️ Limitations

- One SQLite file on a local disk is the source of truth for all processes of one machine. Do not put it on a network drive; for writers on several machines run one ledger service.
- Two equal requests are one action, also when both are wanted. [Equal instalments](#instalments-and-partial-payments) need an argument that tells them apart, such as a number or a date. The parts of one invoice are not added up against its total.
- Exactly once has [conditions](#exactly-once-and-the-service-behind-the-tool), and one of them is a service that recognises a key or can be asked. Without it a lost answer waits for a person.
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
| [brillQ Flow](https://github.com/brillQ-today/brillq-flow) | holds back tool calls that prompt injection may have caused |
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
