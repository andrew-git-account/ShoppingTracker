"""
Flask routes - HTTP request handlers.

Routes are the "entry points" to our application. They:
1. Receive HTTP requests from the browser
2. Extract data from the request (form data, files, etc.)
3. Call business logic (services)
4. Return HTML responses (render templates)

Routes should be "thin" - they handle HTTP stuff and delegate
the actual work to services.
"""

from collections import defaultdict

from datetime import datetime, timezone
from flask import Flask, abort, render_template, request, redirect, url_for, flash, session
from werkzeug.exceptions import RequestEntityTooLarge
from .models import Receipt, ReceiptItem, Transaction
from .releases import current_version, load_releases
from .api import is_api_request, api_http_error
from .services import EmailDeliveryError, TooManyCodesRequested


# Curated set of common ISO 4217 currency codes offered on the receipt edit
# form (see SP-022). Not exhaustive - the receipt's own currency is always
# added to the dropdown too, so an unusual existing value is never dropped.
_CURRENCY_CODES = [
    'USD', 'EUR', 'GBP', 'CHF', 'JPY', 'CAD', 'AUD', 'CNY', 'INR',
    'SEK', 'NOK', 'DKK', 'PLN', 'CZK', 'HUF', 'RON', 'BGN',
    'TRY', 'BRL', 'MXN', 'ZAR', 'SGD', 'HKD', 'NZD', 'KRW'
]

# Options for the feedback form (see SP-039). Kept in sync by hand with
# templates/base.html's nav tabs - there's no single source both can read
# from without adding an abstraction this app doesn't otherwise need.
_FEEDBACK_MESSAGE_TYPES = ['Bug Report', 'Enhancement Proposal', 'General Feedback']
_FEEDBACK_FUNCTIONALITIES = ['Upload', 'Upload Statement', 'History', 'Statistics', 'LLM Usage', 'Users', 'All', 'None']
_FEEDBACK_FUNCTIONALITY_BY_ENDPOINT = {
    'index': 'Upload', 'upload': 'Upload',
    'upload_statement': 'Upload Statement',
    'history': 'History',
    'statistics': 'Statistics',
    'llm_usage': 'LLM Usage',
    'users': 'Users', 'add_user': 'Users', 'toggle_user_admin': 'Users', 'toggle_user_blocked': 'Users',
}


# Units the edit form offers. models.py normalizes every unit to one of these
# two, so the dropdown matches what the rest of the app understands (SP-052).
_EDIT_UNITS = ('piece', 'kg')


def _price_per_unit_text(price, amount) -> str:
    """
    Price per unit as a 2-decimal string for the edit form: the item's price
    (its line total, see SP-053) divided by its amount. Returns '' if either
    input is unusable - this is display-only (the server never trusts a
    submitted per-unit value, see SP-052), so it must never raise.
    """
    try:
        price, amount = float(price), float(amount)
    except (TypeError, ValueError):
        return ''
    if amount <= 0:
        return ''
    return f"{price / amount:.2f}"


def _rows_subtotal(rows) -> float:
    """
    Best-effort sum of the item totals (price) across non-removed edit-form
    rows, shown as a reference next to Total Price so the user can
    sanity-check their edits. Rows with an unparseable price are skipped
    rather than raising, since this is purely informational and must never
    block rendering the form.
    """
    total = 0.0
    for row in rows:
        if row['removed']:
            continue
        try:
            total += float(row['price'])
        except ValueError:
            continue
    return total


def _rows_from_receipt(receipt) -> list:
    """Build edit-form rows (name/category/amount/unit/price per unit/price/removed) from a receipt's items."""
    return [
        {
            'name': item.name,
            'category': item.category,
            'unit': item.unit,
            'amount': str(item.amount),
            'price_per_unit': _price_per_unit_text(item.price, item.amount),
            'price': str(item.price),
            'removed': False
        }
        for item in receipt.items
    ]


def _parse_edit_form(original, categories, all_categories, user_email):
    """
    Parse a submitted edit form (SP-022's per-row item_name/item_category/
    item_price/item_remove inputs, SP-052's item_unit/item_amount,
    plus currency/total_amount) against an "original" receipt-shaped object,
    and build an updated Receipt.

    `original` supplies everything the form doesn't submit and that isn't
    editable - store_name/purchase_date/tax_amount/discount_amount, plus its
    own receipt_id/saved_at (which may be None for a not-yet-saved draft - see
    SP-023). Works identically for editing an existing saved receipt or a
    draft, since both are represented the same way once loaded into a Receipt.

    Price is the source of truth for an item's money value: the form also has
    a "price per unit" box, but it is only a live-synced convenience in the
    browser and is deliberately ignored here (SP-052) - it is recomputed from
    price/amount for re-rendering. There is no quantity input: an item is an
    amount of a unit with a line-total price, and is saved with quantity 1
    (SP-053).

    `categories` (visible only) is what the dropdown offered; `all_categories`
    (visible + hidden, see SP-041) is what's accepted here as a legitimate
    value - a row already on a hidden category must round-trip unchanged
    when the form is resubmitted, not get silently downgraded to 'Other'
    just because it's no longer offered for *new* selection. The same idea
    applies to a unit: a stored unit outside the dropdown is accepted as long
    as it is the item's own original unit.

    Returns:
        (rows, currency_value, total_value, updated_receipt_or_None, error_message_or_None)
        rows/currency_value/total_value are always the *submitted* values (for
        re-rendering on error without losing the user's edits).
    """
    item_names = request.form.getlist('item_name')
    item_categories = request.form.getlist('item_category')
    item_prices = request.form.getlist('item_price')
    item_units = request.form.getlist('item_unit')
    item_amounts = request.form.getlist('item_amount')
    removed_indices = {int(i) for i in request.form.getlist('item_remove')}
    currency_value = request.form.get('currency', original.currency).strip()
    total_value = request.form.get('total_amount', '')

    def original_item_at(i):
        return original.items[i] if i < len(original.items) else None

    def submitted(values, i, fallback):
        # A short list means the form didn't send that field - use the original.
        return values[i] if i < len(values) else fallback

    rows = []
    for i in range(len(item_names)):
        orig = original_item_at(i)
        price = submitted(item_prices, i, '')
        amount = submitted(item_amounts, i, str(orig.amount) if orig else '1.0')
        rows.append({
            'name': item_names[i],
            'category': submitted(item_categories, i, 'Other'),
            'unit': submitted(item_units, i, orig.unit if orig else 'piece'),
            'amount': amount,
            'price_per_unit': _price_per_unit_text(price, amount),
            'price': price,
            'removed': i in removed_indices
        })

    error_message = None
    new_items = []
    for i, row in enumerate(rows):
        if row['removed']:
            continue
        label = row['name'] or 'item'
        try:
            price = float(row['price'])
        except ValueError:
            error_message = f"Invalid price for '{label}'."
            break
        try:
            amount = float(row['amount'])
        except ValueError:
            amount = 0.0
        if amount <= 0:
            error_message = f"Invalid amount for '{label}'. It must be greater than 0."
            break
        original_item = original_item_at(i)
        allowed_units = set(_EDIT_UNITS)
        if original_item:
            allowed_units.add(original_item.unit)
        if row['unit'] not in allowed_units:
            error_message = f"Invalid unit for '{label}'."
            break
        new_items.append(ReceiptItem(
            name=row['name'].strip(),
            price=price,
            category=row['category'] if row['category'] in all_categories else 'Other',
            amount=amount,
            unit=row['unit']
        ))

    total_amount = None
    if error_message is None:
        try:
            total_amount = float(total_value)
        except ValueError:
            error_message = 'Please enter a valid total amount.'

    updated_receipt = None
    if error_message is None:
        updated_receipt = Receipt(
            items=new_items,
            store_name=original.store_name,
            purchase_date=original.purchase_date,
            tax_amount=original.tax_amount,
            discount_amount=original.discount_amount,
            total_amount=total_amount,
            receipt_id=original.receipt_id,
            saved_at=original.saved_at,
            currency=currency_value or original.currency,
            user_email=user_email,
            linked_transaction_id=original.linked_transaction_id
        )
        is_valid, validate_error = updated_receipt.validate()
        if not is_valid:
            error_message = validate_error

    return rows, currency_value, total_value, updated_receipt, error_message


