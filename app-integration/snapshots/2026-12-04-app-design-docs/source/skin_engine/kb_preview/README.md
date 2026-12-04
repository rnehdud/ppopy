# Poppy KB v0.6.2 앱 판단 엔진

2026-12-04 후속: 과거 명세 충돌 5건의 현재 기대값을 별도 고정했다. 입력 추가 없이 0.6.2에서 5/5 및 관련 552검사 통과. 기대값·검증 (`../../docs/launch_evidence/ledger/P3-A05-kb-five-reconciliation-20261204/REPORT.md`, 원본 작업 경로 참조). 과거 원문 감사는 당시 충돌 이력을 보존한다.

2026-12-04: 기본 앱·회원 점검은 `app_kb_runtime.json`에 고정된 **0.6.2-draft**와 `rules_v062.json`을 읽는다. 세안 시간만으로 판정하지 않고 실제 접촉 행동을 확인하며, 회원의 세안 후 당김 경로에서 동결된 참조 판정기를 실행한다. v0.7 회차·조합 보완 규칙은 0.6.2 위에 유지한다. 과거 복구는 별도 0.6 원문·정책과 기존 결과 해시로 제한한다. 로컬 구현·패키지 검증이며 운영 적용 기록은 연결 검증 원장 (`../../docs/launch_evidence/ledger/P3-A05-kb-v062-app-20261204/REPORT.md`, 원본 작업 경로 참조)을 따른다.

2026-11-05 AI 우선 전성분 후속 구현까지 반영. 운영 API와 기존 6성분 엔진을 대체하지 않는 로컬 모듈이다. 모든 출력은 `development_preview`, `production_enabled=false`다. AFA 입력·운영 실행은 거부한다. KB 원문/active/production_enabled, 운영 데이터, 원본 Google Sheets는 수정하지 않았다.

## 구현과 근거

- KB 원본 60카드, 입력·추가 질문·출처 레지스트리와 권고 텍스트를 재사용한다.
- `engine.py`: 검증, 입력 기반 카드/stage 선택, 여섯 비교 상태, 예외 우선, 추가 질문, 응답 반영·명시적 상충 해소, 근거 추적, 동일 안내 병합.
- `rules.json`: 60카드의 구조화 조건과 원문 조항 연결. 조건 분기213개 실행; 단순 로딩 수와 구분한다.
- `special.py`: KB에 명시된 수치·수치 경계, 필터 프로필, 기록된 제조업자 의견 비교. 새 임계값·확률을 만들지 않는다.
- `filter_properties.py`: 검토된 정확 필터 ID/물성 레코드만 프로필로 변환. 미매핑은 unclassified.
- `adapter.py`: 기존 제품 구조와 제품별 격리. 테스트 제품은 합성 맥락에서만 허용한다.
- `products.py`: readonly Sheet 스냅샷/CSV/XLSX 제품ID 조인, 원문 보존, 정확 토큰 추출과 판정용 관찰 변환. 기존 catalog_build 전성분 분리기를 재사용한다.
- `audit.py`, `coverage.py`, `demonstrate.py`: 원57개 감사, 카드60 실행 행렬, 실제11개 흐름 재현.
- `evidence_pipeline.py`: 출처·원문 위치·정확 매핑 검증, 필드별 활용 자격, 전하/화학계열 분리, 변경 영향 제품만 재처리, 표본 추출.
- `ingredient_features_v3.json`: 공개 근거와 검토 이력을 연결한 45개 성분 사전. AI 근거 검토와 실행 시 자동 매핑은 별개다.
- `source_reconciliation_v3.json`: 원본 행 hash에 묶인 충돌6건의 후속 대조. 전성분을 합치거나 공식몰 값으로 덮어쓰지 않는다.
- `revisions.py`, `manufacturer_preview.py`: 원 기대를 보존한 정정 합성 사례 및 명시적 개발용 제조업자 동등조건 비교. 운영 source-blind는 유지한다.
- `followup_audit.py`: 제품192/가격231·원57/정정4·카드60·실행 흐름·예외/표본·원본 무변경 hash를 재현한다.

