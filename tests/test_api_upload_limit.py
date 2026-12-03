"""
Tests for SP-060: Daily Limit for API Uploads (LLM mocked, clock faked).
"""

import io
import sqlite3
from unittest.mock import MagicMock

import pytest

from app.services.api_upload_limiter import (
    ApiUploadLimiter, WINDOW_SECONDS, max_uploads_from_env, DEFAULT_MAX_UPLOADS_PER_DAY,
)

OWNER = 'allowed@example.com'


class FakeClock:
    def __init__(self, start=2_000_000.0):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


@pytest.fixture()
def clock():
    return FakeClock()


@pytest.fixture(autouse=True)
def isolated(app, tmp_path):
    folder = tmp_path / 'uploads'
    folder.mkdir()
    app.receipt_service.upload_folder = str(folder)
    app.receipt_service.llm_service = MagicMock()
    app.receipt_service.llm_service.extract_receipt_data.return_value = ({
        "store_name": "Corner Store", "purchase_date": "2026-06-16",
        "items": [{"name": "Gum", "price": 1.0, "quantity": 1, "category": "Other"}],
        "tax_amount": 0.0, "discount_amount": 0.0, "total_amount": 1.0, "currency": "USD",
    }, True)


@pytest.fixture()
def limiter(app, clock):
    """Replace the app's limiter with one using the fake clock (limit 30)."""
    lim = ApiUploadLimiter(app.auth_service._storage.file_path, 30, clock)
    app.api_upload_limiter = lim
    return lim


@pytest.fixture()
def key(app):
    return app.api_key_service.create_key(OWNER, 'Phone')


def _post(client, key, name='r.jpg', body=b'img'):
    return client.post('/api/v1/receipts', headers={'Authorization': f'Bearer {key}'},
                       data={'receipt': (io.BytesIO(body), name)}, content_type='multipart/form-data')


def _count(app):
    conn = sqlite3.connect(app.auth_service._storage.file_path)
    try:
        return conn.execute('SELECT COUNT(*) FROM api_upload_log').fetchone()[0]
    finally:
        conn.close()


class TestLimiter:

    def test_limit_at_exactly_n(self, limiter):
        for _ in range(30):
            assert limiter.try_acquire(OWNER, 1) is None
        assert limiter.try_acquire(OWNER, 1) is not None  # 31st refused

    def test_counts_across_two_keys(self, limiter):
        for i in range(30):
            assert limiter.try_acquire(OWNER, 1 + i % 2) is None
        assert limiter.try_acquire(OWNER, 3) is not None

    def test_other_users_not_affected(self, limiter):
        for _ in range(30):
            limiter.try_acquire(OWNER, 1)
        assert limiter.try_acquire('admin@example.com', 2) is None

    def test_email_case_does_not_matter(self, limiter):
        for _ in range(30):
            limiter.try_acquire('Allowed@Example.com', 1)
        assert limiter.try_acquire(OWNER, 1) is not None

    def test_window_moves_on(self, limiter, clock):
        for _ in range(30):
            limiter.try_acquire(OWNER, 1)
            clock.advance(10)
        assert limiter.try_acquire(OWNER, 1) is not None
        # the oldest call leaves the window 24h after it was made
        clock.advance(WINDOW_SECONDS - 299)
        assert limiter.try_acquire(OWNER, 1) is None

    def test_retry_value_is_time_until_oldest_leaves(self, limiter, clock):
        limiter.try_acquire(OWNER, 1)  # oldest, at t0
        clock.advance(100)
        for _ in range(29):
            limiter.try_acquire(OWNER, 1)
        clock.advance(50)
        assert limiter.try_acquire(OWNER, 1) == WINDOW_SECONDS - 150

    def test_refused_calls_are_not_counted(self, limiter, clock):
        for _ in range(30):
            limiter.try_acquire(OWNER, 1)
        for _ in range(5):
            limiter.try_acquire(OWNER, 1)
        clock.advance(WINDOW_SECONDS + 1)
        for _ in range(30):  # all 30 are available again - refusals did not extend it
            assert limiter.try_acquire(OWNER, 1) is None

    def test_custom_max(self, app, clock):
        lim = ApiUploadLimiter(app.auth_service._storage.file_path, 2, clock)
        assert lim.try_acquire(OWNER, 1) is None
        assert lim.try_acquire(OWNER, 1) is None
        assert lim.try_acquire(OWNER, 1) is not None

    def test_env_var(self, monkeypatch):
        monkeypatch.delenv('API_MAX_UPLOADS_PER_DAY', raising=False)
        assert max_uploads_from_env() == DEFAULT_MAX_UPLOADS_PER_DAY == 30
        monkeypatch.setenv('API_MAX_UPLOADS_PER_DAY', '5')
        assert max_uploads_from_env() == 5
        for bad in ('abc', '0', '-3', ''):
            monkeypatch.setenv('API_MAX_UPLOADS_PER_DAY', bad)
            assert max_uploads_from_env() == 30

    def test_app_uses_env_var(self, monkeypatch, tmp_path):
        monkeypatch.setenv('API_MAX_UPLOADS_PER_DAY', '7')
        monkeypatch.setenv('DATA_FOLDER', str(tmp_path))
        monkeypatch.setattr('app.services.llm_service.LLMService.__init__', lambda self, **kw: None)
        from app.main import create_app
        assert create_app().api_upload_limiter.max_per_day == 7


