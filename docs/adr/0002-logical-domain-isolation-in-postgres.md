# ADR-0002: Logical Domain Isolation in Single Postgres Over 4 Physical DBs

**Date**: 2026-12-25
**Status**: accepted
**Deciders**: Deekshith, Engineering Assistant

## Context
The user asked whether to use separate databases for payments, OTP, logins, and orders.

## Decision
Use **one PostgreSQL (Neon) database** with logically isolated domain tables (`auth_tokens`/`otp_challenges`, `restaurants`/`dishes`, `carts`/`previews`/`orders`/`order_events`, `payments`/`ledger_entries`/`payment_webhook_events`). Document exact extraction triggers in `docs/RESEARCH_SWIGGY_STACK.md`.

## Alternatives Considered
### 4 Separate Databases (Postgres Orders + Postgres Payments + Redis OTP + Mongo Catalog)
- **Pros**: Blast-radius isolation, native TTL on Redis, schema-free menus in Mongo.
- **Cons**: Loses atomic cross-table transactions between `orders` and `ledger_entries`; requires 4 managed cloud instances, 4 backup pipelines, and 2PC/Saga logic.
- **Why not**: Our catalog (120 restaurants, 3,000 dishes) is relational and structured; Postgres handles OTP TTL, JSONB allergens, and financial ledgers cleanly.

## Consequences
### Positive
- Strong ACID guarantees across order placement, double-entry ledger, and idempotency keys.
- Zero extra infra costs; SQLite test parity preserved.
### Negative
- Single-instance rate limiter and OTP store are in-process / DB-backed until Upstash Redis is added for multi-replica scaling.
