"""Add daily endpoints before the preview's static file mount."""

from datetime import datetime
import os
from pathlib import Path
import secrets
from typing import Literal
from urllib.parse import urlsplit
import uuid
from zoneinfo import ZoneInfo

from fastapi import Query, Request
from fastapi.responses import JSONResponse, RedirectResponse
import httpx
from pydantic import BaseModel, ConfigDict, Field

from .cache import SQLiteDailyCache
from .calendar import GoogleCalendarOAuthProvider, StaticCalendarProvider
from .contracts import (
    DailyRecommendationResponse,
    MirrorCalendarResponse,
    MirrorDisplayResponse,
    RoutineSnapshot,
)
from .presets import list_presets, seed_preset_session
from .service import ContextChanged, ProactiveDailyService
from .token_store import SQLiteTokenStore
from .weather import OpenMeteoWeatherProvider


class DailyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    request_id: str | None = Field(default=None, min_length=1, max_length=120)
    user_id: str = Field(default="default", min_length=1, max_length=120)
    deployment_context: Literal["synthetic_test"] = "synthetic_test"
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    force_refresh: bool = False


class PresetDailyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    preset_id: str = Field(min_length=1, max_length=80)
    user_id: str = Field(default="default", min_length=1, max_length=120)
    deployment_context: Literal["synthetic_test"] = "synthetic_test"
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    force_refresh: bool = False


class ProactiveRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    snapshot: RoutineSnapshot
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    force_refresh: bool = False


def build_service(hub):
    client_id = os.environ.get("PPOPY_GOOGLE_CLIENT_ID", "").strip()
    secret = os.environ.get("PPOPY_GOOGLE_CLIENT_SECRET", "").strip()
    if client_id and secret:
        store_path = os.environ.get("PPOPY_GOOGLE_TOKEN_STORE_PATH", "").strip()
        legacy_path = os.environ.get("PPOPY_GOOGLE_TOKEN_PATH", "").strip()
        token_kwargs = (
            {"token_path": Path(legacy_path)}
            if legacy_path and not store_path
            else {"token_store": SQLiteTokenStore(store_path or "outputs/google_oauth_tokens.sqlite3")}
        )
        calendar = GoogleCalendarOAuthProvider(
            client_id=client_id, client_secret=secret,
            redirect_uri=os.environ.get("PPOPY_GOOGLE_REDIRECT_URI", "").strip()
            or "http://127.0.0.1:4188/preview/auth/google/callback",
            **token_kwargs,
        )
    else:
        calendar = StaticCalendarProvider(synthetic_demo=True)
    return ProactiveDailyService(
        hub, OpenMeteoWeatherProvider(), calendar,
        SQLiteDailyCache(os.environ.get("PPOPY_DAILY_CACHE_PATH", "").strip() or "outputs/daily_cache.sqlite3"),
    )


