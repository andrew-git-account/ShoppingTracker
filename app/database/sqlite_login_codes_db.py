"""
SQLite storage for one-time login codes (see SP-056).

Two small tables in the shared shopping_tracker.db file:

- login_codes          : at most ONE row per email - the currently valid code
                         (stored as a hash, never the plain code).
- login_code_requests  : one row per code request, kept only so we can count
                         "how many codes were requested in the last 15 minutes".
                         It is separate because a new code REPLACES the old row
                         in login_codes, which would erase the request history.

This class is pure storage. All the rules (expiry, attempt limit, request
limit, hashing) live in LoginCodeService.
"""

import os
import sqlite3
from typing import Optional


class SqliteLoginCodesDatabase:
    """SQLite-backed storage for login codes and code-request history."""

    def __init__(self, file_path: str):
        self.file_path = file_path
        self.initialize()

    def _connect(self) -> sqlite3.Connection:
        directory = os.path.dirname(self.file_path)
        if directory and not os.path.exists(directory):
            os.makedirs(directory)
        conn = sqlite3.connect(self.file_path)
        conn.row_factory = sqlite3.Row
        return conn

    def initialize(self) -> None:
        """Create both tables if they don't exist yet."""
        conn = self._connect()
        try:
            with conn:
                # COLLATE NOCASE: "Bob@x.com" and "bob@x.com" are the same user.
                conn.execute('''
                    CREATE TABLE IF NOT EXISTS login_codes (
                        email TEXT PRIMARY KEY COLLATE NOCASE,
                        code_hash TEXT NOT NULL,
                        expires_at REAL NOT NULL,
                        failed_attempts INTEGER NOT NULL DEFAULT 0,
                        created_at REAL NOT NULL
                    )
                ''')
                conn.execute('''
                    CREATE TABLE IF NOT EXISTS login_code_requests (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        email TEXT NOT NULL COLLATE NOCASE,
                        requested_at REAL NOT NULL
                    )
                ''')
        finally:
            conn.close()

    def count_requests_since(self, email: str, since: float) -> int:
        """How many codes were requested for this email at or after `since`."""
        conn = self._connect()
        try:
            row = conn.execute(
                'SELECT COUNT(*) AS n FROM login_code_requests WHERE email = ? AND requested_at >= ?',
                (email, since)
            ).fetchone()
            return row['n']
        finally:
            conn.close()

    def save_code(self, email: str, code_hash: str, expires_at: float, now: float) -> None:
        """
        Store a new code for the email, replacing any previous one, and record
        the request - both in one transaction so they never get out of step.
        Old request rows (older than a day) are pruned to keep the table small.
        """
        conn = self._connect()
        try:
            with conn:
                conn.execute(
                    'INSERT OR REPLACE INTO login_codes '
                    '(email, code_hash, expires_at, failed_attempts, created_at) '
                    'VALUES (?, ?, ?, 0, ?)',
                    (email, code_hash, expires_at, now)
                )
                conn.execute(
                    'INSERT INTO login_code_requests (email, requested_at) VALUES (?, ?)',
                    (email, now)
                )
                conn.execute(
                    'DELETE FROM login_code_requests WHERE requested_at < ?',
                    (now - 86400,)
                )
        finally:
            conn.close()

    def get_code(self, email: str) -> Optional[dict]:
        """Return the stored code row for the email as a dict, or None."""
        conn = self._connect()
        try:
            row = conn.execute(
                'SELECT * FROM login_codes WHERE email = ?', (email,)
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def increment_failed_attempts(self, email: str) -> None:
        conn = self._connect()
        try:
            with conn:
                conn.execute(
                    'UPDATE login_codes SET failed_attempts = failed_attempts + 1 WHERE email = ?',
                    (email,)
                )
        finally:
            conn.close()

    def delete_code(self, email: str) -> None:
        """Remove the code (used after a successful login, or when invalidated)."""
        conn = self._connect()
        try:
            with conn:
                conn.execute('DELETE FROM login_codes WHERE email = ?', (email,))
        finally:
            conn.close()
