# SP-058: API Key Authentication and JSON Errors

**Priority**: Medium
**Status**: Open

## Description
Routes under `/api/v1/` must accept an API key (`Authorization: Bearer <key>`) instead of a browser session, and always answer with JSON. Today every request without a web session is redirected to the HTML login page, which a mobile app cannot use. This story adds the key check, the JSON error format, and a small `GET /api/v1/me` endpoint the app can use to check that its stored key still works.

## Acceptance Criteria
- [ ] Every route under `/api/v1/` except `/api/v1/auth/request-code` and `/api/v1/auth/verify-code` requires a valid key in the header `Authorization: Bearer <key>`. The key is looked up by its SHA-256 hash; the matching key's owner becomes the request's user.
- [ ] A missing or malformed header gives `401 {"error": "missing_api_key", "message": ...}`; an unknown or revoked key gives `401 {"error": "invalid_api_key", "message": ...}`. Both include the header `WWW-Authenticate: Bearer` and never redirect.
- [ ] A key whose owner is blocked or no longer in the allowed users list gives `403 {"error": "account_blocked", "message": ...}`; the key itself is not revoked, so it works again if the user is unblocked.
- [ ] A successful request updates the key's last-used time.
- [ ] `GET /api/v1/me` returns `200 {"email": "<owner>"}` for a valid key.
- [ ] A web session cookie alone does not authenticate `/api/v1/` routes, and an API key is not accepted by web pages (they still redirect to `/login`).
- [ ] Any request whose path starts with `/api/` that ends in an error handled by Flask (unknown route 404, wrong method 405, body too large 413) answers JSON `{"error": "not_found" | "method_not_allowed" | "file_too_large", "message": ...}` instead of HTML. Pages outside `/api/` keep their current behaviour.
- [ ] Unit tests cover each error answer, the blocked-user case, last-used updates, the cookie-versus-key separation, and the JSON error handlers.
- [ ] `Specification/MobileApi.md` describes the authentication header, `GET /api/v1/me` and the common error format; `Specification/BehaviorSpec.md` has a scenario for API key authentication.

## Notes / Context
- Where the current guard is: `require_login` and `_PUBLIC_ENDPOINTS` in `app/routes.py`. The API routes need their own check, ahead of or beside it.
- Never log the key or the Authorization header.
- Requires SP-057.

## Implementation Notes
_Filled in when the work is done, before moving to backlog/done/._
