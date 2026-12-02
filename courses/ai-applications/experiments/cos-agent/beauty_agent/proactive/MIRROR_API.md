# Smart Mirror UI & Standalone Proactive Backend API

스마트 미러 UI(출력 전용 디스플레이)와 스케줄러/앱 백엔드가 `beauty_agent/proactive/` 모듈을 직접 연동하기 위한 계약 문서입니다.

## 1. 아키텍처 요약

- **스마트 미러 UI**: 입력·승인·루틴 수정 기능 없이 **`GET /proactive/mirror/latest`**만 주기적으로 폴링하여 화면에 표시합니다 (`output_only: true`, `requires_approval: true`, `saved: false`).
- **스케줄러 / 앱 백엔드**: 아침 사용 시각 전 **`POST /proactive/run`**에 사용자의 확정 루틴 스냅샷(`RoutineSnapshot`)을 전달해 날씨 + Google Calendar 신호를 반영한 일일 추천을 생성하고 캐시에 적재합니다.
- **프라이버시 경계**: `MirrorDisplayResponse`에는 **캘린더 일정 제목 원문**, **OAuth 토큰/상태**, **`slm_debug` 프롬프트 내역**이 절대 포함되지 않습니다. 야외 활동은 열거형 신호(`schedule_signal`)로만 제공됩니다.

---

## 2. 인증 헤더 (선택)

서버 환경변수 `PPOPY_PROACTIVE_API_KEY`가 설정된 경우, `/proactive/run`과 `/proactive/mirror/latest` 요청에 아래 헤더를 포함해야 합니다 (미일치 시 `401 unauthorized`).

```http
X-Ppopy-Proactive-Key: <PPOPY_PROACTIVE_API_KEY>
```

---

## 3. 스마트 미러 읽기 API: `GET /proactive/mirror/latest`

- **Query**: `user_id` (기본값 `"default"`, 최대 120자)
- **권장 폴링 주기**: 5~15분 간격 (또는 아침 시간대 진입 시 1회 + 새로고침 버튼)

### 상태별 응답 예시

#### A. `status: "ready"` (정상 표시)
```json
{
  "mode": "development_preview",
  "production_enabled": false,
  "requires_approval": true,
  "saved": false,
  "output_only": true,
  "user_id": "user-01",
  "date": "2026-12-02",
  "status": "ready",
  "weather": {
    "observed_at": "2026-12-02T07:00:00+09:00",
    "source": "open-meteo",
    "status": "known",
    "temperature_c": 4.2,
    "humidity_pct": 35.0,
    "uv_index_max": 3.1,
    "precipitation_probability": 10.0,
    "temp_delta_c": -4.5,
    "humidity_delta_pct": -18.0,
    "uv_delta": 0.4,
    "change_badges": ["기온 하강", "습도 급감", "공기 건조"]
  },
  "schedule_signal": {
    "status": "known",
    "source": "calendar_hint",
    "outdoor_window": "afternoon",
    "activity_hint": "exercise"
  },
  "routine": [
    {"product_id": "P1", "version": "...", "name": "폼 클렌저", "schedule": "evening", "order": 1},
    {"product_id": "P2", "version": "...", "name": "데일리 로션", "schedule": "both", "order": 2}
  ],
  "timeline": [
    {
      "slot": "morning",
      "time_label": "아침 · 외출 전",
      "title": "아침 루틴 준비 (데일리 로션)",
      "summary": "건조함에 대비해 세안 직후 보습제를 꼼꼼히 챙겨주세요. (오후 야외 일정 예정)",
      "trigger": "weather_delta"
    }
  ],
  "briefing_message": "오늘 아침은 어제보다 습도가 낮아...",
  "hold_reason": null,
  "evidence_refs": ["ref:moisturizing-032"],
  "generated_at": "2026-12-02T06:55:00+09:00",
  "expires_at": "2026-12-02T07:25:00+09:00"
}
```

#### B. `status: "held"` (안전 보류 — 추천 숨김 필수)
- 미러 UI는 `briefing_message`나 `timeline`을 표시하지 말고, `hold_reason` 또는 **"앱에서 루틴 안전 확인이 필요해요"** 안내 카드만 띄워야 합니다.

#### C. `status: "empty"` (아직 오늘 추천 미생성)
- 시간·날씨 기본 위젯만 표시하거나 **"오늘의 루틴 브리핑 대기 중"** 상태를 표시합니다.

---

## 4. 스케줄러 / 앱 백엔드 실행 API: `POST /proactive/run`

앞단 `ControlPlaneV3` 메모리 세션 없이, 외부 DB에 저장된 확정 루틴 스냅샷으로 일일 추천을 생성·캐싱합니다.

```json
{
  "snapshot": {
    "user_id": "user-01",
    "routine": [
      {"product_id": "P1", "version": "v1", "name": "폼 클렌저", "schedule": "evening", "order": 1},
      {"product_id": "P2", "version": "v1", "name": "데일리 선크림", "schedule": "morning", "order": 2}
    ],
    "confirmed_observations": {
      "context.goal": {"state": "known", "value": "review", "source": "user_report", "confirmed_by_user": true}
    },
    "product_evidence": [],
    "prior_solution_status": "completed",
    "prior_solution_message": "기존 루틴을 부드럽게 유지하세요.",
    "must_hold": false
  },
  "latitude": 37.5665,
  "longitude": 126.9780,
  "force_refresh": false
}
```

---

## 5. Modal 상시 서빙(`modal deploy`) 및 운영 모드 전환

1. **Modal 워커 상시 배포**:
   ```powershell
   uv run --python 3.12 --project courses/ai-applications/experiments/cos-agent --locked --group modal modal deploy courses/ai-applications/experiments/cos-agent/deploy/modal_qwen35_preview.py
   ```
2. **백엔드 서버 환경변수**:
   ```powershell
   $env:PPOPY_MODAL_DEPLOYED_APP = "ppopy-qwen35-preview"
   $env:PPOPY_PROACTIVE_DEBUG = "false"          # slm_debug 및 /preview/daily/preset* 차단
   $env:PPOPY_PROACTIVE_API_KEY = "random-secret"
   $env:PPOPY_GOOGLE_TOKEN_STORE_PATH = "outputs/google_oauth_tokens.sqlite3"
   ```
3. **Google OAuth 멀티유저 연결**:
   - `/preview/auth/google/login?user_id=user-01` → Google 동의 후 `user_id`별로 `SQLiteTokenStore`에 격리 저장됩니다.
