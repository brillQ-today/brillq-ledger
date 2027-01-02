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
    <td width="50%" valign="top"><b>🔂 Exactly once</b><br>Retries, replays and two workers with the same task do not pay twice. A lost answer leads to a question, not to a second payment.</td>
  </tr>
  <tr>
    <td width="50%" valign="top"><b>💶 Limits that hold</b><br>Per day, week, month or in total, by currency, agent, action or category. What is still open counts too, also over midnight.</td>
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
| A lost answer leads to a question, not to a second payment | — | — | ✅ |
| Shared by several processes and machines | — | — | ✅ |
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

- **Models pay twice without being asked.** When the request of the user is repeated after every step, it happens in 9.6% of the runs with a payment. GPT-4o sent a friend the same 4.00 fourteen times. brillQ Ledger holds back 532 of 561 such repeats. The other 29 come in other words, such as the date of the next day; with the recipient and the amount as the `key`, or with [`hold_repeats_within`](#when-the-outcome-is-not-known), it holds back all 561.
- **Every instalment is paid, once.** With the contract and the number of the part as the `key`, all 29,798 payments go through and none goes through twice. With the contract alone, 97.3% of the instalments of the loans are taken for repeats of the first. The number belongs in the key.
- **Changed data are noticed.** The script asks for every payment again, and for 21,939 of them with another amount, currency or recipient. `must_match` refuses 100.0% of these with the reason; the key alone answers them with the result of the payment that was made. And of 29,798 payments that a person had approved, none started with other data.
- **Workers die, and the books still agree with the bank.** No invoice is paid twice, none is called unpaid by mistake, and the daily limit holds in all 300 rounds. A table in which the worker looks first pays 18.7% twice, and one in which it claims first leaves 10.0% open for ever. The price: when an answer is missing, a person looks at the statement of the bank, 754 times for the 3,000 invoices, or 48 times when the bank recognises the key.
- **What it misses.** Where every argument counts and nothing tells two instalments apart, the second one looks like a repeat: 10 of 27 that a user of AgentDojo wanted were held back, and all 27 with the recipient and the amount as the key or with `hold_repeats_within`. The parts are not added up against the total of the invoice. An edit of the history is found every time, unless somebody computes the whole chain again or cuts off its newest part as a whole: against both, keep a saved head. More in [validation/README.md](validation/README.md).

brillQ ran the measurement; the payments of the models, the loans and the fines are the work of others, the changed requests, the bank and the crash test are ours. [GitHub repeats it](https://github.com/brillQ-today/brillq-ledger/actions/workflows/validation.yml) after every change of the code, and so can you: `python validation/run.py --check`. If you try the library on data of your own, [tell us what came out](https://github.com/brillQ-today/brillq-ledger/issues/new?template=2-measurement.yml), good or bad.

## 🧯 When something goes wrong

A process is killed before or after the payment, the confirmation is lost, the agent comes back with another note or as another agent, ten processes ask at the same moment, the day changes, the clock is set back, the lease runs out. In each of 25 such scenarios, ten operations have to be done, each of them once:

| | Scenarios in which an operation was done twice | Scenarios in which a person was asked |
|---|---:|---:|
| No ledger: call again until an answer comes | 20 | 0 |
| **brillQ Ledger**, with a `key` | **0** | 17 |
| brillQ Ledger, without a `key` | 1 | 17 |
| brillQ Ledger, without a `key`, with `hold_repeats_within=3600` | **0** | 18 |
| [effect-ledger](https://pypi.org/project/effect-ledger/) 0.1.2, which asks the caller for an ID | 0 | 19 |

**The one scenario shows what a `key` is for.** The payment was made and recorded, then the process is killed before the agent hears of it, and the agent comes back with another note. Without a `key` the ledger takes that for another payment, as after every success that it knows.

**Where a tool has nothing to take a `key` from, `hold_repeats_within` closes that gap.** With `Policy(..., hold_repeats_within=3600)` a request waits for a person when one like it was done in the hour before: the same tool, the same amount and currency, and one more argument in common, such as the recipient. It is off by default. Switch it on for agents that can lose their memory of what they have done. The price: when one recipient shall get the same amount twice within the hour, the payments need a `key` each, or a person.

Apart from that one scenario, both ledgers had done each operation once in the end. brillQ Ledger does not ask when the tool says that nothing has happened, or when the service recognises the key. With a `key` there is one question for each operation; without one, every repetition in other words is another question. In PostgreSQL the figures are the same. We wrote the scenarios ourselves: [all 25 of them](validation/README.md#scenarios-of-failure).

## 💡 In plain words

An AI agent that sends emails, pays invoices, changes records or orders goods needs more than a prompt that says "be careful". Agents retry when a call times out, frameworks replay steps, and two workers can pick up the same task, so the same invoice can be paid twice. Large or unusual actions should wait for a person, and someone has to keep the total spending in check.

brillQ Ledger sits between the agent and the tools that act. Each action is recorded before it runs: small routine ones go through, larger ones wait for approval, and those that would break a spending limit are refused. An action runs once, however often the agent asks, and when the agent asks for the same invoice with another amount, it is told instead of getting a quiet "paid". If the process crashes in the middle of a payment, the ledger marks it as unknown and asks a person instead of paying again. Every decision is kept in a chained history: a check shows a later edit, and the last link, kept in another place, also shows a history that was cut off or written again.

Use it wherever an agent can spend money, send messages or change data.

## ✨ What it does

Six guarantees, enforced in code and not in the prompt:

- ✋ **Approval.** Small, routine actions run on their own; larger or unusual ones wait for a person; some are never allowed.
- 🔂 **Exactly once.** An agent that retries, a framework that replays a step, or two workers that pick up the same task must not pay an invoice twice. [What this needs from the service behind the tool](#exactly-once-and-the-service-behind-the-tool) is written down.
- 🧾 **The same data.** A key that comes back with another amount, currency or recipient is refused with the reason, and an approval counts only for what the person has seen.
- 💶 **Spending limits.** A daily or monthly limit per currency, agent, action or category, plus limits on the number of actions ("at most 20 e-mails a day"). Payments that are approved and still to come take their room as well.
- 💥 **Crash safety.** If the process dies or the answer gets lost while a payment is in flight, the ledger knows it does not know, and asks a person instead of paying again, also when the agent comes back with another note.
- 🔗 **Audit.** Every decision and outcome is in a hash-chained history. `verify` detects an event or an action that was edited, removed, inserted or put in another place. A history that was cut off at its end or written again as a whole is detected by [a head that you keep elsewhere](#audit).

All of it lives in one SQLite file that several processes can share. No server, no dependencies. [Several machines](#several-machines) share a PostgreSQL database instead.

## 📦 Install

```bash
pip install git+https://github.com/brillQ-today/brillq-ledger
```

Run `brillq-ledger` without arguments for an overview and `brillq-ledger --help` for every option. Output is coloured on a terminal (set `NO_COLOR=1` to switch that off). Wrong input gets a one-line message and exit code 2, not a traceback.

| Exit code | The command … |
|---:|---|
| 0 | has done what it was asked for, also when there was nothing to show |
| 2 | has not, and one line says why: wrong input, an id that no action has, a decision that the state of the action does not allow, a file that is not there |
| 3 | was `verify`, and the history was changed or the file is damaged |
| 130 | was stopped with Ctrl+C |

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

Actions not matched by any rule wait for a person (`Policy(default="approve")`), so a new tool is never allowed by accident. Nor does a forgotten amount lift a limit: when a rule or budget for the action looks at an amount or a currency that the request does not name, a person decides, and `guard()` tells you so when it wraps the tool. A rule or budget for every action (`*`) means every tool whose `guard()` names an `amount`: a call that leaves it out waits for a person, and a search does not.

A name in a rule or a budget means itself: `action="pay"` is the action `pay`, and `agent="crew[intern]"` is the agent that is called so. Only `*` stands for something else, for any text, as in `search_*`. Categories work in the same way.

In `guard()`, `amount="amount"` names the parameter that holds the amount, and `currency="EUR"` is the currency itself, because `pay` has no parameter of that name. A tool that collects keywords (`**more`) names them in the same way, as in `currency="currency"`. There only capitals, as in `"EUR"`, are the currency itself.

`Ledger()` takes the name of its file as a `str` or an `os.PathLike`, such as a `pathlib.Path`. Anything else, such as the `None` of a setting that nobody has set, raises `TypeError`, and no file is made.

### Once per invoice

By default every argument counts, so a model that repeats a payment with tomorrow's date makes another one. `key` names the argument that says what the payment is about, and `must_match` the ones that have to stay the same:

```python
@ledger.guard(amount="amount", currency="currency", key="invoice", must_match=("supplier", "amount", "currency"))
def pay(invoice: str, supplier: str, amount: float, currency: str, date: str) -> dict:
    return bank.transfer(supplier, amount)

pay("INV-1042", "acme", 40, "EUR", "2027-01-04")    # paid
pay("INV-1042", "acme", 40, "EUR", "2027-01-05")    # same invoice: the recorded result, no second transfer
pay("INV-1042", "acme", 45, "EUR", "2027-01-05")    # KeyConflict: amount 45 instead of 40, nothing is sent
```

`KeyConflict` tells the agent in one sentence what differs, `differences` holds it for your code, and the history keeps the attempt. `must_match="*"` compares every argument. Without `must_match` the third call returns the recorded result as well: nothing is paid twice, but nobody hears that 45 was asked for and 40 was paid. For payments, name the recipient, the amount and the currency.

A payment that failed or was refused may come again with corrected arguments; it is then decided anew. With the same arguments a failed one raises `InvalidState` and the reason, so an agent that repeats itself does not knock on a closed door; `retry_failed=True` lets it run again, for failures that pass, such as an empty account. And whatever you name: a payment that still has to run, for example after an approval, starts only with exactly the recorded data. 700 EUR to globex that Anna approved never become 900 EUR to someone else.

**The same data are those with the same record.** The ledger records arguments as JSON, and two values are the same when that text is the same. So a tuple is the list of its items, and `Decimal("40.10")` is the text `"40.10"`. But `40` is not `40.0`, `1` is not `"1"` or `True`, `10**20` is not `1e20`, and an argument that is `None` is not one that is missing. `must_match` compares the arguments that it names in this way. Only the amount and the currency are compared there by what they mean: `40`, `40.0` and `"40.00"` are one amount, `eur` and `EUR` one currency. Right before a start the ledger compares every argument as it is recorded, also those that a tool collects with `**more`: 700 that Anna approved does not start as `700.0`. What JSON has no type for is recorded as its text, `str(value)`. What that text leaves out, nobody sees and nothing compares; so a table or an array (pandas, NumPy), whose text leaves out rows, raises `TypeError`.

A key belongs to one tool. `guard()` makes the name of the tool a part of the key, so the invoice that `pay` knows does not stand in the way of a `refund` with the same number. A `key` that comes again through `run()` or `propose()` with another action raises `KeyConflict`, with or without `must_match`.

### Instalments and partial payments

Several payments for one invoice need something that tells them apart. Give each part a number, or use the date it is due, and put it into the key:

```python
@ledger.guard(action="pay", amount="amount", currency="EUR", key=lambda v: (v["invoice"], v["part"]), must_match=("supplier", "amount"))
def pay_part(invoice: str, part: int, supplier: str, amount: float) -> dict:
    return bank.transfer(supplier, amount)

pay_part("INV-1042", 1, "acme", 100)    # paid
pay_part("INV-1042", 2, "acme", 100)    # another part: paid, although everything else is the same
pay_part("INV-1042", 2, "acme", 100)    # a retry: the recorded result
pay_part("INV-1042", 2, "acme", 150)    # KeyConflict: amount 150 instead of 100
```

`action="pay"` puts the tool under the rules and limits for `pay`; otherwise an action is called like its function. With the invoice alone as the key, the second part would count as a repeat of the first. The ledger knows the parts, not the invoice: it does not add them up against its total.

### A person decides

```bash
brillq-ledger --db ledger.db pending
brillq-ledger --db ledger.db show 3f2a91c0
brillq-ledger --db ledger.db approve 3f2a91c0 --by anna --note "known supplier"
brillq-ledger --db ledger.db reject 3f2a91c0 --by anna --reason "duplicate invoice"
```

The first eight characters of an id are enough. Approval checks the budgets again at that moment; `--override-budget` allows an exception and records it. Pending actions expire after `approval_ttl` (24 hours by default).

Approved actions run when the agent calls the tool again, or from a worker:

```python
ledger.drain({"pay": lambda action: bank.transfer(**action.args)})
```

### Limits, also over midnight

A budget adds up what ran in its period and everything that is still open: approved, running, or with an unknown outcome. What is open may still run today, so it takes its room today, and tomorrow again, until it has run. So the payments that run in one day never come to more than the limit of the day, also when some of them were approved the day before.

```bash
brillq-ledger --db ledger.db budgets
# 1000 EUR per day for pay: 240 spent, 700 reserved, 60 left of 1000 EUR today (UTC)
```

- An action counts for the day on which its run ended, also when a person records the outcome days later.
- An approved action that never runs keeps its room. `history --status approved` shows it, and `reject` takes it back.
- Only a person gets past a limit: with `--override-budget`, or by recording `failed` for a payment that did go through.
- Days, weeks and months begin at midnight UTC, or where you say: `Budget(limit=100, currency="EUR", timezone="Europe/Warsaw")`.
- A limit is in one currency, and `Budget(limit=100)` without `currency` raises `ValueError`: amounts of different currencies are never added up. A budget without a currency counts actions (`max_count`), whatever they cost. An amount that names no currency takes its room under every limit for its action. One in another currency takes none. So where the agent names the currency, the rule that allows names it too, `Rule("allow", action="pay", max_amount=100, currency="EUR")`, and payments in other currencies wait for a person.

### When the outcome is not known

A connection can break after the bank has paid. So an exception says nothing about the money, and neither does a crash, a timeout or Ctrl+C: the outcome is `unknown`, the call raises `InDoubt`, the amount stays reserved, and the same request does not run again, unless the service [recognises its key](#exactly-once-and-the-service-behind-the-tool). A person checks and records the truth:

```bash
brillq-ledger --db ledger.db recover     # every action whose outcome is not known, also after a crash
brillq-ledger --db ledger.db resolve 3f2a91c0 --outcome succeeded --by anna --note "seen on the statement"
```

After `--outcome failed` the same request may run again.

`recover` shows two kinds of actions. One that is `unknown` waits for a person. One that is still `executing` either runs or has lost its process: its line names the end of its lease, and from then on `recover` shows it as `unknown`. Whoever is sure that the process is dead can `resolve` it before that.

**When nothing has happened, the tool has to say so.** Name the exceptions that mean it, or raise `NoEffect` yourself. Then the action has `failed`, its amount is free again, and the exception comes through:

```python
from brillq_ledger import NoEffect

@ledger.guard(amount="amount", currency="EUR", key="invoice", must_match=("supplier", "amount"), no_effect=bank.Declined)
def pay(invoice: str, supplier: str, amount: float) -> dict:
    if not bank.is_open():
        raise NoEffect("the bank is closed")
    return bank.transfer(supplier, amount, idempotency_key=ledger.running.key, timeout=60)
```

**The same payment in other words waits as well.** While a payment runs or its outcome is unknown, another request for the same tool with the same amount and currency does not run on its own, whatever its note says and whichever agent asks. It becomes `pending`, and the reason names the payment in doubt. Once a person has recorded that this one failed, the other may run. Where a tool has no amount, one argument in common is enough, unless it is a default. Requests that both have a `key` are told apart by their keys, and what was approved before the first payment began is not held up.

**After a success it waits when the policy says so.** `hold_repeats_within` names the seconds for which an action that was done holds back others like it, and the reason names that action. To be like it takes a little more here: the same amount and currency *and* one further argument in common, such as the recipient or the subject. A default, a date and a yes or no do not count, so equal payments to different recipients go out on the same day, unless they share something else, such as a reason. Where an amount is missing, one argument in common is enough, also a date: a second message to the same channel waits too, unless both have a `key`.

What counts is the moment of the request, so waiting does not release it. What only the policy has allowed is looked at again right before it starts, for actions in doubt as well: of ten requests for one payment that were all allowed at first, one runs. What a person has approved runs. When that run fails, the next try is looked at again as well.

### Exactly once, and the service behind the tool

The ledger starts an action once. Whether the bank, the mail server or the shop has done it once is decided on their side, and when an answer is lost, only they know. So the guarantee depends on what the service can do:

| The service … | What you get | What you do |
|---|---|---|
| **recognises a key that comes again**, as many payment services do | exactly once, without a person | hand over `ledger.running.key` and set `idempotent=True`, or the number of seconds for which the service remembers a key |
| **can be asked** what it has done | exactly once, and your code decides | call `recover()`, which returns every action whose outcome nobody knows; look up each that is `unknown` there and settle it with `resolve()`. One that is still `executing` comes back as `unknown` after `lease_until` |
| **can do neither** | at most once; when an answer is missing, a person decides | leave `idempotent` out; the person uses `recover` and `resolve` |

It holds under these conditions:

- **Everything goes through one ledger.** A tool that the agent can reach another way, or a second ledger file, is outside of it.
- **`no_effect` holds only what is certain.** A timeout, a broken connection or an error 500 does not belong there. The action counts as failed, and its budget is free again.
- **One call, one effect.** Two transfers in one tool are one action for the ledger. If the first one goes through and the second one fails, only you can tell.
- **No retries behind its back.** An HTTP client that repeats a request on its own needs the key as well.
- **The lease is longer than the call.** Give the request a timeout that is shorter than the lease (300 seconds unless you set another).
- **The ledger is not turned back.** One from last night's backup does not know what was done today.

### Several machines

A SQLite file belongs to one machine. Several machines share a ledger in PostgreSQL, with the same rules and the same history. With the library installed, this adds the driver:

```bash
pip install "brillq-ledger[postgres]"
```

```python
ledger = Ledger("postgresql://agent@db.example.com/company", policy)
```

The command line takes the same address as `--db`. Keep the password out of it: `PGPASSWORD` and `~/.pgpass` work as usual. The tables live in a schema of their own, `brillq_ledger`; `?schema=orders` at the end of the address makes a second ledger in the same database. The database has to be in UTF8, and the clocks of the machines have to agree.

### Audit

```bash
brillq-ledger --db ledger.db verify     # 42 events, chain intact, head 9c1e...
brillq-ledger --db ledger.db export > history.jsonl
```

`verify` recomputes the hash chain and checks that every action is exactly as its last event left it. So it notices an event or an action that was edited, removed or inserted, and events that were put in another order. The [format of the history](validation/README.md#the-format-of-the-history) is written down, with a second verifier for Node.js, so nobody has to take our word for it.

What `verify` cannot notice is a history that is intact and not the real one: the newest actions cut off together with their events, an older copy of the file, or a chain that was computed again as a whole. That takes a head that is kept where nobody who writes to the ledger can reach it. Keep the line that `verify` prints, and look later whether the event with that number is still there, with a hash that begins with those digits:

```bash
brillq-ledger --db ledger.db verify                 # 42 events, chain intact, head 9c1e4f0a7b2d8e61: keep this line in another place
brillq-ledger --db ledger.db export | sed -n 42p    # later: event 42 with a "hash" that begins with 9c1e4f0a7b2d8e61, or the history was changed
```

A head vouches for what happened before it. So keep one as often as it matters, for example every evening.

## 🔧 How it works

- `propose()` stores the request under an idempotency key (agent, action, arguments, amount and currency, or your own key) and decides it by the first matching rule. Allowed actions reserve their amount in the budgets at once; approved ones when the person approves.
- A key that comes again leads to the recorded request. `must_match` compares the data; right before a start the ledger compares all of them, whatever `must_match` says. A difference raises `KeyConflict` and is noted in the history.
- `execute()` moves an action to `executing` with a lease inside a database transaction, runs the executor outside it, and records `succeeded` (budget spent), `failed` (budget released) or `unknown` (budget kept reserved).
- A success that cannot be recorded, because the disk is full or the database is away, is tried again for half a minute. All attempts have this one deadline: none begins after it, and none waits beyond it for others who write. Then the call raises `NotRecorded` with the result, and the action stays in doubt. Only an attempt during which the network to PostgreSQL falls silent can take longer, up to the timeouts of that connection (30 seconds).
- Every write happens in one transaction at a time, `BEGIN IMMEDIATE` in SQLite and an advisory lock in PostgreSQL, so two processes cannot create or start the same action twice. A request that takes the place of a failed or refused one is recorded in the same transaction in which the ledger looks at the earlier one: of all requests with one key, at most one is alive.
- A request that may repeat a running one waits up to ten seconds for its end, and then for a person.
- With `hold_repeats_within` a request is compared with every action of the same tool that was done within that time. So choose hours, not months.
- Budgets are counted per day, ISO week, calendar month or in total. The end of a run is never dated before its reservation, so a clock that is set back does not open a limit.

## 🚦 States

`pending` (waits for a person), `approved`, `rejected`, `expired`, `executing`, `succeeded`, `failed`, `unknown`.

## 🤖 Agent Skill

`skills/brillq-ledger/SKILL.md` teaches a coding agent to put the tools of an agent with side effects behind the ledger and to write a policy for them. Copy the folder into your agent's skills directory.

## ⚠️ Limitations

- One SQLite file on a local disk is the source of truth for all processes of one machine. Do not put it on a network drive; [several machines](#several-machines) need PostgreSQL.
- Two equal requests are one action, also when both are wanted. [Equal instalments](#instalments-and-partial-payments) need an argument that tells them apart, such as a number or a date. The parts of one invoice are not added up against its total.
- Without a `key`, the same payment in other words is recognised only while the outcome of the first one is open, and for as long as [`hold_repeats_within`](#when-the-outcome-is-not-known) says. After that another note or another agent makes another payment. Another amount always does.
- Exactly once has [conditions](#exactly-once-and-the-service-behind-the-tool), and one of them is a service that recognises a key or can be asked. Without it a lost answer waits for a person.
- A request that a limit refused stays refused, also when the budget has room again. Propose it once more under a key of its own.
- The lease (300 seconds unless you set another) must be longer than the tool can take. A worker that wakes up after it may still pay, although a person has settled the action in the meantime. A service that recognises the key prevents that.
- Every call that ends with an exception waits for a person, unless `no_effect` names it. Put the guard on the tool that acts, and keep read-only tools outside.
- Tools are plain functions; wrap an async tool in a function that runs it to the end.
- Amounts in different currencies are counted separately; there is no conversion. So every limit names its currency, and a budget without one only counts actions.
- An amount has at most 30 digits before the point and 30 after it. The name of an agent, an action, a category or a currency has at most 150 characters, and a `key` of your own at most 500. None of them contains a NUL character, and neither does the name or the note of a person. What does not fit raises `ValueError` before anything is recorded, in SQLite as in PostgreSQL.
- `verify` notices an event or an action that was edited, removed or inserted. It cannot notice a history that is intact and not the real one: the newest actions cut off together with their events, an older copy of the file, or a chain that someone with write access has computed again. Only [a head kept in another place](#audit) shows that, and it vouches for what happened before it.
- A limit adds up the actions of its period at every request, from the records themselves, so its sums cannot differ from the history. A call therefore takes longer the more actions the period holds. Under a daily limit it took about 1 ms, with 2,000 actions in the file as with 24,000; under a limit with `period="total"` it took 4 ms with 2,000 actions, 12 ms with 8,000 and 29 ms with 24,000 (SQLite, 120 payments a day, the median of 200 calls on a shared Linux machine).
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
| **Tests** | [run on GitHub](https://github.com/brillQ-today/brillq-ledger/actions/workflows/ci.yml) after every change and every week: Linux with Python 3.10 to 3.15, Windows and macOS with Python 3.13, PostgreSQL 15 and 19, together with checks of types and style |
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
