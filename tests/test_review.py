# SPDX-License-Identifier: AGPL-3.0-only
import hashlib
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
import pymupdf as fitz
from ai_package import build_ai_package, validate_package
from book_review import ReviewService, PartialRecognizer, parse_selected_pages, read_records, read_state, effective_records
from book_structure import derive_navigation, apply_overrides, element_fingerprint
from pipeline import BookProcessor, ProcessOptions, CancelledError


def fixture(root):
    source = root / "source.pdf"
    document = fitz.open()
    for number in (1, 2):
        document.new_page(width=400, height=600).insert_text((40, 80), f"Chapter {number}")
    document.save(source)
    document.close()
    result = BookProcessor().process(source, root / "books", ProcessOptions(run_mineru=False, paddle_fallback=False))
    job = result.output_dir
    export = job / "mineru" / "export"
    export.mkdir(parents=True)
    middle = {"schema": "docvortex.middle", "pages": [
        {"page_idx": 0, "blocks": [{"type": "paragraph_title", "index": 0, "level": 2, "bbox": [.1,.1,.8,.2], "content": [{"type":"text","content":"第1章 Test"}]},
                                  {"type": "code", "index": 1, "bbox": [.1,.3,.8,.5], "content": [{"type":"text","content":"Original"}]}]},
        {"page_idx": 1, "blocks": [{"type": "page_number", "index": 0, "bbox": [.4,.8,.5,.9], "content": [{"type":"text","content":"17"}]}]}]}
    middle_path = export / "middle_json.json"
    middle_path.write_text(json.dumps(middle, ensure_ascii=False), encoding="utf-8")
    manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
    build_ai_package(job / manifest["source"]["archived_path"], middle_path, export, job / "ai_package", manifest["source"]["sha256"])
    return result.manifest_path


