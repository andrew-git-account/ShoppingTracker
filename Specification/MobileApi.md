# Mobile API

The contract between the Shopping Tracker backend and the Android app
(`ExpenseTrackerMobile`). Built up story by story (SP-057 to SP-061).

- Base path: `/api/v1/`
- Requests and responses are JSON (`Content-Type: application/json`), except the receipt upload (SP-059), which is multipart.
- **Every** answer under `/api/` is JSON - never an HTML page or a redirect to `/login`.
- Error answers always look like `{"error": "<code>", "message": "<human readable text>"}`.

---

## Logging in from the app (SP-057)

The app asks for a login code by email, then sends the code to receive a long-lived API key. It stores the key on the phone and uses it from then on. The server keeps only a hash of the key. A key stays valid until it is revoked (SP-061) or the user is blocked.

Neither endpoint needs a key or a web login.

### `POST /api/v1/auth/request-code`

Emails a 6-digit login code (valid 10 minutes; same rules as the web login: 3 codes per email per 15 minutes, 5 wrong attempts per code).

Request:

```json
{"email": "user@example.com"}
```

| Status | Body | When |
|---|---|---|
| 200 | `{"status": "code_sent"}` | Allowed email **and** unknown or blocked email alike (the endpoint does not reveal which emails exist). |
| 400 | `{"error": "invalid_request", "message": ...}` | Body is not JSON, or `email` is missing or not a valid email. |
| 429 | `{"error": "too_many_requests", "message": ...}` | More than 3 codes requested for this email in 15 minutes. |
| 503 | `{"error": "email_failed", "message": ...}` | The email could not be sent. |

### `POST /api/v1/auth/verify-code`

Request:

```json
{"email": "user@example.com", "code": "123456", "device_name": "Pixel 8"}
```

`device_name` is required, trimmed, 1 to 60 characters.

| Status | Body | When |
|---|---|---|
| 200 | `{"api_key": "st_...", "email": "user@example.com"}` | Correct code. **The only time the full key is shown.** |
| 400 | `{"error": "invalid_request", ...}` | Missing/invalid JSON, email, code or device name (empty or over 60 characters). Does not count as a code attempt. |
| 401 | `{"error": "invalid_code", ...}` | Wrong, expired or used-up code (counts as an attempt). |
| 409 | `{"error": "too_many_keys", ...}` | The user already has 10 active keys; revoke one on the web "Mobile devices" page. The code is used up. |

The key is `st_` followed by 43 URL-safe characters (32 random bytes). The returned `email` is lower-cased.

---

## Authentication and errors (SP-058)

Every endpoint under `/api/v1/` except the two login endpoints above needs the API key in a header:

```
Authorization: Bearer st_...
```

A web session cookie never authenticates an API call, and an API key is not accepted by the web pages.

### Common errors

| Status | `error` | When |
|---|---|---|
| 401 | `missing_api_key` | No `Authorization` header, or not in the form `Bearer <key>`. |
| 401 | `invalid_api_key` | Unknown or revoked key. The app should send the user back to the login screen. |
| 403 | `account_blocked` | The key's owner is blocked or no longer allowed. The key is **not** revoked and works again if the user is unblocked. |
| 404 | `not_found` | Unknown `/api/` path. |
| 405 | `method_not_allowed` | Wrong HTTP method for the path. |
| 413 | `file_too_large` | Request body over the size limit (15 MB). |

Both 401 answers carry the header `WWW-Authenticate: Bearer`. All use the format `{"error": "<code>", "message": "<text>"}`. Every successful call updates the key's last-used time.

### `GET /api/v1/me`

Lets the app check that its stored key still works.

Answer `200`: `{"email": "user@example.com"}`

---

## Upload a receipt (SP-059)

### `POST /api/v1/receipts`

Needs an API key. Multipart form, photo in the field `receipt` (JPG or PNG, up to 15 MB - same as the web upload).

The call **waits until the extraction is finished** (about a minute). Clients should wait up to **3 minutes** for the answer (Azure App Service closes requests after about 230 seconds, so do not set the timeout higher).

The receipt is processed exactly like a web upload (categories, quantity folding, statement matching), belongs to the key's owner and shows up in the web History page. There is no "edit before saving" option.

| Status | Body | When |
|---|---|---|
| 201 | `{"status": "saved", "receipt": {"id", "store_name", "purchase_date", "currency", "total_amount", "item_count"}}` | Extracted and saved. |
| 422 | `{"status": "needs_review", "error": "needs_review", "reason": "invalid" \| "unreconciled", "message": "This receipt needs a review. Please upload it with the web version."}` | The web app would show its review page. **Nothing is saved**; the app should tell the user to upload this receipt with the web version. |
| 400 | `{"error": "no_file", ...}` | No `receipt` file in the request. |
| 415 | `{"error": "unsupported_file_type", ...}` | Not a JPG or PNG. |
| 413 | `{"error": "file_too_large", ...}` | Over the size limit. |
| 502 | `{"error": "extraction_failed", "message": ...}` | The call to the LLM, or reading its answer, failed. Nothing is saved; try again. |

The photo is deleted from the server in every case. Plus the common errors (401/403) above.

---

## Daily upload limit (SP-060)

Every upload calls the paid Claude API, so each user may make at most **30** `POST /api/v1/receipts` calls in any rolling 24 hours, counted across all of their keys (more keys do not raise it). The server's limit can be changed with the environment variable `API_MAX_UPLOADS_PER_DAY`.

Only calls that reach the extraction count: a missing file, wrong type, too-large file or bad key does not use up the limit. The web upload is unaffected.

Beyond the limit the photo is not sent to the LLM and the answer is:

```
HTTP 429
Retry-After: 5400

{"error": "daily_limit_reached", "message": "...", "retry_after_seconds": 5400}
```

`retry_after_seconds` is the time until the oldest counted upload leaves the 24-hour window (at least 1), i.e. when one more upload becomes possible.

