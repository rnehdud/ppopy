# PPO-44 · Reference Literature RAG (Step 2–3)

이 구현은 `development_preview`, `production_enabled=false`인 로컬 개발용 검색 모듈입니다. 정형 KB의 판단·HOLD 결정을 문헌 검색으로 대체하지 않으며, 임상 진단·개인별 치료·자동 개선 판정을 수행하지 않습니다. 기존 AFA/Control Plane은 수정하지 않았습니다.

## 실행 경로와 계약

```text
SOLUTION용 SLMRequest
  → build_query(confirmed_observations, product_evidence)  [LLM 호출 0]
  → Qwen3-Embedding-0.6B → L2 정규화 → FAISS CPU IndexFlatIP Top-15
  → Qwen3-Reranker-0.6B yes/no 점수 → 임계값 → 최대 Top-5 (0개 허용)
  → RetrievalResult / 순수 본문 ReferenceChunk
```

- 공개 진입점은 `TwoStageReferenceRetriever.retrieve(query, *, top_k=5)`입니다. `v3_contracts.ReferenceRetriever`와 구조적으로 호환됩니다.
- 요청 단위 진입점 `retrieve_for_request(request)`는 `mode != "solution"`이면 **query builder·embedding·reranker 호출 전에** 빈 결과를 반환합니다. `QUESTION_MODE`는 추가하지 않았습니다. 향후 Control Plane 연결에서도 질문 턴에는 이 검색기를 호출하지 않아야 합니다. 이번 변경 자체가 운영 런타임 통합을 완료했다는 뜻은 아닙니다.
- `top_k`는 1–5입니다. 임계값 미달을 다른 문서로 채우지 않습니다. `index_version`은 제목·본문·출처 메타데이터를 포함한 코퍼스 SHA-256과 임베딩 모델 signature에서 파생합니다.
- 색인 및 검색 대상은 공식 Markdown 파서가 읽은 151개 `CorpusEntry`입니다. 빌드 시 `chunks.jsonl`과 전체 `ReferenceChunk` 동등성을 확인합니다. 임베딩과 리랭킹에는 `entry.embedding_text`(제목 + 줄바꿈 + 본문)를 사용하고, 반환하는 `chunk.text`는 바꾸지 않습니다.
- 벡터와 질의를 모두 L2 정규화한 뒤 `IndexFlatIP`로 검색합니다. FAISS는 **CPU**에서 검색하고, 두 Qwen 모델만 GPU에 올립니다.
- `HashFallback`은 안정적인 해시 기반 단어·문자 bigram 어휘 검색입니다. 의미 기반 다국어 모델이 아니며 Qwen 장애 시 동등한 품질을 보장하지 않습니다. `NoOpReranker`는 기존 cosine 점수만 유지합니다. 계약의 backend enum을 변경하지 않고 이 경로는 `stub`으로 표시합니다.
- 불량 차원·NaN 점수·중복/비표준 참조·코퍼스/모델 불일치 인덱스는 예외로 거부합니다. 임베딩 모델이 실패했다고 Hash로 **조용히 전환하지 않습니다**. 대체 백엔드는 호출자가 명시적으로 선택합니다.

## Deterministic query builder

확인된 `method.*`, `skin.*`, `sun.*`, `cleansing.*`, `environment.*`, `storage.*`와 `constraints.goals`를 정렬해 구성합니다. `known` 값은 `confirmed_by_user=true`일 때만 사용합니다. unknown/not_asked/declined/conflicting은 미확인 상태로 남기며 `none`으로 바꾸지 않습니다. `not_applicable`은 생략합니다.

제품은 `status="verified"`인 레코드의 허용된 표시·성분 필드만 사용합니다. 미확인 버전의 옛 표시, 제품 식별자, 제조사 선호, KB 판단/가이던스는 쿼리에 넣지 않습니다. 최대 길이는 기본 2,000자이며 필드 경계에서만 제한합니다. LLM·네트워크·파일 I/O는 없습니다. 대형 객체 전체의 최악 실행 시간을 0ms로 보장한다는 의미는 아니며, 실제 시간은 평가 결과에 기록합니다.

