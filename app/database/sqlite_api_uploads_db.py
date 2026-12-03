"""
SQLite storage for the API upload log (see SP-060).

One row per API upload that reached the (paid) extraction step. It is used only
to count a user's uploads in the last 24 hours.
"""

import os
import sqlite3
from typing import Optional, Tuple


class SqliteApiUploadsDatabase:
    """SQLite-backed storage for the api_upload_log table."""

    def __init__(self, file_path: str):
        self.file_path = file_path
        self.initialize()

    def _connect(self) -> sqlite3.Connection:
        directory = os.path.dirname(self.file_path)
        if directory and not os.path.exists(directory):
            os.makedirs(directory)
        # isolation_level=None -> we issue BEGIN/COMMIT ourselves (see try_record).
        conn = sqlite3.connect(self.file_path, isolation_level=None, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def initialize(self) -> None:
        conn = self._connect()
        try:
            conn.execute('''
                CREATE TABLE IF NOT EXISTS api_upload_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    owner_email TEXT NOT NULL COLLATE NOCASE,
                    key_id INTEGER NOT NULL,
                    created_at REAL NOT NULL
                )
            ''')
            conn.execute(
                'CREATE INDEX IF NOT EXISTS idx_api_upload_log_owner_time '
                'ON api_upload_log (owner_email, created_at)'
            )
        finally:
            conn.close()

    def try_record(self, owner_email: str, key_id: int, now: float,
                   window_start: float, limit: int) -> Tuple[bool, Optional[float]]:
        """
        Record an upload unless the owner already has `limit` uploads at or
        after `window_start`.

        The count and the insert happen in ONE write transaction (BEGIN
        IMMEDIATE), so two simultaneous requests cannot both slip in under the
        limit.

        Returns:
            (True, None) if recorded, or (False, oldest_created_at) if the limit
            is reached - oldest_created_at is when the oldest counted upload was
            made (it leaves the window 24 hours after that).
        """
        conn = self._connect()
        try:
            conn.execute('BEGIN IMMEDIATE')
            try:
                row = conn.execute(
                    'SELECT COUNT(*) AS n, MIN(created_at) AS oldest FROM api_upload_log '
                    'WHERE owner_email = ? AND created_at >= ?',
                    (owner_email, window_start)
                ).fetchone()
                if row['n'] >= limit:
                    conn.execute('ROLLBACK')
                    return False, row['oldest']
                conn.execute(
                    'INSERT INTO api_upload_log (owner_email, key_id, created_at) VALUES (?, ?, ?)',
                    (owner_email, key_id, now)
                )
                # Old rows can never count again - keep the table small.
                conn.execute('DELETE FROM api_upload_log WHERE created_at < ?', (window_start,))
                conn.execute('COMMIT')
                return True, None
            except Exception:
                conn.execute('ROLLBACK')
                raise
        finally:
            conn.close()
