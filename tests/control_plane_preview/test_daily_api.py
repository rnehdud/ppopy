"""Daily routes are additive and never expose Google credentials or mutate routine checks."""

from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
from urllib.parse import parse_qs, urlsplit

import httpx
from fastapi.testclient import TestClient

from test_preview import create_app, ControlPlaneV3
from test_catalog import catalog, selections
from beauty_agent.proactive.cache import SQLiteDailyCache
from beauty_agent.proactive.calendar import GoogleCalendarOAuthProvider, StaticCalendarProvider, SCOPE
from beauty_agent.proactive.contracts import WeatherSnapshot
from beauty_agent.proactive.service import ProactiveDailyService
from beauty_agent.proactive.weather import StaticWeatherProvider
from beauty_agent.v3_contracts import SLMResponse
from tools.control_plane_review import ReviewHub


class DailyGenerator:
    def __init__(self):
        self.requests = []

    async def generate(self, request):
        self.requests.append(request.model_dump(mode="json"))
        return SLMResponse(mode=request.mode, content="확인한 정보의 범위에서 안내해요.")


def make_service(hub, calendar, tmp_path):
    return ProactiveDailyService(ReviewHub(hub), StaticWeatherProvider(WeatherSnapshot(
        observed_at=datetime.now(timezone.utc), status="known", temperature_c=20,
        humidity_pct=30, uv_index_max=8, precipitation_probability=10, source="synthetic_weather",
    )), calendar, SQLiteDailyCache(tmp_path / "daily.sqlite3"))


def test_google_routes_bind_state_to_browser_and_disconnect_clears_token(tmp_path):
    calls = []
    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={"access_token": "SYNTHETIC_ACCESS", "expires_in": 3600, "scope": SCOPE})
    calendar = GoogleCalendarOAuthProvider(
        client_id="SYNTHETIC_ID", client_secret="SYNTHETIC_SECRET",
        token_path=tmp_path / "outputs/token.json",
        redirect_uri="http://testserver/preview/auth/google/callback", transport=httpx.MockTransport(handler),
    )
    hub = ControlPlaneV3()
    service = make_service(hub, calendar, tmp_path)
    with TestClient(create_app(hub, daily_service=service)) as client:
        assert client.get("/preview/auth/google/status").json() == {"connected": False, "configured": True}
        login = client.get("/preview/auth/google/login", follow_redirects=False)
        assert login.status_code == 302
        state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
        assert "HttpOnly" in login.headers["set-cookie"] and "SameSite=lax" in login.headers["set-cookie"]
        invalid = client.get("/preview/auth/google/callback", params={"state": "wrong", "code": "SYNTHETIC_CODE"})
        assert invalid.status_code == 400 and not calls
        valid = client.get("/preview/auth/google/callback", params={"state": state, "code": "SYNTHETIC_CODE"},
                           follow_redirects=False)
        assert valid.status_code == 303 and valid.headers["location"] == "/?daily=connected"
        assert calendar.token_path.exists()
        assert "SYNTHETIC_ACCESS" not in client.get("/preview/auth/google/status").text
        assert "SYNTHETIC_SECRET" not in valid.text
        assert client.post("/preview/auth/google/disconnect").json()["connected"] is False
        assert not calendar.token_path.exists()
        assert service.cache._connection.execute("SELECT COUNT(*) FROM daily_recommendation").fetchone()[0] == 0


def test_catalog_evidence_and_daily_maintain_keep_original_routine(catalog, tmp_path):
    generator = DailyGenerator()
    hub = ControlPlaneV3(slm_client=generator)
    # Choose a usable toner and cream. Neither needs a changed-routine judgment.
    service = make_service(hub, StaticCalendarProvider(synthetic_demo=True), tmp_path)
    with TestClient(create_app(hub, catalog=catalog, daily_service=service)) as client:
        reply = client.post("/preview/start", json={
            "request_id": "maintain", "goal": "review",
            "products": selections(catalog, ["toner", "cream"]),
        })
        assert reply.status_code == 200
        while reply.json()["status"] == "awaiting_user":
            q = reply.json()["questions"][0]
            choice_ids = {c["id"] for c in q["choices"]}
            slot = q["id"].split("|")[-1]
            if slot == "context.product_discomfort" or q["id"] == "safety":
                value = "ordinary"
            elif q["id"] == "preview.skin_state":
                value = "none"
            else:
                value = "unknown" if "unknown" in choice_ids else q["choices"][0]["id"]
            reply = client.post("/v3/turns", json={
                "request_id": "maintain",
                "choice_selection": {"question_id": q["id"], "choice_id": value, "turn_index": q["turn_index"]},
            })
        assert reply.json()["status"] == "held"  # No unsafe fact, but no change decision.
        original = deepcopy(hub._sessions["maintain"].doc)
        daily = client.post("/preview/daily/recommendation", json={"request_id":"maintain"})
        assert daily.status_code == 200, daily.text
        assert daily.json()["recommendation"]["status"] == "completed"
        assert daily.json()["recommendation"]["trace"]["slm_mode"] == "solution"
        assert daily.json()["recommendation"]["trace"]["rag_chunk_refs"]
        assert hub._sessions["maintain"].doc == original
        products = generator.requests[-1]["product_evidence"]
        assert all(p["status"] == "verified" and p["formula_status"] == "usable" for p in products)
        assert all("brand" in p and "display_category" in p for p in products)
        assert all("concentration" not in p and "ph" not in p for p in products)


