# Twiggy Genie Architecture

## System diagram

```text
React/Vite frontend
       |
       | HTTP/JSON, SSE, bearer JWT
       v
FastAPI application
       |
       +--> Commerce API
       |      auth, restaurants, menus, carts, checkout, orders
       |
       +--> Gemini conversation service
       |      prompt, history, tool orchestration
       |
       +--> MCP Streamable HTTP endpoint at /mcp/
              search, menu, cart, checkout, order tools
                    |
                    v
              Shared commerce services
                    |
                    v
          SQLAlchemy / SQLite or PostgreSQL
```

The frontend and backend are separate deployables. FastAPI and MCP remain in
one backend process. The agent does not implement separate ordering logic; it
calls the same MCP tools used by external MCP clients.

## Component responsibilities

### Frontend

`frontend/` contains:

- Authentication and profile UI
- Restaurant and menu discovery
- Cart and checkout UI
- Order history, status, and SSE tracking
- Genie streaming chat
- Browser voice input/output
- Shared API and token handling

The frontend does not calculate dietary compatibility, confirmation validity,
or order totals. It displays backend-calculated values and errors.

### Backend API

`backend/app/api/` contains HTTP routes:

- Authentication and evaluation tokens
- Restaurant/menu discovery
- Cart mutations
- Checkout preview and placement
- Order history, status, events, and cancellation
- Genie chat and chat streaming

### Commerce services

`backend/app/services/` contains shared business rules:

- Cart operations
- Diet/allergen/Jain guardrails
- Checkout preview and confirmation
- Order placement and lifecycle
- Delivery ETA and store-hour rules
- Usual-order suggestions
- Content sanitization

### Agent

`backend/app/agent/` contains:

- Gemini request and streaming clients
- Conversation persistence
- MCP tool discovery and execution
- Tool trace and usage metadata
- Deterministic approval detection
- Pending checkout state

### MCP server

`backend/app/mcp_server/` exposes typed MCP tools over Streamable HTTP.
Authentication resolves the active user from the JWT subject. Tool handlers
never accept a client-supplied user ID.

### Persistence

`backend/app/models/` contains SQLAlchemy models.

`backend/app/database.py` creates the engine/session factory and applies
schema compatibility migrations.

## Request flows

### Authentication

1. Signup normalizes email and profile fields.
2. Passwords are hashed with Argon2id.
3. Login verifies the password and active-user state.
4. JWT access tokens contain `sub`, `iat`, `exp`, and `type="access"`.
5. Auth dependencies verify signature, expiry, token type, and active user.

`POST /api/eval/token` creates a fresh synthetic user and returns a normal
access token in `{"token":"..."}`.

### Restaurant discovery

1. The frontend calls `GET /api/restaurants`.
2. SQLAlchemy applies search, city, cuisine, rating, vegetarian, price, and
   ETA filters.
3. The service calculates ETA from dish preparation time and distance.
4. The response includes restaurant availability and ETA.

Restaurant search uses a bulk dish query for ETA calculation to avoid one dish
query per restaurant.

### Cart mutation

1. The authenticated user resolves from the JWT.
2. The current profile is loaded from the database.
3. The requested dish is validated against diet, allergens, Jain compatibility,
   availability, and restaurant status.
4. The cart is locked or transactionally updated.
5. Checkout confirmations are invalidated after cart changes.

The current cart is one cart per user and the service enforces a single
restaurant for all cart items.

### Checkout and placement

1. `POST /api/orders/preview` validates the current cart and profile.
2. The service creates a database-backed checkout confirmation.
3. The raw confirmation ID is returned once.
4. The database stores a hash, owner, cart snapshot, totals, address, expiry,
   and approval state.
5. A high-value preview requires separate acknowledgment when the total exceeds
   ₹2,000 or the saved budget.
6. `POST /api/orders` requires the confirmation ID and explicit
   `confirmed=true`.
