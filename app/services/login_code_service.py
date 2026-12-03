"""
Login code service (see SP-056).

Creates and checks the one-time codes used to log in. It does NOT know about
Flask's `session`, so both the web login and the mobile login (SP-057) can
use it.

Security rules, and why:
- The code lives on the SERVER, never in the session cookie. Flask cookies are
  signed but NOT encrypted, so anything in them can be read by the user.
- Only a keyed hash (HMAC-SHA256 with the app's SECRET_KEY) is stored, so even
  someone who reads the database cannot see or recompute valid codes.
- 6 digits from the `secrets` module (cryptographically secure, unlike `random`).
- A code works once, expires after 10 minutes, and is thrown away after
  5 wrong guesses.
- At most 3 codes can be requested per email in 15 minutes.
"""

import hashlib
import hmac
import secrets
import time
from typing import Callable

from ..database.sqlite_login_codes_db import SqliteLoginCodesDatabase

CODE_TTL_SECONDS = 600            # a code is valid for 10 minutes
MAX_FAILED_ATTEMPTS = 5           # wrong guesses before the code is invalidated
MAX_CODE_REQUESTS = 3             # codes per email ...
REQUEST_WINDOW_SECONDS = 900      # ... within 15 minutes


class TooManyCodesRequested(Exception):
    """Raised when an email has asked for more than MAX_CODE_REQUESTS codes recently."""


class LoginCodeService:
    """
    Args:
        db_path (str): Path to the shared SQLite database file.
        secret_key (str): Key for the HMAC hash (the app's SECRET_KEY).
        clock (Callable[[], float]): Returns the current time in seconds.
            Defaults to time.time; tests pass a fake clock to move time forward.
    """

    def __init__(self, db_path: str, secret_key: str, clock: Callable[[], float] = time.time):
        self._db = SqliteLoginCodesDatabase(db_path)
        self._key = (secret_key or '').encode('utf-8')
        self._clock = clock

    @staticmethod
    def normalize_email(email: str) -> str:
        return email.strip().lower()

    def _hash(self, email: str, code: str) -> str:
        # The email is mixed in so the same digits hash differently per user.
        message = f'{email}:{code}'.encode('utf-8')
        return hmac.new(self._key, message, hashlib.sha256).hexdigest()

    def create_code(self, email: str) -> str:
        """
        Create a new code for the email and return the PLAIN code (so the
        caller can email it). It is never stored or logged.

        Replaces any previous code for this email.

        Raises:
            TooManyCodesRequested: if 3 codes were already requested in the
                last 15 minutes. Nothing is changed in that case, so the
                previous code stays valid.
        """
        email = self.normalize_email(email)
        now = self._clock()

        recent = self._db.count_requests_since(email, now - REQUEST_WINDOW_SECONDS)
        if recent >= MAX_CODE_REQUESTS:
            raise TooManyCodesRequested(email)

        # secrets.randbelow(10**6) is uniform over 0..999999; zfill keeps leading zeros.
        code = str(secrets.randbelow(10 ** 6)).zfill(6)
        self._db.save_code(email, self._hash(email, code), now + CODE_TTL_SECONDS, now)
        return code

    def verify_code(self, email: str, submitted_code: str) -> bool:
        """
        Check a submitted code. Returns True only for a correct, unexpired,
        unused code that has not run out of attempts; a correct code is
        consumed. Wrong, expired and used-up codes all just return False
        (the caller shows the same message for all of them).
        """
        email = self.normalize_email(email)
        row = self._db.get_code(email)
        if row is None:
            return False

        # Expired: remove it so it can't linger.
        if self._clock() > row['expires_at']:
            self._db.delete_code(email)
            return False

        # Too many wrong guesses already: refuse even a correct code.
        if row['failed_attempts'] >= MAX_FAILED_ATTEMPTS:
            return False

        expected = row['code_hash']
        actual = self._hash(email, (submitted_code or '').strip())
        # compare_digest avoids leaking information through comparison timing.
        if hmac.compare_digest(expected, actual):
            self._db.delete_code(email)  # single use
            return True

        self._db.increment_failed_attempts(email)
        return False
