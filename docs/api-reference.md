# API reference

Base URL: `http://localhost:8000` (or your deployed gateway).

## Authentication

| Route prefix | Auth header |
| --- | --- |
| `/users/*` | `Authorization: Bearer <supabase-jwt>` |
| `/v1/chat/completions`, `/v1/responses`, `/v1/models` | `Authorization: Bearer ok-<onekey-key>` |
| `/v1/messages`, `/v1/messages/count_tokens` | `Authorization: Bearer ok-...` **or** `x-api-key: ok-...` |
| `/health`, `/providers`, `/models` | None |

## Public endpoints

### `GET /health`

Service health check.

### `GET /providers`

Provider catalog metadata (12 providers).

### `GET /models`

Returns the public tier names with empty arrays. Use the authenticated models endpoints for personal selections.

## Gateway — OpenAI-compatible

### `POST /v1/chat/completions`

OpenAI-compatible chat completions with effort-tier routing.

**Headers:** `Authorization: Bearer ok-...`

**Body (subset):**

```json
{
  "model": "onekey-high",
  "messages": [{"role": "user", "content": "Hello"}],
  "stream": false
}
```

**Effort pseudo-models:**

- `onekey-low`
- `onekey-medium`
- `onekey-high`

**Responses:**

- `200` — OpenAI-shaped completion JSON
- `400` — No provider keys configured
- `409` — No models available after filters
- `429` — Per-key rate limit exceeded
- `502` — All providers failed (`all_providers_failed`)

### `POST /v1/responses`

OpenAI Responses API for Codex CLI and other `/v1/responses` clients. Translates
the request to Chat Completions, routes through the same effort-tier cascade,
and returns a Responses-shaped JSON (or SSE stream when `stream: true`).

**Headers:** `Authorization: Bearer ok-...`

**Body (subset):**

```json
{
  "model": "onekey-medium",
  "input": "Hello",
  "stream": false
}
```

Multi-turn agentic clients may send structured `input` arrays with `message`,
`function_call`, `function_call_output`, and `reasoning` items — these are
converted to Chat Completions `messages` before routing.

**Responses:** Same status codes as Chat Completions; body uses the Responses
API `output` array (`message`, `function_call`, etc.) instead of `choices`.

### `GET /v1/models`

OpenAI-compatible model list including:

- `onekey-low`, `onekey-medium`, `onekey-high`
- `claude-haiku-4-5`, `claude-sonnet-4-6`, `claude-opus-4-6`
- User-enabled effective models (when you have a key for that provider)

## Gateway — Anthropic-compatible

For Claude Code and other Anthropic Messages clients.

### `POST /v1/messages`

Translates the request to OpenAI format, routes through the same effort-tier
cascade, and returns an Anthropic-shaped response.

**Headers:** `Authorization: Bearer ok-...` or `x-api-key: ok-...`

**Body (subset):**

```json
{
  "model": "claude-sonnet-4-6",
  "max_tokens": 1024,
  "messages": [{"role": "user", "content": "Hello"}],
  "stream": false
}
```

**Model → effort mapping:**

| Model | Tier | Profile |
| --- | --- | --- |
| `claude-haiku-4-5` | low | Fast |
| `claude-sonnet-4-6` | medium | Balanced |
| `claude-opus-4-6` | high | Best |
| `onekey-low` / `onekey-medium` / `onekey-high` | direct tier | Fast / balanced / best |

Also honors `output_config.effort` when set to `low`, `medium`, or `high`.

**Streaming:** Set `"stream": true` for Anthropic SSE events (`message_start`,
`content_block_delta`, `message_stop`, etc.).