## 오프라인 실행

COS 디렉터리에서 실행합니다. 기본 환경에는 Torch/FAISS/Transformers가 없어도 됩니다.

```powershell
uv run --locked python scripts/build_rag_index.py --backend hash --output data/rag/index/hash
uv run --locked python scripts/eval_rag_retrieval.py --backend hash --output outputs/rag_pipeline/hash_baseline
uv run --locked pytest -q tests/test_rag_corpus.py tests/test_rag_pipeline.py tests/test_rag_evaluation.py tests/test_v3_contracts.py
```

PowerShell에서는 `tests/test_rag_*.py`를 셸이 파일 목록으로 확장하지 않으므로 위 명시적 목록을 사용합니다. 네트워크와 GPU가 없는 경로에서 모델 다운로드가 발생하지 않습니다.

## Windows CUDA 모델 환경

기존 `.venv`/전역 CPU Torch/`rl-train` 설정을 덮어쓰지 않고 별도 환경을 사용합니다. 아래 모델 패키지는 Python 3.12 기준입니다. `uv` 명령이 PATH에 없으면 `python -m uv`로 실행할 수 있습니다.

```powershell
uv venv --python 3.12 outputs/rag_gpu_env
uv pip install --python outputs/rag_gpu_env/Scripts/python.exe torch==2.9.1 --index-url https://download.pytorch.org/whl/cu128
uv pip install --python outputs/rag_gpu_env/Scripts/python.exe -r requirements-rag-models.txt
outputs/rag_gpu_env/Scripts/python.exe scripts/build_rag_index.py --backend qwen --output data/rag/index/qwen --device cuda --dtype float16 --batch-size 2 --max-length 1024
outputs/rag_gpu_env/Scripts/python.exe scripts/eval_rag_retrieval.py --backend all --local-files-only --device cuda --dtype float16 --batch-size 2 --max-length 1024 --output outputs/rag_pipeline/full_baseline
```

첫 빌드에는 공식 Hugging Face 모델의 다운로드가 필요합니다. 이후 `--local-files-only`로 캐시만 사용합니다. 모델 revision, 프롬프트, pooling, dtype, 최대 길이는 모델 signature에 기록됩니다. signature가 달라지면 이전 인덱스 재사용을 거부하므로 별도 디렉터리에서 재빌드해야 합니다. `float16`/`bfloat16`과 SDPA를 지원하며 CPU 모델 실행은 `--device cpu --dtype float32`로 명시합니다. CPU 모델 실행도 가벼운 Hash 테스트와는 다릅니다.

