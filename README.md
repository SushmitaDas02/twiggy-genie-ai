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
- Restaurant discovery and menu filtering
- Authenticated carts, checkout previews, orders, and simulated lifecycle tracking
- City-defaulted user coordinates and distance/preparation-based delivery ETA
- Deterministic diet/allergen cart guardrails and high-value checkout acknowledgment
- Typed authenticated MCP tools for discovery, menus, cart edits, checkout, order
  tracking, and safe usual-order suggestions
- Gemini-powered streaming chat with live tool traces, voice input/output, and
  persisted, user-owned conversations

## Technology stack

- React, Vite, JavaScript, Tailwind CSS
- Python, FastAPI, SQLAlchemy, Pydantic
- Google Gemini via `google-genai` (model selected with `GEMINI_MODEL`)
- Official MCP Python SDK with streamable HTTP
- SQLite locally and PostgreSQL in production
- Pytest and Python evaluation scripts

## Local setup

Use two terminals. The backend reads the repository-root `.env`.

```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy ..\.env.example ..\.env
```

Set `JWT_SECRET_KEY` in `.env` to a generated value of at least 32 bytes. For
Genie checkout previews, also set a persistent Fernet key as
`CHECKOUT_CONFIRMATION_ENCRYPTION_KEY`:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(32))"
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Copy the generated values into `.env`; do not commit them. Seed an empty local
database once, then start the API:

```powershell
python seed_database.py
uvicorn app.main:app --reload
```

In a second terminal:

```powershell
cd frontend
npm install
copy .env.example .env
npm run dev
```

The local Vite origin is `http://localhost:5173`, the API is
`http://localhost:8000`, and MCP is `http://localhost:8000/mcp/`. MCP and CORS
development allowlists are exact localhost origins/hosts derived from `PORT`;
they are not wildcard entries. `VITE_API_BASE_URL` defaults locally and must be
set explicitly for production builds.

## Environment variables

The root `.env.example` contains local defaults and every setting the app uses.
The deployment platform must provide the production values directly; do not
copy real secrets into the repository.

| Variable | Production value / purpose |
| --- | --- |
| `APP_ENV` | `production`; enables strict startup validation. |
| `PORT` | Supplied by Render; Uvicorn binds to this port. |
| `DATABASE_URL` | Neon PostgreSQL URL. The app selects psycopg v3 and adds `sslmode=require` if none is present. |
| `JWT_SECRET_KEY` | Secret, random value of at least 32 bytes. |
| `JWT_ALGORITHM` | Keep `HS256` unless token issuance and all verifiers are changed together. |
| `GEMINI_API_KEYS` | Secret comma-separated Gemini keys; `GEMINI_API_KEY` remains a backward-compatible optional key. |
| `GEMINI_MODEL` | Defaults to `gemini-3.5-flash-lite`. |
| `CHECKOUT_CONFIRMATION_ENCRYPTION_KEY` | Secret Fernet key; keep stable and back it up with the database. |
| `CONFIRMATION_EXPIRY_SECONDS` | Preview lifetime; defaults to `900`. |
| `MCP_URL` | Optional internal MCP URL. Blank uses `http://127.0.0.1:$PORT/mcp/` within the same Render process. |
| `MCP_ALLOWED_HOSTS` | Comma-separated exact public backend hostnames; include the Render hostname and any custom backend domain. |
| `MCP_ALLOWED_ORIGINS` | Explicit HTTPS origins permitted by MCP transport security (normally the deployed frontend origin). |
| `MCP_ISSUER_URL` | Public HTTPS backend origin advertised by MCP protected-resource metadata. |
| `MCP_RESOURCE_SERVER_URL` | Public HTTPS MCP URL, e.g. `https://<backend-host>/mcp/`. |
| `CORS_ALLOWED_ORIGINS` | Explicit HTTPS frontend origins; add each Vercel/custom frontend domain. |
| `STORE_SIMULATED_TIME` | Must be `real` in production; development defaults to deterministic `13:00` IST. |
| `VITE_API_BASE_URL` | Public Render API origin, e.g. `https://<backend-host>`; configure as a Vercel build environment variable. |

Production startup rejects missing Gemini/encryption configuration, SQLite or
non-psycopg databases, non-HTTPS public MCP URLs/origins, wildcard hosts/origins,
and non-real simulated store time. MCP itself stays mounted in the FastAPI
process; no separate MCP service is needed. The MCP SDK advertises the configured
public resource URLs while Genie uses the internal loopback URL to avoid a
public network round-trip.

