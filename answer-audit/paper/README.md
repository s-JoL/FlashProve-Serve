# FlashProve Serve — Where a Signed LLM Reply Differs

[Paper](main.pdf) · [arXiv record 2611.33741](https://arxiv.org/abs/2611.33741) · [Study data and verification](../online/STUDIES.md)

Run `tectonic main.tex` in this directory or use pdfLaTeX, BibTeX and two more pdfLaTeX passes. The [TeX source](main.tex), [bibliography](references.bib), generated bibliography and vector figures are included.

To regenerate the figures, first reproduce and check [the comparison](../online/comparison.json) with the study commands. Install matplotlib and run `python -B online/figures.py` from the repository root. This reads the checked report and writes both PDF and PNG figures.
