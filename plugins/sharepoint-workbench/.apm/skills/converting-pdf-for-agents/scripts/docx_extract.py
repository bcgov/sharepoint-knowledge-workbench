#!/usr/bin/env python3
"""docx_extract.py: Extract headings, paragraphs, lists, tables, links, and images from .docx files.

Purpose:
    Converts a Word (.docx) document into the intermediate line/table/image structures consumed by
    convert_pdf.py and render_outputs.py so .docx files use the exact same plan/build/check_links/publish flow.

Key Input Dependencies:
    - python-docx (docx): required runtime dependency declared in ../requirements.in and ../requirements.txt
    - Pillow (PIL): optional image size probing and PNG normalization for non-JPEG embedded media
    - Input .docx file path supplied by convert_pdf.py (plan / build)

Usage:
    Imported by convert_pdf.py:
        from docx_extract import extract_docx, docx_outline

Index:
    - _escape_md_label(text: str) -> str
    - _load_numbering(doc: Any) -> dict[tuple[str, int], str]
    - _load_style_lists(doc: Any) -> dict[str, tuple[str, int]]
    - _paragraph_list_prefix(p_pr: Any, sid: str | None, style_name: str, style_lists: dict[str, tuple[str, int]], num_map: dict[tuple[str, int], str], num_counters: dict[tuple[str, int], int], last_ilvl_by_num: dict[str, int]) -> tuple[str, float]
    - _dedupe_repeated_images(images: list[dict[str, Any]], total_pages: int, stats: Counter[str]) -> list[dict[str, Any]]
    - _para_heading_level(p_el: Any, style_name: str) -> int
    - _extract_para_text(p_el: Any, part: Any, link_stats: Counter[str]) -> tuple[str, str]
    - _extract_para_images(p_el: Any, part: Any, pno: int, top: float, min_px: int, stats: Counter[str]) -> list[dict[str, Any]]
    - _to_png_or_jpg(blob: bytes, ext: str) -> tuple[bytes, str, tuple[int, int]]
    - _extract_table(tbl_el: Any, part: Any, pno: int, top: float, link_stats: Counter[str], table_to_md_fn: Any) -> dict[str, Any] | None
    - docx_outline(docx_path: str) -> list[tuple[str, int, int]]
    - extract_docx(docx_path: str, table_to_md_fn: Any, *, include_images: bool = True, min_image_px: int = 64) -> tuple[...]
"""
from __future__ import annotations

import hashlib
import io
import os
import re
from collections import Counter
from typing import Any
from urllib.parse import quote

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
V_NS = "urn:schemas-microsoft-com:vml"
IMG_KEEP_EXT = {".jpg", ".jpeg", ".png"}


# Escape Markdown link-label brackets before rendering [label](target).
def _escape_md_label(text: str) -> str:
    """Escape backslashes and square brackets inside Markdown link labels.

    Args:
        text: Raw link label text.

    Returns:
        Escaped label text safe for ``[label](url)``.
    """
    return text.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")


# Map Word numbering definitions (numId, ilvl) to list format names.
def _load_numbering(doc: Any) -> dict[tuple[str, int], str]:
    """Parse numbering.xml to resolve (numId, ilvl) pairs to Word numFmt values.

    Args:
        doc: Open ``docx.Document`` instance.

    Returns:
        Mapping of ``(num_id, ilvl)`` to Word numbering format strings (e.g. ``"bullet"``, ``"decimal"``).
    """
    out: dict[tuple[str, int], str] = {}
    try:
        num_part = doc.part.numbering_part
    except Exception:  # noqa: BLE001
        return out
    if num_part is None:
        return out
    root = num_part.element
    abs_fmts: dict[tuple[str, int], str] = {}
    for abs_el in root.findall(f"{{{W_NS}}}abstractNum"):
        aid = abs_el.get(f"{{{W_NS}}}abstractNumId")
        if not aid:
            continue
        for lvl in abs_el.findall(f"{{{W_NS}}}lvl"):
            ilvl = int(lvl.get(f"{{{W_NS}}}ilvl") or 0)
            fmt_el = lvl.find(f"{{{W_NS}}}numFmt")
            fmt = fmt_el.get(f"{{{W_NS}}}val") if fmt_el is not None else "bullet"
            abs_fmts[(aid, ilvl)] = fmt or "bullet"
    for num_el in root.findall(f"{{{W_NS}}}num"):
        nid = num_el.get(f"{{{W_NS}}}numId")
        abs_ref = num_el.find(f"{{{W_NS}}}abstractNumId")
        if not nid or abs_ref is None:
            continue
        aid = abs_ref.get(f"{{{W_NS}}}val") or ""
        for (k_aid, ilvl), fmt in abs_fmts.items():
            if k_aid == aid:
                out[(nid, ilvl)] = fmt
    return out