def _render_edit_form(
    rows, currency_value, total_value, categories, form_action,
    is_draft=False, draft_id=None
):
    """Render templates/edit_receipt.html with the context it needs (see SP-022/SP-023)."""
    return render_template(
        'edit_receipt.html',
        rows=rows,
        currency_value=currency_value,
        total_value=total_value,
        categories=categories,
        currencies=sorted(set(_CURRENCY_CODES) | {currency_value}),
        units=_EDIT_UNITS,
        items_subtotal=_rows_subtotal(rows),
        form_action=form_action,
        is_draft=is_draft,
        draft_id=draft_id
    )


def _parse_statement_edit_form(originals_by_id, categories, all_categories):
    """
    Parse a submitted statement edit form (SP-030's per-row transaction_id/
    description/date/category/is_credit/currency/amount inputs) against the
    statement's own transactions, and build the list of updated Transactions.
    Mirrors _parse_edit_form's parallel-list shape for receipt items, but each
    row is its own independently-addressable Transaction record (identified by
    a hidden transaction_id) rather than a sub-item of one parent record.

    originals_by_id: {transaction_id: Transaction} - already ownership-scoped
    by the caller (only this statement's transactions, owned by this user), so
    a transaction_id not found here (tampered or foreign) is simply an invalid
    row, never a database lookup.

    `categories` (visible only) is what the dropdown offered; `all_categories`
    (visible + hidden, see SP-041) is what's accepted here as a legitimate
    value - see _parse_edit_form's docstring for why this split matters.

    Returns:
        (rows, updated_transactions_or_None, error_message_or_None)
        rows is always the *submitted* values (for re-rendering on error).
        All-or-nothing: if any row fails, updated_transactions is None and
        nothing is saved - same atomic-save behavior as receipt item editing.
    """
    transaction_ids = request.form.getlist('transaction_id')
    descriptions = request.form.getlist('description')
    dates = request.form.getlist('date')
    categories_submitted = request.form.getlist('category')
    # is_credit is a checkbox per row (value=row index, same convention as
    # edit_receipt.html's item_remove) - only checked rows are submitted at
    # all, so direction is unconditionally 'debit' or 'credit' with no
    # invalid-value case to fall back from.
    credit_row_indices = {int(i) for i in request.form.getlist('is_credit')}
    currencies = request.form.getlist('currency')
    amounts = request.form.getlist('amount')

    rows = []
    updated_transactions = []
    error_message = None

    for i, tid in enumerate(transaction_ids):
        direction = 'credit' if i in credit_row_indices else 'debit'
        row = {
            'transaction_id': tid,
            'description': descriptions[i] if i < len(descriptions) else '',
            'date': dates[i] if i < len(dates) else '',
            'category': categories_submitted[i] if i < len(categories_submitted) else 'Other',
            'direction': direction,
            'currency': currencies[i] if i < len(currencies) else 'USD',
            'amount': amounts[i] if i < len(amounts) else '',
        }
        rows.append(row)

        original = originals_by_id.get(tid)
        if not original:
            error_message = error_message or f"Row {i + 1}: transaction not found."
            continue

        # Category is a <select> in the form, so an out-of-list value here
        # means a hand-crafted request - fall back the same way
        # StatementService.process_statement() already does for extracted
        # values, rather than rejecting the whole form over it. Checked
        # against all_categories (not just the visible dropdown list) so a
        # row already on a hidden category round-trips unchanged (SP-041).
        category = row['category'] if row['category'] in all_categories else 'Other'

        try:
            amount = float(row['amount'])
        except ValueError:
            error_message = error_message or f"Row {i + 1}: please enter a valid amount."
            continue

        updated = Transaction(
            date=row['date'] or None,
            description=row['description'],
            amount=amount,
            currency=row['currency'] or original.currency,
            direction=direction,
            category=category,
            source=original.source,
            statement_id=original.statement_id,
            transaction_id=original.transaction_id,
            saved_at=original.saved_at,
            user_email=original.user_email,
            is_deleted=original.is_deleted,
            excluded_from_stats=original.excluded_from_stats
        )
        is_valid, validate_error = updated.validate()
        if not is_valid:
            error_message = error_message or f"Row {i + 1}: {validate_error}"
            continue

        updated_transactions.append(updated)

    if error_message:
        return rows, None, error_message
    return rows, updated_transactions, None


def _render_statement_edit_form(rows, categories, form_action):
    """Render templates/edit_statement.html with the context it needs (see SP-030)."""
    row_currencies = {row['currency'] for row in rows}
    return render_template(
        'edit_statement.html',
        rows=rows,
        categories=categories,
        currencies=sorted(set(_CURRENCY_CODES) | row_currencies),
        form_action=form_action
    )


def _month_key(date_str: str) -> str:
    """
    YYYY-MM key used to group a receipt or transaction by month.

    Callers supply the date string themselves - a receipt's
    purchase_date-or-saved_at fallback, or a transaction's date-or-saved_at
    fallback (see SP-028) - since a Transaction has no purchase_date field.
    """
    return date_str[:7]


def _already_linked_receipt_ids(receipt_service, user_email: str, excluding_transaction_id: str) -> set:
    """
    Receipt IDs already linked to some *other* transaction (see SP-037) -
    reused so manual linking (SP-027) can't violate the one-receipt-per-
    transaction rule automatic matching already enforces. excluding_transaction_id
    lets a receipt already linked to *this* transaction be re-offered/
    re-accepted (e.g. revisiting the link page for an already-linked
    transaction) rather than treated as a conflict with itself.
    """
    return {
        r.receipt_id
        for r in receipt_service.get_all_receipts(user_email)
        if r.linked_transaction_id and r.linked_transaction_id != excluding_transaction_id
    }


def _refresh_valid_categories(app: Flask) -> None:
    """
    Re-read the visible category list from the DB and push it onto every
    service that cached it at startup (see SP-041). LLMService/ReceiptService/
    StatementService each read self.valid_categories fresh on every call, so
    reassigning the attribute here is enough - no service restart needed for
    an add/rename/hide/unhide to take effect immediately.
    """
    visible = app.category_service.get_visible_category_names()
    app.receipt_service.valid_categories = visible
    app.statement_service.valid_categories = visible
    app.receipt_service.llm_service.valid_categories = visible


