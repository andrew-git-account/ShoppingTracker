"""
Mobile API routes under /api/v1/ (see SP-057 onwards).

These endpoints always answer with JSON - never an HTML page or a redirect to
/login - because a mobile app cannot use those. The contract is documented in
Specification/MobileApi.md.
"""

from flask import Flask, g, jsonify, request

from .services import EmailDeliveryError, TooManyCodesRequested
from .services.api_key_service import TooManyKeys, MAX_DEVICE_NAME_LENGTH


def api_error(status: int, error: str, message: str):
    """Build the common JSON error answer: {"error": <code>, "message": <text>}."""
    return jsonify({'error': error, 'message': message}), status


def is_api_request() -> bool:
    """True for any request whose path starts with /api/ (these always get JSON)."""
    return request.path.startswith('/api/')


def api_http_error(kind: str):
    """
    The JSON answer for an HTTP error Flask handled itself (SP-058):
    kind is "not_found", "method_not_allowed" or "file_too_large".
    """
    status, message = {
        'not_found': (404, 'This API endpoint does not exist.'),
        'method_not_allowed': (405, 'This HTTP method is not allowed for this endpoint.'),
        'file_too_large': (413, 'The uploaded file is too large.'),
    }[kind]
    return api_error(status, kind, message)


# Paths under /api/v1/ that work without an API key (the login steps). Matched
# by path, not endpoint name, so a wrong method (405) on them is not turned
# into a 401 by the key check.
_PUBLIC_API_PATHS = {'/api/v1/auth/request-code', '/api/v1/auth/verify-code'}


def _json_body() -> dict:
    """The request's JSON body if it is a JSON object, else an empty dict."""
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _clean_email(value) -> str:
    """Return the trimmed email if it looks like one, else an empty string."""
    if not isinstance(value, str):
        return ''
    email = value.strip()
    return email if '@' in email and len(email) <= 254 else ''


