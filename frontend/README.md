# Twiggy Genie web client

The client uses React, Vite, JavaScript, and Tailwind CSS. Its screens call the
existing FastAPI endpoints; it does not duplicate commerce or checkout rules.

## Run locally

Start the backend first, then from this directory:

```powershell
npm install
copy .env.example .env
npm run dev
```

`VITE_API_BASE_URL` is optional in development and defaults to
`http://127.0.0.1:8000`. Vite proxies `/api` requests there; if the backend is
offline, the UI remains mounted and displays the relevant API error state.
Production builds require an explicit `VITE_API_BASE_URL`; set it to the public
Render backend origin in Vercel's project environment. Set it in `.env` to use
a different backend origin during development. To run the client tests and
production build:

```powershell
npm test
npm run build
```

For deployment, host the SPA on Vercel and the FastAPI API (including its MCP
endpoint) on Render. Configure the backend's `CORS_ALLOWED_ORIGINS` with the
exact Vercel origin. `VITE_` variables are public build-time values; never place
Gemini keys, JWT signing secrets, or other credentials in them.

## App screens and API integration

- **Explore:** `GET /api/restaurants`, restaurant detail, and menu endpoints.
  City input remains user-controlled, and search is debounced for 300 ms; city
  matching is case-insensitive and partial.
- **Account:** `POST /api/auth/signup`, `POST /api/auth/login`, and
  `GET`/`PUT /api/auth/me`. The bearer token is held in browser session storage.
- **Cart:** authenticated `/api/cart` operations. One cart can contain multiple
  restaurants and renders restaurant groups with backend-calculated subtotals.
- **Checkout:** `POST /api/orders/preview`, followed by a separate deliberate
  place-order button and `POST /api/orders`. The whole cart becomes one order;
  the preview shows each restaurant's items/subtotal and the combined total.
  The preview is discarded if the user changes the delivery address or cart.
- **Genie:** authenticated `POST /api/chat/stream`. The browser sends the JWT
  in the `Authorization` header using Fetch and a `ReadableStream`; native
  `EventSource` is not used because it cannot set that header.
- **Orders:** list, owned order details, status refresh, and cancellation via
  `/api/orders` endpoints. One shared order status covers all restaurant groups;
  status is the latest server value, with no live GPS or simulated client-side
  status progression.
- **Profile:** saved identity, delivery address, food preference, allergens,
  and default budget.

## Genie SSE format

The endpoint accepts the same JSON request as `POST /api/chat`:

```json
{
  "conversation_id": null,
  "message": "Find a vegetarian dinner nearby"
}
```

Each event is `event: <name>`, then `data: <JSON>`, followed by a blank line.
The client processes frames incrementally, including frames split across
network chunks.

| Event | Data shape | Client behavior |
| --- | --- | --- |
| `message_start` | `{"conversation_id":"..."}` | Associates this turn with the user's conversation. |
| `assistant_delta` | `{"text":"..."}` | Appends actual incremental assistant text. |
| `tool_call` | `{"sequence":1,"tool_name":"get_menu","arguments":{...}}` | Shows an in-progress activity entry before tool execution. |
| `tool_result` | `{"trace":{...}}` | Updates the entry with execution status and safe summary. |
| `checkout_preview` | `{"preview":{...}}` | Displays backend totals; no order is submitted. |
| `message_complete` | `ChatResponse` JSON | Finalizes the text and trace list and shows an explicit approval button when required. |
| `error` | `{"code":"...","message":"..."}` | Displays a generic, sanitized failure. |

Tool trace entries include `sequence`, `tool_name`, redacted `arguments`,
`status` (`success`, `tool_error`, or `transport_error`), optional
`result_summary`/`error`, and `duration_ms`. They describe actual MCP attempts,
not Gemini's unexecuted proposals. The UI presents traces as expandable,
read-only activity items; they are not executable input. Authorization data
and raw checkout confirmation IDs are not displayed.

For Genie checkout, the backend—not the browser—enforces the exact whole-message
approval allowlist. The preview card's explicit button sends the supported
`Confirm order` message; streamed assistant text alone never triggers order
placement. If the user types an approval phrase, the same backend rule still
applies. The raw MCP confirmation ID is never stored in frontend state.

## Tests

Vitest covers chunked SSE parsing, bearer forwarding, cancellation, sensitive
field/string redaction in public events, the Genie preview/approval/trace
interaction, explicit cart preview-then-place, profile updates, and order
cancellation. Tests mock the network boundary; they do not replace backend
integration or production browser testing.
