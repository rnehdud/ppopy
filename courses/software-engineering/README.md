# CSE 406 — Software Engineering

Team PPOPY's Ppopy project connects product confirmation and routine review in an iPhone app with guidance on an authorized, output-only home smart mirror.

## Final deliverables · December 4, 2026

- [Final C/D report, presentation and editable LaTeX](submissions/final/2026-12-04/README.md)
- [System architecture v2](architecture/ppopy-system-architecture-v2.svg)
- [Submission index: final, November C/D and A/B](submissions/README.md)

The final report covers requirements R1–R10 and Q1–Q3, implementation modules, use cases, synthetic evaluation and limitations. Its mirror uses fixed morning (05:00–16:59) and evening (17:00–04:59) slots in Seoul time. Account consent, routine edits and questions remain in the app.

## Code and evidence

| Area | Entry point |
| --- | --- |
| Current app source and executed checks | [Final app](../../app-integration/FINAL_APP.md) · [December 4 handoff](../../docs/project-progress-2026-12-04.md) |
| Historical iOS source (November 9) | [Inactive source snapshot](../../app-snapshot/README.md) |
| Selected application integration source | [app-integration](../../app-integration/README.md) |
| Runnable team app preview | [app-preview](../../app-preview/README.md) |
| KB and Python preview | [KB](../../KB/README.md) · [skin_engine/kb_preview](../../skin_engine/kb_preview/README.md) |
| AI experiments | [AI & Applications](../ai-applications/README.md) |
| Presentation AFA comparison, 57 · 68–69 · 71 · 80 | [Four-question policy experiment and original synthetic results](../ai-applications/experiments/joint-routine-afa-20261119/README.md) |
| Public export boundaries and historical acceptance audit | [Scope](../../docs/repository-scope.md) · [Verification](../../docs/verification.md) |

The report's synthetic results and team hardware QA are distinct from real-user evaluation and production approval. Publishing the files does not activate services or change runtime settings.

## Earlier specifications

The [November course overview](../../docs/history/software-engineering-before-20261204.md) preserves the predicted-start workflow and Mermaid diagram. The [initial proposal](../../docs/history/overview-before-20261204.md#initial-proposal-concept) preserves the presence-triggered concept. Team membership and roles remain in the [root README](../../README.md#teams).

## 앱·실물 미러 사진 기록 (2026-12-04)

[QR 승인, 저장 안내 표시, 루틴 승인 및 재실행 화면 52개](../../docs/media/2026-12-03-04-app-mirror/README.md). 사용자 요청으로 공유한 실제 화면과 실물 사진이며, 가상 일정과 개발 중 오류 화면을 구분해 기록했다.
