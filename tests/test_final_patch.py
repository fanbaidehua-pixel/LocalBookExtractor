# SPDX-License-Identifier: AGPL-3.0-only
"""Release regressions. All sources, quotes and OCR outputs are synthetic."""
from __future__ import annotations

import csv
import gc
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import tkinter as tk
import unittest
from unittest.mock import Mock, patch
import zipfile

import pymupdf as fitz

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "app")]
from advanced_search import Conditions, search
from ai_package import build_ai_package, validate_package
from book_review import ReviewService, read_state
from material_collection import CollectionProcessor, validate_collection, validate_source
from material_search import Entry, SearchIndex
from pipeline import BookProcessor, CancelledError, ProcessOptions, _sha256
from presentation_package import PresentationProcessor
from read import slides
from record_io import json_rows, spreadsheet_cell
from review_commit import FILES
from review_window import ReviewWindow
from search_window import SearchWindow, source_choices
from test_materials import PNG, fixture, fake_render
from visualizer import load_book_map


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def native():
    return ProcessOptions(dpi=80, extract_tables=False, run_mineru=False,
                          paddle_fallback=False, native_package=True)


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.service = ReviewService()

    def pdf(self, *words):
        name = self.root / "sample.pdf"
        with fitz.open() as doc:
            for word in words:
                page = doc.new_page(width=240, height=160)
                if word:
                    page.insert_text((16, 40), word, fontsize=10)
            doc.save(name)
        return name

    def process(self, *words):
        return BookProcessor().process(self.pdf(*words), self.root / "jobs", native())

    def window(self, job):
        gc.collect()
        self.addCleanup(gc.collect)
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        view = ReviewWindow(root, job.manifest_path)
        self.addCleanup(view.destroy)
        view.withdraw()
        end = time.monotonic() + 5
        while time.monotonic() < end and not view.selected:
            root.update()
            time.sleep(0.01)
        self.assertIsNotNone(view.selected)
        return view