# Map style_id -> (numId, ilvl) for Word paragraph styles (walking basedOn chains).
def _load_style_lists(doc: Any) -> dict[str, tuple[str, int]]:
    """Resolve numbering properties defined on paragraph styles in ``styles.xml``.

    Args:
        doc: Open ``docx.Document`` instance.

    Returns:
        Mapping of ``style_id`` to ``(num_id, ilvl)`` for styles with inherited list numbering.
    """
    direct: dict[str, tuple[str, int]] = {}
    based_on: dict[str, str] = {}
    for s in doc.styles:
        sid = getattr(s, "style_id", None)
        if not sid:
            continue
        bo = s.element.find(f"{{{W_NS}}}basedOn")
        if bo is not None and bo.get(f"{{{W_NS}}}val"):
            based_on[sid] = bo.get(f"{{{W_NS}}}val")
        p_pr = s.element.find(f"{{{W_NS}}}pPr")
        num_pr = p_pr.find(f"{{{W_NS}}}numPr") if p_pr is not None else None
        if num_pr is not None:
            nid_el = num_pr.find(f"{{{W_NS}}}numId")
            ilvl_el = num_pr.find(f"{{{W_NS}}}ilvl")
            nid = nid_el.get(f"{{{W_NS}}}val") if nid_el is not None else None
            ilvl = int(ilvl_el.get(f"{{{W_NS}}}val") or 0) if ilvl_el is not None else 0
            if nid and nid != "0":
                direct[sid] = (nid, ilvl)
    resolved: dict[str, tuple[str, int]] = {}
    for sid in set(direct) | set(based_on):
        cur, seen = sid, set()
        while cur and cur not in seen:
            seen.add(cur)
            if cur in direct:
                resolved[sid] = direct[cur]
                break
            cur = based_on.get(cur, "")
    return resolved


# Detect heading level (1-3) from Word style name or XML outlineLvl.
def _para_heading_level(p_el: Any, style_name: str) -> int:
    """Return heading depth (1-3) for a paragraph element, or 0 for body text.

    Args:
        p_el: ``w:p`` XML element.
        style_name: Resolved paragraph style name.

    Returns:
        Integer heading level 1..3, or 0 if not a heading.
    """
    m = re.match(r"^Heading\s*([1-6])$", style_name.strip(), re.I)
    if m:
        return min(int(m.group(1)), 3)
    if style_name.strip().lower() == "title":
        return 1
    p_pr = p_el.find(f"{{{W_NS}}}pPr")
    if p_pr is not None:
        ol = p_pr.find(f"{{{W_NS}}}outlineLvl")
        if ol is not None and ol.get(f"{{{W_NS}}}val") is not None:
            val = int(ol.get(f"{{{W_NS}}}val")) + 1
            if 1 <= val <= 3:
                return val
    return 0


# Collect plain text from a run or nested element subtree.
def _run_text(el: Any) -> str:
    """Concatenate ``w:t`` and ``w:tab`` text inside an XML element.

    Args:
        el: ``w:r`` or container XML element.

    Returns:
        Extracted string.
    """
    parts: list[str] = []
    for node in el.iter():
        tag = node.tag.rsplit("}", 1)[-1]
        if tag == "t" and node.text:
            parts.append(node.text)
        elif tag == "tab":
            parts.append(" ")
    return "".join(parts)


