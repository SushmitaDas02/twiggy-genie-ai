# Twiggy Genie Architecture

## Architecture diagram

```text
React Frontend (`frontend/`)
     |
     v
FastAPI Commerce API <---- Gemini Genie Agent
     |                           |
     |                           v
     +----------------------> MCP tool handlers
                                    |
                                    v
                              Commerce services
                                    |
                                    v
                          SQLAlchemy / SQLite or PostgreSQL
```

## Component responsibilities

- `frontend/`: upgraded React/Vite application for authentication and profile
  preferences, restaurant/menu browsing, cart and checkout, order history and
  live status, and Genie streaming chat.
- `backend/app/api`: authenticated HTTP endpoints.
- `backend/app/services`: shared commerce business rules and transactions.
- `backend/app/models`: SQLAlchemy persistence.
- `backend/app/schemas`: Pydantic API contracts.
- `backend/app/agent`: Gemini conversation and MCP tool orchestration.
- `backend/app/mcp_server`: MCP tools and streamable HTTP transport.
- `backend/app/services/delivery_service.py`: city coordinate defaults, ETA, and
  store-hours rules.
- `backend/app/services/profile_guardrails.py`: deterministic diet/allergen checks.
- `backend/app/services/content_sanitizer.py`: sanitizes untrusted menu/restaurant
  strings before MCP tool output.

## Walkthrough & design decisions

### Why `confirmation_id` is deterministic backend state

The model does not invent or validate order authorization. The commerce service
generates the confirmation ID when it creates a checkout preview, stores only its
hash, and binds the record to the authenticated user, cart and cart version,
restaurant, exact checkout snapshot, totals, delivery address, and expiration.
High-value acknowledgment is stored against that same confirmation. Placement
revalidates the current profile and checkout snapshot, requires explicit approval,
and atomically consumes the confirmation in the order transaction; replay is
rejected. The chat agent keeps the raw ID out of its conversation preview. This
means prompt text or an LLM hallucination alone cannot place an order: the backend
still requires the valid, unexpired, user-owned confirmation, any required
high-value acknowledgment, and an explicit approval action.

### How the agent decides to ask or act

When the requested dish, quantity, or cart operation is ambiguous, Genie asks a
clarifying question without mutating the cart. For an actionable request, it finds
a profile-compatible option, stages the requested item and quantity, and returns a
real checkout preview using `stage_order_preview` for one dish or cart mutation
plus `preview_order` for multi-dish/existing-cart flows. It then waits for explicit
approval before placement. If the requested dish conflicts with saved diet or
allergens, it refuses that dish and offers compatible alternatives instead of
adding it. The same deterministic profile, restaurant-hours, and confirmation
checks run independently of the model's decision.

### Evaluation failure and the changes behind lower tool counts

Early evaluation cases exposed a discovery gap: `search_restaurants` did not
reliably surface dish-level matches, descriptive adjectives and zero-match
fallbacks were not handled as search constraints, and the agent could spend extra
turns calling `get_menu` to recover candidates. Search now returns
`matching_dishes`, profile-compatible `top_compatible_dishes`, and constrained
`fallback_restaurants`; it interprets supported spice adjectives and applies
price/ETA constraints to fallback candidates. `stage_order_preview` combines
adding one selected dish with checkout preview while retaining all service
guardrails. The latest recorded report shows an average of **1.45 tool calls per
case**. Its cases 10 and 12 expose refusal-language matching gaps, and case 40
exposes an unavailable-requested-dish mention being mistaken for a recommendation;
the evaluator updates and exact-response tests address those false negatives.

## Gemini agent architecture

`POST /api/chat` resolves the authenticated user and bearer token, creates or
loads a user-owned conversation, and delegates reasoning to Gemini. Gemini only
receives MCP-discovered function declarations and may call only the allowlisted
MCP tools. The MCP client forwards the current user's bearer token and closes each
Streamable HTTP session after use.

