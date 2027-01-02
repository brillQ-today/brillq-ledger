# Changelog

## 0.1.0

First public release.

- Policies with allow, approve and deny rules by action, agent, category, currency and amount. A name in a rule or a budget means itself, and only `*` stands for any text. A forgotten amount or currency does not lift a rule or a budget, also not one for every action: a person decides then, and `guard()` refuses to wrap the tool without it.
- Budgets per day, week, month or in total, by amount and by number of actions, in UTC or a time zone of your choice. What ran in a period and everything that is still open stay within the limit together, also when an action is approved on one day and runs on another. `budgets()`, the command line and the report show what is spent, reserved and left. A limit names its currency, and amounts of different currencies are never added up; a budget without a currency counts actions.
- Idempotency keys, exactly-once execution with leases, crash recovery and the `unknown` state. The conditions for the service behind a tool are written down in the README.
- An exception leaves the outcome of an action `unknown`, because nobody can tell whether it took effect: the call raises `InDoubt`, and the same request does not run again. A tool that knows that nothing has happened raises `NoEffect`, or `no_effect` names the exceptions that mean it.
- While an action runs or its outcome is unknown, a request that may repeat it in other words waits for a person: the same tool with the same amount and currency or, where an amount is missing, with an argument in common.
- `hold_repeats_within` in the policy does this for some time after a success as well, for a request that has one more argument in common with the one that was done, such as the recipient. It is off by default.
- A success that cannot be recorded at once is recorded as soon as the database answers again; all attempts have one deadline of half a minute, and then the call raises `NotRecorded` with the result.
- One SQLite file for the processes of one machine, or a PostgreSQL database for several machines (`Ledger("postgresql://...")`, extra `postgres`), with the same rules and the same history. A process may fork while a ledger is open.
- `must_match` names the data that have to stay the same under a key, for example the recipient, the amount and the currency: a request that says something else raises `KeyConflict` with the differences, and the history keeps it. An action that still has to run starts only with exactly the recorded data. Data are the same when the ledger records the same text for them: a tuple and the list of its items are, `40` and `40.0` are not. A key of one's own belongs to one action, and the same key with another action raises `KeyConflict`.
- Approval, rejection, expiry, budget override, worker `drain()`, tool decorator `guard()`; its `key` says which calls are the same request, for example one payment per invoice or per instalment, and `retry_failed` whether a request that failed may run again.
- Hash-chained event history with verification and export. The README says what `verify` notices, and what only a head that is kept in another place shows: a history that was cut off at its end or computed again as a whole.
- Measured with payments that real models made, the instalments of real loans and fines, processes that are killed on the way, a table of scenarios in which something goes wrong, and a second verifier in another language (`validation/`).
- `brillq-ledger` command for pending actions, decisions, budgets, recovery and audit. `recover` shows every action whose outcome nobody knows, also one that a crash has left running, with the end of its lease. Exit code 0 means done, 2 not done with one line that says why, 3 a history that was changed.
- What no ledger can keep is refused before anything is recorded: an amount with more than 30 digits before or after the point, a name of more than 150 characters, a key of more than 500, a NUL character, an agent, an action or a person without a name, a table or an array whose text leaves out rows, a path that is neither a `str` nor an `os.PathLike`, and a policy with a field of a wrong type, with a rule that fits nothing or with a name that is written twice.
- Agent Skill in `skills/brillq-ledger`.
- `brillq-ledger demo`: a tour on built-in sample data that needs no setup, and an overview when the command is run without arguments.
- Coloured output on terminals (switched off by `NO_COLOR`), one-line messages instead of tracebacks for wrong input, and `python -m brillq_ledger` as a second way to start the tool.
- Visual reports: `brillq-ledger --db ledger.db report ledger.html` saves the result as an animated picture (`.svg`) or a self-contained page (`.html`), in light and dark.
