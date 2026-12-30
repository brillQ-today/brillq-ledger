# Changelog

## 0.1.0

First public release.

- Policies with allow, approve and deny rules by action, agent, category, currency and amount.
- Budgets per day, week, month or in total, by amount and by number of actions.
- Idempotency keys, exactly-once execution with leases, crash recovery and the `unknown` state.
- Approval, rejection, expiry, budget override, worker `drain()`, tool decorator `guard()`; its `key` says which calls are the same request, for example one payment per invoice.
- Hash-chained event history with verification and export.
- Measured with payments that real models made, processes that are killed on the way and a second verifier in another language (`validation/`).
- `brillq-ledger` command for pending actions, decisions, budgets, recovery and audit.
- Agent Skill in `skills/brillq-ledger`.
- `brillq-ledger demo`: a tour on built-in sample data that needs no setup, and an overview when the command is run without arguments.
- Coloured output on terminals (switched off by `NO_COLOR`), one-line messages instead of tracebacks for wrong input, and `python -m brillq_ledger` as a second way to start the tool.
- Visual reports: `brillq-ledger --db ledger.db report ledger.html` saves the result as an animated picture (`.svg`) or a self-contained page (`.html`), in light and dark.