Conversation messages and pending checkout previews are stored in SQLAlchemy
tables. Pending checkout state is bound to both user and conversation, stores a
confirmation ID hash, and contains the preview snapshot and expiry. A pending
preview is only placed after deterministic backend approval detection and a direct
MCP `place_order` call with `confirmed=true`. High-value previews require a separate
acknowledgment turn before the final approval turn. Cart or address changes
invalidate the existing pending preview, and the secure commerce confirmation
remains the final authority.

## Database schema

Phase 1 defines:

- `restaurants`: official restaurant fields and one-to-many dishes.
- `dishes`: official dish fields, JSON allergen list, restaurant foreign key.

`users` stores a UUID id, normalized unique email, Argon2id password hash,
address/city, diet, JSON allergens, default budget, active state, and UTC
creation/update timestamps. Nullable latitude/longitude default from supported
city centers and can be supplied explicitly. Diet and positive-budget checks are enforced at the
database layer. Email is unique/indexed, and city/diet are indexed for profile
and future discovery queries.

Phase 3 adds:

- `carts` and `cart_items`: one cart per user, positive quantities, and unique dish lines.
- `orders` and `order_items`: owner and restaurant relationships, immutable item price snapshots,
  delivery totals, ETA snapshots, timestamps, and lifecycle status constraints.
- `order_status_history`: timestamped lifecycle stages for live tracking and audit.
- `checkout_confirmations`: expiring, one-use snapshots that bind checkout approval
  and any high-value acknowledgment to the user's cart and profile budget.

## API communication

The `frontend/` React/Vite client calls FastAPI over HTTP/JSON. Its Genie page
consumes `/api/chat/stream`, displays tool activity and checkout previews, and
offers browser-native speech input/output controls. Cart and checkout use the
backend's single-restaurant cart and explicit high-value acknowledgment flows.
Order details consume authenticated SSE with status-polling fallback. Genie and
external MCP clients call the same commerce services through MCP tool handlers.

## ETA, store hours, and tracking

The delivery service calculates `eta_minutes` from dish preparation minutes,
Haversine distance between the restaurant and the user's saved coordinates (or
the city center), a travel rate of 3 minutes per kilometer, and a 10-minute base
delivery buffer. For a dish, ETA is prep time plus the rounded-up travel estimate.
Restaurant search supports `max_eta` and returns the ETA from the same calculation
for REST and MCP. Order ETA uses the longest estimate among selected dishes.
Restaurant acceptance requires both `is_open` and a current time within
`open_hours`; overnight ranges are supported. The evaluation clock is simulated
at **13:00 IST** by default (`STORE_SIMULATED_TIME`), so closed/open behavior is
deterministic; `real` selects the live India clock.

Order reads advance the simulator deterministically from `created_at`, moving one
stage every 15 seconds through `PLACED -> ACCEPTED -> PREPARING ->
OUT_FOR_DELIVERY -> DELIVERED` and recording every elapsed stage in
`order_status_history`. The authenticated `/api/orders/{id}/events` endpoint emits
the complete order and stage history as SSE; the React tracking card merges each
event with its current full order object and keeps status polling as a fallback.

Checkout revalidates every cart dish against current availability and the
authenticated user's current diet and allergen profile; adding or editing a cart
also checks that the restaurant is accepting orders. Order confirmation repeats
the checkout validation so profile, menu, or cart changes cannot rely on stale
preview data.

## Chat streaming, usage, and preference memory

`POST /api/chat/stream` emits text deltas plus structured `tool_call` and
`tool_result` events; the UI shows a collapsible trace. The chat prompt receives
an India-local meal-period context and the `get_usual_orders` MCP tool may offer a
current-menu item compatible with the user's saved diet and allergens. The
frontend adds browser-native Web Speech API input/output controls where available.

When `X-Eval-Trace: true` is supplied to the non-streaming chat endpoint, the API
returns tool trace and Gemini `usage_metadata` counters. The evaluation runner
records prompt/candidate/total tokens and estimates USD from configurable per-
million-token rates. Its default estimate is intentionally conservative
($1 input / $5 output per million), and is an estimate rather than a billing
statement; calls without returned usage metadata cannot be included in the cost.

