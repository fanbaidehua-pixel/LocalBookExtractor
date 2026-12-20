# SPDX-License-Identifier: AGPL-3.0-only
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import portable_runtime as runtime
import startup_check as check


class PortableRuntimeTest(unittest.TestCase):
    def test_commands_follow_moved_root_not_venv_launchers(self):
        root = Path("D:/迁移验收 有空格/software")
        command = runtime.runtime_command("mineruenv", "mineru-kit", "parse", root=root)
        self.assertEqual(command[0], str(runtime.python_path(root, "mineruenv")))
        self.assertEqual(command[1:4], ["-I", "-X", "utf8"])
        self.assertIn(str(root / "app" / "portable_runtime.py"), command)
        self.assertEqual(Path(command[0]), root / "runtime/mineruenv/Scripts/python.exe")

    def test_child_environment_replaces_external_python_paths(self):
        root = Path("D:/移动目录")
        with mock.patch.dict(os.environ, {"PYTHONHOME": "C:/old", "PYTHONPATH": "C:/external"}):
            env = runtime.runtime_environment("paddleenv", root)
        self.assertNotIn("PYTHONHOME", env)
        self.assertNotIn("PYTHONPATH", env)
        self.assertEqual(env["PYTHONNOUSERSITE"], "1")
        mineru = runtime.runtime_environment("mineruenv", root)
        self.assertEqual(mineru["MINERU_HOME"], str(root / "models/mineru"))
        self.assertEqual(mineru["MINERU_MODEL_BASE_DIR"], str(root / "models/mineru/models"))
        self.assertNotIn("MINERU_CONFIG", mineru)
        with self.assertRaises(ValueError):
            runtime.runtime_command("../unknown")

    def test_real_core_probe(self):
        result = check.run_probe("appenv", timeout=20)
        self.assertEqual(result["status"], "passed", result)

    def test_timeout_kills_only_owned_probe(self):
        process = mock.Mock()
        process.poll.return_value = None
        with mock.patch.object(check.subprocess, "Popen", return_value=process):
            result = check.run_probe("appenv", timeout=-1)
        self.assertEqual(result["status"], "unverified")
        process.kill.assert_called_once()
        process.wait.assert_called_once()

    def test_cancel_kills_owned_probe(self):
        event = threading.Event()
        event.set()
        process = mock.Mock()
        process.poll.return_value = None
        with mock.patch.object(check.subprocess, "Popen", return_value=process):
            result = check.run_probe("appenv", cancel=event)
        self.assertEqual(result["status"], "unverified")
        process.kill.assert_called_once()

    def test_report_does_not_upgrade_model_presence_to_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "models").mkdir()
            (root / "models/test.onnx").touch()
            engines = mock.patch.object(check, "engine_available", return_value=True)
            engines.start()
            self.addCleanup(engines.stop)
            with mock.patch.object(check, "ROOT", root), mock.patch.object(check, "run_probe", side_effect=lambda name, **kw: {"name": name, "status": "passed", "detail": "mock"}):
                report = check.check_all()
                path = check.save_report(report)
            self.assertTrue(report["core_ok"])
            self.assertEqual(next(c for c in report["checks"] if c["name"] == "models")["status"], "missing")
            self.assertIn('PP-FormulaNet', ';'.join(__import__('portable_runtime').mineru_missing_models(root)))
            self.assertTrue(json.loads(path.read_text(encoding="utf-8"))["core_ok"])

    def test_core_failure_blocks_but_engine_failure_allows_partial_use(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(check, "ROOT", Path(directory)):
            def fake(name, **kwargs):
                return {"name": name, "status": "passed" if name == "appenv" else "failed", "detail": "mock"}
            with mock.patch.object(check, "engine_available", return_value=True), mock.patch.object(check, "run_probe", side_effect=fake):
                self.assertTrue(check.check_all()["core_ok"])
            with mock.patch.object(check, "run_probe", side_effect=lambda name, **kw: {"name": name, "status": "failed", "detail": "mock"}):
                self.assertFalse(check.check_all()["core_ok"])

    def test_non_ascii_install_path_warns_without_disabling_basic_features(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "中文安装目录"
            with mock.patch.object(check, "ROOT", root), mock.patch.object(check, "run_probe", side_effect=lambda name, **kw: {"name": name, "status": "passed", "detail": "mock"}):
                report = check.check_all()
            self.assertTrue(report["core_ok"])
            warning = next(item for item in report["checks"] if item["name"] == "install_path")
            self.assertEqual(warning["status"], "unverified")

    def test_saved_report_points_to_its_own_new_file(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(check, "ROOT", Path(directory)):
            report = {"report_path": "old-report.json"}
            path = check.save_report(report)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["report_path"], str(path))
