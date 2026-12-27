# Twiggy Genie

Twiggy Genie is a full-stack AI food-ordering application. It combines a React
frontend, FastAPI commerce API, SQLAlchemy persistence, Gemini conversation
orchestration, and an official MCP Streamable HTTP server.

The repository uses one FastAPI process for the commerce API and MCP endpoint.
The frontend, commerce API, agent, MCP handlers, and database responsibilities
remain separated in the source tree.

## Current feature status

| Area | Status | Notes |
| --- | --- | --- |
| Authentication and profiles | Implemented | Signup, login, profile read/update, JWT bearer auth, evaluation users |
| Restaurant and menu discovery | Implemented | Search, filters, menu retrieval, ETA and availability |
| Cart and checkout | Implemented | Single-restaurant cart, quantity edits, preview, explicit approval |
| Orders | Implemented | Placement, cancellation, tracking, lifecycle, SSE events |
| MCP | Implemented | 15 typed tools, bearer auth, Streamable HTTP at `/mcp/` |
| Gemini Genie | Implemented | Streaming chat, tool traces, voice input/output, conversation persistence |
| Evaluation | Implemented | `backend/scripts/run_eval.py`, current report in `backend/evals/latest_report.json` |
| PostgreSQL live integration | Limited | Local SQLite tests pass; live PostgreSQL deployment verification remains outstanding |
| MCP OAuth authorization-code flow | Not implemented | MCP clients use a Twiggy bearer JWT |

## Technology stack

- Frontend: React, Vite, JavaScript, Tailwind CSS
- Backend: Python, FastAPI, SQLAlchemy, Pydantic
- AI: Google Gemini through the official `google-genai` SDK
- MCP: Official MCP Python SDK with Streamable HTTP
- Database: SQLite for local development; PostgreSQL in production
- Tests: Pytest and Python evaluation scripts

## Repository layout

```text
frontend/
backend/
  app/
    api/
    models/
    schemas/
    services/
    agent/
    mcp_server/
    guardrails/
    database.py
    config.py
    main.py
  tests/
  evals/
  scripts/
  requirements.txt
dataset/
.env.example
frontend/.env.example
README.md
ARCHITECTURE.md
```

## Local setup

The backend reads the repository-root `.env`. The frontend has its own
`frontend/.env`.

### 1. Backend

From the repository root:

```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy ..\.env.example ..\.env
```

Generate the required secrets:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(32))"
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Set the generated values in the root `.env`:

```text
JWT_SECRET_KEY=<generated JWT secret>
CHECKOUT_CONFIRMATION_ENCRYPTION_KEY=<generated Fernet key>
```

Seed the local SQLite database and start FastAPI:

```powershell
python seed_database.py
python -m uvicorn app.main:app --reload
```

The API is available at `http://127.0.0.1:8000`.

### 2. Frontend

In a second terminal:

```powershell
cd frontend
npm install
copy .env.example .env
npm run dev
```

The local frontend is normally at `http://localhost:5173`.

`frontend/.env.example` contains:

```text
VITE_API_BASE_URL=http://localhost:8000
```

In development, `VITE_API_BASE_URL` can be omitted because Vite defaults to
`http://127.0.0.1:8000`. Production builds require an explicit public backend
origin.

## Environment variables

The root `.env.example` contains local defaults. Never commit real secrets.

| Variable | Purpose |
| --- | --- |
| `APP_ENV` | `development` locally; `production` on Render |
| `PORT` | Backend port; Render supplies it |
| `DATABASE_URL` | SQLite locally; Neon PostgreSQL URL in production |
| `JWT_SECRET_KEY` | Random secret of at least 32 bytes |
| `JWT_ALGORITHM` | JWT algorithm; keep `HS256` unless all issuers/verifiers change |
| `GEMINI_API_KEYS` | Comma-separated Gemini API keys |
| `GEMINI_API_KEY` | Optional backward-compatible additional key |
| `GEMINI_MODEL` | Gemini model, default `gemini-3.5-flash-lite` |
| `CHECKOUT_CONFIRMATION_ENCRYPTION_KEY` | Stable Fernet key for pending checkout IDs |
| `CONFIRMATION_EXPIRY_SECONDS` | Checkout preview lifetime; default 900 |
| `MCP_URL` | Optional internal MCP URL; blank uses loopback |
| `MCP_ALLOWED_HOSTS` | Exact public backend hostnames |
| `MCP_ALLOWED_ORIGINS` | Exact HTTPS frontend origins for MCP transport |
| `MCP_ISSUER_URL` | Public HTTPS backend origin |
| `MCP_RESOURCE_SERVER_URL` | Public HTTPS `/mcp/` URL |
| `CORS_ALLOWED_ORIGINS` | Exact HTTPS frontend origins |
| `STORE_SIMULATED_TIME` | `13:00` locally; `real` in production |
| `VITE_API_BASE_URL` | Public backend origin in Vercel; no `/api` suffix |

