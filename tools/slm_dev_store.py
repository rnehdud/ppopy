"""Private local SQLite storage for synthetic development accounts and transcripts."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import sqlite3
import time

ROOT = Path(__file__).resolve().parents[1]
POLICY = json.loads((ROOT / 'skin_engine/config/slm_development.json').read_text())
if POLICY['production_enabled'] is not False or POLICY['data_kind'] != 'synthetic_only':
    raise ValueError('Synthetic development policy required')


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def digest(value):
    return hashlib.sha256(encoded(value).encode()).hexdigest()


class DevError(Exception):
    def __init__(self, status, code):
        self.status, self.code = status, code
        super().__init__(code)


class Store:
    def __init__(self, directory):
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        if directory.is_symlink():
            raise ValueError('Storage directory must not be a symlink')
        directory.chmod(0o700)
        self.path = directory / 'synthetic.sqlite3'
        if self.path.is_symlink():
            raise ValueError('Database must not be a symlink')
        fd = os.open(self.path, os.O_CREAT | os.O_WRONLY | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        os.close(fd)
        self.path.chmod(0o600)
        with self.connection() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS users (
                    username TEXT PRIMARY KEY, salt TEXT NOT NULL, password_hash TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY, username TEXT NOT NULL, expires REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS reviews (
                    id TEXT PRIMARY KEY, username TEXT NOT NULL, revision INTEGER NOT NULL,
                    created REAL NOT NULL, updated REAL NOT NULL, snapshot TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS reviews_owner ON reviews(username, created);
                CREATE TABLE IF NOT EXISTS requests (
                    username TEXT NOT NULL, key TEXT NOT NULL, payload_hash TEXT NOT NULL,
                    response TEXT NOT NULL, PRIMARY KEY(username, key));
            ''')

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def password_hash(self, password, salt):
        return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=POLICY['scrypt_n'],
                              r=POLICY['scrypt_r'], p=POLICY['scrypt_p']).hex()

    def register(self, username, password):
        salt = secrets.token_hex(16)
        password_hash = self.password_hash(password, salt)
        try:
            with self.connection() as db:
                db.execute('INSERT INTO users VALUES (?,?,?)', (username, salt, password_hash))
        except sqlite3.IntegrityError:
            raise DevError(409, 'account_exists') from None
        return {'username': username, 'data_kind': 'synthetic_only'}

    def login(self, username, password):
        with self.connection() as db:
            row = db.execute('SELECT * FROM users WHERE username=?', (username,)).fetchone()
            actual = self.password_hash(password, row['salt'] if row else '00' * 16)
            if row is None or not hmac.compare_digest(actual, row['password_hash']):
                raise DevError(401, 'invalid_credentials')
            token = secrets.token_urlsafe(32)
            expires = time.time() + POLICY['session_ttl_seconds']
            db.execute('DELETE FROM sessions WHERE expires<=?', (time.time(),))
            db.execute('INSERT INTO sessions VALUES (?,?,?)', (digest(token), username, expires))
            return {'token': token, 'username': username, 'expires_at': expires}

    def owner(self, token):
        if not token:
            raise DevError(401, 'login_required')
        with self.connection() as db:
            row = db.execute('SELECT username FROM sessions WHERE token_hash=? AND expires>?',
                             (digest(token), time.time())).fetchone()
        if row is None:
            raise DevError(401, 'session_expired_or_invalid')
        return row['username']

    def logout(self, token):
        self.owner(token)
        with self.connection() as db:
            db.execute('DELETE FROM sessions WHERE token_hash=?', (digest(token),))

    def read(self, username, review_id):
        with self.connection() as db:
            row = db.execute('SELECT snapshot FROM reviews WHERE id=? AND username=?',
                             (review_id, username)).fetchone()
        if row is None:
            raise DevError(404, 'review_not_found')
        return json.loads(row['snapshot'])

    def history(self, username, limit, offset):
        with self.connection() as db:
            rows = db.execute('SELECT snapshot FROM reviews WHERE username=? ORDER BY created DESC,id DESC LIMIT ? OFFSET ?',
                              (username, limit + 1, offset)).fetchall()
        return [json.loads(row['snapshot']) for row in rows[:limit]], offset + limit if len(rows) > limit else None

    def previous_request(self, username, key, payload):
        with self.connection() as db:
            row = db.execute('SELECT * FROM requests WHERE username=? AND key=?', (username, key)).fetchone()
        if row is None:
            return None
        if row['payload_hash'] != digest(payload):
            raise DevError(409, 'request_key_reused_with_different_input')
        return json.loads(row['response'])

    def save(self, username, key, payload, snapshot, response, expected_revision):
        raw = encoded(snapshot)
        if len(raw.encode()) > POLICY['max_snapshot_bytes']:
            raise DevError(413, 'review_size_limit')
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            if expected_revision == 0:
                db.execute('INSERT INTO reviews VALUES (?,?,?,?,?,?)',
                           (snapshot['id'], username, snapshot['revision'], snapshot['created_at'], time.time(), raw))
            else:
                result = db.execute('UPDATE reviews SET revision=?,updated=?,snapshot=? WHERE id=? AND username=? AND revision=?',
                                    (snapshot['revision'], time.time(), raw, snapshot['id'], username, expected_revision))
                if result.rowcount != 1:
                    raise DevError(409, 'revision_conflict')
            db.execute('INSERT INTO requests VALUES (?,?,?,?)', (username, key, digest(payload), encoded(response)))