## Database seeding

The seeder reads the official JSON dataset preserved in `dataset/`:

```powershell
cd backend
python seed_database.py
```

The seeding is reproducible and retains the official ids, including `R001` and
`D0001`. The default command refuses to overwrite a populated database. Use
`--reset` only for disposable local data; never use it against production.

## Test instructions

```powershell
cd backend
pytest -q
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

All fields are optional. Defaults are `diet="veg"`, `allergens=[]`,
`city="Bengaluru"`, and `budget=2000`; explicit `null` city/budget values use
the same defaults because persisted profiles require both values. The endpoint
creates a new, distinct user for every request and returns exactly
`{"token":"JWT_ACCESS_TOKEN"}`. This standard access token works with authenticated
API, chat, and MCP operations. The generated user has no public signup credentials.

## MCP client configuration

The official MCP SDK server is mounted in FastAPI at `/mcp/`. The endpoint requires
`Authorization: Bearer <JWT_ACCESS_TOKEN>` and resolves the active user from the
existing JWT subject. Missing, malformed, expired, or inactive-user credentials
are rejected.

Start the server locally:

```powershell
cd backend
$env:JWT_SECRET_KEY="replace-with-at-least-32-random-bytes"
python -m uvicorn app.main:app --reload
```

Connect an MCP client to `http://127.0.0.1:8000/mcp/` with the access token from
signup, login, or `/api/eval/token`.

Available MCP tools (all expose typed input and output schemas):

- `search_restaurants`: search and filter restaurants.
- `get_menu`: retrieve a restaurant menu and dish dietary details.
- `add_to_cart`: add a dish to the current user's cart.
- `update_cart_item`, `remove_cart_item`, and `clear_cart`: safely edit the user's
  single-restaurant cart.
- `view_cart`: view the current user's cart.
- `preview_order`: calculate and persist an expiring checkout preview.
- `acknowledge_high_value_order`: separately acknowledge a high-value checkout warning.
- `place_order`: place an order only with the returned confirmation ID and `confirmed=true`.
- `track_order`: retrieve an owned order and its status.
- `cancel_order`: cancel an eligible owned order.
- `list_orders`: list orders owned by the authenticated user.
- `get_usual_orders`: suggest a compatible dish from the user's order history.

Restaurant and menu discovery expose availability and an ETA derived from dish
preparation time, Haversine distance from the user's saved coordinates (or city
center), and a delivery buffer. `max_eta` is supported by REST and MCP search.
Coordinates default for Bengaluru, Mumbai, Delhi, Chennai, Hyderabad, and Pune.
The configurable `STORE_SIMULATED_TIME` defaults to `13:00` India time for
deterministic store-hours checks in tests/evaluations; set it to `real` to use
the current India local time. Overnight opening-hour ranges are supported.

Checkout previews are persistent database confirmations and expire after
`CONFIRMATION_EXPIRY_SECONDS` (15 minutes by default). The raw confirmation ID
is returned once to the preview caller (REST or MCP); only a SHA-256 hash is stored. `place_order`
requires explicit `confirmed=true` and a valid, unconsumed, unexpired preview.
If the total exceeds ₹2,000 or the user's saved budget, the preview also requires a
separate acknowledgment through `acknowledge_high_value_order` before the user can
confirm placement. The user must then separately approve the same preview through
`place_order`. The REST API exposes the equivalent
`POST /api/orders/acknowledge-high-value` step. Cart, price, restaurant, address,
and total changes invalidate stale previews; changes to the saved budget that
alter the preview warning or high-value requirement also invalidate it.
Local concurrency and replay protection are verified against SQLite. Live PostgreSQL integration testing remains outstanding for production deployment verification.

Set `CHECKOUT_CONFIRMATION_ENCRYPTION_KEY` to a Fernet key generated with:

