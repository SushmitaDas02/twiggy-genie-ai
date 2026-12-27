# Twiggy Genie

## Project overview

Twiggy Genie is an AI-powered food ordering platform with a FastAPI commerce API,
SQLAlchemy/PostgreSQL persistence, a Gemini conversational agent, and an official
MCP Python server using streamable HTTP.

## Implemented features

- Official dataset inspection and validation
- 120-restaurants / 3,000-dishes SQLAlchemy foundation
- Reproducible SQLite/PostgreSQL seed script
- FastAPI health endpoint
- User signup, login, and authenticated profile management
- Argon2id password hashing and expiring JWT access tokens
- Fresh evaluation users from `POST /api/eval/token`
- Restaurant discovery, detail, and menu APIs
- Case-insensitive partial city search with debounced Explore requests
- Authenticated multi-restaurant cart add, update, remove, view, and clear operations
- Backend-calculated checkout preview and order placement
- One combined checkout/order with restaurant-group subtotals and per-item restaurant snapshots
- Order listing, detail, tracking, cancellation, and lifecycle transitions
- Durable backend order lifecycle simulation with per-stage UTC timestamps
- Order-item price snapshots and cart clearing after successful placement
- Authenticated MCP Streamable HTTP server at `/mcp`
- MCP tools for restaurant search, menu retrieval, cart, checkout preview,
  confirmed order placement, tracking, and cancellation
- Gemini-powered authenticated chat agent using only MCP tools
- Persisted, user-owned conversations and message history
- Deterministic explicit checkout approval with encrypted pending confirmation IDs
- Profile-budget reporting, explicit maximum-total enforcement, and a separate
  second approval for orders above ₹2,000
- Canonicalized, fresh, user-scoped evaluation tokens and a live evaluation runner

## Technology stack

- React, Vite, JavaScript, Tailwind CSS
- Python, FastAPI, SQLAlchemy, Pydantic
- Google Gemini via `google-genai`
- Official MCP Python SDK with streamable HTTP
- SQLite locally and PostgreSQL in production
- Pytest and Python evaluation scripts

## Local setup

```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy ..\.env.example ..\.env
python seed_database.py --reset
uvicorn app.main:app --reload
```

From the repository root, open a second terminal and start the durable
simulator:

```powershell
cd backend
python -m app.services.order_simulator
```

The simulator is required; starting only FastAPI leaves orders at `PLACED`.
The API does not spawn an in-process simulator. Run one dedicated simulator
process per database deployment; it polls persisted orders and uses conditional
database updates, so restarts retain progress and overlapping workers cannot
apply the same transition twice. API and simulator startup logs include the
same non-secret database target ID when they use the same configured database.
Simulator logs also report eligible-order counts, committed transitions, and
recoverable failures without logging credentials or checkout confirmation IDs.
Stop it with `Ctrl+C`. A combined order pauses while any included restaurant is
closed or unavailable; restaurant groups share one order-level lifecycle.

Relative SQLite URLs such as `sqlite:///./twiggy.db` resolve against the
repository's `backend/` directory, not the terminal's current directory. The API
and simulator therefore open the same local database even if launched from
different working directories. Both read the same root/backend `.env` files and
process environment.

## Frontend setup

The React/Vite client is in `frontend/` and consumes the existing authenticated
FastAPI endpoints. Start the backend first, then in another PowerShell window:

```powershell
cd frontend
npm install
copy .env.example .env
npm run dev
```

`VITE_API_BASE_URL` is optional for local development; it defaults to
`http://127.0.0.1:8000`, and API failures are shown in the UI when the backend
is offline. Set it in `frontend/.env` to use another backend origin. For
deployment, serve the frontend and API on the same origin through a reverse
proxy, or configure an explicit trusted CORS policy in the API deployment; the
backend does not enable permissive CORS by default. Only public API URLs belong
in `VITE_` variables—never put Gemini keys, JWT signing secrets, or other
credentials in frontend configuration.

The client supports restaurant search and menus, signup/login, backend cart
management, explicit preview-then-place checkout, Genie SSE chat and sanitized
tool traces, order status and cancellation, and profile preferences. See
[`frontend/README.md`](frontend/README.md) for the UI, test, and event details.

## Environment variables

See `.env.example`. Never commit real API keys or secrets.

Agent settings:

