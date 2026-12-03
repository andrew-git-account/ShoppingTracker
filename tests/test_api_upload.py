"""
Tests for SP-059: Upload Receipt API (LLM mocked - no real Anthropic calls).
"""

import io
import os
from unittest.mock import MagicMock

import pytest

OWNER = 'allowed@example.com'


@pytest.fixture(autouse=True)
def isolated_upload_folder(app, tmp_path):
    """Use an empty temp upload folder so leftover-file checks only see this test's files."""
    folder = tmp_path / 'uploads'
    folder.mkdir()
    app.receipt_service.upload_folder = str(folder)


@pytest.fixture()
def key(app):
    return app.api_key_service.create_key(OWNER, 'Test phone')


def _auth(key):
    return {'Authorization': f'Bearer {key}'}


def _stub_llm(app, reconciled=True, **overrides):
    payload = {
        "store_name": "Corner Store",
        "purchase_date": "2026-06-16",
        "items": [{"name": "Gum", "price": 1.00, "quantity": 1, "category": "Food & Groceries"}],
        "tax_amount": 0.0,
        "discount_amount": 0.0,
        "total_amount": 1.00,
        "currency": "USD",
    }
    payload.update(overrides)
    app.receipt_service.llm_service = MagicMock()
    app.receipt_service.llm_service.extract_receipt_data.return_value = (payload, reconciled)
    return payload


def _photo(name='receipt.jpg'):
    return {'receipt': (io.BytesIO(b'fake-image-bytes'), name)}


def _post(client, key, data=None):
    return client.post('/api/v1/receipts', headers=_auth(key), data=data,
                       content_type='multipart/form-data')


def _leftover_files(app):
    """Files left in the upload folder (photos or draft files)."""
    folder = app.receipt_service.upload_folder
    return [f for f in os.listdir(folder)] if os.path.isdir(folder) else []


class TestSaved:

    def test_saved_returns_201_with_summary(self, client, app, key):
        _stub_llm(app)
        response = _post(client, key, _photo())
        assert response.status_code == 201
        body = response.get_json()
        assert body['status'] == 'saved'
        receipt = body['receipt']
        assert set(receipt) == {'id', 'store_name', 'purchase_date', 'currency', 'total_amount', 'item_count'}
        assert receipt['store_name'] == 'Corner Store'
        assert receipt['purchase_date'] == '2026-06-16'
        assert receipt['currency'] == 'USD'
        assert receipt['total_amount'] == 1.0
        assert receipt['item_count'] == 1
        assert receipt['id']

    def test_receipt_belongs_to_key_owner_and_shows_in_history(self, client, app, key):
        _stub_llm(app)
        body = _post(client, key, _photo()).get_json()
        saved = app.database.get_all_receipts(OWNER)
        assert [r['receipt_id'] if 'receipt_id' in r else r.get('id') for r in saved] == [body['receipt']['id']]
        assert app.database.get_all_receipts('admin@example.com') == []
        # visible on the web History page for that user
        web = app.test_client()
        with web.session_transaction() as sess:
            sess['logged_in'] = True
            sess['user_email'] = OWNER
        assert b'Corner Store' in web.get('/history').data

    def test_processed_like_web_upload_categories_kept(self, client, app, key):
        _stub_llm(app)
        _post(client, key, _photo())
        receipt = app.database.get_all_receipts(OWNER)[0]
        assert receipt['items'][0]['category'] == 'Food & Groceries'

    def test_quantity_is_folded_into_total(self, client, app, key):
        _stub_llm(app, items=[{"name": "Gum", "price": 1.00, "quantity": 3, "category": "Other"}],
                  total_amount=3.00)
        _post(client, key, _photo())
        item = app.database.get_all_receipts(OWNER)[0]['items'][0]
        assert item['quantity'] == 1 and item['price'] == 3.0

    def test_llm_usage_is_attributed_to_key_owner(self, client, app, key):
        _stub_llm(app)
        _post(client, key, _photo())
        args = app.receipt_service.llm_service.extract_receipt_data.call_args[0]
        assert args[1] == OWNER

    def test_photo_deleted_after_success(self, client, app, key):
        _stub_llm(app)
        _post(client, key, _photo())
        assert _leftover_files(app) == []

    def test_png_accepted(self, client, app, key):
        _stub_llm(app)
        assert _post(client, key, _photo('r.png')).status_code == 201


