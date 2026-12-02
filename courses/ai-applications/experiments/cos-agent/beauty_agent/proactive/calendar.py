"""OAuth credentials stay local. Only enum-valued activity hints reach inference."""

import asyncio
import base64
from datetime import date, datetime, time, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import secrets
from typing import Protocol
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import httpx

from .contracts import CalendarActivityHint, CalendarEventSummary, CalendarSnapshot
from .token_store import FileTokenStore, OAuthTokenStore

SCOPE = "https://www.googleapis.com/auth/calendar.readonly"
SEOUL = ZoneInfo("Asia/Seoul")


class CalendarProvider(Protocol):
    def status(self, user_id: str = "default") -> dict[str, bool]: ...
    async def snapshot(self, day: date, user_id: str = "default") -> CalendarSnapshot: ...
    async def disconnect(self, user_id: str = "default") -> None: ...


def _classify_event_title(title_text: str) -> str | None:
    title = title_text.casefold()
    exercise = any(word in title for word in (
        "러닝", "달리기", "조깅", "등산", "테니스", "골프", "축구", "자전거", "수영",
        "running", "hiking", "tennis", "golf", "soccer", "cycling", "swimming",
    ))
    outdoor = exercise or any(word in title for word in (
        "야외", "공원", "한강", "피크닉", "산책", "outdoor", "picnic", "walk",
    ))
    outing = any(word in title for word in ("장시간 외출", "종일 외출", "여행", "day trip"))
    if not (outdoor or outing):
        return None
    return "exercise" if exercise else "extended_outing" if outing else "outdoor"


def extract_activity_hints(events: list[CalendarEventSummary]) -> CalendarActivityHint:
    """Bounded literal matching. An absent match remains unknown, never 'indoors'."""
    windows = set()
    activities = set()
    for event in events:
        activity = _classify_event_title(event.title)
        if activity is None:
            continue
        hour = event.start.astimezone(SEOUL).hour
        windows.add("morning" if hour < 12 else "afternoon" if hour < 18 else "evening")
        activities.add(activity)
    if not activities:
        return CalendarActivityHint()
    activity = next(value for value in ("exercise", "extended_outing", "outdoor") if value in activities)
    return CalendarActivityHint(
        status="known", activity_hint=activity,
        outdoor_window=next(iter(windows)) if len(windows) == 1 else "multiple",
    )


def earliest_matching_outdoor_start(events: list[CalendarEventSummary]) -> datetime | None:
    """Return only the earliest start timestamp for matched outdoor/exercise events."""
    starts = [event.start for event in events if _classify_event_title(event.title) is not None]
    return min(starts) if starts else None


class StaticCalendarProvider:
    def __init__(self, events: list[CalendarEventSummary] | None = None, *, synthetic_demo: bool = False):
        self.events = events or []
        self.synthetic_demo = synthetic_demo

    def status(self, user_id: str = "default") -> dict[str, bool]:
        return {"configured": False, "connected": False}

    async def snapshot(self, day: date, user_id: str = "default") -> CalendarSnapshot:
        events = self.events
        if self.synthetic_demo:
            start = datetime.combine(day, time(14), SEOUL)
            events = [CalendarEventSummary(title="합성 예시 · 한강 러닝", start=start,
                                           end=start + timedelta(hours=1))]
        return CalendarSnapshot(
            source="synthetic_calendar", status="known",
            events=[event for event in events if event.start.astimezone(SEOUL).date() == day],
        )

    async def disconnect(self, user_id: str = "default") -> None:
        self.events = []