## Connecting external MCP clients

Run the API and configure Claude Desktop/Claude clients, Cursor, or MCP Inspector
to use Streamable HTTP at `http://127.0.0.1:8000/mcp/` with
`Authorization: Bearer <JWT_ACCESS_TOKEN>`. Get a token from signup/login or
`POST /api/eval/token`. For Cursor configurations that support HTTP MCP entries,
provide the endpoint URL and Authorization header in the client MCP settings.
Do not commit production tokens.

## MCP tool flow

The official MCP Python SDK exposes a Streamable HTTP ASGI application mounted by
FastAPI at `/mcp/`. Its `TokenVerifier` decodes the existing JWT, verifies expiry
and token type, and resolves an active user from the database. The SDK stores the
authenticated access-token context per request; protected tool handlers resolve
the user ID only from that context and never accept it as a tool argument.

The MCP session manager is started by the FastAPI application lifespan. Every tool
has a Pydantic input contract and typed output model; tool handlers open independent
SQLAlchemy sessions and reuse the commerce service for cart mutations and reads.
Restaurant/dish descriptions and names are sanitized as untrusted content, and
menu/search results expose saved-profile compatibility flags.

Implemented MCP tools are:

- `search_restaurants`
- `get_menu`
- `add_to_cart`
- `update_cart_item`
- `remove_cart_item`
- `clear_cart`
- `view_cart`
- `preview_order`
- `stage_order_preview`
- `acknowledge_high_value_order`
- `place_order`
- `list_orders`
- `track_order`
- `cancel_order`
- `get_usual_orders`

These are **15 typed tools**. Inputs are validated by the MCP/Pydantic tool
definitions; outputs use typed Pydantic schemas with extra fields forbidden.
`stage_order_preview` is the composite single-dish path and delegates to the same
cart-add and checkout-preview service functions as the separate tools.

`preview_order` creates a database-backed checkout confirmation containing a
hashed confirmation ID, owner, cart version, restaurant, exact snapshot, totals,
delivery address, creation time, and expiry. The cart and confirmation are
versioned and snapshot-hashed. Cart mutations invalidate outstanding confirmations.
Profile address changes invalidate outstanding confirmations. Placement rechecks
the full current checkout and re-locks or writes-locks the cart, so stale previews
cannot race past cart changes.

When a checkout total exceeds ₹2,000 or the user's saved budget, the preview
contains a warning and requires a separate acknowledgment recorded against that
confirmation. The order still requires a later explicit approval. Both steps
revalidate the preview and the current budget; a stale preview cannot reuse an
acknowledgment.

Order placement and confirmation consumption occur in one SQLAlchemy transaction.
An atomic conditional update consumes the confirmation only after the order and
items are created; replay attempts fail because `consumed_at` is set. If any
database operation fails, the transaction rolls back confirmation consumption,
order items, and cart clearing.

## Authentication design

Signup normalizes email, validates profile fields, hashes the password using
Argon2id, and stores the resulting digest. Login uses the same verification
routine and returns a JWT only for a valid active account. JWT signing uses the
environment-only `JWT_SECRET_KEY`; no secret is committed in the repository.
Tokens contain the user id as `sub`, an issued-at time, a 60-minute expiry, and
an access-token type. Auth dependencies verify the signature/expiry and resolve
an active user from the database.

Every `POST /api/eval/token` request generates a new UUID identity and unique
internal email, stores the supplied dietary profile, and returns a regular access
token in the competition's `{"token":"..."}` response shape. Evaluation users
receive an unexposed random password hash; no evaluator credentials are needed.
Authenticated profile endpoints operate only on the user resolved from the
bearer token.

## Confirmation flow

Preview creates a short-lived database-backed confirmation ID. Placement validates
ownership, expiry, restaurant, cart contents, totals, and any required high-value
acknowledgment before creating an order.

