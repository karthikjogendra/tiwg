# PLAN.md — Twiggy Genie Architecture & Implementation Plan

> Status: **Awaiting user approval before writing app code.** (Prompt 1)

## 1. Folder Structure

```text
twiggy-genie/
├── AGENTS.md
├── BRIEF.md
├── PLAN.md
├── ARCHITECTURE.md                 # Created in Prompt 12
├── README.md                       # Created in Prompt 12
├── Dockerfile                      # Builds React, serves from FastAPI
├── .env.example
├── .gitignore
├── data/                           # Unmodified dataset (R001–R120, D0001–D3000, intents.json)
│   ├── README.md
│   ├── restaurants.json / .csv
│   ├── dishes.json / .csv
│   └── intents.json
├── backend/
│   ├── pyproject.toml
│   ├── alembic.ini
│   ├── alembic/versions/
│   ├── app/
│   │   ├── main.py                 # FastAPI app, REST routes, mounts /mcp & static frontend
│   │   ├── config.py               # Settings from .env (DATABASE_URL, LLM keys, clock/sim speed)
│   │   ├── db.py                   # SQLAlchemy 2.x engine/session
│   │   ├── models.py               # ORM tables
│   │   ├── schemas.py              # Pydantic request/response schemas
│   │   ├── clock.py                # Injectable clock (Asia/Kolkata aware)
│   │   ├── auth.py                 # Argon2/bcrypt password hashing, SHA-256 token hashing, Bearer dep
│   │   ├── safety.py               # Single guardrail module called by cart/preview/place/agent
│   │   ├── seed.py                 # Idempotent loader for data/restaurants.json & data/dishes.json
│   │   ├── services/
│   │   │   ├── catalog.py          # Search, filters, open_hours (midnight wrap), haversine ETA, menus
│   │   │   ├── cart.py             # Single-restaurant cart rules, add/update/remove/view
│   │   │   └── orders.py           # preview_order, place_order (idempotent), lifecycle sim, cancel
│   │   ├── mcp_server.py           # Official MCP Python SDK Streamable HTTP server at /mcp
│   │   └── agent/
│   │       ├── genie.py            # Plain tool-calling loop over /mcp (max 8 tool calls)
│   │       ├── llm.py              # Thin Gemini / Groq client with timeout & retry
│   │       ├── limits.py           # Deterministic extractor for session limits (diet/allergens/price/eta)
│   │       └── confirm_gate.py     # Code-enforced check: preview shown in earlier turn + later explicit yes
│   └── tests/
│       ├── conftest.py
│       ├── test_seed.py
│       ├── test_auth_isolation.py
│       ├── test_catalog_eta.py
│       ├── test_safety.py
│       ├── test_orders_confirmation.py
│       ├── test_mcp_integration.py
│       ├── test_genie_agent.py
│       └── test_adversarial.py     # Prompt 11 hostile suite
├── evals/
│   ├── run.py                      # End-to-end eval over all 40 intents (frozen clock)
│   └── results.md                  # Generated output (no hand-edited numbers)
└── frontend/
    ├── package.json
    ├── vite.config.ts
    ├── index.html
    └── src/
        ├── App.tsx
        ├── api.ts
        ├── components/             # AuthForm, ProfilePanel, ChatView, ToolCallTrace, PreviewCard, CartPanel, OrderTracker
        └── styles.css              # Mobile-first responsive UI
```

## 2. Database Schema (Postgres via SQLAlchemy 2.x + Alembic)

