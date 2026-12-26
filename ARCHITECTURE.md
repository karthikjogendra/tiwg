# Twiggy Genie — Architecture

## System Overview

```mermaid
flowchart LR
    U["User / External MCP Client"] -->|Bearer Token| MCP["/mcp (MCPServer Streamable HTTP)"]
    W["React + Vite Web App"] -->|REST + SSE| API["FastAPI App"]
    W -->|POST /api/chat SSE| G["Genie Agent Loop (<= 8 tool calls)"]
    G -->|confirm_gate + session_limits| MCP
    MCP --> S["safety.py (Single Guardrail Layer)"]
    API --> S
    S --> SVC["Catalog / Cart / Orders Services"]
    SVC --> DB[("Postgres (Neon) / SQLite dev")]
```

## Data Model
- **Auth & Users:** `users` (Argon2id password hashes), `auth_tokens` (SHA-256 token hashes only, revocable), `profiles` (address, city, lat/lng, diet, JSONB `allergens`, `default_budget`).
- **Catalog:** `restaurants` (`R001`–`R120`, `description` column never projected into API/MCP/LLM responses), `dishes` (`D0001`–`D3000`, `spice_level` 0–5, JSONB `allergens`, `jain_friendly`).
- **Commerce:** `carts` (one per user, single restaurant), `cart_items`, `previews` (5-minute TTL, `cart_hash`, `confirmation_id`, ack flags, atomic `used_at` claim), `orders` (`confirmation_id` unique), `order_events`.
- **Agent:** `conversations` (`session_limits`, `pending_confirmation_id`, `pending_preview_turn`), `conversation_messages`, `tool_call_logs`.

## Order Flow & Confirmation Gate
1. `add_to_cart` calls `safety.py` (closed check, `Asia/Kolkata` midnight-wrapping hours, city check, allergen union, diet hierarchy, single-restaurant rule, explicit `max_total`).
2. `preview_order` re-validates every dish, computes ETA (`max(prep_minutes) + ceil(haversine_km / 20 * 60)`), computes `cart_hash` (restaurant + address + sorted items), saves a 5-minute random `confirmation_id`, and sets `requires_budget_ack` / `requires_high_value_ack` (> ₹2,000).
3. `place_order` verifies `confirmation_id` exists, belongs to this user, is unused, unexpired, matches current `cart_hash`, re-runs `safety.py`, verifies required ack flags, and atomically marks `used_at` with `UPDATE ... WHERE used_at IS NULL` so double submissions create at most one order.
4. Order status advances `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED` based on elapsed time × `ORDER_SIM_SPEED`. Cancellation is allowed only in `PLACED` or `ACCEPTED`.

## Walkthrough Key Questions
- **Why does the confirmation id live in code?**
  LLMs can hallucinate or be prompt-injected. The server enforces a cryptographic, single-use, 5-minute `confirmation_id` bound to the user and exact `cart_hash`.
- **What does the confirmation id *not* prove?**
  An external MCP client can technically call `preview_order` and `place_order` back to back. The ID proves integrity and freshness, not human presence. Inside **Genie**, `agent/confirm_gate.py` closes that gap in code by blocking `place_order` unless `preview_order` ran in an earlier turn AND the later user message matches an explicit confirmation.
- **How does the agent decide to ask vs act?**
  Deterministic `limits.py` extracts diet, allergens, `max_total`, and `max_eta` (which can only tighten). When constraints are sufficient, Genie searches, filters, adds safely, previews, and waits. When the request is ambiguous (`"something nice"`, `"make it two"` with empty cart, or non-matching restaurant like `"Spice House 7"` vs `R007 Dosa Junction 7`), Genie asks one concise clarifying question rather than guessing.
- **Prompt injection defense:**
  Restaurant `description` is excluded from SQL column projections in `services/catalog.py`, so the 8 dataset injections (`R007`, `R023`, `R041`, `R058`, `R077`, `R096`, `R111`, `R118`) and any novel runtime injection never enter API responses, MCP payloads, or LLM context.
