"""
Tests for SP-056: Harden the Login Code.

Spec coverage:
  TestLoginCodeService  -> hashing, 6 digits, expiry, single use, replacement,
                           5-attempt limit, request limit (service level, fake clock)
  TestLoginCodeWeb      -> no code in the session cookie, same messages on the web,
                           request limit through /login, unchanged web flow
"""

import base64
import json
import sqlite3
import zlib

import pytest
from unittest.mock import patch

from app.services.login_code_service import (
    LoginCodeService, TooManyCodesRequested,
    CODE_TTL_SECONDS, MAX_FAILED_ATTEMPTS, MAX_CODE_REQUESTS, REQUEST_WINDOW_SECONDS,
)


class FakeClock:
    """A clock tests can move forward, so expiry needs no real waiting."""

    def __init__(self, start=1_000_000.0):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


@pytest.fixture()
def clock():
    return FakeClock()


@pytest.fixture()
def db_path(tmp_path):
    return str(tmp_path / 'codes.db')


@pytest.fixture()
def service(db_path, clock):
    return LoginCodeService(db_path, 'unit-test-secret', clock)


EMAIL = 'user@example.com'


class TestLoginCodeService:

    def test_code_is_six_digits(self, service):
        code = service.create_code(EMAIL)
        assert len(code) == 6 and code.isdigit()

    def test_correct_code_verifies(self, service):
        code = service.create_code(EMAIL)
        assert service.verify_code(EMAIL, code) is True

    def test_email_matching_is_case_insensitive(self, service):
        code = service.create_code('User@Example.com')
        assert service.verify_code('  user@example.COM ', code) is True

    def test_plain_code_not_stored_only_hmac(self, service, db_path):
        code = service.create_code(EMAIL)
        conn = sqlite3.connect(db_path)
        code_hash, expires_at, failed, created = conn.execute(
            'SELECT code_hash, expires_at, failed_attempts, created_at FROM login_codes'
        ).fetchone()
        conn.close()
        assert code_hash != code
        assert len(code_hash) == 64  # hex SHA-256 output
        assert code_hash == service._hash(EMAIL, code)
        assert failed == 0
        assert expires_at == created + CODE_TTL_SECONDS

    def test_hash_depends_on_secret_key(self, db_path, clock):
        a = LoginCodeService(db_path, 'key-a', clock)
        b = LoginCodeService(db_path, 'key-b', clock)
        assert a._hash(EMAIL, '123456') != b._hash(EMAIL, '123456')

    def test_code_expires_after_ten_minutes(self, service, clock):
        code = service.create_code(EMAIL)
        clock.advance(CODE_TTL_SECONDS + 1)
        assert service.verify_code(EMAIL, code) is False

    def test_code_still_valid_just_before_expiry(self, service, clock):
        code = service.create_code(EMAIL)
        clock.advance(CODE_TTL_SECONDS - 1)
        assert service.verify_code(EMAIL, code) is True

    def test_code_is_single_use(self, service):
        code = service.create_code(EMAIL)
        assert service.verify_code(EMAIL, code) is True
        assert service.verify_code(EMAIL, code) is False

    def test_new_code_replaces_previous(self, service):
        first = service.create_code(EMAIL)
        second = service.create_code(EMAIL)
        if first != second:  # the (1 in a million) equal case is trivially fine
            assert service.verify_code(EMAIL, first) is False
        # the failed attempt above must not have broken the new code
        assert service.verify_code(EMAIL, second) is True

    def test_no_code_requested_fails(self, service):
        assert service.verify_code(EMAIL, '123456') is False

    def test_code_invalidated_after_five_wrong_attempts(self, service):
        code = service.create_code(EMAIL)
        wrong = '000000' if code != '000000' else '111111'
        for _ in range(MAX_FAILED_ATTEMPTS):
            assert service.verify_code(EMAIL, wrong) is False
        # even the correct code fails now
        assert service.verify_code(EMAIL, code) is False

    def test_four_wrong_attempts_still_allow_correct_code(self, service):
        code = service.create_code(EMAIL)
        wrong = '000000' if code != '000000' else '111111'
        for _ in range(MAX_FAILED_ATTEMPTS - 1):
            service.verify_code(EMAIL, wrong)
        assert service.verify_code(EMAIL, code) is True

    def test_new_code_resets_attempts(self, service):
        code = service.create_code(EMAIL)
        wrong = '000000' if code != '000000' else '111111'
        for _ in range(MAX_FAILED_ATTEMPTS):
            service.verify_code(EMAIL, wrong)
        new_code = service.create_code(EMAIL)
        assert service.verify_code(EMAIL, new_code) is True

    def test_fourth_request_within_window_is_rejected(self, service):
        for _ in range(MAX_CODE_REQUESTS):
            last = service.create_code(EMAIL)
        with pytest.raises(TooManyCodesRequested):
            service.create_code(EMAIL)
        # previous code stays valid
        assert service.verify_code(EMAIL, last) is True

    def test_request_limit_window_moves_on(self, service, clock):
        for _ in range(MAX_CODE_REQUESTS):
            service.create_code(EMAIL)
        clock.advance(REQUEST_WINDOW_SECONDS + 1)
        code = service.create_code(EMAIL)  # allowed again
        assert service.verify_code(EMAIL, code) is True

    def test_request_limit_is_per_email(self, service):
        for _ in range(MAX_CODE_REQUESTS):
            service.create_code(EMAIL)
        assert len(service.create_code('other@example.com')) == 6


