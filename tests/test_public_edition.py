# SPDX-License-Identifier: AGPL-3.0-only
"""Public checkout: offline PDF indexing, review, source isolation and privacy defaults."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "examples"))
from ai_package import validate_package
from demo import make_pdf
from material_collection import CollectionProcessor, validate_collection
from material_search import SearchIndex
from pipeline import BookProcessor, ProcessOptions, _sha256
from portable_runtime import recognition_environment, runtime_command


class PublicEditionTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.source = self.tmp / "Water cycle.pdf"
        make_pdf(self.source)
        self.options = ProcessOptions(run_mineru=False, paddle_fallback=False,
                                      native_package=True, offline_only=True)

    def test_source_package_no_ocr_or_remote_service(self):
        digest = _sha256(self.source)
        with patch("subprocess.Popen", side_effect=AssertionError("no OCR process")), \
                patch("socket.socket.connect", side_effect=AssertionError("no network")):
            result = BookProcessor().process(self.source, self.tmp, self.options)
        pack = result.output_dir / "ai_package"
        self.assertTrue(validate_package(pack)["passed"])
        self.assertEqual(_sha256(self.source), digest)
        self.assertEqual(_sha256(pack / "source/original.pdf"), digest)
        self.assertEqual(json.loads((pack / "index.json").read_text(encoding="utf-8"))["recognition_engine"], "pymupdf")
        rows = [json.loads(line) for line in (pack / "elements.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertTrue(rows and all(row["provenance"] == "native_pdf" for row in rows))
        hits = SearchIndex.load([result.manifest_path]).search("droplets")
        self.assertEqual([hit.entry.page for hit in hits], [2])
        self.assertTrue(hits[0].entry.preview.is_file())
        self.assertEqual(result.status, "completed")

    def test_rotation_and_empty_page_are_not_silent_ocr_success(self):
        docpath = self.tmp / "rotation.pdf"
        with pymupdf.open() as doc:
            page = doc.new_page(width=400, height=600)
            page.insert_text((40, 55), "Top left")
            page.set_rotation(90)
            doc.new_page()
            doc.save(docpath)
        result = BookProcessor().process(docpath, self.tmp, self.options)
        pack = result.output_dir / "ai_package"
        index = json.loads((pack / "index.json").read_text(encoding="utf-8"))
        self.assertTrue(any(i["kind"] == "no_native_text" and i["page"] == 2 for i in index["review"]["issues"]))
        self.assertEqual(result.status, "completed_with_warnings")
        record = json.loads((pack / "elements.jsonl").read_text(encoding="utf-8").splitlines()[0])
        self.assertGreater(record["bbox_normalized"][0], 0.8)

    def test_collection_without_ocr_assigns_source_and_page(self):
        with patch("subprocess.Popen", side_effect=AssertionError("unexpected child")):
            group = CollectionProcessor().create(files=[self.source], output_root=self.tmp / "groups")
        self.assertTrue(validate_collection(group)["passed"])
        hits = SearchIndex.load([group / "manifest.json"]).search("evaporation")
        self.assertEqual([hit.entry.page for hit in hits], [1])

    def test_core_only_does_not_request_model_downloads(self):
        import startup_check
        with patch.object(startup_check, "ROOT", self.tmp), patch.object(
                startup_check, "run_probe", return_value={"name": "appenv", "status": "passed"}) as probe:
            report = startup_check.check_all()
        probe.assert_called_once_with("appenv", cancel=None)
        self.assertTrue(report["core_ok"])
        statuses = {row["name"]: row["status"] for row in report["checks"]}
        self.assertEqual([statuses[k] for k in ("mineruenv", "paddleenv", "models")], ["optional"] * 3)

    def test_external_slide_resources_rejected_before_office_opens(self):
        import zipfile
        from presentation_package import preflight_for_render
        ppt = self.tmp / "linked.pptx"
        with zipfile.ZipFile(ppt, "w") as archive:
            archive.writestr("[Content_Types].xml", "<Types/>")
            archive.writestr("ppt/presentation.xml", "<presentation/>")
            archive.writestr("ppt/_rels/presentation.xml.rels",
                             '<Relationships><Relationship Type="image" TargetMode="External" '
                             'Target="https://example.invalid/pic.png"/></Relationships>')
        with self.assertRaisesRegex(ValueError, "外部素材"):
            preflight_for_render(ppt)

    def test_paddle_writes_json_without_rendering_or_logging_page_text(self):
        import io
        from contextlib import redirect_stdout
        from types import SimpleNamespace
        from portable_runtime import paddle_pages
        row = {"res": {"page_index": 0, "page_count": 1, "parsing_res_list": ["private-fixture"]}}
        backend = SimpleNamespace(predict_iter=lambda source: iter([SimpleNamespace(json=row)]))
        module = SimpleNamespace(PPStructureV3=lambda **kwargs: backend)
        stream = io.StringIO()
        with patch.dict(sys.modules, {"paddleocr": module}), redirect_stdout(stream):
            paddle_pages(str(self.source), str(self.tmp))
        self.assertNotIn("private-fixture", stream.getvalue())
        self.assertEqual(json.loads(stream.getvalue())["page_count"], 1)
        self.assertEqual(json.loads((self.tmp / "original_0_res.json").read_text(encoding="utf-8")), row)

    def test_each_engine_uses_its_own_interpreter(self):
        for env in ["appenv", "mineruenv", "paddleenv"]:
            command = runtime_command(env, "--probe", root=self.tmp)
            self.assertEqual(Path(command[0]), self.tmp / "runtime" / env / "Scripts/python.exe")
            self.assertEqual(command[1], "-I")

    def test_engine_does_not_inherit_private_tokens_or_service_urls(self):
        inherited = {key: "test-only" for key in (
            "OPENAI_API_KEY", "MINERU_CONFIG", "MINERU_VL_SERVER_URL", "HF_TOKEN",
            "GITHUB_TOKEN", "HF_ENDPOINT", "MODELSCOPE_API_TOKEN", "PYTHONPATH")}
        with patch.dict(os.environ, inherited):
            env = recognition_environment("mineruenv", True, self.tmp)
            for key in inherited:
                self.assertNotIn(key, env)
            self.assertEqual(env["LBE_OFFLINE"], "1")
            self.assertEqual(env["MINERU_MODEL_SOURCE"], "local")
            self.assertEqual(env["HF_HUB_OFFLINE"], "1")
            self.assertEqual(os.environ["HF_TOKEN"], "test-only")


if __name__ == "__main__":
    unittest.main()
