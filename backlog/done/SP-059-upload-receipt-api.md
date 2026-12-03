# SP-059: Upload Receipt API

**Priority**: Medium
**Status**: Done
**Fulfils**: BehaviorSpec.md#BS-058
**Deployed**: ac7abd1 (2026-12-03)

## Description
Add `POST /api/v1/receipts` so the mobile app can upload a receipt photo and get the outcome as JSON. The call waits until the extraction is finished (about a minute; the app simply waits). If the receipt would need a review (the web app would show its review page), the API does not save anything and tells the app to upload that receipt with the web version instead; reviewing from the phone is left for a later story.

## Acceptance Criteria
- [x] `POST /api/v1/receipts` requires an API key (SP-058) and takes a multipart form with the photo in the field `receipt`. It accepts the same files as the web upload: JPG or PNG, up to 15 MB.
- [x] If the receipt is extracted and saved, it answers `201` with `{"status": "saved", "receipt": {"id", "store_name", "purchase_date", "currency", "total_amount", "item_count"}}`. The receipt belongs to the key's owner, is processed exactly like a web upload (categories, folding of quantity, statement matching), and shows up in the web History page.
- [x] If the receipt needs a review (invalid data, or totals that do not reconcile after the automatic retry), nothing is saved, no draft file is created, and the API answers `422 {"status": "needs_review", "error": "needs_review", "reason": "invalid" | "unreconciled", "message": "This receipt needs a review. Please upload it with the web version."}`.
- [x] Errors: no file in the request gives `400 {"error": "no_file"}`; an unsupported file type gives `415 {"error": "unsupported_file_type"}`; a file over the size limit gives `413 {"error": "file_too_large"}`; a failure while calling the LLM or reading its answer gives `502 {"error": "extraction_failed", "message": ...}` and saves nothing. The photo is deleted from the server in every case.
- [x] The API has no "edit before saving" option.
- [x] The LLM usage log records the key's owner as the user, as for web uploads.
- [x] Reuses the existing receipt processing (`ReceiptService.process_receipt`) with a way to refuse drafts, so the web upload behaviour is unchanged.
- [x] Unit tests (LLM mocked) cover: saved, needs review (both reasons, with no draft file left behind), each error answer, ownership of the saved receipt, and that the web upload still creates drafts as before.
- [x] `Specification/MobileApi.md` describes this endpoint, including that clients should wait up to 3 minutes for the answer; `Specification/BehaviorSpec.md` has a scenario for uploading from the mobile app.

## Notes / Context
- Decision: the mobile app waits for the call to finish (no background job yet); a later story can add polling. A later story can also add reviewing drafts from the phone.
- Azure App Service closes requests that take more than about 230 seconds, so the clients' timeout should stay below that.
- Receipt extraction: `ReceiptService.process_receipt` returns `(receipt, draft_id, review_reason)`; the web route is `upload` in `app/routes.py`.
- Requires SP-058.

## Implementation Notes
- Completed: 2026-12-03
- `app/api.py`: `POST /api/v1/receipts` (201 saved, 422 needs_review, 400 no_file, 415 unsupported_file_type, 413 file_too_large, 502 extraction_failed).
- `app/services/receipt_service.py`: `process_receipt(..., allow_drafts=False)` returns the review reason without saving or writing a draft; public `is_allowed_file`; the temp photo is now deleted even if compression fails. Web upload default unchanged.
- `MobileApi.md` documents the endpoint (clients wait up to 3 minutes); BS-058 added.
- Tests: 20 added (`tests/test_api_upload.py`, LLM mocked). Full suite: 881 passed.