class ReviewIntegrity(Case):
    def test_empty_last_page_clears_edit_target(self):
        job = self.process("first", "")
        view = self.window(job)
        view.issue_tree.selection_set("0")
        view.update()
        self.assertEqual(view.page_var.get(), "2")
        self.assertIsNone(view.selected)
        self.assertEqual(view.editor.get("1.0", "end-1c"), "")
        self.assertTrue(view.save_button.instate(["disabled"]))
        self.assertIsNotNone(view.page_image_size)
        view.editor.insert("1.0", "must not apply to page one")
        with patch.object(view, "_background") as submit:
            view._save_element()
            submit.assert_not_called()
        self.assertFalse(read_state(job.output_dir)["elements"])

    def test_original_and_edited_fingerprints(self):
        job = self.process("before")
        view = self.window(job)
        with patch.object(view, "_background") as submit:
            view._save_element()
        save_from_old_window = submit.call_args.args[0]
        self.service.save(job.manifest_path, "P0001-E0001", {"text": "newer change"})
        with self.assertRaisesRegex(ValueError, "已变化"):
            save_from_old_window()
        self.service.undo(job.manifest_path)
        package = job.output_dir / "ai_package"
        middle = read(package / "metadata/middle_json.json")
        middle["pages"][0]["blocks"][0].update(content="different", bbox=[.1, .6, .9, .8])
        path = self.root / "new.json"
        path.write_text(json.dumps(middle), encoding="utf-8")
        source = job.output_dir / "source/original.pdf"
        build_ai_package(source, path, self.root, package, _sha256(source), crop_text_blocks=False)
        with self.assertRaisesRegex(ValueError, "已变化"):
            save_from_old_window()
        self.assertFalse(read_state(job.output_dir)["elements"])

    def test_corrupt_view_is_rejected_before_merging(self):
        job = self.process("one", "two")
        self.service.save(job.manifest_path, "P0001-E0001", {"text": "fixed"})
        package = job.output_dir / "ai_package"
        effective = package / "review/elements_effective.jsonl"
        rows = list(json_rows(effective))
        for altered in ([], [rows[0]], [rows[0], rows[0]], [dict(rows[0], page=2), rows[1]],
                        [dict(rows[0], text="unrecorded"), rows[1]]):
            with self.subTest(size=len(altered)):
                effective.write_text("".join(json.dumps(r) + "\n" for r in altered), encoding="utf-8")
                self.assertFalse(validate_package(package)["passed"])
                with self.assertRaises(ValueError):
                    validate_source(package)
                loaded = SearchIndex.load([job.manifest_path])
                self.assertFalse(loaded.entries)
                self.assertTrue(loaded.warnings)
        self.service.refresh(job.manifest_path)
        self.assertTrue(validate_package(package)["passed"])

    def test_failed_save_rolls_back_state_and_navigation(self):
        job = self.process("unmodified")
        self.service.refresh(job.manifest_path)
        def snapshot():
            return {key: (job.output_dir / key).read_bytes() for key in FILES}
        prior = snapshot()
        with patch("book_review.write_navigation", side_effect=OSError("simulated lock")):
            with self.assertRaises(OSError):
                self.service.save(job.manifest_path, "P0001-E0001", {"text": "draft"})
        self.assertEqual(snapshot(), prior)
        replace = os.replace
        def fail_late(src, dst):
            if Path(dst) == job.output_dir / "review/overrides.json":
                raise PermissionError("last replace failed")
            return replace(src, dst)
        with patch("review_commit.os.replace", side_effect=fail_late):
            with self.assertRaises(PermissionError):
                self.service.save(job.manifest_path, "P0001-E0001", {"text": "draft"})
        self.assertEqual(snapshot(), prior)
        self.assertFalse((job.output_dir / ".review-pending").exists())

    def test_interrupted_rollback_recovers_under_next_lock(self):
        job = self.process("retained")
        self.service.refresh(job.manifest_path)
        replace = os.replace
        def interrupted(src, dst):
            if Path(dst) == job.output_dir / "review/overrides.json" or Path(src).name == "restore.tmp":
                raise PermissionError("locked during rollback")
            return replace(src, dst)
        with patch("review_commit.os.replace", side_effect=interrupted):
            with self.assertRaises(PermissionError):
                self.service.save(job.manifest_path, "P0001-E0001", {"text": "discard"})
        self.assertTrue((job.output_dir / ".review-pending").exists())
        self.assertTrue(SearchIndex.load([job.manifest_path]).warnings)
        self.service.refresh(job.manifest_path)
        self.assertFalse((job.output_dir / ".review-pending").exists())
        self.assertEqual(SearchIndex.load([job.manifest_path]).entries[0].text.strip(), "retained")

    def test_corrected_rows_used_for_search_and_map(self):
        job = self.process("oldviolet")
        self.service.save(job.manifest_path, "P0001-E0001", {"text": "newviolet"})
        index = SearchIndex.load([job.manifest_path])
        self.assertFalse(index.search("oldviolet"))
        self.assertEqual(len(search(index, Conditions(required="newviolet", excluded="oldviolet"))), 1)
        self.assertEqual(load_book_map(job.manifest_path)[1][0].text, "newviolet")
        self.service.undo(job.manifest_path)
        self.assertEqual(len(SearchIndex.load([job.manifest_path]).search("oldviolet")), 1)

    def test_unicode_line_separators_are_not_jsonl_boundaries(self):
        job = self.process("replace")
        value = "part\u2028one\u2029end"
        self.service.save(job.manifest_path, "P0001-E0001", {"text": value})
        folder = CollectionProcessor().create(base=job.output_dir, output_root=self.root / "groups")
        self.assertTrue(validate_collection(folder)["passed"])
        self.assertEqual(SearchIndex.load([folder / "manifest.json"]).entries[0].text.strip(), value)


