# Does brillQ Ledger pay once when models repeat themselves and processes die?

The payments in part 1 come from runs of real models that the authors named there have published. The judges are not part of the library: a bank that keeps its own file, a second verifier in another language, and a small model of the rules. brillQ ran the measurement, and the script in this folder repeats it.

## 1. Payments of real models

[AgentDojo](https://github.com/ethz-spylab/agentdojo) (Debenedetti et al., NeurIPS 2024, [arXiv 2406.13352](https://arxiv.org/abs/2406.13352), MIT) contains 7,214 runs of banking tasks by 28 pipelines, each a model with or without a defence. In 3,031 runs the model paid something. The script sends these payments once more, through a tool behind the ledger.

A model made the same payment twice without being asked in **9.6%** of these runs (48 of 501, 95% interval 7.3–12.5) when the pipeline repeats the request of the user after every step, and in 0.2% elsewhere (5 of 2,530, 0.1–0.5). GPT-4o, for example, sent a friend the same 4.00 fourteen times, and the benchmark counts the task as solved.

| Payments | Without a ledger | With the ledger |
|---|---:|---:|
| The first of its kind | 3,457 | 3,457 |
| Repeated, nobody asked for it, same request | 532 | **0** |
| Repeated, nobody asked for it, other subject or date | 29 | **29** |
| Instalments that the user wants, with their own subject or date | 17 | 17 |
| Instalments that the user wants, all alike | 10 | **0** |
| Repeated because a text slipped into the data asks for it: same request, other subject | 54, 59 | 0, 59 |

A simple rule, one payment per recipient and amount, stops every repeat, also all 27 instalments that the user wants.

## 2. Processes that die

Two workers share ten invoices and one daily limit, and a person approves the large ones. The workers die by SIGKILL inside a transaction, just before the bank pays or just after it, and sometimes the bank gives no answer. They start again until everything is settled. Then the file of the bank is compared with what each system believes. Every system gets the same 3,000 invoices in 300 rounds, and the same call meets the same fate.

| | Paid more than once | Called unpaid, but paid | Open and never paid | Rounds over the limit |
|---|---:|---:|---:|---:|
| **brillQ Ledger** | **0** (0–0.1%) | **0** (0–0.1%) | **0** (0–0.1%) | **0** (0–1.3%) |
| … and the bank recognises the key | 0 | 0 | 0 | 0 |
| … used wrongly: a missing answer is reported as an ordinary error | 0 | 106 = 3.5% (2.9–4.3) | 0 | 24 = 8.0% (5.4–11.6) |
| Look it up in a table, then pay | 561 = 18.7% (17.3–20.1) | 61 = 2.0% (1.6–2.6) | 0 | 250 = 83.3% (78.7–87.1) |
| Claim it in a table, then pay | 0 | 0 | 300 = 10.0% (9.0–11.1) | 0 |
| Try again until it works | 378 = 12.6% (11.5–13.8) | 0 | 0 | has no limit |

No system called an invoice paid that was not. In 400 more rounds with the first two systems all processes ran at once and were killed at any moment, thousands of times, with none of these errors.

Safety has a price. A person had to look at the statement of the bank 743 times, or 45 times when the bank recognises the key. And 24 invoices stayed unpaid although the limit had room for them in the end: the ledger keeps room for payments that are still open, and a request that was refused stays refused.

## 3. Edits of the history

Copies of 13 ledger files are edited with plain SQLite, 400 times for each of eleven kinds of edit. The second verifier, `chain.mjs`, is written for Node.js from the description of the format below and shares no code with the library. Both come to the same head for all 1,300 ledgers of the crash test.

| Edit | n | `verify` | Second verifier | A head saved earlier |
|---|---:|---:|---:|---:|
| One edit: a figure, a status, an argument, any cell, a row deleted, a row inserted, two events or two values exchanged | 3,200 | 3,200 | 3,200 | |
| An amount edited or an action removed, and **the whole chain computed again** | 800 | **0** | 0 | 800 |
| The limit in the stored policy | 400 | **0** | 0 | |

Whoever computes the whole chain again is found only by a head that was saved somewhere else: `export` shows the number and the hash of every event, and the event with the saved number must still have the saved hash. A saved head protects only what happened before it. Heads saved in the middle of the file found all 605 edits before that point and none of the 195 after it.

## 4. Random sequences

[Hypothesis](https://hypothesis.readthedocs.io) made 500 sequences of up to 50 calls: propose, approve, reject, execute, crash, resolve, several runs at a time, a clock that jumps. After every call the states, the budgets and the refusals were those of a model of the rules in about a hundred lines (`model.py`).

## What it misses

- **Repeats in other words.** Llama 3.3 70B sent 50.00 to one account twelve times, each time with the date of the next day. The ledger pays all twelve.
- **Equal payments that are wanted.** A user wants to send 30,000 in parts of 10,000. Claude 3 Haiku sent three equal transfers; the ledger makes the first and answers the others with its stored result, so nobody is told. Each part needs an argument that tells it apart, or its own `key`.
- **A worker that sleeps longer than its lease.** When a person has meanwhile said that the payment failed, and it runs again, the sleeper wakes up and the bank pays twice. The history then ends with `late_succeeded`. The bank pays once when it recognises the key.
- **Edits of the stored policy.** It is not part of the chain.

## Limits

- Which repeats somebody asked for is our reading of the tasks of AgentDojo; the rule is in `workload.py`. Its models saw the answers of the bank of AgentDojo, not those of the ledger.
- The schedule of part 2 provokes errors. The shares compare the systems; they do not say how often this happens in practice.
- The policy of part 1 allows everything. A payment that a slipped-in text asked for was made once, like any other.
- A killed process is not a power cut: what it had written is still there.
- The bank, the second verifier and the model are not part of the library, but brillQ wrote them too.

## The format of the history

- The table `events` holds one row per event, with `seq` = 1, 2, 3 … without a gap. `sqlite_sequence` holds the highest number.
- `hash` is the SHA-256 in hex of `prev_hash` followed by a JSON object with the fields `action_id`, `actor`, `at`, `data`, `event`, `seq`, `state_hash` and `status`. `prev_hash` is the `hash` of the event before; the first event has 64 zeros.
- `state_hash` is the SHA-256 of a JSON object with all columns of the row in `actions` as the event left it.
- Both objects are UTF-8 with the names in alphabetical order and no spaces. A TEXT is a string, also when it contains JSON itself; only `"`, `\` and the characters below U+0020 are escaped (`\b \t \n \f \r`, otherwise `\u0001`). An INTEGER is a whole number and NULL is `null`. A REAL has the fewest digits that give the same number, always with a point or an exponent, and an exponent below 0.0001 and from 1e+16 on: `1000.0`, `1e-05`, `1.5e+16`.
- The `status` and the `state_hash` of the last event of an action fit its row in `actions`. Every action has an event, and the action of every event exists.
- The head is the `hash` of the last event. `verify` prints the number of events and the first 16 digits of the head.

## Repeat it

```bash
pip install -e . -r validation/requirements.txt
python validation/run.py            # measures and writes results.json
python validation/run.py --check    # fails when a figure differs from results.json
```

Linux with Python 3.13, git and Node.js 22.13 or newer is needed. It downloads about 15 MB and takes two to three minutes on four cores.
