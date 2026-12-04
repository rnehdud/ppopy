# Ppopy — Phase 2 LaTeX submissions

These editable sources are based on the latest Revised A and B PDFs, with **Ppopy** in the title. Role Assignments uses the four course roles: User (Takgeon Kang and Geonil Won), Customer (Doyeong Koo), Software developer (all members) and Development manager (all members jointly). Data collection and testing are shared. Development areas are Doyeong Koo (app/backend, KB and integration), Takgeon Kang (agent) and Geonil Won (smart mirror). The proposal and all requirement-level specifications are preserved. Section III now follows the notice: platform choice and cost, software in use, and task distribution. The public course URL is stated in both documents. Line breaks, table placement and pagination can differ from the PDF originals.

PDF originals: [Submission A](Ppopy_Submission_A.pdf) · [Submission B](Ppopy_Submission_B.pdf). Moved here from the repository root on 2026-12-04 without changing their bytes.

| Main file | Contents |
| --- | --- |
| [Ppopy_Submission_A.tex](Ppopy_Submission_A.tex) | Proposal and requirements, R1–R10 and Q1–Q3 |
| [Ppopy_Submission_B.tex](Ppopy_Submission_B.tex) | A plus platform/language choices, environment, budget, software, task distribution, specifications and planned verification |

Each `.tex` file contains its complete document. The included `IEEEtran.cls` supplies the IEEE conference class and retains its original license notice. Other packages are standard TeX packages, including `listings`, `tabularx`, `tikz`, `amsmath` and `hyperref`.

## Build

Run in this directory with [Tectonic](https://tectonic-typesetting.github.io/):

```sh
tectonic Ppopy_Submission_A.tex
tectonic Ppopy_Submission_B.tex
```

In Overleaf, upload both `.tex` files and `IEEEtran.cls`, then choose the desired submission as the main document. Alternatively, use a full TeX Live installation and run `pdflatex` twice on each main file.

The B document already contains the A proposal and requirements followed by the B environment and specifications. Its compiled PDF is the complete A+B report; no second copy of A is needed.

## Verification

On 2026-11-06, both files compiled with Tectonic without errors, undefined references or overfull boxes. The resulting US Letter PDFs have 2 pages (A) and 8 pages (B). All pages were rendered and inspected; the requirements and 15 pseudocode blocks were checked against the Revised PDFs. The author names and member responsibilities were also checked after the team update.

Compilation checks the document source. The integration and acceptance checks described in the submissions remain planned work.