def test_unusable_catalog_record_stays_unverified(catalog):
    hub = ControlPlaneV3()
    with TestClient(create_app(hub, catalog=catalog)) as client:
        response = client.post("/preview/start", json={
            "request_id": "conflict", "goal": "review",
            "products": selections(catalog, ["conflict"]),
        })
        assert response.status_code == 200
        products, refs = hub._extract_product_evidence(hub._sessions["conflict"])
        assert products[0]["status"] == "unverified" and not refs
        assert "confirmed_facts" not in products[0]


def test_load_local_env_populates_unset_variables(tmp_path, monkeypatch):
    import os
    from tools.control_plane_preview import load_local_env

    env_file = tmp_path / ".env"
    env_file.write_text(
        "# comment\n"
        "PPOPY_GOOGLE_CLIENT_ID='synthetic-id'\n"
        'PPOPY_GOOGLE_CLIENT_SECRET="synthetic-secret"\n'
        "PPOPY_EMPTY_KEY=\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("PPOPY_GOOGLE_CLIENT_ID", raising=False)
    monkeypatch.setenv("PPOPY_GOOGLE_CLIENT_SECRET", "already-set")
    monkeypatch.delenv("PPOPY_EMPTY_KEY", raising=False)

    load_local_env(env_file)
    assert os.environ["PPOPY_GOOGLE_CLIENT_ID"] == "synthetic-id"
    assert os.environ["PPOPY_GOOGLE_CLIENT_SECRET"] == "already-set"
    assert "PPOPY_EMPTY_KEY" not in os.environ


def test_daily_presets_seed_and_recommend_solution_and_hold(catalog, tmp_path):
    generator = DailyGenerator()
    hub = ControlPlaneV3(slm_client=generator)
    service = make_service(hub, StaticCalendarProvider(synthetic_demo=True), tmp_path)
    with TestClient(create_app(hub, catalog=catalog, daily_service=service)) as client:
        presets = client.get("/preview/daily/presets").json()["presets"]
        preset_ids = {item["id"] for item in presets}
        assert "dry_layering_routine" in preset_ids
        assert "discomfort_safety_hold" in preset_ids

        sol = client.post("/preview/daily/preset", json={"preset_id": "dry_layering_routine"})
        assert sol.status_code == 200, sol.text
        sol_body = sol.json()
        assert sol_body["recommendation"]["status"] == "completed"
        assert sol_body["recommendation"]["trace"]["slm_mode"] == "solution"
        assert len(sol_body["routine"]) == 3
        obs = generator.requests[-1]["confirmed_observations"]
        assert obs["context.concern"]["value"] == "dryness"
        assert obs["preview.skin_state"]["state"] == "known"

        hold = client.post("/preview/daily/preset", json={"preset_id": "discomfort_safety_hold"})
        assert hold.status_code == 200, hold.text
        hold_body = hold.json()
        assert hold_body["recommendation"]["status"] == "held"
        assert hold_body["expires_at"] is None

        missing = client.post("/preview/daily/preset", json={"preset_id": "unknown_preset"})
        assert missing.status_code == 422


def test_http_consultation_and_daily_use_separate_generators_and_preserve_prior(tmp_path):
    class ContextGenerator(DailyGenerator):
        async def generate(self, request):
            if any(key.startswith("weather.") for key in request.confirmed_observations):
                raise ValueError("Weather fields are excluded from this context pipeline")
            self.requests.append(request.model_dump(mode="json"))
            return SLMResponse(mode=request.mode, content="앞서 확인한 기준 루틴을 유지해요.")

    first_stage, daily_stage = ContextGenerator(), DailyGenerator()
    hub = ControlPlaneV3(slm_client=first_stage, daily_slm_client=daily_stage)
    service = make_service(hub, StaticCalendarProvider(synthetic_demo=True), tmp_path)
    with TestClient(create_app(hub, daily_service=service)) as client:
        reply = client.post("/v3/turns", json={"request_id": "two-stage"})
        while reply.json()["status"] == "awaiting_user":
            question = reply.json()["questions"][0]
            choices = {item["id"] for item in question["choices"]}
            slot = question["id"].split("|")[-1]
            desired = {
                "context.product_discomfort": "ordinary", "method.friction": "strong",
                "method.drying": "rubbing_strongly", "preview.skin_state": "none", "safety": "ordinary",
            }.get(slot, "unknown")
            reply = client.post("/v3/turns", json={"request_id": "two-stage", "choice_selection": {
                "question_id": question["id"], "turn_index": question["turn_index"],
                "choice_id": desired if desired in choices else "unknown",
            }})
            assert reply.status_code == 200, reply.text
        assert reply.json()["status"] == "completed"
        assert len(first_stage.requests) == 1 and daily_stage.requests == []
        source = hub._sessions["two-stage"]
        prior = (source.last_solution_message, source.last_solution_status,
                 deepcopy(source.last_solution_evidence_refs))
        original_doc = deepcopy(source.doc)
        daily = client.post("/preview/daily/recommendation", json={"request_id": "two-stage"})
        assert daily.status_code == 200, daily.text
        assert daily.json()["recommendation"]["status"] == "completed"
        assert len(first_stage.requests) == len(daily_stage.requests) == 1
        slot = daily_stage.requests[0]["confirmed_observations"]["routine.prior_solution_guidance"]
        assert slot == {"variable_id": "routine.prior_solution_guidance", "state": "known",
                        "value": prior[0], "source": "automated_extraction", "confirmed_by_user": False}
        assert source.doc == original_doc
        assert (source.last_solution_message, source.last_solution_status, source.last_solution_evidence_refs) == prior
        assert client.post("/preview/daily/recommendation", json={"request_id": "two-stage"}).json()["cache_hit"]
        source.last_solution_message = "추가 상담에서 새로 확인한 기준 루틴 안내예요."
        changed = client.post("/preview/daily/recommendation", json={"request_id": "two-stage"})
        assert changed.status_code == 200 and not changed.json()["cache_hit"]
        assert daily_stage.requests[-1]["confirmed_observations"]["routine.prior_solution_guidance"]["value"] == source.last_solution_message
        slots = [item["slot"] for item in changed.json()["timeline"]]
        assert slots == ["morning", "pre_event", "evening"]


def test_proactive_run_mirror_latest_and_debug_key_guards(tmp_path, monkeypatch):
    generator = DailyGenerator()
    hub = ControlPlaneV3(slm_client=generator)
    service = make_service(hub, StaticCalendarProvider(synthetic_demo=True), tmp_path)
    monkeypatch.setenv("PPOPY_PROACTIVE_DEBUG", "false")
    monkeypatch.setenv("PPOPY_PROACTIVE_API_KEY", "test-proactive-key")

    with TestClient(create_app(hub, daily_service=service)) as client:
        assert client.get("/preview/daily/presets").status_code == 403
        assert client.get("/proactive/mirror/latest", params={"user_id": "u1"}).status_code == 401
        assert client.post("/proactive/run", json={
            "snapshot": {
                "user_id": "u1",
                "routine": [{"product_id": "P1", "version": "v1", "name": "합성 클렌저", "schedule": "evening", "order": 1}],
            }
        }).status_code == 401

        headers = {"X-Ppopy-Proactive-Key": "test-proactive-key"}
        assert client.get("/proactive/mirror/latest", params={"user_id": "u1"}, headers=headers).json()["status"] == "empty"
        run = client.post("/proactive/run", headers=headers, json={
            "snapshot": {
                "user_id": "u1",
                "routine": [{"product_id": "P1", "version": "v1", "name": "합성 클렌저", "schedule": "evening", "order": 1}],
                "prior_solution_status": "completed",
                "prior_solution_message": "부드럽게 세안해 주세요.",
            }
        })
        assert run.status_code == 200, run.text
        assert run.json()["slm_debug"] is None

        mirror = client.get("/proactive/mirror/latest", params={"user_id": "u1"}, headers=headers)
        assert mirror.status_code == 200
        m = mirror.json()
        assert m["status"] == "ready" and m["output_only"] is True
        assert "slm_debug" not in m and "한강 러닝" not in mirror.text
