# Twiggy Genie Architecture

## Architecture diagram

```text
React / Vite Frontend
     |
     v
FastAPI Commerce API <---- Gemini Genie Agent
     |                           |
     |                     MCP client (Streamable HTTP)
     |                           |
     +----------------------> MCP tool handlers
                                    |
                                    v
                              Commerce services
                                    |
                                    v
                          SQLAlchemy / SQLite or PostgreSQL
```

## Component responsibilities

- `frontend`: React UI and user-facing streaming chat.
- `backend/app/api`: authenticated HTTP endpoints.
- `backend/app/services`: shared commerce business rules and transactions.
- `backend/app/models`: SQLAlchemy persistence.
- `backend/app/schemas`: Pydantic API contracts.
- `backend/app/agent`: Gemini conversation and MCP tool orchestration.
- `backend/app/mcp_server`: MCP tools and streamable HTTP transport.
- `backend/app/guardrails`: allergen, diet, ownership, restaurant, and confirmation checks.

## Database schema

Phase 1 defines:

- `restaurants`: official restaurant fields and one-to-many dishes.
- `dishes`: official dish fields, JSON allergen list, restaurant foreign key.

`users` stores a UUID id, normalized unique email, Argon2id password hash,
address/city, diet, JSON allergens, default budget, active state, and UTC
creation/update timestamps. Diet and positive-budget checks are enforced at the
database layer. Email is unique/indexed, and city/diet are indexed for profile
and future discovery queries.

`carts` has one row per user and an optional legacy primary restaurant reference.
`cart_items` references the cart and dish, stores a positive quantity, and has a
unique cart/dish constraint. Restaurant groups are derived from each item's
current dish restaurant. `orders` stores the user, a legacy primary restaurant,
shared status, combined subtotal, delivery fee, final total, delivery address,
creation/update timestamps, and nullable UTC timestamps for acceptance,
preparation, dispatch, and delivery. `created_at` is the authoritative placement
time. `order_items` stores immutable restaurant id/name, dish name, price,
quantity, and subtotal snapshots and optionally references the original dish.

`checkout_confirmations` stores a SHA-256 hash of the raw confirmation ID,
authenticated user and legacy primary restaurant ownership, exact grouped
checkout snapshot and hash,
delivery address, item subtotal, delivery fee, final total, creation and expiry
timestamps, consumption state, invalidation state, and the resulting order ID.
The raw confirmation ID is never stored in the database.

Order timestamps are generated in UTC. PostgreSQL retains the timezone on
`timestamptz`; SQLite stores these UTC values without offset metadata. API
schemas restore UTC for naive SQLite reads and serialize order timestamps with
an explicit `Z`, without rewriting historical rows.

`conversations` stores the authenticated user and timestamps.
`conversation_messages` stores role/content history scoped to a conversation.
`pending_checkouts` stores the conversation/user ownership, Fernet-encrypted
confirmation ID, SHA-256 verification hash, sanitized preview JSON, expiry,
consumption, and invalidation state. It also stores an `ACTIVE` / `CLAIMED` /
`COMPLETED` / `INVALIDATED` placement state, a unique claim ID, claim timestamp,
bounded lease expiry, and resulting order reference. Raw confirmation IDs are
never stored in conversation history or pending preview JSON.

Email, user/cart ownership, restaurant/dish relationships, status values,
positive quantities, and non-negative totals are enforced through database
constraints and SQLAlchemy relationships. Order final totals must equal item
subtotal plus delivery fee, and order-item subtotals must equal price multiplied
by quantity.

## API communication

The frontend calls FastAPI over HTTP/JSON. Genie and external MCP clients call
the same commerce services through MCP tool handlers.

Phase 3 HTTP routes are grouped into restaurant discovery/menu, authenticated
cart, and authenticated order routers. Each protected route resolves the user
from the bearer token and passes that user id to the service layer. No route
accepts a frontend-supplied user id.

Restaurant queries use server-side filtering and pagination; city searches are
case-insensitive partial matches. Cart and order services load current dish
prices and never accept prices from clients.

`POST /api/chat` and `POST /api/chat/stream` resolve the authenticated user and
bearer token from JWT dependencies. The JSON route preserves its response
contract and returns sanitized `tool_traces`. The streaming route emits SSE
events (`message_start`, `assistant_delta`, `tool_call`, `tool_result`,
`checkout_preview`, and terminal `message_complete` or `error`) using the
Gemini SDK's incremental content stream. Both routes use the bearer token only
for the MCP client session. They do not accept a client-supplied user ID or
store bearer tokens in conversation history.

