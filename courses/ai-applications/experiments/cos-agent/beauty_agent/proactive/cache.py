"""Short-lived SQLite payloads contain recommendations only."""

from datetime import date, datetime
from pathlib import Path
import sqlite3
import threading
from typing import Protocol

from .contracts import CachedDailyRecommendation


class DailyRecommendationCache(Protocol):
    def get(
        self, routine_hash: str, day: date, fingerprint: str, now: datetime, *, user_id: str = "default"
    ) -> CachedDailyRecommendation | None: ...
    def get_latest(self, user_id: str, day: date, now: datetime) -> CachedDailyRecommendation | None: ...
    def put(self, entry: CachedDailyRecommendation) -> None: ...
    def invalidate(self, routine_hash: str | None = None, *, user_id: str | None = None) -> None: ...


class SQLiteDailyCache:
    def __init__(self, path: str | Path = "outputs/daily_cache.sqlite3"):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(str(path), check_same_thread=False)
        self._lock = threading.Lock()
        with self._connection:
            columns = {
                row[1]
                for row in self._connection.execute("PRAGMA table_info(daily_recommendation)").fetchall()
            }
            if columns and not {"user_id", "generated_at"} <= columns:
                self._connection.execute("DROP TABLE daily_recommendation")
            self._connection.execute("""CREATE TABLE IF NOT EXISTS daily_recommendation (
                user_id TEXT NOT NULL,
                routine_hash TEXT NOT NULL,
                day TEXT NOT NULL,
                fingerprint TEXT NOT NULL,
                expires REAL NOT NULL,
                generated_at REAL NOT NULL,
                payload TEXT NOT NULL,
                PRIMARY KEY (user_id, routine_hash, day, fingerprint))""")

    def get(
        self, routine_hash: str, day: date, fingerprint: str, now: datetime, *, user_id: str = "default"
    ) -> CachedDailyRecommendation | None:
        with self._lock, self._connection:
            self._connection.execute("DELETE FROM daily_recommendation WHERE expires <= ?", (now.timestamp(),))
            row = self._connection.execute(
                "SELECT payload FROM daily_recommendation "
                "WHERE user_id=? AND routine_hash=? AND day=? AND fingerprint=?",
                (user_id, routine_hash, day.isoformat(), fingerprint),
            ).fetchone()
            if row is None:
                return None
            try:
                entry = CachedDailyRecommendation.model_validate_json(row[0])
                if (entry.user_id, entry.routine_hash, entry.date, entry.context_fingerprint) != (
                    user_id, routine_hash, day, fingerprint
                ):
                    raise ValueError("Cache metadata mismatch")
                return entry
            except ValueError:
                self._connection.execute(
                    "DELETE FROM daily_recommendation WHERE user_id=? AND routine_hash=?",
                    (user_id, routine_hash),
                )
                return None

    def get_latest(self, user_id: str, day: date, now: datetime) -> CachedDailyRecommendation | None:
        with self._lock, self._connection:
            self._connection.execute("DELETE FROM daily_recommendation WHERE expires <= ?", (now.timestamp(),))
            row = self._connection.execute(
                "SELECT payload FROM daily_recommendation "
                "WHERE user_id=? AND day=? ORDER BY generated_at DESC LIMIT 1",
                (user_id, day.isoformat()),
            ).fetchone()
            if row is None:
                return None
            try:
                return CachedDailyRecommendation.model_validate_json(row[0])
            except ValueError:
                self._connection.execute(
                    "DELETE FROM daily_recommendation WHERE user_id=? AND day=?",
                    (user_id, day.isoformat()),
                )
                return None

    def put(self, entry: CachedDailyRecommendation) -> None:
        entry = CachedDailyRecommendation.model_validate(entry)
        with self._lock, self._connection:
            # A user+routine has only one current temporary recommendation.
            self._connection.execute(
                "DELETE FROM daily_recommendation WHERE user_id=? AND routine_hash=?",
                (entry.user_id, entry.routine_hash),
            )
            self._connection.execute(
                "INSERT INTO daily_recommendation VALUES (?,?,?,?,?,?,?)",
                (
                    entry.user_id,
                    entry.routine_hash,
                    entry.date.isoformat(),
                    entry.context_fingerprint,
                    entry.expires_at.timestamp(),
                    entry.generated_at.timestamp(),
                    entry.model_dump_json(),
                ),
            )

    def invalidate(self, routine_hash: str | None = None, *, user_id: str | None = None) -> None:
        with self._lock, self._connection:
            if routine_hash is None and user_id is None:
                self._connection.execute("DELETE FROM daily_recommendation")
            elif routine_hash is not None and user_id is not None:
                self._connection.execute(
                    "DELETE FROM daily_recommendation WHERE user_id=? AND routine_hash=?",
                    (user_id, routine_hash),
                )
            elif user_id is not None:
                self._connection.execute(
                    "DELETE FROM daily_recommendation WHERE user_id=?", (user_id,)
                )
            else:
                self._connection.execute(
                    "DELETE FROM daily_recommendation WHERE routine_hash=?", (routine_hash,)
                )

    def close(self):
        with self._lock:
            self._connection.close()