**Error format:** Anthropic-style `{"type": "error", "error": {...}}` (not
OpenAI's `{"error": {...}}`).

### `POST /v1/messages/count_tokens`

Token estimate for Claude Code budgeting.

**Headers:** Same as `/v1/messages`.

**Response:**

```json
{"input_tokens": 42}
```

## User management

All routes require a valid Supabase JWT. The authenticated user must match
`user_id` in the path.

### `POST /users/init`

Idempotently onboard the signed-in user. Call after first login.

### Onekey keys

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/users/{user_id}/onekey-keys` | List Onekey keys (masked) |
| `POST` | `/users/{user_id}/onekey-keys` | Create new `ok-` key |
| `POST` | `/users/{user_id}/regenerate-key` | Rotate primary key |
| `PUT` | `/onekey-keys/{key_id}` | Update label or rate limit |
| `DELETE` | `/onekey-keys/{key_id}` | Revoke a key |

### Provider keys

| Method | Path | Description |
| --- | --- | --- |
| `POST` | `/users/{user_id}/keys` | Store encrypted provider key |
| `GET` | `/users/{user_id}/keys` | List stored keys (masked) |
| `DELETE` | `/users/{user_id}/keys/{key_id}` | Remove a provider key |

**Store key body:**

```json
{
  "provider": "groq",
  "api_key": "gsk_...",
  "key_label": "default"
}
```

Supported `provider` values: `gemini`, `groq`, `cerebras`, `mistral`,
`deepseek`, `openrouter`, `together`, `cohere`, `nim`, `sambanova`, `hf`,
`cf`.

Cloudflare keys require an additional `account_id` field containing 32 hexadecimal characters. This identifier is stored separately from the encrypted API key.

### Models

All paths below are relative to `/users/{user_id}/models` and require the owner's Supabase JWT.

| Method | Suffix | Result |
| --- | --- | --- |
| GET | `/discover` | Catalogs grouped by connected provider |
| POST | `/refresh` | Bypass the local cache and fetch again |
| GET | none | Personal selections grouped under `models.high`, `models.medium`, `models.low` |
| POST | `/tier` | Add up to 500 selections in one transaction, defaulting to medium |
| POST | none | Add one discovered model using `provider`, `model`, optional `priority` and `tier` |
| PUT | `/{model_id}` | Set `enabled`, one-based `priority`, or `tier`. Moves append to the destination. |
| DELETE | `/{model_id}` | Remove the personal selection and close the priority gap |

Read `providers[slug].status` before selecting. A successful HTTP response can include individual provider errors. Only `fresh` results can be added. `partial` indicates a credential failed, `stale` indicates a previous catalog, and `error` means no usable result. An unsupported integration reports `unsupported`. Check `errors` for the reason. A model's `chat_verified` flag reflects capability metadata, not a successful inference.

Example body for `POST /users/{user_id}/models/tier` using illustrative IDs from discovery

```json
{
  "tier": "medium",
  "models": [
    {"provider": "nim", "model": "vendor/example-chat"},
    {"provider": "openrouter", "model": "vendor/example:free"}
  ]
}
```

Copy the exact upstream `model` from discovery. Use the returned numeric selection ID for edits. For example, send `{"tier":"high"}` to `PUT /users/{user_id}/models/42`. Duplicates return 409, disconnected or unknown selections return 400, and incomplete catalogs return 503. A failed batch saves no rows. The automatic fallback cannot be selected manually.

### Preferences

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/users/{user_id}/preferences` | Routing preferences |
| `PUT` | `/users/{user_id}/preferences` | Update preferred/excluded lists |

### Analytics

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/users/{user_id}/providers/health` | Per-provider status and cooldowns |
| `GET` | `/users/{user_id}/usage` | Aggregate usage stats |
| `GET` | `/users/{user_id}/usage/recent` | Recent request log entries |

## Error format

OpenAI gateway errors:

```json
{
  "error": {
    "message": "All providers failed",
    "type": "api_error",
    "code": "all_providers_failed"
  }
}
```

Anthropic gateway errors:

```json
{
  "type": "error",
  "error": {
    "type": "api_error",
    "message": "All candidate models were exhausted."
  }
}
```

Failed routing attempts may include `failed_attempts` in OpenAI error payloads
for debugging.

## Interactive docs

When running locally, FastAPI serves:

- Swagger UI: `http://localhost:8000/docs`
- ReDoc: `http://localhost:8000/redoc`

## Examples

See [examples/](../examples/) for curl, Python, TypeScript, and Next.js clients.
