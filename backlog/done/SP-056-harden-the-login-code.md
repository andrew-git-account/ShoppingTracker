# SP-056: Harden the Login Code

**Priority**: High
**Status**: Done
**Fulfils**: BehaviorSpec.md#BS-015, BehaviorSpec.md#BS-016, BehaviorSpec.md#BS-017, BehaviorSpec.md#BS-055, DataSchema.md (Login Codes)
**Deployed**: ac7abd1 (2026-12-03)

## Description
The one-time login code is stored inside the Flask session cookie, which is signed but not encrypted, so anyone who requests a code for an allowed email address can read the code from their own cookie without access to the inbox. The code is also only 5 digits from `random`, and nothing limits wrong guesses or code requests. Move the code to the server, make it harder to guess, and limit attempts and requests. This protects the web login now and gives the mobile login (SP-057) a safe base to reuse.

## Acceptance Criteria
- [x] The login code is never placed in the session cookie. After `POST /login` the decoded session cookie contains no code (and no hash of it), only the email being verified.
- [x] The code is stored on the server in the shared SQLite database as a hash (HMAC-SHA256 keyed with the app's `SECRET_KEY`), together with the email, expiry time, number of failed attempts and creation time; the plain code is never stored or logged.
- [x] The code has 6 digits and is generated with the `secrets` module. The login email text says the code is valid for 10 minutes (unchanged).
- [x] A code expires 10 minutes after it was created and can be used once: after a successful verification it can no longer be used. Requesting a new code for the same email replaces the previous one.
- [x] After 5 wrong attempts the code is invalidated; further attempts fail even with the correct code until a new code is requested. The user sees the same "Invalid code, please try again" message for wrong, expired and used-up codes.
- [x] At most 3 codes can be requested for the same email within 15 minutes. A 4th request is rejected with the message "Too many codes requested. Please try again later.", no email is sent, and the previous code stays valid.
- [x] The rest of the web login behaves as before: unknown emails are rejected with "Email address not authorised", blocked users cannot log in, a correct code logs the user in and sets `logged_in`, `user_email` and `is_admin` in the session.
- [x] The code logic is a reusable service (not tied to Flask's `session` object) so the mobile login in SP-057 can use it.
- [x] Unit tests cover: no code in the cookie, hashing, expiry, single use, replacement by a new code, the 5-attempt limit, the request limit, and the unchanged web flow (existing `test_auth*.py` tests updated where they rely on the session-stored code).
- [x] `Specification/BehaviorSpec.md` BS-015 to BS-017 are updated for the 6-digit code and a new scenario (next free BS number) describes the attempt limit and the request limit.

## Notes / Context
- Where it is today: `AuthService.generate_otp`, `send_otp_email`, `verify_otp`, `store_otp_in_session` and `clear_otp_from_session` in `app/services/auth_service.py`; the `/login` and `/verify` routes in `app/routes.py`.
- Why the cookie is the problem: Flask's default session is a client-side cookie. Its payload can be read by decoding it, no secret key needed (only changing it requires the key).
- Follow the pattern of `SqliteAllowedUsersDatabase` for the new table and class.
- Out of scope: the "Email address not authorised" message reveals which emails are allowed (user enumeration), per-IP throttling, CAPTCHA.
- Not tested against the production app; this was found by reading the code.
- Prerequisite for SP-057.

## Implementation Notes
- Completed: 2026-12-03
- `app/database/sqlite_login_codes_db.py` (new): `login_codes` (one hashed code per email) and `login_code_requests` (history for the request limit) tables.
- `app/services/login_code_service.py` (new): Flask-independent service. 6-digit code from `secrets`, HMAC-SHA256 hash keyed with `SECRET_KEY`, 10-minute expiry, single use, replacement by a new code, 5-attempt lockout, 3 requests per 15 minutes.
- `app/services/auth_service.py`: `create_login_code` / `verify_login_code` delegate to the new service; the session-based OTP methods were removed. `app/routes.py` `/login` and `/verify`: the session now holds only `otp_email`; request limit shows "Too many codes requested. Please try again later." `app/main.py` passes `SECRET_KEY`.
- Specs: BS-015 to BS-017 updated, BS-055 added; `DataSchema.md` documents the new tables.
- Tests: 25 added (`tests/test_login_codes.py`); `test_auth.py` and `test_smtp_auth.py` updated. Full suite: 881 passed.