- `GEMINI_API_KEY`: required for live Gemini calls; regular tests use mocks.
- `GEMINI_MODEL`: Gemini model name, default `gemini-3.5-flash-lite`.
- `GEMINI_TIMEOUT_SECONDS`: Gemini request timeout.
- `GEMINI_MAX_TOOL_ITERATIONS`: maximum sequential Gemini tool-call iterations.
- `GEMINI_MAX_TOOL_CALLS`: maximum total MCP tool calls attempted per chat turn.
- `AGENT_CLAIM_LEASE_SECONDS`: bounded durable checkout-claim lease (10–900
  seconds; default 120). A lost MCP response stays claimed until the lease
  expires, after which an explicit retry reconciles using the persisted MCP
  confirmation and returns an existing order rather than creating a duplicate.
- `MCP_SERVER_URL`: Streamable HTTP MCP endpoint, default `/mcp`.
- `CHECKOUT_CONFIRMATION_ENCRYPTION_KEY`: dedicated Fernet key for pending
  confirmation IDs. Generate it independently from JWT and Gemini secrets.
- Restart the API after changing `.env`; settings are loaded when the process
  starts. The API startup log reports the configured Gemini model name.
- `ORDER_ACCEPT_DELAY_SECONDS`, `ORDER_PREPARING_DELAY_SECONDS`,
  `ORDER_DISPATCH_DELAY_SECONDS`, and `ORDER_DELIVERY_DELAY_SECONDS`: delays
  between order stages (defaults 15, 30, 60, and 90 seconds). Values must be
  non-negative; tune them for realistic production fulfillment.
- `ORDER_SIMULATOR_POLL_SECONDS`: simulator polling interval (default 1 second,
  must be positive).

Generate a Fernet key with:

```powershell
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

## Database seeding

The seeder reads the official JSON dataset preserved in `dataset/`:

```powershell
cd backend
python seed_database.py --reset
```

The seeding is reproducible and retains the official ids, including `R001` and
`D0001`.

## Test instructions

```powershell
cd backend
pytest -q
```

The regular suite uses mocked Gemini responses and does not require a paid API
call. A real Gemini integration test is optional:

```powershell
$env:GEMINI_API_KEY="..."
pytest tests/test_agent_real_optional.py -q
```

## Authentication API

Configure a strong JWT signing secret in `.env` before issuing tokens:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Set the printed value as `JWT_SECRET_KEY`. Access tokens expire after 60 minutes.
Passwords are hashed with Argon2id and never stored as plaintext.

### Sign up

`POST /api/auth/signup`

```json
{
  "name": "Test User",
  "email": "test@example.com",
  "password": "SecurePassword123",
  "address": "Example address",
  "city": "Bengaluru",
  "diet": "veg",
  "allergens": ["peanuts"],
  "budget": 500
}
```

Returns `201` with `access_token`, `token_type`, and basic `user` profile data.
Duplicate email addresses return `409`.

### Log in

`POST /api/auth/login` accepts `{"email":"test@example.com","password":"..."}`.
Invalid credentials return `401`.

### Read and update profile

- `GET /api/auth/me` returns the profile for the bearer-token owner.
- `PUT /api/auth/me` accepts profile fields to update, such as
  `{"diet":"jain","allergens":["peanuts"],"budget":700}`.

Send the token as `Authorization: Bearer <access_token>`. Profiles are selected
from the token's subject; clients cannot choose another user's profile id.
Dietary and allergen restrictions are read from this current database profile.
Profile changes invalidate outstanding checkout confirmations and cause the
frontend cart to refresh its restriction status.

Cart additions, quantity updates, checkout previews, and order placement enforce
the profile on the backend. `veg` permits only verified `veg` dishes;
`eggetarian` permits `veg` and verified `egg` dishes; `jain` requires both
`veg_type=veg` and `jain_friendly=true`; `nonveg` permits known dataset
classifications. Every diet still rejects matching profile allergens. Missing
or unknown classifications are rejected. The official dataset's `veg_type`
field, not a dish name, is authoritative. Existing cart items remain visible
after a profile change, are marked with the reason they are restricted, and
must be removed before checkout.

### Obtain an evaluation token

`POST /api/eval/token` accepts the competition profile format:

```json
{"diet":"veg","allergens":["peanuts"],"city":"Bengaluru","budget":500}
```

The endpoint creates a new, distinct user for every request and returns exactly
`{"token":"JWT_ACCESS_TOKEN"}`. Use that token as a bearer token with authenticated
API/MCP operations. The generated user has no public signup credentials.

## Conversational chat API

`POST /api/chat` requires `Authorization: Bearer <JWT>`. The request accepts an
optional `conversation_id` and a required message:

```json
{
  "conversation_id": "optional-existing-conversation-id",
  "message": "Find me a vegetarian dinner under 500"
}
```

The response contains the conversation ID, assistant text, and optional
structured cart/order data and sanitized tool traces:

```json
{
  "conversation_id": "uuid",
  "response": "I found...",
  "confirmation_required": false,
  "input_tokens": 0,
  "output_tokens": 0,
  "cart": null,
  "order": null,
  "pending_confirmation_expires_at": null,
  "tool_traces": []
}
```

Conversation history is stored per authenticated user. A client cannot read or
continue another user's conversation. A new conversation starts with empty
history and no pending checkout.

The agent uses the official `google-genai` SDK and discovers the twelve MCP tools
from `/mcp`. It forwards the current request's bearer token to the MCP client.
The MCP client validates tool names and JSON arguments before execution.

### Streaming chat

`POST /api/chat/stream` accepts the same authenticated request body as
`POST /api/chat` and returns Server-Sent Events (`Content-Type:
text/event-stream`). It uses Gemini's incremental `generate_content_stream`
API; assistant text is not synthesized by splitting a completed response.
Every event is encoded as `event: <name>` followed by one JSON `data:` line and
a blank line:

```text
event: assistant_delta
data: {"text":"I found two options."}

