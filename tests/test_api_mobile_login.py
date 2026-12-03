"""
Tests for SP-057: API Keys and Mobile Login.

Spec coverage:
  request-code / verify-code success and error answers, no plain key or code in
  the database, the 10-key limit, and the JSON-only behaviour.
"""

import sqlite3
from unittest.mock import patch

import pytest

from app.services.api_key_service import ApiKeyService, MAX_ACTIVE_KEYS

ALLOWED = 'allowed@example.com'


def _request_code(client, app, email=ALLOWED):
    """Call request-code with the email sending mocked; returns (response, code_sent)."""
    with patch.object(app.auth_service, 'send_otp_email') as mock_send:
        response = client.post('/api/v1/auth/request-code', json={'email': email})
    code = mock_send.call_args[0][1] if mock_send.called else None
    return response, code


def _login(client, app, device='Pixel 8', email=ALLOWED):
    """Run both steps and return the verify-code response."""
    _, code = _request_code(client, app, email)
    return client.post('/api/v1/auth/verify-code',
                       json={'email': email, 'code': code, 'device_name': device})


def _db(app):
    return sqlite3.connect(app.auth_service._storage.file_path)


class TestRequestCode:

    def test_allowed_email_sends_code(self, client, app):
        response, code = _request_code(client, app)
        assert response.status_code == 200
        assert response.get_json() == {'status': 'code_sent'}
        assert code is not None and len(code) == 6

    def test_unknown_email_gives_same_answer_but_sends_nothing(self, client, app):
        response, code = _request_code(client, app, 'stranger@example.com')
        assert response.status_code == 200
        assert response.get_json() == {'status': 'code_sent'}
        assert code is None

    def test_blocked_email_gives_same_answer_but_sends_nothing(self, client, app):
        app.auth_service.add_user('blocked@example.com')
        app.auth_service.set_blocked('blocked@example.com', True)
        response, code = _request_code(client, app, 'blocked@example.com')
        assert response.status_code == 200
        assert code is None

    @pytest.mark.parametrize('payload', [{}, {'email': ''}, {'email': 'nope'}, {'email': 5}, {'email': None}])
    def test_invalid_email_is_400(self, client, payload):
        response = client.post('/api/v1/auth/request-code', json=payload)
        assert response.status_code == 400
        assert response.get_json()['error'] == 'invalid_request'

    def test_non_json_body_is_400_json(self, client):
        response = client.post('/api/v1/auth/request-code', data='email=a@b.c')
        assert response.status_code == 400
        assert response.is_json
        assert response.get_json()['error'] == 'invalid_request'

    def test_json_list_body_is_400(self, client):
        response = client.post('/api/v1/auth/request-code', json=['a@b.c'])
        assert response.status_code == 400

    def test_request_limit_is_429(self, client, app):
        for _ in range(3):
            assert _request_code(client, app)[0].status_code == 200
        response, code = _request_code(client, app)
        assert response.status_code == 429
        assert response.get_json()['error'] == 'too_many_requests'
        assert code is None  # no email sent

    def test_email_failure_is_503(self, client, app):
        from app.services import EmailDeliveryError
        with patch.object(app.auth_service, 'send_otp_email', side_effect=EmailDeliveryError('x')):
            response = client.post('/api/v1/auth/request-code', json={'email': ALLOWED})
        assert response.status_code == 503
        assert response.get_json()['error'] == 'email_failed'


