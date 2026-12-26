# ADR-0001: Modular Monolith (FastAPI) Over Microservices

**Date**: 2026-12-25
**Status**: accepted
**Deciders**: Deekshith, Engineering Assistant

## Context
Swiggy operates 400+ microservices across Java, Go, Python, and Scala with Kafka and Kubernetes. Twiggy Genie must be built, evaluated, and deployed cleanly as a single public service (Render + Neon) exposing REST, `/mcp`, and the React SPA.

## Decision
Keep a single **Python 3.12 + FastAPI modular monolith** organized into strict domain modules (`auth`/`otp`, `catalog`, `cart`, `orders`, `pricing`, `payments`/`ledger`, `safety`, `agent`, `mcp_server`).

## Alternatives Considered
### Polyglot Microservices (Go Orders + Java Payments + Python AI + Kafka)
- **Pros**: Mirrors Swiggy at hyperscale; independent scaling per team.
- **Cons**: Requires distributed Sagas, service discovery, 4+ deployments, Kafka, and breaks the brief's single-Dockerfile deploy flow.
- **Why not**: Over-engineering for a solo build with no hyperscale traffic yet.

## Consequences
### Positive
- Atomic ACID transactions across order creation, preview claim, and payment ledger entries.
- Simple testing, zero network hops, one Dockerfile deploy.
### Negative
- Services scale together until extracted along the existing module boundaries.
### Risks
- Module coupling if services import each other's ORM queries directly — mitigated by explicit service interfaces and `safety.py`.