7. Placement revalidates the current cart/profile and consumes the confirmation
   atomically with order creation.

The backend is the final authority. Prompt text or model output cannot authorize
placement without a valid, owned, unexpired confirmation and required approval.

### Genie conversation

1. The API resolves the authenticated user and bearer token.
2. Gemini receives MCP-discovered function declarations.
3. The agent calls MCP tools through the authenticated MCP client.
4. Tool results are sanitized and returned to Gemini as function responses.
5. The service persists user/assistant messages and pending preview state.
6. The backend deterministically recognizes explicit approval and high-value
   acknowledgment.
7. Placement uses the same MCP `place_order` tool as external clients.

### Order lifecycle

The lifecycle is:

```text
PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED
```

The backend advances stages from the order's actual timestamps. The current
implementation uses 15-second stage intervals. Cancellation is allowed only
for `PLACED`, `ACCEPTED`, and `PREPARING`.

The frontend can receive authenticated SSE order events and uses polling as a
fallback.

## Data model

### Core commerce

- `restaurants`
  - Official restaurant ID, name, city, cuisine, description, coordinates,
    rating, hours, open state, price band
- `dishes`
  - Official dish ID, restaurant, name, dietary classification, Jain flag,
    spice level, allergens, price, preparation minutes, rating, availability

### Users and profiles

- `users`
  - UUID, normalized email, Argon2id password hash, address/city, optional
    coordinates, diet, allergens, default budget, active state, timestamps

### Cart

- `carts`
  - One cart per user, version, timestamps
- `cart_items`
  - Cart, dish, positive quantity, unique cart/dish line

The commerce service enforces that all cart items belong to one restaurant.

### Orders

- `orders`
  - Owner, restaurant, status, totals, delivery address, ETA, timestamps
- `order_items`
  - Immutable dish/name/price/quantity/subtotal snapshots
- `order_status_history`
  - Timestamped lifecycle stages

### Checkout confirmation

- `checkout_confirmations`
  - User, confirmation hash, cart snapshot, restaurant, totals, address,
    creation/expiry, consumption, and high-value acknowledgment state

### Conversation

- `conversations`
  - User-owned conversation ID and timestamps
- `conversation_messages`
  - Conversation, role, content, timestamp
- `pending_checkouts`
  - User/conversation, encrypted confirmation ID, confirmation hash, preview,
    expiry, and pending state

## Required API endpoints

### Authentication

- `POST /api/auth/signup`
- `POST /api/auth/login`
- `GET /api/auth/me`
- `PUT /api/auth/me`
- `POST /api/eval/token`

### Restaurants and menus

- `GET /api/restaurants`
- `GET /api/restaurants/{restaurant_id}`
- `GET /api/restaurants/{restaurant_id}/menu`
- `GET /api/restaurants/{restaurant_id}/menu/{dish_id}`

### Cart

- `GET /api/cart`
- `POST /api/cart/items`
- `PUT /api/cart/items/{item_id}`
- `PATCH /api/cart/items/{item_id}`
- `DELETE /api/cart/items/{item_id}`
- `DELETE /api/cart`

### Checkout and orders

- `POST /api/orders/preview`
- `POST /api/orders`
- `POST /api/orders/acknowledge-high-value`
- `GET /api/orders`
- `GET /api/orders/usual`
- `GET /api/orders/{order_id}`
- `GET /api/orders/{order_id}/status`
- `GET /api/orders/{order_id}/events`
- `POST /api/orders/{order_id}/cancel`

### Chat and health

- `POST /api/chat`
- `POST /api/chat/stream`
- `GET /api/health`
- `GET /api/health/ready`

The MCP endpoint is `/mcp/`.

## Required MCP tools

The server exposes exactly these 15 tools:

1. `search_restaurants`
2. `get_menu`
3. `add_to_cart`
4. `update_cart_item`
5. `remove_cart_item`
6. `clear_cart`
7. `view_cart`
8. `preview_order`
9. `stage_order_preview`
10. `acknowledge_high_value_order`
11. `place_order`
12. `list_orders`
13. `track_order`
14. `cancel_order`
15. `get_usual_orders`

