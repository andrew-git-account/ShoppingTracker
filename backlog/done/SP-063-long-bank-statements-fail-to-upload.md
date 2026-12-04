# SP-063: Long Bank Statements Fail to Upload

**Priority**: High
**Status**: Done
**Fulfils**: BehaviorSpec.md#BS-061, BehaviorSpec.md#BS-037
**Deployed**: f0727ea (2026-12-04)

## Description
Uploading a long bank statement on the production app fails with "Invalid JSON response from Claude". The statement extraction asks Claude for every transaction in ONE reply, capped at `max_tokens=8192` (about 20,000 characters). A statement with a few hundred lines needs a longer reply, so the reply is cut off in the middle of the transaction list and cannot be parsed. Also, when parsing fails, the whole reply (the user's bank transactions) is printed to the application log. Make long statements work, show a clear error when a reply is still cut off, and stop writing statement contents to the log.

## Acceptance Criteria
- [x] A statement whose text is longer than one chunk (about 6,000 characters) is sent to Claude in several requests, split on page/line boundaries (never in the middle of a line), and the transactions from all requests are returned in the original order in one list.
- [x] A short statement (one chunk) still makes exactly one request, as before.
- [x] Each request is logged to the usage log (one `log_call` per request), so API cost stays visible.
- [x] If Claude reports `stop_reason == "max_tokens"` for a request, the user sees a clear message ("The statement is too long to read in one piece ...") instead of "Invalid JSON", and no transactions are saved.
- [x] If any chunk fails, the whole upload fails and nothing is saved (no half-imported statement).
- [x] A failed parse no longer prints Claude's reply text (or a preview of it) for statements; only its length is logged.
- [x] Unit tests cover: multi-chunk merge and order, single-chunk single request, `max_tokens` message, one failing chunk fails the whole call, and no reply text in the log.
- [x] `Specification/BehaviorSpec.md` has a scenario for uploading a long statement.

## Notes / Context
- Found in the production log on 2026-12-04: `Failed to parse JSON response: Expecting value: line 706 column 7 (char 20186)`, the reply ending right after a comma, which is what a cut-off looks like.
- Chunking works on the text already extracted from the PDF (`_extract_pdf_text`), so no new dependency. Pages are joined with a form feed (`\f`) so chunks can split on page boundaries first; a single page bigger than a chunk is split on line boundaries.
- Known limit: a transaction printed over several lines that lands exactly on a chunk boundary could be read incompletely. Splitting on page boundaries first makes this rare.

## Implementation Notes
- Completed: 2026-12-04
- `app/services/llm_service.py`: `extract_statement_transactions` now splits the PDF text with `_split_statement_text` (chunks of at most `STATEMENT_CHUNK_CHARS` = 6000 characters; whole pages first, a bigger page only between lines) and sends one request per chunk via `_extract_statement_chunk`; results are merged in order and each request is logged to the usage log. Any failing chunk fails the whole call (nothing is saved, because saving happens after extraction). `_extract_pdf_text` joins pages with a form feed.
- `stop_reason == "max_tokens"` raises `StatementTooLongError` (a `ValueError`, so the upload page shows its message: split the statement into smaller PDFs).
- Logging: the reply preview and the full reply text are no longer printed for statements or on JSON parse failures; only sizes are logged.
- `tests/test_llm_service.py`: new `TestStatementChunking` (8 tests): one request for a short statement, split and ordered merge, usage logged per chunk, failing chunk fails all, max_tokens message, no reply text in the log, split limits, small pages kept whole.
- `Specification/BehaviorSpec.md`: new BS-061 (Upload a Long Bank Statement).
- No migration or new dependency. Full suite: 890 passed (8 new).