```powershell
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

The key must remain server-side and stable across application restarts. Do not reuse
the JWT or Gemini keys. Keep it in the deployment secret manager and back up the key
with its database. Legacy `pending_checkouts` rows containing plaintext
`confirmation_id` in preview JSON are not interpreted as encrypted and are invalidated
rather than accepted. Pending previews created with this implementation store the
encrypted ID separately and store a sanitized preview JSON for chat/Gemini.
Key rotation requires re-encrypting existing pending rows before changing the key;
otherwise pending placements fail safely because encrypted IDs cannot be decrypted.

At startup, PostgreSQL also runs an idempotent compatibility migration that adds
`pending_checkouts.encrypted_confirmation_id` if the table exists and the column is
missing. It invalidates legacy rows whose JSON preview still contains
`confirmation_id`. It does not delete users, restaurants, dishes, carts, orders,
conversations, or unrelated pending-checkout records. No live PostgreSQL server
was available in the test environment, so PostgreSQL migration coverage is
simulated and structural rather than a live database integration test.

## Gemini chat API

Configure `GEMINI_API_KEYS` (comma-separated), `GEMINI_MODEL`, and `MCP_URL`
before using the agent. The optional `GEMINI_API_KEY` remains supported as a
backwards-compatible additional key.
`GEMINI_MODEL` defaults to `gemini-3.5-flash-lite`. If `MCP_URL` is blank, the
agent derives its same-process URL from `PORT` as
`http://127.0.0.1:<PORT>/mcp/`.

Send an authenticated request:

```json
POST /api/chat
Authorization: Bearer <JWT_ACCESS_TOKEN>
{
  "conversation_id": null,
  "message": "Find vegetarian restaurants in Bengaluru"
}
```

The response contains `conversation_id`, assistant `response`, and optional
`confirmation_required`, `preview`, `cart`, `cart_action`, `order`, `orders`,
`tool_trace`, and (when `X-Eval-Trace: true`) Gemini `usage_metadata` fields.

The streaming endpoint, `POST /api/chat/stream`, emits `text`, `tool_call`,
`tool_result`, and `meta` server-sent events. The React chat displays a
collapsible tool trace, offers browser-native speech recognition and spoken
replies where supported, and keeps a meal-time suggestion and safe usual-order
shortcut on Home. Order detail tracking also listens to authenticated status
events at `/api/orders/{order_id}/events` and continues polling as a fallback.

The agent uses the existing authenticated MCP endpoint and forwards the caller's
bearer token. Conversations and pending previews are stored by user and
conversation ID. A pending preview is only placed after a later explicit
approval referring to that preview; ambiguous language and `maybe later` do not
place the order. High-value previews require a distinct natural-language
acknowledgment first, followed by a separate order approval.
Gemini HTTP 429 and `RESOURCE_EXHAUSTED` responses are retried up to three times
with 5-, 10-, and 20-second backoffs.

## Production deployment: Vercel + Render + Neon

This deployment keeps the existing architecture: one Vercel static frontend and
one Render FastAPI process that also serves MCP. Neon supplies PostgreSQL. No
Docker, separate MCP service, or reverse proxy is required for this setup.

### 1. Create and seed Neon

Create a Neon PostgreSQL database and keep its connection URL private. Set it as
Render's `DATABASE_URL`; the backend converts `postgresql://` to
`postgresql+psycopg://` and requires TLS with `sslmode=require` when the URL
doesn't already specify an SSL mode. Run `python seed_database.py` once from a
backend environment configured with that same URL. It refuses to overwrite
existing restaurants; do not use `--reset` in production. Startup creates
missing tables and applies the existing compatibility migration; it does not
reset the database.

### 2. Deploy the backend and integrated MCP endpoint to Render

Create one Render web service from the repository with root directory `backend`,
build command `pip install -r requirements.txt`, and start command:

```sh
uvicorn app.main:app --host 0.0.0.0 --port $PORT
```

Configure the production variables from the table above. At minimum, set
`APP_ENV=production`, the Neon `DATABASE_URL`, `JWT_SECRET_KEY`,
`GEMINI_API_KEYS`, `CHECKOUT_CONFIRMATION_ENCRYPTION_KEY`, and the HTTPS MCP
URLs/host/origin lists for the Render and Vercel domains. Leave `MCP_URL` blank
to use an internal loopback connection; `PORT` is supplied by Render. Set
`STORE_SIMULATED_TIME=real`. Configure Render's health check path as
`/api/health/ready`; `/api/health` remains a liveness-only endpoint.

