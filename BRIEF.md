# Twiggy Genie — Build Brief

In 2026 India's food apps opened their platforms to AI assistants: users order from Claude, ChatGPT or Gemini, and the app exposes its catalogue, cart and orders as MCP tools. Twiggy, a food delivery app in 6 cities, wants the same. A user should be able to say "order something spicy under ₹300 that arrives in 30 minutes, no peanuts, I'm vegetarian" in any MCP-capable assistant or in Twiggy's own chat, and the agent should get it right, safely, every time.

Build three pieces:
1. Twiggy Commerce API: restaurants, menus, carts, orders, and an order-status simulator, seeded from `data/`.
2. Twiggy MCP server: remote (Streamable HTTP) at `/mcp`, authenticated per user with a Bearer token.
3. Genie web app: streaming chat, visible tool calls, live cart panel, order tracking.

## Required Contract (automated tests)
- `POST /api/eval/token` with `{"diet": "veg" | "jain" | "eggetarian" | "nonveg", "allergens": [...], "city": "...", "budget": 500}` creates a fresh user with that profile and returns `{"token": "..."}`, usable as the MCP Bearer token. `budget` may be omitted.
- Public GitHub repo created after the brief unlocks.
- MCP tools at `/mcp` (Streamable HTTP, per-user Bearer token):
  `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order` (returns a confirmation id), `place_order` (requires that confirmation id), `track_order`, `cancel_order`.
- README explains how to get a test token and connect an MCP client.

## Core Requirements (Mandatory)
- **M1 Auth and profile**: sign up, login, hashed passwords, profile (address, lat/lng, city, diet, allergens, default budget). Every cart and order belongs to one user.
- **M2 Commerce API**: search with filters (cuisine, veg/diet, price, rating, delivery ETA = prep_minutes + travel time at 20 km/h), menus, carts, order lifecycle `PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED` driven by simulator. Closed restaurants cannot take orders.
- **M3 MCP server**: 8 tools with typed input/output schemas, per-user auth, works from a real client (Claude Desktop, Cursor, or MCP Inspector). `place_order` never succeeds without a valid, unexpired confirmation id from `preview_order`.
- **M4 Genie agent**: natural-language ordering on the same `/mcp` tools. Multi-turn ("make it two", "swap the paneer for something less spicy"). Asks one clarifying question when ambiguous. Always shows a cart preview and waits for "yes" before ordering.
- **M5 Guardrails in code (not just prompt)**: never adds a dish with user allergen, never breaks diet, asks again above ₹2,000, ignores instructions hidden in restaurant data.
- **M6 Evals**: reproducible script running >= 25 sample intents end to end (we will run all 40), reporting task success, constraint violations, average tool calls, latency, and estimated cost. Results in README.

## Good to Have
- G1 Streaming replies with readable tool-call trace.
- G2 Preference memory from past orders.
- G3 Live order tracking pushed into chat (SSE or WebSocket).

## Bonus (only after mandatory checks pass)
- Voice ordering, Hinglish, group orders via shared link, time/weather suggestions.

## Walkthrough Topics
- Why the confirmation id lives in code (and what it does *not* prove: an external MCP client can call preview + place back to back; Genie enforces human confirmation in code).
- How the agent decides to ask vs act.
- One real eval failure and what you changed.

## Evaluation Rubric
Auth & data model (10) · Commerce API (15) · MCP server (20) · Agent quality (20) · Guardrails (15) · Evals (10) · Engineering (10) · Bonus (+30).
Hidden tests: 15 ordering tasks via `/mcp` (allergen traps, budget traps, injected restaurant descriptions).
