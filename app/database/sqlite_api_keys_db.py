"""
SQLite storage for mobile API keys (see SP-057).

Pure storage: ApiKeyService owns the rules (hashing, the 10-key limit).
Only a SHA-256 hash of each key is stored - the key itself is shown to the
user exactly once, when it is created.
"""

import os
import sqlite3
from typing import List, Optional


class SqliteApiKeysDatabase:
    """SQLite-backed storage for the api_keys table."""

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
        conn = self._connect()
        try:
            with conn:
                conn.execute('''
                    CREATE TABLE IF NOT EXISTS api_keys (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        owner_email TEXT NOT NULL COLLATE NOCASE,
                        key_hash TEXT NOT NULL UNIQUE,
                        key_prefix TEXT NOT NULL,
                        device_name TEXT NOT NULL,
                        created_at REAL NOT NULL,
                        last_used_at REAL,
                        revoked_at REAL
                    )
                ''')
        finally:
            conn.close()

    def insert(self, owner_email: str, key_hash: str, key_prefix: str,
               device_name: str, created_at: float) -> int:
        """Insert a new key row and return its id."""
        conn = self._connect()
        try:
            with conn:
                cur = conn.execute(
                    'INSERT INTO api_keys (owner_email, key_hash, key_prefix, device_name, created_at) '
                    'VALUES (?, ?, ?, ?, ?)',
                    (owner_email, key_hash, key_prefix, device_name, created_at)
                )
                return cur.lastrowid
        finally:
            conn.close()

    def count_active(self, owner_email: str) -> int:
        """Number of keys of this owner that are not revoked."""
        conn = self._connect()
        try:
            row = conn.execute(
                'SELECT COUNT(*) AS n FROM api_keys WHERE owner_email = ? AND revoked_at IS NULL',
                (owner_email,)
            ).fetchone()
            return row['n']
        finally:
            conn.close()

    def get_by_hash(self, key_hash: str) -> Optional[dict]:
        conn = self._connect()
        try:
            row = conn.execute('SELECT * FROM api_keys WHERE key_hash = ?', (key_hash,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def get_by_id(self, key_id: int) -> Optional[dict]:
        conn = self._connect()
        try:
            row = conn.execute('SELECT * FROM api_keys WHERE id = ?', (key_id,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def list_for_owner(self, owner_email: str) -> List[dict]:
        """All keys of the owner, newest first."""
        conn = self._connect()
        try:
            rows = conn.execute(
                'SELECT * FROM api_keys WHERE owner_email = ? ORDER BY created_at DESC, id DESC',
                (owner_email,)
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def touch(self, key_id: int, when: float) -> None:
        """Record that the key was just used."""
        conn = self._connect()
        try:
            with conn:
                conn.execute('UPDATE api_keys SET last_used_at = ? WHERE id = ?', (when, key_id))
        finally:
            conn.close()

    def revoke(self, key_id: int, when: float) -> None:
        """Mark a key revoked (only if it is not already - keeps the first time)."""
        conn = self._connect()
        try:
            with conn:
                conn.execute(
                    'UPDATE api_keys SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL',
                    (when, key_id)
                )
        finally:
            conn.close()
