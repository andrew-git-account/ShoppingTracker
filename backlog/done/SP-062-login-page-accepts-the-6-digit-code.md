# SP-062: Login Page Accepts the 6-Digit Code

**Priority**: High
**Status**: Done
**Fulfils**: BehaviorSpec.md#BS-015
**Deployed**: 9df87e0 (2026-12-04)

## Description
SP-056 changed the login code from 5 to 6 digits, but the code-entry page (`templates/verify.html`) still says "A 5-digit code was sent to ..." and only lets the user type 5 characters (`maxlength="5"`, `pattern="\d{5}"`). A valid 6-digit code can therefore never be entered, and nobody can log in to the web app (found after the release 13 deployment). Make the page match the 6-digit code.

## Acceptance Criteria
- [x] The code-entry page (`/verify`) says "A 6-digit code was sent to <email>." and the placeholder shows a 6-digit example.
- [x] The code input accepts exactly 6 digits: `maxlength="6"` and `pattern="\d{6}"`; no "5-digit" text, `maxlength="5"` or `\d{5}` remains in any template.
- [x] A user can type the emailed 6-digit code on the page and log in (checked locally by typing the code in the browser).
- [x] A unit test reads the rendered `/verify` page and fails if the text, `maxlength` or `pattern` do not match a 6-digit code.
- [x] `Specification/BehaviorSpec.md` BS-015 states that the code-entry page asks for the 6-digit code.

## Notes / Context
- Cause: SP-056 tests posted the code straight to `/verify`, so they never exercised the page's input rules. The new test closes that gap.
- The server side (6-digit code, hashing, limits) is correct and unchanged.
- Fix is already prepared in the working tree; this story records and closes it.

## Implementation Notes
- Completed: 2026-12-04
- `templates/verify.html`: text now says "6-digit", placeholder `123456`, `maxlength="6"`, `pattern="\d{6}"`. No 5-digit leftovers remain in `templates/`.
- `tests/test_login_codes.py`: `TestVerifyFormMatchesCodeLength` (1 test) reads the rendered `/verify` page and checks the text, `maxlength` and `pattern`.
- `Specification/BehaviorSpec.md`: BS-015 says the code-entry page asks for the 6-digit code.
- Verified locally by logging in with the emailed 6-digit code (confirmed by the user).
