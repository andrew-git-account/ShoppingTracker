# SP-064: Large Statements Finish in Time

**Priority**: High
**Status**: Done
**Fulfils**: BehaviorSpec.md#BS-061
**Deployed**: 3119f4e (2026-12-05)

## Description
After SP-063 a long statement is read correctly (16 chunks, 421 transactions in the first production test), but the whole upload took about 10 minutes and the production app stopped during it: gunicorn kills any request running longer than 600 seconds, and Azure's front end drops the browser connection after about 4 minutes. The time goes into (1) sending the chunks to Claude one after another, and (2) saving and matching the transactions one at a time (every transaction reloads ALL of the user's receipts). Also, saving is not all-or-nothing, so a killed upload leaves a half-imported statement in History. Make a large statement finish in a few minutes and never leave a partial import.

## Acceptance Criteria
- [x] The chunk requests of one statement run in parallel (at most 4 at a time), and the returned transactions are still in the original statement order.
- [x] If any chunk fails, the upload fails with that error and nothing is saved; chunks not yet started are not sent.
- [x] Usage-log entries are still written once per request, safely from several threads.
- [x] All transactions of one statement are saved in ONE database transaction: if saving fails part-way, none of them exist afterwards.
- [x] Matching a statement's transactions to receipts loads the user's receipts once per statement (not once per transaction) and gives the same links as before (same rules, same results).
- [x] The log prints how long extraction, saving and matching took (seconds only, no statement text).
- [x] Unit tests cover: parallel run keeps order, a failing chunk fails the whole call, atomic save rollback, batch matching gives the same links as one-by-one matching, and receipts are loaded once for a whole statement.
- [x] `Specification/BehaviorSpec.md` BS-061 states that a statement is imported all-or-nothing and that large statements are processed in parallel.

## Notes / Context
- Found after the release 15 test: 16 chunks extracted, 421 transactions, the log stops at 349 saved. Likely killed by the 600 s gunicorn timeout (not proven: no kill message in the logs).
- A statement that is still too slow after this change would need background processing with a progress page. That is a separate, larger story and is NOT part of this one.
- A half-imported statement already in production (from the failed test) must be deleted by the user from History.

## Implementation Notes
- Completed: 2026-12-05
- `app/services/llm_service.py`: statement chunks are sent with a thread pool (`STATEMENT_PARALLEL_REQUESTS` = 4); `executor.map` keeps statement order; a failing chunk fails the call and cancels queued chunks. `_record_usage` uses a lock. Prints the extraction time.
- `app/database/sqlite_transaction_db.py`: new `save_transactions` saves a whole batch in one database transaction (all or nothing); `save_transaction` now calls it. One summary log line instead of one line per transaction.
- `app/services/transaction_service.py`: new `save_transactions` (falls back to one-by-one for the old JSON database).
- `app/services/transaction_matcher.py`: new `match_transactions` loads the user's receipts once per statement; shares `_match_one_transaction` with `match_transaction`, so the rules are unchanged.
- `app/services/statement_service.py`: builds all transactions, saves them in one batch, then matches in one batch; logs extraction, saving and matching times.
- Tests: 9 new (`test_llm_service.py` parallel run and order, `test_statement_service.py` rollback and ordered ids, `test_transaction_matcher.py` receipts loaded once and same links). Full suite: 897 passed.
- `Specification/BehaviorSpec.md`: BS-061 describes parallel pieces, all-or-nothing import and batch matching.
- Not verified against a real multi-chunk statement upload (needs production or a real API call).