class TestNeedsReview:

    def test_invalid_data_is_422_and_nothing_saved(self, client, app, key):
        _stub_llm(app, items=[])
        response = _post(client, key, _photo())
        assert response.status_code == 422
        assert response.get_json() == {
            'status': 'needs_review', 'error': 'needs_review', 'reason': 'invalid',
            'message': 'This receipt needs a review. Please upload it with the web version.',
        }
        assert app.database.get_all_receipts(OWNER) == []
        assert _leftover_files(app) == []  # no draft file, no photo

    def test_unreconciled_is_422_and_nothing_saved(self, client, app, key):
        _stub_llm(app, reconciled=False)
        response = _post(client, key, _photo())
        assert response.status_code == 422
        assert response.get_json()['reason'] == 'unreconciled'
        assert app.database.get_all_receipts(OWNER) == []
        assert _leftover_files(app) == []


class TestErrors:

    def test_no_file_field_is_400(self, client, app, key):
        response = _post(client, key, {'other': 'x'})
        assert response.status_code == 400
        assert response.get_json()['error'] == 'no_file'

    def test_empty_filename_is_400(self, client, app, key):
        response = _post(client, key, {'receipt': (io.BytesIO(b''), '')})
        assert response.status_code == 400
        assert response.get_json()['error'] == 'no_file'

    def test_unsupported_type_is_415(self, client, app, key):
        _stub_llm(app)
        response = _post(client, key, _photo('receipt.pdf'))
        assert response.status_code == 415
        assert response.get_json()['error'] == 'unsupported_file_type'
        app.receipt_service.llm_service.extract_receipt_data.assert_not_called()

    def test_too_large_is_413(self, client, app, key):
        _stub_llm(app)
        app.config['MAX_CONTENT_LENGTH'] = 100
        response = _post(client, key, {'receipt': (io.BytesIO(b'x' * 5000), 'r.jpg')})
        assert response.status_code == 413
        assert response.get_json()['error'] == 'file_too_large'

    def test_llm_failure_is_502_saves_nothing_and_deletes_photo(self, client, app, key):
        _stub_llm(app)
        app.receipt_service.llm_service.extract_receipt_data.side_effect = Exception('boom')
        response = _post(client, key, _photo())
        assert response.status_code == 502
        body = response.get_json()
        assert body['error'] == 'extraction_failed' and 'boom' not in body['message']
        assert app.database.get_all_receipts(OWNER) == []
        assert _leftover_files(app) == []

    def test_unreadable_llm_answer_is_502(self, client, app, key):
        _stub_llm(app)
        app.receipt_service.llm_service.extract_receipt_data.side_effect = ValueError('Missing required field')
        assert _post(client, key, _photo()).status_code == 502

    def test_requires_api_key(self, client, app):
        response = client.post('/api/v1/receipts', data=_photo(), content_type='multipart/form-data')
        assert response.status_code == 401

    def test_blocked_owner_is_403(self, client, app, key):
        app.auth_service.set_blocked(OWNER, True)
        assert _post(client, key, _photo()).status_code == 403

    def test_get_is_405(self, client, key):
        assert client.get('/api/v1/receipts', headers=_auth(key)).status_code == 405


class TestWebUploadUnchanged:

    def test_web_upload_still_creates_draft_for_review(self, logged_in_client, app):
        _stub_llm(app, reconciled=False)
        response = logged_in_client.post('/upload', data=_photo(), content_type='multipart/form-data')
        assert response.status_code == 302
        assert '/receipt/draft/' in response.headers['Location']
        assert any(f.startswith('draft_') for f in _leftover_files(app))

    def test_process_receipt_defaults_to_allowing_drafts(self, app):
        from werkzeug.datastructures import FileStorage
        _stub_llm(app, items=[])
        file = FileStorage(stream=io.BytesIO(b'x'), filename='r.jpg')
        receipt, draft_id, reason = app.receipt_service.process_receipt(file, OWNER)
        assert receipt is None and draft_id and reason == 'invalid'