# Extract paragraph plain text and Markdown-linked text preserving external hyperlinks.
def _extract_para_text(p_el: Any, part: Any, link_stats: Counter[str]) -> tuple[str, str]:
    """Extract plain text and hyperlink-annotated Markdown text from a ``w:p`` element.

    Args:
        p_el: ``w:p`` XML element.
        part: Owning Word document part for resolving relationship IDs.
        link_stats: Counter tracking supported/unsupported links.

    Returns:
        Tuple of ``(plain_text, linked_markdown_text)``.
    """
    plain_parts: list[str] = []
    linked_parts: list[str] = []
    for child in p_el:
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "r":
            txt = _run_text(child)
            if txt:
                plain_parts.append(txt)
                linked_parts.append(txt)
        elif tag == "hyperlink":
            label = re.sub(r"\s+", " ", _run_text(child)).strip()
            if not label:
                continue
            plain_parts.append(label)
            rid = child.get(f"{{{R_NS}}}id")
            target = ""
            if rid and rid in part.rels:
                target = str(part.rels[rid].target_ref or "")
            if target and re.match(r"^(https?://|mailto:)", target, re.I):
                link_stats["supported"] += 1
                safe_url = quote(target, safe=":/#?&=%+@,;~-._")
                linked_parts.append(f"[{_escape_md_label(label)}]({safe_url})")
            else:
                if rid:
                    link_stats["unsupported"] += 1
                linked_parts.append(label)
    plain = re.sub(r"\s+", " ", "".join(plain_parts)).strip()
    linked = re.sub(r"\s+", " ", "".join(linked_parts)).strip()
    return plain, linked


# Convert embedded Word media bytes into PNG or JPEG with pixel dimensions.
def _to_png_or_jpg(blob: bytes, ext: str) -> tuple[bytes, str, tuple[int, int]]:
    """Normalize embedded image bytes to JPEG or PNG and measure dimensions.

    Args:
        blob: Raw image bytes from ``word/media/*``.
        ext: Lowercase filename extension including leading dot.

    Returns:
        Tuple of ``(bytes, normalized_ext, (width, height))``.
    """
    from PIL import Image

    with Image.open(io.BytesIO(blob)) as pim:
        pim.load()
        size = pim.size
        if ext in (".jpg", ".jpeg"):
            return blob, ".jpg", size
        if ext == ".png" and pim.mode in ("RGB", "RGBA", "L"):
            return blob, ".png", size
        conv = pim.convert("RGBA" if pim.mode in ("P", "LA", "RGBA") else "RGB")
        buf = io.BytesIO()
        conv.save(buf, "PNG", optimize=False)
        return buf.getvalue(), ".png", conv.size


# Extract embedded images from w:drawing and w:pict inside a paragraph.
def _extract_para_images(
    p_el: Any, part: Any, pno: int, top: float, min_px: int, stats: Counter[str]
) -> list[dict[str, Any]]:
    """Extract embedded images referenced within a paragraph's runs.

    Args:
        p_el: ``w:p`` XML element.
        part: Owning Word document part.
        pno: Logical 1-based page/section number.
        top: Synthetic vertical position.
        min_px: Minimum width/height in pixels; smaller images are skipped.
        stats: Image extraction statistics counter.

    Returns:
        List of image dicts matching ``convert_pdf.extract_images()`` schema.
    """
    out: list[dict[str, Any]] = []
    rids: list[str] = []
    for node in p_el.iter():
        if node.tag == f"{{{A_NS}}}blip":
            rid = node.get(f"{{{R_NS}}}embed")
            if rid:
                rids.append(rid)
        elif node.tag == f"{{{V_NS}}}imagedata":
            rid = node.get(f"{{{R_NS}}}id")
            if rid:
                rids.append(rid)
    for rid in rids:
        rel = part.rels.get(rid)
        if rel is None or rel.is_external:
            continue
        target_part = rel.target_part
        ext = os.path.splitext(str(target_part.partname))[1].lower()
        try:
            data, norm_ext, size = _to_png_or_jpg(target_part.blob, ext)
        except Exception:  # noqa: BLE001
            stats["failed"] += 1
            continue
        if min(size[0], size[1]) < min_px:
            stats["skipped_small"] += 1
            continue
        out.append({
            "page": pno, "top": top, "bottom": top + 12.0, "x0": 36.0, "h": 792.0,
            "data": data, "ext": norm_ext, "width": size[0], "height": size[1],
            "kind": "embedded", "sha": hashlib.sha256(data).hexdigest(),
        })
    return out