class Processing(Case):
    def test_new_job_excludes_other_writers(self):
        results = []
        def concurrent(message, _progress):
            if "正在保真提取第 2/" in message and not results:
                manifest = next(self.root.glob("jobs/*/manifest.json"))
                with self.assertRaisesRegex(RuntimeError, "另一个窗口"):
                    BookProcessor().resume(manifest)
                results.append(True)
        job = BookProcessor(concurrent).process(self.pdf("one", "two"), self.root / "jobs", native())
        self.assertEqual(results, [True])
        self.assertEqual(job.status, "completed")

    def test_rotation_keeps_content_inside_annotations(self):
        for rotation in (0, 90, 180, 270):
            with self.subTest(rotation=rotation):
                path = self.root / f"rot{rotation}.pdf"
                with fitz.open() as source:
                    page = source.new_page(width=240, height=180)
                    page.insert_text((20, 40), "Rotation UNIQ", fontsize=9)
                    page.set_rotation(rotation)
                    source.save(path)
                digest = _sha256(path)
                job = BookProcessor().process(path, self.root / "jobs", native())
                package = job.output_dir / "ai_package"
                rect = fitz.Rect(next(json_rows(package / "elements.jsonl"))["bbox_points"])
                with fitz.open(package / "annotated_layout.pdf") as annotated:
                    self.assertEqual(annotated[0].rotation, 0)
                    found = annotated[0].search_for("Rotation UNIQ")[0]
                    self.assertGreater((found & rect).get_area() / found.get_area(), .98)
                self.assertEqual(_sha256(path), digest)

    def test_resume_before_page_count(self):
        from task_assistant import preferred_task
        with patch.object(BookProcessor, "_execute_job", side_effect=RuntimeError("interrupted")):
            with self.assertRaises(RuntimeError):
                self.process("one", "two")
        manifest = next(self.root.glob("jobs/*/manifest.json"))
        self.assertEqual(preferred_task([manifest]), manifest)
        self.assertNotIn("page_count", read(manifest))
        self.assertEqual(BookProcessor().resume(manifest).page_count, 2)

    def test_page_checkpoints_avoid_full_manifest_rewrites(self):
        import pipeline
        sizes = []
        write = pipeline._atomic_json
        def record(path, obj):
            write(path, obj)
            if path.name == "manifest.json":
                sizes.append(path.stat().st_size)
        with patch("pipeline._atomic_json", side_effect=record):
            job = self.process(*(["example text"] * 16))
        self.assertLess(len(sizes), 8)
        self.assertEqual(len(list((job.output_dir / "quality/checkpoints").glob("page_*.json"))), 16)
        page = job.output_dir / "pages/page_0001.png"
        timestamp = page.stat().st_mtime_ns
        state = read(job.manifest_path)
        state.update(status="processing", pages=[])
        write(job.manifest_path, state)
        result = BookProcessor().resume(job.manifest_path)
        self.assertEqual(result.page_count, 16)
        self.assertEqual(len(read(job.manifest_path)["pages"]), 16)
        self.assertEqual(page.stat().st_mtime_ns, timestamp)

    def test_scan_reused_as_small_illustration_after_restart(self):
        path = self.root / "images.pdf"
        with fitz.open() as doc:
            first = doc.new_page(width=144, height=144)
            xref = first.insert_image(first.rect, stream=PNG)
            doc.new_page(width=144, height=144).insert_image(fitz.Rect(10, 10, 60, 60), xref=xref)
            doc.save(path)
        def interrupt(message, _value):
            if "正在保真提取第 2/" in message:
                raise CancelledError("stop")
        with self.assertRaises(CancelledError):
            BookProcessor(interrupt).process(path, self.root / "jobs", native())
        manifest = next(self.root.glob("jobs/*/manifest.json"))
        BookProcessor().resume(manifest)
        rows = read(manifest)["pages"]
        self.assertEqual(rows[0]["images"][0]["storage"], "page_image_reference")
        item = rows[1]["images"][0]
        actual = (manifest.parent / "document" / item["path"]).resolve()
        self.assertEqual(actual.parent, manifest.parent / "images")
        self.assertEqual(_sha256(actual), item["sha256"])

    def test_wrong_engine_indices_rejected_before_replacing_package(self):
        job = self.process("first", "second")
        package = job.output_dir / "ai_package"
        old = (package / "elements.jsonl").read_bytes()
        source = job.output_dir / "source/original.pdf"
        extra = self.root / "middle.json"
        for seq in ([0, 0, 1], [0, 1, 2], [0], [-1, 0], [False, 1], [0, None]):
            with self.subTest(seq=seq):
                pages = [{"page_idx": n, "blocks": [{"type": "text", "content": "replacement"}]} for n in seq]
                extra.write_text(json.dumps({"schema": "docvortex.middle", "pages": pages}), encoding="utf-8")
                with self.assertRaises(ValueError):
                    build_ai_package(source, extra, self.root, package, _sha256(source))
                self.assertEqual((package / "elements.jsonl").read_bytes(), old)

    def test_exit_zero_without_structure_uses_fallback(self):
        def fake_mineru(args, **kwargs):
            with zipfile.ZipFile(args[args.index("-o") + 1], "w") as z:
                z.writestr("markdown.md", "No structured output")
            return Mock(returncode=0, poll=lambda: 0)
        def fallback(source, target, options, manifest):
            target.mkdir(exist_ok=True)
            row = {"page_index": 0, "page_count": 1, "width": 240, "height": 160,
                   "parsing_res_list": [{"block_label": "text", "block_content": "fallback evidence",
                                         "block_bbox": [20, 20, 140, 40]}]}
            (target / "original_0_res.json").write_text(json.dumps(row), encoding="utf-8")
            manifest["engines"]["paddleocr"] = "completed"
        options = ProcessOptions(dpi=80, extract_tables=False, run_mineru=True, paddle_fallback=True)
        with (patch("pipeline.engine_available", return_value=True),
              patch("pipeline.mineru_missing_models", return_value=[]),
              patch("pipeline.subprocess.Popen", side_effect=fake_mineru),
              patch.object(BookProcessor, "_run_paddle", side_effect=fallback) as call):
            job = BookProcessor().process(self.pdf("test"), self.root / "jobs", options)
            call.assert_called_once()
        state = read(job.manifest_path)
        self.assertEqual(state["engines"]["mineru"], "invalid_output")
        self.assertEqual(state["ai_package"]["engine"], "paddleocr")
        self.assertTrue(validate_package(job.output_dir / "ai_package")["passed"])