def register_api_routes(app: Flask):
    """Register the /api/v1/ routes. Called from create_app()."""

    # ===================================
    # API key authentication (SP-058)
    # ===================================

    @app.before_request
    def require_api_key():
        """
        Runs before every /api/v1/ request except the two login endpoints.

        Looks the key up by its SHA-256 hash and makes the owner the request's
        user (g.api_user_email). A web session cookie is NOT looked at, so a
        browser session alone never authenticates an API call. The key and the
        Authorization header are never logged.
        """
        if not request.path.startswith('/api/v1/') or request.path in _PUBLIC_API_PATHS:
            return None

        header = request.headers.get('Authorization', '')
        parts = header.split(' ')
        if len(parts) != 2 or parts[0].lower() != 'bearer' or not parts[1].strip():
            return _unauthorized('missing_api_key',
                                 'Send your API key as "Authorization: Bearer <key>".')

        key_row = app.api_key_service.find_by_key(parts[1].strip())
        if key_row is None or key_row['revoked_at'] is not None:
            return _unauthorized('invalid_api_key', 'This API key is not valid.')

        # Blocked or removed owner: refuse, but do NOT revoke the key, so it
        # works again if the user is unblocked.
        if not app.auth_service.is_email_allowed(key_row['owner_email']):
            return api_error(403, 'account_blocked', 'This account is blocked.')

        app.api_key_service.mark_used(key_row['id'])
        g.api_user_email = key_row['owner_email'].strip().lower()
        g.api_key_id = key_row['id']
        return None

    def _unauthorized(error: str, message: str):
        response, status = api_error(401, error, message)
        response.headers['WWW-Authenticate'] = 'Bearer'
        return response, status

    @app.errorhandler(405)
    def method_not_allowed_error(error):
        """JSON for /api/ paths; every other path keeps Flask's normal 405 page."""
        if is_api_request():
            return api_http_error('method_not_allowed')
        return error

    @app.route('/api/v1/me', methods=['GET'])
    def api_me():
        """GET -> {"email": "<owner of the key>"}; lets the app check its key still works."""
        return jsonify({'email': g.api_user_email}), 200

    @app.route('/api/v1/auth/request-code', methods=['POST'])
    def api_request_code():
        """
        POST {"email": "..."} -> email a login code.

        Answers 200 {"status": "code_sent"} for allowed AND unknown/blocked
        addresses alike, so the endpoint doesn't reveal which emails exist.
        """
        email = _clean_email(_json_body().get('email'))
        if not email:
            return api_error(400, 'invalid_request', 'A valid "email" is required.')

        if app.auth_service.is_email_allowed(email):
            try:
                code = app.auth_service.create_login_code(email)
            except TooManyCodesRequested:
                return api_error(429, 'too_many_requests',
                                 'Too many codes requested. Please try again later.')
            try:
                app.auth_service.send_otp_email(email, code)
            except EmailDeliveryError:
                return api_error(503, 'email_failed', 'Could not send the code. Please try again.')

        return jsonify({'status': 'code_sent'}), 200

    @app.route('/api/v1/auth/verify-code', methods=['POST'])
    def api_verify_code():
        """
        POST {"email", "code", "device_name"} -> {"api_key", "email"}.

        The full key is shown only in this answer.
        """
        body = _json_body()
        email = _clean_email(body.get('email'))
        code = body.get('code')
        device_name = body.get('device_name')

        if not email or not isinstance(code, str) or not code.strip():
            return api_error(400, 'invalid_request', '"email" and "code" are required.')
        if not isinstance(device_name, str) or not device_name.strip():
            return api_error(400, 'invalid_request', '"device_name" is required.')
        device_name = device_name.strip()
        if len(device_name) > MAX_DEVICE_NAME_LENGTH:
            return api_error(400, 'invalid_request',
                             f'"device_name" must be at most {MAX_DEVICE_NAME_LENGTH} characters.')

        # Wrong, expired, used-up and blocked-user cases all give the same answer.
        if not app.auth_service.verify_login_code(email, code) \
                or not app.auth_service.is_email_allowed(email):
            return api_error(401, 'invalid_code', 'Invalid code, please try again.')

        owner = email.strip().lower()
        try:
            key = app.api_key_service.create_key(owner, device_name)
        except TooManyKeys:
            return api_error(409, 'too_many_keys',
                             'This account has too many mobile devices. '
                             'Revoke one on the Mobile devices page first.')

        return jsonify({'api_key': key, 'email': owner}), 200

    # ===================================
    # Upload a receipt (SP-059)
    # ===================================

    @app.route('/api/v1/receipts', methods=['POST'])
    def api_upload_receipt():
        """
        POST multipart form, photo in the field "receipt".

        Waits until the extraction is finished (about a minute) and answers:
        - 201 {"status": "saved", "receipt": {...}}
        - 422 {"status": "needs_review", ...} - nothing is saved: the app tells
          the user to upload that receipt with the web version instead, because
          reviewing from the phone is not built yet.
        """
        # Reading request.files is where a too-large body raises 413, which the
        # JSON 413 handler turns into {"error": "file_too_large"}.
        file = request.files.get('receipt')
        if file is None or not file.filename:
            return api_error(400, 'no_file', 'Send the receipt photo in the "receipt" form field.')

        if not app.receipt_service.is_allowed_file(file.filename):
            return api_error(415, 'unsupported_file_type', 'Only JPG and PNG photos are supported.')

        # Daily limit (SP-060). Only calls that got this far are counted - the
        # checks above (no file, wrong type, too large, bad key) are free.
        retry_after = app.api_upload_limiter.try_acquire(g.api_user_email, g.api_key_id)
        if retry_after is not None:
            response, status = api_error(
                429, 'daily_limit_reached',
                'Daily upload limit reached. Please try again later.')
            body = response.get_json()
            body['retry_after_seconds'] = retry_after
            response = jsonify(body)
            response.headers['Retry-After'] = str(retry_after)
            return response, status

        try:
            # allow_drafts=False: no draft file is ever created for the API.
            receipt, _draft_id, review_reason = app.receipt_service.process_receipt(
                file, g.api_user_email, allow_drafts=False
            )
        except Exception as e:
            # LLM call failed or its answer could not be read. Nothing was
            # saved, and process_receipt already deleted the photo.
            print(f"API receipt extraction failed: {type(e).__name__}")
            return api_error(502, 'extraction_failed',
                             'Could not read the receipt. Please try again.')

        if review_reason:
            body = {
                'status': 'needs_review',
                'error': 'needs_review',
                'reason': 'invalid' if review_reason == 'invalid' else 'unreconciled',
                'message': 'This receipt needs a review. Please upload it with the web version.',
            }
            return jsonify(body), 422

        return jsonify({
            'status': 'saved',
            'receipt': {
                'id': receipt.receipt_id,
                'store_name': receipt.store_name,
                'purchase_date': receipt.purchase_date,
                'currency': receipt.currency,
                'total_amount': receipt.total_amount,
                'item_count': len(receipt.items),
            },
        }), 201
