---
name: brillq-ledger
description: Put the side-effect tools of an AI agent (payments, e-mails, orders, record changes, deletions) behind approval rules, exactly-once execution and spending limits with the brillq-ledger library. Use when an agent gets tools that change the outside world, when duplicate actions or runaway spending must be prevented, or when a person must approve some actions.
license: Apache-2.0
compatibility: Requires Python 3.10+ and the brillq-ledger package (pip install git+https://github.com/brillQ-today/brillq-ledger).
---

# Guarding agent actions with brillq-ledger

## Steps

1. List the agent's tools and sort them:
   - read-only tools (search, read file): no ledger needed;
   - tools with side effects (send, pay, create, update, delete): go through the ledger.
2. Write the policy. Order matters: the first matching rule wins.
   - `Rule("deny", ...)` for what must never happen (for example amounts above a hard cap, deleting production data).
   - `Rule("allow", ...)` for routine, low-risk actions (small amounts, internal notifications).
   - `Rule("approve", ...)` for the rest. Leave `Policy(default="approve")` so unknown tools wait for a person.
   - `Budget(...)` for money per day or month, and `max_count` for actions such as e-mails.
3. Wrap each side-effect tool:
   ```python
   @ledger.guard(agent="support-bot", amount="amount", currency="EUR", key="order_id", must_match=("customer", "amount"))
   def refund(order_id: str, customer: str, amount: float, note: str = ""): ...
   ```
   - `amount` and `currency` say what the rules and budgets look at. When one for this tool needs them and they are missing, `guard()` raises `ValueError`; a request without them waits for a person.
   - `key` names the argument that says what the action is about (an invoice, an order). A repeated call with another date or note then does not act twice. Without it every argument counts.
   - `must_match` names what has to stay the same: for payments the recipient, the amount and the currency. A call with another amount raises `KeyConflict` instead of returning the result of the first one.
   - Several payments for one invoice are told apart by their number: `key=lambda v: (v["invoice"], v["part"])`. Never use the invoice alone when it is paid in parts.
4. Handle `ApprovalRequired` and `KeyConflict` in the agent loop: show the message to the user and stop that branch. Do not retry; the ledger returns the same record anyway. Do not make up another key to get around a conflict.
5. Find out what the service does with a key that comes again:
   - it recognises the key: hand over `ledger.running.key` inside the tool (`action.key` in an executor) and set `idempotent=True`, or the number of seconds for which it remembers a key;
   - it does not: leave `idempotent` out.
   In both cases raise `OutcomeUnknown` when the tool cannot tell whether the call took effect (timeout, broken connection, error 5xx), and give the call a timeout shorter than the lease.
   Any other exception means that nothing happened. The same call then raises `InvalidState` with the reason; set `retry_failed=True` when such a failure can pass and the call may run again.
6. Run `ledger.drain(handlers)` in a worker, or let the agent call the tool again after approval.

## Checking the work

- A test where the same tool call is made twice must show one execution.
- A test where the call comes again with another amount must raise `KeyConflict`, and a test with two equal instalments must show two executions.
- A test above the budget must show `rejected` or `pending`, never `succeeded`.
- `brillq-ledger --db ledger.db verify` must report an intact chain.

## Show the result to a person

Save it as a page with a picture on top, one file that works offline, and give the person its path:

```bash
brillq-ledger --db ledger.db report ledger.html
```

A name ending in `.svg` saves the picture alone.
