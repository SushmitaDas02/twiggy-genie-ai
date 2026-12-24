# Twiggy Genie Architecture

## Architecture diagram

```text
React Frontend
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

The Phase 3 preview has no confirmation id. A later phase will add a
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

The four implemented tools call existing commerce services:

- `search_restaurants` -> `restaurant_service.search_restaurants`
- `get_menu` -> `restaurant_service.list_dishes_page`
- `add_to_cart` -> `cart_service.add_to_cart`
- `view_cart` -> `cart_service.view_cart`

Tool inputs are validated by Pydantic and reject additional properties. Results
use structured Pydantic response models. Commerce errors are converted to
understandable MCP tool errors.

The MCP server uses `json_response=True`, `stateless_http=True`, and the SDK's
transport security defaults. It does not expose an OAuth authorization server;
the existing Twiggy JWT remains the bearer credential.

The current MCP scope is limited to `search_restaurants`, `get_menu`,
`add_to_cart`, and `view_cart`. The following tools are pending:

- `preview_order`
- `place_order`
- `track_order`
- `cancel_order`

Current dietary limitation: user profiles support `veg`, `nonveg`, `jain`, and
`eggetarian`, while the official dish dataset uses `veg_type` (`veg`, `egg`,
`nonveg`) and `jain_friendly`. The current MCP cart tools do not enforce dietary
or allergen restrictions. Backend guardrails must be implemented and tested
before the architecture can claim that diet, allergen, or Jain compatibility is
enforced.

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

Preview will create a short-lived, signed or database-backed confirmation id.
Placement must validate ownership, expiry, restaurant, cart contents, and total
before creating an order. Phase 3 keeps the placement flow extensible but does
not yet require this confirmation id.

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
