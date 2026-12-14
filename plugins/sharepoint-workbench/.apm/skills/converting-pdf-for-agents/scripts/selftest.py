#!/usr/bin/env python3
"""selftest.py: end-to-end check of both output formats on a PDF (default: examples/sample-handbook.pdf).

Usage: python scripts/selftest.py [PDF] [--work DIR] [--expect-images N]
Runs plan + build for agent-md and html, then verifies: PASS status, front matter keys, tables kept (pipe tables /
<table>), every relative link resolves, HTML tags balance, two builds are byte-identical, and images: extracted
files exist, are valid images, are listed in the manifest and referenced by both formats (Markdown image links with
alt text; HTML <figure><img><figcaption>), decorative ones are skipped, identical ones are shared.
With no PDF argument it also runs the extra cases: the no-image sample (nothing extracted, nothing broken),
--vector-figures (one more figure), --no-images and --min-image-px. Exit 0 = all passed.
"""
import argparse
import filecmp
import json
import os
import re
import subprocess
import sys
import tempfile
from html.parser import HTMLParser

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import check_links  # noqa: E402
import convert_pdf  # noqa: E402
import render_outputs  # noqa: E402
CONVERT = os.path.join(HERE, "convert_pdf.py")
VOID = {"meta", "link", "br", "hr", "img", "input"}
results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {name}{(' - ' + detail) if detail and not ok else ''}")


def run(*args):
    p = subprocess.run([sys.executable, CONVERT, *args], capture_output=True, text=True)
    return p.returncode, p.stdout, p.stderr


