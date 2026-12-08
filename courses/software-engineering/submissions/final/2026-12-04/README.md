# Ppopy — Final submission · December 4, 2026

| Deliverable | File |
| --- | --- |
| Final C/D report, with the team role wording updated (15 pages) | [PDF](Ppopy_Final_Submission_CD.pdf) |
| Final presentation, as supplied | [PowerPoint](Ppopy_Final_Presentation.pptx) |
| Editable report source | [LaTeX](Ppopy_Final_Submission_CD.tex) |
| System architecture v2, as supplied | [SVG](../../../architecture/ppopy-system-architecture-v2.svg) |

The [PDF before the team role update](https://github.com/rnehdud/ppopy/blob/60a0c46cfbba9e52c74e61c463b21bacabb1c1b8/courses/software-engineering/submissions/final/2026-12-04/Ppopy_Final_Submission_CD.pdf) is available in the repository history. The original filenames and SHA-256 hashes are in [source-manifest.json](source-manifest.json).

## LaTeX reconstruction

The adjacent `Ppopy_IEEE_source.zip` contained an earlier report. Its editable source was reconciled with the selected final PDF: the team title, Modal cost figures, architecture description, sign-in/consent use case, member-app screens, revised use-case numbering and non-technical experience paragraph were updated. All nine figures were extracted directly from the final PDF. Text, tables, equations, pseudocode and references remain editable; this is a complete report source, not a PDF wrapper.

The original PDF is the submitted reference. Rebuilding the source may change typography, line breaks and pagination. The recorded age/consent wording and other implementation statements reproduce the final report; this document does not change application policy or runtime configuration.

`IEEEtran.cls` retains its original license notice. The figures come from the supplied team report; embedded technology logos identify their respective providers. The separately supplied SVG retains its icon-source attribution. External references remain in the report's bibliography.

## Build

From the repository root with Tectonic:

```sh
mkdir -p outputs/final-submission
tectonic --outdir outputs/final-submission courses/software-engineering/submissions/final/2026-12-04/Ppopy_Final_Submission_CD.tex
```

Alternatively, upload this directory, including `IEEEtran.cls` and `fig/`, to Overleaf and select `Ppopy_Final_Submission_CD.tex` as the main document with pdfLaTeX. A full TeX Live installation can run `pdflatex` twice. Build into a separate output directory to preserve the supplied PDF.

The [verification record](verification.json) records the local compilation and content checks. Course evaluation results are those reported by the authors; uploading and rebuilding the document do not independently reproduce the reported model experiments or approve production use.
