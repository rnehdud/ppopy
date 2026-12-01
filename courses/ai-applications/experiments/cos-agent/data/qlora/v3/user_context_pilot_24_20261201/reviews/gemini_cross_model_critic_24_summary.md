# `user_context_pilot_24_20261201` Cross-Model Critic 결과 요약

- **검수 대상**: `pilot_24.jsonl` / `critic_requests.jsonl` (24행, `279fd2e`)
- **검수 모델**: `gemini-cross-model-antigravity`
- **자동 게이트 (`HardSafetyGuardrail`)**: **24 / 24 PASS** (`flags=[]`, 영어 `unknown` 0건, `[H/K/W]` 금지 인용 0건)
- **의미·계약 Critic 집계**: **PASS 18 / FAIL 1 / REVIEW 5**

## FAIL 1건 · REVIEW 5건 내역
| 행 ID | 판정 | 사유 | 최소 수정안 |
| --- | --- | --- | --- |
| `ctx-pilot-0009` | **FAIL** | `past-01` `payload.value="hands"`인데 `scope.body_site="face"`로 모순됨 | `past-01.scope.body_site`를 `"hands"`로 수정 |
| `ctx-pilot-0005` | **REVIEW** | 반소매 팔 노출인데 `body_site="face"`로 고정됨 | `body_site`를 `"arms"` 또는 `"body"`로 수정 |
| `ctx-pilot-0007` | **REVIEW** | `confirmed_observations`에 `product.*` 키(`product.current_identity`, `product.ph`) 사용 | `product_evidence`로만 전달하고 `product.*` 관찰 키 제거 |
| `ctx-pilot-0016` | **REVIEW** | `confirmed_observations`에 `product.reported_ingredient` 키 사용 | `product_evidence.active_ingredients`로만 전달하고 `product.*` 관찰 키 제거 |
| `ctx-pilot-0018` | **REVIEW** | 팔 노출인데 `body_site="face"` 고정 + `0005`와 시나리오 중복 | `body_site` 수정 및 본 데이터 확장 시 시나리오 다양화 |
| `ctx-pilot-0020` | **REVIEW** | 입력 `persistent`인데 답변에 `"반복되는 불편"`(`repeated`)으로 표기 | `"지속되는 불편"`으로 수정 |

## 본 데이터셋(2,300턴+) 확장 전 구조적 보완 권고
1. **`current_routine.entries` 및 `period`/`position` 채움**: 파일럿 24건 중 20건이 `entries=[]`, 24건 전부 `period=null`이라 다제품·아침/저녁 스코프 구분 학습이 부족함.
2. **기존 2,290턴 변환 전략**: 기존 `clean_2290_20261130`은 **"첫 방문(`relevant_history=[]`, `current_routine`·`observation_scopes` 매핑)"**으로 변환해 재활용하고, 과거 이력·정정·행동 변화는 **신규 합성(400~600턴)**으로 분리 혼합 권장.
3. **실제 서빙 분포 일치**: `changes=[]` 일반 재방문 케이스 비율 유지 및 `Qwen3.5-9B` (`max_total_tokens=2365`) 기준 `max_seq_length >= 2560~3072` 확보.
