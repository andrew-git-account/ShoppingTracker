"""
Tests for SP-008: Simple Authentication (Route Protection + OTP Flow)

Covers all acceptance criteria:
- Unauthenticated users are redirected to /login
- Unknown email shows "Email address not authorised"
- Allowed email generates OTP and redirects to /verify
- Correct code logs in and redirects to upload page
- Wrong code shows "Invalid code, please try again"
- Logout clears session and redirects to /login

Note: tests that POST to /login with an allowed email mock send_otp_email
so no real SMTP connection is attempted (SP-009 adds real delivery).
"""

from unittest.mock import patch


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------

def _inject_valid_otp(client, app, email='allowed@example.com'):
    """
    Shortcut: create a real login code on the server (SP-056) and put only
    the email in the session, so tests can skip the email-entry step and
    focus on the code-verification step. Returns the plain code to submit.
    """
    code = app.auth_service.create_login_code(email)
    with client.session_transaction() as sess:
        sess['otp_email'] = email
    return code


def _login(client, app):
    """Fully authenticate the test client."""
    code = _inject_valid_otp(client, app)
    client.post('/verify', data={'code': code}, follow_redirects=False)


# ---------------------------------------------------------------------------
# AC1: Unauthenticated redirect
# ---------------------------------------------------------------------------

def test_unauthenticated_root_redirects_to_login(client):
    response = client.get('/')
    assert response.status_code == 302
    assert '/login' in response.headers['Location']


def test_unauthenticated_upload_redirects_to_login(client):
    response = client.get('/upload')
    assert response.status_code == 302
    assert '/login' in response.headers['Location']


def test_unauthenticated_history_redirects_to_login(client):
    response = client.get('/history')
    assert response.status_code == 302
    assert '/login' in response.headers['Location']


def test_login_page_is_publicly_accessible(client):
    response = client.get('/login')
    assert response.status_code == 200


def test_verify_page_is_publicly_accessible_after_otp_stored(client, app):
    _inject_valid_otp(client, app)
    response = client.get('/verify')
    assert response.status_code == 200


def test_login_email_input_has_search_input_class(client):
    response = client.get('/login')
    assert b'id="email"' in response.data
    assert b'class="search-input"' in response.data


def test_verify_code_input_has_search_input_class(client, app):
    _inject_valid_otp(client, app)
    response = client.get('/verify')
    assert b'id="code"' in response.data
    assert b'class="search-input"' in response.data


# ---------------------------------------------------------------------------
# AC2: Unknown email shows correct error
# ---------------------------------------------------------------------------

def test_unknown_email_shows_not_authorised(client):
    response = client.post('/login', data={'email': 'stranger@example.com'}, follow_redirects=True)
    assert response.status_code == 200
    assert b'Email address not authorised' in response.data


# ---------------------------------------------------------------------------
# AC3: Allowed email redirects to verify
# ---------------------------------------------------------------------------

def test_allowed_email_redirects_to_verify(client, app):
    with patch.object(app.auth_service, 'send_otp_email'):
        response = client.post('/login', data={'email': 'allowed@example.com'})
    assert response.status_code == 302
    assert '/verify' in response.headers['Location']


def test_allowed_email_stores_only_email_in_session(client, app):
    """SP-056: the session holds the email being verified, never the code."""
    with patch.object(app.auth_service, 'send_otp_email'):
        client.post('/login', data={'email': 'allowed@example.com'})
    with client.session_transaction() as sess:
        assert sess.get('otp_email') == 'allowed@example.com'
        assert 'otp_code' not in sess
        assert 'otp_expires' not in sess


# ---------------------------------------------------------------------------
# AC4: Correct code grants access
# ---------------------------------------------------------------------------

def test_correct_code_redirects_to_index(client, app):
    code = _inject_valid_otp(client, app)
    response = client.post('/verify', data={'code': code})
    assert response.status_code == 302
    assert response.headers['Location'].endswith('/')


def test_correct_code_sets_logged_in_session(client, app):
    code = _inject_valid_otp(client, app)
    client.post('/verify', data={'code': code})
    with client.session_transaction() as sess:
        assert sess.get('logged_in') is True


def test_admin_login_sets_is_admin_in_session(client, app):
    """SP-020: logging in as an admin-flagged email sets session['is_admin']."""
    code = _inject_valid_otp(client, app, email='admin@example.com')
    client.post('/verify', data={'code': code})
    with client.session_transaction() as sess:
        assert sess.get('is_admin') is True


def test_non_admin_login_does_not_set_is_admin(client, app):
    """SP-020: logging in as a non-admin email leaves session['is_admin'] falsy."""
    code = _inject_valid_otp(client, app)
    client.post('/verify', data={'code': code})
    with client.session_transaction() as sess:
        assert not sess.get('is_admin')


def test_authenticated_user_can_reach_index(client, app):
    _login(client, app)
    response = client.get('/')
    assert response.status_code == 200


# ---------------------------------------------------------------------------
# AC5: Wrong code shows correct error
# ---------------------------------------------------------------------------

def test_wrong_code_shows_error(client, app):
    _inject_valid_otp(client, app)
    response = client.post('/verify', data={'code': '99999'}, follow_redirects=True)
    assert response.status_code == 200
    assert b'Invalid code, please try again' in response.data


def test_wrong_code_does_not_set_logged_in(client, app):
    _inject_valid_otp(client, app)
    client.post('/verify', data={'code': '99999'})
    with client.session_transaction() as sess:
        assert not sess.get('logged_in')


# ---------------------------------------------------------------------------
# AC6: Logout clears session
# ---------------------------------------------------------------------------

def test_logout_redirects_to_login(client, app):
    _login(client, app)
    response = client.get('/logout')
    assert response.status_code == 302
    assert '/login' in response.headers['Location']


def test_after_logout_protected_pages_redirect_to_login(client, app):
    _login(client, app)
    client.get('/logout')
    response = client.get('/')
    assert response.status_code == 302
    assert '/login' in response.headers['Location']
