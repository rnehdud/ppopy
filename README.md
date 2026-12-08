<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/branding/ppopy-wordmark-white.svg">
  <img src="assets/branding/ppopy-wordmark-blue.svg" alt="ppopy" width="220">
</picture>

# Skincare routine support, at home

**A focused routine check in the app. A daily briefing on the mirror.**

ppopy helps people review the skincare products they already use. The iPhone app checks the products and their order, asks follow-up questions when an answer could change the guidance, and lets the user approve any changes.

Each day, ppopy automatically takes the weather forecast and activity cues from a connected calendar into account. The paired smart mirror shows how to adapt the day's skincare to those conditions while keeping the approved routine's goals and sequence intact.

> Hanyang University · CSE 406 Software Engineering & ITE 351 AI & Applications · 2026

## Project links

| Resource | What you’ll find |
| --- | --- |
| [Demo video](https://www.youtube.com/watch?v=y6UI_RunTS0) | A walkthrough of the iPhone routine check and smart mirror. |
| [Project blog](https://app.notion.com/p/42885edcd93f80ccb517fb409da216f5) | The ppopy project overview, architecture, and app screens. |
| [Dev Log](https://app.notion.com/p/42a85edcd93f81cb9843cf0ed6abc647) | Design decisions and experiments behind the KB, AFA, RAG, and model. |
| [Final report (PDF)](courses/software-engineering/submissions/final/2026-12-04/Ppopy_Final_Submission_CD.pdf) · [LaTeX source](courses/software-engineering/submissions/final/2026-12-04/README.md) | The CSE 406 report, including requirements, use cases, and results. |
| [English demo slides](https://app.notion.com/p/42c85edcd93f81e6906fe47b153e222c) · [Presentation archive (PPTX)](courses/software-engineering/submissions/final/2026-12-04/Ppopy_Final_Presentation.pptx) | The demo deck and the archived course presentation. |
| [Hugging Face](https://huggingface.co/ling123/ppopy-qwen35-9b-qlora-runs) | Model artifacts from the Qwen3.5-9B QLoRA runs. |
| [Issue tracker overview](https://app.notion.com/p/42a85edcd93f811896aeed04485d69ab) | Project issues and progress organized by status. |

## Product flow and core capabilities

From product confirmation to a daily briefing, ppopy keeps the review in the app and puts the result where the user follows the routine.

[![ppopy workflow from product selection and routine review to smart mirror guidance](courses/software-engineering/submissions/final/2026-12-04/fig/flow_en.png)](courses/software-engineering/submissions/final/2026-12-04/fig/flow_en.png)

[App and smart mirror gallery](docs/media/2026-12-03-04-app-mirror/README.md)

| Capability | Implementation |
| --- | --- |
| **Routine review · 60-card Knowledge Base** | Match the products and confirmed usage to rules for cleansing, moisturizing, sun protection, and related cosmetic-use decisions. Each card defines what to check, when it applies, and when to defer. |
| **Focused follow-ups · AFA v5** | Choose which missing fact is worth asking about. An answer submitted to `POST /v3/turns` continues the same review under its request ID. |
| **Source retrieval · Two-tier Reference RAG** | Fetch routine guidance or explicitly scoped regulatory and safety references using Qwen embeddings, a FAISS index, and a Qwen reranker. |
| **Guidance generation · Qwen3.5-9B QLoRA and Guardrail** | Generate an explanation from confirmed observations, product evidence, and retrieved passages. Check the output before returning it. |
| **Proactive Daily and Mirror** | Combine a read-only approved routine with the day's weather and calendar activity signals. Show the briefing on the paired mirror, while the app handles edits and approvals. |

## System architecture and engineering invariants

[![ppopy system architecture](courses/software-engineering/architecture/ppopy-system-notion.svg)](courses/software-engineering/architecture/ppopy-system-notion.svg)

- **Deterministic-first control plane.** The “0 ms” choice fast path bypasses NLU for structured replies. AFA v5 evaluates whether to ask another question or end information gathering locally. The control plane uses that result and its safety checks to decide whether to call RAG and the SLM.
- **Hard SLM–KB decoupling.** [`SLMRequest`](courses/ai-applications/experiments/cos-agent/beauty_agent/v3_contracts.py) rejects undeclared fields with `extra="forbid"`, including `kb_judgments`. The `allowed_evidence_refs` allowlist limits citations. [`HardSafetyGuardrail`](courses/ai-applications/experiments/cos-agent/beauty_agent/guardrail/hard_guardrail.py) checks output before delivery, with a deterministic fallback for failed or rejected generation.
- **Two-tier RAG and dual model serving.** Tier 1 has **151 routine reference chunks**. Tier 2 has **92 regulatory and safety-method chunks** and requires an explicit source scope. The [Modal/vLLM serving setup](courses/ai-applications/experiments/cos-agent/deploy/control-plane-modal.env.example) supports scale-to-zero and routes Solution/Hold to QLoRA and Daily Briefing to the base model.
- **Explicit approval and persistence boundary.** The [internal worker](app-integration/IOS_LAMBDA_RUNTIME.md) has no direct DB access. Outputs can carry `requires_approval=true` and `saved=false`. After explicit approval, the host Lambda uses the RDS Data API to check the routine revision with compare-and-swap (CAS), apply the update, and log the audit entry in one transaction. Unknown and declined answers retain their original states.

## Tech stack

| Area | Stack |
| --- | --- |
| **Client** | SwiftUI for iPhone. Raspberry Pi 4, DietPi, and Chromium kiosk for the smart mirror. |
| **Cloud and database** | AWS API Gateway, Lambda, and Aurora PostgreSQL via the RDS Data API. |
| **AI core and RAG** | Python, FastAPI, Pydantic, a deterministic KB, AFA v5, Qwen3-Embedding-0.6B, FAISS, and Qwen3-Reranker-0.6B. |
| **Model serving** | Qwen3.5-9B base and QLoRA variants served with vLLM on Modal. |
| **External APIs** | Open-Meteo for forecasts, Google Calendar for optional activity signals, and OpenAI for photo-based product lookup candidates. |

## Repository map

| Entry point | What it contains |
| --- | --- |
| [`beauty_agent/`](courses/ai-applications/experiments/cos-agent/beauty_agent/) | Control plane, AFA, retrieval, SLM request contracts, guardrail, and proactive runtime. |
| [`KB/`](KB/README.md) | Versioned knowledge base, rule cards, and source references. |
| [`skin_engine/`](skin_engine/kb_preview/README.md) | Deterministic rule evaluation and standalone KB preview. |
| [`app-integration/`](app-integration/FINAL_APP.md) | Selected iOS, backend, and mirror sources, with catalog and integration documentation. |
| [`app-preview/`](app-preview/README.md) | Local development UI and bundled catalog for synthetic workflows. |
| [`courses/`](courses/software-engineering/README.md) · [`docs/`](docs/repository-layout.md) | [AI & Applications](courses/ai-applications/README.md), Software Engineering deliverables, and project documentation. |

## Scope

The public runtime uses `development_preview` with `production_enabled=false`. Course evaluation uses synthetic cases and team QA.
ppopy provides non-clinical cosmetic routine guidance and does not diagnose skin conditions.

## Teams

Department of Information Systems, Hanyang University

| Team member | Project contribution | Course | Email |
| --- | --- | --- | --- |
| Doyeong Koo | Skincare Domain Modeling & Backend Integration | CSE 406 · ITE 351 | koody1125@hanyang.ac.kr |
| Takgeon Kang | AI System Architecture & Agent Runtime | CSE 406 · ITE 351 | mms123601@gmail.com |
| Geonil Won | SLM Fine-Tuning & Smart Mirror Integration | CSE 406 · ITE 351 | lingsinsillicon12097@gmail.com |
| Junhyeong Kim | Data Collection | ITE 351 | humbahumba605@gmail.com |

## Proposal and progress history

- [Archived overview](docs/history/overview-before-20261204.md) records the initial proposal and development updates.
- [Course submission archive](courses/software-engineering/submissions/README.md) collects the interim and final deliverables.
