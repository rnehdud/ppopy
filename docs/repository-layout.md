# Repository layout

The root README is the entry point. Course submissions belong to their course; code and frozen evidence keep stable paths.

| Path | Contents |
| --- | --- |
| `courses/software-engineering/` | CSE 406 requirements, architecture and dated submissions |
| `courses/ai-applications/` | ITE 351 protocols, AFA/RAG/SLM experiments and evaluation data |
| `app-preview/` | Runnable team UI and the authorized factual catalog snapshot |
| `app-integration/` | Selected application source overlays and verification tools |
| `KB/` | Versioned knowledge bases, reviews and original audit assets |
| `skin_engine/` | Runnable Python preview and configuration |
| `tests/`, `examples/`, `tools/` | Synthetic regressions, examples and reproducible tooling |
| `docs/` | Scope, provenance, verification and dated project progress |
| `docs/history/` | Earlier overview and proposal history |
| `outputs/` | Ignored local build and evaluation output |

## Submission organization

```text
courses/software-engineering/
├── README.md
├── architecture/
│   ├── ppopy-system-architecture-v2.svg
│   └── ppopy-aws-architecture.svg
└── submissions/
    ├── README.md
    ├── final/2026-12-04/       # final PDF, PPTX, editable TeX, class and figures
    └── phase2/
        ├── 2026-11-06/        # A/B PDFs and editable sources
        └── 2026-11-20/        # dated C/D progress report
```

On December 4, the two A/B PDFs moved from the root into their existing source directory. The root AWS SVG was byte-identical to the course copy, so only the course copy remains. The previous root overview is preserved under `docs/history/`; the root README now links directly to current deliverables and code. [The move record](structure-changes-20261204.json) retains exact hashes and destinations.

No executable modules, configuration, imported source manifests or audit records moved. Add future deliverables beneath the existing course paths instead of creating new root folders. PDF tracking exceptions apply only to explicitly selected course submissions; generated PDFs and LaTeX intermediate files remain ignored.