```

Event data:

- `message_start`: `{"conversation_id":"..."}`
- `assistant_delta`: `{"text":"..."}` (incremental, secret-redacted text)
- `tool_call`: `{"sequence":1,"tool_name":"search_restaurants","arguments":{...}}`
- `tool_result`: `{"trace":{...}}`
- `checkout_preview`: `{"preview":{...}}` (confirmation ID omitted)
- `message_complete`: the same response shape as `POST /api/chat`, including
  `tool_traces`
- `error`: a generic, sanitized `{"code":"...","message":"..."}` terminal event

`tool_traces` represent actual MCP attempts, not unexecuted Gemini proposals.
Each trace has `sequence`, `tool_name`, redacted `arguments`, `status`
(`success`, `tool_error`, or `transport_error`), optional sanitized
`result_summary`/`error`, and `duration_ms`. Traces omit raw tool output,
authorization data, and checkout confirmation IDs. The SSE `tool_result` event
and the final JSON/`message_complete` trace use the same schema. Traces are
returned only in the authenticated request's response; they are not stored in a
separate cross-user trace collection.

Clients should render `assistant_delta` text as it arrives and display tool
traces as compact activity entries (tool name, status, and safe summary), not
as executable arguments.

### Historical conversation secret cleanup

New messages are redacted before persistence, and legacy messages loaded into
Gemini history are scrubbed before model input. To proactively scrub all
existing message rows—including rows older than the normal history window—run
this local maintenance command from `backend/` with database access:

```powershell
python -m app.agent.history_cleanup --batch-size 500
```

The command updates only changed message content, commits each bounded batch,
and prints aggregate counts only. It is safe to rerun after an interruption.
Completion can be checked by rerunning it: the second run should report the
same number of processed rows and `redacted 0`. If a batch fails, the command
exits with an error and that batch is rolled back; rerun it after addressing
the database error. No public cleanup endpoint is provided.

### Agent checkout consent

The agent follows the existing MCP checkout sequence:

1. `view_cart`
2. `preview_order`
3. Present actual preview details
4. Wait for a subsequent explicit approval
5. For totals above ₹2,000, record the standard approval and wait for a separate
   high-value approval
6. Call `place_order` with `confirmed: true`

The backend deterministically recognizes exact whole-message approvals and does
not trust Gemini to decide consent. A high-value order requires a distinct
second approval in addition to the standard checkout approval.

The raw MCP confirmation ID is encrypted with Fernet and stored in
`pending_checkouts`. Only a SHA-256 verification hash and sanitized preview JSON
are stored separately. The raw ID is never returned by `/api/chat`, written to
conversation history, or passed to Gemini. On explicit approval, the backend
decrypts the ID, verifies the hash, and passes it to MCP `place_order`.

The agent records an atomic, database-backed claim with a bounded lease before
placement. A lost MCP response leaves that claim reserved until its lease
expires. Recovery retries the same confirmation: if MCP already committed the
order, it returns the existing owner-scoped order linked to that consumed
confirmation; otherwise MCP revalidates the original checkout snapshot before
creating an order. It never creates a second order for the same confirmation.

Missing or invalid encryption keys, corrupted ciphertext, expired previews,
consumed confirmations, cart/address changes, and cross-user previews are
rejected safely.

## Commerce API

All cart and order operations require `Authorization: Bearer <access_token>`.
The authenticated JWT user owns every cart and order operation; client-supplied
user ids are never accepted.

### Restaurants and menus

- `GET /api/restaurants` supports `search`, `city`, `cuisine`, `min_rating`,
  `vegetarian`, `price_min`, `price_max`, `page`, and `page_size`.
- `GET /api/restaurants/{restaurant_id}` returns a restaurant detail.
- `GET /api/restaurants/{restaurant_id}/menu` supports `category` and
  `veg_type` (`veg`, `egg`, or `nonveg`).
- `GET /api/restaurants/{restaurant_id}/menu/{dish_id}` returns one dish and
  verifies that it belongs to the requested restaurant.

The official dataset has no dish description or category field. Dish
`description` is therefore `null`, and `category` filters match the existing
dish name text without creating a replacement field. Dish `available` is derived
from the restaurant's official `is_open` value because the dataset has no
per-dish availability field.
The `city` filter is a case-insensitive partial match so Explore can progressively
search as a user types.

### Cart

- `GET /api/cart`
- `POST /api/cart/items` with `{"dish_id":"D0001","quantity":2}` and optional
  `max_total`
- `PATCH /api/cart/items/{dish_id}` with `{"quantity":3}` and optional
  `max_total`
- `DELETE /api/cart/items/{dish_id}`
- `DELETE /api/cart`

The backend recalculates every subtotal from the current dish price. A cart can
contain items from multiple restaurants; `restaurant_groups` contains each
restaurant's items and subtotal. The flattened `items`, `restaurant_id`, and
`restaurant_name` fields remain available for existing clients. Cart responses
also include item subtotal, fees/taxes, final total, profile budget status, and
any requested cap. The profile budget is a soft guide; `max_total` is a hard
limit enforced before cart mutations.

### Orders

- `POST /api/orders/preview` returns the backend-calculated checkout preview
  and a secure, expiring `confirmation_id`; optional `max_total` is a hard cap.
- `POST /api/orders/confirm` records `standard` or `high_value` approval for an
  owned checkout confirmation.
- `POST /api/orders` requires the preview's `confirmation_id` and
  `confirmed: true`; it clears the cart only after commit.
- `GET /api/orders` lists the authenticated user's orders.
- `GET /api/orders/{order_id}` returns one owned order.
- `GET /api/orders/{order_id}/track` returns the current status.
- `POST /api/orders/{order_id}/cancel` cancels an eligible order.

Order placement rejects missing/expired confirmations, empty carts, closed
restaurants, unavailable dishes, and inconsistent cart contents. Orders above
₹2,000 require standard approval and a second high-value approval. Every
restaurant represented in the cart must be open at checkout. One order is
created for the complete cart, with a combined total and a shared order
lifecycle. Responses include `restaurant_groups`, and each order item stores
its restaurant id/name as well as immutable dish name, price, quantity, and
subtotal snapshots.

Order placement and modification timestamps are stored as UTC and serialized
with an explicit `Z` offset. SQLite removes timezone metadata from stored
`DateTime(timezone=True)` values; application-generated timestamps use UTC, so
naive historical SQLite values are interpreted as UTC on API serialization
without rewriting the stored records. The UI displays `created_at` as the
placement time and formats it in the browser's local timezone.

The REST and MCP preview endpoints use the same persistent, expiring
confirmation workflow described below.

## MCP server

The official MCP Python SDK (`mcp 1.30.0`) exposes a stateless Streamable HTTP
server at `http://127.0.0.1:8000/mcp`. The endpoint is mounted into the existing
FastAPI application and uses the existing JWT signing secret and active-user
lookup.