class TestVerifyCode:

    def test_success_returns_key(self, client, app):
        response = _login(client, app)
        assert response.status_code == 200
        body = response.get_json()
        assert body['email'] == ALLOWED
        assert body['api_key'].startswith('st_')
        assert len(body['api_key']) == 3 + 43  # st_ + 32 bytes url-safe

    def test_email_is_lowercased(self, client, app):
        _, code = _request_code(client, app, 'Allowed@Example.com')
        response = client.post('/api/v1/auth/verify-code', json={
            'email': 'Allowed@Example.com', 'code': code, 'device_name': 'Phone'})
        assert response.get_json()['email'] == ALLOWED

    def test_no_plain_key_or_code_in_database(self, client, app):
        _, code = _request_code(client, app)
        response = client.post('/api/v1/auth/verify-code',
                               json={'email': ALLOWED, 'code': code, 'device_name': 'Pixel 8'})
        key = response.get_json()['api_key']
        conn = _db(app)
        try:
            row = conn.execute(
                'SELECT owner_email, key_hash, key_prefix, device_name, created_at, last_used_at, revoked_at '
                'FROM api_keys').fetchone()
            owner, key_hash, prefix, device, created, last_used, revoked = row
            assert owner == ALLOWED and device == 'Pixel 8'
            assert key_hash == ApiKeyService.hash_key(key) and len(key_hash) == 64
            assert prefix == key[:8]
            assert last_used is None and revoked is None and created > 0
            # The plain key and code appear nowhere in the stored data.
            for table in ('api_keys', 'login_codes'):
                for r in conn.execute(f'SELECT * FROM {table}').fetchall():
                    text = ' '.join(str(v) for v in r)
                    assert key not in text
                    assert f' {code} ' not in f' {text} '
        finally:
            conn.close()

    def test_wrong_code_is_401(self, client, app):
        _, code = _request_code(client, app)
        wrong = '000000' if code != '000000' else '111111'
        response = client.post('/api/v1/auth/verify-code',
                               json={'email': ALLOWED, 'code': wrong, 'device_name': 'P'})
        assert response.status_code == 401
        assert response.get_json()['error'] == 'invalid_code'

    def test_code_cannot_be_reused(self, client, app):
        _, code = _request_code(client, app)
        body = {'email': ALLOWED, 'code': code, 'device_name': 'P'}
        assert client.post('/api/v1/auth/verify-code', json=body).status_code == 200
        assert client.post('/api/v1/auth/verify-code', json=body).status_code == 401

    def test_wrong_attempts_count_toward_limit(self, client, app):
        _, code = _request_code(client, app)
        wrong = '000000' if code != '000000' else '111111'
        for _ in range(5):
            client.post('/api/v1/auth/verify-code',
                        json={'email': ALLOWED, 'code': wrong, 'device_name': 'P'})
        response = client.post('/api/v1/auth/verify-code',
                               json={'email': ALLOWED, 'code': code, 'device_name': 'P'})
        assert response.status_code == 401

    def test_unknown_email_is_401(self, client):
        response = client.post('/api/v1/auth/verify-code', json={
            'email': 'stranger@example.com', 'code': '123456', 'device_name': 'P'})
        assert response.status_code == 401

    def test_user_blocked_after_request_gets_no_key(self, client, app):
        _, code = _request_code(client, app)
        app.auth_service.set_blocked(ALLOWED, True)
        response = client.post('/api/v1/auth/verify-code',
                               json={'email': ALLOWED, 'code': code, 'device_name': 'P'})
        assert response.status_code == 401

    @pytest.mark.parametrize('body', [
        {}, {'email': ALLOWED}, {'email': ALLOWED, 'code': '123456'},
        {'email': ALLOWED, 'code': '', 'device_name': 'P'},
        {'email': ALLOWED, 'code': '123456', 'device_name': ''},
        {'email': ALLOWED, 'code': '123456', 'device_name': '   '},
        {'email': ALLOWED, 'code': '123456', 'device_name': 'x' * 61},
        {'email': ALLOWED, 'code': '123456', 'device_name': 7},
        {'email': 'bad', 'code': '123456', 'device_name': 'P'},
    ])
    def test_invalid_requests_are_400(self, client, body):
        response = client.post('/api/v1/auth/verify-code', json=body)
        assert response.status_code == 400
        assert response.get_json()['error'] == 'invalid_request'

    def test_invalid_device_name_does_not_consume_attempt_or_code(self, client, app):
        _, code = _request_code(client, app)
        client.post('/api/v1/auth/verify-code', json={'email': ALLOWED, 'code': code, 'device_name': ''})
        response = client.post('/api/v1/auth/verify-code',
                               json={'email': ALLOWED, 'code': code, 'device_name': 'P'})
        assert response.status_code == 200

    def test_device_name_is_trimmed_and_60_chars_ok(self, client, app):
        _, code = _request_code(client, app)
        name = 'x' * 60
        response = client.post('/api/v1/auth/verify-code',
                               json={'email': ALLOWED, 'code': code, 'device_name': f'  {name}  '})
        assert response.status_code == 200
        conn = _db(app)
        try:
            assert conn.execute('SELECT device_name FROM api_keys').fetchone()[0] == name
        finally:
            conn.close()

    def test_eleventh_key_is_409(self, client, app):
        for i in range(MAX_ACTIVE_KEYS):
            app.api_key_service.create_key(ALLOWED, f'Phone {i}')
        response = _login(client, app)
        assert response.status_code == 409
        assert response.get_json()['error'] == 'too_many_keys'

    def test_revoked_keys_do_not_count_toward_limit(self, client, app):
        for i in range(MAX_ACTIVE_KEYS):
            app.api_key_service.create_key(ALLOWED, f'Phone {i}')
        app.api_key_service.revoke(app.api_key_service.list_keys(ALLOWED)[0]['id'])
        assert _login(client, app).status_code == 200

    def test_keys_are_unique(self, app):
        keys = {app.api_key_service.create_key(ALLOWED, 'P') for _ in range(5)}
        assert len(keys) == 5


class TestJsonOnly:

    def test_endpoints_work_without_web_login_and_never_redirect(self, client):
        for path in ('/api/v1/auth/request-code', '/api/v1/auth/verify-code'):
            response = client.post(path, json={})
            assert response.status_code == 400
            assert response.is_json
            assert 'Location' not in response.headers

    def test_web_pages_still_redirect_to_login(self, client):
        response = client.get('/history')
        assert response.status_code == 302 and '/login' in response.headers['Location']