# Build cell text and structured rows/spans for a Word table element.
def _extract_table(
    tbl_el: Any, part: Any, pno: int, top: float, link_stats: Counter[str], table_to_md_fn: Any
) -> dict[str, Any] | None:
    """Convert a ``w:tbl`` XML element into the table dict expected by render_outputs.py.

    Args:
        tbl_el: ``w:tbl`` XML element.
        part: Owning Word document part.
        pno: Logical 1-based page/section number.
        top: Synthetic vertical position.
        link_stats: Counter tracking link annotations.
        table_to_md_fn: Reference to ``convert_pdf.table_to_md``.

    Returns:
        Table line dict, or ``None`` if the table has fewer than 2 rows or 2 columns.
    """
    rows_raw: list[list[str]] = []
    span_grid: list[list[tuple[int, int] | None]] = []
    tr_list = tbl_el.findall(f"{{{W_NS}}}tr")
    hdr_marked = 0
    for r_idx, tr in enumerate(tr_list):
        tr_pr = tr.find(f"{{{W_NS}}}trPr")
        if tr_pr is not None and tr_pr.find(f"{{{W_NS}}}tblHeader") is not None and r_idx == hdr_marked:
            hdr_marked += 1
        row_vals: list[str] = []
        row_spans: list[tuple[int, int] | None] = []
        for tc in tr.findall(f"{{{W_NS}}}tc"):
            tc_pr = tc.find(f"{{{W_NS}}}tcPr")
            gs_el = tc_pr.find(f"{{{W_NS}}}gridSpan") if tc_pr is not None else None
            grid_span = int(gs_el.get(f"{{{W_NS}}}val") or 1) if gs_el is not None else 1
            vm_el = tc_pr.find(f"{{{W_NS}}}vMerge") if tc_pr is not None else None
            vm_val = (vm_el.get(f"{{{W_NS}}}val") or "continue") if vm_el is not None else None
            cell_lines: list[str] = []
            for p_el in tc.findall(f"{{{W_NS}}}p"):
                _plain, linked = _extract_para_text(p_el, part, link_stats)
                if linked:
                    cell_lines.append(linked.replace("|", "\\|"))
            cell_text = "<br>".join(cell_lines)
            if vm_el is not None and vm_val != "restart":
                row_vals.extend([""] * grid_span)
                row_spans.extend([None] * grid_span)
            else:
                row_vals.append(cell_text)
                row_spans.append((grid_span, 1))
                for _ in range(grid_span - 1):
                    row_vals.append("")
                    row_spans.append(None)
        if any(row_vals):
            rows_raw.append(row_vals)
            span_grid.append(row_spans)
    if len(rows_raw) < 2:
        return None
    width = max(len(r) for r in rows_raw)
    if width < 2:
        return None
    rows = [r + [""] * (width - len(r)) for r in rows_raw]
    for srow in span_grid:
        srow.extend([(1, 1)] * (width - len(srow)))
    # Resolve vMerge rowspans down the column grid
    for c_idx in range(width):
        owner_r: int | None = None
        for r_idx in range(len(rows)):
            if span_grid[r_idx][c_idx] is None and owner_r is not None:
                cs, rs = span_grid[owner_r][c_idx] or (1, 1)
                span_grid[owner_r][c_idx] = (cs, rs + 1)
            elif span_grid[r_idx][c_idx] is not None:
                owner_r = r_idx
    spans = [
        (r_idx, c_idx, span_grid[r_idx][c_idx][0], span_grid[r_idx][c_idx][1])
        for r_idx in range(len(rows))
        for c_idx in range(width)
        if span_grid[r_idx][c_idx] is not None
    ]
    row0_has_colspan = any(r == 0 and cs > 1 for r, _c, cs, _rs in spans)
    header_rows = max(1, hdr_marked, 2 if (row0_has_colspan and len(rows) >= 3) else 1)
    header_rows = min(header_rows, len(rows) - 1)
    cols = [(36.0 + j * 80.0, 36.0 + (j + 1) * 80.0) for j in range(width)]
    return {
        "page": pno, "text": table_to_md_fn(rows, header_rows, spans),
        "size": 0, "bold": False, "top": top, "bottom": top + 20.0, "x0": 36.0, "h": 792.0,
        "level": 0, "synthetic": True, "table": True, "rows": rows,
        "header_rows": header_rows, "spans": spans, "row0_bold": True,
        "columns_first": cols, "columns_last": cols,
    }