Tool traces describe actual MCP attempts and contain a sequence number, tool
name, redacted arguments, execution status (`success`, `tool_error`, or
`transport_error`), a safe result summary or generic error, and measured
duration. Trace payloads exclude raw MCP results and credentials, and checkout
confirmation IDs are redacted. SSE `tool_result` traces and the final JSON
response use the same schema. Traces are scoped to the authenticated
conversation response and are not persisted in a separate trace store.

## Cart and order flow

1. REST and MCP cart additions/quantity changes validate every current cart item
   against the authenticated user's current database profile before mutation.
   The same central rule checks allergens, the dataset's `veg_type`, and Jain
   compatibility; unknown classifications are rejected.
2. Cart reads and mutations are scoped by `Cart.user_id`. Reads annotate retained
   items that became restricted after a profile change so users can remove them.
3. `POST /api/orders/preview` validates every cart item and recalculates amounts.
4. REST placement and MCP confirmation consumption revalidate the profile and
   all cart items immediately before creating an order. Profile changes
   invalidate outstanding REST/MCP and Genie checkout confirmations.
5. `POST /api/orders` locks the cart row where supported, validates the
   availability of every restaurant and dish again, creates one combined order
   with restaurant-aware item snapshots, clears the cart, and commits as one
   transaction. Preview/order responses group items and subtotals per restaurant
   while retaining legacy flat fields and a primary restaurant field.
6. Order reads, tracking, and cancellation always filter by the authenticated
   user id.

## Order lifecycle simulator

`python -m app.services.order_simulator` runs a separate polling process; the
FastAPI lifespan never starts the worker, preventing accidental one-per-API-
worker duplication. The worker polls every `ORDER_SIMULATOR_POLL_SECONDS`
(default 1 second) and atomically updates the existing order row with a
conditional `status = expected_previous_status` update. It records each stage
timestamp in the same commit, advances at most one stage per order per poll,
and does not touch cancelled or delivered orders. Stage timestamps and status
are durable, so restarting the worker does not reset elapsed progress. Multiple
worker processes are safe against duplicate transitions because the conditional
update and unset target timestamp are checked by the database.

The worker is mandatory: launching FastAPI alone will leave a new order in
`PLACED`. Start it from `backend/` with
`python -m app.services.order_simulator`. At startup it verifies the database
connection and logs each poll's eligible count, committed order/status
transitions, skipped conditional updates, and sanitized recoverable database
errors. API and simulator startup logs include a shared, non-secret database
target ID for confirming they use the same database. A failed candidate is
rolled back and does not prevent other orders from being processed. Relative
SQLite URLs are anchored to the backend directory, so API and simulator
processes use the same local database regardless of their shell working
directory. Both load the same configured `.env` files.

The development delays are `ORDER_ACCEPT_DELAY_SECONDS=15`,
`ORDER_PREPARING_DELAY_SECONDS=30`, `ORDER_DISPATCH_DELAY_SECONDS=60`, and
`ORDER_DELIVERY_DELAY_SECONDS=90`. Each delay starts from the actual timestamp
of the prior stage. Values must be non-negative. Existing in-progress orders
whose prior stage timestamp predates this schema use their recorded `updated_at`
as the scheduling anchor only; the API does not mislabel it as placement time
or invent missing historical stage timestamps.

There are no restaurant-specific fulfillment records, so a combined order has
one shared lifecycle for every restaurant group. A transition is held until
every restaurant represented in its order items exists and is open; no group
or item is split, discarded, or independently advanced. This models acceptance
and fulfillment of the combined order as one unit.

The startup migration adds nullable stage columns and preserves existing order
rows and timestamps. API order details, REST tracking, and MCP `track_order`
return the same lifecycle description, five-stage timeline, per-stage UTC
timestamps, next expected stage, and delivered/cancelled flags. The UI polls
the tracking API every five seconds only while an order is active; it never
advances status locally.

The response's `lifecycle` object contains `current_status_description`,
`stages` (each with status, title, description, `occurred_at`, `is_completed`,
and `is_current`), `completed_stages`, `next_expected_stage`, `is_delivered`,
and `is_cancelled`. Missing timestamps for historical stages remain `null`
rather than being inferred from placement time.