def register_routes(app: Flask):
    """
    Register all routes with the Flask app.

    Args:
        app (Flask): Flask application instance

    Note: We define routes inside this function so they have access
          to the app instance and its attached services.
    """

    # ===================================
    # Authentication guard
    # ===================================

    # Routes that don't require a login — everything else is protected
    _PUBLIC_ENDPOINTS = {'login', 'verify', 'static'}

    @app.before_request
    def require_login():
        """
        Runs before every request. Redirects to /login if the user is not
        authenticated, unless they're already on a public page.

        Also requires session['user_email'] (see SP-005) - a session that
        predates per-user receipt scoping would have logged_in=True but no
        user_email, so this forces a clean re-login instead of silently
        showing an empty history.
        """
        if request.endpoint in _PUBLIC_ENDPOINTS:
            return  # Allow through without checking

        # The mobile API (/api/...) has its own authentication and always
        # answers JSON, never a redirect to the HTML login page (SP-057/058).
        if request.path.startswith('/api/'):
            return

        if not session.get('logged_in') or not session.get('user_email'):
            return redirect(url_for('login'))

    # ===================================
    # Release version (see SP-046)
    # ===================================

    @app.context_processor
    def inject_version():
        """
        Makes `app_version` available in every template (the footer in
        base.html is on every page, including the login page). The file is
        tiny, so reading it per request is cheap, and it means a changed
        file (or a different one in tests) takes effect immediately.
        """
        releases = load_releases(app.config['RELEASES_FILE'])
        return {'app_version': current_version(releases)}

    @app.route('/whats-new')
    def whats_new():
        """
        GET /whats-new -> list of all releases, newest first.

        Not in _PUBLIC_ENDPOINTS, so the require_login guard above already
        redirects anonymous visitors to /login. No admin check: every
        logged-in user may see it.
        """
        releases = load_releases(app.config['RELEASES_FILE'])
        return render_template('whats_new.html', releases=releases)

    # ===================================
    # Login — step 1: enter email
    # ===================================

    @app.route('/login', methods=['GET', 'POST'])
    def login():
        """
        GET  /login -> Show the email entry form.
        POST /login -> Check email against allowed list; if allowed, generate
                       OTP, log it, and redirect to /verify.
        """
        # Already logged in? Go straight to the app. Also require user_email
        # (see SP-005) - a stale session missing it would otherwise bounce
        # forever between here and the before_request guard in an infinite
        # redirect loop, since the guard treats that session as not fully
        # logged in but this check alone wouldn't.
        if session.get('logged_in') and session.get('user_email'):
            return redirect(url_for('index'))

        if request.method == 'GET':
            return render_template('login.html')

        email = request.form.get('email', '').strip()

        if not email:
            flash('Please enter your email address.', 'error')
            return render_template('login.html')

        if not app.auth_service.is_email_allowed(email):
            flash('Email address not authorised', 'error')
            return render_template('login.html')

        # Create the code on the server (only a hash is stored - SP-056). The
        # session keeps just the email being verified, never the code.
        try:
            otp = app.auth_service.create_login_code(email)
        except TooManyCodesRequested:
            flash('Too many codes requested. Please try again later.', 'error')
            return render_template('login.html')
        session['otp_email'] = email.strip().lower()

        # Send OTP by email; show a friendly error if SMTP fails
        try:
            app.auth_service.send_otp_email(email, otp)
        except EmailDeliveryError:
            flash('Could not send code — please try again', 'error')
            return render_template('login.html')

        flash(f'A login code has been sent to {email}.', 'info')
        return redirect(url_for('verify'))

    # ===================================
    # Verify — step 2: enter OTP code
    # ===================================

    @app.route('/verify', methods=['GET', 'POST'])
    def verify():
        """
        GET  /verify -> Show the code entry form.
        POST /verify -> Validate submitted code; on success mark session as
                        logged in and redirect to the upload page.
        """
        # Must have started the login flow (email stored in session)
        if not session.get('otp_email'):
            return redirect(url_for('login'))

        if request.method == 'GET':
            return render_template('verify.html', email=session.get('otp_email'))

        code = request.form.get('code', '').strip()

        if not code:
            flash('Please enter the code.', 'error')
            return render_template('verify.html', email=session.get('otp_email'))

        if not app.auth_service.verify_login_code(session.get('otp_email'), code):
            flash('Invalid code, please try again', 'error')
            return render_template('verify.html', email=session.get('otp_email'))

        # Code is correct (and now used up on the server) - mark the session as
        # authenticated and drop the pending email.
        # user_email must be captured before otp_email is popped,
        # since it's how every route scopes receipts to their owner (see SP-005).
        session['logged_in'] = True
        session['user_email'] = session.get('otp_email')
        # is_admin is cached in session at login (see SP-020) - same trust model
        # as user_email/logged_in; a flag change takes effect on next login.
        session['is_admin'] = app.auth_service.is_admin(session['user_email'])
        session.pop('otp_email', None)

        return redirect(url_for('index'))

    # ===================================
    # Logout
    # ===================================

    @app.route('/logout')
    def logout():
        """Clear the session and return to the login page."""
        session.clear()
        flash('You have been logged out.', 'info')
        return redirect(url_for('login'))

    # ===================================
    # Home / Upload Page
    # ===================================

    @app.route('/')
    def index():
        """
        Home page - shows upload form.

        GET / → Returns upload.html template

        This is the default page users see when they visit the app.
        """
        return render_template('upload.html')

    @app.route('/upload', methods=['GET', 'POST'])
    def upload():
        """
        Upload receipt page.

        GET /upload → Shows upload form
        POST /upload → Processes uploaded receipt

        Flow for POST:
        1. Validate file was uploaded
        2. Process receipt with ReceiptService
        3. Show success message
        4. Redirect to history page
        """
        if request.method == 'GET':
            # Show the upload form
            return render_template('upload.html')

        # POST request - process uploaded file
        try:
            # Check if file was uploaded
            if 'receipt' not in request.files:
                flash('No file uploaded. Please select a file.', 'error')
                return redirect(url_for('upload'))

            file = request.files['receipt']

            # Check if user actually selected a file
            # (file.filename is empty string if no file selected)
            if file.filename == '':
                flash('No file selected. Please choose a file.', 'error')
                return redirect(url_for('upload'))

            # Process the receipt
            # This does all the work: validate, extract data, save to DB (or,
            # if review is needed - checkbox checked, invalid data, or an
            # unreconciled total - write a draft for review instead: SP-023/024)
            edit_before_save = request.form.get('edit_before_save') == 'on'
            receipt, draft_id, review_reason = app.receipt_service.process_receipt(
                file, session['user_email'], edit_before_save=edit_before_save
            )

            if draft_id:
                if review_reason == 'invalid':
                    flash('This receipt has a problem — please review and fix it before saving.', 'error')
                elif review_reason == 'unreconciled':
                    flash(
                        "We couldn't fully verify this receipt's totals — "
                        "please double-check the items and total before saving.",
                        'error'
                    )
                else:
                    flash('Review the extracted receipt before saving.', 'info')
                return redirect(url_for('receipt_draft_edit', draft_id=draft_id))

            # Show success message
            flash(
                f'Receipt processed successfully! '
                f'Found {len(receipt.items)} items totaling {receipt.currency} {receipt.total_amount:.2f}',
                'success'
            )

            # Redirect to history page to see the result
            return redirect(url_for('history'))

        except ValueError as e:
            # Validation errors (invalid file type, invalid data, etc.)
            flash(f'Error: {str(e)}', 'error')
            return redirect(url_for('upload'))

        except RequestEntityTooLarge:
            # File too large (exceeds MAX_CONTENT_LENGTH)
            flash('Error: File is too large. Maximum size is 15MB.', 'error')
            return redirect(url_for('upload'))

        except Exception as e:
            # Unexpected errors
            print(f"Error processing receipt: {e}")
            flash(
                'An error occurred while processing the receipt. Please try again.',
                'error'
            )
            return redirect(url_for('upload'))

    # ===================================
    # Upload Statement Page (SP-025)
    # ===================================

    @app.route('/upload-statement', methods=['GET', 'POST'])
    def upload_statement():
        """
        Upload a bank or credit-card statement page.

        GET /upload-statement  -> Shows upload form
        POST /upload-statement -> Extracts transactions from the uploaded PDF

        A separate page/route from receipt upload (SP-025) - statements are a
        different data source (PDF, multiple transactions per file, no
        itemization) with their own dedicated LLM extraction call.
        """
        if request.method == 'GET':
            return render_template('upload_statement.html')

        try:
            if 'statement' not in request.files:
                flash('No file uploaded. Please select a file.', 'error')
                return redirect(url_for('upload_statement'))

            file = request.files['statement']

            if file.filename == '':
                flash('No file selected. Please choose a file.', 'error')
                return redirect(url_for('upload_statement'))

            source = request.form.get('source')
            if source not in ('bank', 'card'):
                flash('Please select whether this is a bank or credit card statement.', 'error')
                return redirect(url_for('upload_statement'))

            transactions = app.statement_service.process_statement(file, session['user_email'], source)

            flash(f'Found {len(transactions)} transactions.', 'success')
            return redirect(url_for('history'))

        except ValueError as e:
            flash(f'Error: {str(e)}', 'error')
            return redirect(url_for('upload_statement'))

        except RequestEntityTooLarge:
            flash('Error: File is too large.', 'error')
            return redirect(url_for('upload_statement'))

        except Exception as e:
            print(f"Error processing statement: {e}")
            flash(
                'An error occurred while processing the statement. Please try again.',
                'error'
            )
            return redirect(url_for('upload_statement'))

    # ===================================
    # History Page
    # ===================================

    @app.route('/history')
    def history():
        """
        Receipt history page.

        GET /history           → Shows all receipts grouped by month
        GET /history?q=<term>  → Shows every item (across all receipts) whose
                                  name matches <term> (min 3 characters)

        In the normal view, receipts are shown in expandable cards, grouped
        by YYYY-MM, newest-first. In search mode, results are a flat list of
        matching items (not receipt cards) with no subtotal/total, since the
        goal is comparing prices for the same item across different
        purchases rather than reviewing whole receipts.
        """
        # Raw value always goes back into the search box, even if too short
        search_input_value = request.args.get('q', '')
        search_term = search_input_value.strip()

        try:
            receipts = app.receipt_service.get_all_receipts(session['user_email'])

            if search_term and len(search_term) < 3:
                flash('Search term must be at least 3 characters.', 'error')
                search_term = ''

            if search_term:
                term_lower = search_term.lower()
                results = []
                for receipt in receipts:
                    for item in receipt.items:
                        if term_lower in item.name.lower():
                            results.append({
                                'name': item.name,
                                'price': item.price,
                                'quantity': item.quantity,
                                'price_per_unit': item.price_per_unit,
                                'unit': item.unit,
                                'currency': receipt.currency,
                                'store_name': receipt.store_name or 'Unknown Store',
                                'date': receipt.purchase_date or receipt.saved_at[:10],
                            })

                # Sort by item name then price-per-unit so identical items land
                # next to each other with the cheapest first - that's the whole
                # point of search, comparing prices for the same kind of item
                results.sort(key=lambda r: (r['name'].lower(), r['price_per_unit']))

                return render_template(
                    'history.html',
                    search_mode=True,
                    search_term=search_term,
                    search_input_value=search_input_value,
                    search_results=results
                )

            # Normal view: get total count
            total_count = app.receipt_service.get_receipts_count(session['user_email'])

            # Transactions (SP-029) are shown as one card per statement
            # upload - grouped by statement_id, the same relationship a
            # receipt has to its items - interleaved with receipts by date.
            # Not deduplicated against a linked receipt, since History is a
            # complete record.
            transactions = app.transaction_service.get_all_transactions(session['user_email'])

            # A transaction is "linked" if at least one receipt has it as its
            # linked_transaction_id (see SP-037) - computed once so the
            # template can check membership per row instead of a per-row query.
            linked_transaction_ids = {r.linked_transaction_id for r in receipts if r.linked_transaction_id}

            statements_by_id = defaultdict(list)
            for transaction in transactions:
                statements_by_id[transaction.statement_id].append(transaction)

            statement_entries = []
            for statement_id, txns in statements_by_id.items():
                txns_sorted = sorted(txns, key=lambda t: t.date, reverse=True)
                statement_entries.append({
                    'kind': 'statement',
                    'statement_id': statement_id,
                    'source': txns_sorted[0].source,
                    'transactions': txns_sorted,
                    'date_from': txns_sorted[-1].date,
                    'date_to': txns_sorted[0].date,
                    'date': txns_sorted[0].date
                })

            # Group receipts and statement cards together by month (YYYY-MM) -
            # a union of both, so a month with only statements still gets a group
            grouped = defaultdict(list)
            for receipt in receipts:
                grouped[_month_key(receipt.purchase_date or receipt.saved_at[:10])].append({'kind': 'receipt', 'receipt': receipt, 'date': receipt.purchase_date or receipt.saved_at[:10]})
            for entry in statement_entries:
                grouped[entry['date'][:7]].append(entry)

            # Sort groups newest-first (descending), and entries within each group by date descending
            sorted_groups = []
            for month_key in sorted(grouped.keys(), reverse=True):
                entries_in_month = grouped[month_key]
                entries_in_month.sort(key=lambda e: e['date'], reverse=True)
                sorted_groups.append({
                    'month': month_key,
                    'entries': entries_in_month
                })

            # Render history page with grouped receipts
            return render_template(
                'history.html',
                grouped_receipts=sorted_groups,
                total_count=total_count,
                search_mode=False,
                search_input_value=search_input_value,
                linked_transaction_ids=linked_transaction_ids
            )

        except Exception as e:
            print(f"Error loading history: {e}")
            flash('Error loading receipt history.', 'error')
            return render_template(
                'history.html',
                grouped_receipts=[],
                total_count=0,
                search_mode=False,
                linked_transaction_ids=set(),
                search_input_value=search_input_value
            )

    # ===================================
    # Statistics Page
    # ===================================

    @app.route('/statistics')
    def statistics():
        """
        Shopping statistics page.

        GET /statistics                -> Category breakdown for the most recent month
        GET /statistics?month=YYYY-MM  -> Category breakdown for the selected month

        Shows, for a chosen month, how much was spent per category and what
        percentage of that currency's total spend each category represents.

        Receipts can be in different currencies, so amounts are grouped by
        currency first — summing across currencies would produce a meaningless
        total. Each currency gets its own subtotal and its categories'
        percentages are relative to that subtotal, not the whole month.
        """
        try:
            receipts = app.receipt_service.get_all_receipts(session['user_email'])

            # Unlinked debit transactions count as their own un-itemized spend,
            # merged into the same per-category breakdown by their own category
            # field (SP-025 already assigns one, same vocabulary receipt items
            # use) - see SP-028. A linked transaction contributes nothing here;
            # its receipt(s) already account for that money at the item level
            # (see SP-037 - "linked" now means at least one receipt has this
            # transaction's id as its linked_transaction_id). A credit (refund,
            # incoming transfer, salary) isn't spend either way. A transaction
            # the user has flagged excluded_from_stats (SP-042 - e.g. a transfer
            # between their own accounts, which is an unlinked debit but isn't
            # real spending) is skipped here too, though it's otherwise
            # untouched everywhere else (History, statement edit).
            transactions = app.transaction_service.get_all_transactions(session['user_email'])
            linked_transaction_ids = {r.linked_transaction_id for r in receipts if r.linked_transaction_id}
            unlinked_debit_transactions = [
                t for t in transactions
                if t.direction == 'debit'
                and t.transaction_id not in linked_transaction_ids
                and not t.excluded_from_stats
            ]

            # Months that have receipts and/or unlinked debit transactions, newest first
            receipt_months = {_month_key(r.purchase_date or r.saved_at[:10]) for r in receipts}
            transaction_months = {_month_key(t.date or t.saved_at[:10]) for t in unlinked_debit_transactions}
            months = sorted(receipt_months | transaction_months, reverse=True)

            # Pick the requested month if it exists, otherwise the most recent one
            selected_month = request.args.get('month')
            if selected_month not in months:
                selected_month = months[0] if months else None

            # Sum item totals per category, grouped by currency: {currency: {category: amount}}
            totals_by_currency = defaultdict(lambda: defaultdict(float))
            if selected_month:
                for receipt in receipts:
                    if _month_key(receipt.purchase_date or receipt.saved_at[:10]) != selected_month:
                        continue
                    # category_spend() already subtracts a receipt-level discount
                    # when it explains the receipt total (SP-055).
                    for category, amount in receipt.category_spend().items():
                        totals_by_currency[receipt.currency][category] += amount

                for transaction in unlinked_debit_transactions:
                    if _month_key(transaction.date or transaction.saved_at[:10]) != selected_month:
                        continue
                    totals_by_currency[transaction.currency][transaction.category] += transaction.amount

            # Build one group per currency, each with its own total and category breakdown
            currency_groups = []
            for currency in sorted(totals_by_currency.keys()):
                category_totals = totals_by_currency[currency]
                currency_total = sum(category_totals.values())

                categories = []
                for name, amount in sorted(category_totals.items(), key=lambda kv: kv[1], reverse=True):
                    percentage = (amount / currency_total * 100) if currency_total else 0.0
                    categories.append({
                        'name': name,
                        'amount': amount,
                        'percentage': percentage
                    })

                currency_groups.append({
                    'currency': currency,
                    'total': currency_total,
                    'categories': categories
                })

            return render_template(
                'statistics.html',
                months=months,
                selected_month=selected_month,
                currency_groups=currency_groups
            )

        except Exception as e:
            print(f"Error loading statistics: {e}")
            flash('Error loading statistics.', 'error')
            return render_template(
                'statistics.html',
                months=[],
                selected_month=None,
                currency_groups=[]
            )

    # ===================================
    # LLM Usage Page (Admin only)
    # ===================================

    @app.route('/llm-usage')
    def llm_usage():
        """
        Admin-only page showing LLM (Claude API) usage and cost stats.

        GET /llm-usage                            -> All users, all time
        GET /llm-usage?user=<email>                -> One user's totals
        GET /llm-usage?month=YYYY-MM               -> One month's totals
        GET /llm-usage?user=<email>&month=YYYY-MM  -> Both filters combined

        Distinct from the shopping /statistics page — this tracks LLM API
        usage/cost, not purchase spending. See SP-020.
        """
        if not session.get('is_admin'):
            flash('You do not have access to that page.', 'error')
            return redirect(url_for('index'))

        try:
            records = app.usage_log_db.get_all_records()

            # Dropdown option lists always come from the full unfiltered set
            users = sorted({r['user_email'] for r in records})
            months = sorted({r['timestamp'][:7] for r in records}, reverse=True)

            selected_user = request.args.get('user', '')
            selected_month = request.args.get('month', '')

            filtered = records
            if selected_user:
                filtered = [r for r in filtered if r['user_email'] == selected_user]
            if selected_month:
                filtered = [r for r in filtered if r['timestamp'][:7] == selected_month]

            total_requests = len(filtered)
            total_cost = sum(r['cost_usd'] for r in filtered)
            retry_count = sum(1 for r in filtered if r['is_retry'])
            success_count = sum(1 for r in filtered if r['success'])
            retry_rate = (retry_count / total_requests * 100) if total_requests else 0.0
            success_rate = (success_count / total_requests * 100) if total_requests else 0.0

            return render_template(
                'llm_usage.html',
                users=users,
                months=months,
                selected_user=selected_user,
                selected_month=selected_month,
                total_requests=total_requests,
                total_cost=total_cost,
                retry_rate=retry_rate,
                success_rate=success_rate
            )

        except Exception as e:
            print(f"Error loading LLM usage stats: {e}")
            flash('Error loading LLM usage stats.', 'error')
            return render_template(
                'llm_usage.html',
                users=[],
                months=[],
                selected_user='',
                selected_month='',
                total_requests=0,
                total_cost=0.0,
                retry_rate=0.0,
                success_rate=0.0
            )

    # ===================================
    # User Management Page (Admin only)
    # ===================================

    # ===================================
    # Mobile devices (SP-061)
    # ===================================

    def _format_key_time(timestamp):
        """Unix time -> 'YYYY-MM-DD' (UTC), or None if the time is not set."""
        if timestamp is None:
            return None
        return datetime.fromtimestamp(timestamp, tz=timezone.utc).strftime('%Y-%m-%d')

    @app.route('/mobile-devices')
    def mobile_devices():
        """
        GET /mobile-devices -> the logged-in user's API keys (phones logged in
        through the mobile app), newest first. Only the key's short display
        prefix is shown, never the full key (the server doesn't even have it).
        Every logged-in user sees only their OWN keys, admins included.
        """
        keys = [
            {
                'id': k['id'],
                'device_name': k['device_name'],
                'key_prefix': k['key_prefix'],
                'created': _format_key_time(k['created_at']),
                'last_used': _format_key_time(k['last_used_at']),
                'revoked': _format_key_time(k['revoked_at']),
                'is_revoked': k['revoked_at'] is not None,
            }
            for k in app.api_key_service.list_keys(session['user_email'])
        ]
        return render_template('mobile_devices.html', keys=keys)

    @app.route('/mobile-devices/<int:key_id>/revoke', methods=['POST'])
    def revoke_mobile_device(key_id):
        """
        POST -> revoke one of the user's keys. The API then refuses it with
        401 invalid_api_key. A key that doesn't exist and one that belongs to
        someone else look exactly the same (404), so ids can't be probed.
        Revoking an already revoked key changes nothing and is not an error.
        """
        key = app.api_key_service.get_key(key_id)
        if key is None or key['owner_email'].lower() != session['user_email'].lower():
            abort(404)

        if key['revoked_at'] is None:
            app.api_key_service.revoke(key_id)
        flash(f"Revoked access for \"{key['device_name']}\".", 'success')
        return redirect(url_for('mobile_devices'))

    @app.route('/users')
    def users():
        """
        Admin-only page listing every allowed user, with actions to add a
        user, and toggle their admin/blocked flags. See SP-021.
        """
        if not session.get('is_admin'):
            flash('You do not have access to that page.', 'error')
            return redirect(url_for('index'))

        try:
            return render_template('users.html', users=app.auth_service.get_all_users())
        except Exception as e:
            print(f"Error loading users page: {e}")
            flash('Error loading users page.', 'error')
            return render_template('users.html', users=[])

    @app.route('/users/add', methods=['POST'])
    def add_user():
        """Admin-only: add a new allowed user by email. See SP-021."""
        if not session.get('is_admin'):
            flash('You do not have access to that page.', 'error')
            return redirect(url_for('index'))

        email = request.form.get('email', '')
        success, error = app.auth_service.add_user(email)
        if success:
            flash(f'Added {email.strip()}.', 'success')
        else:
            flash(error, 'error')
        return redirect(url_for('users'))

    @app.route('/users/<email>/toggle-admin', methods=['POST'])
    def toggle_user_admin(email):
        """Admin-only: flip a user's admin flag. See SP-021."""
        if not session.get('is_admin'):
            flash('You do not have access to that page.', 'error')
            return redirect(url_for('index'))

        success, error = app.auth_service.toggle_admin(email)
        if not success:
            flash(error, 'error')
        return redirect(url_for('users'))

    @app.route('/users/<email>/toggle-blocked', methods=['POST'])
    def toggle_user_blocked(email):
        """Admin-only: flip a user's blocked flag. See SP-021."""
        if not session.get('is_admin'):
            flash('You do not have access to that page.', 'error')
            return redirect(url_for('index'))

        success, error = app.auth_service.toggle_blocked(email)
        if not success:
            flash(error, 'error')
        return redirect(url_for('users'))

    # ===================================
    # Category Management Page (Admin only)
    # ===================================

    @app.route('/categories')
    def manage_categories():
        """
        Admin-only page listing every category (visible and hidden), with
        actions to add, rename, and hide/unhide. See SP-041.
        """
        if not session.get('is_admin'):
            flash('You do not have access to that page.', 'error')
            return redirect(url_for('index'))

        return render_template('categories.html', categories=app.category_service.get_all_categories())

    @app.route('/categories/add', methods=['POST'])
    def add_category():
        """Admin-only: add a new category. See SP-041."""
        if not session.get('is_admin'):
            flash('You do not have access to that page.', 'error')
            return redirect(url_for('index'))

        name = request.form.get('name', '')
        success, error = app.category_service.add_category(name)
        if success:
            flash(f'Added {name.strip()}.', 'success')
            _refresh_valid_categories(app)
        else:
            flash(error, 'error')
        return redirect(url_for('manage_categories'))

    @app.route('/categories/<int:category_id>/rename', methods=['POST'])
    def rename_category(category_id):
        """Admin-only: rename a category. See SP-041.

        Every receipt item/transaction already using this category shows the
        new name immediately - they reference categories.id (SP-044), not
        this name, so there's no cascade to run.
        """
        if not session.get('is_admin'):
            flash('You do not have access to that page.', 'error')
            return redirect(url_for('index'))

        new_name = request.form.get('name', '')
        success, error = app.category_service.rename_category(category_id, new_name)
        if success:
            flash('Category renamed.', 'success')
            _refresh_valid_categories(app)
        else:
            flash(error, 'error')
        return redirect(url_for('manage_categories'))

    @app.route('/categories/<int:category_id>/toggle-hidden', methods=['POST'])
    def toggle_category_hidden(category_id):
        """Admin-only: flip a category's hidden flag. See SP-041."""
        if not session.get('is_admin'):
            flash('You do not have access to that page.', 'error')
            return redirect(url_for('index'))

        success, error = app.category_service.toggle_hidden(category_id)
        if success:
            _refresh_valid_categories(app)
        else:
            flash(error, 'error')
        return redirect(url_for('manage_categories'))

    # ===================================
    # Receipt Detail Page (Optional)
    # ===================================

    @app.route('/receipt/<receipt_id>')
    def receipt_detail(receipt_id: str):
        """
        Individual receipt detail page.

        GET /receipt/<id> → Shows single receipt

        This is optional - mainly useful if you want a dedicated
        page for each receipt (e.g., for sharing links).
        """
        try:
            receipt = app.receipt_service.get_receipt_by_id(receipt_id, session['user_email'])

            if not receipt:
                flash('Receipt not found.', 'error')
                return redirect(url_for('history'))

            return render_template('receipt_detail.html', receipt=receipt)

        except Exception as e:
            print(f"Error loading receipt: {e}")
            flash('Error loading receipt.', 'error')
            return redirect(url_for('history'))

    # ===================================
    # Edit Receipt
    # ===================================

    @app.route('/receipt/<receipt_id>/edit', methods=['GET', 'POST'])
    def receipt_edit(receipt_id: str):
        """
        Edit an existing receipt's items (name/category/price), currency, and
        total - or remove individual items entirely. See SP-022.

        GET  /receipt/<id>/edit -> Shows the edit form pre-filled with current data.
        POST /receipt/<id>/edit -> Validates and saves changes in place, or
                                    re-renders the form with the user's submitted
                                    values preserved if validation fails.

        Editing is restricted to the receipt's owner, enforced the same way as
        receipt_detail/delete_receipt (SP-005) - not found and not-owned look
        identical to the caller.
        """
        receipt = app.receipt_service.get_receipt_by_id(receipt_id, session['user_email'])

        if not receipt:
            flash('Receipt not found.', 'error')
            return redirect(url_for('history'))

        categories = app.receipt_service.valid_categories
        all_categories = [c['name'] for c in app.category_service.get_all_categories()]
        form_action = url_for('receipt_edit', receipt_id=receipt_id)

        if request.method == 'GET':
            rows = _rows_from_receipt(receipt)
            return _render_edit_form(
                rows, receipt.currency, str(receipt.total_amount), categories,
                form_action
            )

        # POST
        rows, currency_value, total_value, updated_receipt, error_message = _parse_edit_form(
            receipt, categories, all_categories, session['user_email']
        )

        if error_message:
            flash(error_message, 'error')
            return _render_edit_form(
                rows, currency_value, total_value, categories, form_action
            )

        app.receipt_service.update_receipt(receipt_id, session['user_email'], updated_receipt)
        flash('Receipt updated.', 'success')
        return redirect(url_for('history'))

    # ===================================
    # Edit Receipt Draft (SP-023)
    # ===================================

    @app.route('/receipt/draft/<draft_id>/edit', methods=['GET', 'POST'])
    def receipt_draft_edit(draft_id: str):
        """
        Review/correct a not-yet-saved draft receipt before it's saved for the
        first time. See SP-023 - a sibling to receipt_edit, not the same route,
        since a draft has no receipt_id yet and POST saves fresh instead of
        updating an existing record.

        GET  /receipt/draft/<id>/edit -> Shows the edit form pre-filled with the
                                          extracted (not yet saved) data.
        POST /receipt/draft/<id>/edit -> Validates and creates the receipt for
                                          the first time, or re-renders the form
                                          with the user's submitted values
                                          preserved if validation fails.

        Restricted to the draft's owner - not found and not-owned look
        identical to the caller, same as receipt_edit.
        """
        receipt = app.receipt_service.get_draft(draft_id, session['user_email'])

        if not receipt:
            flash('Draft not found.', 'error')
            return redirect(url_for('history'))

        categories = app.receipt_service.valid_categories
        all_categories = [c['name'] for c in app.category_service.get_all_categories()]
        form_action = url_for('receipt_draft_edit', draft_id=draft_id)

        if request.method == 'GET':
            rows = _rows_from_receipt(receipt)
            return _render_edit_form(
                rows, receipt.currency, str(receipt.total_amount), categories,
                form_action, is_draft=True, draft_id=draft_id
            )

        # POST
        rows, currency_value, total_value, updated_receipt, error_message = _parse_edit_form(
            receipt, categories, all_categories, session['user_email']
        )

        if error_message:
            flash(error_message, 'error')
            return _render_edit_form(
                rows, currency_value, total_value, categories, form_action,
                is_draft=True, draft_id=draft_id
            )

        saved_receipt = app.receipt_service.save_draft(draft_id, session['user_email'], updated_receipt)
        if not saved_receipt:
            flash('Draft not found.', 'error')
            return redirect(url_for('history'))

        flash(
            f'Receipt saved! '
            f'Found {len(saved_receipt.items)} items totaling '
            f'{saved_receipt.currency} {saved_receipt.total_amount:.2f}',
            'success'
        )
        return redirect(url_for('history'))

    @app.route('/receipt/draft/<draft_id>/discard', methods=['POST'])
    def receipt_draft_discard(draft_id: str):
        """Discard a draft without ever saving it. See SP-023."""
        app.receipt_service.discard_draft(draft_id, session['user_email'])
        flash('Draft discarded.', 'info')
        return redirect(url_for('history'))

    # ===================================
    # Edit Statement (SP-030)
    # ===================================

    @app.route('/statement/<statement_id>/edit', methods=['GET', 'POST'])
    def statement_edit(statement_id: str):
        """
        Edit every transaction in a statement at once - each row's description/
        date/category/direction/currency/amount. See SP-030 - mirrors
        receipt_edit's shape, but each row is its own Transaction record
        (identified by a hidden transaction_id) rather than a receipt's
        sub-item, so rows are saved individually rather than as one whole-
        record overwrite.

        GET  /statement/<id>/edit -> Shows the edit form pre-filled with every
                                      transaction in this statement.
        POST /statement/<id>/edit -> Validates and saves every row in place, or
                                      re-renders the form with the user's
                                      submitted values preserved if any row
                                      fails validation (all-or-nothing, same as
                                      receipt item editing).

        Editing is restricted to the statement's owner - a statement_id with
        no transactions owned by the caller looks identical to a nonexistent
        one, same not-found/not-owned indistinguishability as receipt_edit (SP-005).
        """
        transactions = [
            t for t in app.transaction_service.get_all_transactions(session['user_email'])
            if t.statement_id == statement_id
        ]

        if not transactions:
            flash('Statement not found.', 'error')
            return redirect(url_for('history'))

        transactions.sort(key=lambda t: t.date, reverse=True)
        categories = app.receipt_service.valid_categories
        all_categories = [c['name'] for c in app.category_service.get_all_categories()]
        form_action = url_for('statement_edit', statement_id=statement_id)

        if request.method == 'GET':
            rows = [{
                'transaction_id': t.transaction_id,
                'description': t.description,
                'date': t.date or '',
                'category': t.category,
                'direction': t.direction,
                'currency': t.currency,
                'amount': str(t.amount),
            } for t in transactions]
            return _render_statement_edit_form(rows, categories, form_action)

        # POST
        originals_by_id = {t.transaction_id: t for t in transactions}
        rows, updated_transactions, error_message = _parse_statement_edit_form(
            originals_by_id, categories, all_categories
        )

        if error_message:
            flash(error_message, 'error')
            return _render_statement_edit_form(rows, categories, form_action)

        for updated in updated_transactions:
            app.transaction_service.update_transaction(updated.transaction_id, session['user_email'], updated)
            # Re-run the matcher the same way receipt_edit already does (SP-026) -
            # e.g. correcting a row's amount can newly match an existing unlinked
            # receipt. No-ops for a row that's already linked.
            if app.transaction_matcher:
                app.transaction_matcher.match_transaction(updated)

        flash('Statement updated.', 'success')
        return redirect(url_for('history'))

    # ===================================
    # Delete Statement (SP-031)
    # ===================================

    @app.route('/statement/<statement_id>/delete', methods=['POST'])
    def statement_delete(statement_id: str):
        """
        Soft-delete every transaction in a statement at once. See SP-031 -
        mirrors delete_receipt's shape, but scoped to a group of records.

        Any receipt(s) linked to a transaction being deleted (SP-026/SP-037)
        have that link cleared first, so they're genuinely available again for
        a future automatic match rather than left pointing at a now-hidden
        transaction. A transaction can have more than one receipt linked to it
        (SP-038), so this clears every one found, not just the first.

        Restricted to the statement's owner - a statement_id with no
        transactions owned by the caller looks identical to a nonexistent one,
        same not-found/not-owned indistinguishability as delete_receipt (SP-005).
        """
        transactions = [
            t for t in app.transaction_service.get_all_transactions(session['user_email'])
            if t.statement_id == statement_id
        ]

        if not transactions:
            flash('Statement not found.', 'error')
            return redirect(url_for('history'))

        receipts = app.receipt_service.get_all_receipts(session['user_email'])
        for transaction in transactions:
            linked_receipts = [
                r for r in receipts if r.linked_transaction_id == transaction.transaction_id
            ]
            for receipt in linked_receipts:
                receipt.linked_transaction_id = None
                app.receipt_service.update_receipt(receipt.receipt_id, session['user_email'], receipt)
            app.transaction_service.soft_delete_transaction(transaction.transaction_id, session['user_email'])

        count = len(transactions)
        flash(f'Statement removed ({count} transaction{"s" if count != 1 else ""}).', 'success')
        return redirect(url_for('history'))

    # ===================================
    # Link / Unlink a Transaction (SP-027, multi-receipt staging SP-038)
    # ===================================

    @app.route('/transactions/<transaction_id>/link', methods=['GET'])
    def transaction_link(transaction_id: str):
        """
        Manually link a transaction to one or more receipts. See SP-027 - a
        separate filter-and-pick page (no JS), mirroring History's search
        pattern (SP-004), rather than folded into SP-030's statement-edit
        page. See SP-038 for the staging workflow: "Select" (POST to
        transaction_link_stage) adds a receipt to a pending selection shown
        above the filter results instead of linking immediately; "Add"
        (transaction_link_confirm) commits the whole batch at once.

        Shows the filter form, the currently-staged receipts (with a running
        total in the transaction's own currency), and matching unlinked
        receipts. With no query string at all (first visit), the filter
        defaults to the narrowest useful search: this transaction's own date
        and amount.

        Restricted to the transaction's owner - not found and not-owned look
        identical, same pattern as every other action in the app (SP-005).
        """
        transaction = app.transaction_service.get_transaction_by_id(transaction_id, session['user_email'])

        if not transaction:
            flash('Transaction not found.', 'error')
            return redirect(url_for('history'))

        # Build filter values, defaulting to the narrowest useful search only
        # on a genuinely first visit (no query string at all) so a field the
        # user deliberately cleared stays cleared on re-filter.
        if request.args:
            name = request.args.get('name', '').strip()
            date_from = request.args.get('date_from', '').strip()
            date_to = request.args.get('date_to', '').strip()
            amount_from = request.args.get('amount_from', '').strip()
            amount_to = request.args.get('amount_to', '').strip()
        else:
            name = ''
            date_from = transaction.date or ''
            date_to = transaction.date or ''
            amount_from = str(transaction.amount)
            amount_to = str(transaction.amount)

        already_linked = _already_linked_receipt_ids(app.receipt_service, session['user_email'], transaction_id)
        staged_ids = app.link_staging_service.get_staged_receipt_ids(transaction_id)

        def matches(receipt) -> bool:
            if receipt.receipt_id in already_linked or receipt.receipt_id in staged_ids:
                return False
            if receipt.currency != transaction.currency:
                return False
            if name and name.lower() not in (receipt.store_name or '').lower():
                return False
            receipt_date = receipt.purchase_date or receipt.saved_at[:10]
            if date_from and receipt_date < date_from:
                return False
            if date_to and receipt_date > date_to:
                return False
            try:
                if amount_from and receipt.total_amount < float(amount_from):
                    return False
                if amount_to and receipt.total_amount > float(amount_to):
                    return False
            except ValueError:
                pass  # malformed amount filter - ignore rather than error
            return True

        receipts = app.receipt_service.get_all_receipts(session['user_email'])
        results = [r for r in receipts if matches(r)]

        receipts_by_id = {r.receipt_id: r for r in receipts}
        staged_receipts = [receipts_by_id[rid] for rid in staged_ids if rid in receipts_by_id]
        staged_total = sum(r.total_amount for r in staged_receipts)
        staged_mismatch = abs(staged_total - transaction.amount) > 0.01

        return render_template(
            'transaction_link.html',
            transaction=transaction,
            results=results,
            staged_receipts=staged_receipts,
            staged_total=staged_total,
            staged_mismatch=staged_mismatch,
            name=name,
            date_from=date_from,
            date_to=date_to,
            amount_from=amount_from,
            amount_to=amount_to
        )

    @app.route('/transactions/<transaction_id>/link/stage', methods=['POST'])
    def transaction_link_stage(transaction_id: str):
        """
        Add a receipt to the pending multi-link selection (see SP-038),
        re-validating ownership, the one-receipt-per-transaction rule, and
        currency server-side rather than trusting the previously-rendered
        list. Redirects back to the filter page, preserving the current
        query string so the search results don't reset.
        """
        transaction = app.transaction_service.get_transaction_by_id(transaction_id, session['user_email'])

        if not transaction:
            flash('Transaction not found.', 'error')
            return redirect(url_for('history'))

        receipt_id = request.form.get('receipt_id', '')
        receipt = app.receipt_service.get_receipt_by_id(receipt_id, session['user_email'])
        already_linked = _already_linked_receipt_ids(app.receipt_service, session['user_email'], transaction_id)

        if not receipt or receipt_id in already_linked or receipt.currency != transaction.currency:
            flash('That receipt is not available to link.', 'error')
        else:
            app.link_staging_service.stage_receipt(transaction_id, receipt_id)

        return redirect(url_for('transaction_link', transaction_id=transaction_id, **request.args.to_dict()))

    @app.route('/transactions/<transaction_id>/link/unstage', methods=['POST'])
    def transaction_link_unstage(transaction_id: str):
        """
        Remove one receipt from the pending multi-link selection (see
        SP-038), leaving the rest staged. Redirects back to the filter page,
        preserving the current query string.
        """
        transaction = app.transaction_service.get_transaction_by_id(transaction_id, session['user_email'])

        if not transaction:
            flash('Transaction not found.', 'error')
            return redirect(url_for('history'))

        receipt_id = request.form.get('receipt_id', '')
        app.link_staging_service.unstage_receipt(transaction_id, receipt_id)

        return redirect(url_for('transaction_link', transaction_id=transaction_id, **request.args.to_dict()))

    @app.route('/transactions/<transaction_id>/link/confirm', methods=['POST'])
    def transaction_link_confirm(transaction_id: str):
        """
        Commit the whole pending multi-link selection at once (see SP-038's
        "Add" button): sets linked_transaction_id on every staged receipt,
        clears the pending selection, and redirects to History. Re-validates
        each staged receipt against ownership and the one-receipt-per-
        transaction rule at commit time (not just at staging time), since a
        receipt could have been claimed elsewhere in between - anything that
        fails re-validation is silently skipped rather than aborting the
        whole batch.
        """
        transaction = app.transaction_service.get_transaction_by_id(transaction_id, session['user_email'])

        if not transaction:
            flash('Transaction not found.', 'error')
            return redirect(url_for('history'))

        staged_ids = app.link_staging_service.get_staged_receipt_ids(transaction_id)

        if not staged_ids:
            flash('No receipts selected to link.', 'error')
            return redirect(url_for('transaction_link', transaction_id=transaction_id))

        already_linked = _already_linked_receipt_ids(app.receipt_service, session['user_email'], transaction_id)
        linked_count = 0
        for receipt_id in staged_ids:
            receipt = app.receipt_service.get_receipt_by_id(receipt_id, session['user_email'])
            if not receipt or receipt_id in already_linked:
                continue
            receipt.linked_transaction_id = transaction_id
            app.receipt_service.update_receipt(receipt_id, session['user_email'], receipt)
            linked_count += 1

        app.link_staging_service.clear_staged(transaction_id)
        flash(f'{linked_count} receipt{"s" if linked_count != 1 else ""} linked.', 'success')
        return redirect(url_for('history'))

    @app.route('/transactions/<transaction_id>/link/cancel', methods=['POST'])
    def transaction_link_cancel(transaction_id: str):
        """
        Discard the pending multi-link selection entirely (see SP-038's
        "Cancel" button) with no partial commit, and return to History.
        """
        transaction = app.transaction_service.get_transaction_by_id(transaction_id, session['user_email'])

        if not transaction:
            flash('Transaction not found.', 'error')
            return redirect(url_for('history'))

        app.link_staging_service.clear_staged(transaction_id)
        return redirect(url_for('history'))

    @app.route('/transactions/<transaction_id>/unlink', methods=['POST'])
    def transaction_unlink(transaction_id: str):
        """
        Clear every receipt's linked_transaction_id for this transaction (see
        SP-037), whether the link was made automatically (SP-026) or manually.
        See SP-027. All-or-nothing: a transaction can have more than one
        receipt linked to it (SP-038), and this clears all of them at once
        rather than one at a time. Behind a confirmation dialog in the
        template (history.html) - unlinking changes Statistics' totals, so a
        bare one-click action felt too easy to trigger by accident.

        Restricted to the transaction's owner, same pattern as transaction_link.
        """
        transaction = app.transaction_service.get_transaction_by_id(transaction_id, session['user_email'])

        if not transaction:
            flash('Transaction not found.', 'error')
            return redirect(url_for('history'))

        linked_receipts = [
            r for r in app.receipt_service.get_all_receipts(session['user_email'])
            if r.linked_transaction_id == transaction_id
        ]
        for receipt in linked_receipts:
            receipt.linked_transaction_id = None
            app.receipt_service.update_receipt(receipt.receipt_id, session['user_email'], receipt)

        flash('Transaction unlinked.', 'success')
        return redirect(url_for('history'))

    @app.route('/transactions/<transaction_id>/toggle-excluded-from-stats', methods=['POST'])
    def toggle_transaction_excluded_from_stats(transaction_id: str):
        """
        Flip a transaction's excluded_from_stats flag (see SP-042) - e.g. for
        a transfer between the user's own accounts, which shows up as an
        unlinked debit transaction and would otherwise count toward
        statistics as if it were real spending. Excluding it only affects
        the /statistics breakdown; the transaction is untouched everywhere
        else (History, statement edit). No confirmation dialog, unlike
        transaction_unlink - this is a single click to reverse, not a
        re-matching problem.

        Restricted to the transaction's owner, same pattern as transaction_link/unlink.
        """
        transaction = app.transaction_service.get_transaction_by_id(transaction_id, session['user_email'])

        if not transaction:
            flash('Transaction not found.', 'error')
            return redirect(url_for('history'))

        transaction.excluded_from_stats = not transaction.excluded_from_stats
        app.transaction_service.update_transaction(transaction_id, session['user_email'], transaction)

        flash(
            'Transaction excluded from statistics.' if transaction.excluded_from_stats
            else 'Transaction included in statistics again.',
            'success'
        )
        return redirect(url_for('history'))

    # ===================================
    # Delete Receipt
    # ===================================

    @app.route('/delete-receipt/<receipt_id>', methods=['POST'])
    def delete_receipt(receipt_id):
        # Clear this receipt's own transaction link (SP-026/SP-027) before
        # it's soft-deleted, so the transaction it was settling is genuinely
        # unlinked again rather than left with a stale reference. Simpler
        # than before SP-037: the field now lives directly on the receipt
        # being deleted, not scattered across transactions to scan for it.
        receipt = app.receipt_service.get_receipt_by_id(receipt_id, session['user_email'])
        if receipt and receipt.linked_transaction_id:
            receipt.linked_transaction_id = None
            app.receipt_service.update_receipt(receipt_id, session['user_email'], receipt)

        success = app.receipt_service.soft_delete_receipt(receipt_id, session['user_email'])
        if success:
            flash('Receipt removed.', 'success')
        else:
            flash('Receipt not found.', 'error')
        return redirect(url_for('history'))

    # ===================================
    # Feedback (SP-039)
    # ===================================

    @app.route('/feedback', methods=['GET', 'POST'])
    def feedback():
        """
        Send feedback to admins. Available to every logged-in user (not
        admin-only) - require_login already protects this route the same
        way as every other non-public endpoint.

        GET  /feedback -> Shows the feedback form, defaulting "functionality"
                           to whichever page the user clicked Contact from
                           (?from=<endpoint>, see templates/base.html).
        POST /feedback -> Validates and submits via FeedbackService; a
                           missing message re-renders the form with the
                           user's other input preserved (the image can't be
                           preserved across a file-input re-render - same
                           limitation the receipt upload form already has).
        """
        if request.method == 'POST':
            message_type = request.form.get('message_type', '')
            functionality = request.form.get('functionality', '')
            message = request.form.get('message', '')
            image_file = request.files.get('image')

            try:
                _, email_sent = app.feedback_service.submit_feedback(
                    session['user_email'], message_type, functionality, message, image_file
                )
            except ValueError as e:
                flash(str(e), 'error')
                return render_template(
                    'feedback_form.html',
                    message_types=_FEEDBACK_MESSAGE_TYPES,
                    functionalities=_FEEDBACK_FUNCTIONALITIES,
                    message_type=message_type,
                    functionality=functionality,
                    message=message
                )

            if email_sent:
                flash('Thanks for your feedback!', 'success')
            else:
                flash("Your feedback was recorded, but we couldn't notify admins by email.", 'info')
            return redirect(url_for('history'))

        # GET
        functionality = _FEEDBACK_FUNCTIONALITY_BY_ENDPOINT.get(request.args.get('from'), 'None')
        return render_template(
            'feedback_form.html',
            message_types=_FEEDBACK_MESSAGE_TYPES,
            functionalities=_FEEDBACK_FUNCTIONALITIES,
            message_type=_FEEDBACK_MESSAGE_TYPES[0],
            functionality=functionality,
            message=''
        )

    # ===================================
    # Error Handlers
    # ===================================

    @app.errorhandler(404)
    def not_found_error(error):
        """Handle 404 Not Found errors."""
        if is_api_request():  # /api/ paths always answer JSON (SP-058)
            return api_http_error('not_found')
        return render_template('error.html',
                               error_code=404,
                               error_message='Page not found'), 404

    @app.errorhandler(500)
    def internal_error(error):
        """Handle 500 Internal Server errors."""
        return render_template('error.html',
                               error_code=500,
                               error_message='Internal server error'), 500

    @app.errorhandler(RequestEntityTooLarge)
    def handle_file_too_large(error):
        """Handle file upload too large errors."""
        if is_api_request():  # /api/ paths always answer JSON (SP-058)
            return api_http_error('file_too_large')
        flash('Error: File is too large. Maximum size is 15MB.', 'error')
        if request.path == url_for('upload_statement'):
            return redirect(url_for('upload_statement'))
        return redirect(url_for('upload'))


# Note about Flask's flash() function:
# flash() stores messages in the session to display on the next request
# Messages are categorized: 'success', 'error', 'info', 'warning'
# Templates can display these with: {% with messages = get_flashed_messages(with_categories=true) %}

# Note about url_for():
# url_for('function_name') generates the URL for that route
# This is better than hardcoding URLs because:
# - If you change the route path, url_for() updates automatically
# - It handles URL encoding
# - It works with URL prefixes/blueprints