The MCP endpoint is served by this same process at
`https://<backend-host>/mcp/` using Streamable HTTP. Public host validation is
an exact allowlist (including the Render hostname), and production MCP/CORS
origins must be explicit HTTPS origins. The existing bearer-token verifier still
checks JWT signature, expiry, access-token type, and active user status; MCP
tools derive user identity from the token subject. The app's JWTs do not contain
an MCP resource/audience claim, so SDK resource matching remains disabled for
compatibility. MCP clients must be given a token obtained from Twiggy; this
project does not implement an OAuth authorization-code login flow.

### 3. Deploy the frontend to Vercel

Create a Vercel project with root directory `frontend`, build command
`npm run build`, and output directory `dist`. Set the Vercel build environment
variable `VITE_API_BASE_URL=https://<backend-host>` (no `/api` suffix), then
deploy. `VITE_` variables are public; never put server secrets there. Add the
exact Vercel deployment and custom frontend origins to both Render's
`CORS_ALLOWED_ORIGINS` and `MCP_ALLOWED_ORIGINS`. If using Vercel preview URLs,
add each allowed preview origin explicitly rather than using a wildcard.

### 4. Verify the deployment

1. Check `https://<backend-host>/api/health` and `/api/health/ready`.
2. Load the Vercel app and complete signup/login; confirm profile and restaurant
   requests reach Render.
3. Obtain an evaluator-compatible token with `POST
   https://<backend-host>/api/eval/token` and a JSON body such as
   `{"diet":"veg","allergens":[],"city":"Vijayawada","budget":500}`. It returns
   `{"token":"..."}` without signup/login and creates a fresh user for each valid
   request.
4. In MCP Inspector, select Streamable HTTP, connect to
   `https://<backend-host>/mcp/`, and provide
   `Authorization: Bearer <JWT_ACCESS_TOKEN>`. Discover tools, then exercise
   restaurant/menu search, cart edits, preview, approval/place, and tracking.
   The evaluator token can be used to discover tools; use a supported seeded
   restaurant city for commerce checks.
5. Test a browser CORS preflight from the configured Vercel origin and verify
   authenticated chat SSE and order-event SSE.

Production PostgreSQL connectivity and Render/Vercel behavior must be verified
after deployment; local tests cannot prove the external services are reachable.

## Actual evaluation results

- Score: **38 / 40 passed**.
- Pass rate: **95.0%**.
- Constraint violations: 1 ({'refuse_or_alternative': 1}).
- Passed intent IDs: 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 32, 33, 35, 36, 37, 38, 39, 40.
- Failed intent IDs: 31, 34.
- Average tool calls: 1.9.
- Average latency: 18.362 seconds.
- Prompt/candidate/total tokens: 638371/4839/643213.
- Estimated Gemini cost: $0.66256600 total; $0.01656415 per case (input $1.0/M, output $5.0/M).

Run from `backend/` with `python scripts/run_eval.py`. The harness uses a 60-second per-intent timeout and defaults to a 6-second delay between intents; configure the delay with `EVAL_PACING_DELAY_SECONDS` or `--pacing-delay`.
- Full per-intent diagnostics: `backend/evals/latest_report.json`.

## AI usage log

The evaluation runner records Gemini prompt, candidate, and total token usage
when returned by the API. Its USD estimate uses configurable conservative
input/output rates (`EVAL_INPUT_USD_PER_1M` and `EVAL_OUTPUT_USD_PER_1M`, or
`--input-usd-per-million` / `--output-usd-per-million`); defaults are $1 and $5
per million tokens respectively and are assumptions, not a billing statement.
Only successful API responses that include usage metadata are costed, so
rate-limited requests without usage metadata may be omitted.

### Connect an external MCP client

Start the backend and obtain an access token from signup/login or
`POST /api/eval/token`. Configure the client for **Streamable HTTP** at
`http://127.0.0.1:8000/mcp/` locally (or the configured public HTTPS URL in
production) and send the HTTP header
`Authorization: Bearer <JWT_ACCESS_TOKEN>`.

- **Claude Desktop / Claude clients:** Add a remote Streamable HTTP MCP server
  using that URL and configure the bearer token as an Authorization header in
  the client’s server authentication settings.
- **Cursor:** Add the server as an HTTP MCP server in Cursor’s MCP settings (or
  `.cursor/mcp.json` where supported), using the same URL and Authorization
  header.
- **MCP Inspector:** Select Streamable HTTP, connect to the URL, and provide the
  Authorization bearer header in the Inspector connection settings.

Tokens identify the active Twiggy user. Never put a real production token in a
shared repository or commit it to client configuration.

