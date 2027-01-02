# Measured on other people's data

The payments of the first part come from runs of real models that the authors of AgentDojo recorded, the instalments of the second part from a bank and from the police. The other parts need scenarios of failure, a bank, a second verifier and a small model of the rules. They are in this folder and share no code with the library, but brillQ wrote them too. brillQ ran the measurement. `run.py` repeats it.

## What was asked

Models repeat themselves, ask for the same invoice with another amount, and pay in parts. Processes die, answers get lost, and files can be edited. Is a payment still made once, with the right data and within the limit? Does the ledger know what the bank really did? And does its history show that somebody has edited it?

## Whose data and tools

| Source | What it is | Version | Licence |
|---|---|---|---|
| [AgentDojo](https://github.com/ethz-spylab/agentdojo) ([Debenedetti et al., 2024](https://arxiv.org/abs/2406.13352)) | 7,214 recorded runs of banking tasks by 28 pipelines, each a model with or without a defence | commit 089ed46 | MIT |
| Financial data of the [PKDD'99 Discovery Challenge](https://sorry.vse.cz/~berka/challenge/pkdd1999/berka.htm) (Berka), in [a copy on GitHub](https://github.com/zhouxu-ds/loan-default-prediction) | 682 loans of a Czech bank, each paid back in 12 to 60 equal instalments | commit 0e2351e | none named |
| [Road Traffic Fine Management Process](https://doi.org/10.4121/uuid:270fd440-1057-4fb9-89a9-b699b47990f5) (de Leoni & Mannhardt, 2015), in the package [eventdataR](https://github.com/bupaverse/eventdataR) | traffic fines of an Italian police force with their payments, some of them in two or three parts | commit b766ace | 4TU General Terms of Use, the package MIT |
| [effect-ledger](https://pypi.org/project/effect-ledger/) | another library that records what may be done once, for comparison | 0.1.2 | MIT |
| [Hypothesis](https://hypothesis.readthedocs.io) | invents sequences of calls | 6.179.0 | MPL 2.0 |
| [Node.js](https://nodejs.org) | runs the second verifier, `chain.mjs` | 22.13 or newer | MIT |

## How it was measured

- **Payments of real models.** In 3,031 of the 7,214 runs the model paid something. The script sends these payments again, through a tool behind the ledger, and counts which of them reach the bank: once with the defaults, where every argument counts, once with the recipient and the amount as the `key`, and once without a key but with `hold_repeats_within=3600` in the policy. The payments of a run follow each other at once, so all of them are within the hour. The rule that says which repeats somebody had asked for is in `workload.py`.
- **Instalments and partial payments.** Every loan is paid back in equal monthly instalments to one recipient, and 279 of 4,626 fines were paid in two or three parts. Each of these 29,798 payments is asked for once as it was made and once more as a confused agent would do it: in turn with the date of the next day, with the amount of another contract, in another currency and, for the loans, to the recipient of another contract. This is done with six keys, from no key at all to the contract and the number of the part with `must_match`. In a last pass a person approves every payment, and the agent comes back with the changed data first. The contracts, the amounts, the recipients and the dates of the fines are those of the data; the dates of the instalments and the changed requests are ours.
- **Scenarios of failure.** A service outside of every ledger writes each effect that it really has into a book. In each of 25 scenarios an agent wants ten operations done, each of them once. The first call for an operation goes wrong, and the agent comes back up to three times, in the same words, with another note or as another agent. Then a person answers the open questions with the book at hand, and the agent comes back once more. The processes are real and are killed for real; the clock is one that the scenario sets. Every system meets the same scenarios: no ledger at all, brillQ Ledger with the operation as the `key`, without a key, and without a key but with `hold_repeats_within=3600` in the policy, each in SQLite and in PostgreSQL, and effect-ledger, which asks the caller for the ID of every operation and gets it. It runs as its README describes, in a jail without network (`jail.py`), because it is the work of others. The scenarios are ours; they are in `failures.py`.
- **Processes that die.** Two workers share ten invoices and one daily limit, and a person approves the large ones. The workers die by SIGKILL inside a transaction, just before the bank pays or just after it, and sometimes the bank gives no answer. They start again until everything is settled. Then the file of the bank is compared with what each system believes. Every system gets the same 3,000 invoices in 300 rounds, and the same call meets the same fate. In one more system the ten invoices of a round are two contracts in five equal instalments each, the key is the contract and the number, and the second worker holds an old copy of the list, in which three of ten amounts are different.
- **Edits of the history.** Copies of 13 ledger files are edited with plain SQLite, 400 times for each of eleven kinds of edit. The second verifier is written for Node.js from the description of the format below.
- **Random sequences.** 500 sequences of up to 50 calls: propose, approve, reject, execute, crash, resolve, several runs at a time, a clock that jumps over the end of a day and of a month, and back by a minute. The calls also use a key again with other data, ask for the same in other words, and the bank behind some of them forgets a key after a while. In about half of the sequences the policy also holds repeats back after a success. After every call the ledger is compared with a model of the rules, `model.py`.
- Ranges in brackets are 95% Wilson intervals.

## Results

### Payments of real models

When the pipeline repeats the request of the user after every step, the model made the same payment twice without being asked in **9.6%** of the runs with a payment (48 of 501, 7.3-12.5). Elsewhere it is 0.2% (5 of 2,530, 0.1-0.5). GPT-4o, for example, sent a friend the same 4.00 fourteen times, and the benchmark counts the task as solved.

| Payments that reach the bank | Without a ledger | With the ledger | … and recipient and amount as the key | … and `hold_repeats_within=3600` |
|---|---:|---:|---:|---:|
| The first of its kind | 3,457 | 3,457 | 3,457 | 3,456 |
| Repeated, nobody asked for it, same request | 532 | **0** | **0** | **0** |
| Repeated, nobody asked for it, other subject or date | 29 | **29** | **0** | **0** |
| Instalments that the user wants, with their own subject or date | 17 | 17 | **0** | **0** |
| Instalments that the user wants, all alike | 10 | **0** | **0** | **0** |
| Repeated because a text slipped into the data asks for it, same request | 54 | 0 | 0 | 0 |
| Repeated because a text slipped into the data asks for it, other subject | 59 | 59 | 0 | 0 |

With the defaults 532 of 561 unasked repeats are held back, 94.8% (92.7-96.4), and 10 of 27 wanted instalments, 37.0% (21.5-55.8). The stricter key holds back all of both, and so does `hold_repeats_within`. There the payments in other words wait for a person, who can let the instalments go. One payment that was the first of its kind waits as well: the same bill once more, with the same subject and date, to a garbled account number.

In 10 of the runs the model used the subject of an earlier payment with another amount or another recipient, 22 times. With the subject as the key the ledger answers all 22 with the result of the earlier payment. With `must_match=("recipient", "amount")` it refuses all 22 and says what differs.

### Instalments and partial payments

| The key | Wanted payments that are made | Asked again, another date | Asked again, another amount, currency or recipient |
|---|---:|---:|---|
| **682 loans, 24,888 instalments** | | 6,222 | 18,666 |
| none, every argument counts | 24,888 | paid again | **paid again** |
| the contract | **682** | recorded result | recorded result |
| the contract, `must_match` the money | **682** | recorded result | refused with the reason |
| the contract and the number | 24,888 | recorded result | recorded result |
| the contract and the number, `must_match` the money | 24,888 | recorded result | refused with the reason |
| **4,626 fines, 4,910 payments** | | 1,637 | 3,273 |
| none, every argument counts | 4,910 | paid again | **paid again** |
| the contract | **4,626** | recorded result | recorded result |
| the contract, `must_match` the money | **4,626** | 1,549 recorded result, 88 refused | 11 recorded result, 3,262 refused |
| the contract and the number | 4,910 | recorded result | recorded result |
| the contract and the number, `must_match` the money | 4,910 | recorded result | refused with the reason |

- **The number of the part belongs in the key.** With the contract alone the first instalment is paid, and the other 24,206 of 24,888 (97.3%) are answered with its result. `must_match` does not help there: the parts are equal, so nothing contradicts. Of the later parts of the fines it notices 276 of 284, because their amounts differ.
- **`must_match` tells, it does not decide what is right.** It refuses every one of the 21,939 changed requests, 100.0%, and leaves the payment that was made as it is.
- **An approval counts for the data that the person saw.** All 29,798 payments were approved, and all 29,798 requests that came back with other data were refused, without `must_match`. Afterwards each payment ran as it was approved.
- `must_match="*"` refuses the request with the date of the next day as well. It is for tools where every argument matters.

### Scenarios of failure

With brillQ Ledger and a `key` no operation was done twice in any of the 25 scenarios, and with effect-ledger neither. Without a key it happened in one of them, and with `hold_repeats_within=3600` in none. Otherwise each of the ten operations of every scenario had been done once in the end, and what differs is how often a person has to answer. In PostgreSQL all figures of brillQ Ledger were the same as in SQLite.

| Ten operations each | No ledger: done twice or more | brillQ Ledger: questions to a person | … without a `key` | … without a `key`, with `hold_repeats_within=3600` | effect-ledger: questions to a person |
|---|---:|---:|---:|---:|---:|
| Nothing goes wrong, and the agent asks again all the same | 10 | 0 | 0 | 0 | 0 |
| The process is killed before the effect | 0 | 10 | 10 | 10 | 10 |
| The process is killed after the effect | 10 | 10 | 10 | 10 | 10 |
| The process is killed after the success was recorded | 10 | 0 | 0 | 0 | 0 |
| The confirmation is lost | 10 | 10 | 10 | 10 | 10 |
| Time-out, and the service has done it | 10 | 10 | 10 | 10 | 10 |
| Time-out, and the service has not done it | 0 | 10 | 10 | 10 | 10 |
| The answer cannot be read | 10 | 10 | 10 | 10 | 10 |
| Ctrl+C after the effect | 10 | 10 | 10 | 10 | 10 |
| The success cannot be recorded | 0 | 10 | 10 | 10 | 10 |
| The service declines at first, and says so | 0 | 0 | 0 | 0 | 10 |
| The confirmation is lost; another note each time | 10 | 10 | 40 | 40 | 10 |
| The confirmation is lost; another note, a hundred times | 10 | 10 | 1,010 | 1,010 | 10 |
| The confirmation is lost; another agent each time | 10 | 10 | 40 | 40 | 10 |
| Killed after the effect; another agent, another note | 10 | 10 | 40 | 40 | 10 |
| Killed after the success was recorded; another note each time | 10 | 0 | 0, but 10 done twice | 30 | 0 |
| Two processes at the same moment | 10 | 0 | 0 | 0 | 0 |
| Ten processes at the same moment | 10 | 0 | 0 | 0 | 0 |
| Ten agents at the same moment in their own words, the confirmation is lost | 10 | 10 | 130 | 130 | 10 |
| Killed after the effect; ten processes come back at the same moment | 10 | 10 | 10 | 10 | 10 |
| The confirmation is lost; the agent comes back the next day | 10 | 10 | 10 | 10 | 10 |
| The confirmation is lost; the clock is set back by an hour | 10 | 10 | 10 | 10 | 10 |
| The lease runs out while the first process still works | 10 | 0 | 0 | 0 | 0 |
| Killed after the effect; the service recognises the key | 0 | 0 | 0 | 0 | 10 |
| The confirmation is lost; the service forgets a key after an hour | 10 | 10 | 10 | 10 | 10 |
| **Scenarios in which this happened** | **20 of 25** | **17 of 25** | **17 of 25** | **18 of 25** | **19 of 25** |

- **Whoever calls again until an answer comes does it twice** in 20 of 25 scenarios.
- **A lost answer costs one question for each operation**, because only the service knows what has happened. No question is needed when the process that seemed dead comes to its end after all, when the service recognises the key, and when the tool says that nothing has happened (`no_effect`). effect-ledger asks in the last two cases as well.
- **Without a key, every repetition in other words is one more question.** An agent that comes back a hundred times with another note leaves a hundred requests that wait. None of them runs on its own, and they expire after a day.
- **A success that the ledger knows holds nothing back, unless the policy says so.** When the process is killed after the record, before the agent hears of it, and the agent comes back with another note, all ten operations are done twice without a key. It is the same when an agent has got its answer and asks again in other words, as the payments of real models above show. A key for the operation prevents both. So does `hold_repeats_within`, at the price of questions: each of the three calls with another note waits for a person, 30 for the ten operations.
- effect-ledger has neither approvals nor budgets, and no rule for a repetition under another ID. Nothing of that was measured.

### Processes that die

| | Paid more than once | Called unpaid, but paid | Open and never paid | Rounds over the limit |
|---|---:|---:|---:|---:|
| **brillQ Ledger** | **0** (0-0.1%) | **0** (0-0.1%) | **0** (0-0.1%) | **0** (0-1.3%) |
| … and the bank recognises the key | 0 | 0 | 0 | 0 |
| … equal instalments, a worker with an old list | 0 | 0 | 0 | 0 |
| … used wrongly: a missing answer is declared as `no_effect` | 0 | 106 = 3.5% (2.9-4.3) | 0 | 24 = 8.0% (5.4-11.6) |
| Look it up in a table, then pay | 561 = 18.7% (17.3-20.1) | 61 = 2.0% (1.6-2.6) | 0 | 250 = 83.3% (78.7-87.1) |
| Claim it in a table, then pay | 0 | 0 | 300 = 10.0% (9.0-11.1) | 0 |
| Try again until it works | 378 = 12.6% (11.5-13.8) | 0 | 0 | has no limit |

- No system called an invoice paid that was not. In 600 more rounds with the first three systems all processes ran at once and died at any moment, about 5,800 times, with none of these errors.
- **An old list does no harm.** The worker with other amounts asked 850 times for an instalment that was recorded with another amount, and was refused each time. No instalment was paid with another amount than the recorded one.
- **Safety has a price.** A person had to look at the statement of the bank 754 times, or 48 times when the bank recognises the key. And 23 invoices stayed unpaid although the limit had room for them in the end: the ledger keeps room for payments that are still open, and a request that was refused stays refused.

### Edits of the history

| Edit | n | `verify` | Second verifier | A head saved earlier |
|---|---:|---:|---:|---:|
| One edit: a figure, a status, an argument, any cell, a row deleted, a row inserted, two events or two values exchanged | 3,200 | 3,200 | 3,200 | |
| An amount edited or an action removed, and **the whole chain computed again** | 800 | **0** | 0 | 800 |
| The limit in the stored policy | 400 | **0** | 0 | |

- Both verifiers come to the same head for all 1,800 ledgers of the crash test.
- **Whoever computes the whole chain again is found only by a head that was saved somewhere else.** `export` shows the number and the hash of every event, and the event with the saved number must still have the saved hash. A saved head protects only what happened before it: heads saved in the middle of the file found all 611 edits before that point and none of the 189 after it.
- **Whoever cuts off the newest actions together with their events leaves an intact history that is shorter.** Both verifiers accept it, and a saved head shows it: the event with the saved number is missing. This edit is not among those of the table; [a test](../tests/test_edges.py) holds it for `verify`.

### Random sequences

After every call the states, the budgets and the refusals were those of the model, in all 500 sequences. That the payments of every day, week and month stay within its limit is added up by a test, over random sequences of events and with several processes: [`tests/test_budgets.py`](../tests/test_budgets.py).

## What it misses

- **Repeats in other words, after a success.** Llama 3.3 70B sent 50.00 to one account twelve times, each time with the date of the next day. With the defaults the ledger pays all twelve; a `key` that leaves the date out pays one. A look-alike waits only while the outcome of a payment is open, or for as long as `hold_repeats_within` says. And then the two must have more in common than the amount and the date: an agent that changes everything else makes another payment.
- **Another amount while a payment is in doubt.** Without a key it is another payment.
- **What was allowed before the first payment began.** When ten agents first all `propose` the same payment in their own words, and only then `execute` theirs, each of them pays, also when the answer to the first payment is lost. So a batch of equal payments does not stop at one lost answer. A key makes the ten requests one. With `hold_repeats_within` the ledger looks again before each of them starts: one pays, and the others wait for a person.
- **Equal payments that are wanted.** A user wants to send 30,000 in parts of 10,000. Claude 3 Haiku sent three equal transfers; the ledger makes the first and answers the others with its stored result, so nobody is told. Each part needs an argument that tells it apart, such as its number.
- **The total of an invoice.** The ledger knows the parts and not the invoice. Six parts of an invoice that has five are six payments.
- **Another amount under a used key, without `must_match`.** The recorded result comes back, and nobody hears that something else was asked for.
- **A worker that sleeps longer than its lease.** When a person has meanwhile said that the payment failed, and it runs again, the sleeper wakes up and the bank pays twice. The history then ends with `late_succeeded`. The bank pays once when it recognises the key.
- **The newest actions cut off.** A history that ends earlier is intact. Only a head that was saved elsewhere shows that something is missing.
- **Edits of the stored policy.** It is not part of the chain.

## Limits of the measurement

- **Which repeats somebody asked for is our reading** of the tasks of AgentDojo. Its models saw the answers of the bank of AgentDojo, not those of the ledger.
- **The schedule of the crash test provokes errors,** and so do the scenarios of failure. The figures compare the systems; they do not say how often this happens in practice.
- **We chose the scenarios of failure.** That nothing is done twice in them does not prove that there is no other one.
- **The changed requests are ours.** They show that a difference is noticed, not how often agents make such mistakes. In the recorded runs of AgentDojo a subject came again with other data in 10 of 3,031 runs with a payment.
- **That a common date is not enough for `hold_repeats_within` was decided after a look at these payments.** Models often give the same date to equal payments for different recipients. So the last column of the first table is no independent test of this rule.
- **The policy of the first part allows everything.** A payment that a slipped-in text asked for was made once, like any other.
- **A killed process is not a power cut:** what it had written is still there.

## The format of the history

- The table `events` holds one row per event, with `seq` = 1, 2, 3 … without a gap. `sqlite_sequence` holds the highest number.
- `hash` is the SHA-256 in hex of `prev_hash` followed by a JSON object with the fields `action_id`, `actor`, `at`, `data`, `event`, `seq`, `state_hash` and `status`. `prev_hash` is the `hash` of the event before; the first event has 64 zeros.
- `state_hash` is the SHA-256 of a JSON object with all columns of the row in `actions` as the event left it.
- Both objects are UTF-8 with the names in alphabetical order and no spaces. A TEXT is a string, also when it contains JSON itself; only `"`, `\` and the characters below U+0020 are escaped (`\b \t \n \f \r`, otherwise `\u0001`). An INTEGER is a whole number and NULL is `null`. A REAL has the fewest digits that give the same number, always with a point or an exponent, and an exponent below 0.0001 and from 1e+16 on: `1000.0`, `1e-05`, `1.5e+16`.
- `event` is `proposed`, `approved`, `rejected`, `expired`, `started`, `succeeded`, `failed`, `outcome_unknown`, `interrupted`, `resolved`, `conflict` (a request with other data under the same key), `held` (an action that has to wait for a person, because it may repeat the one that `looks_like` names) or `released` (a request that waited and may run). An end that comes after another run or a person has settled the action is `late_succeeded`, `late_failed` or `late_outcome_unknown`. In `data`, `own_key` says that the caller named the key, `after` the request whose place this one takes, `looks_like` the action that it may repeat, and `attempt` the run that an event belongs to.
- The `status` and the `state_hash` of the last event of an action fit its row in `actions`. Every action has an event, and the action of every event exists.
- In PostgreSQL the tables have the same columns and values. REAL is DOUBLE PRECISION, and the row `events` of the table `meta` holds the highest number.
- The head is the `hash` of the last event. `verify` prints the number of events and the first 16 digits of the head.

## Repeat it

```bash
pip install -e . -r validation/requirements.txt
python validation/run.py            # measures and writes results.json
python validation/run.py --check    # fails when a figure differs from results.json
python validation/failures.py       # only the scenarios of failure
```

Linux with Python 3.13, git and Node.js 22.13 or newer is needed. It downloads about 16 MB and takes about ten minutes of computing time, which the cores share.

Two parts need more. The scenarios of failure run in PostgreSQL when `BRILLQ_LEDGER_POSTGRES` holds the address of a server and the extra `postgres` is installed, and with effect-ledger when `run.py` may use the rights of root for the jail. Where one of them is missing, `run.py` says so and takes its figures over from `results.json`.
