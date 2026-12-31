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
   @ledger.guard(agent="support-bot", amount="amount", currency="EUR")
   def refund(order_id: str, amount: float): ...
   ```
   Every argument counts when the ledger looks for a repeat. If one argument says what the action is about (an invoice, an order), name it: `key="order_id"`. A repeated call with another date or note then does not act twice.
4. Handle `ApprovalRequired` in the agent loop: show the message to the user and stop that branch. Do not retry; the ledger returns the same pending record anyway.
5. If the real service accepts an idempotency key, pass `action.key` and propose with `idempotent=True`. If an executor cannot tell whether a call took effect (timeout), raise `OutcomeUnknown`.
6. Run `ledger.drain(handlers)` in a worker, or let the agent call the tool again after approval.

## Checking the work

- A test where the same tool call is made twice must show one execution.
- A test above the budget must show `rejected` or `pending`, never `succeeded`.
- `brillq-ledger --db ledger.db verify` must report an intact chain.

## Show the result to a person

Save it as a page with a picture on top, one file that works offline, and give the person its path:

```bash
brillq-ledger --db ledger.db report ledger.html
```

A name ending in `.svg` saves the picture alone.