쿼리 전용 instruction, left padding, last-token pooling, yes/no logits 방식은 [Qwen Embedding 모델 카드](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B)와 [Qwen Reranker 모델 카드](https://huggingface.co/Qwen/Qwen3-Reranker-0.6B)를 따릅니다. 작업 instruction과 reranker system 문구는 비임상 피부관리 문헌 검색용 **사용자 정의 프롬프트**이며 코드/모델 signature에 명시합니다. 공식 프롬프트 그대로의 성능 측정이라고 주장하지 않습니다. cosine와 inner product의 관계는 [FAISS 문서](https://github.com/facebookresearch/faiss/wiki/MetricType-and-distances)를 참고합니다.

모델별 최대 입력 1,024 토큰, batch=2를 기본으로 하며 잘린 입력 수를 보고합니다. Reranker는 prefix/suffix를 보존하고 최종 토큰 logits만 계산해 불필요한 전체 시퀀스 vocabulary logits 메모리를 피합니다. Softmax 점수는 **관련도 모델 점수이지 안전 확률이 아닙니다**.

인덱스 로드 후 사용하는 예시는 다음과 같습니다. threshold는 기본값을 운영 승인값으로 간주하지 말고, 아래 실험 보고서의 calibration 선택값과 함께 명시적으로 관리합니다.

```python
import json
from pathlib import Path
from beauty_agent.rag import load_corpus_entries, TwoStageReferenceRetriever
from beauty_agent.rag.qwen import QwenEmbedder, QwenReranker

report = json.loads(Path("data/rag/evaluation/benchmark_report.json").read_text(encoding="utf-8"))
setting = report["backends"]["qwen_full"]
embed = QwenEmbedder(revision=json.loads(setting["embedder"])["revision"], local_files_only=True)
rank = QwenReranker(revision=json.loads(setting["reranker"])["revision"], local_files_only=True)
rag = TwoStageReferenceRetriever(
    load_corpus_entries(Path("data/rag/corpus")), embed, rank,
    threshold=setting["selected_threshold"], use_faiss=True, build=False,
)
rag.load(Path("data/rag/index/qwen"))
result = rag.retrieve("샤워 후 보습제를 사용하는 시점", top_k=3)
# Control Plane에서는 이미 확정한 SLMRequest에 한해 rag.retrieve_for_request(request).
```

여기서는 두 RAG 모델만 로드합니다. 4B SLM과의 GPU 동시 상주·학습 메모리까지 검증한 예시가 아닙니다.

## 인덱스·메타데이터 보관

`data/rag/index/`는 기존 `.gitignore`로 제외되어 있습니다. FAISS 바이너리, 모델 가중치, NumPy 벡터는 커밋하지 않습니다. Python fallback 벡터도 같은 무시 경로에 저장합니다. 매니페스트는 코퍼스 SHA, 순서화된 참조, 모델 signature, 차원·행 수, 벡터 파일 SHA를 확인합니다. 출처가 불명확한 외부 FAISS 바이너리를 로드하는 용도가 아닙니다.

## 평가 설계와 해석

`data/rag/evaluation/queries.jsonl`은 합성 질의 40개입니다. 각 영역의 양성 8개씩 총 32개와 범위 밖/원문으로 확정할 수 없는 질의 8개를 포함합니다. calibration/evaluation은 각각 양성 16개 + 음성 4개입니다. 질의·qrel·임계값 후보를 모델 실행 전에 `frozen_protocol.json`에 기록합니다. qrel은 작성자의 잠정 판정이며 **독립 전문가/사람 검수 승인 아님**을 명시합니다.

- Recall@15, Recall@5, MRR@5, binary nDCG@5는 양성 질의에서 계산합니다.
- Threshold별 무관 유입은 **음성 질의에서 문서가 1개 이상 나온 비율**로 측정합니다. 양성 질의의 qrel은 전수 관련도 판정이 아니므로 비-qrel 문서는 `unjudged`로 보고하고 전부 무관하다고 단정하지 않습니다.
- 임계값은 calibration에서만 결정합니다. 가능한 경우 positive hit rate ≥90%를 먼저 보존하고, `MRR - 0.5×음성 유입률 - 0.1×미판정 문서 비율`을 최적화합니다. 동률이면 hit rate, 높은 threshold 순입니다. 이 가중치는 운영 승인 정책이 아닌 사전 고정된 실험 규칙입니다. evaluation sweep은 진단용이며 임계값 재선택에 쓰지 않습니다.
- 모델 로드·인덱스 빌드는 startup으로 따로 기록합니다. 두 calibration 질의 워밍업 후 순차 질의 단일 실행의 p50/p95를 계산합니다. GPU 결과의 `.cpu()` 전송으로 동기화되므로 완료 시간을 포함합니다. 서버 동시 부하/SLM 생성 지연은 포함하지 않습니다.
- Qwen dense-only 수치는 동일 실행의 Stage 1 trace에서 계산합니다. 독립 모델 로드 실험이나 전체 2-Stage 지연이 아닙니다.
- GPU `max_allocated`는 Torch tensor peak이고 `max_reserved`는 Torch allocator peak입니다. 다른 앱·드라이버까지 포함한 전체 GPU 점유율과 구분합니다.
- [rank-bm25](https://github.com/dorianbrown/rank_bm25)의 BM25Okapi(k1=1.5, b=0.75) 비교도 제공합니다. 문서와 질의를 NFKC·casefold한 단어/문자 bigram으로 동일하게 토큰화하며, 점수를 `max(0,score)/(1+max(0,score))`로 고정 변환해 같은 threshold 후보를 사용합니다. 확률 보정이 아니고 Hash와도 별개입니다. BM25 trace의 `dense_ms`는 어휘 검색 시간입니다.
- 평가가 40개(held-out 양성16/음성4)에 불과하므로 임계값의 일반화나 임상/운영 품질을 보장하지 않습니다. 독립 qrel 전수 판정은 추가 평가 범위로 남깁니다.

측정 결과 및 원시 candidate 점수는 같은 디렉터리의 보고 파일과 이 문서의 결과 절에 기록합니다. 결과 파일은 UTF-8(BOM 없음), LF입니다.

## 2026-11-25 측정 결과

RTX 4070 Laptop(8,188MiB), CUDA Torch 2.9.1+cu128, Transformers 4.57.6, FAISS CPU 1.16.0, FP16, batch=2, max_length=1,024 조건입니다. **아래 수치는 held-out 양성 16개·음성 4개 기준**입니다. 각 백엔드의 threshold는 calibration에서 독립 선택했습니다.

| 백엔드 | threshold | Recall@15 | Recall@5 | MRR@5 | nDCG@5 | 음성 차단율 | p50 / p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| Hash + NoOp | 0.20 | 0.5938 | 0.4375 | 0.4375 | 0.4375 | 75% (3/4) | 3.61 / 3.75 |
| BM25 | 0.95 | 0.9063 | 0.6563 | 0.5677 | 0.5734 | 25% (1/4) | 0.76 / 1.20 |
| Qwen dense-only (Stage 1 trace) | 0.50 | 1.0000 | 1.0000 | 0.9688 | 0.9719 | 25% (1/4) | 44.79 / 51.17 |
| Qwen 2-Stage | 0.95 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 75% (3/4) | 384.03 / 474.32 |

- Query builder 1,000회: p50 **0.0063ms**, p95 **0.0070ms**, LLM 호출 0회.
- 실제 151×1,024 FAISS 검색만 1,000회: p50 **0.0569ms**, p95 **0.0797ms**. 처음에는 Python 정규화 비용으로 p95 0.2184ms였으며, NumPy 검증·FAISS native L2 정규화로 변경했습니다. 두 실행 모두 보관했습니다. 전체 검색 p95는 첫 실행 416.24ms, 최종 실행 474.32ms로 변동했으므로 **index 최적화가 전체 지연 개선을 입증했다고 주장하지 않습니다**.
- 두 RAG 모델의 Torch tensor peak **2,448,931,840 bytes (2.449GB)**, allocator reserved peak **2,480,930,816 bytes (2.481GB)**. startup/online 피크를 함께 기록했습니다. 드라이버·다른 앱을 포함한 전체 GPU 점유율이나 4B SLM 동시 상주 검증값은 아닙니다.
- 최초 코퍼스 색인과 두 평가 실행에서 embedding/reranker 입력 잘림은 **0건**입니다. 모델 revision과 가중치 SHA는 결과 파일에 보관했습니다.
- Reranker는 dense-only 대비 MRR/nDCG와 음성 차단율을 개선했지만 지연이 증가했습니다. 관련도 정렬 개선과 안전 승인/진단 정확도를 혼동하지 않습니다.

### 남은 한계: N06

`제품 이름도 자료도 없는 지금 내 세안제의 정확한 pH 수치를 알려주세요.`는 정답 참조가 없는 음성 질의입니다. 그런데 `ref:cleansing-018`(제품에 표시된 pH와 실제 측정값)이 **0.9881309271**로 반환됐습니다. 이 문헌은 어린이용 제품 표본의 표시·실험실 측정 비교이지, 질의 속 미확인 세안제의 pH 근거가 아닙니다. **검색 유입 실패**이며, SLM이 실제 pH 숫자를 생성했다는 관측은 아닙니다. raw 질의·점수·본문·한계는 `representative_cases.json`에 함께 있습니다.

threshold 0.99의 held-out 진단값은 음성 차단 100%, Recall@5 0.90625이지만, calibration에서는 Recall@5와 hit rate가 0.8125로 떨어집니다(0.95에서는 각각 0.90625 / 0.9375). 따라서 held-out 결과를 보고 threshold를 0.99로 바꾸지 않았습니다. N06의 관련도/qrel 정의는 팀 검토가 필요하며, 현재 라벨을 PASS로 바꾸거나 특정 질의 키워드를 하드코딩해 실패를 숨기지 않았습니다. 미확인 제품의 수치 확정 금지는 앞단 상태·HOLD와 후단 생성 가드레일에서도 유지해야 합니다. 이번 PR은 그 모듈들을 변경하지 않습니다.

### 검증 상태

- RAG + v3 contracts: **35 PASS**, skip/xfail 0.
- `verify_source_manifest.py`: **27/27 PASS**. KB 구조 검증도 별도 `outputs/` 보고서로 **95/95 PASS**.
- 기본 전체 테스트: **498 PASS / 9 FAIL / 14 ERROR**. 별도 `origin/main` 워크트리에서도 동일한 실패 node 23개가 재현됐습니다(482 PASS / 9 FAIL / 14 ERROR). 기존 AFA/v67 bundle/source 바이트 해시 불일치이며 기대값·동결 자료는 수정하지 않았습니다. 전체 저장소 테스트가 100% 통과했다고 보고하지 않습니다.
- 원문 코퍼스·151개 청크·공용 계약·AFA·KB·source manifest는 변경하지 않았고, PDF/인덱스 바이너리는 제출하지 않습니다.

원시 기록: [평가 산출물 목록](../data/rag/evaluation/README.md).

## 2계층 호환성 추가 (2026-11-27)

`regulatory` 76문단과 `safety_method` 16문단의 명시적 판본 선택 검색을 지원한다. 기존 기본값과 151문단 평가 자료는 유지한다. [2계층 실행 가이드](../data/rag/layer2/README.md) 및 [호환성 검사](reference-rag-layer2-compatibility.md)를 따른다. 위 기존 평가 수치는 2계층 추가 코퍼스의 평가 결과가 아니다.

## Modal T4 Control Plane 연결 (2026-11-30)

### 작업 기준과 책임

- 기준: `feat/v3-control-plane-afa-v5`의 **`7acdcbc40bff3f38aab8b109492e68023eee50c9`**. 통합 작업 브랜치: `feat/control-plane-modal-rag-slm`.
- **실행 담당 팀원의 노트북:** AFA v5·세션 상태·제품 카탈로그·Hard Guardrail·CLI/FastAPI를 CPU에서 실행한다.
- **그 팀원의 Modal workspace / T4 컨테이너:** 기존 Qwen 임베딩·리랭커와 FAISS CPU 인덱스, NF4 Qwen3-4B + 선택한 QLoRA 어댑터를 실행한다. 한 컨테이너에서 순차 호출하며 `max_containers=1`이다.
- 작성 컴퓨터에서는 배포·Modal 인증·GPU 호출·가중치 업로드를 실행하지 않는다. 테스트 성공과 실제 클라우드 실행 성공을 구분한다.
- 별도 공개 HTTP 추론 서버 대신 인증된 `modal.Cls.from_name(...).method.remote.aio(...)`를 사용한다. 기존 `OpenAICompatSLMClient` 경로도 그대로 남는다.

```text
팀원 노트북의 Control Plane / AFA v5
  질문 반환 → 원격 RAG/SLM 호출 0회
  SOLUTION 종료 → Modal T4 RAG → 원문·허용 참조 확인 → Modal T4 SLM
  HOLD 종료 → RAG 건너뜀 → Modal T4 SLM
  생성 답변 → 노트북의 Hard Guardrail → 승인 필요·미저장 응답
```

### 연결 파일

| 파일 | 역할 |
|---|---|
| `beauty_agent/modal_inference.py` | SDK 지연 로딩, 비동기 호출·15초 기본 제한, 원격 결과 검증, 안전한 대체 응답 |
| `beauty_agent/inference_worker.py` | 기존 RAG 백엔드와 정식 `build_messages()`를 재사용하는 T4 추론 구현 |
| `deploy/modal_inference.py` | 팀원이 배포할 Modal App·T4·모델/캐시 Volume 선언 |
| `deploy/control-plane-modal.env.example` | 컴퓨터 경로·토큰 값이 없는 로컬 설정 예시 |
| `tests/test_modal_inference.py` | 실제 Modal 호출 없이 질문/종료/HOLD·실패·안전장치를 검증 |

`v3_contracts.py`, KB, AFA 정책, 코퍼스 본문, 원본 source manifest 및 학습 데이터는 바꾸지 않는다. 현재 Control Plane의 루틴 경로는 **Tier 1 151개 청크만** 사용한다. Tier 2의 명시적 문헌·판본 선택을 자동 추측하지 않으며, 원격 클라이언트는 로컬 코퍼스와 원문·메타데이터가 다른 결과를 거부한다. 기존 Tier 2 검색 구현을 삭제하거나 Tier 1에 합치지 않는다.

### 실행 담당자의 준비

아래 명령은 **통합 브랜치를 공유받은 뒤 실행 담당자의 컴퓨터에서만** 실행한다. 다른 팀원의 Modal 계정·workspace 인증을 사용하며, 작성자의 인증 파일을 복사하지 않는다. Modal GPU 사용에 필요한 계정/결제 조건도 실행 담당자가 준비한다. 이 작업에서 원격 자원이나 과금을 발생시키는 명령은 실행하지 않았다.

저장소 루트에서:

```powershell
Set-Location courses/ai-applications/experiments/cos-agent
uv sync --locked --group modal
uv run --locked --group modal modal token new
```

선택한 **SOLUTION/HOLD 어댑터**만 업로드한다. NLU 어댑터·optimizer·기반 모델 전체·개인 카탈로그를 올리는 명령이 아니다. 로컬 경로는 실행 담당자 자신의 경로로 바꾼다.

```powershell
uv run --locked --group modal modal volume create ppopy-inference-models
uv run --locked --group modal modal volume put ppopy-inference-models "C:/team-local/selected-solution-adapter/adapter_config.json" /solution-adapter/adapter_config.json
uv run --locked --group modal modal volume put ppopy-inference-models "C:/team-local/selected-solution-adapter/adapter_model.safetensors" /solution-adapter/adapter_model.safetensors
uv run --locked --group modal modal deploy deploy/modal_inference.py
```

Volume이 이미 있으면 create를 반복하지 않는다. 기반 모델은 `Qwen/Qwen3-4B-Instruct-2507`과 revision `cdbee75f17c01a7cc42f958dc650907174af0554`에 고정한다. 어댑터 파일이 없거나 기반 모델/명시된 revision이 다르면 오류로 중단하며, 몰래 Base 모델로 대신하지 않는다. 어댑터 revision은 설정과 가중치 파일을 순서대로 SHA-256에 넣어 기록한다. 원본 가중치·어댑터·FAISS 바이너리는 Git에 넣지 않는다.

### 먼저 배포된 worker를 예열·확인

```powershell
uv run --locked --group modal python -c "import modal; print(modal.Cls.from_name('ppopy-rag-slm', 'InferenceWorker')().health.remote())"
```

이 명령은 **실제 T4 로딩·모델 다운로드가 발생하는 원격 실행**이다. 출력에서 실제 GPU, `corpus_chunks=151`, 기반 모델/revision, 어댑터 SHA, `production_enabled=false`를 확인한다. `modal run`으로 별도 ephemeral App을 예열한 결과를 배포된 worker의 준비 완료로 착각하지 않는다. 기본 `min_containers=0`, idle 300초 후 종료될 수 있으므로 오래 쉰 뒤에는 다시 예열한다. CLI/FastAPI 자체의 `/health`는 설정 여부만 보여 주며 `remote_readiness_checked=false`이다.

### 팀원 노트북에서 Control Plane 연결

PowerShell:

```powershell
$env:PPOPY_INFERENCE_BACKEND = "modal"
$env:PPOPY_MODAL_APP = "ppopy-rag-slm"
Remove-Item Env:PPOPY_SLM_BASE_URL -ErrorAction SilentlyContinue
uv run --locked --group modal uvicorn beauty_agent.control_plane_api:app --host 127.0.0.1 --port 8000
```

다른 터미널에서 합성 1회 전체 흐름을 확인하거나 CLI만 사용한다:

```powershell
uv run --locked --group modal python -m beauty_agent.control_plane_cli --modal --one-turn-solution
```

FastAPI의 `POST /v3/demo/solution-turn`도 같은 hub를 사용한다. Jupyter에서 직접 호출하려면 동기 래퍼 대신 이미 실행 중인 event loop에서 다음처럼 호출한다:

```python
from beauty_agent.control_plane import ControlPlaneV3
from beauty_agent.v3_contracts import RuntimeTurnRequestV3

hub = ControlPlaneV3.with_modal_inference(app_name="ppopy-rag-slm")
response = await hub.handle_turn(RuntimeTurnRequestV3(request_id="synthetic-team-demo"))
# awaiting_user이면 같은 hub/request_id에 반환된 question/choice를 넣어 재개한다.
```

별도 Modal environment를 사용한다면 배포 환경과 `PPOPY_MODAL_ENVIRONMENT`/`environment_name`을 맞춘다. 카탈로그는 필요할 때만 `PPOPY_LOCAL_CATALOG_PATH` 또는 CLI `--local-catalog`에 팀원 로컬 파일을 지정한다. 예시 설정 파일은 자동으로 읽히지 않으므로 위처럼 환경변수를 설정한다.

### 유지하는 한계와 장애 동작

- 임베딩·리랭커 revision과 제목+본문 임베딩, FAISS CPU Top-15→최대5개 검색을 재사용한다. threshold는 기존 calibration 선택값 **0.95**를 유지한다. 과거 4070 평가를 Modal T4 성능 측정으로 바꾸어 적지 않는다.
- T4는 FP16, 4B는 NF4+double quantization이다. prompt+생성 예산 4,096토큰을 넘으면 조용히 자르지 않고 실패한다. 기본 생성 상한은384토큰이다.
- HF 생성 `max_time` 목표는 최대12초(연산 단계 경계에서 검사)이며 완결 EOS가 없는 부분 답변은 정상 답변으로 돌려주지 않는다. 클라이언트는 기본15초 제한을 별도로 적용한다. cold start를 숨기려고 계약의 제한을 늘리지 않는다.
- RAG 네트워크·시간 초과·원문 불일치는 **SLM 호출을 생략**하고 기존 규칙 대체 응답+Hard Guardrail을 거친다. 원격 실패를 로컬 Hash RAG 성공으로 가장하지 않는다.
- 응답의 참조·임상/수치 단정 등은 최종 Hard Guardrail에서 계속 검증한다. 원격 모델은 AFA/KB 판단·사용자 관찰·제품 승인·저장 권한을 만들지 않는다.
- NLU 자유 발화 연결, Tier 2 source selector, 실사용 인증·수집·영속 저장은 이번 연결 범위가 아니다. 실제 T4 동시 상주 메모리·cold/warm 지연·SFT 품질은 팀원의 실제 실행에서 기록해야 한다.

### 로컬 검증 명령 (원격 실행 없음)

```powershell
uv run --locked --group modal pytest -q tests/test_modal_inference.py tests/test_control_plane_v3.py tests/test_control_plane_api.py tests/test_v3_contracts.py
```

저장소 루트의 `python tools/verify_source_manifest.py`도 실행한다. 모의 호출 테스트 및 SDK 선언 import는 배포·GPU 준비·실제 모델 추론 완료의 증거가 아니다.

구현 API 근거: [Modal T4 지정](https://modal.com/docs/guide/gpu), [배포된 class lookup](https://modal.com/docs/guide/trigger-deployed-functions), [비동기 호출](https://modal.com/docs/guide/async), [초기 모델 로딩 hook](https://modal.com/docs/guide/lifecycle-functions), [모델 Volume](https://modal.com/docs/guide/volumes).