class GoogleCalendarOAuthProvider:
    def __init__(
        self, *, client_id: str, client_secret: str, redirect_uri: str,
        token_path: Path | None = None, token_store: OAuthTokenStore | None = None,
        transport: httpx.AsyncBaseTransport | None = None, clock=None,
    ):
        if token_store is None:
            if token_path is None:
                raise ValueError("Provide token_store or token_path")
            token_store = FileTokenStore(token_path)
        self.client_id = client_id
        self.client_secret = client_secret
        self.redirect_uri = redirect_uri
        self.token_store = token_store
        self.token_path = token_path or (token_store.path if isinstance(token_store, FileTokenStore) else None)
        self.transport = transport
        self.clock = clock or (lambda: datetime.now(timezone.utc).timestamp())
        self._pending: dict[str, tuple[str, str, float, str]] = {}
        self._lock = asyncio.Lock()
        self._epoch = 0

    def _tokens(self, user_id: str = "default"):
        return self.token_store.get(user_id)

    def status(self, user_id: str = "default") -> dict[str, bool]:
        tokens = self._tokens(user_id)
        return {"configured": bool(self.client_id and self.client_secret),
                "connected": bool(tokens.get("refresh_token") or tokens.get("access_token"))}

    def login(self, user_id: str = "default") -> tuple[str, str]:
        if not self.status(user_id)["configured"]:
            raise ValueError("Google OAuth is not configured")
        now = self.clock()
        self._pending = {s: entry for s, entry in self._pending.items() if entry[2] > now}
        if len(self._pending) >= 32:
            raise ValueError("Too many pending OAuth requests")
        state, browser_nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
        self._pending[state] = (browser_nonce, verifier, now + 600, user_id)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
            "client_id": self.client_id, "redirect_uri": self.redirect_uri, "response_type": "code",
            "scope": SCOPE, "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
            "access_type": "offline", "prompt": "consent",
        }), browser_nonce

    async def _token_request(self, data):
        async with httpx.AsyncClient(transport=self.transport, timeout=8) as client:
            response = await client.post("https://oauth2.googleapis.com/token", data={
                "client_id": self.client_id, "client_secret": self.client_secret, **data,
            })
            response.raise_for_status()
            tokens = response.json()
        if not isinstance(tokens, dict):
            raise ValueError("Invalid OAuth token response")
        if not isinstance(tokens.get("access_token"), str) or not tokens["access_token"]:
            raise ValueError("Invalid OAuth token response")
        if tokens.get("scope") and SCOPE not in tokens["scope"].split():
            raise ValueError("Required scope was not granted")
        expires = float(tokens.get("expires_in", 3600))
        if not 0 < expires <= 86400:
            raise ValueError("Invalid token expiration")
        return {**tokens, "expires_at": self.clock() + expires}

    def _save(self, tokens, user_id: str = "default"):
        self.token_store.put(user_id, tokens)

    async def callback(self, code: str, state: str, browser_nonce: str) -> str:
        async with self._lock:
            pending = self._pending.pop(state, None)
            if (not pending or pending[2] <= self.clock()
                    or not secrets.compare_digest(pending[0], browser_nonce) or not code):
                raise ValueError("Invalid OAuth state")
            tokens = await self._token_request({
                "grant_type": "authorization_code", "code": code,
                "redirect_uri": self.redirect_uri, "code_verifier": pending[1],
            })
            user_id = pending[3]
            self._save(tokens, user_id)
            return user_id

    async def disconnect(self, user_id: str = "default") -> None:
        async with self._lock:
            self._epoch += 1
            self._pending = {s: entry for s, entry in self._pending.items() if entry[3] != user_id}
            tokens = self.token_store.delete(user_id)
        token = tokens.get("refresh_token") or tokens.get("access_token")
        if token:
            try:
                async with httpx.AsyncClient(transport=self.transport, timeout=5) as client:
                    await client.post("https://oauth2.googleapis.com/revoke", data={"token": token})
            except httpx.HTTPError:
                pass

    async def snapshot(self, day: date, user_id: str = "default") -> CalendarSnapshot:
        unknown = CalendarSnapshot(source="google_calendar", status="unknown")
        epoch = self._epoch
        try:
            async with self._lock:
                tokens = self._tokens(user_id)
                if tokens.get("expires_at", 0) <= self.clock() + 60:
                    if not tokens.get("refresh_token"):
                        return unknown
                    fresh = await self._token_request({
                        "grant_type": "refresh_token", "refresh_token": tokens["refresh_token"],
                    })
                    tokens = {**tokens, **fresh}
                    self._save(tokens, user_id)
                access_token = tokens.get("access_token")
            if not access_token:
                return unknown
            start = datetime.combine(day, time.min, SEOUL)
            events = []
            params = {
                "timeMin": start.isoformat(), "timeMax": (start + timedelta(days=1)).isoformat(),
                "singleEvents": "true", "orderBy": "startTime", "maxResults": 100,
                "fields": "items(summary,start,end,status),nextPageToken",
            }
            async with httpx.AsyncClient(transport=self.transport, timeout=8) as client:
                response = await client.get("https://www.googleapis.com/calendar/v3/calendars/primary/events",
                                            params=params, headers={"Authorization": "Bearer " + access_token})
                response.raise_for_status()
                data = response.json()
            if not isinstance(data, dict) or not isinstance(data.get("items", []), list):
                return unknown
            # An incomplete page must not be presented as the whole day's schedule.
            if data.get("nextPageToken"):
                return unknown
            for event in data.get("items", []):
                if not isinstance(event, dict):
                    return unknown
                if event.get("status") == "cancelled":
                    continue
                def event_time(part):
                    if "dateTime" in part:
                        return datetime.fromisoformat(part["dateTime"].replace("Z", "+00:00"))
                    return datetime.combine(date.fromisoformat(part["date"]), time.min, SEOUL)
                events.append(CalendarEventSummary(
                    title=str(event.get("summary", "제목 없음"))[:500],
                    start=event_time(event["start"]), end=event_time(event["end"]),
                ))
            if epoch != self._epoch:
                return unknown
            return CalendarSnapshot(source="google_calendar", status="known", events=events)
        except (httpx.HTTPError, ValueError, TypeError, KeyError, OSError, AttributeError):
            return unknown