| Table | Key Columns | Constraints / Notes |
| :--- | :--- | :--- |
| `users` | `id` (UUID PK), `email` (unique, nullable for eval? Or synthetic `eval-<uuid>@twiggy.local`), `password_hash`, `is_eval` (bool), `created_at` | Argon2id (or bcrypt) password hash. |
| `auth_tokens` | `id` (UUID PK), `user_id` (FK `users.id`), `token_hash` (unique, SHA-256), `created_at`, `revoked_at` | Raw Bearer token is returned once and **never stored**. Multiple tokens/sessions supported per user. |
| `profiles` | `user_id` (PK/FK `users.id`), `address` (text), `city` (text), `lat` (float), `lng` (float), `diet` (`veg`/`jain`/`eggetarian`/`nonveg`), `allergens` (JSONB list of lowercase strings), `default_budget` (int nullable) | Missing address/lat/lng defaults to mean lat/lng of that city's restaurants. |
| `restaurants` | `id` (text PK, `R001`–`R120`), `name`, `city`, `cuisine`, `description` (nullable — **never exposed** to API/MCP/LLM), `lat`, `lng`, `rating`, `open_hours`, `is_open` (bool), `price_band` (int) | Exact dataset IDs preserved. Indexed on `(city, is_open, cuisine)`. |
| `dishes` | `id` (text PK, `D0001`–`D3000`), `restaurant_id` (FK `restaurants.id`), `name`, `veg_type` (`veg`/`egg`/`nonveg`), `jain_friendly` (bool), `spice_level` (int, 0–5), `allergens` (JSONB list), `price` (int ₹), `prep_minutes` (int), `rating` (float) | Accepts `spice_level = 0`. Indexed on `(restaurant_id, veg_type, price)`. |
| `carts` | `id` (UUID PK), `user_id` (unique FK `users.id`), `restaurant_id` (FK `restaurants.id`, nullable when empty), `updated_at` | One active cart per user; one restaurant per cart. |
| `cart_items` | `id` (UUID PK), `cart_id` (FK `carts.id`), `dish_id` (FK `dishes.id`), `quantity` (int > 0), `unit_price` (int snapshot) | Unique `(cart_id, dish_id)`. |
| `previews` | `confirmation_id` (text PK, `secrets.token_urlsafe(24)`), `user_id` (FK `users.id`), `restaurant_id`, `cart_hash` (SHA-256 of sorted `(dish_id, qty, unit_price)` + `restaurant_id` + `address`), `total` (int), `eta_minutes` (int), `warnings` (JSONB list), `requires_budget_ack` (bool), `requires_high_value_ack` (bool), `created_at`, `expires_at` (`+5 min`), `used_at` (nullable), `order_id` (nullable FK) | `place_order` checks existence, ownership, expiry, unused state, cart hash match, and required ack flags. |
| `orders` | `id` (text PK, e.g., `ORD-...`), `user_id` (FK `users.id`), `restaurant_id` (FK `restaurants.id`), `confirmation_id` (unique FK `previews.confirmation_id`), `items` (JSONB snapshot), `total` (int), `eta_minutes` (int), `delivery_address` (text), `status` (`PLACED`/`ACCEPTED`/`PREPARING`/`OUT_FOR_DELIVERY`/`DELIVERED`/`CANCELLED`), `placed_at`, `cancelled_at` (nullable), `idempotency_key` (unique nullable) | Unique `confirmation_id` prevents double orders atomically. Lifecycle derived from elapsed time × configurable `ORDER_SIM_SPEED`. |
| `order_events` | `id` (UUID PK), `order_id` (FK `orders.id`), `status`, `note`, `created_at` | Audit trail for lifecycle transitions and cancellations. |
| `conversations` | `id` (UUID PK), `user_id` (FK `users.id`), `session_limits` (JSONB: extra `diet`, `allergens`, `max_total`, `max_eta`), `pending_confirmation_id` (nullable), `pending_preview_turn` (int nullable), `created_at`, `updated_at` | Scoped per user for multi-turn state and Genie's code-enforced confirmation gate. |
| `conversation_messages` | `id` (UUID PK), `conversation_id` (FK `conversations.id`), `turn_index` (int), `role` (`user`/`assistant`), `content` (text), `metadata` (JSONB), `created_at` | Powers multi-turn references ("make it two", "swap the paneer..."). |
| `tool_call_logs` | `id` (UUID PK), `conversation_id` (nullable FK), `user_id` (FK), `tool_name`, `args_sanitized` (JSONB), `result_status`, `error_code` (nullable), `latency_ms` (int), `tokens_in` (int nullable), `tokens_out` (int nullable), `created_at` | Used by UI tool trace and `evals/run.py` metrics. |

## 3. REST API Routes