# Extract heading outline [(title, logical_page, level)] for planning.
def docx_outline(docx_path: str) -> list[tuple[str, int, int]]:
    """Return heading outline ``[(title, logical_page, level)]`` from a ``.docx`` file.

    Args:
        docx_path: Path to the ``.docx`` file.

    Returns:
        List of ``(title, page, level)`` tuples matching ``read_outline()``.
    """
    lines, *_ = extract_docx(docx_path, lambda rows, *_a: "", include_images=False)
    return [(l["text"], l["page"], l["level"]) for l in lines if l.get("level") and l["level"] <= 2]


# Format bullet or decimal/letter numbering prefix and x0 indent for one list paragraph.
def _paragraph_list_prefix(
    p_pr: Any,
    sid: str | None,
    style_name: str,
    style_lists: dict[str, tuple[str, int]],
    num_map: dict[tuple[str, int], str],
    num_counters: dict[tuple[str, int], int],
    last_ilvl_by_num: dict[str, int],
) -> tuple[str, float]:
    """Compute list prefix marker and indent offset for a non-heading Word paragraph."""
    nid, ilvl = None, 0
    num_pr = p_pr.find(f"{{{W_NS}}}numPr") if p_pr is not None else None
    if num_pr is not None:
        nid_el, ilvl_el = num_pr.find(f"{{{W_NS}}}numId"), num_pr.find(f"{{{W_NS}}}ilvl")
        nid = nid_el.get(f"{{{W_NS}}}val") if nid_el is not None else None
        ilvl = int(ilvl_el.get(f"{{{W_NS}}}val") or 0) if ilvl_el is not None else 0
    elif sid and sid in style_lists:
        nid, ilvl = style_lists[sid]
    elif style_name.lower().startswith(("list bullet", "list number")):
        lvl_m = re.search(r"(\d+)\s*$", style_name)
        ilvl = max(0, int(lvl_m.group(1)) - 1) if lvl_m else 0
        nid = f"style:{sid or style_name}"
    if not nid or nid == "0":
        return "", 36.0
    if ilvl < last_ilvl_by_num.get(nid, ilvl):
        for k in [key for key in num_counters if key[0] == nid and key[1] > ilvl]:
            del num_counters[k]
    last_ilvl_by_num[nid] = ilvl
    num_counters[(nid, ilvl)] = num_counters.get((nid, ilvl), 0) + 1
    cnt = num_counters[(nid, ilvl)]
    nfmt = num_map.get((nid, ilvl), "decimal" if style_name.lower().startswith("list number") else "bullet")
    if nfmt == "decimal":
        prefix = f"{cnt}. "
    elif nfmt in ("lowerLetter", "upperLetter"):
        prefix = f"{chr(96 + ((cnt - 1) % 26) + 1)}) "
    else:
        prefix = "- "
    return prefix, 36.0 + ilvl * 18.0


