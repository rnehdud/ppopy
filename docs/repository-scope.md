# Repository scope and reuse

Snapshot date: 2026-11-05.

Use **SkinAnalysis as the existing application and operational source**, and **ppopy as the course collaboration repository**. Reuse selected implementation and knowledge assets here, then develop course-specific specifications, evaluation tools, and experiments here. Keep the boundary visible to avoid maintaining two divergent production applications.

| Location | Responsibility |
| --- | --- |
| Existing private SkinAnalysis repository | Application implementation, catalogs, runtime policies, deployment, operational evidence and approval history |
| This public ppopy repository | Shared project overview, course specifications, imported inactive KB, local preview, synthetic cases, evaluation plans and reproducible course results |
| Existing private research repositories | Earlier experiments and restricted team records; no bulk publication or implied migration |

The export takes selected current working files, including uncommitted files. It does not copy Git history or claim the imported files all existed at the recorded source commit. Each exact copied file has its own SHA-256 in [source-manifest.json](source-manifest.json). The package initializer and public instructions are new so the preview can run independently.

## What was reused

- The complete v0.6 KB text/JSON bundle and its static validator.
- The standard-library v0.6 preview engine, rule branches, question handling, product-context adapter, coverage tools, and isolated comparison examples.
- Existing strict tests, boundary tests, the frozen original 57-case audit, and a synthetic CLI input.

A separate [sanitized app source snapshot](../app-snapshot/README.md) was added on 2026-11-09 for local UI and iOS project review. It does not replace the operational application. The operational backend, infrastructure, catalog XLSX, Google Sheets snapshots, credentials, user records, feedback, raw posts, product images, third-party PDFs, and earlier private model experiments are not copied. The course overview and smart mirror/AI evaluation documents are newly written summaries, not claims of newly implemented features.

## Public reference materials

The original export kept raw source collections in SkinAnalysis. This public repository can carry team-authored analysis and summaries of facts with citations. For third-party wording, check the terms for the specific work and the material being reused. Record the author or issuing body, original link, applicable licence or permission, and any required notices. Preserve change notices and check separately credited images, tables and quotations. A publicly readable page alone does not establish redistribution rights.

The Reference RAG stores full source PDFs and full-page captures in the designated team Drive. Its Git deliverable is Markdown with selected, traceable passages and contextual limits. The [corpus source register](../courses/ai-applications/experiments/cos-agent/data/rag/SOURCES.md) records reuse terms. Original team documents may be committed in the project’s required format when their embedded content is cleared for public distribution.

## Continuing work

1. Put CSE 406 requirements and implementation decisions under `courses/software-engineering/`; put ITE 351 research protocols and experiments under `courses/ai-applications/`.
2. Use a branch such as `codex/describe-change` or a team feature branch and a pull request for changes. Keep source evidence, synthetic examples, and reviewed reference judgments distinct.
3. Change the imported snapshot only with an explicit version and change record. Keep the import hashes as historical provenance; do not regenerate them to hide drift.
4. Bring useful course work back to the application through a reviewed integration. Course test success does not activate production or approve new data use.

Existing team names, emails, roles, and proposal text in the root README were retained. This export does not grant access, invite collaborators, change repository visibility, or assign new team responsibilities.

## Local catalog preview port (2026-11-30)

The separate app preview can read two explicitly configured local SkinAnalysis catalog projections without copying them into this repository or modifying their source. This is an authorized local test integration, not an expansion of public dataset redistribution or production collection. Shared tests use fabricated catalog rows; actual product QA keeps traces in ignored `outputs/`. See [preview setup and conditions](../app-preview/README.md).

## User-authorized catalog sharing (2026-11-30)

The user subsequently requested sharing the local preview with its catalog on a new ppopy branch. This supersedes the local-only/no-copy scope above for the two selected factual catalog projections in `app-preview/catalog/` only. Their original hashes, public product source links and limits are documented there. Private spreadsheets, user records, credentials, raw page collections and operational histories remain excluded. The preview defaults to the bundled snapshot; generated routine inputs are explicitly synthetic and stay in ignored `outputs/`. No production gate, Recommendation Plan or team API contract is added.