class TestEndpoint:

    def test_31st_upload_is_429_with_retry_after_and_no_llm_call(self, client, app, key, limiter, clock):
        for _ in range(30):
            assert _post(client, key).status_code == 201
            clock.advance(1)
        llm = app.receipt_service.llm_service.extract_receipt_data
        calls_before = llm.call_count
        response = _post(client, key)
        assert response.status_code == 429
        body = response.get_json()
        assert body['error'] == 'daily_limit_reached'
        assert body['retry_after_seconds'] == WINDOW_SECONDS - 30
        assert response.headers['Retry-After'] == str(body['retry_after_seconds'])
        assert llm.call_count == calls_before

    def test_validation_failures_do_not_count(self, client, app, key, limiter):
        assert client.post('/api/v1/receipts', headers={'Authorization': f'Bearer {key}'},
                           data={}, content_type='multipart/form-data').status_code == 400
        assert _post(client, key, name='r.pdf').status_code == 415
        assert client.post('/api/v1/receipts', headers={'Authorization': 'Bearer st_bad'},
                           data={'receipt': (io.BytesIO(b'x'), 'r.jpg')},
                           content_type='multipart/form-data').status_code == 401
        app.config['MAX_CONTENT_LENGTH'] = 50
        assert _post(client, key, body=b'x' * 5000).status_code == 413
        assert _count(app) == 0

    def test_calls_that_reach_extraction_count_even_if_they_fail(self, client, app, key, limiter):
        app.receipt_service.llm_service.extract_receipt_data.side_effect = Exception('boom')
        assert _post(client, key).status_code == 502
        assert _count(app) == 1

    def test_needs_review_counts(self, client, app, key, limiter):
        app.receipt_service.llm_service.extract_receipt_data.return_value = ({"items": []}, True)
        assert _post(client, key).status_code == 422
        assert _count(app) == 1

    def test_two_keys_share_one_limit(self, client, app, key, limiter):
        key2 = app.api_key_service.create_key(OWNER, 'Tablet')
        limiter.max_per_day = 2
        assert _post(client, key).status_code == 201
        assert _post(client, key2).status_code == 201
        assert _post(client, key).status_code == 429
        assert _post(client, key2).status_code == 429

    def test_web_upload_unaffected(self, logged_in_client, app, limiter):
        limiter.max_per_day = 1
        for _ in range(3):
            response = logged_in_client.post('/upload', data={'receipt': (io.BytesIO(b'x'), 'r.jpg')},
                                             content_type='multipart/form-data')
            assert response.status_code == 302 and '/history' in response.headers['Location']
        assert _count(app) == 0