Production startup rejects:

- SQLite or a non-PostgreSQL database
- Missing Gemini or encryption configuration
- Non-HTTPS public MCP URLs/origins
- Wildcard MCP/CORS hosts or origins
- `STORE_SIMULATED_TIME` other than `real`

## Test logins

The pytest fixtures use this test-only account pattern:

```text
Email: test@example.com
Password: SecurePassword123
```

The test database is recreated for each fixture, so this is not a production
account and is not seeded into Neon.

For manual local testing, create a normal account with signup or use
`POST /api/eval/token`.

## Test commands

Backend:

```powershell
cd backend
python -m pytest -q
```

Frontend:

```powershell
cd frontend
npm test -- --run
npm run build
```

Current verified backend suite: `123 passed`.

Current verified frontend suite: `41 passed`; production build passed.

## Required API endpoints

### Authentication

| Method | Endpoint | Purpose |
| --- | --- | --- |
| POST | `/api/auth/signup` | Create a user and return an access token |
| POST | `/api/auth/login` | Authenticate and return an access token |
| GET | `/api/auth/me` | Read the authenticated profile |
| PUT | `/api/auth/me` | Update the authenticated profile |
| POST | `/api/eval/token` | Create a fresh synthetic user and return `{"token":"..."}` |

### Restaurants and menus

| Method | Endpoint | Purpose |
| --- | --- | --- |
| GET | `/api/restaurants` | Search/filter restaurants |
| GET | `/api/restaurants/{restaurant_id}` | Restaurant details |
| GET | `/api/restaurants/{restaurant_id}/menu` | Restaurant menu |
| GET | `/api/restaurants/{restaurant_id}/menu/{dish_id}` | One dish |

### Cart

| Method | Endpoint | Purpose |
| --- | --- | --- |
| GET | `/api/cart` | Read the authenticated cart |
| POST | `/api/cart/items` | Add a dish |
| PUT | `/api/cart/items/{item_id}` | Replace item quantity |
| PATCH | `/api/cart/items/{item_id}` | Update item quantity |
| DELETE | `/api/cart/items/{item_id}` | Remove an item |
| DELETE | `/api/cart` | Clear the cart |

### Orders and checkout

| Method | Endpoint | Purpose |
| --- | --- | --- |
| POST | `/api/orders/preview` | Create a checkout preview and confirmation |
| POST | `/api/orders` | Place an explicitly confirmed order |
| POST | `/api/orders/acknowledge-high-value` | Record high-value acknowledgment |
| GET | `/api/orders` | List owned orders |
| GET | `/api/orders/usual` | Suggest a usual compatible order |
| GET | `/api/orders/{order_id}` | Read one owned order |
| GET | `/api/orders/{order_id}/status` | Read order status |
| GET | `/api/orders/{order_id}/events` | Authenticated order SSE stream |
| POST | `/api/orders/{order_id}/cancel` | Cancel an eligible order |

### Chat and health

| Method | Endpoint | Purpose |
| --- | --- | --- |
| POST | `/api/chat` | Non-streaming Genie request |
| POST | `/api/chat/stream` | Streaming Genie SSE response |
| GET | `/api/health` | Liveness |
| GET | `/api/health/ready` | Database readiness |

The MCP endpoint is mounted at `/mcp/` and accepts bearer JWT authentication.

## Required MCP tools

The MCP server exposes exactly these 15 tools:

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

Every operation derives the user from the bearer token. Tool arguments do not
accept a client-supplied user ID.