Start the backend:

```powershell
cd backend
uvicorn app.main:app --reload
```

Create a bearer token through `POST /api/auth/login` or `POST /api/eval/token`.
Send it as `Authorization: Bearer <JWT>` for every MCP request. Missing,
malformed, expired, or inactive-user tokens receive a 401 response.

Local MCP client configuration example:

```json
{
  "mcpServers": {
    "twiggy": {
      "url": "http://127.0.0.1:8000/mcp",
      "headers": {
        "Authorization": "Bearer <JWT>"
      }
    }
  }
}
```

The MCP server currently exposes twelve tools:

- `search_restaurants`
  - `search`, `city`, `cuisine`, `vegetarian`, `min_rating`, `price_min`,
    `price_max`, `page`, `page_size`
- `get_menu`
  - required `restaurant_id`; optional `category`, `veg_type`, `page`,
    `page_size`; results are filtered by the authenticated user's dietary and
    allergen profile
- `add_to_cart`
  - required `dish_id`; optional `quantity` (defaults to 1)
- `remove_from_cart`
  - required `dish_id`
- `set_cart_quantity`
  - required `dish_id` and exact `quantity`; optional `max_total`
- `view_cart`
  - optional `max_total`
- `preview_order`
  - optional `max_total`
  - calculates the current checkout and creates a secure, expiring confirmation
