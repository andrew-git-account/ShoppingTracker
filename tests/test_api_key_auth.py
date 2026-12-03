"""
Tests for SP-058: API Key Authentication and JSON Errors.
"""

import sqlite3
from unittest.mock import patch

import pytest

ALLOWED = 'allowed@example.com'


@pytest.fixture()
def key(app):
    """A valid API key owned by an allowed user."""
    return app.api_key_service.create_key(ALLOWED, 'Test phone')


def _auth(key):
    return {'Authorization': f'Bearer {key}'}


def _row(app, key):
    from app.services.api_key_service import ApiKeyService
    return app.api_key_service.find_by_key(key)


class TestAuthentication:

    def test_valid_key_returns_owner(self, client, key):
        response = client.get('/api/v1/me', headers=_auth(key))
        assert response.status_code == 200
        assert response.get_json() == {'email': ALLOWED}

    def test_scheme_is_case_insensitive(self, client, key):
        response = client.get('/api/v1/me', headers={'Authorization': f'bearer {key}'})
        assert response.status_code == 200

    @pytest.mark.parametrize('header', [None, '', 'Bearer', 'Bearer ', 'Basic abc', 'abc', 'Bearer a b'])
    def test_missing_or_malformed_header_is_401(self, client, header):
        headers = {} if header is None else {'Authorization': header}
        response = client.get('/api/v1/me', headers=headers)
        assert response.status_code == 401
        assert response.get_json()['error'] == 'missing_api_key'
        assert response.headers['WWW-Authenticate'] == 'Bearer'
        assert 'Location' not in response.headers

    def test_unknown_key_is_401(self, client):
        response = client.get('/api/v1/me', headers=_auth('st_doesnotexist'))
        assert response.status_code == 401
        assert response.get_json()['error'] == 'invalid_api_key'
        assert response.headers['WWW-Authenticate'] == 'Bearer'

    def test_revoked_key_is_401(self, client, app, key):
        app.api_key_service.revoke(_row(app, key)['id'])
        response = client.get('/api/v1/me', headers=_auth(key))
        assert response.status_code == 401
        assert response.get_json()['error'] == 'invalid_api_key'

    def test_blocked_owner_is_403_and_key_not_revoked(self, client, app, key):
        app.auth_service.set_blocked(ALLOWED, True)
        response = client.get('/api/v1/me', headers=_auth(key))
        assert response.status_code == 403
        assert response.get_json()['error'] == 'account_blocked'
        assert _row(app, key)['revoked_at'] is None
        # works again once unblocked
        app.auth_service.set_blocked(ALLOWED, False)
        assert client.get('/api/v1/me', headers=_auth(key)).status_code == 200

    def test_owner_removed_from_allowed_list_is_403(self, client, app):
        app.auth_service.add_user('gone@example.com')
        gone_key = app.api_key_service.create_key('gone@example.com', 'P')
        app.auth_service._storage.save_all_users(
            [u for u in app.auth_service.get_all_users() if u['email'] != 'gone@example.com'])
        response = client.get('/api/v1/me', headers=_auth(gone_key))
        assert response.status_code == 403

    def test_last_used_is_updated(self, client, app, key):
        assert _row(app, key)['last_used_at'] is None
        client.get('/api/v1/me', headers=_auth(key))
        assert _row(app, key)['last_used_at'] is not None

    def test_last_used_not_updated_on_failure(self, client, app, key):
        app.auth_service.set_blocked(ALLOWED, True)
        client.get('/api/v1/me', headers=_auth(key))
        assert _row(app, key)['last_used_at'] is None

    def test_login_endpoints_need_no_key(self, client):
        response = client.post('/api/v1/auth/request-code', json={})
        assert response.status_code == 400  # not 401


class TestCookieVersusKey:

    def test_web_session_does_not_authenticate_api(self, logged_in_client):
        response = logged_in_client.get('/api/v1/me')
        assert response.status_code == 401
        assert response.get_json()['error'] == 'missing_api_key'

    def test_api_key_is_not_accepted_by_web_pages(self, client, key):
        response = client.get('/history', headers=_auth(key))
        assert response.status_code == 302
        assert '/login' in response.headers['Location']


class TestJsonErrors:

    def test_unknown_api_route_is_json_404(self, client, key):
        response = client.get('/api/v1/nothing-here', headers=_auth(key))
        assert response.status_code == 404
        assert response.get_json()['error'] == 'not_found'

    def test_unknown_api_route_outside_v1_is_json_404(self, client):
        response = client.get('/api/v2/whatever')
        assert response.status_code == 404
        assert response.is_json and response.get_json()['error'] == 'not_found'

    def test_wrong_method_is_json_405(self, client, key):
        response = client.post('/api/v1/me', headers=_auth(key))
        assert response.status_code == 405
        assert response.get_json()['error'] == 'method_not_allowed'

    def test_wrong_method_on_login_endpoint_is_json_405(self, client):
        response = client.get('/api/v1/auth/request-code')
        assert response.status_code == 405
        assert response.get_json()['error'] == 'method_not_allowed'

    def test_body_too_large_is_json_413(self, client, app):
        app.config['MAX_CONTENT_LENGTH'] = 50
        response = client.post('/api/v1/auth/request-code', data='x' * 500,
                               content_type='application/json')
        assert response.status_code == 413
        assert response.get_json()['error'] == 'file_too_large'

    def test_pages_outside_api_keep_html_404(self, logged_in_client):
        response = logged_in_client.get('/no-such-page')
        assert response.status_code == 404
        assert not response.is_json
        assert b'Page not found' in response.data

    def test_wrong_method_outside_api_keeps_html_405(self, logged_in_client):
        response = logged_in_client.post('/history')
        assert response.status_code == 405
        assert not response.is_json
