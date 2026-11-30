"""Regression coverage for annotated links in converted PDF manuals."""
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
import json
import subprocess

SCRIPTS = Path(__file__).resolve().parents[1] / ".apm/skills/converting-pdf-for-agents/scripts"


def test_pdf_uri_and_internal_citation_preserve_targets(tmp_path):
    try:
        from reportlab.pdfgen import canvas
        import pdfplumber  # noqa: F401
    except ImportError as exc:
        raise unittest.SkipTest("reportlab and pdfplumber are required") from exc
    sys.path.insert(0, str(SCRIPTS))
    spec = importlib.util.spec_from_file_location("manual_convert", SCRIPTS / "convert_pdf.py")
    convert = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(convert)
    pdf = tmp_path / "manual.pdf"
    doc = canvas.Canvas(str(pdf), pagesize=(612, 792))
    doc.drawString(50, 720, "Read this policy")
    doc.linkURL("https://example.org/policy", (78, 717, 140, 732), relative=0)
    doc.drawString(50, 680, "See chapter")
    doc.linkAbsolute("", "chapter", (50, 677, 120, 692))
    doc.showPage()
    doc.bookmarkPage("chapter")
    doc.drawString(50, 720, "Chapter")
    doc.save()

    lines, _, _, _, stats = convert.extract_lines(str(pdf))
    content = "\n".join(line.get("linked_text", "") for line in lines)
    assert "[this policy](https://example.org/policy)" in content
    assert "[See chapter](manual.pdf#page=2)" in content
    assert stats["unsupported"] == 0
    assert stats["unmatched"] == 0
    for line in lines:
        line["level"] = 0
    from render_outputs import md_to_html
    html, _ = md_to_html(convert.body_to_md(lines, "Document", 1, "manual.pdf"))
    assert '<a href="https://example.org/policy">this policy</a>' in html
    assert '<a href="manual.pdf#page=2">See chapter</a>' in html


class TestPdfLinks(unittest.TestCase):
    def test_pdf_annotations(self):
        try:
            import reportlab  # noqa: F401
            import pdfplumber  # noqa: F401
        except ImportError:
            self.skipTest("reportlab and pdfplumber are required")
        with tempfile.TemporaryDirectory() as tmp:
            test_pdf_uri_and_internal_citation_preserve_targets(Path(tmp))

    def test_duplicate_bookmarks_are_kept_but_marked_weak(self):
        try:
            from reportlab.pdfgen import canvas
            from pypdf import PdfReader, PdfWriter
            import pdfplumber  # noqa: F401
        except ImportError:
            self.skipTest("reportlab, pypdf and pdfplumber are required")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            doc = canvas.Canvas(str(path / 'plain.pdf'))
            for number in range(2):
                doc.drawString(72, 700, f'Policy Rationale page {number + 1}')
                doc.showPage()
            doc.save()
            writer = PdfWriter()
            writer.append(PdfReader(path / 'plain.pdf'))
            writer.add_outline_item('Policy Rationale', 0)
            writer.add_outline_item('Policy Rationale', 1)
            writer.write(path / 'bookmarks.pdf')
            result = subprocess.run([sys.executable, str(SCRIPTS / 'convert_pdf.py'), 'plan',
                                     str(path / 'bookmarks.pdf'), '--work', str(path / 'work')],
                                    capture_output=True, text=True, check=True)
            plan = json.loads(result.stdout)
            self.assertEqual(plan['structure'], 'weak')
            self.assertEqual(plan['topics_found'], 2)
            self.assertTrue(any('Duplicate' in flag for flag in plan['quality_flags']))
            self.assertTrue(Path(plan['topics_file']).exists())


if __name__ == "__main__":
    unittest.main()
