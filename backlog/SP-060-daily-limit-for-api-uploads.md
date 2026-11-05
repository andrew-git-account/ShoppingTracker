# SP-060: Daily Limit for API Uploads

**Priority**: Medium
**Status**: Open

## Description
Every receipt upload calls the paid Claude API. If an API key leaked, it could be used to run up the bill. Limit how many receipts a user can upload through the API in a day.

## Acceptance Criteria
- [ ] Each call to `POST /api/v1/receipts` that gets as far as the extraction (valid key, a file of an accepted type and size) is recorded with the owner, the key and the time, in a new table in the shared SQLite database.
- [ ] A user may make at most 30 such calls in any rolling 24 hours, counted across all of their keys. The limit comes from the environment variable `API_MAX_UPLOADS_PER_DAY`, default 30.
- [ ] Beyond the limit the API answers `429 {"error": "daily_limit_reached", "message": ..., "retry_after_seconds": N}` with a `Retry-After` header, where N is the time until the oldest counted call falls out of the 24 hours. The photo is not sent to the LLM.
- [ ] Calls that fail validation before the extraction (no file, wrong type, too large, bad key) do not count.
- [ ] The limit applies only to the API; the web upload is unaffected.
- [ ] Unit tests cover: counting, the limit at exactly 30 (30th works, 31st is refused), counting across two keys, the window moving on (using a controllable clock), the environment variable, the retry value, and that uncounted failures do not use up the limit.
- [ ] `Specification/MobileApi.md` documents the limit and the 429 answer; `Specification/BehaviorSpec.md` has a scenario for it.

## Notes / Context
- Counts per user, not per key, so creating more keys does not raise the limit.
- Out of scope: showing usage in the admin pages, per-month caps, limits for the web upload.
- Requires SP-059.

## Implementation Notes
_Filled in when the work is done, before moving to backlog/done/._