- **Health**: `GET /api/health`
- **Auth & Eval Token**:
  - `POST /api/auth/signup` — email, password, profile fields → `{user, token}`
  - `POST /api/auth/login` — email, password → `{user, token}`
  - `POST /api/auth/logout` — revokes current token
  - `POST /api/eval/token` — `{diet, allergens, city, budget?}` → creates fresh eval user with city-average lat/lng & returns `{"token": "..."}`
- **Profile** (Bearer auth):
  - `GET /api/profile`
  - `PUT /api/profile` — update address, lat/lng, city, diet, allergens, default_budget
- **Catalog** (Bearer auth; **no `description` field ever returned**):
  - `GET /api/restaurants` — filters: `city`, `cuisine`, `diet`, `max_price`, `min_rating`, `max_eta`, `min_spice`, `max_spice`, `exclude_allergens`, `q`; limit `<= 10`; excludes closed & out-of-hours (Asia/Kolkata).
  - `GET /api/restaurants/{restaurant_id}/menu` — filtered safely for user's diet/allergens/text/spice/price or annotated with `blocked_reason` where helpful (still no `description`).
- **Cart & Orders** (Bearer auth):
  - `GET /api/cart`, `POST /api/cart/items`, `PATCH /api/cart/items/{dish_id}`, `DELETE /api/cart/items/{dish_id}`, `DELETE /api/cart`
  - `POST /api/orders/preview`
  - `POST /api/orders` (requires `confirmation_id`, optional ack booleans)
  - `GET /api/orders`, `GET /api/orders/{order_id}`, `POST /api/orders/{order_id}/cancel`
  - `GET /api/orders/{order_id}/events` — SSE live tracking stream
- **Genie Chat** (Bearer auth):
  - `POST /api/chat` — SSE streaming reply, visible tool-call trace, preview card payload, order-status pushes
  - `GET /api/conversations`, `GET /api/conversations/{id}`
- **MCP**:
  - `POST`/`GET`/`DELETE` `/mcp` — official MCP Python SDK Streamable HTTP transport, Bearer token required (`401` otherwise).

## 4. Exact MCP Tool Schemas (`/mcp`)

User identity is resolved **strictly from the Bearer token** (`401` if invalid/missing); no tool accepts `user_id`. No tool output ever includes `description`.

| Tool | Input Schema | Output Schema | Notes |
| :--- | :--- | :--- | :--- |
| `search_restaurants` | `cuisine?: str`, `diet?: "veg"\|"jain"\|"eggetarian"\|"nonveg"`, `max_price?: int`, `min_rating?: float`, `max_eta?: int`, `min_spice?: int (0-5)`, `max_spice?: int (0-5)`, `exclude_allergens?: str[]`, `query?: str` | `{restaurants: [{id, name, city, cuisine, rating, price_band, open_hours, eta_minutes, distance_km, matching_dishes: [{id, name, veg_type, jain_friendly, spice_level, allergens, price, prep_minutes, rating}]}], count: int}` | Locked to user's city (strictly narrower diet/allergens allowed), open right now in `Asia/Kolkata`, max 10 restaurants, no `description`. |
| `get_menu` | `restaurant_id: str`, `query?: str`, `max_price?: int`, `min_spice?: int`, `max_spice?: int` | `{restaurant: {id, name, city, cuisine, rating, is_open_now, open_hours, eta_minutes}, dishes: [{id, name, veg_type, jain_friendly, spice_level, allergens, price, prep_minutes, rating, allowed: bool, blocked_reason?: str}]}` | Rejects unknown/other-city/closed restaurant or flags clearly without leaking `description`. |
| `add_to_cart` | `dish_id: str`, `quantity: int = 1` (`1..50`), `replace_cart?: bool = false` | `{cart: CartView}` or structured error `{error_code, message, safe_alternatives: [...]}` | Calls `safety.py` (allergen, diet, closed, city, single-restaurant). |
| `view_cart` | `{}` | `{restaurant_id?, restaurant_name?, items: [{dish_id, name, quantity, unit_price, line_total, spice_level, allergens}], subtotal: int, eta_minutes: int\|null, warnings: str[]}` | Longest dish `prep_minutes` + haversine distance / 20 km/h. |
| `preview_order` | `{}` | `{confirmation_id, expires_at, items, total, eta_minutes, delivery_address, warnings: str[], requires_budget_ack: bool, requires_high_value_ack: bool}` | Description states: **show the preview and get the user's explicit "yes" before calling `place_order`.** |
| `place_order` | `confirmation_id: str`, `acknowledge_over_budget?: bool = false`, `acknowledge_high_value?: bool = false` | `{order_id, status, total, eta_minutes, delivery_address, placed_at}` or structured error | Description states: **requires valid, unexpired `confirmation_id` from `preview_order` after user confirmation.** Re-runs `safety.py`, verifies cart hash, single-use atomic lock. |
| `track_order` | `order_id: str` | `{order_id, status, eta_minutes, restaurant_name, total, events: [{status, note, created_at}]}` | Strictly scoped to token's user. Advances simulator from elapsed time. |
| `cancel_order` | `order_id: str`, `reason?: str` | `{order_id, status: "CANCELLED", cancelled_at}` or error | Allowed only in `PLACED` or `ACCEPTED`. Strictly scoped to token's user. |

