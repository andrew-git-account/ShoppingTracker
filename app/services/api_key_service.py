"""
API key service (see SP-057).

A mobile app logs in once (email + emailed code) and receives a long-lived
API key. Why a plain SHA-256 hash is enough here: the key is 256 bits of
randomness, so it cannot be guessed or brute-forced the way a short human
password can - no slow password hash is needed.

The key itself is returned only by create_key() and is never stored or logged.
"""

import hashlib
import secrets
import time
from typing import Callable, List, Optional

from ..database.sqlite_api_keys_db import SqliteApiKeysDatabase

KEY_PREFIX = 'st_'            # makes keys easy to recognise (e.g. in secret scanners)
DISPLAY_PREFIX_LENGTH = 8     # first 8 characters, shown on the devices page
MAX_ACTIVE_KEYS = 10          # per user
MAX_DEVICE_NAME_LENGTH = 60


class TooManyKeys(Exception):
    """Raised when a user already has MAX_ACTIVE_KEYS active keys."""


class ApiKeyService:
    """
    Args:
        db_path (str): Path to the shared SQLite database file.
        clock (Callable[[], float]): Current time source; tests can fake it.
    """

    def __init__(self, db_path: str, clock: Callable[[], float] = time.time):
        self._db = SqliteApiKeysDatabase(db_path)
        self._clock = clock

    @staticmethod
    def hash_key(key: str) -> str:
        return hashlib.sha256(key.encode('utf-8')).hexdigest()

    def create_key(self, owner_email: str, device_name: str) -> str:
        """
        Create a key for the owner and return the PLAIN key (the only time
        it is available).

        Raises:
            TooManyKeys: the owner already has 10 active keys.
        """
        owner_email = owner_email.strip().lower()
        if self._db.count_active(owner_email) >= MAX_ACTIVE_KEYS:
            raise TooManyKeys(owner_email)

        # token_urlsafe(32) = 32 random bytes as URL-safe text.
        key = KEY_PREFIX + secrets.token_urlsafe(32)
        self._db.insert(
            owner_email=owner_email,
            key_hash=self.hash_key(key),
            key_prefix=key[:DISPLAY_PREFIX_LENGTH],
            device_name=device_name,
            created_at=self._clock(),
        )
        return key

    def find_by_key(self, key: str) -> Optional[dict]:
        """Look a key up by its hash. Returns the key row (revoked or not) or None."""
        return self._db.get_by_hash(self.hash_key(key))

    def mark_used(self, key_id: int) -> None:
        self._db.touch(key_id, self._clock())

    def list_keys(self, owner_email: str) -> List[dict]:
        return self._db.list_for_owner(owner_email.strip().lower())

    def revoke(self, key_id: int) -> None:
        self._db.revoke(key_id, self._clock())

    def get_key(self, key_id: int) -> Optional[dict]:
        return self._db.get_by_id(key_id)
