# SPDX-License-Identifier: AGPL-3.0-only
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest import mock
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from task_assistant import preferred_task, task_from_folder, save_diagnostic, resume_with_retry
from pipeline import CancelledError


class AssistantTest(unittest.TestCase):
    def test_suggest_only_unambiguous_unfinished_task(self):
        with tempfile.TemporaryDirectory() as temp:
            paths = []
            for number, status in enumerate(("completed", "failed", "cancelled")):
                root = Path(temp) / str(number)
                root.mkdir()
                path = root / "manifest.json"
                path.write_text(json.dumps({"status": status}), encoding="utf-8")
                paths.append(path)
            self.assertEqual(preferred_task(paths[:2]), paths[1])
            self.assertIsNone(preferred_task(paths))
            self.assertIsNone(preferred_task(paths[:1]))

    def test_folder_or_package_resolves_manifest_without_changes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / "manifest.json"
            path.write_text('{"status":"cancelled"}', encoding="utf-8")
            before = path.read_bytes()
            package = root / "ai_package"
            package.mkdir()
            self.assertEqual(task_from_folder(root), path)
            self.assertEqual(task_from_folder(package), path)
            self.assertEqual(before, path.read_bytes())
            with self.assertRaises(ValueError):
                task_from_folder(root / "missing" / "child")

    def test_diagnostic_is_readable_and_preserves_traceback(self):
        with tempfile.TemporaryDirectory() as temp:
            try:
                raise PermissionError("test locked output")
            except PermissionError as error:
                record = save_diagnostic(error, Path(temp))
            self.assertIn("关闭", record["advice"])
            self.assertIn("PermissionError", Path(record["path"]).read_text(encoding="utf-8-sig"))
            with mock.patch("task_assistant.Path.mkdir", side_effect=PermissionError()):
                self.assertIsNone(save_diagnostic(ValueError("bad input"), temp)["path"])

    def test_retry_once_only_for_sharing_violation(self):
        error = OSError("locked")
        error.winerror = 32
        cancel = mock.Mock()
        cancel.wait.return_value = False
        processor = SimpleNamespace(resume=mock.Mock(side_effect=[error, "ok"]), cancel_event=cancel)
        self.assertEqual(resume_with_retry(processor, Path("manifest.json"), mock.Mock()), "ok")
        self.assertEqual(processor.resume.call_count, 2)
        processor.resume = mock.Mock(side_effect=[error, error])
        with self.assertRaises(OSError):
            resume_with_retry(processor, Path("manifest.json"), mock.Mock())
        self.assertEqual(processor.resume.call_count, 2)
        processor.resume = mock.Mock(side_effect=PermissionError("denied"))
        with self.assertRaises(PermissionError):
            resume_with_retry(processor, Path("manifest.json"), mock.Mock())
        self.assertEqual(processor.resume.call_count, 1)

    def test_cancel_during_retry_never_restarts(self):
        error = OSError("locked")
        error.winerror = 33
        event = threading.Event()
        event.set()
        processor = SimpleNamespace(resume=mock.Mock(side_effect=error), cancel_event=event)
        with self.assertRaises(CancelledError):
            resume_with_retry(processor, Path("manifest.json"), mock.Mock())
        self.assertEqual(processor.resume.call_count, 1)
