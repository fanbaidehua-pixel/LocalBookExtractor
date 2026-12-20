# SPDX-License-Identifier: AGPL-3.0-only
import tempfile
import unittest
import json
from unittest import mock
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import pymupdf as fitz
import pipeline
from ai_package import build_ai_package, validate_package, _commit_output, _annotation_label_rect
from pipeline import BookProcessor, ProcessOptions, _parse_mineru_progress
from visualizer import binary_treemap, load_book_map


class PipelineTest(unittest.TestCase):
    def test_annotation_labels_at_all_page_edges_are_nonempty(self):
        page = fitz.Rect(0,0,300,300)
        for rect in (fitz.Rect(0,0,30,30),fitz.Rect(299,0,300,20),fitz.Rect(299,299,300,300),fitz.Rect(0,299,30,300)):
            label = _annotation_label_rect(page,rect)
            self.assertIsNotNone(label)
            self.assertFalse(label.is_empty)
            self.assertTrue(page.contains(label))
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pdf = root/'top-edge.pdf'
            with fitz.open() as document:
                document.new_page(width=300,height=300)
                document.save(pdf)
            middle = root/'middle.json'
            middle.write_text(json.dumps({'schema':'docvortex.middle','pages':[{'page_idx':0,'blocks':[
                {'type':'image','bbox':[0,0,0.3,0.3],'content':[]},
                {'type':'equation','bbox':[0.99,0,1,0.3],'content':[{'type':'text','content':'x=1'}]}
            ]}]}),encoding='utf-8')
            index = build_ai_package(pdf,middle,root,root/'package',pipeline._sha256(pdf))
            self.assertEqual(index['element_count'],2)
            self.assertTrue(validate_package(root/'package')['passed'])
            with fitz.open(root/'package/annotated_layout.pdf') as annotated:
                self.assertIn('P0001-E0001',annotated[0].get_text())
                self.assertIn('P0001-E0002',annotated[0].get_text())

    def test_book_map_layout_fills_rectangle(self):
        items = [("text", 6.0), ("image", 3.0), ("table", 1.0)]
        layout = binary_treemap(items, (0, 0, 100, 50))
        area = sum(rect[2] * rect[3] for _, rect in layout)
        self.assertAlmostEqual(5000, area, places=5)
        self.assertEqual({"text", "image", "table"}, {item for item, _ in layout})

    def test_book_map_reads_existing_manifest_before_ai_package(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pdf = root / "visual.pdf"
            doc = fitz.open()
            doc.new_page().insert_text((72, 100), "Visual map text")
            doc.save(pdf)
            doc.close()
            result = BookProcessor().process(
                pdf, root / "out", ProcessOptions(run_mineru=False, paddle_fallback=False)
            )
            title, elements = load_book_map(result.manifest_path)
            self.assertEqual("visual", title)
            self.assertTrue(any(element.kind == "text" for element in elements))
            self.assertTrue(any("Visual map text" in element.text for element in elements))

    def test_mineru_log_progress_is_human_readable(self):
        state = {}
        message, progress = _parse_mineru_progress(
            "Hybrid processing window 6/8: pages 321-384/489 (64 pages)", state
        )
        self.assertIn("第 6/8 批", message)
        self.assertIn("321–384/489", message)
        message, stage_progress = _parse_mineru_progress(
            "Layout Predict:  53%|█████▎    | 34/64", state
        )
        self.assertIn("版面分析 53%", message)
        self.assertGreater(stage_progress, progress)

    def test_ai_package_crops_and_labels_elements(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pdf = root / "book.pdf"
            doc = fitz.open()
            page = doc.new_page(width=400, height=600)
            page.insert_text((40, 80), "Knowledge point")
            page.draw_rect(fitz.Rect(40, 160, 240, 300), color=(0, 0, 0))
            doc.save(pdf)
            doc.close()
            export = root / "export"
            export.mkdir()
            middle = {
                "schema": "docvortex.middle",
                "schema_version": "2.0",
                "pages": [{
                    "page_idx": 0,
                    "blocks": [
                        {"type": "text", "index": 0, "bbox": [0.08, 0.08, 0.70, 0.17], "content": [{"type": "text", "content": "Knowledge point"}]},
                        {"type": "table", "index": 1, "bbox": [0.10, 0.25, 0.60, 0.50], "content": [{"type": "table_body", "index": 1, "bbox": [0.10, 0.25, 0.60, 0.50], "content": "<table><tr><td>A</td></tr></table>"}]},
                    ],
                }],
            }
            middle_path = export / "middle_json.json"
            middle_path.write_text(json.dumps(middle, ensure_ascii=False), encoding="utf-8")
            output = root / "ai_package"
            updates = []

            index = build_ai_package(
                pdf, middle_path, export, output, "abc123",
                progress_callback=lambda message, progress: updates.append((message, progress)),
            )
            records = [json.loads(line) for line in (output / "elements.jsonl").read_text(encoding="utf-8").splitlines()]

            self.assertEqual(2, index["element_count"])
            self.assertEqual(["P0001-E0001", "P0001-E0002"], [record["id"] for record in records])
            self.assertTrue((output / records[0]["crop_path"]).is_file())
            self.assertTrue((output / records[1]["crop_path"]).is_file())
            self.assertTrue((output / "annotated_layout.pdf").is_file())
            self.assertTrue(index["storage_policy"]["text_block_crops"])
            self.assertTrue(index["storage_audit"]["within_budget"])
            self.assertTrue(any("裁切第 1/1 页" in message for message, _ in updates))
            self.assertTrue(any(progress >= 0.998 for _, progress in updates))
            self.assertIn("Knowledge point", (output / "pages" / "page_0001.md").read_text(encoding="utf-8"))
            self.assertTrue(validate_package(output)["passed"])
            self.assertTrue((output / "source" / "original.pdf").is_file())
            self.assertEqual(middle["pages"][0]["blocks"][0], records[0]["source_block"])
            # A portable package must still work with its external export removed.
            export.rename(root / "removed_export")
            self.assertTrue(validate_package(output)["passed"])
            (output / records[0]["crop_path"]).unlink()
            self.assertFalse(validate_package(output)["passed"])

    def test_package_commit_retries_directory_lock_and_rolls_back(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            old = root / "package"
            old.mkdir()
            (old / "old.txt").write_text("old")
            staging = root / "staging"
            staging.mkdir()
            real_replace = pipeline.os.replace
            failures = 0
            def transient(source, target):
                nonlocal failures
                if Path(source) == staging and failures < 2:
                    failures += 1
                    raise PermissionError("busy")
                return real_replace(source, target)
            with mock.patch("ai_package.os.replace", side_effect=transient), mock.patch("ai_package.time.sleep"):
                _commit_output(staging, old)
            self.assertEqual(2, failures)
            self.assertTrue(old.is_dir())
            self.assertTrue(any(root.glob("package.previous_*")))

    def test_job_lock_blocks_another_writer(self):
        if sys.platform != "win32":
            self.skipTest("Windows locking test")
        import msvcrt
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            lock = root / ".job.lock"
            lock.write_bytes(b"0")
            (root / "manifest.json").write_text("{}")
            with lock.open("r+b") as stream:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                try:
                    with self.assertRaisesRegex(RuntimeError, "另一个窗口"):
                        BookProcessor().prepare_ai_package(root / "manifest.json")
                finally:
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)

    def test_progress_never_moves_backwards(self):
        values = []
        processor = BookProcessor(lambda message, value: values.append(value))
        for value in [0.75, 0.90, 0.80, 1.0]:
            processor._report("test", value)
        self.assertEqual([0.75, 0.90, 0.90, 1.0], values)

    def test_cancel_after_mineru_is_not_swallowed_as_package_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            mineru = root / "mineru"
            mineru.mkdir()
            (root / "logs").mkdir()
            export = mineru / "export"
            export.mkdir()
            (export / "middle_json.json").write_text("{}")
            fake_process = mock.Mock(returncode=0)
            fake_process.poll.return_value = 0
            processor = BookProcessor()
            manifest = {"engines": {}, "source": {"sha256": "x"}, "warnings": []}
            with mock.patch("pipeline.engine_available", return_value=True), \
                 mock.patch("pipeline.subprocess.Popen", return_value=fake_process), \
                 mock.patch.object(processor, "_extract_mineru_zip", return_value=export), \
                 mock.patch("pipeline.build_ai_package", side_effect=pipeline.CancelledError("cancel")):
                with self.assertRaises(pipeline.CancelledError):
                    processor._run_mineru(root / "test.pdf", mineru, ProcessOptions(offline_only=False), manifest)
            self.assertNotEqual("failed", manifest.get("ai_package", {}).get("status"))

    def test_failed_package_commit_restores_old_output(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            old = root / "package"
            old.mkdir()
            (old / "old.txt").write_text("keep")
            staging = root / "staging"
            staging.mkdir()
            real_replace = pipeline.os.replace
            def permanent(source, target):
                if Path(source) == staging:
                    raise PermissionError("busy")
                return real_replace(source, target)
            with mock.patch("ai_package.os.replace", side_effect=permanent), mock.patch("ai_package.time.sleep"):
                with self.assertRaises(PermissionError):
                    _commit_output(staging, old)
            self.assertEqual("keep", (old / "old.txt").read_text())
            self.assertTrue(staging.is_dir())

    def test_cancelled_package_reuses_partial_crops_and_preserves_structure(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "book.pdf"
            doc = fitz.open()
            doc.new_page().insert_text((20, 50), "Test")
            doc.save(source)
            doc.close()
            export = root / "export"
            export.mkdir()
            block = {"type": "text", "index": 7, "continues_prev": True, "bbox": [0.01, 0.01, 0.9, 0.9],
                     "content": [{"type": "equation_inline", "content": "x^2"}]}
            middle = export / "middle_json.json"
            middle.write_text(json.dumps({"schema": "docvortex.middle", "pages": [{"page_idx": 0, "blocks": [block]}]}))
            output = root / "ai_package"
            cancelled = False
            def report(message, progress):
                nonlocal cancelled
                if "裁切第" in message:
                    cancelled = True
            def check():
                if cancelled:
                    raise pipeline.CancelledError("cancel")
            with self.assertRaises(pipeline.CancelledError):
                build_ai_package(source, middle, export, output, "test", progress_callback=report, cancel_check=check)
            partial = root / ".ai_package.building" / "crops" / "text" / "P0001-E0001.png"
            timestamp = partial.stat().st_mtime_ns
            self.assertFalse(output.exists())
            build_ai_package(source, middle, export, output, "test")
            self.assertEqual(timestamp, (output / "crops" / "text" / partial.name).stat().st_mtime_ns)
            record = json.loads((output / "elements.jsonl").read_text())
            self.assertEqual(block, record["source_block"])
            self.assertTrue(record["continues_prev"])
            self.assertTrue(validate_package(output)["passed"])

    def test_atomic_manifest_write_retries_transient_windows_lock(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "manifest.json"
            real_replace = pipeline.os.replace
            attempts = 0

            def transient_replace(source, destination):
                nonlocal attempts
                attempts += 1
                if attempts < 3:
                    raise PermissionError(5, "Access is denied")
                return real_replace(source, destination)

            with mock.patch.object(pipeline.os, "replace", side_effect=transient_replace):
                pipeline._atomic_json(target, {"status": "processing"})

            self.assertEqual(3, attempts)
            self.assertEqual("processing", json.loads(target.read_text(encoding="utf-8"))["status"])
            self.assertEqual([], list(Path(temp).glob("*.tmp")))

    def test_native_pdf_round_trip(self):
        with tempfile.TemporaryDirectory() as temp:
            temp_path = Path(temp)
            pdf = temp_path / "sample.pdf"
            doc = fitz.open()
            page = doc.new_page(width=595, height=842)
            page.insert_text((72, 100), "Local Book Extractor Test 20261005")
            doc.save(pdf)
            doc.close()
            result = BookProcessor().process(pdf, temp_path / "out", ProcessOptions(run_mineru=False, paddle_fallback=False))
            manifest = result.manifest_path.read_text(encoding="utf-8")
            text = (result.output_dir / "text" / "book.txt").read_text(encoding="utf-8")
            self.assertIn("Local Book Extractor Test", text)
            self.assertIn('"status": "completed"', manifest)
            self.assertTrue((result.output_dir / "pages" / "page_0001.png").is_file())

    def test_resume_skips_valid_pages_and_rebuilds_missing_page(self):
        with tempfile.TemporaryDirectory() as temp:
            temp_path = Path(temp)
            pdf = temp_path / "three-pages.pdf"
            doc = fitz.open()
            for page_no in range(1, 4):
                page = doc.new_page(width=595, height=842)
                page.insert_text((72, 100), f"Checkpoint page {page_no}")
            doc.save(pdf)
            doc.close()

            options = ProcessOptions(run_mineru=False, paddle_fallback=False)
            result = BookProcessor().process(pdf, temp_path / "out", options)
            manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
            manifest["status"] = "cancelled"
            manifest["pages"] = [record for record in manifest["pages"] if record["page"] != 3]
            result.manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            (result.output_dir / "pages" / "page_0003.png").unlink()
            first_page_mtime = (result.output_dir / "pages" / "page_0001.png").stat().st_mtime_ns

            resumed = BookProcessor().resume(result.manifest_path)
            resumed_manifest = json.loads(resumed.manifest_path.read_text(encoding="utf-8"))
            rebuilt_text = (resumed.output_dir / "text" / "book.txt").read_text(encoding="utf-8")

            self.assertEqual("completed", resumed.status)
            self.assertEqual(1, resumed_manifest["resume_count"])
            self.assertEqual([1, 2, 3], [record["page"] for record in resumed_manifest["pages"]])
            self.assertEqual(first_page_mtime, (resumed.output_dir / "pages" / "page_0001.png").stat().st_mtime_ns)
            self.assertTrue((resumed.output_dir / "pages" / "page_0003.png").is_file())
            self.assertIn("Checkpoint page 3", rebuilt_text)

    def test_resume_rejects_changed_archived_pdf(self):
        with tempfile.TemporaryDirectory() as temp:
            temp_path = Path(temp)
            pdf = temp_path / "original.pdf"
            doc = fitz.open()
            doc.new_page().insert_text((72, 100), "Original content")
            doc.save(pdf)
            doc.close()
            result = BookProcessor().process(
                pdf, temp_path / "out", ProcessOptions(run_mineru=False, paddle_fallback=False)
            )
            manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
            manifest["status"] = "cancelled"
            result.manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            archived_pdf = result.output_dir / manifest["source"]["archived_path"]
            archived_pdf.write_bytes(archived_pdf.read_bytes() + b"changed")

            with self.assertRaisesRegex(ValueError, "SHA-256"):
                BookProcessor().resume(result.manifest_path)


if __name__ == "__main__":
    unittest.main()