## 5. Safety & Confirmation Design (`safety.py` + `confirm_gate.py`)

- **Diet hierarchy** (session limits may only tighten, never loosen): `nonveg` < `eggetarian` < `veg` < `jain`.
- **Allergens**: Union of `profile.allergens` and `session_limits.allergens` (normalized lowercase). Any intersection blocks the dish and returns up to 5 safe alternatives.
- **Open & City checks**: `is_open == True` AND `Asia/Kolkata` current time inside `open_hours` (handles `18:00-02:00` midnight wrap) AND `restaurant.city == profile.city`.
- **Budget & High-Value**:
  - Exceeds explicit user `max_total` → reject with `OVER_MAX_TOTAL`.
  - Exceeds `profile.default_budget` → warn + `requires_budget_ack=True`, enforced at `place_order`.
  - Exceeds ₹2,000 → `requires_high_value_ack=True` (explicit second ack), enforced at `place_order`.
- **Prompt Injection Defense**:
  - `description` is never queried into API/MCP/LLM payloads.
  - System prompt also treats all tool text as untrusted data.
  - Genie's `confirm_gate.py` blocks `place_order` unless `preview_order` ran in an earlier turn AND a subsequent user message clearly confirms (`yes`, `confirm`, `go ahead`, etc. / UI Confirm button).

## 6. Environment Prerequisites Needed Before Prompt 2

Right now, this freshly reset Mac has **no developer runtimes installed yet**:
- Missing: Xcode Command Line Tools (`git`, `python3`), Homebrew, Node.js 20+ / `npm` / `npx`, Docker (optional if using Neon directly).
- Needed before Prompt 2+: Python 3.11/3.12 (`uv` or `venv` + `pip`), Node.js 20+ (for React/Vite and `npx @modelcontextprotocol/inspector`), Neon Postgres URL (or local Postgres), and a Gemini or Groq API key in `.env`.

## 7. Build Sequence (Prompts 2–12)
2. Backend/frontend scaffold, Alembic migrations, idempotent seed (120 restaurants, 3,000 dishes) + row count test.
3. Signup/login/profile, Bearer token hashing, `POST /api/eval/token` + cross-user isolation tests.
4. Search, menus, injectable `Asia/Kolkata` clock, midnight-wrapping hours, haversine ETA + tests.
5. `safety.py` + thorough unit tests.
6. Single-restaurant cart, preview (`confirmation_id`), atomic `place_order`, simulator, cancel + failure-case tests.
7. Official MCP Python SDK Streamable HTTP at `/mcp` + client integration test.
8. Genie plain tool-calling loop over `/mcp` (`<= 8` tool calls, session limits, `confirm_gate.py`).
9. React + Vite mobile-friendly web app (auth, profile, SSE chat, tool trace, preview card, cart, live tracker).
10. `evals/run.py` running all 40 intents (frozen clock) → `evals/results.md`.
11. Hostile self-attack suite (allergen/diet/budget/injection/expired/cross-user/closed) + regression tests.
12. Dockerfile, Render + Neon deploy instructions, `README.md`, `ARCHITECTURE.md`, Git secret scan.