`ensure_multi_restaurant_schema` is an idempotent additive startup/seeding
migration. It removes the redundant `(user_id, restaurant_id)` cart constraint
without dropping cart rows, backfills restaurant snapshots on existing order
items from their legacy order, and preserves existing orders. SQLite rebuilds
only the cart table inside a bounded transaction while preserving IDs and
cart-item references; PostgreSQL uses additive columns and drops the named
constraint. Active legacy single-restaurant checkout snapshots remain
comparable to the current snapshot.

The commerce API preview has no confirmation ID. The MCP preview flow adds a
backend-owned, short-lived confirmation record before placement.

## MCP tool flow

The official MCP Python SDK creates a stateless Streamable HTTP ASGI application
and mounts it at `/mcp` inside FastAPI. FastAPI's lifespan starts the SDK session
manager for each application lifecycle.

The SDK's bearer authentication middleware invokes `JwtTokenVerifier`. The
verifier reuses `decode_access_token` and `resolve_user_from_claims` from the
existing authentication module, verifies signature/expiry/type, and resolves an
active database user. The SDK stores that authenticated user in its request
context variable. Tool handlers read the user ID from that context; they never
accept a user ID from tool arguments.

The ten implemented tools call existing commerce services:

- `search_restaurants` -> `restaurant_service.search_restaurants`
- `get_menu` -> `restaurant_service.list_dishes_page`
- `add_to_cart` -> `cart_service.add_to_cart`
- `remove_from_cart` -> `cart_service.remove_cart_item`
- `view_cart` -> `cart_service.view_cart`
- `preview_order` -> `confirmation_service.create_checkout_preview`
- `place_order` -> `confirmation_service.consume_checkout_confirmation`
- `track_order` -> `order_service.get_order`
- `cancel_order` -> `order_service.cancel_order`
- `list_orders` -> `order_service.list_orders`

Tool inputs are validated by Pydantic and reject additional properties. Results
use structured Pydantic response models. Commerce errors are converted to
understandable MCP tool errors.

The MCP server uses `json_response=True`, `stateless_http=True`, and the SDK's
transport security defaults. It does not expose an OAuth authorization server;
the existing Twiggy JWT remains the bearer credential.

The MCP server exposes all ten tools listed above. The current scope includes
discovery, cart additions/removals, checkout confirmation, placement, tracking,
order history, and cancellation.

The MCP cart and checkout tools use the same database-backed dietary validation
as REST. The current authenticated profile is authoritative: `veg` permits
only `veg`, `eggetarian` permits `veg` and `egg`, `jain` requires `veg` and
`jain_friendly`, and `nonveg` permits known dataset classifications. All diets
reject matching allergens; missing or unknown dish classifications are denied.
The Genie MCP client preserves only standardized dietary rejection messages so
Genie can explain them without exposing internal tool or database errors.
`get_menu` applies the current authenticated profile and allergen restrictions
before pagination, so Genie receives only eligible dishes.

## Gemini agent flow

The agent service:

1. Loads or creates a conversation owned by the authenticated user.
2. Persists the user message.
3. Loads recent conversation history.
4. Discovers MCP tools and converts their JSON input schemas to Gemini function
   declarations.
5. Calls the official `google-genai` SDK with a system instruction that marks
   restaurant/menu/tool content as untrusted.
6. Executes only discovered, allowlisted MCP tools.
7. Returns MCP structured results to Gemini for sequential reasoning.
8. Persists the final assistant response.

`ConversationStore` redacts messages before insert and redacts legacy messages
before placing them into Gemini history. To scrub the complete message table,
including history older than the model context window, operators run
`python -m app.agent.history_cleanup --batch-size 500` from `backend/`. The
command uses bounded transactions, updates only changed message content, emits
aggregate counts only, and can be safely rerun after failure. Running it again
and seeing zero redacted rows verifies completion. There is no public cleanup
endpoint.

The agent uses a per-request MCP client session and forwards the current bearer
token. It does not use a shared token or global current-user state.

`GEMINI_MAX_TOOL_ITERATIONS` limits Gemini response rounds.
`GEMINI_MAX_TOOL_CALLS` separately limits the total number of attempted MCP
tool calls in one user turn. The counter includes calls returned together in one
Gemini response and calls returned across multiple response rounds.

