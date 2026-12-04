"""User-scoped OAuth token storage (SQLite multi-user or legacy single-file)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import threading
from typing import Protocol


class OAuthTokenStore(Protocol):
    def get(self, user_id: str = "default") -> dict: ...
    def put(self, user_id: str, tokens: dict) -> None: ...
    def delete(self, user_id: str = "default") -> dict: ...


class FileTokenStore:
    """Backward-compatible single-file token store for local preview."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def get(self, user_id: str = "default") -> dict:
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
            return value if isinstance(value, dict) else {}
        except (OSError, ValueError):
            return {}

    def put(self, user_id: str, tokens: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(tokens, stream)
        os.replace(temporary, self.path)

    def delete(self, user_id: str = "default") -> dict:
        previous = self.get(user_id)
        self.path.unlink(missing_ok=True)
        self.path.with_suffix(".tmp").unlink(missing_ok=True)
        return previous


class SQLiteTokenStore:
    """User-isolated SQLite OAuth token store (ignored outputs/ path or :memory:)."""

    def __init__(self, path: str | Path = "outputs/google_oauth_tokens.sqlite3"):
        self.path = Path(path) if str(path) != ":memory:" else path
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(str(path), check_same_thread=False)
        self._lock = threading.Lock()
        with self._connection:
            self._connection.execute(
                """CREATE TABLE IF NOT EXISTS oauth_tokens (
                    user_id TEXT PRIMARY KEY,
                    payload TEXT NOT NULL
                )"""
            )

    def get(self, user_id: str = "default") -> dict:
        with self._lock, self._connection:
            row = self._connection.execute(
                "SELECT payload FROM oauth_tokens WHERE user_id = ?", (user_id,)
            ).fetchone()
            if row is None:
                return {}
            try:
                value = json.loads(row[0])
                return value if isinstance(value, dict) else {}
            except ValueError:
                return {}

    def put(self, user_id: str, tokens: dict) -> None:
        encoded = json.dumps(tokens, ensure_ascii=False)
        with self._lock, self._connection:
            self._connection.execute(
                "INSERT OR REPLACE INTO oauth_tokens (user_id, payload) VALUES (?, ?)",
                (user_id, encoded),
            )

    def delete(self, user_id: str = "default") -> dict:
        previous = self.get(user_id)
        with self._lock, self._connection:
            self._connection.execute("DELETE FROM oauth_tokens WHERE user_id = ?", (user_id,))
        return previous
