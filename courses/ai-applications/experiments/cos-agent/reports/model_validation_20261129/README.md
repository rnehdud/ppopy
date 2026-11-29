# NLU 학습 및 Solution SLM 검증 기록 — 2026-11-29

이 폴더는 **이미 수행한 실험 결과를 공유하기 위한 보관본**이에요. 이번 commit은 새 학습·평가 실행, 데이터셋 변경, 사람 승인 또는 운영 배포가 아니에요. 모델 가중치와 optimizer/RNG 상태는 포함하지 않아요. `development_preview`, `production_enabled=false`를 유지해요.

## 확인 순서

1. [NLU 980건 Epoch 1~5 요약](nlu_980/README.md): 지표·학습 조건·중단/재개 방식.
2. [900건 vs 1,800건 동일 입력 60개 검토](solution_900_vs_1800/extended_review_60.html)와 [1,800건 Epoch 1~3 원문·판정](solution_900_vs_1800/epochs_1_3/report.html).
3. [PR #39·#40 전후 Solution 검증](solution_pr39_pr40/REPORT.ko.md), [사례별 판정](solution_pr39_pr40/REVIEW.ko.md), [26개 전후 raw와 검색 근거](solution_pr39_pr40/RAW_COMPARISON.ko.md).
4. [원본 복사 영수증](source_files.json)과 [파일 무결성 검증](verify_artifacts.py).

## 서로 다른 실험을 혼동하지 않기

| 구분 | 대상 | 범위와 제한 |
|---|---|---|
| NLU | 980건 학습, train 882 / val 98 | 자동 추출 지표. 98건 의미 전수 승인 아님 |
| Solution 데이터 규모·epoch 비교 | 900건 E2 vs 1,800건 E1~3 | 동일 입력 60개 목적 표집, 단일 Codex 판정 |
| Solution RAG 변경 비교 | PR #39·#40 전후, 900건 E2 어댑터 고정 | 합성 26개 쌍, 실제 생성 42개 + 비호출 10개 |

Solution 60개 판정: 900건 E2 `29 PASS / 14 WARN / 17 FAIL`; 1,800건 E1 `24/24/12`, E2 `19/24/17`, E3 `18/29/13`. 전체 정확도나 더 큰 데이터셋의 인과적 우열을 뜻하지 않아요. `REPORT.ko.md`의 초기 10건 검토는 당시 기록이며, 후속 60건/epoch별 보고서와 구분해요.

RAG 비교는 적용 전 `1fe228e6f8addadd369e820d938dbfefa99c2838`, 적용 후 `2ee3e631d6e6a3daaa94ae6289a8cbbc1eb524e4`를 사용했어요. 새 문서 설명 기능은 입력 계약도 바뀌므로 순수 코퍼스 ablation이 아니에요. 독립 Cross-Model Critic·사람 승인을 대신하지 않아요.

## 보관 범위·재현 주의

- 원본 출력/판정/설정/코드는 `source_files.json`의 SHA-256 그대로 복사했어요. 원본 문서의 로컬 경로·당시 진행 상태·실행 문구는 역사적 기록이에요. 이 보관 폴더는 원래의 `outputs/` 전체 복제가 아니에요.
- NLU notebook은 실제 학습 스크립트를 셀에 표시한 보관본이에요. 입력 ZIP, 승인 데이터와 계약/화이트리스트, Kaggle GPU, 원본 재개 checkpoint는 별도 필요해요. `code/bundle_manifest.json`은 당시 전체 입력 패키지 영수증이며 이 공유 폴더의 manifest가 아니에요.
- 원본 코드의 절대 경로/WSL 경로와 미포함 의존 파일은 재현 환경에 맞게 설정해야 해요. 복사 코드를 수정 없이 이 폴더에서 실행할 수 있다고 보장하지 않아요. `verify_artifacts.py`는 GPU·모델 없이 보관본 검증만 수행해요.
- 가중치(`safetensors/bin/pt`), optimizer·RNG resume 상태, 임베딩 캐시/FAISS 바이너리, 원문 PDF, 인증 정보는 제외했어요. `checkpoint_metadata/*/state.json`은 checkpoint 모델 자체가 아니에요.
- RAG 원문/선택 발췌의 출처·재사용 조건은 `solution_pr39_pr40/SOURCES.snapshot.md`와 해당 고정 Git 커밋의 출처 등록부를 참조해요. 새 외부 원문을 수집하지 않았어요.
- 기존 raw 평가의 source-manifest Windows CRLF 불일치와 Git 원본 바이트 통과를 구분해 기록했어요. 보호된 원본 파일을 바꾸지 않았어요.

검증: 저장소 루트에서 `python courses/ai-applications/experiments/cos-agent/reports/model_validation_20261129/verify_artifacts.py`.
