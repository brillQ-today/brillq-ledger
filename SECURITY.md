# Security of brillQ Ledger

brillQ Ledger stands between an agent and the tools that act. A security problem here is an action that runs when it should not, or a history that can be changed without a trace.

## Report a vulnerability

Please do not open a public issue for it. Write to [hello@brillq.today](mailto:hello@brillq.today?subject=Security%20of%20brillq-ledger), or use **Report a vulnerability** on the [security page](https://github.com/brillQ-today/brillq-ledger/security) where GitHub shows that button.

A good report names the commit or version you used, the smallest input that shows the problem (made-up data, please), what happens, and what an attacker gains by it.

We aim to answer within five working days, to say whether we can repeat the problem and what happens next. The correction comes with a test that fails without it, and with your name in the changelog if you want it there. The date of publication is agreed with you.

## Versions we look after

The `main` branch and the latest release.

## What counts as a vulnerability

- an action that runs twice for the same key, also after a crash, after a lost answer, or from several processes or machines;
- an action that runs without the approval that the policy asks for, after a rejection or an expiry, or with another tool, amount, currency or other arguments than the approved ones;
- a decision of a person that reaches another action than the one whose id they gave, also when an agent uses this id as a key;
- a request with other data than the recorded ones that is not refused although `must_match` names these data;
- spending that goes past a budget, also when the day changes between the approval and the payment;
- a recorded event that is edited, removed or put in another order while `verify` still reports an intact history (other than by cutting off its newest part or rewriting the whole chain, as described below);
- text of an agent that changes the database in any other way than as recorded data.

In every brillQ library also: a report page that runs a script or loads something, a report written over a file that is not an earlier report, input that reaches the terminal as a control sequence, and a small input that keeps the tool busy without end or fills the memory.

## What it touches

| | |
|---|---|
| Network | none with a SQLite file; with a `postgresql://` address the connection to that server |
| Files | one SQLite database that you name, with the `-wal` and `-shm` files that SQLite keeps next to it; reads the policy file you name; writes the export and the report you ask for (never over a file that is not an earlier report) |
| Programs | none: it calls the Python functions that you hand to it |
| Environment | `NO_COLOR`, `FORCE_COLOR`, `CLICOLOR_FORCE` and `TERM` for the colours, `BRILLQ_DEBUG` to show full errors; the PostgreSQL driver reads its usual variables, such as `PGPASSWORD` |
| Data run as code | never: no `eval`, `exec` or `pickle` |
| Other packages | none at run time; `psycopg` for a ledger in PostgreSQL (the extra `postgres`) |

## Known limits

These follow from how the library works. They are not vulnerabilities, and the [README](README.md) has more of them; ideas for narrowing them are welcome as ordinary [issues](https://github.com/brillQ-today/brillq-ledger/issues).

- **Arguments, results and errors are stored as plain text.** Protect the file or the database like the data in it, and keep passwords and keys out of the arguments. The connection to PostgreSQL is encrypted and checked as the address says: add `sslmode=verify-full` when the server is elsewhere.
- **Someone who may write to the file or the tables can replace them,** cut off the newest actions together with their events, or compute the whole chain again. What is left is an intact history, so `verify` cannot notice it. Keep the line that `verify` prints in another place: the event with that number must still be there, with that hash. The README shows [how](README.md#audit).
- **It guards the actions that go through it.** A tool that the agent can also reach directly is not protected.
- **Exactly once needs the service behind the tool.** The ledger starts an action once; whether a lost answer means "done" only the service knows. The README lists [the conditions](README.md#exactly-once-and-the-service-behind-the-tool).
- **Without a key, other words are another request** once the outcome of the first one is known. The ledger holds back a call that may repeat it only while it is open, and for as long as `hold_repeats_within` of the policy says.
- **Without `must_match` a used key answers with the recorded result**, also when the request says another amount. Nothing runs twice, but nobody is told. Name the recipient, the amount and the currency for payments.

## Where the code comes from

Install brillQ Ledger from [this repository](https://github.com/brillQ-today/brillq-ledger). Releases on PyPI are built here, by the [release workflow](.github/workflows/release.yml), and PyPI names this repository as the publisher of each file. A package called `brillq-ledger` that does not show this, or that lies in another place, is not ours.
