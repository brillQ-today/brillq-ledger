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
   - `Budget(...)` for money per day or month, and `max_count` for actions such as e-mails. A limit names its currency: `Budget(limit=500, currency="EUR", action="refund")`. What is approved and has not run yet takes its room too, on every day until it has run.
   - A name in a rule or a budget means itself. Only `*` stands for any text, as in `search_*`.
   - `hold_repeats_within=3600` when a tool has no argument that can be the `key` (step 3), or when the agent can lose its memory of what it has done. For an hour after a success, a request with the same amount and one more argument in common, such as the recipient, then waits for a person. So does any call with an argument in common when the tool has no amount. Give a `key` to tools that may do the same again soon, such as equal payments to one recipient or messages to one channel.
3. Wrap each side-effect tool:
   ```python
   @ledger.guard(agent="support-bot", amount="amount", currency="EUR", key="order_id", must_match=("customer", "amount"), no_effect=Declined)
   def refund(order_id: str, customer: str, amount: float, note: str = ""): ...
   ```
   - The action is called like the function. When the rules and budgets use another name, say it: `action="pay"`.
   - `amount` and `currency` say what the rules and budgets look at. When one for this tool needs them and they are missing, `guard()` raises `ValueError`; a request without them waits for a person. `currency="EUR"` is the currency itself, because the tool has no parameter of that name. A tool that collects keywords (`**kwargs`) names one in the same way, `currency="currency"`; there only capitals are the currency itself.
   - `key` names the argument that says what the action is about (an invoice, an order). A repeated call with another date or note then does not act twice. Without it every argument counts.
   - `must_match` names what has to stay the same: for payments the recipient, the amount and the currency. A call with another amount raises `KeyConflict` instead of returning the result of the first one. Arguments are compared as the ledger records them: a tuple and the list of its items are the same, `1` and `"1"` are not.
   - Several payments for one invoice are told apart by their number: `key=lambda v: (v["invoice"], v["part"])`. Never use the invoice alone when it is paid in parts.
   - `no_effect` names the exceptions after which it is certain that nothing has happened, such as a declined card. The tool can also raise `NoEffect("...")`. Leave out a timeout, a broken connection, an error 5xx and everything that you are not sure about.
4. Handle `ApprovalRequired`, `InDoubt` and `KeyConflict` in the agent loop: show the message to the user and stop that branch. Do not retry; the ledger returns the same record anyway. Do not make up another key or other words to get around it. After an approval, call the tool again with exactly the arguments of the first call: an approved action starts only with the recorded data, and `700.0` in place of `700` raises `KeyConflict`.
5. Find out what the service does with a key that comes again:
   - it recognises the key: hand over `ledger.running.key` inside the tool (`action.key` in an executor) and set `idempotent=True`, or the number of seconds for which it remembers a key;
   - it does not: leave `idempotent` out.
   In both cases give the call a timeout shorter than the lease (300 seconds).
   After a crash and after every exception that `no_effect` does not name, the outcome is unknown. Then the same call runs again with `idempotent`, and raises `InDoubt` without it. Another call of the tool with the same amount waits for a person. The person sees with `brillq-ledger --db ledger.db recover` what is in doubt and what a crash has left running, looks into the service and records the truth: `brillq-ledger --db ledger.db resolve ID --outcome succeeded --by NAME`, or `--outcome failed`.
   After an exception that `no_effect` names, the same call raises `InvalidState` with the reason; set `retry_failed=True` when such a failure can pass and the call may run again.
6. Run `ledger.drain(handlers)` in a worker, or let the agent call the tool again after approval. `drain` takes `no_effect` as well.
7. One machine: `Ledger("ledger.db", policy)`, a file on a local disk. Several machines: `Ledger("postgresql://user@host/database", policy)` with the extra `brillq-ledger[postgres]`.

## Checking the work

- A test where the same tool call is made twice must show one execution.
- A test where the call comes again with another amount must raise `KeyConflict`, and a test with two equal instalments must show two executions.
- A test where the call comes again with another note after a success must show one execution, when the tool has a `key` or the policy has `hold_repeats_within`.
- A test in which the tool raises `TimeoutError` must leave the action `unknown`. Without `idempotent` the same call must raise `InDoubt` and not reach the service again.
- A test above the budget must show `rejected` or `pending`, never `succeeded`.
- `brillq-ledger --db ledger.db verify` must report an intact chain. Its exit code is 0 then and 3 when the history was changed; a command that could not do its work ends with 2 and one line that says why.

## Show the result to a person

Save it as a page with a picture on top, one file that works offline, and give the person its path:

```bash
brillq-ledger --db ledger.db report ledger.html
```

A name ending in `.svg` saves the picture alone.
