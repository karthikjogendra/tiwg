# ADR-0003: Double-Entry Paise Ledger, Idempotent Webhooks, and Hashed OTP Auth

**Date**: 2026-12-25
**Status**: accepted
**Deciders**: Deekshith, Engineering Assistant

## Context
Production food delivery platforms must never double-charge customers, lose money on retries, trust client totals, or leak OTP codes/tokens.

## Decision
1. Store all payment/ledger money as **integer paise** (`INR`, zero floats) in append-only `ledger_entries` where every `tx_id` sums strictly to `0`.
2. Require `idempotency_key` on payment creation; verify HMAC-SHA256 signatures on raw webhook bodies and deduplicate via `payment_webhook_events.event_id`.
3. Add a real `otp_challenges` flow (CSPRNG 6-digit code, SHA-256 hash only, 5-min TTL, max 5 failed attempts, single-use). Never expose OTP codes in API responses unless `DEV_EXPOSE_OTP=true`.
4. Compute Swiggy-style India checkout bills (item total + packaging + distance delivery fee + platform fee + 5% food GST + 18% platform GST) strictly server-side in `services/pricing.py`.

## Alternatives Considered
### Single `orders.paid: bool` Flag + Float Totals
- **Pros**: Fewer tables.
- **Cons**: Float rounding bugs, no refund/split audit trail, impossible to reconcile against Razorpay/UPI payouts.
- **Why not**: Fails fintech correctness standards (`payments-integration-taste`).

## Consequences
### Positive
- Double-charging prevented by unique `idempotency_key` and webhook `event_id`.
- Every rupee reconciled to the paisa across customer, escrow, restaurant, delivery, platform fee, and GST accounts.
### Negative
- Slightly more schema and test code; `mock_razorpay` simulates live gateway capture until real Razorpay keys are supplied.