class Balance(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack, self.errors, self.hrefs, self.ids = [], [], [], set()

    def handle_starttag(self, tag, attrs):
        d = dict(attrs)
        if "id" in d:
            self.ids.add(d["id"])
        if tag == "a" and d.get("href"):
            self.hrefs.append(d["href"])
        if tag not in VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        if not self.stack or self.stack[-1] != tag:
            self.errors.append(f"unexpected </{tag}> (open: {self.stack[-1:] })")
        else:
            self.stack.pop()


def tree(d):
    return sorted(os.path.relpath(os.path.join(r, f), d).replace(os.sep, "/") for r, _, fs in os.walk(d) for f in fs)


def valid_image(path):
    try:
        from PIL import Image
        with Image.open(path) as im:
            im.load()
            return im.size[0] > 0 and im.size[1] > 0
    except Exception:  # noqa: BLE001
        return False


def build(pdf, topics, out, fmt, *extra):
    rc, so, se = run("build", pdf, "--topics", topics, "--out", out, "--format", fmt, "--title", "Selftest", *extra)
    return rc, (json.loads(so) if so.strip().startswith("{") else {}), se


def check_images(d, fmt, topic_files, expect_total, expect_unique):
    """Images in output dir d: files exist and are valid, manifest lists them, pages reference them."""
    manifest = json.load(open(os.path.join(d, "manifest.json")))
    imgs = [f for f in manifest["files"] if f["kind"] == "image"]
    check(f"{fmt}: manifest lists {expect_unique} unique image files", len(imgs) == expect_unique, str(len(imgs)))
    for f in imgs:
        path = os.path.join(d, f["file"])
        check(f"{fmt}: image exists and opens: {f['file']}", os.path.isfile(path) and valid_image(path))
        check(f"{fmt}: image name is stable (topic-p##-##): {f['file']}",
              bool(re.fullmatch(r"images/\d\d-[a-z0-9-]+-p\d\d-\d\d\.(png|jpg)", f["file"])))
    on_disk = {t for t in tree(d) if t.startswith("images/")}
    check(f"{fmt}: images/ holds exactly the manifest images", on_disk == {f["file"] for f in imgs})
    refs = []
    for tf in topic_files:
        t = open(os.path.join(d, tf), encoding="utf-8").read()
        if fmt == "agent-md":
            refs += re.findall(r"^!\[([^\]]+)\]\((images/[^)]+)\)$", t, re.M)
        else:
            figs = re.findall(r'<figure><img src="(images/[^"]+)" alt="([^"]+)" loading="lazy"><figcaption>(.+?)</figcaption></figure>', t)
            check(f"{fmt}: {tf} figures have a non-empty figcaption", all(c.strip() for _, _, c in figs))
            refs += [(alt, src) for src, alt, _ in figs]
    check(f"{fmt}: {expect_total} image references in pages", len(refs) == expect_total, str(len(refs)))
    check(f"{fmt}: every reference has alt text and points to an existing file",
          all(alt.strip() and os.path.isfile(os.path.join(d, src)) for alt, src in refs))
    check(f"{fmt}: every manifest image is referenced", {src for _, src in refs} == {f["file"] for f in imgs})
    return refs


def extra_cases(work, topics_for):
    """No-image PDF, --no-images, --vector-figures, --min-image-px (only for the bundled sample)."""
    ex = os.path.join(HERE, "..", "examples")
    noimg = os.path.join(ex, "sample-no-images.pdf")
    t = topics_for(noimg, "noimg")
    for fmt in ("agent-md", "html"):
        rc, rep, se = build(noimg, t, os.path.join(work, f"noimg-{fmt}"), fmt)
        check(f"no-image PDF ({fmt}): PASS and zero images", rc == 0 and rep.get("images", {}).get("placed") == 0, se or str(rep.get("images")))
        d = rep.get("output_dir", "")
        check(f"no-image PDF ({fmt}): no images/ folder and no image entries", not os.path.exists(os.path.join(d, "images"))
              and not [f for f in json.load(open(os.path.join(d, "manifest.json")))["files"] if f["kind"] == "image"])
        pages = "".join(open(os.path.join(d, f), encoding="utf-8").read() for f in os.listdir(d) if f[:2].isdigit())
        check(f"no-image PDF ({fmt}): no image references or 'not extracted' markers", "![" not in pages and '<img src="images/' not in pages and "not extracted" not in pages)
    sample = os.path.join(ex, "sample-handbook.pdf")
    t = topics_for(sample, "sample")
    rc, rep, se = build(sample, t, os.path.join(work, "vec"), "agent-md", "--vector-figures")
    check("--vector-figures adds the drawn chart (4 placed, 3 unique files)", rep.get("images", {}).get("placed") == 4 and rep["images"]["unique_files"] == 3, str(rep.get("images")))
    if rep.get("output_dir"):
        vm = json.load(open(os.path.join(rep["output_dir"], "manifest.json")))
        check("--vector-figures: the vector figure is a rendered PNG with its Figure 2 caption",
              any(f.get("extracted_as") == "vector" and f["alt"].startswith("Figure 2") for f in vm["files"] if f["kind"] == "image"))
    rc, rep, se = build(sample, t, os.path.join(work, "noext"), "html", "--no-images")
    od = rep.get("output_dir", "")
    pages = "".join(open(os.path.join(od, f), encoding="utf-8").read() for f in sorted(os.listdir(od)) if f[:2].isdigit()) if od else ""
    check("--no-images: nothing extracted, no images/ folder, pages say 'not extracted'",
          rc == 0 and rep["images"]["placed"] == 0 and rep["images"]["extraction_off"]
          and not os.path.exists(os.path.join(od, "images")) and "not extracted" in pages and '<img src="images/' not in pages, str(rep.get("images")))
    rc, rep, se = build(sample, t, os.path.join(work, "bigmin"), "agent-md", "--min-image-px", "280")
    check("--min-image-px 280 skips the 260 px-high photo, keeps the 300 px-high chart (2 placed)",
          rep.get("images", {}).get("placed") == 2 and rep["images"]["unique_files"] == 1, str(rep.get("images")))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf", nargs="?")
    ap.add_argument("--work")
    ap.add_argument("--expect-images", type=int, help="expected number of image references per format (default: 3 for the bundled sample)")
    a = ap.parse_args()
    words = [{"text": "Read", "x0": 0, "x1": 20, "top": 0, "bottom": 10},
             {"text": "the", "x0": 22, "x1": 35, "top": 0, "bottom": 10},
             {"text": "policy", "x0": 37, "x1": 70, "top": 0, "bottom": 10}]
    annotations = [{"x0": 21, "x1": 71, "top": 0, "bottom": 10, "uri": "https://example.org/policy"}]
    check("PDF annotated link preserves its label and target", convert_pdf.linked_words(words, annotations) ==
          "Read [the policy](https://example.org/policy)")
    css = open(os.path.join(HERE, "..", "assets", "bc_components.css"), encoding="utf-8").read()
    check("HTML cards wrap long URLs", "overflow-wrap:anywhere" in css)
    bad_topics = [{"title": "Policy Rationale", "start_page": 1}, {"title": "Policy Rationale", "start_page": 20},
                  {"title": "X" * 81, "start_page": 34}]
    flags = convert_pdf.topic_quality(bad_topics, [{"page": 1, "text": "CCOOUURRTT SSEERRVVIICCEESS"}], 36)
    check("plan: suspicious bookmarks and doubled text need review", all(any(k in flag.lower() for flag in flags) for k in ("duplicate", "long", "gap", "duplicated characters")))
    cols = [(0, 30), (30, 100), (100, 200)]
    first = {"page": 34, "top": 300, "bottom": 710, "h": 792, "table": True, "synthetic": True,
             "columns_first": cols, "columns_last": cols, "rows": [["No", "Name", "Comments"], ["", "Agency", "confirmation that"]]}
    continued = {"page": 35, "top": 72, "bottom": 600, "h": 792, "table": True, "synthetic": True,
                 "columns_first": cols, "columns_last": cols, "rows": [["", "", "the access is approved."], ["", "Next", "Other"]]}
    joined = convert_pdf.merge_table_continuations([first, continued])
    check("tables: split cell joins across pages without creating a new header", len(joined) == 1 and
          joined[0]['rows'][1][2] == 'confirmation that the access is approved.' and joined[0]['source_pages'] == [35])
    repeated_hdr = dict(continued, rows=[["No", "Name", "Comments"], ["", "Next", "Other"]])
    merged_hdr = convert_pdf.merge_table_continuations([first, repeated_hdr])
    check("tables: repeated headers merge across pages without duplicating header",
          len(merged_hdr) == 1 and len(merged_hdr[0]['rows']) == 3 and merged_hdr[0]['rows'][2] == ["", "Next", "Other"])
    direct_rows = dict(continued, rows=[["2", "Next", "Other"]])
    merged_direct = convert_pdf.merge_table_continuations([first, direct_rows])
    check("tables: continuing data rows merge across pages",
          len(merged_direct) == 1 and len(merged_direct[0]['rows']) == 3)
    diff_cols = dict(continued, columns_first=[(0, 50), (50, 200)], rows=[["A", "B"], ["1", "2"]])
    check("tables: different column layouts stay separate", len(convert_pdf.merge_table_continuations([first, diff_cols])) == 2)
    diff_hdrs = dict(continued, rows=[["Item", "Cost", "Date"], ["Pen", "Two", "Monday"]])
    hdr_warns = []
    check("tables: independent text-header tables stay separate and are flagged",
          len(convert_pdf.merge_table_continuations([first, diff_hdrs], hdr_warns)) == 2 and bool(hdr_warns))
    yr_hdr = dict(continued, rows=[["2026 Program", "Revised Amount", "Notes"], ["Program B", "Two", "Ok"]])
    check("tables: new table with year in header does not merge on digit heuristic",
          len(convert_pdf.merge_table_continuations([first, yr_hdr])) == 2)
    dash_html, _ = render_outputs.md_to_html("| Field | Value |\n|---|---|\n| --- | --- |\n\n| stray pipe prose\n")
    check("tables: separator-like data row preserved and stray pipe prose does not crash",
          "<td>---</td>" in dash_html and "<p>| stray pipe prose</p>" in dash_html)
    edge_tabs = [
        {"page": p, "text": "| H1 | H2 |\n|---|---|\n| 1 | 2 |", "top": 740, "bottom": 780, "h": 792, "synthetic": True, "table": True}
        for p in (1, 2, 3, 4)
    ]
    check("tables: strip_furniture preserves synthetic tables touching page margin",
          len(convert_pdf.strip_furniture(edge_tabs, 4)) == 4)
    list_lines = [dict(page=p, text=t, level=0, top=y, bottom=y+10, x0=x, size=10) for p, y, x, t in
                  [(32, 660, 30, 'a) Last name'), (32, 680, 30, 'b) First name that wraps'), (32, 692, 42, 'with hanging indent'), (33, 80, 30, 'c) Middle name'), (33, 100, 30, 'd) Date of birth')]]
    list_md = convert_pdf.body_to_md(list_lines, 'Example', 1, 'example.pdf')
    list_html, _ = render_outputs.md_to_html(list_md)
    check("lists: alphabetical sequence crosses pages as one list", list_html.count('<ol type="a">') == 1 and
          list_html.count('<li>') == 4 and list_html.index('PDF page 33') > list_html.index('</ol>'))
    bullet_lines = [dict(page=p, text=t, level=0, top=y, bottom=y+10, x0=30, size=10) for p, y, t in
                    [(10, 680, '- First item that wraps'), (11, 80, 'onto the next page'), (11, 100, '- Second bullet.')]]
    bullet_md = convert_pdf.body_to_md(bullet_lines + [dict(page=12, text='New paragraph.', level=0, top=80, bottom=90, x0=30, size=10)], 'Example', 1, 'example.pdf')
    bullet_html, _ = render_outputs.md_to_html(bullet_md)
    check("lists: bulleted & wrapped items cross pages without absorbing next paragraph",
          bullet_html.count('<ul>') == 1 and bullet_html.count('<li>') == 2 and 'wraps onto the next page' in bullet_html
          and '<p>New paragraph.</p>' in bullet_html)
    nested_html, _ = render_outputs.md_to_html("- Parent\n   - Child\n- Sibling\n1. First\n")
    check("lists: nested lists sit inside parent <li> and marker-type switch closes <ul>",
          '</li>\n<ul>' not in nested_html and '</li><ul>' not in nested_html and '</ul>\n<ol>' in nested_html)
    table_only = [{"page": 1, "text": "| A |", "synthetic": True, "table": True, "size": 0, "bold": False, "top": 0, "bottom": 10, "h": 792}]
    check("mark_headings: table-only lines do not crash", convert_pdf.mark_headings(table_only) == 0)
    wrapped_head = [
        {"page": 1, "text": "Long Heading", "linked_text": "Long Heading", "size": 18, "bold": True, "top": 50, "bottom": 65, "h": 792},
        {"page": 1, "text": "Part Two", "linked_text": "Part Two", "size": 18, "bold": True, "top": 68, "bottom": 83, "h": 792},
        {"page": 1, "text": "Body text here.", "linked_text": "Body text here.", "size": 11, "bold": False, "top": 100, "bottom": 112, "h": 792},
    ]
    convert_pdf.mark_headings(wrapped_head)
    check("mark_headings: wrapped heading preserves linked_text", wrapped_head[0]["linked_text"] == "Long Heading Part Two")
    class _FakePage:
        lines = [
            {"x0": 40, "x1": 40, "top": 100, "bottom": 300},
            {"x0": 180, "x1": 180, "top": 100, "bottom": 300},
            {"x0": 540, "x1": 540, "top": 100, "bottom": 300},
            {"x0": 40, "x1": 540, "top": 100, "bottom": 100},
            {"x0": 40, "x1": 540, "top": 120, "bottom": 120},
            {"x0": 40, "x1": 540, "top": 300, "bottom": 300},
            {"x0": 45, "x1": 145, "top": 135, "bottom": 135},   # link underline inside col 1
        ]
        rects = [
            {"x0": 45, "x1": 130, "top": 150, "bottom": 151, "non_stroking_color": (0.02, 0.39, 0.76)},  # blue link underline
            {"x0": 45, "x1": 175, "top": 450, "bottom": 451, "non_stroking_color": 0.0},  # unrelated dark rule below table
            {"x0": 40, "x1": 540, "top": 100, "bottom": 120, "non_stroking_color": (0.85, 0.92, 0.82)},  # green header shading
            {"x0": 40, "x1": 40.5, "top": 100, "bottom": 300, "non_stroking_color": 0.0},  # Word 0.5pt vertical border
            {"x0": 40, "x1": 540, "top": 100, "bottom": 100.5, "non_stroking_color": 0.0}, # Word 0.5pt horizontal border
        ]
    gs = convert_pdf._grid_table_settings(_FakePage())
    check("tables: thin dark border rects kept and colored/non-intersecting rules ignored",
          len(gs.get("explicit_vertical_lines", [])) == 4 and len(gs.get("explicit_horizontal_lines", [])) == 4)
    deduped = convert_pdf._dedupe_tables([((40, 100, 540, 300), [["A", "B"], ["1", "2"]]), ((42, 120, 180, 200), [["x", "y"], ["3", "4"]])])
    check("tables: nested sub-tables are deduplicated", len(deduped) == 1)
    bracket_words = [{"text": "For", "x0": 0, "x1": 15, "top": 0, "bottom": 10},
                     {"text": "[Children]", "x0": 17, "x1": 60, "top": 0, "bottom": 10},
                     {"text": "Rules", "x0": 62, "x1": 90, "top": 0, "bottom": 10}]
    bracket_md = convert_pdf.linked_words(bracket_words, [{"x0": 0, "x1": 95, "top": 0, "bottom": 10, "uri": "fcm_manual.pdf#page=531"}])
    bracket_html = render_outputs.inline(bracket_md)
    check("links: nested square brackets in link text render cleanly in HTML",
          bracket_html == '<a href="fcm_manual.pdf#page=531">For [Children] Rules</a>')
    cell_md = convert_pdf.clean_cell("• First bullet\nwrapped line\n• Second bullet")
    cell_html, _ = render_outputs.md_to_html(f"| Col |\n|---|\n| {cell_md} |")
    check("tables: multi-bullet cell preserves <br> breaks", cell_md == "• First bullet wrapped line<br>• Second bullet" and "<br>• Second bullet" in cell_html)
    check("tables: empty phantom columns dropped", convert_pdf._drop_empty_columns([["A", "", "B"], ["1", "", "2"]]) == [["A", "B"], ["1", "2"]])
    check("HTML sidebar is sticky on desktop and print hides crumbs/onpage",
          "position:sticky" in css and "max-height:calc(100vh - 2rem)" in css and ".crumbs,.onpage" in css)
    bundled = a.pdf is None
    if bundled:
        a.pdf = os.path.join(HERE, "..", "examples", "sample-handbook.pdf")
    work = a.work or tempfile.mkdtemp(prefix="cpfa-")
    rc, so, se = run("plan", a.pdf, "--work", os.path.join(work, "work"))
    check("plan runs", rc == 0, se)
    plan = json.loads(so)
    if plan["structure"] != "strong":
        print("NOTE: weak structure; supply a topics file to test build. Stopping.")
        return 1
    topics = plan["topics_file"]
    for fmt in ("agent-md", "html"):
        outs = []
        for run_no in (1, 2):
            rc, rep, se = build(a.pdf, topics, os.path.join(work, f"{fmt}-{run_no}"), fmt)
            check(f"{fmt} build #{run_no} status PASS", rc == 0 and rep.get("status") == "PASS", se or str(rep))
            outs.append(rep.get("output_dir"))
        d = outs[0]
        if not d or not os.path.isdir(d):
            continue
        files = tree(d)
        manifest = json.load(open(os.path.join(d, "manifest.json")))
        check(f"{fmt}: manifest lists every file", {f["file"] for f in manifest["files"]} | {"manifest.json"} == set(files))
        same = files == tree(outs[1]) and all(filecmp.cmp(os.path.join(d, f), os.path.join(outs[1], f), shallow=False)
                                              for f in files if f != "validation.json")
        check(f"{fmt}: deterministic (two builds identical)", same)
        topic_files = [f["file"] for f in manifest["files"] if f["kind"] == "topic"]
        n_img = a.expect_images if a.expect_images is not None else (3 if bundled else None)
        if n_img is not None:
            uniq = 2 if bundled else n_img
            check_images(d, fmt, topic_files, n_img, uniq)
        if fmt == "agent-md":
            for tf in topic_files:
                t = open(os.path.join(d, tf), encoding="utf-8").read()
                fm = re.match(r"^---\n(.*?)\n---\n", t, re.S)
                keys = set(re.findall(r"^(\w+):", fm.group(1), re.M)) if fm else set()
                need = {"title", "source_file", "page_start", "page_end", "summary", "topic_id", "previous", "next"}
                check(f"agent-md: {tf} front matter", need <= keys, f"missing {need - keys}")
                check(f"agent-md: {tf} has one H1", len(re.findall(r"^# ", t, re.M)) == 1)
            idx = open(os.path.join(d, "index.md"), encoding="utf-8").read()
            check("agent-md: index links every topic with a description",
                  all(re.search(rf"\]\({re.escape(tf)}\) \(PDF pages? [\d-]+\): \S", idx) for tf in topic_files))
            tables = sum(len(re.findall(r"^\|---", open(os.path.join(d, f), encoding="utf-8").read(), re.M)) for f in topic_files)
            check("agent-md: tables preserved", tables == manifest.get("tables", tables) or tables >= 1)
            chunks = [json.loads(l) for l in open(os.path.join(d, "chunks.jsonl"), encoding="utf-8")]
            check("agent-md: chunks.jsonl valid and non-empty", bool(chunks) and all({"chunk_id", "text", "page_start"} <= set(c) for c in chunks))
            links = [m for f in topic_files + ["index.md"] for m in re.findall(r"\]\(([^)#:]+\.(?:md|pdf))\)", open(os.path.join(d, f), encoding="utf-8").read())]
        else:
            links, ntables = [], 0
            for hf in topic_files + ["index.html", "validation.html"]:
                t = open(os.path.join(d, hf), encoding="utf-8").read()
                b = Balance()
                b.feed(t)
                check(f"html: {hf} tags balanced", not b.errors and not b.stack, f"{b.errors[:2]} open={b.stack}")
                check(f"html: {hf} semantic landmarks", all(x in t for x in ("<nav", "<main", "<h1", 'lang="en-CA"')))
                check(f"html: {hf} has no raw markdown", not re.search(r"^\s*#{1,6} |\]\(", re.sub(r"<[^>]+>", "", t), re.M))
                ntables += t.count("<table>")
                links += [h for h in b.hrefs if not re.match(r"^(#|https?:|mailto:)", h)]
            check("html: tables rendered as <table>", ntables == manifest.get("tables", ntables) or ntables >= 1)
            css = open(os.path.join(d, "style.css"), encoding="utf-8").read()
            check("html: style.css carries the B.C. Design System tokens and BC Sans stack",
                  all(x in css for x in ("--blue:#013366", "--gold:#FCBA19", '"BC Sans","Noto Sans",Verdana,Arial,sans-serif', "--focus:#2E5DD7")))
            allhtml = "".join(open(os.path.join(d, hf), encoding="utf-8").read() for hf in topic_files + ["index.html"])
            check("html: manual navigation, footer, skip link and breadcrumb present",
                  all(x in allhtml for x in ('<a href="index.html">Manual Home</a>', 'class="subheader"', '<footer class="bc">', 'class="skip"', 'aria-label="Breadcrumb"', 'aria-current="page"')) and '<header class="bc">' in allhtml and 'src="bc-logo.png"' in allhtml)
            trial = tempfile.mkdtemp(prefix="editing-test-", dir=work)
            rc, so, se = run("editing-test", "--site-root", trial)
            check("editing trial: package passes", rc == 0, se or so)
            if rc == 0:
                entries = json.loads(so)["upload"]
                check("editing trial: only the isolated page is uploaded",
                      [e["local"] for e in entries] == ["SitePages/HTML-Editing-Test/index.html"])
                with open(os.path.join(trial, entries[0]["local"]), encoding="utf-8") as f:
                    sample = f.read()
                check("editing trial: compare identical text in three structures",
                      sample.count("Open the register") == 3 and sample.count("<p>Open the register") == 2
                      and sample.count('<div class="section-content"><p>') == 1
                      and sample.count("<br><br>") == 2 and "<script" not in sample)
                rc, _, se = run("editing-test", "--site-root", trial)
                check("editing trial: protects existing work", rc != 0 and "new or empty" in se)
            site = os.path.join(work, "publish")
            rc, so, se = run("publish", d, "--site-root", site, "--folder", "Manuals/Test", "--no-site-pdf", "--no-design-system")
            check("publish: local package passes", rc == 0, se or so)
            if rc == 0:
                pages = os.path.join(site, "SitePages", "Manuals", "Test")
                check("publish: default plan omits shared script", "toc.js" not in so)
                for hf in ["index.html", topic_files[0]]:
                    page = open(os.path.join(pages, hf), encoding="utf-8").read()
                    nav = re.search(r'<nav class="toc"[^>]*>(.*?)</nav>', page, re.S)
                    check(f"publish: {hf} navigation works without scripts", bool(nav and '<a href=' in nav.group(1) and 'aria-current="page"' in nav.group(1)))
                    check(f"publish: {hf} has static article content and no scripts",
                          "<article>" in page and "<h1>" in page and "<script" not in page.lower())
                legacy = os.path.join(work, "publish-shared")
                rc, so, se = run("publish", d, "--site-root", legacy, "--folder", "Manuals/Test",
                                 "--no-site-pdf", "--no-design-system", "--shared-toc")
                check("publish: optional shared sidebar script exists", rc == 0 and
                      os.path.isfile(os.path.join(legacy, "SiteAssets", "Manuals", "Test", "toc.js")), se or so)
            logo_site = os.path.join(work, "publish-logo")
            rc, so, se = run("publish", d, "--site-root", logo_site, "--folder", "Manuals/Test",
                             "--no-site-pdf", "--no-design-system", "--logo-path", "SiteAssets/Branding/sheriff.png",
                             "--logo-alt", "BC Sheriff Service", "--logo-width", "180")
            check("publish: custom logo package passes", rc == 0, se or so)
            if rc == 0:
                plan = json.loads(so)
                page = open(os.path.join(logo_site, "SitePages", "Manuals", "Test", "index.html"), encoding="utf-8").read()
                check("publish: custom logo has correct path and accessible name", 'SiteAssets/Branding/sheriff.png' in page and 'alt="BC Sheriff Service"' in page and 'width:180px;max-width:100%;height:auto' in page)
                check("publish: custom logo is a reference, not an upload", plan.get("logo_reference") == "SiteAssets/Branding/sheriff.png" and not os.path.isfile(os.path.join(logo_site, "SiteAssets", "Manuals", "Test", "bc-logo.png")))
                full_plan = json.load(open(os.path.join(logo_site, "publish-plan.json"), encoding="utf-8"))
                online = {}
                for e in full_plan['upload']:
                    key = '/'.join(x for x in (e['library'], e['folder']) if x)
                    online.setdefault(key, []).append({'name': e['file'], 'size': os.path.getsize(os.path.join(logo_site, e['local'])), 'level': 'published'})
                listing = os.path.join(work, "online-logo.json")
                with open(listing, 'w', encoding='utf-8') as f:
                    json.dump(online, f)
                rc, so, _ = run('verify', logo_site, '--online', listing)
                check('verify: missing referenced logo fails', rc != 0 and 'referenced logo not found' in so)
                online['SiteAssets/Branding'] = [{'name': 'sheriff.png', 'size': 42, 'level': 'published'}]
                with open(listing, 'w', encoding='utf-8') as f:
                    json.dump(online, f)
                rc, _, se = run('verify', logo_site, '--online', listing)
                check('verify: existing referenced logo passes', rc == 0, se)
            rc, _, _ = run("publish", d, "--site-root", os.path.join(work, "bad-logo"), "--folder", "Manuals/Test",
                            "--no-site-pdf", "--no-design-system", "--logo-path", "../outside.png", "--logo-alt", "Logo")
            check("publish: rejects unsafe custom logo paths", rc != 0)
        lc = check_links.check_output(d)
        check(f"{fmt}: check_links.py passes (files, anchors, PDF pages, one h1, no skipped levels)", lc["ok"], str(lc["broken"][:2] + lc["heading_problems"][:2]))
        check(f"{fmt}: validation.json records the link check", json.load(open(os.path.join(d, "validation.json")))["link_check"]["status"] == "PASS")
        missing = [l for l in links if not os.path.exists(os.path.join(d, l.split("#")[0].replace("%20", " ")))]
        check(f"{fmt}: all relative links resolve", not missing, str(missing[:3]))
    # the checker itself must fail on a broken link, a missing anchor and a skipped heading level
    bad = os.path.join(work, "bad-links")
    os.makedirs(bad, exist_ok=True)
    with open(os.path.join(bad, "a.html"), "w", encoding="utf-8") as f:
        f.write('<h1 id="x">T</h1><h3>skip</h3><a href="nope.html">x</a><img src="images/nope.png"><a href="#zzz">z</a>')
    lcb = check_links.check_output(bad)
    check("check_links flags broken file, image, anchor and heading skip",
          not lcb["ok"] and len(lcb["broken"]) == 3 and len(lcb["heading_problems"]) == 1, str(lcb))
    if bundled:
        def topics_for(pdf, tag):
            rc, so, se = run("plan", pdf, "--work", os.path.join(work, "work-" + tag))
            return json.loads(so)["topics_file"]
        extra_cases(work, topics_for)
    ok = all(results)
    if bundled:
        try:
            import io, pdfplumber
            stream = (
                b"0.75 0.85 0.65 rg 50 700 500 20 re f 0 0 0 rg "
                b"50 720 500 0.5 re f 50 700 500 0.5 re f 50 650 500 0.5 re f 50 600 500 0.5 re f "
                b"50 600 0.5 120 re f 180 600 0.5 120 re f 550 600 0.5 120 re f "
                b"0.02 0.25 0.75 rg 55 678 95 0.6 re f 0 0 0 rg "
                b"BT /F1 10 Tf 55 706 Td (Chapter) Tj ET BT /F1 10 Tf 185 706 Td (Summary) Tj ET "
                b"BT /F1 10 Tf 55 680 Td (3 - Rules) Tj ET BT /F1 10 Tf 185 680 Td (- Item 1) Tj ET "
                b"BT /F1 10 Tf 185 666 Td (- Item 2) Tj ET BT /F1 10 Tf 55 630 Td (9 - Orders) Tj ET "
                b"BT /F1 10 Tf 185 630 Td (- Item 3) Tj ET"
            )
            objs = [
                b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
                b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
                b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj\n",
                b"4 0 obj << /Length " + str(len(stream)).encode() + b" >> stream\n" + stream + b"\nendstream endobj\n",
                b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
            ]
            pdf_bytes = b"%PDF-1.4\n"
            offs = []
            for o in objs:
                offs.append(len(pdf_bytes))
                pdf_bytes += o
            xref = len(pdf_bytes)
            pdf_bytes += f"xref\n0 {len(objs)+1}\n0000000000 65535 f \n".encode()
            for off in offs:
                pdf_bytes += f"{off:010d} 00000 n \n".encode()
            pdf_bytes += f"trailer << /Size {len(objs)+1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
            with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
                pg = pdf.pages[0]
                pwords = pg.extract_words(extra_attrs=["size", "fontname"], keep_blank_chars=False)
                annots = [{"x0": 52, "x1": 120, "top": 100, "bottom": 120, "uri": "manual.pdf#page=10"}]
                wt = convert_pdf.find_tables(pg, include_columns=True, page_words=pwords, annotations=annots)
            check("tables: Word stroke=0 thin black borders + blue underlines + cell links extract cleanly",
                  len(wt) == 1 and len(wt[0][1]) == 3 and len(wt[0][1][0]) == 2
                  and "[3 - Rules](manual.pdf#page=10)" in wt[0][1][1][0]
                  and wt[0][1][1][1] == "- Item 1<br>- Item 2")
            # Multi-row colspan header + sparse continuation
            span_tab = {
                "rows": [["Form", "Service Package*", "", "", ""], ["", "Applicant", "Other", "Server", "File"], ["Sub", "Yes", "Yes", "No", "Copy"]],
                "header_rows": 2,
                "spans": [(0, 0, 1, 2), (0, 1, 4, 1), (1, 1, 1, 1), (1, 2, 1, 1), (1, 3, 1, 1), (1, 4, 1, 1),
                          (2, 0, 1, 1), (2, 1, 1, 1), (2, 2, 1, 1), (2, 3, 1, 1), (2, 4, 1, 1)],
            }
            span_html = render_outputs.render_table_html(span_tab)
            check("tables: multi-row colspan/rowspan headers render in <thead>",
                  'colspan="4"' in span_html and 'rowspan="2"' in span_html and span_html.count("<thead>") == 1
                  and "<thead><tr><th" in span_html and "Applicant" in span_html.split("</thead>")[0])
            sparse_cont = dict(continued, columns_first=cols, columns_last=cols,
                               rows=[["Default Hearing", "", ""], ["Doc", "Yes", "No"]])
            check("tables: sparse continuation row merges without becoming header",
                  len(convert_pdf.merge_table_continuations([first, sparse_cont])) == 1)
            # o sub-bullets + false-positive wrapped "Rule 9-4" guard + same-manual GoTo link resolution
            o_md = convert_pdf.body_to_md(
                [dict(page=1, text="- Present for signature.", level=0, top=100, bottom=112, x0=50, size=10),
                 dict(page=1, text="o Summons to Hearing", level=0, top=115, bottom=127, x0=65, size=10)],
                "Topic", 1, "doc.pdf"
            )
            check("lists: hollow o sub-bullet renders as list item, not trailing o",
                  "   - Summons to Hearing" in o_md and "signature. o" not in o_md)
            rule_seg = [
                dict(page=1, text="See amendment under Rule", level=0, top=100, bottom=112, x0=50, size=10, hollow_bullet=False),
                dict(page=1, text="o 9-4 for filing steps.", level=0, top=115, bottom=127, x0=50, size=10, hollow_bullet=False),
            ]
            rule_md = convert_pdf.body_to_md(rule_seg, "Amendment 37", 1, "doc.pdf")
            rule_sum = render_outputs.summarize({"title": "Amendment 37", "seg": rule_seg})
            check("lists: wrapped prose starting with 'o ' does not split into sub-bullet",
                  "- 9-4" not in rule_md and "See amendment under Rule o 9-4 for filing steps." in rule_md
                  and "Rule o 9-4" in rule_sum)
            goto_entries = [
                {"title": "Intro", "file": "01-intro.html", "start_page": 1, "end_page": 2, "seg": [
                    {"page": 1, "text": "See Leave Policy.", "linked_text": "See [Leave Policy](doc.pdf#page=4).", "level": 0},
                    {"page": 1, "table": True, "rows": [["Topic", "Ref"], ["Rules", "[Remote](doc.pdf#page=5) and [Ext](other.pdf#page=2)"]], "header_rows": 1, "spans": []},
                    {"page": 1, "callout": "warn", "text": "> [!WARNING] Check [Leave](doc.pdf#page=4).", "raw_text": "Check [Leave](doc.pdf#page=4)."},
                ]},
                {"title": "Leave", "file": "02-leave.html", "start_page": 3, "end_page": 4, "seg": []},
                {"title": "Remote", "file": "03-remote.html", "start_page": 5, "end_page": 6, "seg": []},
            ]
            convert_pdf.resolve_internal_links(goto_entries, goto_entries, "doc.pdf")
            check("links: same-manual GoTo #page=N links resolve to NN-topic.html while external links stay unchanged",
                  goto_entries[0]["seg"][0]["linked_text"] == "See [Leave Policy](02-leave.html)."
                  and "[Remote](03-remote.html)" in goto_entries[0]["seg"][1]["rows"][1][1]
                  and "[Ext](other.pdf#page=2)" in goto_entries[0]["seg"][1]["rows"][1][1]
                  and "02-leave.html" in goto_entries[0]["seg"][2]["text"])
            callout_html, _ = render_outputs.md_to_html("> [!WARNING] In an early resolution registry.\n")
            check("callouts: warning blockquote renders as .callout.warn",
                  '<div class="callout warn"><p>In an early resolution registry.</p></div>' in callout_html)
            code_html = render_outputs.inline("File `images/fig.png` ready")
            check("inline: backticks render as <code> in HTML", code_html == "File <code>images/fig.png</code> ready")
            h_html, h_heads = render_outputs.md_to_html("## [Forms Guide](manual.pdf#page=12)\n")
            check("headings: On this page TOC strips Markdown link syntax from heading text",
                  h_heads == [(2, "forms-guide", "Forms Guide")] and '<a href="manual.pdf#page=12">Forms Guide</a>' in h_html)
            check("text: Wingdings PUA glyphs normalize to readable Unicode",
                  convert_pdf._normalize_pua("\uf0b7 First \uf0fc Done \uf0d8 Next") == "• First ✓ Done → Next")
            meta_sum = render_outputs.summarize({"title": "Changes", "seg": [{"table": True, "synthetic": True, "rows": [["[Chapter](m.pdf#page=1)", "Summary"]]}]})
            check("summary: table-column summary strips Markdown links for <meta>", meta_sum == "Table with columns: Chapter, Summary.")
            # Opt-in OCR & 100% no-text-layer guidance
            import shutil
            from unittest import mock
            from PIL import Image, ImageDraw, ImageFont
            from pypdf import PdfWriter
            curve_pdf = os.path.join(work, "curve-only.pdf")
            im1, im2 = Image.new("RGB", (1200, 400), "white"), Image.new("RGB", (1200, 400), "white")
            try:
                fnt = ImageFont.load_default(size=32)
            except TypeError:
                fnt = ImageFont.load_default()
            ImageDraw.Draw(im1).text((40, 120), "CHAPTER ONE POLICY OVERVIEW AND GUIDELINES FOR EMPLOYEES", fill="black", font=fnt)
            ImageDraw.Draw(im2).text((40, 120), "CHAPTER TWO RULES PROCEDURES AND STANDARDS FOR STAFF", fill="black", font=fnt)
            raw_img_pdf = os.path.join(work, "raw-img.pdf")
            im1.save(raw_img_pdf, save_all=True, append_images=[im2], resolution=150.0)
            w_curve = PdfWriter()
            w_curve.append(raw_img_pdf)
            w_curve.add_outline_item("Chapter 1", 0)
            w_curve.add_outline_item("Chapter 2", 1)
            with open(curve_pdf, "wb") as fh:
                w_curve.write(fh)
            rc, so, se = run("plan", curve_pdf, "--work", os.path.join(work, "work-curve"))
            curve_plan = json.loads(so)
            check("plan: 100% no-text PDF suggests opt-in OCR without auto-running it",
                  rc == 0 and curve_plan["pages_without_text"] == [1, 2]
                  and curve_plan.get("ocr_suggested") is True and "ocr" in curve_plan.get("next", "").lower())
            seen_cmds = []
            with mock.patch.object(convert_pdf.shutil, "which", side_effect=lambda x: "/usr/bin/ocrmypdf" if x == "ocrmypdf" else None), \
                 mock.patch("subprocess.run", side_effect=lambda cmd, **kw: seen_cmds.append(cmd)):
                convert_pdf.run_ocr(curve_pdf, os.path.join(work, "mock-ocr.pdf"))
            check("ocr: primary ocrmypdf uses --force-ocr --oversample 400 -l eng",
                  bool(seen_cmds) and seen_cmds[0][:6] == ["ocrmypdf", "--force-ocr", "--oversample", "400", "-l", "eng"])
            if shutil.which("pdftoppm") and shutil.which("tesseract"):
                ocr_out = os.path.join(work, "curve-ocr.pdf")
                rc, so, se = run("ocr", curve_pdf, "--out", ocr_out)
                ocr_rep = json.loads(so) if so.strip().startswith("{") else {}
                rc_p, so_p, _ = run("plan", ocr_out, "--work", os.path.join(work, "work-ocr"))
                ocr_plan = json.loads(so_p) if so_p.strip().startswith("{") else {}
                check("ocr: fallback pdftoppm+tesseract creates searchable PDF and preserves bookmarks",
                      rc == 0 and os.path.isfile(ocr_out) and ocr_rep.get("outline_preserved") is True
                      and convert_pdf.read_outline(ocr_out) == [("Chapter 1", 1, 1), ("Chapter 2", 2, 1)]
                      and rc_p == 0 and not ocr_plan.get("pages_without_text"))
        except ImportError:
            pass
        # Word (.docx) pipeline test: headings, nested lists, colspan table, hyperlink, and embedded image
        try:
            from docx import Document as DocxDoc
            from docx.oxml import OxmlElement
            from docx.oxml.ns import qn as docx_qn
            from PIL import Image as PilImage

            docx_path = os.path.join(work, "Glossary Sample.docx")
            d = DocxDoc()
            d.add_heading("Glossary Overview", level=1)
            p_intro = d.add_paragraph("Core terminology and filing reference. See ")
            # External hyperlink inside paragraph
            r_id = p_intro.part.relate_to(
                "https://www2.gov.bc.ca/gov/content/justice",
                "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink",
                is_external=True,
            )
            hl = OxmlElement("w:hyperlink")
            hl.set(docx_qn("r:id"), r_id)
            h_run = OxmlElement("w:r")
            h_txt = OxmlElement("w:t")
            h_txt.text = "Justice Portal"
            h_run.append(h_txt)
            hl.append(h_run)
            p_intro._p.append(hl)
            p_intro.add_run(" for updates.")

            d.add_paragraph("Primary bullet item", style="List Bullet")
            d.add_paragraph("Second bullet item", style="List Bullet")
            d.add_paragraph("Step one filing", style="List Number")
            d.add_paragraph("Step two review", style="List Number")

            d.add_heading("Fees and Forms", level=2)
            tbl = d.add_table(rows=3, cols=2)
            tbl.cell(0, 0).merge(tbl.cell(0, 1))
            tbl.cell(0, 0).text = "Filing Schedule"
            tbl.cell(1, 0).text = "Form"
            tbl.cell(1, 1).text = "Description"
            tbl.cell(2, 0).text = "Form 1"
            tbl.cell(2, 1).text = "Notice of claim submission."

            d.add_heading("Embedded Figure", level=1)
            d.add_paragraph("Diagram illustrating step flow.")
            fig_png = os.path.join(work, "docx-fig.png")
            PilImage.new("RGB", (140, 96), (26, 90, 150)).save(fig_png)
            d.add_picture(fig_png)
            d.save(docx_path)

            rc_dc, so_dc, _ = run("check")
            check("check: reports python-docx OK", rc_dc == 0 and "python-docx" in so_dc and "OK" in so_dc)

            dx_work = os.path.join(work, "work-docx")
            rc_dp, so_dp, se_dp = run("plan", docx_path, "--work", dx_work, "--title", "Glossary Sample")
            dp = json.loads(so_dp) if so_dp.strip().startswith("{") else {}
            check("docx plan: maps Heading 1/2 styles into topics",
                  rc_dp == 0 and dp.get("source_kind") == "docx" and dp.get("topic_source") == "docx-headings"
                  and dp.get("topics_found") == 3, se_dp)

            dx_md_out = os.path.join(work, "out-docx-md")
            rc_dmb, so_dmb, se_dmb = run(
                "build", docx_path, "--topics", dp["topics_file"], "--out", dx_md_out,
                "--title", "Glossary Sample", "--format", "agent-md"
            )
            dmb = json.loads(so_dmb) if so_dmb.strip().startswith("{") else {}
            dmb_dir = dmb.get("output_dir", "")
            md_files = [open(os.path.join(dmb_dir, f), encoding="utf-8").read()
                        for f in os.listdir(dmb_dir) if f.endswith(".md")] if os.path.isdir(dmb_dir) else []
            check("docx agent-md: PASS, keeps links/lists/tables/images and omits #page=",
                  rc_dmb == 0 and dmb.get("status") == "PASS" and dmb.get("tables") == 1
                  and dmb.get("images", {}).get("unique_files") == 1
                  and not any("#page=" in txt for txt in md_files)
                  and any("Justice Portal" in txt and "1. Step one filing" in txt for txt in md_files), se_dmb)

            dx_hl_out = os.path.join(work, "out-docx-html")
            rc_dhb, so_dhb, se_dhb = run(
                "build", docx_path, "--topics", dp["topics_file"], "--out", dx_hl_out,
                "--title", "Glossary Sample", "--format", "html"
            )
            dhb = json.loads(so_dhb) if so_dhb.strip().startswith("{") else {}
            dhb_dir = dhb.get("output_dir", "")
            html_files_dx = [open(os.path.join(dhb_dir, f), encoding="utf-8").read()
                             for f in os.listdir(dhb_dir) if f.endswith(".html")] if os.path.isdir(dhb_dir) else []
            check("docx html: PASS, renders colspan table, Original Document label, and omits #page=",
                  rc_dhb == 0 and dhb.get("status") == "PASS"
                  and dhb.get("link_check", {}).get("status") == "PASS"
                  and not any("#page=" in txt for txt in html_files_dx)
                  and any("Original Document" in txt for txt in html_files_dx)
                  and any('colspan="2"' in txt for txt in html_files_dx), se_dhb)
        except ImportError:
            pass
    ok = all(results)
    print(f"\n{sum(results)}/{len(results)} checks passed. Output kept in {work}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