class CollectionsAndSearch(Case):
    def test_candidate_must_validate_before_current_pointer_moves(self):
        import material_collection
        first, second = self.process("book one"), self.process("book two")
        processor = CollectionProcessor()
        root = processor.create(base=first.output_dir, output_root=self.root / "groups")
        live = (root / "package.json").read_bytes()
        validate = material_collection.validate_collection
        def incomplete(folder, pointer=None, cancel=None):
            if pointer is not None and pointer["revision"] == 2:
                (folder / pointer["elements"]).write_text("", encoding="utf-8")
            return validate(folder, pointer, cancel)
        with patch("material_collection.validate_collection", side_effect=incomplete):
            with self.assertRaises(ValueError):
                processor.append(root / "manifest.json", base=second.output_dir)
        self.assertEqual((root / "package.json").read_bytes(), live)
        self.assertEqual(validate_collection(root)["revision"], 1)
        self.assertEqual(len(SearchIndex.load([root / "manifest.json"]).search("one")), 1)
        CollectionProcessor().resume(root / "manifest.json")
        self.assertEqual(validate_collection(root)["revision"], 2)

    def test_interrupted_collection_keeps_options_and_respects_current_offline_preference(self):
        source = self.pdf("first")
        processor = CollectionProcessor()
        processor.run_mineru = processor.paddle_fallback = True
        processor.extract_tables = processor.offline_only = False
        with patch.object(processor, "_copy_file", side_effect=CancelledError("wait")):
            with self.assertRaises(CancelledError):
                processor.create(files=[source], output_root=self.root / "groups")
        manifest = next(self.root.glob("groups/*/manifest.json"))
        with patch.object(BookProcessor, "process", side_effect=CancelledError("pause")) as child:
            with self.assertRaises(CancelledError):
                CollectionProcessor().resume(manifest)
            options = child.call_args.args[-1]
        self.assertTrue(options.run_mineru and options.paddle_fallback and options.offline_only)
        self.assertFalse(options.extract_tables or options.native_package)

    def test_warnings_keep_source_and_page(self):
        first = self.process("example", "")
        root = CollectionProcessor().create(base=first.output_dir, output_root=self.root / "groups")
        idx = SearchIndex.load([root / "manifest.json"])
        self.assertTrue(any("BOOK001" in warning and "2 页" in warning for warning in idx.warnings))

    def test_numbers_are_content_only(self):
        index = SearchIndex.load([self.process("Oceanmist", "Seaside", "Unrelated").manifest_path])
        for term in ("1", "2", "0.06666", "oceanmist0.06"):
            self.assertFalse(index.search(term))
            self.assertFalse(search(index, Conditions(required=term)))
        from material_search import nested_text
        self.assertEqual(nested_text({"table_rows": [[42]], "bbox": [.123], "width": 11}), "42")

    def test_same_title_uses_unique_filter_keys(self):
        a, b = self.process("common first"), self.process("common second")
        index = SearchIndex.load([a.manifest_path, b.manifest_path])
        self.assertEqual(len({row.source for row in index.entries}), 1)
        labels = source_choices(index.entries)
        self.assertEqual(len(labels), 2)
        for label, key in labels.items():
            panel = Mock(_source_keys=labels, hits=index.search("common"))
            panel.source_var.get.return_value = label
            panel.kind_var.get.return_value = "文字"
            SearchWindow._filter(panel)
            self.assertEqual([hit.entry.source_key for hit in panel.filtered], [key])

    def test_dense_pages_reuse_evidence_and_keep_nearest_anchor(self):
        rows = [Entry(str(i), str(i), "test", "src", 1, i, "image" if i % 2 else "text",
                      "" if i % 2 else "needle", "", None, None, self.root) for i in range(320)]
        index = SearchIndex(rows)
        basic = index.search("needle")
        hits = search(index, Conditions(required="needle"))
        self.assertEqual([(h.entry.key, h.score) for h in hits], [(h.entry.key, h.score) for h in basic])
        self.assertIn("依据：318", next(h for h in hits if h.entry.key == "319").evidence)
        page = search(index, Conditions(required="needle", scope="page"))
        self.assertEqual(len(page), 320)
        self.assertEqual(len({id(hit.evidence) for hit in page}), 1)


