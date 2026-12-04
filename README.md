# Ppopy: Skincare Routine Support

Ppopy reviews a user's existing skincare routine using confirmed products, user-reported context and knowledge-base rules for cleansing, moisturizing and sun protection. Questions, edits and consent stay in the app; an authorized home smart mirror displays the saved guidance.

This repository is the shared workspace for **CSE 406: Software Engineering** and **ITE 351: AI & Applications**. Evaluation in the final report uses synthetic data and team QA; it does not establish clinical effectiveness or user benefit.

## Final submission · December 4, 2026

- [Final report, presentation and editable LaTeX](courses/software-engineering/submissions/final/2026-12-04/README.md)
- [System architecture v2 (SVG)](courses/software-engineering/architecture/ppopy-system-architecture-v2.svg)
- [All submissions and proposal history](courses/software-engineering/submissions/README.md)

## Find your work

| Purpose | Start here |
| --- | --- |
| Software Engineering specifications and deliverables | [courses/software-engineering](courses/software-engineering/README.md) |
| AI research, AFA, RAG and SLM experiments | [courses/ai-applications](courses/ai-applications/README.md) |
| Team app preview and bundled factual catalog | [app-preview](app-preview/README.md) |
| App implementation files and publication provenance | [Source index](app-integration/APP_SOURCE_INDEX.md) |
| Current app source and executed checks | [Final app](app-integration/FINAL_APP.md) · [December 4 handoff](docs/project-progress-2026-12-04.md) |
| Historical iOS source (November 9) | [Inactive source snapshot](app-snapshot/README.md) |
| Selected application integration source | [app-integration](app-integration/README.md) |
| Knowledge base and rule-engine preview | [KB](KB/README.md) · [skin_engine/kb_preview](skin_engine/kb_preview/README.md) |
| Repository layout, scope and verification | [Layout](docs/repository-layout.md) · [Scope](docs/repository-scope.md) · [Verification](docs/verification.md) |

Runtime modules keep their existing paths so imports, tests and byte-hashed snapshots remain reproducible. Final deliverables live under the course folder; generated output stays in ignored `outputs/`.

## Quick start

Python 3.10+; run from the repository root:

```bash
python3 -m skin_engine.kb_preview tests/fixtures/kb_preview/hot_water.json
mkdir -p outputs
python3 KB/Poppy_KB_v0.6/validate_poppy_kb_v0_6.py --report outputs/kb-structure.json
python3 tools/verify_source_manifest.py
```

The original 57-case acceptance audit retains five documented mismatches. See [verification](docs/verification.md) before interpreting test results. The public preview remains inactive for production; private inputs, credentials and operational data are excluded.

## Teams

### ITE 351: AI & Applications

| Name | Organization | Email |
| --- | --- | --- |
| Doyeong Koo | Department of Information Systems | koody1125@hanyang.ac.kr |
| Takgeon Kang | Department of Information Systems | mms123601@gmail.com |
| Geonil Won | Department of Information Systems | lingsinsillicon12097@gmail.com |
| Junhyeong Kim | Department of Information Systems | humbahumba605@gmail.com |

### CSE 406: Software Engineering — Team CosMate

| Roles | Name | Task description |
| --- | --- | --- |
| User | Takgeon Kang, Geonil Won | Review routine workflows, app questions and mirror usability. |
| Customer | Doyeong Koo | Define requirements, feature priorities, budget and acceptance criteria. |
| Software developer | All members | Koo: app/backend, KB and integration; Kang: agent questions and guidance; Won: mirror hardware and display. All: data collection and testing. |
| Development manager | All members (joint) | Share schedule and progress updates, agree on changes and review system integration. |

## Proposal and progress history

The [previous project overview](docs/history/overview-before-20261204.md) preserves the initial proposals, team information, November implementation updates and earlier limitations. Dated submissions describe their own specification and evidence; the December final report uses fixed morning/evening mirror slots. Earlier presence-triggered and predicted-start proposals remain historical designs.

Ppopy does not diagnose skin conditions or automatically judge skin improvement. Unknown evidence stays unknown. Read [AGENTS.md](AGENTS.md) before making changes.