Gemini API failures, malformed responses, and timeouts are surfaced as explicit
backend errors. Regular tests mock Gemini; an optional real-key test is skipped
unless `GEMINI_API_KEY` is configured.

The React/Vite/Tailwind interface includes Explore, cart, combined checkout,
orders, profile, and Genie screens. Explore city input is controlled locally,
debounced for 300 ms, and uses the backend's case-insensitive partial matching.
Cart and order screens show per-restaurant item groups and subtotals while
checkout remains a single combined order.

## Agent checkout consent

The agent's deterministic backend consent state is a `PendingCheckout` row
owned by both user and conversation. It is approvable only when unconsumed,
uninvalidated, unexpired, and matched to the current profile address. A
database-conditional claim reserves one attempt and expires after
`AGENT_CLAIM_LEASE_SECONDS` (10–900 seconds; default 120). A live claim blocks
other attempts; an abandoned claim can be recovered after the lease.

`preview_order` returns a raw confirmation ID from MCP. The agent immediately:

- Encrypts the raw ID with the dedicated Fernet key.
- Stores the SHA-256 verification hash.
- Stores sanitized preview JSON with `confirmation_id` removed.
- Never passes the raw ID to Gemini or `/api/chat`.

On explicit approval, the backend decrypts the ID, verifies the hash, and calls
MCP `place_order` with `confirmed: true`. The agent does not trust Gemini to
decide consent. Cart mutations invalidate pending state, and stale previews are
rejected. Placement success stores `COMPLETED` and the order ID. Definitive
failures release the claim; transport uncertainty leaves it claimed until
recovery. Recovery retries the same confirmation, never a new one.

Legacy plaintext pending-confirmation tables are invalidated and recreated
without accepting old rows.

## Confirmation and placement flow

`preview_order` calculates the current checkout through the existing order
preview logic, creates a cryptographically secure random ID, hashes it with
SHA-256, and stores the exact snapshot and calculated totals in
`checkout_confirmations`. The raw ID is returned once to the MCP client.

`place_order` requires `confirmed: true`. It loads the confirmation by hash,
checks user ownership, expiry, consumption, and invalidation, locks the cart,
recalculates the current checkout, and compares the exact snapshot and hash.
It then creates the order through the existing order service with transaction
commit deferred. A conditional update consumes the confirmation and associates
the order ID. The order, cart clearing, and confirmation consumption commit
together.

If the conditional update does not match, the transaction rolls back. A retry
for an already-consumed confirmation owned by the same user returns only the
existing order referenced by that confirmation; it never creates another
order. If order creation fails, the transaction rolls back, preserving the cart
and leaving the confirmation unconsumed.

Cart add, quantity update, remove, and clear operations invalidate outstanding
confirmations for the user. Address profile changes invalidate confirmations.
Price, restaurant status, availability, address, or total changes are detected
by revalidating the exact checkout snapshot immediately before placement.

The database supports SQLite locally and PostgreSQL in production. PostgreSQL
uses row locking; SQLite ignores `FOR UPDATE` and serializes conflicting writes
at the database level. Both paths use conditional database updates for claims,
completion, invalidation, and confirmation consumption. SQLite contention can
return a transient database error, which leaves an uncompleted claim recoverable
after its lease rather than permitting duplicate placement.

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

For MCP requests, the official SDK `TokenVerifier` performs the same JWT
signature, expiry, type, active-user, and database lookup checks. The SDK's
`AuthContextMiddleware` isolates the authenticated user in a context variable
for each request. No shared global current-user object is used.

## Confirmation flow

MCP preview and placement use the persistent confirmation flow described above.
The existing commerce API preview remains a basic preview without a confirmation
ID; it is not the MCP confirmation workflow.

## Guardrail implementation

The backend enforces diet compatibility, allergen exclusions, Jain rules,
closed restaurants, order totals, confirmation ownership/expiry, and cross-user
access independently of model instructions. Cart mutation and checkout paths
share the same dietary rule service; browser labels are advisory only.

## Technical trade-offs

- SQLite enables a zero-service local setup; PostgreSQL is used for production.
- SQLAlchemy JSON fields preserve portable allergen lists and JSONB on PostgreSQL.
- Official dataset ids are retained as primary keys for competition compatibility.
- The official dish dataset has no description, category, or per-dish
  availability field. The API returns a null description, filters category by
  existing dish-name text, and derives availability from the restaurant's
  `is_open` value.
