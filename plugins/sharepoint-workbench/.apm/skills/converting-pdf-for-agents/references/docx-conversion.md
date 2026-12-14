# Word (.docx) Conversion Guide

Word (`.docx`) documents use the same `plan`, `build`, `check_links.py`, `publish`, and `verify` pipeline as PDFs via pure-Python extraction (`scripts/docx_extract.py` + `python-docx`). No LibreOffice or headless Word installation is required.

## Dependencies

Install the skill-scoped dependencies from the skill root before running on `.docx` files:

```bash
pip install -r requirements.txt
python scripts/convert_pdf.py check
```

`convert_pdf.py check` verifies `python-docx` alongside `pdfplumber`, `pypdf`, `openpyxl`, `PIL`, and `pypdfium2`. Whenever `requirements.in` changes, recompile `requirements.txt` with `uv pip compile requirements.in -o requirements.txt`.

## Structure and Section Mapping

- Word heading styles (`Heading 1`, `Heading 2`, `Heading 3`) and `<w:outlineLvl>` map into document levels `1..3`. Levels `1` and `2` populate `topics.xlsx` (`topic_source: "docx-headings"`) during `plan`, falling back to `Heading 1` only if total topics exceed `--max-topics`.
- Logical section numbers advance on explicit Word page breaks (`w:br[@w:type="page"]` or `w:lastRenderedPageBreak`) when present; otherwise each `Heading 1` starts a new logical section (`Section 1`, `Section 2`, ...).
- Because Word `.docx` files do not have fixed PDF page numbers, topic pages link directly to the copied `.docx` filename without `#page=N` fragments and label ranges as `Section N` / `Sections M-N`.

## Extracted Elements

- **Paragraphs & Headings**: Extracted in XML body order with exact prose preserved.
- **Bulleted and Numbered Lists**: `<w:numPr>` numbering definitions (`word/numbering.xml`) resolve nested bullet lists (`- `), decimal lists (`1. `), and lettered sub-items (`a) `) indented by `ilvl`.
- **Tables (`w:tbl`)**: `gridSpan` (`colspan`), vertical `vMerge` (`rowspan`), `<w:tblHeader>` repeating header rows, cell line breaks, and inline hyperlinks are preserved in Markdown pipe tables (`agent-md`) and semantic HTML5 `<table>` elements (`html`).
- **Hyperlinks (`w:hyperlink`)**: External `http(s)://` and `mailto:` targets are preserved inside body paragraphs, list items, and table cells; unsupported internal bookmark links keep their visible label text without failing links.
- **Images (`word/media/*`)**: Inline `<a:blip>` and VML `<v:imagedata>` images meeting `--min-image-px` (default `64`) are normalized to `.jpg`/`.png`, deduplicated by SHA-256 into `images/`, and skipped when repeated across >= 40% of sections (and >= 3 sections).