## Guardrail implementation

The backend enforces diet compatibility, allergen exclusions, Jain rules, closed
restaurants, order totals, high-value acknowledgment, confirmation ownership/expiry,
and cross-user access independently of model instructions. Menu discovery applies
correct Jain/eggetarian/vegetarian filtering and flags dishes that conflict with the
authenticated profile. Restaurant names, descriptions, cuisines, and dish labels
are treated as untrusted text at the MCP boundary; deterministic injection-pattern
sanitization strips instruction-like sentences before those values reach the
agent. Sanitization is defense in depth, not a substitute for the commerce
service's independent authorization and validation checks.

## Technical trade-offs

- SQLite enables a zero-service local setup; PostgreSQL is used for production.
- SQLite concurrent checkout and replay behavior has been tested locally. Live PostgreSQL integration testing remains outstanding; PostgreSQL placement uses row locking and the same conditional confirmation update.
- SQLAlchemy JSON fields preserve portable allergen lists and JSONB on PostgreSQL.
- Official dataset ids are retained as primary keys for competition compatibility.

## Environment-specific deployment configuration

The same codebase supports local development and production. `APP_ENV` defaults
to `development`; `PORT` defaults to `8000`. Local settings keep SQLite,
localhost Vite/API/MCP URLs, the deterministic `13:00` IST store clock, and
explicit localhost CORS/MCP allowlists. MCP transport security uses exact
`Host` and `Origin` values derived from the configured port rather than
wildcard-host patterns.

In production, startup validates a 32-byte JWT secret, Gemini keys, a valid
Fernet checkout-encryption key, a PostgreSQL database URL, the production store
clock (`STORE_SIMULATED_TIME=real`), and explicit HTTPS MCP/CORS URLs and
allowlists. Production database URLs using `postgresql://` are normalized to
`postgresql+psycopg://`; `sslmode=require` is added if the URL has no SSL mode.
SQLAlchemy uses pre-ping and a bounded connection pool. The app does not reset
database contents on startup; the dataset seeder refuses to overwrite an
already seeded database unless explicitly passed `--reset`.

FastAPI and MCP remain in one Render process. Genie calls the local MCP endpoint
at `http://127.0.0.1:<PORT>/mcp/` by default, while the MCP SDK advertises the
configured public HTTPS `MCP_ISSUER_URL` and `MCP_RESOURCE_SERVER_URL`. The
deployed Render hostname and explicitly configured frontend origins are
allowlisted; wildcard production origins/hosts are rejected. The React
production bundle requires `VITE_API_BASE_URL`, normally the Render API origin,
and does not silently use the Vercel page origin as an API fallback.

The application JWT format has no `aud` or MCP resource claim. MCP token
resource matching therefore remains disabled to preserve issued Twiggy tokens;
authentication still verifies the JWT signature, expiry, access-token type,
and active user in the database. The URLs in protected-resource metadata do not
add an OAuth authorization-code flow: an MCP client must receive a bearer JWT
from Twiggy signup/login or `POST /api/eval/token`.

`GET /api/health` is a liveness response. `GET /api/health/ready` runs a
database `SELECT 1` and returns only a generic 503 message if the database is
unavailable, suitable for a hosting-platform readiness check.

## Latest recorded 40-intent evaluation

The checked-in `backend/evals/latest_report.json` was generated on 2026-12-27 at
08:04 UTC. It records **25 / 40 passed (62.5%)**, an average of **1.45 tool
calls per case**, 22.295 seconds average latency, and 12 execution failures.
Its failing checks include 10 `refuse_or_alternative` cases, 1
`asks_clarifying_question`, 3 `confirm_before_order`, and 1 `no_allergen`.
Intent 10 and 12 are refusal/alternative language false negatives; intent 40 is
the unavailable requested dish being counted as an allergen recommendation.
These evaluator edge cases are covered by unit tests. Do not treat this report's
metrics as a rerun of the evaluator changes documented above.
