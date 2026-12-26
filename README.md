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
- Authenticated cart add, update, remove, view, and clear operations
- Backend-calculated checkout preview and order placement
- Order listing, detail, tracking, cancellation, and lifecycle transitions
- Order-item price snapshots and cart clearing after successful placement
- Authenticated MCP Streamable HTTP server at `/mcp`
- MCP tools for restaurant search, menu retrieval, cart, checkout preview,
  confirmed order placement, tracking, and cancellation
- Gemini-powered authenticated chat agent using only MCP tools
- Persisted, user-owned conversations and message history
- Deterministic explicit checkout approval with encrypted pending confirmation IDs

## Remaining project work

- The repository does not yet contain a usable Genie web interface. The
  `frontend/` directory is only a placeholder; the React/Vite/Tailwind client
  remains outstanding.
- Competition evaluation reporting remains outstanding.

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

## Environment variables

See `.env.example`. Never commit real API keys or secrets.

Agent settings:

- `GEMINI_API_KEY`: required for live Gemini calls; regular tests use mocks.
- `GEMINI_MODEL`: Gemini model name, default `gemini-2.5-flash`.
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
  "cart": null,
  "order": null,
  "pending_confirmation_expires_at": null,
  "tool_traces": []
}
```

Conversation history is stored per authenticated user. A client cannot read or
continue another user's conversation. A new conversation starts with empty
history and no pending checkout.

The agent uses the official `google-genai` SDK and discovers the eight MCP tools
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
as executable arguments. The frontend is not implemented in this repository.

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
5. Call `place_order` with `confirmed: true`

The backend deterministically recognizes only exact whole-message approvals:
"Yes, place my order", "Confirm order", or "Place my order". It does not trust
Gemini to decide consent.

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

### Cart

- `GET /api/cart`
- `POST /api/cart/items` with `{"dish_id":"D0001","quantity":2}`
- `PATCH /api/cart/items/{dish_id}` with `{"quantity":3}`
- `DELETE /api/cart/items/{dish_id}`
- `DELETE /api/cart`

The backend recalculates every subtotal from the current dish price. A cart
cannot mix restaurants, and quantities must be positive.

### Orders

- `POST /api/orders/preview` returns the backend-calculated checkout preview.
- `POST /api/orders` creates an order and clears the cart only after commit.
- `GET /api/orders` lists the authenticated user's orders.
- `GET /api/orders/{order_id}` returns one owned order.
- `GET /api/orders/{order_id}/track` returns the current status.
- `POST /api/orders/{order_id}/cancel` cancels an eligible order.

Order placement rejects empty carts, closed restaurants, unavailable dishes,
and inconsistent cart contents. Order items store name, price, quantity, and
subtotal snapshots.

The commerce API preview is intentionally basic and does not create a
confirmation ID. The MCP `preview_order` tool adds the persistent, expiring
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

The MCP server currently exposes exactly eight tools:

- `search_restaurants`
  - `search`, `city`, `cuisine`, `vegetarian`, `min_rating`, `price_min`,
    `price_max`, `page`, `page_size`
- `get_menu`
  - required `restaurant_id`; optional `category`, `veg_type`, `page`,
    `page_size`
- `add_to_cart`
  - required `dish_id`, `quantity`
- `view_cart`
  - no arguments
- `preview_order`
  - no arguments
  - calculates the current checkout and creates a secure, expiring confirmation
- `place_order`
  - required `confirmation_id`
  - required `confirmed: true`
- `track_order`
  - required `order_id`
- `cancel_order`
  - required `order_id`

All tool input schemas reject additional properties. The server returns
structured Pydantic results and reuses the existing restaurant, menu, and cart
services. It does not accept `user_id` or frontend-supplied prices.

Current dietary limitation: user profiles support `veg`, `nonveg`, `jain`, and
`eggetarian`. The official dish dataset uses `veg_type` (`veg`, `egg`, `nonveg`)
and `jain_friendly`. The current MCP cart tools do not yet enforce dietary or
allergen restrictions. `add_to_cart` validates dish existence, availability,
quantity, and the single-restaurant rule, but it does not compare a dish against
the authenticated user's diet, allergens, or Jain preference. Do not treat
dietary safety as implemented until backend guardrails are added and tested.

### MCP checkout confirmation workflow

`preview_order` uses the authenticated user's cart and profile address, recalculates
current dish prices and totals, and returns a cryptographically unpredictable
confirmation ID. The raw ID is returned only to the MCP client. The database
stores only its SHA-256 hash, exact checkout snapshot, ownership, creation and
expiry timestamps, and consumption/invalidation state.

`CONFIRMATION_EXPIRY_MINUTES` controls the preview lifetime and defaults to 10
minutes. `place_order` requires both a valid confirmation ID and
`confirmed: true`. A generated preview is not consent; the backend rejects
missing or false confirmation indicators.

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

## Actual evaluation results

No evaluation has been run yet.

## AI usage log

No AI calls have been made by the application yet.