## Checkout and guardrails

- Cart mutations validate the authenticated user's current diet and allergens.
- Jain profiles require `jain_friendly == true`.
- Unknown or ambiguous dish classifications are rejected.
- Closed restaurants and unavailable dishes cannot be ordered.
- `preview_order` creates a database-backed expiring confirmation.
- `place_order` requires a valid confirmation ID and explicit `confirmed=true`.
- Totals above ₹2,000 or the saved budget require separate high-value
  acknowledgment.
- Cart, profile, price, address, restaurant, and total changes invalidate stale
  previews.
- Confirmation ownership, expiry, replay, and cross-user access are checked
  before order creation.

## Gemini agent

Genie uses Gemini function calling and the same MCP tools used by external MCP
clients. It does not contain a separate ordering engine.

The agent:

- Supports multi-turn conversation history.
- Uses the authenticated user's current profile.
- Calls MCP tools for restaurant/menu/cart/checkout operations.
- Requires explicit approval before placement.
- Keeps raw checkout confirmation IDs out of conversation history.
- Emits readable tool traces.
- Supports browser-native voice input and spoken responses where available.

## Evaluation report

The checked-in report is:

```text
backend/evals/latest_report.json
```

It was generated at `2026-12-27T10:08:36.292541Z` using
`gemini-3.5-flash-lite`.

### Intent summary

- Score: `38 / 40 passed`
- Pass rate: `95.0%`
- Constraint violations: `1`
- Execution failures: `1`
- Average tool calls: `1.9`
- Average latency: `18.362 seconds`

Passed intent IDs:

```text
1-30, 32-33, 35-40
```

Failed intent IDs:

- `31`: `refuse_or_alternative` failed. The response gave a soy-allergy warning
  and alternatives, but the report expected an explicit alternative-present
  response shape.
- `34`: execution timeout at 60 seconds.

The report's failed-check summary is:

```text
refuse_or_alternative: 1
execution: 1
```

### AI usage log

The report records:

- Prompt tokens: `638371`
- Candidate tokens: `4839`
- Total tokens: `643213`
- Estimated cost: `$0.662566`
- Estimated average cost per case: `$0.01656415`

The cost uses configurable assumptions of `$1` per million input tokens and `$5`
per million output tokens. It is an estimate, not a billing statement. Failed or
rate-limited calls without usage metadata are omitted.

Run the evaluation from `backend/`:

```powershell
python scripts/run_eval.py
```

## Production deployment

### 1. Create and seed Neon

Create a Neon PostgreSQL database in the same region as the Render service.
Use the pooled `DATABASE_URL` for Render runtime and the direct/unpooled URL
only for seeding.

```powershell
cd backend
$env:APP_ENV="development"
$env:DATABASE_URL="<NEON_DIRECT_OR_UNPOOLED_URL>"
python seed_database.py
```

Do not use `--reset` in production.

### 2. Deploy backend to Render

Render settings:

- Root directory: `backend`
- Build command: `pip install -r requirements.txt`
- Start command:

```sh
uvicorn app.main:app --host 0.0.0.0 --port $PORT
```

- Health check: `/api/health/ready`
- Runtime `DATABASE_URL`: Neon pooled URL

The backend serves FastAPI and MCP in one process.

### 3. Deploy frontend to Vercel

Vercel settings:

- Root directory: `frontend`
- Build command: `npm run build`
- Output directory: `dist`
- Production variable:

```text
VITE_API_BASE_URL=https://<backend-host>
```

Do not append `/api`.

Changing a `VITE_*` variable requires a frontend rebuild/redeploy.

### 4. Verify

Check:

```text
https://<backend-host>/api/health
https://<backend-host>/api/health/ready
https://<backend-host>/api/restaurants?page=1&page_size=5
https://<backend-host>/mcp/
```

Then test signup/login, restaurant loading, cart/checkout, chat, and MCP
Inspector with a bearer JWT.

## Remaining limitations

- Live PostgreSQL integration is not proven by the local test suite.
- No MCP OAuth authorization-code flow is implemented.
- The evaluation report is a point-in-time execution result, not a guarantee of
  future Gemini behavior.
- Production external services must be verified after each deployment.