## App field integration ownership correction (2026-11-30)

The user explicitly requested the v2 AFA/SLM field proposal, actual implementation, deployment follow-up and verification to be published in **ppopy**, correcting the earlier SkinAnalysis remote publication. [app-integration](../app-integration/README.md) is the shared source for this change: an exact, hash-listed backend/frontend overlay, synthetic regression sources and offline package checks. This supersedes the previous no-application-source scope for these selected files. Existing team preview and Plan-free contracts remain unchanged. Cloud credentials, native authentication bindings, personal records and complete operational archives remain outside the public repository.

## Selected current work handoff (2026-12-04)

The user requested publishing the completed work appropriately to ppopy. The [dated application source snapshot](../app-integration/snapshots/2026-12-04/README.md) shares selected current implementation, configuration and synthetic tests. Each file records both its private working-source hash and exported hash; inert example identifiers and native diff extraction are explicit transformations. This is source review material, not a complete application, a deployment archive or a new release. The canonical product dataset and private spreadsheet inputs are excluded; the existing authorized `app-preview/catalog/` snapshot remains unchanged.

The separate, runnable course tree receives the reviewed internal iOS/Lambda worker, JSON session restoration, preservation of confirmed period-specific routine order and configurable idle shutdown. The [runtime manifest](../app-integration/ios-runtime-source-manifest.json) identifies those selected working files. No cloud deployment, model execution, member-data export or production activation is performed by this handoff. Historical imported files and their original acceptance audit remain unchanged.

## Final app source handoff (2026-12-04)

The user requested uploading the final app to ppopy. The [current source entry point](../app-integration/FINAL_APP.md) composes the previously reviewed public layers and explicitly selected KB 0.6.2 files into a new local inspection directory. The frozen public KB is reused without changing its bytes. This extends the source-review handoff to the current app decision path and its synthetic regressions; it does not publish private host inputs, signing/authentication bindings, deployment archives, personal data or the canonical private catalog. The historical strict audit and import manifests remain unchanged.

## User-selected final submission (2026-12-04)

The user requested publishing the selected final PDF, presentation and architecture SVG and an editable LaTeX version to ppopy. They are grouped under the [final course submission](../courses/software-engineering/submissions/final/2026-12-04/README.md). The original PDF/PPTX/SVG bytes are preserved; the LaTeX source reconciles the adjacent earlier source package with the final PDF, retaining its text, tables, pseudocode and nine extracted figures. Provenance and the distinction between the original PDF and rebuilt output are recorded with the submission. This handoff publishes course documents, not private operational records or a production release.

The [repository layout](repository-layout.md) and [move record](structure-changes-20261204.json) describe the root cleanup. Initial proposal wording and team information are preserved in the root team tables and the [archived overview](history/overview-before-20261204.md).

## User-authorized remaining app source and catalog (2026-12-04)

The user explicitly requested sharing all appropriate app-related work and merging the PR, with readable contributor commits. This extends the earlier selective handoffs to 504 reviewed working-source files: 281 implementation/support files, 4 factual catalog files, 145 tooling/synthetic evaluation files and 74 design/documentation files. The current canonical catalog and its member-sheet factual projections are now included; the earlier statements excluding this canonical dataset describe the earlier handoffs. The private source workbook itself is not included. See the [source index](../app-integration/APP_SOURCE_INDEX.md) and per-layer manifests for exact paths, original/exported hashes and transformations.

These are publication commits of existing work, including previously uncommitted files and required app prerequisites. They do not invent original implementation dates, authors, independent labels, training results or production approvals. Existing imported snapshots and acceptance mismatches remain preserved. Operational account/API identifiers and local paths use inert examples; the shared Modal training configuration is inactive.

Credentials, authentication bindings, user records, private spreadsheets, full deployment archives, trained weights, raw website captures, full third-party articles/PDFs, training exports containing uncleared source passages and repeated generated evidence remain outside this publication. The new source layers support inspection and documented offline checks. They are not a complete production build or authorization to activate collection, payments, research or cloud services.
