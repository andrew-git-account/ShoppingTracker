"""
Tests for SP-061: Mobile Devices Page.
"""

import re

import pytest

OWNER = 'test@example.com'          # the logged_in_client's user (see conftest)
OTHER = 'admin@example.com'


@pytest.fixture()
def allowed_owner(app):
    """Make the logged_in_client's user allowed, so their API keys work."""
    app.auth_service.add_user(OWNER)


def _auth(key):
    return {'Authorization': f'Bearer {key}'}


class TestAccess:

    def test_login_required(self, client):
        for response in (client.get('/mobile-devices'), client.post('/mobile-devices/1/revoke')):
            assert response.status_code == 302 and '/login' in response.headers['Location']

    def test_nav_link_for_logged_in_user(self, logged_in_client):
        html = logged_in_client.get('/history').get_data(as_text=True)
        assert 'href="/mobile-devices"' in html

    def test_nav_link_for_admin(self, admin_client):
        assert 'href="/mobile-devices"' in admin_client.get('/history').get_data(as_text=True)

    def test_page_opens(self, logged_in_client):
        assert logged_in_client.get('/mobile-devices').status_code == 200

    def test_nav_tab_is_highlighted_on_the_page(self, logged_in_client):
        html = logged_in_client.get('/mobile-devices').get_data(as_text=True)
        assert re.search(r'href="/mobile-devices" class="active"', html)


class TestListing:

    def test_empty_note(self, logged_in_client):
        assert b'No mobile devices are logged in yet' in logged_in_client.get('/mobile-devices').data

    def test_lists_device_prefix_status_never_full_key(self, logged_in_client, app):
        key = app.api_key_service.create_key(OWNER, 'Pixel 8')
        html = logged_in_client.get('/mobile-devices').get_data(as_text=True)
        assert 'Pixel 8' in html
        assert key[:8] in html
        assert key not in html
        assert 'Last used never' in html
        assert 'Active' in html
        assert 'Revoke' in html

    def test_last_used_date_shown_after_use(self, logged_in_client, app, allowed_owner, client):
        key = app.api_key_service.create_key(OWNER, 'Pixel 8')
        client.get('/api/v1/me', headers=_auth(key))
        html = logged_in_client.get('/mobile-devices').get_data(as_text=True)
        assert 'Last used never' not in html
        assert re.search(r'Last used \d{4}-\d{2}-\d{2}', html)

    def test_newest_first(self, logged_in_client, app):
        app.api_key_service._clock = iter([100.0, 200.0, 300.0]).__next__
        for name in ('First', 'Second', 'Third'):
            app.api_key_service.create_key(OWNER, name)
        html = logged_in_client.get('/mobile-devices').get_data(as_text=True)
        assert html.index('Third') < html.index('Second') < html.index('First')

    def test_only_own_keys_shown_even_for_admin(self, admin_client, app):
        app.api_key_service.create_key(OWNER, 'Not mine')
        app.api_key_service.create_key(OTHER, 'Mine')
        html = admin_client.get('/mobile-devices').get_data(as_text=True)
        assert 'Mine' in html and 'Not mine' not in html

    def test_revoked_key_shows_status_and_no_button(self, logged_in_client, app):
        key = app.api_key_service.create_key(OWNER, 'Old phone')
        app.api_key_service.revoke(app.api_key_service.find_by_key(key)['id'])
        html = logged_in_client.get('/mobile-devices').get_data(as_text=True)
        assert re.search(r'Revoked on \d{4}-\d{2}-\d{2}', html)
        assert '/revoke' not in html


class TestRevoke:

    def test_revoke_then_api_refuses_key(self, logged_in_client, client, app, allowed_owner):
        key = app.api_key_service.create_key(OWNER, 'Pixel 8')
        assert client.get('/api/v1/me', headers=_auth(key)).status_code == 200
        key_id = app.api_key_service.find_by_key(key)['id']
        response = logged_in_client.post(f'/mobile-devices/{key_id}/revoke')
        assert response.status_code == 302 and response.headers['Location'].endswith('/mobile-devices')
        refused = client.get('/api/v1/me', headers=_auth(key))
        assert refused.status_code == 401
        assert refused.get_json()['error'] == 'invalid_api_key'

    def test_confirmation_message_and_confirm_dialog(self, logged_in_client, app):
        key_id = app.api_key_service.find_by_key(app.api_key_service.create_key(OWNER, 'Pixel 8'))['id']
        html = logged_in_client.get('/mobile-devices').get_data(as_text=True)
        assert "onsubmit=\"return confirm(" in html
        page = logged_in_client.post(f'/mobile-devices/{key_id}/revoke', follow_redirects=True)
        assert b'Revoked access for' in page.data and b'Pixel 8' in page.data

    def test_double_revoke_changes_nothing_and_is_not_an_error(self, logged_in_client, app):
        key_id = app.api_key_service.find_by_key(app.api_key_service.create_key(OWNER, 'Pixel 8'))['id']
        logged_in_client.post(f'/mobile-devices/{key_id}/revoke')
        first = app.api_key_service.get_key(key_id)['revoked_at']
        app.api_key_service._clock = lambda: first + 1000
        response = logged_in_client.post(f'/mobile-devices/{key_id}/revoke')
        assert response.status_code == 302
        assert app.api_key_service.get_key(key_id)['revoked_at'] == first

    def test_other_users_key_is_not_found_and_unchanged(self, logged_in_client, app):
        key_id = app.api_key_service.find_by_key(app.api_key_service.create_key(OTHER, 'Theirs'))['id']
        response = logged_in_client.post(f'/mobile-devices/{key_id}/revoke')
        assert response.status_code == 404
        assert app.api_key_service.get_key(key_id)['revoked_at'] is None

    def test_admin_cannot_revoke_someone_elses_key(self, admin_client, app):
        key_id = app.api_key_service.find_by_key(app.api_key_service.create_key(OWNER, 'Theirs'))['id']
        assert admin_client.post(f'/mobile-devices/{key_id}/revoke').status_code == 404
        assert app.api_key_service.get_key(key_id)['revoked_at'] is None

    def test_unknown_id_is_not_found(self, logged_in_client):
        assert logged_in_client.post('/mobile-devices/9999/revoke').status_code == 404

    def test_revoke_requires_post(self, logged_in_client):
        assert logged_in_client.get('/mobile-devices/1/revoke').status_code == 405

    def test_revoke_is_per_key(self, logged_in_client, app):
        a = app.api_key_service.find_by_key(app.api_key_service.create_key(OWNER, 'A'))['id']
        b = app.api_key_service.find_by_key(app.api_key_service.create_key(OWNER, 'B'))['id']
        logged_in_client.post(f'/mobile-devices/{a}/revoke')
        assert app.api_key_service.get_key(b)['revoked_at'] is None