class ReviewTest(unittest.TestCase):
    def test_changed_layout_does_not_receive_stale_override(self):
        original = {"id":"A","page":1,"type":"text","text":"old","bbox_normalized":[0,0,.5,.5]}
        state = {"elements":{"A":{"text":"correction"}}, "element_fingerprints":{"A":element_fingerprint(original)}}
        changed = dict(original, text="different block", bbox_normalized=[.5,.5,1,1])
        result = apply_overrides([changed], state)[0]
        self.assertEqual("different block", result["text"])
        self.assertEqual("stale_override_ignored", result["review_status"])

    def test_navigation_is_conservative_and_preserves_original(self):
        records = [
            {"id":"A","page":1,"order":1,"type":"paragraph_title","text":"第1章 A","source_block":{}},
            {"id":"B","page":1,"order":2,"type":"paragraph_title","text":"1.1 B","source_block":{}},
            {"id":"C","page":1,"order":3,"type":"table","source_block":{"content":[{"type":"table_caption","bbox":[0,0,.1,.1],"content":"Table1"}]}},
            {"id":"D","page":2,"order":1,"type":"table","source_block":{"content":[{"continues_prev":True}]}},
            {"id":"E","page":2,"order":2,"type":"page_number","text":"1"},
            {"id":"F","page":2,"order":3,"type":"page_number","text":"2"},
            {"id":"G","page":3,"order":1,"type":"paragraph_title","text":"第2章目录 / 25"},
        ]
        original = json.dumps(records)
        result = derive_navigation(records, 3)
        self.assertEqual(original, json.dumps(records))
        nodes = result["chapters"]["nodes"]
        self.assertEqual(["A", "B"], [n["element_id"] for n in nodes])
        self.assertEqual("H-A", nodes[1]["parent_id"])
        self.assertEqual("ambiguous", result["page_map"][1]["status"])
        self.assertIsNone(result["page_map"][2]["printed_label"])
        relation = next(r for r in result["relations"] if r["kind"] == "cross_page_continuation")
        self.assertEqual(["C"], relation["candidate_ids"])
        self.assertEqual("candidate", relation["status"])

    def test_save_undo_and_rebuild_preserve_raw_elements(self):
        with tempfile.TemporaryDirectory() as temp:
            manifest = fixture(Path(temp))
            job = manifest.parent
            raw = (job / "ai_package" / "elements.jsonl").read_bytes()
            service = ReviewService()
            service.save(manifest, "P0001-E0002", {"type":"text", "text":"Corrected"})
            self.assertEqual(raw, (job / "ai_package" / "elements.jsonl").read_bytes())
            effective = effective_records(read_records(job / "ai_package"), read_state(job))
            self.assertEqual("text", effective[1]["type"])
            self.assertEqual("code", effective[1]["original_values"]["type"])
            service.save(manifest, None, {"label":"xiv"}, printed_page=1)
            self.assertIn("印刷页 xiv", (job / "ai_package" / "navigation" / "contents.md").read_text(encoding="utf-8"))
            service.undo(manifest)
            self.assertEqual({}, read_state(job)["printed_pages"])
            service.undo(manifest)
            self.assertEqual({}, read_state(job)["elements"])
            with self.assertRaisesRegex(ValueError, "没有可撤销"):
                service.undo(manifest)
            self.assertTrue(validate_package(job / "ai_package")["passed"])

    def test_package_regeneration_keeps_overrides(self):
        with tempfile.TemporaryDirectory() as temp:
            manifest = fixture(Path(temp))
            ReviewService().save(manifest, "P0001-E0002", {"type":"text"})
            BookProcessor().prepare_ai_package(manifest)
            effective = [json.loads(line) for line in
                (manifest.parent / "ai_package" / "review" / "elements_effective.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual("text", effective[1]["type"])
            self.assertEqual("code", read_records(manifest.parent / "ai_package")[1]["type"])

    def test_invalid_overlay_and_page_requests_are_rejected(self):
        self.assertEqual([1,2,3,5], parse_selected_pages("1-3，5", 10))
        for invalid in ["0", "11", "4-2", "1-21", "1;2", "", "-1"]:
            with self.assertRaises(ValueError):
                parse_selected_pages(invalid, 30 if invalid == "1-21" else 10)
        with tempfile.TemporaryDirectory() as temp:
            manifest = fixture(Path(temp))
            service = ReviewService()
            with self.assertRaises(ValueError):
                service.save(manifest, "P0001-E0002", {"crop_path":"../../outside"})
            with self.assertRaises(ValueError):
                service.save(manifest, None, {"label":"1"}, printed_page=99)

    def test_partial_recognition_is_isolated_and_offline(self):
        with tempfile.TemporaryDirectory() as temp:
            manifest = fixture(Path(temp))
            raw = (manifest.parent / "ai_package" / "elements.jsonl").read_bytes()
            fake = mock.Mock(returncode=0)
            fake.poll.return_value = 0
            def launch(command, **kwargs):
                self.assertIn("--pages", command)
                self.assertEqual("2", command[command.index("--pages")+1])
                self.assertNotIn("--remote", command)
                self.assertEqual("1", kwargs["env"]["HF_HUB_OFFLINE"])
                target = Path(command[command.index("-o")+1])
                with zipfile.ZipFile(target, "w") as archive:
                    archive.writestr("middle_json.json", json.dumps({"schema":"docvortex.middle","pages":[{"page_idx":1,"blocks":[]}]}))
                return fake
            with mock.patch("book_review.subprocess.Popen", side_effect=launch):
                run = PartialRecognizer().run(manifest, "2")
            self.assertEqual(raw, (manifest.parent / "ai_package" / "elements.jsonl").read_bytes())
            metadata = json.loads((run / "run.json").read_text(encoding="utf-8"))
            self.assertEqual("candidate_ready", metadata["status"])
            self.assertEqual(2, metadata["page_mapping"][0]["source_pdf_page"])

    def test_partial_cancel_keeps_original_and_records_cancelled_state(self):
        with tempfile.TemporaryDirectory() as temp:
            manifest = fixture(Path(temp))
            recognizer = PartialRecognizer()
            recognizer.cancel()
            with self.assertRaises(CancelledError):
                recognizer.run(manifest, "1")
            state_file = next((manifest.parent / "review" / "reruns").glob("*/run.json"))
            self.assertEqual("cancelled", json.loads(state_file.read_text(encoding="utf-8"))["status"])

    def test_region_rerun_preserves_input_crop_and_coordinate_scope(self):
        with tempfile.TemporaryDirectory() as temp:
            manifest = fixture(Path(temp))
            fake = mock.Mock(returncode=0)
            fake.poll.return_value = 0
            def launch(command, **kwargs):
                self.assertNotIn("--pages", command)
                self.assertEqual("input_crop.png", Path(command[command.index("parse") + 1]).name)
                target = Path(command[command.index("-o")+1])
                with zipfile.ZipFile(target, "w") as archive:
                    archive.writestr("middle_json.json", json.dumps({"schema":"docvortex.middle","pages":[{"page_idx":0,"blocks":[]}]}))
                return fake
            with mock.patch("book_review.subprocess.Popen", side_effect=launch):
                run = PartialRecognizer().run(manifest, "1", "P0001-E0002")
            metadata = json.loads((run / "run.json").read_text(encoding="utf-8"))
            self.assertTrue((run / "input_crop.png").exists())
            self.assertEqual("element_crop", metadata["scope"])
            self.assertIn("不是原页坐标", metadata["note"])
            self.assertTrue(metadata["original_element_fingerprint"])


if __name__ == "__main__":
    unittest.main()