- `confirm_checkout`
  - required `confirmation_id`, `approval_type` (`standard` or `high_value`),
    and `confirmed: true`
- `place_order`
  - required `confirmation_id`
  - required `confirmed: true`
- `track_order`
  - required `order_id`
- `cancel_order`
  - required `order_id`
- `list_orders`
  - no arguments; lists only the authenticated user's orders, newest first

All tool input schemas reject additional properties. The server returns
structured Pydantic results and reuses the existing restaurant, menu, and cart
services. It does not accept `user_id` or frontend-supplied prices. Genie chat
history remains available while navigating between app pages in the same login
session.

MCP cart and checkout tools reuse the same backend profile validation as REST.
Dietary and allergen rejections are returned as readable tool errors; Genie
explains that the rejected dish was not added and can offer a suitable
alternative. Unknown dish classifications are rejected rather than inferred
from dish names.

### MCP checkout confirmation workflow

`preview_order` uses the authenticated user's cart and profile address, recalculates
current dish prices and totals, and returns a cryptographically unpredictable
confirmation ID. The raw ID is returned only to the MCP client. The database
stores only its SHA-256 hash, exact checkout snapshot, ownership, creation and
expiry timestamps, and consumption/invalidation state.

`CONFIRMATION_EXPIRY_MINUTES` controls the preview lifetime and defaults to 10
minutes. `place_order` requires a valid confirmation ID, `confirmed: true`,
and a persisted standard approval recorded by `confirm_checkout`. A generated
preview is not consent; the backend rejects missing or false confirmation
indicators.

Orders above ₹2,000 also require two persisted approvals against that same
confirmation: `standard` first, followed by a distinct `high_value` approval.
The profile budget is shown as a soft guide; an explicit `max_total` is a hard
cap checked before cart mutations, preview approval, and placement.

Before placement, the backend validates confirmation ownership, expiry,
consumption, cart contents, quantities, prices, restaurant status, dish
availability, totals, and profile address. Cart mutations invalidate outstanding
confirmations. Price, address, restaurant, availability, and checkout-total
changes are detected from the stored snapshot.

Confirmation consumption and order creation occur in one database transaction.
A conditional database update consumes the confirmation, and a second concurrent
request cannot consume the same confirmation. If order creation fails, the
transaction rolls back and the confirmation remains reusable.

`track_order` returns the authenticated user's order details and status.
`cancel_order` uses the existing order cancellation rules and rejects
cross-user, delivered, and already cancelled orders.

## Deployment

Set `DATABASE_URL` to a PostgreSQL URL, provide secrets through the deployment
environment, run `python seed_database.py --reset`, and start with:

```sh
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

## Evaluation runner

Run the official intent suite against a running API with a configured Gemini
key. Start the API from `backend/`, then run one of these commands from that
directory:

```powershell
python -m evals.run_eval --slice canonical6
python -m evals.run_eval --slice deduped
python -m evals.run_eval --slice full40
```

`canonical6` selects intent IDs 1–6, `deduped` keeps the first instance of each
normalized prompt, and `full40` runs all official cases. Set `TWIGGY_API_URL`
when the API is not at `http://127.0.0.1:8000`. Reports include actual
responses, MCP traces, confirmation flags, constraint checks, latency, and tool
counts. Gemini-reported token counts are included; estimated cost is computed
only when both `GEMINI_INPUT_COST_PER_MILLION_USD` and
`GEMINI_OUTPUT_COST_PER_MILLION_USD` are configured. Use `--output <path>` to
save the JSON report.

No live evaluation run has been recorded in this repository yet.

## AI usage log

No AI calls have been made by the application yet.

