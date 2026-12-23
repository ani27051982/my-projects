<!-- Author: Animesh Kumar Dubey -->

# Business problem and scope

## The problem

A payments company sending money from India abroad has several partners for each corridor: SWIFT gpi banks, SEPA Instant, local real-time rails and wallets. Each has its own fees, FX spread, settlement time and failure pattern. Most teams route with a fixed rule such as "cheapest quote wins" or a hand-kept priority list.

A fixed rule misses three things:

- **Success varies by context.** A partner that settles most payouts can fail often at month end, late at night, for large amounts or for one corridor.
- **Failures are expensive.** A failed payout costs a retry fee, a support ticket, a late payment for the recipient and sometimes a lost merchant.
- **Partners change.** A partner degrades without notice, and the rule keeps sending it traffic until someone notices.

## What Corridor Router does

It learns, from logged outcomes, which allowed route gives the best expected result for each payout, where the result combines success, total cost and settlement time. It explores a little, only among routes that are already close to the best, so it keeps learning without risking payouts on poor routes. Every decision stores the probability with which each route would have been chosen, so a new policy can be evaluated offline on the old policy's data before it touches traffic.

## Users

| User | Needs |
|---|---|
| Merchant or PSP | A payout API that never pays twice, explains rejections and settles fast |
| Payments operations | One switch to fall back to the rule, partner health at a glance, clear failure reasons |
| Risk and compliance | Sanctions, corridor limits and purpose codes checked before any routing |
| ML engineer | A logged dataset with propensities and a promotion gate that blocks weaker policies |

## Success measures

| Measure | How it is measured here |
|---|---|
| Expected reward per payout | Doubly robust estimate on held-out logs and the simulator's true value |
| First-attempt success rate | Share of payouts settled on attempt 1 |
| Cost per payout | Fee and spread in basis points of the amount |
| Safety | No payout sent twice; compliance always runs before routing; the kill switch works |

## Out of scope

Real banks and real customer data. Simulated banks stand in for the partners behind the same connector that a real bank would use (mutual TLS, signed ISO 20022 messages, status requests), and their hidden success curves let the tests measure how close a policy gets to the best possible routing.

[Back to the project](../README.md)
