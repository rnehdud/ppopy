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

## How ppopy works

A product label can tell us what is in a cleanser. It cannot tell us how the user cleanses or what they apply afterward. ppopy combines those two kinds of information when reviewing the routine. Once the user approves a routine, a separate workflow uses the day's weather and schedule to decide what to highlight.

### 1. Review the routine with a product catalog and rule cards

The catalog supplies product facts such as ingredient lists, directions, and confirmed product versions. The Knowledge Base expresses domain guidance as **60 rule cards**. Each card specifies what to check, when it applies, when to defer, and which sources support it. This lets the engine distinguish confirmed use from information that still needs checking.

### 2. Ask only the questions that can change the outcome

Domain-Specific **Active Feature Acquisition (AFA)** ranks the missing facts that could affect the review. For example, once moisturizer use is confirmed, the next question can focus on when it is applied. The Python control plane keeps the review state under one request ID, so an answer submitted to `POST /v3/turns` continues the same review.

### 3. Generate an explanation with references

**Reference RAG** separates routine references (Tier 1) from explicitly scoped source questions (Tier 2). The semantic retrieval path uses Qwen embeddings, a FAISS index, and a Qwen reranker. The control plane passes confirmed observations, product evidence, and the retrieved passages to the **Solution SLM**. The model writes the explanation, and the output guardrail checks it against the allowed evidence and response constraints. The project’s Qwen3.5-9B QLoRA model is served through vLLM on Modal.

### 4. Turn the approved routine into a daily briefing

A separate workflow combines the approved routine snapshot with Open-Meteo forecasts and optional Google Calendar activity signals. It can highlight an outdoor period without passing raw calendar event details to the generation model. The routine stays read-only. The SwiftUI app handles edits and approval, and a paired Raspberry Pi mirror displays the guidance in Chromium kiosk mode.

## System architecture

[![ppopy system architecture](courses/software-engineering/architecture/ppopy-system-notion.svg)](courses/software-engineering/architecture/ppopy-system-notion.svg)

| Component | Responsibility | Code and documentation |
| --- | --- | --- |
| **iPhone app and backend** | SwiftUI for product selection, review, and approval. API Gateway, Lambda, and Aurora PostgreSQL for the app backend and stored records. | [App and backend source](app-integration/FINAL_APP.md) |
| **Agent runtime** | Python control plane for session state, KB evaluation, follow-up inputs, and model requests. FastAPI exposes the development API. | [Control plane](courses/ai-applications/experiments/cos-agent/beauty_agent/control_plane.py) · [HTTP API](courses/ai-applications/experiments/cos-agent/beauty_agent/control_plane_api.py) |
| **Catalog and Knowledge Base** | Product and formulation records, versioned rule cards, and deterministic evaluation. | [Catalog snapshot](app-integration/snapshots/2026-12-04-catalog-data/README.md) · [KB bundle](KB/README.md) |
| **Retrieval and inference** | Reference RAG, QLoRA model serving, and output validation. | [RAG pipeline](courses/ai-applications/experiments/cos-agent/docs/reference-rag-pipeline.md) · [Serving configuration](courses/ai-applications/experiments/cos-agent/deploy/control-plane-modal.env.example) · [Guardrail](courses/ai-applications/experiments/cos-agent/beauty_agent/guardrail/hard_guardrail.py) |
| **Daily briefing and mirror** | Weather and schedule signals, briefing generation, and a read-only display. The development mirror client polls `GET /proactive/mirror/latest`. | [Proactive runtime](courses/ai-applications/experiments/cos-agent/beauty_agent/proactive/) · [Mirror API](courses/ai-applications/experiments/cos-agent/beauty_agent/proactive/MIRROR_API.md) |

## Demo

The demo follows a routine review in the iPhone app and shows how a paired mirror presents the result alongside weather and schedule context.

<a href="https://www.youtube.com/watch?v=y6UI_RunTS0">
  <img src="docs/media/2026-12-03-04-app-mirror/user-photos/IMG_7021.jpg" alt="Watch the ppopy demo: the physical mirror displays a routine, weather, and a synthetic schedule" width="300">
</a>

[App and smart mirror gallery](docs/media/2026-12-03-04-app-mirror/README.md)

## Repository and course materials

| Resource | What you’ll find |
| --- | --- |
| [Software Engineering](courses/software-engineering/README.md) | System requirements, implementation notes, and course deliverables. |
| [AI & Applications](courses/ai-applications/README.md) | AI course scope and research materials. |
| [Local preview](app-preview/README.md) · [Source index](app-integration/APP_SOURCE_INDEX.md) | The development preview and an index of the selected application source. |
| [Submission archive](courses/software-engineering/submissions/README.md) · [Earlier project overview](docs/history/overview-before-20261204.md) | Project proposals, course submissions, and earlier design decisions. |

The public repository includes course experiments, a local preview, and selected application source. ppopy provides cosmetic routine guidance. The course results describe synthetic cases and team QA.

## Teams

Department of Information Systems, Hanyang University

| Team member | Project contribution | Course | Email |
| --- | --- | --- | --- |
| Doyeong Koo | Skincare Domain Modeling & Backend Integration | CSE 406 · ITE 351 | koody1125@hanyang.ac.kr |
| Takgeon Kang | AI System Architecture & Agent Runtime | CSE 406 · ITE 351 | mms123601@gmail.com |
| Geonil Won | SLM Fine-Tuning & Smart Mirror Integration | CSE 406 · ITE 351 | lingsinsillicon12097@gmail.com |
| Junhyeong Kim | Data Collection | ITE 351 | humbahumba605@gmail.com |