# Drop decorative images repeated on >= 40% of sections/pages (and >= 3 sections).
def _dedupe_repeated_images(
    images: list[dict[str, Any]], total_pages: int, stats: Counter[str]
) -> list[dict[str, Any]]:
    """Filter repeated header/watermark logos while preserving genuine embedded figures."""
    pages_of: dict[str, set[int]] = {}
    for im in images:
        pages_of.setdefault(im["sha"], set()).add(im["page"])
    limit = max(3, -(-2 * total_pages // 5))
    keep: list[dict[str, Any]] = []
    for im in images:
        if len(pages_of[im["sha"]]) >= limit:
            stats["skipped_repeated"] += 1
        else:
            keep.append(im)
    stats["found"] = len(keep)
    return keep


# Extract lines, tables, links, and deduplicated images from a .docx file.
def extract_docx(
    docx_path: str,
    table_to_md_fn: Any,
    *,
    include_images: bool = True,
    min_image_px: int = 64,
) -> tuple[list[dict[str, Any]], int, dict[int, int], dict[int, int], Counter[str], list[dict[str, Any]], Counter[str]]:
    """Extract intermediate lines, tables, and embedded images from a ``.docx`` file.

    Args:
        docx_path: Path to the input ``.docx`` file.
        table_to_md_fn: Callback ``table_to_md(rows, header_rows, spans)``.
        include_images: Whether to extract ``word/media/*`` embedded images.
        min_image_px: Minimum pixel dimension for non-decorative images.

    Returns:
        Tuple of ``(lines, page_count, page_chars, page_images, link_stats, images, img_stats)``.
    """
    try:
        from docx import Document
    except ImportError as exc:
        raise SystemExit("ERROR: python-docx is required for .docx input. Install from requirements.txt.") from exc

    doc = Document(docx_path)
    styles_by_id = {s.style_id: s.name for s in doc.styles if getattr(s, "style_id", None)}
    style_lists = _load_style_lists(doc)
    num_map = _load_numbering(doc)
    num_counters: dict[tuple[str, int], int] = {}
    last_ilvl_by_num: dict[str, int] = {}

    lines: list[dict[str, Any]] = []
    images: list[dict[str, Any]] = []
    page_chars: Counter[int] = Counter()
    page_images: Counter[int] = Counter()
    link_stats: Counter[str] = Counter()
    img_stats: Counter[str] = Counter()

    # Check if the document has explicit Word page breaks; otherwise advance logical page on Heading 1.
    has_explicit_breaks = any(
        (el.tag == f"{{{W_NS}}}br" and el.get(f"{{{W_NS}}}type") == "page")
        or el.tag == f"{{{W_NS}}}lastRenderedPageBreak"
        for el in doc.element.body.iter()
    )

    pno = 1
    top = 40.0
    seen_first_content = False

    for child in doc.element.body:
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            if has_explicit_breaks and seen_first_content and any(
                (n.tag == f"{{{W_NS}}}br" and n.get(f"{{{W_NS}}}type") == "page")
                or n.tag == f"{{{W_NS}}}lastRenderedPageBreak"
                for n in child.iter()
            ):
                pno += 1
                top = 40.0
            p_pr = child.find(f"{{{W_NS}}}pPr")
            ps = p_pr.find(f"{{{W_NS}}}pStyle") if p_pr is not None else None
            sid = ps.get(f"{{{W_NS}}}val") if ps is not None else None
            style_name = styles_by_id.get(sid or "", sid or "")
            level = _para_heading_level(child, style_name)
            if not has_explicit_breaks and level == 1 and seen_first_content:
                pno += 1
                top = 40.0
            if include_images:
                p_imgs = _extract_para_images(child, doc.part, pno, top, min_image_px, img_stats)
                images.extend(p_imgs)
                page_images[pno] += len(p_imgs)
                if p_imgs:
                    top += 16.0
                    seen_first_content = True
            plain, linked = _extract_para_text(child, doc.part, link_stats)
            if not plain:
                continue
            seen_first_content = True
            prefix, x0 = ("", 36.0) if level else _paragraph_list_prefix(
                p_pr, sid, style_name, style_lists, num_map, num_counters, last_ilvl_by_num
            )
            plain, linked = prefix + plain, prefix + linked
            lines.append({
                "page": pno, "text": plain, "linked_text": linked,
                "size": {1: 18.0, 2: 14.0, 3: 12.0}.get(level, 11.0),
                "bold": level > 0, "hollow_bullet": False, "level": level,
                "top": top, "bottom": top + 12.0, "x0": x0, "h": 792.0,
            })
            page_chars[pno] += len(plain)
            top += 24.0
        elif tag == "tbl":
            tab = _extract_table(child, doc.part, pno, top, link_stats, table_to_md_fn)
            if tab:
                seen_first_content = True
                lines.append(tab)
                page_chars[pno] += len(tab["text"])
                top += 30.0

    keep_images = _dedupe_repeated_images(images, pno, img_stats)
    return lines, pno, dict(page_chars), dict(page_images), link_stats, keep_images, img_stats