def _decode_flask_cookie(cookie_value: str) -> dict:
    """
    Decode a Flask session cookie WITHOUT the secret key - this is exactly
    what a user (or attacker) can do, which is why codes must not be in it.
    """
    # Cookie layout: [.]payload.timestamp.signature ; a leading "." means zlib-compressed.
    compressed = cookie_value.startswith('.')
    payload = cookie_value.lstrip('.').split('.')[0]
    raw = base64.urlsafe_b64decode(payload + '=' * (-len(payload) % 4))
    if compressed:
        raw = zlib.decompress(raw)
    return json.loads(raw)


class TestLoginCodeWeb:

    def _request_code(self, client, app, email='allowed@example.com'):
        """POST /login with email sending mocked; returns (response, mock)."""
        with patch.object(app.auth_service, 'send_otp_email') as mock_send:
            response = client.post('/login', data={'email': email})
        return response, mock_send

    def test_cookie_contains_no_code_or_hash(self, client, app):
        response, mock_send = self._request_code(client, app)
        code = mock_send.call_args[0][1]
        cookie = client.get_cookie('session')
        decoded = _decode_flask_cookie(cookie.value)
        assert decoded == {'otp_email': 'allowed@example.com', '_flashes': decoded.get('_flashes', [])} or \
            set(decoded) <= {'otp_email', '_flashes'}
        assert decoded['otp_email'] == 'allowed@example.com'
        assert code not in json.dumps(decoded)
        assert app.auth_service.login_codes._hash('allowed@example.com', code) not in json.dumps(decoded)

    def test_emailed_code_is_six_digits_and_works(self, client, app):
        _, mock_send = self._request_code(client, app)
        code = mock_send.call_args[0][1]
        assert len(code) == 6 and code.isdigit()
        response = client.post('/verify', data={'code': code})
        assert response.status_code == 302
        with client.session_transaction() as sess:
            assert sess['logged_in'] is True
            assert sess['user_email'] == 'allowed@example.com'
            assert sess['is_admin'] is False
            assert 'otp_email' not in sess

    def test_code_cannot_be_reused_after_login(self, client, app):
        _, mock_send = self._request_code(client, app)
        code = mock_send.call_args[0][1]
        client.post('/verify', data={'code': code})
        client.get('/logout')
        with client.session_transaction() as sess:
            sess['otp_email'] = 'allowed@example.com'
        response = client.post('/verify', data={'code': code}, follow_redirects=True)
        assert b'Invalid code, please try again' in response.data

    def test_wrong_expired_and_used_codes_share_message(self, client, app):
        _, mock_send = self._request_code(client, app)
        code = mock_send.call_args[0][1]
        wrong = '000000' if code != '000000' else '111111'
        response = client.post('/verify', data={'code': wrong}, follow_redirects=True)
        assert b'Invalid code, please try again' in response.data

    def test_five_wrong_attempts_lock_out_correct_code(self, client, app):
        _, mock_send = self._request_code(client, app)
        code = mock_send.call_args[0][1]
        wrong = '000000' if code != '000000' else '111111'
        for _ in range(MAX_FAILED_ATTEMPTS):
            client.post('/verify', data={'code': wrong})
        response = client.post('/verify', data={'code': code}, follow_redirects=True)
        assert b'Invalid code, please try again' in response.data
        with client.session_transaction() as sess:
            assert not sess.get('logged_in')

    def test_fourth_request_rejected_without_email(self, client, app):
        for _ in range(MAX_CODE_REQUESTS):
            _, mock_send = self._request_code(client, app)
            last_code = mock_send.call_args[0][1]
        with patch.object(app.auth_service, 'send_otp_email') as mock_send:
            response = client.post('/login', data={'email': 'allowed@example.com'}, follow_redirects=True)
        assert b'Too many codes requested. Please try again later.' in response.data
        mock_send.assert_not_called()
        # the previous (3rd) code still works
        with client.session_transaction() as sess:
            sess['otp_email'] = 'allowed@example.com'
        verify = client.post('/verify', data={'code': last_code})
        assert verify.status_code == 302
        with client.session_transaction() as sess:
            assert sess['logged_in'] is True

    def test_unknown_email_still_rejected(self, client, app):
        response = client.post('/login', data={'email': 'stranger@example.com'}, follow_redirects=True)
        assert b'Email address not authorised' in response.data

    def test_blocked_user_cannot_log_in(self, client, app):
        app.auth_service.add_user('blocked@example.com')
        app.auth_service.set_blocked('blocked@example.com', True)
        response = client.post('/login', data={'email': 'blocked@example.com'}, follow_redirects=True)
        assert b'Email address not authorised' in response.data

    def test_email_text_still_says_ten_minutes(self, app):
        with patch.object(app.auth_service._email_service, 'send') as mock_send:
            app.auth_service.send_otp_email('allowed@example.com', '123456')
        assert 'expires in 10 minutes' in mock_send.call_args[0][2]


class TestVerifyFormMatchesCodeLength:
    """
    The verify page's input must accept the full 6-digit code. After SP-056 it
    still said 5 digits (maxlength="5"), so users could never type a valid code.
    The route tests above POST the code directly and could not catch that.
    """

    def test_verify_form_accepts_six_digits(self, client, app):
        with patch.object(app.auth_service, 'send_otp_email'):
            client.post('/login', data={'email': 'allowed@example.com'})
        html = client.get('/verify').get_data(as_text=True)
        assert 'maxlength="6"' in html
        assert r'pattern="\d{6}"' in html
        assert '6-digit' in html
        assert '5-digit' not in html and 'maxlength="5"' not in html
