# SP-057: API Keys and Mobile Login

**Priority**: Medium
**Status**: Done
**Fulfils**: BehaviorSpec.md#BS-056, DataSchema.md (API Keys)
**Deployed**: ac7abd1 (2026-12-03)

## Description
Let the Android app log in once and receive a long-lived API key. The app asks for a login code by email (request-code), then sends the code (verify-code) and receives the key, which it stores on the phone and uses from then on. The server keeps only a hash of the key. This story creates the key storage and the two login endpoints; using the key to authenticate requests is SP-058.

## Acceptance Criteria
- [x] A new `api_keys` table in the shared SQLite database holds: id, owner email, a SHA-256 hash of the key, a short display prefix (the first 8 characters of the key), device name, creation time, last-used time (empty at first) and revoked time (empty while active). The key itself is never stored or logged.
- [x] `POST /api/v1/auth/request-code` takes JSON `{"email": "..."}`. For an allowed, not-blocked email it creates and emails a login code using the service from SP-056. It answers `200 {"status": "code_sent"}` for allowed and for unknown or blocked addresses alike (so the endpoint does not reveal which emails exist). Missing or invalid JSON or email gives `400 {"error": "invalid_request", "message": ...}`; exceeding the request limit from SP-056 gives `429 {"error": "too_many_requests", ...}`; an email delivery failure gives `503 {"error": "email_failed", ...}`.
- [x] `POST /api/v1/auth/verify-code` takes JSON `{"email": "...", "code": "...", "device_name": "..."}`. With a correct code it creates a key (32 random bytes, URL-safe text, starting with `st_`) and answers `200 {"api_key": "...", "email": "..."}`. This is the only time the full key is shown.
- [x] A wrong, expired or used-up code gives `401 {"error": "invalid_code", "message": ...}` and counts as an attempt under the limits from SP-056.
- [x] `device_name` is required, trimmed, and limited to 60 characters (longer or empty gives `400 invalid_request`).
- [x] A user can have at most 10 active keys; creating an 11th gives `409 {"error": "too_many_keys", ...}` and tells the user to revoke one.
- [x] Both endpoints work without a web login and always answer with JSON, never an HTML redirect to `/login`.
- [x] `Specification/MobileApi.md` is created and describes these two endpoints (requests, responses, error codes), as the start of the contract between the backend and the mobile app.
- [x] Unit tests cover: both endpoints' success and error answers, that no plain key or code appears in the database, the 10-key limit, and the JSON-only behaviour.
- [x] `Specification/BehaviorSpec.md` has a scenario for logging in from the mobile app, and `Specification/DataSchema.md` describes the `api_keys` table.

## Notes / Context
- Decision: a long-lived key (no expiry); it stays valid until revoked (SP-061) or the user is blocked (SP-058).
- The key is 256 bits of randomness, so a plain SHA-256 hash is enough (no slow password hash needed).
- The Android app project is `C:\Users\abihun\Projects\ExpenseTrackerMobile` (GitHub: andrew-git-account/ExpenseTrackerMobile).
- Requires SP-056 (server-side login codes).

## Implementation Notes
- Completed: 2026-12-03
- `app/database/sqlite_api_keys_db.py` and `app/services/api_key_service.py` (new): `api_keys` table; keys are `st_` + 32 random bytes, only the SHA-256 hash is stored; limit of 10 active keys.
- `app/api.py` (new): `POST /api/v1/auth/request-code` (same answer for allowed/unknown/blocked emails) and `POST /api/v1/auth/verify-code`, JSON errors 400/401/409/429/503. `app/routes.py` `require_login` skips `/api/` paths so no HTML redirect happens; `app/main.py` wires the service and routes.
- `Specification/MobileApi.md` (new) describes the endpoints; BS-056 added; `DataSchema.md` documents `api_keys`.
- Tests: 36 added (`tests/test_api_mobile_login.py`). Full suite: 881 passed.
