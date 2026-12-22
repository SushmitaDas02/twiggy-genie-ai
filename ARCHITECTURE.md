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

Cart, order, and confirmation entities will be implemented in later phases.

## API communication

The frontend calls FastAPI over HTTP/JSON. Genie and external MCP clients call
the same commerce services through MCP tool handlers.

## MCP tool flow

Each tool will resolve the authenticated user, validate inputs, run guardrails,
perform database mutations only when allowed, and return a typed Pydantic result.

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

Preview will create a short-lived, signed or database-backed confirmation id.
Placement must validate ownership, expiry, restaurant, cart contents, and total
before creating an order.

## Guardrail implementation

The backend will enforce diet compatibility, allergen exclusions, Jain rules,
closed restaurants, order totals, confirmation ownership/expiry, and cross-user
access independently of model instructions.

## Technical trade-offs

- SQLite enables a zero-service local setup; PostgreSQL is used for production.
- SQLAlchemy JSON fields preserve portable allergen lists and JSONB on PostgreSQL.
- Official dataset ids are retained as primary keys for competition compatibility.