def install_daily_routes(app, hub, service=None, *, catalog=None):
    # Lazy construction avoids credentials/cache filesystem work on module import.
    app.state.daily_service = service

    def daily():
        if app.state.daily_service is None:
            app.state.daily_service = build_service(hub)
        return app.state.daily_service

    def error(code, status=400):
        return JSONResponse(status_code=status, content={"error": {"code": code}},
                            headers={"Cache-Control": "no-store"})

    def same_origin(request):
        origin = request.headers.get("origin")
        host = urlsplit(origin).netloc if origin else None
        return (request.headers.get("sec-fetch-site") != "cross-site"
                and (origin is None or host == request.url.netloc))

    def debug_enabled() -> bool:
        return os.environ.get("PPOPY_PROACTIVE_DEBUG", "true").strip().lower() not in {
            "0", "false", "no", "off",
        }

    def check_proactive_key(request: Request) -> JSONResponse | None:
        expected = os.environ.get("PPOPY_PROACTIVE_API_KEY", "").strip()
        if not expected:
            return None
        provided = request.headers.get("x-ppopy-proactive-key", "")
        if not provided or not secrets.compare_digest(provided, expected):
            return error("unauthorized", 401)
        return None

    def resolve_coords(latitude: float | None, longitude: float | None) -> tuple[float, float]:
        lat = float(os.environ.get("PPOPY_WEATHER_LAT", "").strip() or 37.5665) if latitude is None else latitude
        lon = float(os.environ.get("PPOPY_WEATHER_LON", "").strip() or 126.9780) if longitude is None else longitude
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError("Invalid coordinates")
        return lat, lon

    @app.get("/preview/auth/google/status")
    async def google_status(user_id: str = Query(default="default", min_length=1, max_length=120)):
        return JSONResponse(daily().calendar.status(user_id=user_id), headers={"Cache-Control": "no-store"})

    @app.get("/preview/auth/google/login")
    async def google_login(user_id: str = Query(default="default", min_length=1, max_length=120)):
        calendar = daily().calendar
        if not isinstance(calendar, GoogleCalendarOAuthProvider):
            return error("google_not_configured", 503)
        try:
            url, nonce = calendar.login(user_id=user_id)
        except ValueError:
            return error("oauth_unavailable")
        response = RedirectResponse(url, status_code=302, headers={"Cache-Control": "no-store"})
        response.set_cookie("ppopy_oauth", nonce, httponly=True, samesite="lax", max_age=600,
                            path="/preview/auth/google", secure=calendar.redirect_uri.startswith("https://"))
        return response

    @app.get("/preview/auth/google/callback")
    async def google_callback(request: Request, state: str = "", code: str = ""):
        calendar = daily().calendar
        if not isinstance(calendar, GoogleCalendarOAuthProvider):
            return error("google_not_configured", 503)
        try:
            user_id = await calendar.callback(code, state, request.cookies.get("ppopy_oauth", ""))
        except (ValueError, httpx.HTTPError, OSError):
            return error("oauth_callback_rejected")
        daily().invalidate(user_id=user_id)
        response = RedirectResponse("/?daily=connected", status_code=303,
                                    headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
        response.delete_cookie("ppopy_oauth", path="/preview/auth/google")
        return response

    @app.post("/preview/auth/google/disconnect")
    async def google_disconnect(
        request: Request, user_id: str = Query(default="default", min_length=1, max_length=120),
    ):
        if not same_origin(request):
            return error("cross_origin_rejected", 403)
        await daily().disconnect(user_id=user_id)
        return JSONResponse(daily().calendar.status(user_id=user_id), headers={"Cache-Control": "no-store"})

    @app.post("/preview/daily/recommendation", response_model=DailyRecommendationResponse)
    async def recommendation(request: Request, payload: DailyRequest):
        if not same_origin(request):
            return error("cross_origin_rejected", 403)
        try:
            latitude, longitude = resolve_coords(payload.latitude, payload.longitude)
            request_id = payload.request_id or request.cookies.get("ppopy_daily_routine", "")
            result = await daily().recommend(
                request_id, latitude, longitude,
                force_refresh=payload.force_refresh,
                user_id=payload.user_id,
                include_debug=debug_enabled(),
            )
            response = JSONResponse(result.model_dump(mode="json"), headers={"Cache-Control": "no-store"})
            response.set_cookie("ppopy_daily_routine", request_id, httponly=True,
                                samesite="strict", path="/preview", max_age=86400)
            return response
        except ContextChanged:
            return error("daily_context_changed", 409)
        except ValueError:
            return error("completed_routine_required", 409)

    @app.delete("/preview/daily/cache")
    async def invalidate_cache(
        request: Request, user_id: str | None = Query(default=None, min_length=1, max_length=120),
    ):
        if not same_origin(request):
            return error("cross_origin_rejected", 403)
        daily().invalidate(user_id=user_id)
        return {"invalidated": True}

    @app.get("/preview/daily/presets")
    async def daily_presets():
        if not debug_enabled():
            return error("debug_disabled", 403)
        return JSONResponse({"presets": list_presets(catalog)}, headers={"Cache-Control": "no-store"})

    @app.post("/preview/daily/preset", response_model=DailyRecommendationResponse)
    async def recommend_preset(request: Request, payload: PresetDailyRequest):
        if not debug_enabled():
            return error("debug_disabled", 403)
        if not same_origin(request):
            return error("cross_origin_rejected", 403)
        if catalog is None:
            return error("catalog_not_configured", 503)
        try:
            latitude, longitude = resolve_coords(payload.latitude, payload.longitude)
            request_id = f"preset-{payload.preset_id}-{uuid.uuid4().hex[:8]}"
            await seed_preset_session(hub, catalog, payload.preset_id, request_id)
            result = await daily().recommend(
                request_id, latitude, longitude,
                force_refresh=payload.force_refresh,
                user_id=payload.user_id,
                include_debug=True,
            )
            response = JSONResponse(result.model_dump(mode="json"), headers={"Cache-Control": "no-store"})
            response.set_cookie(
                "ppopy_daily_routine", request_id, httponly=True,
                samesite="strict", path="/preview", max_age=86400,
            )
            return response
        except ContextChanged:
            return error("daily_context_changed", 409)
        except ValueError:
            return error("preset_unavailable", 422)

    @app.post("/proactive/run", response_model=DailyRecommendationResponse)
    async def proactive_run(request: Request, payload: ProactiveRunRequest):
        if (auth_error := check_proactive_key(request)) is not None:
            return auth_error
        try:
            latitude, longitude = resolve_coords(payload.latitude, payload.longitude)
            result = await daily().recommend_for_snapshot(
                payload.snapshot, latitude, longitude,
                force_refresh=payload.force_refresh,
                include_debug=debug_enabled(),
            )
            return JSONResponse(result.model_dump(mode="json"), headers={"Cache-Control": "no-store"})
        except ContextChanged:
            return error("daily_context_changed", 409)
        except ValueError:
            return error("invalid_routine_snapshot", 422)

    @app.get("/proactive/mirror/latest", response_model=MirrorDisplayResponse)
    async def mirror_latest(
        request: Request, user_id: str = Query(default="default", min_length=1, max_length=120),
    ):
        if (auth_error := check_proactive_key(request)) is not None:
            return auth_error
        result = daily().get_mirror_latest(user_id=user_id)
        return JSONResponse(result.model_dump(mode="json"), headers={"Cache-Control": "no-store"})

    @app.get("/proactive/mirror/calendar", response_model=MirrorCalendarResponse)
    async def mirror_calendar(
        request: Request, user_id: str = Query(default="default", min_length=1, max_length=120),
    ):
        if (auth_error := check_proactive_key(request)) is not None:
            return auth_error
        svc = daily()
        day = svc.clock().astimezone(ZoneInfo("Asia/Seoul")).date()
        oauth_status = svc.calendar.status(user_id=user_id)
        snap = await svc.calendar.snapshot(day, user_id=user_id)
        result = MirrorCalendarResponse(
            user_id=user_id,
            date=day,
            source=snap.source,
            status=snap.status,
            configured=bool(oauth_status.get("configured", False)),
            connected=bool(oauth_status.get("connected", False)),
            events=list(snap.events),
        )
        return JSONResponse(result.model_dump(mode="json"), headers={"Cache-Control": "no-store"})
