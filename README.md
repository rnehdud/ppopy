<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/branding/ppopy-wordmark-white.svg">
  <img src="assets/branding/ppopy-wordmark-blue.svg" alt="ppopy" width="220">
</picture>

# Skincare routine support, at home

**ppopy** reviews an existing skincare routine and gives timely reminders based on the day's weather and schedule. In the iPhone app, users confirm their products, answer focused follow-up questions, and approve routine changes. An authorized smart mirror displays guidance at a glance.

[Demo video](https://www.youtube.com/watch?v=y6UI_RunTS0) · [Final report](courses/software-engineering/submissions/final/2026-12-04/Ppopy_Final_Submission_CD.pdf) · [Presentation](courses/software-engineering/submissions/final/2026-12-04/Ppopy_Final_Presentation.pptx) · [Model artifacts](https://huggingface.co/ling123/ppopy-qwen35-9b-qlora-runs)

This public course repository supports **CSE 406: Software Engineering** and **ITE 351: AI & Applications**. It includes a runnable local preview, AI experiments, and selected source from the app, backend, and mirror.

## Features

| Feature | How it works |
| --- | --- |
| **Routine review** | A curated product catalog and a 60-card Knowledge Base (KB) define what facts matter for cleansing, moisturizing, sun protection, and other cosmetic-use decisions. Rules distinguish keeping a routine, adjusting it, and holding guidance when essential facts are missing. |
| **Adaptive follow-up questions** | Active Feature Acquisition (AFA) selects questions that can change the decision. The runtime resumes the same review when the user answers. |
| **Evidence-based explanations** | Reference RAG retrieves relevant passages. The Solution SLM explains the result using confirmed context and the retrieved evidence. A guardrail validates generated output, with a rule-based fallback when generation fails. |
| **Proactive daily briefing** | The daily workflow combines an approved routine with weather and optional calendar signals. The routine stays read-only during this workflow. |
| **App and smart mirror** | The app handles questions, edits, and approval. The Raspberry Pi kiosk displays the authorized guidance. |

## Architecture

[![ppopy system architecture](courses/software-engineering/architecture/ppopy-system-architecture-v2.svg)](courses/software-engineering/architecture/ppopy-system-architecture-v2.svg)

The **review path** resolves catalog and user context, evaluates KB rules, and requests missing facts through AFA. The control plane then constructs an evidence-scoped request for the Solution SLM. Tier 1 provides routine reference passages. Tier 2 handles explicitly scoped source questions with document and version constraints. The semantic retrieval experiment uses Qwen embeddings and reranking with a FAISS index. The default local preview uses a hash-based retrieval baseline for integration checks.

The **daily path** reads an approved routine, derives weather and schedule signals, and creates a briefing for the app and mirror. The application source uses a SwiftUI client and documents API Gateway, Lambda and Aurora PostgreSQL for backend execution and persistence. The research and preview runtime uses Python and FastAPI, with an optional Modal/vLLM inference path for the Qwen3.5-9B QLoRA work.

| Area | Code and documentation |
| --- | --- |
| Agent control plane, session flow and module contracts | [AI runtime package](courses/ai-applications/experiments/cos-agent/beauty_agent/) |
| Knowledge Base and rule engine | [KB bundle](KB/README.md) · [Python rule-engine preview](skin_engine/kb_preview/README.md) |
| Reference RAG | [Pipeline and setup](courses/ai-applications/experiments/cos-agent/docs/reference-rag-pipeline.md) · [Retrieval evaluation](courses/ai-applications/experiments/cos-agent/data/rag/evaluation/README.md) |
| Model serving and guardrail | [Serving configuration](courses/ai-applications/experiments/cos-agent/deploy/control-plane-modal.env.example) · [Output guardrail](courses/ai-applications/experiments/cos-agent/beauty_agent/guardrail/hard_guardrail.py) |
| Daily briefing and mirror | [Proactive runtime](courses/ai-applications/experiments/cos-agent/beauty_agent/proactive/) · [Mirror API](courses/ai-applications/experiments/cos-agent/beauty_agent/proactive/MIRROR_API.md) |
| App, backend, and catalog exports | [Current app source guide](app-integration/FINAL_APP.md) · [File and provenance index](app-integration/APP_SOURCE_INDEX.md) |

## Quick start

### Run the local web preview

Install **Python 3.10+** and [uv](https://docs.astral.sh/uv/getting-started/installation/). From the repository root:

```sh
uv run --project courses/ai-applications/experiments/cos-agent --locked python tools/control_plane_preview.py
```

Open [http://127.0.0.1:4188](http://127.0.0.1:4188) to try the catalog, routine review, daily briefing, and mirror view. The default setup uses the bundled catalog and local fallback logic. See the [preview guide](app-preview/README.md) for synthetic inputs, local approval behavior, and optional model configuration.

### Run the standalone KB example

```sh
python -m skin_engine.kb_preview tests/fixtures/kb_preview/hot_water.json
```

This fixture exercises the rule engine with synthetic observations. To inspect the separate iOS and backend source layers, follow the [app source guide](app-integration/FINAL_APP.md).

## Verification

```sh
uv run --project courses/ai-applications/experiments/cos-agent --locked python -m pytest -q tests/control_plane_preview tests/proactive
python tools/verify_source_manifest.py
```

For the complete check list, including how to run the KB validator with its output under `outputs/`, see [verification](docs/verification.md). The frozen 57-scenario KB audit retains five documented acceptance mismatches. [Final app checks](app-integration/FINAL_APP.md) and [course evaluation](courses/software-engineering/submissions/final/2026-12-04/README.md) cover separate paths and report their own limits.

## Repository guide

| Path | Contents |
| --- | --- |
| [`courses/software-engineering/`](courses/software-engineering/README.md) | Requirements, system design, submissions, and demo records |
| [`courses/ai-applications/`](courses/ai-applications/README.md) | AI course scope, runtime experiments, and evaluation assets |
| [`app-preview/`](app-preview/README.md) | Runnable local UI, bundled catalog, and synthetic workflows |
| [`app-integration/`](app-integration/README.md) | Selected, dated app and backend source layers |
| [`KB/`](KB/README.md) and [`skin_engine/`](skin_engine/kb_preview/README.md) | Versioned rules and the standalone engine |
| [`docs/`](docs/repository-layout.md) | Repository layout, scope, and verification records |

## Scope and contributions

The public preview is a development environment. Selected source exports support inspection and offline checks, while production credentials, personal records, and deployment bindings remain private. Course results are based on synthetic cases and team QA. ppopy does not diagnose skin conditions or automatically assess skin improvement.

Read [AGENTS.md](AGENTS.md) and the [repository scope](docs/repository-scope.md) before contributing. Use a task branch and pull request. Keep generated reports in ignored `outputs/` and follow the [source reuse rules](docs/repository-scope.md#public-reference-materials).

## Teams

### ITE 351: AI & Applications

| Name | Organization | Email |
| --- | --- | --- |
| Doyeong Koo | Department of Information Systems | koody1125@hanyang.ac.kr |
| Takgeon Kang | Department of Information Systems | mms123601@gmail.com |
| Geonil Won | Department of Information Systems | lingsinsillicon12097@gmail.com |
| Junhyeong Kim | Department of Information Systems | humbahumba605@gmail.com |

### CSE 406: Software Engineering — Team PPOPY

| Roles | Name | Task description |
| --- | --- | --- |
| User | Takgeon Kang, Geonil Won | Review routine workflows, app questions and mirror usability. |
| Customer | Doyeong Koo | Define requirements, feature priorities, budget and acceptance criteria. |
| Software developer | All members | Koo: app/backend, KB and integration; Kang: agent questions and guidance; Won: mirror hardware and display. All: data collection and testing. |
| Development manager | All members (joint) | Share schedule and progress updates, agree on changes and review system integration. |

## Proposal and progress history

The [archived overview](docs/history/overview-before-20261204.md) preserves the initial proposals and November updates. The [submission index](courses/software-engineering/submissions/README.md) includes earlier course deliverables and the [December 4 submission](courses/software-engineering/submissions/final/2026-12-04/README.md). The final report uses fixed morning and evening mirror slots. Presence-triggered and predicted-start workflows describe earlier proposals.