원문 → 구조화 enum 매핑은 개발 계약이다. 자유서술 이해, 임의 성분 분류, LLM 권고 생성은 없다. `purpose_matched` 같은 값에는 실제 관찰·확인 출처가 필요하다. 입력 해석이 확인되지 않으면 unknown으로 남겨야 한다.

## 실행

저장소 루트에서 Python 3.10+ 권장. 핵심 엔진은 표준 라이브러리만 사용한다. 제품 어댑터는 기존 모듈 의존성 `openpyxl`, 테스트는 `pytest`가 필요하다.

```sh
python3 -m skin_engine.kb_preview tests/fixtures/kb_preview/hot_water.json
python3 -m skin_engine.kb_preview.coverage --output /tmp/card-matrix60.json
python3 -m skin_engine.kb_preview.audit --output /tmp/acceptance57.json
python3 -m skin_engine.kb_preview.followup_audit --output-dir /tmp/poppy-kb-ai-first
python3 -m skin_engine.kb_preview.demonstrate --output /tmp/flows11.json
python3 -m pytest -q tests/test_kb_preview.py tests/test_kb_preview_extended.py tests/test_kb_preview_products.py tests/test_kb_preview_completion_boundaries.py
```

`audit`와 원 acceptance 테스트는 미해결5개 때문에 **exit 1**이 정상적인 현재 결과다. 실패를 숨기는 XFAIL/skip은 없다. 예외를 정상 통과로 합산하지 않는다.

```python
from skin_engine.kb_preview import PreviewEngine
engine = PreviewEngine()
first = engine.evaluate(request)
updated_request, second = engine.answer(request, answers)
# 충돌 해소를 명시할 때만:
updated_request, result = engine.answer(updated_request, answers,
                                       resolve_conflicts=["method.water_temperature"])
```

## 입력·출력 계약

`mode=development_preview`, `project=Poppy`, `data_kind=synthetic|local_review` 필수. 합성 관찰을 local_review에 넣으면 거부한다. 실제 제품+합성 사용자는 synthetic으로 표시한다.

facts는 변수ID → `{value, state, source, reference}`다. state는 known/unknown/not_asked/declined/conflicting/not_applicable을 구분한다. source는 user_report/product_label/catalog_record/automated_extraction/service_default/literature/synthetic_fixture를 구분한다. 기본값과 문헌을 사용자의 관찰로 대체하지 않는다. known null과 출처 없는 관찰은 거부한다.

`card_ids` 생략 시 관찰 필드에 관련된 카드를 선택한다. 선택적 `lifecycle_stage`는 원 KB stage만 받는다. 명시 card_ids는 개발용 직접 실행이다. 서로 다른 제품은 `adapter.evaluate_routine`으로 분리한다. 다른 부위·단일 복합제품·개별 지시를 별도로 처리한다.

질문은 KB의 consumer_question_allowed만 사용하고 제품 물성은 질문 대신 evidence_requests로 남긴다. 거부한 항목을 다시 묻지 않는다. 미인식 enum도 명확화 대상으로 남긴다. `answer`는 기존 관찰을 보존하며 값이 달라지면 conflicting으로 만들고, 명시적 해소 없이 덮어쓰지 않는다.

카드별 aligned/difference/unknown/conflicting/not_applicable/exception, actions, 질문, 관찰 출처, 원 source ID·KB SHA·원 조항, 권고 문구와 후속 항목을 반환한다. overall maintain/adjust/hold는 개발 표현이며 위험·효능 점수가 아니다. P05의 aligned는 필터 프로필만, P07은 기록 의견만 뜻한다. 완제품 적합·순위로 사용하면 안 된다.

## 실제 제품 자료

원본: `data/kb_preview/cleanser_sheet_snapshot_20261105.json` (Google Sheets 읽기 전용, 4탭).

