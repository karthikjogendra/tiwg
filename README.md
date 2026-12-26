# Twiggy Genie

Safe, MCP-enabled food ordering backend, Streamable HTTP MCP server (`/mcp`), and Genie web chat agent across 6 Indian cities (120 restaurants, 3,000 dishes).

## Stack
- **Backend:** Python 3.12, FastAPI, SQLAlchemy 2.x, Alembic, Postgres (Neon in production; SQLite fallback for local dev/tests)
- **MCP:** Official MCP Python SDK (`mcp>=1.10`, v2 `MCPServer`, Streamable HTTP at `/mcp`)
- **Agent:** Plain tool-calling loop over Gemini or Groq (no heavy framework)
- **Frontend:** React + Vite + TypeScript (mobile-friendly, SSE streaming, collapsible tool-call trace, live cart & order tracker)

## Local Setup

```bash
cp .env.example .env
# Edit .env with your DATABASE_URL (Neon) and GEMINI_API_KEY or GROQ_API_KEY

cd backend
uv sync --python 3.12
uv run alembic upgrade head
uv run python -m app.seed
uv run uvicorn app.main:app --reload --port 8000
```

Frontend dev server (requires Node.js 20+):
```bash
cd frontend
npm install
npm run dev
```

## Get a Test Token (`POST /api/eval/token`)

```bash
curl -sS -X POST http://localhost:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

Returns `{"token": "..."}`. This creates a fresh isolated user (defaulting lat/lng to the city's restaurant average) and works as the Bearer token for both REST API calls and `/mcp`.

## Connect an MCP Client

Endpoint: `http://localhost:8000/mcp/` (Streamable HTTP, `Authorization: Bearer <TOKEN>`).

- **MCP Inspector:** `npx @modelcontextprotocol/inspector` → Transport: **Streamable HTTP** → URL: `http://localhost:8000/mcp/` → Header: `Authorization: Bearer <TOKEN>`.
- **Antigravity CLI:** `agy mcp add --type http --header "Authorization: Bearer <TOKEN>" twiggy http://localhost:8000/mcp/`
- **Tools exposed (exact):** `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`.

## Run Tests & Evals

```bash
cd backend
uv run pytest -v

# Deterministic contract eval across all 40 intents (no LLM key needed)
cd ..
backend/.venv/bin/python evals/run.py --mode contract

# Live end-to-end eval (requires GEMINI_API_KEY or GROQ_API_KEY in .env)
backend/.venv/bin/python evals/run.py --mode live
```

See [evals/results.md](evals/results.md) for the generated results. Note: the recorded contract run validates all 40 intents against real API, catalog, safety, and confirmation rules without fabricating live LLM numbers; run `--mode live` after adding your API key to record live LLM success, latency, and cost.

## Deploy on Render + Neon

1. Create a free **Neon** Postgres database and copy its connection string (`DATABASE_URL`).
2. Push this repo to a **public GitHub repo** (created after the brief unlocks).
3. In **Render**, create a new **Web Service** using the included `Dockerfile`.
4. Set environment variables: `DATABASE_URL`, `LLM_PROVIDER` (`gemini` or `groq`), `GEMINI_API_KEY` (or `GROQ_API_KEY`), `ORDER_SIM_SPEED=10.0`.
5. Deploy. Render builds the React SPA and serves API, `/mcp`, and UI from a single FastAPI service.

## Known Limits
- **Confirmation ID vs human intent:** `place_order` requires a valid, unexpired, single-use `confirmation_id` from `preview_order`, but an external MCP client can call `preview_order` and `place_order` back to back. Inside Genie's web chat, `confirm_gate.py` enforces in code that a preview ran in an earlier turn and a subsequent user message explicitly confirmed.
- **No frontend build verified in this environment yet** (Node.js wasn't installed on this reset Mac; Docker builds it cleanly).
- **Live LLM eval scores** require setting `GEMINI_API_KEY` or `GROQ_API_KEY` in `.env` and running `evals/run.py --mode live`.
- **Bonus features** (voice, Hinglish, group orders, weather/time suggestions) are intentionally deferred until live deployment is complete.
