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
            site = os.path.join(work, "publish")
            rc, so, se = run("publish", d, "--site-root", site, "--folder", "Manuals/Test", "--no-site-pdf", "--no-design-system")
            check("publish: local package passes", rc == 0, se or so)
            if rc == 0:
                pages = os.path.join(site, "SitePages", "Manuals", "Test")
                assets = os.path.join(site, "SiteAssets", "Manuals", "Test")
                check("publish: shared sidebar script exists", os.path.isfile(os.path.join(assets, "toc.js")))
                for hf in ["index.html", topic_files[0]]:
                    page = open(os.path.join(pages, hf), encoding="utf-8").read()
                    nav = re.search(r'<nav class="toc"[^>]*>(.*?)</nav>', page, re.S)
                    check(f"publish: {hf} navigation works without scripts", bool(nav and '<a href=' in nav.group(1) and 'aria-current="page"' in nav.group(1)))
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
    print(f"\n{sum(results)}/{len(results)} checks passed. Output kept in {work}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
