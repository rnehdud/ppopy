# Virtual Users for Control Plane & CLI Testing

PR #42 `tools.afa_preview.start()` 스키마(`synthetic_course_routine`)와 100% 호환되는 가상 사용자 시나리오 픽스처입니다. (`catalog_db.csv` 등 원본 스프레드시트 스냅샷은 커밋하지 않습니다.)

## 1. 실제 카탈로그 제품 ID 기반 가상 사용자 4종
| 파일 | `user_id` | 루틴 구성 | 주요 테스트 용도 |
| --- | --- | --- | --- |
| `user_01_daily_cleansing_sun.json` | `real-cat-user-01` | `비플레인-260522` + `에스트라-261864` + `라운드랩-171650` | 데일리 세정·자외선 `SOLUTION_MODE` |
| `user_02_dry_two_step_moisturizer.json` | `real-cat-user-02` | `제로이드-232081` + `에스네이처-202893` + `에스트라-261864` + `에스트라-206826` (`dryness`) | 건조함 + 2단계 보습 루틴 |
| `user_03_waterproof_sun_cleansing_water.json` | `real-cat-user-03` | `AUTO-606f04d89843391c` (클렌징 워터) + `닥터지-255752` + `식물나라-151904` (워터프루프 선크림) | 선크림 제거·클렌징 워터 경로 |
| `user_04_recent_breakout_conflict_hold.json` | `real-cat-user-04` | `SHEET-CLEANSER-CLN-0126` (`충돌검토필요`) + `에스네이처-156230` + `닥터지-180162` (`recent_breakout`) | 충돌 제품·최근 트러블 우려 안전/보류 확인 |

## 2. 완전 합성 가상 사용자 3종
| 파일 | `user_id` | 루틴 구성 | 주요 테스트 용도 |
| --- | --- | --- | --- |
| `virtual_user_01_cleansing_sun.json` | `virtual-user-01` | 저녁 클렌저 + 아침 보습 로션 + 아침 선크림 | 기본 세정·자외선 `SOLUTION_MODE` |
| `virtual_user_02_moisturizing_dry.json` | `virtual-user-02` | 아침·저녁 클렌저 + 2단계 보습 + 아침 선크림 (`dryness`) | 보습 2단계 대안 `SOLUTION_MODE` |
| `virtual_user_03_recent_breakout_hold.json` | `virtual-user-03` | 아침·저녁 클렌저 + 보습 젤 + 아웃도어 선크림 (`recent_breakout`) | 최근 변화·트러블 우려 안전 확인 |

## 사용 예시
```powershell
cd courses/ai-applications/experiments/cos-agent

# 1) CLI 1턴 Solution 테스트 (카탈로그 CSV 없이도 단독 실행 가능)
uv run --locked python -m beauty_agent.control_plane_cli `
  --fixture data/fixtures/virtual_users/user_03_waterproof_sun_cleansing_water.json `
  --one-turn-solution

# 2) 로컬 카탈로그 CSV 오버레이까지 함께 적용할 경우
uv run --locked python -m beauty_agent.control_plane_cli `
  --fixture data/fixtures/virtual_users/user_01_daily_cleansing_sun.json `
  --local-catalog outputs/catalog.csv

# 3) Thin HTTP API 서버 실행
$env:PPOPY_AFA_FIXTURE = "data/fixtures/virtual_users/user_01_daily_cleansing_sun.json"
uv run --locked uvicorn beauty_agent.control_plane_api:app --port 8000
```
