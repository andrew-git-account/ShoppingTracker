# SP-061: Mobile Devices Page

**Priority**: Medium
**Status**: Done
**Fulfils**: BehaviorSpec.md#BS-060
**Deployed**: ac7abd1 (2026-12-03)

## Description
Add a web page where a user sees the phones that are logged in with an API key and can revoke a key, for example after losing a phone. Keys are created only by the app's login (SP-057), never on this page.

## Acceptance Criteria
- [x] A "Mobile devices" page at `/mobile-devices` is reachable from the navigation bar for every logged-in user, and redirects to `/login` for visitors who are not logged in.
- [x] It lists the logged-in user's keys, newest first: device name, the key's display prefix (never the full key), creation date, last-used date (or "never"), and the status "Active" or "Revoked on <date>". It shows a short note when there are no keys.
- [x] Each active key has a Revoke button (a form POST, no JavaScript) that asks for confirmation. Revoking sets the key's revoked time; the key is then refused by the API with `401 invalid_api_key` (SP-058). The user is returned to the list with a confirmation message.
- [x] Revoking an already revoked key changes nothing and shows no error.
- [x] A user only sees and revokes their own keys: trying to revoke another user's key (or an unknown id) behaves like "not found" and changes nothing. Admins see only their own keys on this page too.
- [x] The page works on a phone-width screen and does not make the navigation bar overflow (it wraps like the other tabs).
- [x] Unit tests cover: listing, ordering, no full key shown, revoke, revoked keys refused by the API, double revoke, another user's key, and login required.
- [x] `Specification/BehaviorSpec.md` has a scenario for managing mobile devices.

## Notes / Context
- Requires SP-057 (the `api_keys` table) and SP-058 (the API refusing revoked keys).
- Out of scope: renaming a device, revoking all keys at once, an admin view of everyone's keys.

## Implementation Notes
- Completed: 2026-12-03
- `app/routes.py`: `GET /mobile-devices` (own keys only, newest first, prefix only, dates in UTC) and `POST /mobile-devices/<id>/revoke` (404 for unknown or foreign keys; double revoke is a no-op).
- `templates/mobile_devices.html` (new) with a confirm dialog on Revoke; `templates/base.html` gets a "Mobile devices" tab for every logged-in user.
- `tests/test_navbar.py`: expected tab lists updated. BS-060 added.
- Tests: 19 added (`tests/test_mobile_devices.py`). Full suite: 881 passed.
