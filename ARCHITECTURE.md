# Twiggy Genie Architecture

## Architecture diagram

```text
Future React Frontend (not implemented)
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

`carts` has one row per user and an optional restaurant. `cart_items` references
the cart and dish, stores a positive quantity, and has a unique cart/dish
constraint. `orders` stores the user, restaurant, status, subtotal, delivery fee,
final total, delivery address, and timestamps. `order_items` stores immutable
name, price, quantity, and subtotal snapshots and optionally references the
original dish.

`checkout_confirmations` stores a SHA-256 hash of the raw confirmation ID,
authenticated user and restaurant ownership, exact checkout snapshot and hash,
delivery address, item subtotal, delivery fee, final total, creation and expiry
timestamps, consumption state, invalidation state, and the resulting order ID.
The raw confirmation ID is never stored in the database.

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

Restaurant queries use server-side filtering and pagination. Cart and order
services load current dish prices and never accept prices from clients.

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

1. `POST /api/cart/items` validates the dish and availability, creates or loads
   the authenticated user's cart, and rejects a different restaurant.
2. Cart reads and mutations are scoped by `Cart.user_id`.
3. `POST /api/orders/preview` validates the cart and recalculates all amounts.
4. `POST /api/orders` locks the cart row where supported, validates the
   restaurant and dishes again, creates order/order-item snapshots, clears the
   cart, and commits as one transaction.
5. Order reads, tracking, and cancellation always filter by the authenticated
   user id.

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

The eight implemented tools call existing commerce services:

- `search_restaurants` -> `restaurant_service.search_restaurants`
- `get_menu` -> `restaurant_service.list_dishes_page`
- `add_to_cart` -> `cart_service.add_to_cart`
- `view_cart` -> `cart_service.view_cart`
- `preview_order` -> `confirmation_service.create_checkout_preview`
- `place_order` -> `confirmation_service.consume_checkout_confirmation`
- `track_order` -> `order_service.get_order`
- `cancel_order` -> `order_service.cancel_order`

Tool inputs are validated by Pydantic and reject additional properties. Results
use structured Pydantic response models. Commerce errors are converted to
understandable MCP tool errors.

The MCP server uses `json_response=True`, `stateless_http=True`, and the SDK's
transport security defaults. It does not expose an OAuth authorization server;
the existing Twiggy JWT remains the bearer credential.

The MCP server exposes all eight tools listed above. The current scope is
limited to discovery, cart, checkout confirmation, placement, tracking, and
cancellation.

Current dietary limitation: user profiles support `veg`, `nonveg`, `jain`, and
`eggetarian`, while the official dish dataset uses `veg_type` (`veg`, `egg`,
`nonveg`) and `jain_friendly`. The current MCP cart tools do not enforce dietary
or allergen restrictions. Backend guardrails must be implemented and tested
before the architecture can claim that diet, allergen, or Jain compatibility is
enforced.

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

The `frontend/` directory currently contains only a placeholder. A usable
React/Vite/Tailwind Genie web interface remains outstanding; the backend SSE
contract does not satisfy that frontend requirement by itself.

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

The backend will enforce diet compatibility, allergen exclusions, Jain rules,
closed restaurants, order totals, confirmation ownership/expiry, and cross-user
access independently of model instructions.

## Technical trade-offs

- SQLite enables a zero-service local setup; PostgreSQL is used for production.
- SQLAlchemy JSON fields preserve portable allergen lists and JSONB on PostgreSQL.
- Official dataset ids are retained as primary keys for competition compatibility.
- The official dish dataset has no description, category, or per-dish
  availability field. The API returns a null description, filters category by
  existing dish-name text, and derives availability from the restaurant's
  `is_open` value.