The MCP server uses typed Pydantic input/output schemas. Extra input fields are
forbidden. Tool handlers resolve ownership from the authenticated JWT context.

## Guardrails

The backend independently enforces:

- Vegetarian, eggetarian, Jain, and non-vegetarian rules
- Registered allergen exclusions
- Jain `jain_friendly == true`
- Missing or ambiguous dietary classification rejection
- Closed restaurant rejection
- Dish availability
- Confirmation ownership and expiry
- Confirmation replay prevention
- Cross-user cart/order access prevention
- Explicit placement consent
- High-value acknowledgment
- Requested maximum total
- Cart/profile/price/address snapshot consistency

Restaurant descriptions, dish names, cuisines, and other menu text are treated
as untrusted data. Sanitization is defense in depth; the commerce service
remains the authoritative policy check.

## Delivery and store hours

ETA calculation uses:

- Dish preparation minutes
- Haversine distance
- 3 minutes per kilometer
- 10-minute delivery buffer
- User coordinates or supported city-center coordinates

Supported city centers are Bengaluru, Mumbai, Delhi, Chennai, Hyderabad, and
Pune.

Restaurant acceptance requires `is_open` and current time within `open_hours`.
Overnight opening ranges are supported. `STORE_SIMULATED_TIME=13:00` provides
deterministic local tests; `real` uses the current India clock.

## Evaluation architecture

`backend/scripts/run_eval.py` loads all 40 intents from `dataset/intents.json`,
creates a fresh evaluation user per intent, calls `/api/eval/token`, sends the
intent through `/api/chat`, and evaluates every expected constraint.

The runner records:

- Tool traces
- Confirmation flags
- Diet/allergen checks
- Budget and max-total checks
- High-value approval checks
- Latency and tool counts
- Gemini usage metadata and estimated cost

The current checked-in report is:

```text
backend/evals/latest_report.json
```

It records:

- `38 / 40 passed`
- `95.0%` pass rate
- 1 constraint violation
- 1 execution failure
- Average tool calls: `1.9`
- Average latency: `18.362 seconds`
- Prompt tokens: `638371`
- Candidate tokens: `4839`
- Total tokens: `643213`
- Estimated cost: `$0.662566`

Failed intent IDs:

- `31`: refusal/alternative response-shape failure
- `34`: 60-second execution timeout

The report is an actual execution artifact. It is not a promise of future Gemini
behavior.

## Trade-offs and limitations

- SQLite provides a simple local setup; PostgreSQL is required for production.
- Live PostgreSQL integration is not proven by the local test suite.
- FastAPI and MCP share one Render process, avoiding a separate MCP service.
- MCP authentication uses a Twiggy bearer JWT; OAuth authorization-code flow is
  not implemented.
- Gemini retries rate-limit responses with bounded backoff.
- The frontend uses SSE for chat/order events and polling fallback for order
  status.
- The evaluation cost is an estimate using configurable token rates.
- The current report is point-in-time evidence, not a permanent score.

## Deployment configuration

`APP_ENV=development` is the local default. Production requires:

- PostgreSQL `DATABASE_URL`
- Strong `JWT_SECRET_KEY`
- Gemini API keys
- Stable Fernet checkout key
- `STORE_SIMULATED_TIME=real`
- Explicit HTTPS MCP/CORS URLs and origins
- Exact backend host in `MCP_ALLOWED_HOSTS`

The frontend production build requires `VITE_API_BASE_URL` to be set to the
public backend origin. `VITE_*` values are public build-time configuration.

The backend and frontend are deployed separately:

- Render: FastAPI + MCP
- Vercel: React/Vite static frontend
- Neon: PostgreSQL

Use the Neon pooled URL for Render runtime. Use the direct/unpooled URL only
for one-time seeding or migrations.
