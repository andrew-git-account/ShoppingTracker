"""
Daily limit for API uploads (see SP-060).

Every receipt upload calls the paid Claude API. If an API key leaked, it could
be used to run up the bill, so each user may make at most N uploads through the
API in any rolling 24 hours (default 30, env var API_MAX_UPLOADS_PER_DAY).

The limit is per USER, counted across all their keys - creating more keys does
not raise it. The web upload is not affected.
"""

import math
import os
import time
from typing import Callable, Optional

from ..database.sqlite_api_uploads_db import SqliteApiUploadsDatabase

WINDOW_SECONDS = 24 * 60 * 60
DEFAULT_MAX_UPLOADS_PER_DAY = 30


def max_uploads_from_env() -> int:
    """Read API_MAX_UPLOADS_PER_DAY; fall back to 30 if unset or not a positive number."""
    try:
        value = int(os.getenv('API_MAX_UPLOADS_PER_DAY', DEFAULT_MAX_UPLOADS_PER_DAY))
    except ValueError:
        return DEFAULT_MAX_UPLOADS_PER_DAY
    return value if value > 0 else DEFAULT_MAX_UPLOADS_PER_DAY


class ApiUploadLimiter:
    """
    Args:
        db_path (str): Path to the shared SQLite database file.
        max_per_day (int): Uploads allowed per user per rolling 24 hours.
        clock (Callable[[], float]): Time source; tests pass a fake clock.
    """

    def __init__(self, db_path: str, max_per_day: int = DEFAULT_MAX_UPLOADS_PER_DAY,
                 clock: Callable[[], float] = time.time):
        self._db = SqliteApiUploadsDatabase(db_path)
        self.max_per_day = max_per_day
        self._clock = clock

    def try_acquire(self, owner_email: str, key_id: int) -> Optional[int]:
        """
        Count one upload for the user if they are under the limit.

        Returns:
            None if the upload may go ahead (it has been counted), or the number
            of seconds until the oldest counted upload leaves the 24-hour window
            (always at least 1) if the limit is reached.
        """
        now = self._clock()
        allowed, oldest = self._db.try_record(
            owner_email.strip().lower(), key_id, now, now - WINDOW_SECONDS, self.max_per_day
        )
        if allowed:
            return None
        return max(1, math.ceil(oldest + WINDOW_SECONDS - now))
