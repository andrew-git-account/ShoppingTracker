# SP-061: Mobile Devices Page

**Priority**: Medium
**Status**: Open

## Description
Add a web page where a user sees the phones that are logged in with an API key and can revoke a key, for example after losing a phone. Keys are created only by the app's login (SP-057), never on this page.

## Acceptance Criteria
- [ ] A "Mobile devices" page at `/mobile-devices` is reachable from the navigation bar for every logged-in user, and redirects to `/login` for visitors who are not logged in.
- [ ] It lists the logged-in user's keys, newest first: device name, the key's display prefix (never the full key), creation date, last-used date (or "never"), and the status "Active" or "Revoked on <date>". It shows a short note when there are no keys.
- [ ] Each active key has a Revoke button (a form POST, no JavaScript) that asks for confirmation. Revoking sets the key's revoked time; the key is then refused by the API with `401 invalid_api_key` (SP-058). The user is returned to the list with a confirmation message.
- [ ] Revoking an already revoked key changes nothing and shows no error.
- [ ] A user only sees and revokes their own keys: trying to revoke another user's key (or an unknown id) behaves like "not found" and changes nothing. Admins see only their own keys on this page too.
- [ ] The page works on a phone-width screen and does not make the navigation bar overflow (it wraps like the other tabs).
- [ ] Unit tests cover: listing, ordering, no full key shown, revoke, revoked keys refused by the API, double revoke, another user's key, and login required.
- [ ] `Specification/BehaviorSpec.md` has a scenario for managing mobile devices.

## Notes / Context
- Requires SP-057 (the `api_keys` table) and SP-058 (the API refusing revoked keys).
- Out of scope: renaming a device, revoking all keys at once, an admin view of everyone's keys.

## Implementation Notes
_Filled in when the work is done, before moving to backlog/done/._