- 제품192, 판매가격231행을 제품ID로 연결. 가격은 1:N 그대로 유지한다.
- 원문확보162 / 버전대조완료24 / 충돌검토필요6. AI 탭 기작성 분석0. 이 상태를 새 사람 검증으로 바꾸지 않았다.
- 현행 사전45항목은 검증된 부분만 자동 활용한다. 개별 사람 승인을 개발 활용의 필수 게이트로 두지 않는다. 원문 확보/과거 상태를 새 사람 검토로 바꾸지 않는다.
- 제품별 부분 활용/해당 특징 미탐지/출처 제한을 구분한다. `not_detected_not_absence`는 부재 확인이 아니다. 미매핑 문자열에는 주석·구분자 없는 목록도 있으므로 화학물질 종수라고 부르지 않는다.
- 전성분만으로 pH·함량·자극성·세정력·제형기술을 정하지 않는다. SA 포함은 각질관리 역할과 다르다. 숫자 pH를 KB에 없는 경계로 분류하지 않는다.
- 원문 충돌6개 중 판매업자 표기2건만 해당 범위로 정리했고, 전성분/버전4건은 추가 자료가 필요하다. 원문은 모두 보존한다. 가격·브랜드·제조사로 운영 순위를 매기지 않는다.

다시 Sheet에 접근할 수 없으면 네 탭 `사람_기본.csv`, `사람_판매가격.csv`, `사람_추가정보.csv`, `AI_전성분추출.csv`를 UTF-8로 같은 폴더에 내보내거나, 같은 탭 이름을 가진 XLSX를 사용한다. 원본을 변경하지 않고 아래처럼 읽는다.

```sh
python3 -m skin_engine.kb_preview.products /path/to/csv-directory --output /tmp/products.json
python3 -m skin_engine.kb_preview.products /path/to/export.xlsx --output /tmp/products.json
```

## 검증과 남은 자료

AI 우선 후속 보고서 (`../../docs/launch_evidence/ledger/P3-A05-kb-ai-first-followup-20261105/REPORT.md`, 원본 작업 경로 참조)와 같은 폴더의 원57·정정4·카드60·실제 제품192·테스트 로그가 최신 증거다. 이전 경계/완료 감사는 역사로 보존한다.

원57개는 **52개 기대·정책 충족 / 입력 누락2 / 기대값 모순2 / 정책 격리1**을 그대로 보고한다. 이번 사용자 지시에 따라 T17·V06-T04 완전입력 합성 사례와 T37·T45 mixed_by_card 정정판4개를 별도로 구현했다. 원문 기대를 고치지 않았으므로 기존 엄격 테스트5개는 여전히 실패한다. 정정판과 신규 테스트의 통과를 원57 전체 통과로 합산하지 않는다.

T20/MP-01은 `compare_candidates(..., mode="development_qualitative_tiebreaker")`에서만 주요 조건이 모두 확인되고 동등할 때 원 KB의 정성적 제조업자 의견을 적용한다. 기본값은 source_blind이며 숫자 가점·미상 제조업자 감점·개인 불편/품질/필수 기능 무시는 없다. 운영 승인을 뜻하지 않는다.

남은 전성분4건은 사람 승인보다 동일 제품·옵션·시장·처방 버전의 원문 자료가 필요하다. 미매핑 일반 성분은 자동 조사 backlog이며 전수 사람 승인 목록이 아니다. `exceptions_and_backlog.json`과 `audit_samples.json`을 참조한다. 표본은 준비만 했으며 사람 감사/독립 AI 교차 검토/정확도 평가를 수행했다고 표시하지 않는다.

C03은60초 soft값과 경계횡단unknown을 적용한다. 원T03의180–300초 예시 또는 명시적 ‘수분간’ 보고는 비교하되61초를 위험으로 만들지 않는다. P05 필터는 정확한 물성 근거만 사용하고 미매핑은 유지한다.

앱 UI/운영 API 연결·실사용 효용 검증·배포는 범위 밖이며 활성화하지 않았다. 유료 API·실사용자 민감정보 전송·AFA 자료 접근은0이다.

## 제조 역량 정책 개정 · 2026-11-24

제조 근거를 일괄 배제하던 운영 원칙은 사용자 요청으로 개정했다. `../config/manufacturing_evidence.json`의 검증된 제품·제품군 연결 근거에 한해 제조 역량 선호를 허용한다. 기존 MP-01과 source_blind 모드는 역사적 비교 예시다. 이름만으로 선호하는 MP-01 예시는 현행 운영 근거가 아니다. 개별 회사의 검증된 우월성 원장이 아직 없어 이번 개정으로 실제 제품 순위를 변경하지 않았다. 상업적 중립과 안전·개인 사용 경험 우선은 유지한다.
