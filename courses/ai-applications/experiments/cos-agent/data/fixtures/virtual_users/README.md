# Synthetic Virtual Users for Control Plane & CLI Testing

PR #42 `tools.afa_preview.start()` 스키마(`synthetic_course_routine`)와 100% 호환되는 **가상 사용자 3명** 합성 픽스처입니다. 실제 사용자 데이터나 운영 카탈로그 스냅샷이 아니며, PostgreSQL/Weather Hydration 계층을 로컬에서 대체 테스트할 때 사용합니다.

| 파일 | `user_id` | 루틴 구성 | 주요 테스트 용도 |
| --- | --- | --- | --- |
| `virtual_user_01_cleansing_sun.json` | `virtual-user-01` | 저녁 클렌저 + 아침 보습 로션 + 아침 선크림 | 기본 세정·자외선 `SOLUTION_MODE` |
| `virtual_user_02_moisturizing_dry.json` | `virtual-user-02` | 아침·저녁 클렌저 + 2단계 보습(에멀전+크림) + 아침 선크림 (`dryness`) | 보습 2단계 축소/유지 대안 `SOLUTION_MODE` |
| `virtual_user_03_recent_breakout_hold.json` | `virtual-user-03` | 아침·저녁 클렌저 + 보습 젤 + 아웃도어 선크림 (`recent_breakout`) | 최근 변화·트러블 우려 및 `HOLD_MODE` 안전 확인 |

## 사용 예시
```powershell
cd courses/ai-applications/experiments/cos-agent

# CLI 대화형 또는 1턴 Solution 테스트
uv run --locked python -m beauty_agent.control_plane_cli --fixture data/fixtures/virtual_users/virtual_user_02_moisturizing_dry.json --one-turn-solution

# Thin HTTP API 서버에 특정 가상 사용자 지정
$env:PPOPY_AFA_FIXTURE = "data/fixtures/virtual_users/virtual_user_01_cleansing_sun.json"
uv run --locked uvicorn beauty_agent.control_plane_api:app --port 8000
```
