# SPDX-License-Identifier: AGPL-3.0-only
"""All slide packages, PDFs and wheel fixtures are made in temporary directories."""
import html
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "examples"))
from test_materials import fixture
from demo import make_pdf
from read import make_reader, slides
import install


def embedded(path):
    data = path.read_text(encoding="utf-8")
    return json.loads(re.search(r'<script id="book" type="application/json">(.*?)</script>',
                                data, flags=re.DOTALL).group(1))


class ReadingCopyTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.deck = fixture(self.tmp / "private name.pptx", "Example title")
        self.out = self.tmp / "export"

    def test_no_office_no_network_no_source_names(self):
        with patch("subprocess.Popen", side_effect=AssertionError("Office was started")), \
                patch("socket.socket.connect", side_effect=AssertionError("Network access")):
            page, size = make_reader([self.deck], self.out)
        self.assertEqual(size, 2)
        self.assertEqual(embedded(page), [[1, 1, "Example title"], [1, 1, "Value 42"]])
        for part in ("Teacher note", "private name.pptx", "notesSlide1", "image1.png"):
            self.assertNotIn(part, page.read_text(encoding="utf-8"))

    def test_extracting_twice_keeps_both_copies(self):
        first, _ = make_reader([self.deck], self.out)
        second, _ = make_reader([self.deck], self.out)
        self.assertNotEqual(first, second)
        self.assertEqual(first.read_bytes(), second.read_bytes())

    def test_user_text_never_appears_as_html(self):
        value = 'Words </script> <span> & 引用'
        deck = fixture(self.tmp / "sample.pptx", html.escape(value))
        page, _ = make_reader([deck], self.out)
        self.assertNotIn(value, page.read_text(encoding="utf-8"))
        self.assertEqual(embedded(page)[0][2], value)

    def test_hidden_slide_and_shape(self):
        with zipfile.ZipFile(self.deck) as archive:
            parts = {key: archive.read(key) for key in archive.namelist()}
        key = "ppt/slides/slide1.xml"
        for target, original, replacement, expected in (
            ("hidden.pptx", b"<p:sld ", b'<p:sld show="0" ', []),
            ("shape.pptx", b'<p:cNvPr id="2"', b'<p:cNvPr hidden="1" id="2"', [(1, "Value 42")]),
        ):
            path = self.tmp / target
            with zipfile.ZipFile(path, "w") as archive:
                for name, data in parts.items():
                    archive.writestr(name, data.replace(original, replacement) if name == key else data)
            self.assertEqual(list(slides(path)), expected)

    def test_slide_order_uses_relationships_not_member_names(self):
        with zipfile.ZipFile(self.deck) as archive:
            parts = {key: archive.read(key) for key in archive.namelist()}
        manifest = "ppt/presentation.xml"
        rels = "ppt/_rels/presentation.xml.rels"
        parts[manifest] = parts[manifest].replace(
            b"<p:sldIdLst>", b'<p:sldIdLst><p:sldId id="999" r:id="r2"/>')
        parts[rels] = parts[rels].replace(
            b"</Relationships>",
            b'<Relationship Id="r2" Type="urn:test/slide" Target="/ppt/slides/slide2.xml"/></Relationships>')
        parts["ppt/slides/slide2.xml"] = parts["ppt/slides/slide1.xml"].replace(
            b"Example title", b"Shown first")
        path = self.tmp / "reordered.pptx"
        with zipfile.ZipFile(path, "w") as archive:
            for name, data in parts.items():
                archive.writestr(name, data)
        self.assertEqual(list(slides(path))[::2], [(1, "Shown first"), (2, "Example title")])

    def test_multiple_sources_and_pdf_page_numbers(self):
        pdf = self.tmp / "not-shared.pdf"
        make_pdf(pdf)
        page, _ = make_reader([self.deck, pdf], self.out)
        rows = embedded(page)
        result = [r[:2] for r in rows if "droplets" in r[2]]
        self.assertEqual(result, [[2, 2]])
        self.assertNotIn("not-shared.pdf", page.read_text(encoding="utf-8"))

    def test_invalid_input_never_leaves_an_incomplete_export(self):
        with self.assertRaises(ValueError):
            make_reader([self.deck, self.tmp / "unsupported.doc"], self.out)
        self.assertFalse(self.out.exists())

    def test_offline_install_rejects_changed_or_extra_wheels(self):
        filename = self.tmp / "sample.whl"
        filename.write_bytes(b"fixture")
        check = self.tmp / "checksums.json"
        with patch.object(install, "WHEELS", self.tmp), patch.object(install, "MANIFEST", check):
            check.write_text(json.dumps(install.inventory()), encoding="utf-8")
            install.verify_offline()
            filename.write_bytes(b"changed")
            with self.assertRaises(SystemExit):
                install.verify_offline()
            filename.write_bytes(b"fixture")
            (self.tmp / "unknown.whl").write_bytes(b"extra")
            with self.assertRaises(SystemExit):
                install.verify_offline()


if __name__ == "__main__":
    unittest.main()
