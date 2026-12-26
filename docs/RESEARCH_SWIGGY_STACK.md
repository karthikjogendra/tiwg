# Swiggy-Grade Architecture Research Report — Twiggy Genie

*Date: 2026-12-25 | Sources: Web research, `prompts.chat` (`payments-integration-taste`, `data-privacy-engineering-taste`), ECC skills (`postgres-patterns`, `redis-patterns`, `database-migrations`, `fastapi-patterns`, `security-review`).*

## Executive Summary

Swiggy runs 400+ microservices across polyglot stacks (Go, Java, Python, Scala) and isolated datastores (PostgreSQL/MySQL, MongoDB/Cassandra, Redis/Aerospike, Kafka) to serve millions of concurrent orders daily. **Twiggy Genie** is a single-developer, Render+Neon-deployable food-ordering platform with an MCP server and AI chat agent.

**Senior engineering decision:** Adopt Swiggy's **domain separation, security invariants, OTP verification, India GST bill breakdown, idempotency, and double-entry payment ledger** — while keeping a **single modular-monolith FastAPI service backed by PostgreSQL** (with clean database-per-domain schema boundaries and zero mandatory extra infra containers). Splitting into 6 separate servers/databases today would add network failures, distributed Saga complexity, and hosting cost without improving correctness or passing any extra requirement.

## 1. Real-World Swiggy Production Stack vs Twiggy Genie

| Concern | Swiggy (Scale: millions/day, hundreds of engineers) | Twiggy Genie (Chosen Real-World Design) |
| :--- | :--- | :--- |
| **Backend Languages** | Java (Spring Boot), Go (low-latency fulfillment), Python (ML/AI), Scala | **Python 3.12 + FastAPI** (unified API, `/mcp`, Genie agent, ML/eval ready) |
| **Frontend / Apps** | React Native, Kotlin (Android), Swift (iOS) | **React 18 + TypeScript + Vite 7** (mobile-first responsive SPA) |
| **Auth & OTP** | Dedicated Auth service; Redis TTL OTP; JWT sessions; async SMS/WhatsApp queues | **`otp_challenges` table** (CSPRNG 6-digit, SHA-256 hash, 5-min TTL, max 5 tries, single-use) + **`HttpOnly; SameSite=Lax` cookie** (web) & **Bearer SHA-256 tokens** (`/mcp`) |
| **Catalog & Menus** | MongoDB/Cassandra + search index + Redis cache | **Postgres** (`restaurants`, `dishes` with strict column projection omitting untrusted `description`) |
| **Cart** | Client local-first + Pricing/Cart microservice + Redis cache | **Postgres** (`carts`, `cart_items`, server-authoritative pricing & `safety.py` guardrails) |
| **Orders & Lifecycle** | Postgres/MySQL + Kafka event bus + Saga orchestration | **Postgres** (`previews`, `orders`, `order_events`, atomic single-use `confirmation_id`, time-based simulator) |
| **Payments & Ledger** | Razorpay/Stripe/UPI + Route split payouts + ACID ledger | **`payments` + append-only double-entry `ledger_entries` + `payment_webhook_events`** (integer **paise**, idempotency keys, HMAC-SHA256 webhook verification, `SUM(amount_paise) == 0` invariant) |
| **Live Tracking** | Redis Geo (`GEOADD`/`GEORADIUS`) + WebSockets | **SSE live stream** (`/api/orders/{id}/events`) + documented Redis upgrade path |
| **Infrastructure** | AWS + Kubernetes + Envoy/Nginx | **Docker on Render + Neon Postgres** (single deployable service; free-tier friendly) |

## 2. India Checkout Pricing & GST Rules Applied

Based on Indian e-commerce food-aggregator rules (Section 9(5) CGST Act):
- **Item Total:** Sum of authoritative DB dish prices × quantities (never trust client amounts).
- **Packaging Charge:** Flat ₹15 per order (configurable).
- **Delivery Fee:** Distance-based (`₹20` base + `₹6/km` rounded to integer rupee, free `> ₹599`).
- **Platform Fee:** ₹10 per order.
- **GST:** `5%` on food + packaging (Section 9(5) ECO collection), `18%` on platform fee.
- **Integer Minor Units:** All monetary calculations in the **payments ledger** use **integer `paise`** (`₹1 = 100 paise`) with ISO currency `INR` — zero floats.

## 3. Payment & OTP Security Standards Applied (from `prompts.chat` `payments-integration-taste` & `data-privacy-engineering-taste`)

1. **Zero raw cards/secrets:** Work only with provider IDs (`mock_razorpay`, `order_...`, `pay_...`), never card numbers or CVVs.
2. **Idempotency everywhere:** Every `create_payment_intent` requires an `idempotency_key` unique per checkout attempt; retries return the existing payment without double charging.
3. **Signed webhooks as source of truth:** Verify `X-Razorpay-Signature` (HMAC-SHA256 over raw body, constant-time compare) and deduplicate via `payment_webhook_events.event_id`.
4. **Double-entry bookkeeping:** Every captured payment and refund posts balanced signed `ledger_entries` (`customer`, `escrow`, `restaurant:<id>`, `delivery_partner`, `platform_fee`, `gst_payable`) summing to `0`.
5. **OTP hardening:** 6-digit CSPRNG code, stored **only** as SHA-256 hash, 5-minute TTL, max 5 failed attempts before lockout, single-use (`consumed_at`), rate-limited endpoint. `DEV_EXPOSE_OTP` defaults to `false` (must stay `false` in production!).

## 4. When to Split Into Separate Physical Databases (Upgrade Triggers)
Keep the 4 logical domains (`auth`, `catalog`, `orders`, `payments`) decoupled in code and ready to extract when:
- **Payments/Ledger:** Regulatory/PCI audit isolation or >1,000 TPS sustained → move `payments` schema to its own dedicated Postgres database instance.
- **OTP / Sessions / Rate limits:** Multi-instance horizontal scaling (>1 Render replica) → swap in-memory rate-limiter & OTP TTL store for **Upstash Redis**.
- **Catalog Search:** >100k restaurants or typo-tolerant geospatial search → add **Meilisearch/OpenSearch** + **PostGIS**.
- **Realtime Dispatch:** Real rider GPS pings → add **Redis Geo** + **Kafka/NATS** event bus.

## 5. Sources
- Swiggy engineering stack & microservices patterns: [Medium](https://medium.com), [dev.to](https://dev.to), [havotix.com](https://havotix.com), [abbacustechnologies.com](https://abbacustechnologies.com)
- Food delivery system design (Postgres + Redis + ledger + OTP): [sevydevy.com](https://sevydevy.com), [antoant.com](https://antoant.com)
- India food delivery GST (Section 9(5)) & Razorpay UPI/idempotency: [complylocal.com](https://complylocal.com), [razorpay.com](https://razorpay.com), [indiatimes.com](https://indiatimes.com)
- `prompts.chat`: [`payments-integration-taste`](https://prompts.chat/prompts/cmx79cfws0001if08cscw2ltu_payments-integration-taste), [`data-privacy-engineering-taste`](https://prompts.chat/prompts/cmxa44gxg0015il086txxox75_data-privacy-engineering-taste)