class PresentationAndExport(Case):
    def slides(self, xml_edit):
        src = fixture(self.root / "source.pptx", "private example")
        with zipfile.ZipFile(src) as z:
            parts = {name: z.read(name) for name in z.namelist()}
        key = "ppt/slides/slide1.xml"
        parts[key] = xml_edit(parts[key].decode()).encode()
        modified = self.root / "sample.pptx"
        with zipfile.ZipFile(modified, "w") as z:
            for name, data in parts.items():
                z.writestr(name, data)
        with patch("presentation_package.render_presentation", side_effect=fake_render):
            job = PresentationProcessor().process(modified, self.root / "jobs")
        return modified, job

    def test_hidden_shape_and_group_inheritance(self):
        def edit(xml):
            return xml.replace("<p:sp>", '<p:grpSp><p:nvGrpSpPr><p:cNvPr id="8" hidden="1" name="Hidden"/>'
                               '<p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/><p:sp>').replace(
                               "</p:sp>", "</p:sp></p:grpSp>")
        source, job = self.slides(edit)
        rows = list(json_rows(job.output_dir / "ai_package/elements.jsonl"))
        self.assertTrue(rows[0]["hidden"])
        self.assertTrue(rows[1]["hidden"])
        self.assertFalse(rows[2]["hidden"])
        self.assertEqual(list(slides(source)), [(1, "Value 42")])
        source, job = self.slides(lambda x: x.replace('id="2"', 'hidden="true" id="2"'))
        self.assertTrue(next(json_rows(job.output_dir / "ai_package/elements.jsonl"))["hidden"])

    def test_presentation_preserves_order_and_distance(self):
        def repeat(xml):
            start, end = xml.index("<p:sp>"), xml.index("</p:sp>") + len("</p:sp>")
            block = xml[start:end].replace("private example", "other")
            return xml[:end] + "".join(block.replace('id="2"', f'id="{i}"') for i in range(5, 13)) + xml[end:]
        _, job = self.slides(repeat)
        rows = list(json_rows(job.output_dir / "ai_package/elements.jsonl"))
        self.assertEqual([r["order"] for r in rows], list(range(1, len(rows)+1)))
        for legacy in (False, True):
            if legacy:
                for row in rows:
                    row.pop("order")
                (job.output_dir / "ai_package/elements.jsonl").write_text(
                    "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
            hits = SearchIndex.load([job.manifest_path]).search("private")
            self.assertEqual(next(h for h in hits if h.entry.kind == "image").reason, "同页内容候选")

    def test_spreadsheet_safe_exports_and_unchanged_raw_cells(self):
        for value in ("=1+2", " +3", "\ttext", "-5", "@name", "＝1+2", "\rtext"):
            self.assertEqual(spreadsheet_cell(value), "'" + value)
        self.assertEqual(spreadsheet_cell("plain, text"), "plain, text")
        _, job = self.slides(lambda x: x.replace("Value 42", "=1+2"))
        pkg = job.output_dir / "ai_package"
        table = next(r for r in json_rows(pkg / "elements.jsonl") if r["type"] == "table")
        self.assertEqual(table["table_rows"], [["=1+2"]])
        with (pkg / table["table_path"]).open(encoding="utf-8-sig", newline="") as stream:
            self.assertEqual(list(csv.reader(stream)), [["'=1+2"]])
        path = self.root / "table.pdf"
        with fitz.open() as doc:
            page = doc.new_page(width=240, height=180)
            for x in (15, 90, 165):
                page.draw_line((x, 15), (x, 105))
            for y in (15, 45, 75, 105):
                page.draw_line((15, y), (165, y))
            for i, s in enumerate(["Item", "Amount", "Test", "=1+2", "Other", "17"]):
                page.insert_text((24+75*(i%2), 34+30*(i//2)), s, fontsize=10)
            doc.save(path)
        options = native()
        options.extract_tables = True
        result = BookProcessor().process(path, self.root / "jobs", options)
        data = read(result.manifest_path)["pages"][0]["tables"][0]
        with (result.output_dir / data["csv"]).open(encoding="utf-8-sig", newline="") as stream:
            self.assertEqual(list(csv.reader(stream))[1][1], "'=1+2")
        self.assertEqual(read(result.output_dir / data["cells_json"])[1][1], "=1+2")
