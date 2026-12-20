# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

from contextlib import contextmanager
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
import zipfile
from functools import wraps
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

import pymupdf as fitz

from ai_package import build_ai_package, validate_package
from config import MODEL_ROOT, PROJECT_ROOT
from portable_runtime import engine_available, runtime_command, recognition_environment, mineru_missing_models
from engine_support import paddle_progress, read_failure
from native_package import build_native_package
from paddle_package import build_paddle_package, paddle_results_ready
from record_io import write_table
from review_commit import recover as recover_review


ProgressCallback = Callable[[str, float], None]


MINERU_STAGE_NAMES = {
    "Layout Predict": "版面分析",
    "OCR-det": "文字区域检测",
    "OCR-rec": "文字识别",
    "Table Predict": "表格识别",
    "Formula Predict": "公式识别",
    "VLM Predict": "图像语义分析",
    "MFD Predict": "公式区域检测",
    "MFR Predict": "公式内容识别",
    "TableClassify Predict": "表格分类",
    "TableStructure Predict": "表格结构识别",
}


def _parse_mineru_progress(raw_line: str, state: dict) -> tuple[str, float] | None:
    line = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", raw_line).strip()
    window = re.search(r"processing window\s+(\d+)/(\d+):\s+pages\s+(\d+)-(\d+)/(\d+)", line, re.I)
    if window:
        current, total, first_page, last_page, page_count = map(int, window.groups())
        state.update({
            "window": current, "windows": total, "first_page": first_page,
            "last_page": last_page, "page_count": page_count, "stage": "准备本批次", "stage_percent": 0,
        })
        progress = 0.75 + 0.20 * (current - 1) / max(total, 1)
        return f"MinerU｜第 {current}/{total} 批｜第 {first_page}–{last_page}/{page_count} 页｜准备本批次", progress

    stage = re.search(r"([A-Za-z][A-Za-z -]*?):\s*(\d{1,3})%\|", line)
    if not stage:
        return None
    raw_stage, percent_text = stage.groups()
    raw_stage = raw_stage.strip()
    percent = min(100, int(percent_text))
    stage_name = MINERU_STAGE_NAMES.get(raw_stage, raw_stage)
    state["stage"] = stage_name
    state["stage_percent"] = percent
    current = int(state.get("window", 1))
    total = int(state.get("windows", 1))
    progress = 0.75 + 0.20 * ((current - 1) + percent / 100) / max(total, 1)
    if state.get("page_count"):
        message = (
            f"MinerU｜第 {current}/{total} 批｜第 {state['first_page']}–{state['last_page']}/{state['page_count']} 页"
            f"｜{stage_name} {percent}%"
        )
    else:
        message = f"MinerU｜{stage_name} {percent}%"
    return message, progress


@dataclass(slots=True)
class ProcessOptions:
    dpi: int = 200
    extract_tables: bool = True
    run_mineru: bool = True
    paddle_fallback: bool = True
    offline_only: bool = True
    mineru_tier: str = "standard"
    native_package: bool = False


@dataclass(slots=True)
class ProcessResult:
    output_dir: Path
    manifest_path: Path
    page_count: int
    status: str


class CancelledError(RuntimeError):
    pass


def _stop_process_tree(process):
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                       capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        process.terminate()
    process.wait(timeout=15)


@contextmanager
def _job_lock(job):
    path = job / ".job.lock"
    with path.open("a+b") as stream:
        if not path.stat().st_size:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("这本书正在另一个窗口处理，请等待任务结束。") from exc
        try:
            recover_review(job)
            yield
        finally:
            if os.name == "nt":
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream, fcntl.LOCK_UN)


def _locked_job(method):
    @wraps(method)
    def guarded(self, manifest_path, *args, **kwargs):
        manifest_path = Path(manifest_path).resolve()
        if manifest_path.is_dir():
            manifest_path = manifest_path / "manifest.json"
        if not manifest_path.is_file():
            raise ValueError("请选择任务目录中的 manifest.json")
        with _job_lock(manifest_path.parent):
            return method(self, manifest_path, *args, **kwargs)
    return guarded


def _read_checkpoints(job, manifest, options):
    """Keep v0.17.0 embedded records, overlay only matching durable page records."""
    pages = {r["page"]: r for r in manifest.get("pages", [])
             if isinstance(r, dict) and type(r.get("page")) is int
             and 1 <= r["page"] <= manifest["page_count"]}
    for path in (job / "quality" / "checkpoints").glob("page_*.json"):
        try:
            entry = json.loads(path.read_text(encoding="utf-8"))
            record = entry["record"]
            n = record["page"]
            if (type(n) is int and 1 <= n <= manifest["page_count"]
                    and path.name == f"page_{n:04d}.json"
                    and entry["source_sha256"] == manifest["source"]["sha256"]
                    and entry["dpi"] == options.dpi and entry["extract_tables"] == options.extract_tables
                    and all(isinstance(record.get(k), list) for k in ("images", "tables", "text_blocks"))):
                pages[n] = record
        except (OSError, ValueError, TypeError, KeyError):
            continue
    return [pages[n] for n in sorted(pages)]


def _safe_name(value: str) -> str:
    value = re.sub(r"[<>:\"/\\|?*\x00-\x1f]", "_", value).strip(" .")
    return value[:80] or "未命名书籍"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_json(path: Path, data: object) -> None:
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with tmp.open("w", encoding="utf-8") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        for attempt in range(12):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == 11:
                    raise
                # Windows Explorer/file picker can briefly hold the selected JSON
                # without delete sharing. Wait for that transient handle to close.
                time.sleep(min(0.10 + attempt * 0.05, 0.50))
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


class BookProcessor:
    def __init__(self, callback: ProgressCallback | None = None):
        self.callback = callback or (lambda _message, _progress: None)
        self.cancel_event = threading.Event()

    def cancel(self) -> None:
        self.cancel_event.set()

    def _report(self, message: str, progress: float) -> None:
        value = max(getattr(self, "_last_progress", 0.0), max(0.0, min(1.0, progress)))
        self._last_progress = value
        self.callback(message, value)

    def _check_cancelled(self) -> None:
        if self.cancel_event.is_set():
            raise CancelledError("用户已取消任务")

    def process(self, input_pdf: Path, output_root: Path, options: ProcessOptions) -> ProcessResult:
        self.cancel_event.clear()
        self._last_progress = 0.0
        input_pdf = input_pdf.resolve()
        output_root = output_root.resolve()
        if not input_pdf.is_file() or input_pdf.suffix.lower() != ".pdf":
            raise ValueError("请选择有效的 PDF 文件")

        timestamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        job_dir = output_root / f"{_safe_name(input_pdf.stem)[:36]}_{timestamp}"
        dirs = {
            name: job_dir / name
            for name in ("source", "pages", "text", "document", "images", "tables", "quality", "logs", "mineru")
        }
        for path in dirs.values():
            path.mkdir(parents=True, exist_ok=True)

        self._report("正在校验并归档原始 PDF……", 0.01)
        source_copy = dirs["source"] / "original.pdf"
        shutil.copy2(input_pdf, source_copy)
        source_hash = _sha256(source_copy)

        manifest: dict = {
            "schema_version": 1,
            "app": "本地书籍解析器",
            "created_at": datetime.now().astimezone().isoformat(),
            "status": "processing",
            "source": {
                "original_path": str(input_pdf),
                "archived_path": str(source_copy.relative_to(job_dir)),
                "sha256": source_hash,
                "bytes": source_copy.stat().st_size,
            },
            "settings": {
                "dpi": options.dpi,
                "extract_tables": options.extract_tables,
                "run_mineru": options.run_mineru,
                "native_package": options.native_package,
                "paddle_fallback": options.paddle_fallback,
                "offline_only": options.offline_only,
                "mineru_tier": options.mineru_tier,
            },
            "pages": [],
            "warnings": [],
            "engines": {
                "pymupdf": fitz.VersionBind,
                "mineru": "pending" if options.run_mineru else "disabled",
                "paddleocr": "standby" if options.paddle_fallback else "disabled",
            },
        }
        manifest_path = job_dir / "manifest.json"
        with _job_lock(job_dir):
            _atomic_json(manifest_path, manifest)
            return self._execute_job(source_copy, job_dir, dirs, options, manifest, manifest_path, input_pdf.stem)

    @_locked_job
    def resume(self, manifest_path: Path) -> ProcessResult:
        """Continue a cancelled/failed job from its durable page checkpoints."""
        self.cancel_event.clear()
        self._last_progress = 0.0
        manifest_path = manifest_path.resolve()
        if manifest_path.is_dir():
            manifest_path = manifest_path / "manifest.json"
        if not manifest_path.is_file() or manifest_path.name.lower() != "manifest.json":
            raise ValueError("请选择中断任务目录中的 manifest.json")
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"任务清单无法读取：{exc}") from exc
        if manifest.get("schema_version") != 1 or not isinstance(manifest.get("source"), dict):
            raise ValueError("任务清单版本不受支持，无法安全续跑")
        if manifest.get("status") == "completed" and manifest.get("ai_package", {}).get("status") not in {"cancelled", "failed"} and not (manifest.get("settings", {}).get("run_mineru", True) and manifest.get("engines", {}).get("mineru") != "completed"):
            raise ValueError("该任务已经完整完成，无需继续")

        job_dir = manifest_path.parent
        archived_path = manifest["source"].get("archived_path")
        if not archived_path:
            raise ValueError("任务清单缺少归档 PDF 路径")
        source_copy = (job_dir / archived_path).resolve()
        if not source_copy.is_relative_to(job_dir.resolve()) or not source_copy.is_file():
            raise ValueError("归档 PDF 不存在或路径不安全，无法继续")
        expected_hash = manifest["source"].get("sha256")
        self._report("正在校验中断任务的原始 PDF……", 0.01)
        if not expected_hash or _sha256(source_copy) != expected_hash:
            raise ValueError("归档 PDF 的 SHA-256 已变化，为防止内容混接已停止续跑")

        settings = manifest.get("settings") or {}
        options = ProcessOptions(
            dpi=int(settings.get("dpi", 200)),
            extract_tables=bool(settings.get("extract_tables", True)),
            run_mineru=bool(settings.get("run_mineru", True)),
            native_package=bool(settings.get("native_package", False)),
            paddle_fallback=bool(settings.get("paddle_fallback", True)),
            offline_only=bool(getattr(self, "resume_offline_only", settings.get("offline_only", True))),
            mineru_tier=str(settings.get("mineru_tier", "standard")),
        )
        if not 72 <= options.dpi <= 600:
            raise ValueError("任务清单中的 DPI 设置无效")

        dirs = {
            name: job_dir / name
            for name in ("source", "pages", "text", "document", "images", "tables", "quality", "logs", "mineru")
        }
        for path in dirs.values():
            path.mkdir(parents=True, exist_ok=True)

        # A crash before the first page leaves a valid archive but no count.
        with fitz.open(source_copy) as archived:
            if archived.needs_pass or archived.page_count < 1:
                raise ValueError("归档 PDF 无法读取或没有页面。")
            manifest["page_count"] = archived.page_count
        manifest["pages"] = _read_checkpoints(job_dir, manifest, options)
        prior_status = str(manifest.get("status", "unknown"))
        manifest["resume_count"] = int(manifest.get("resume_count", 0)) + 1
        manifest.setdefault("resume_history", []).append({
            "resumed_at": datetime.now().astimezone().isoformat(),
            "prior_status": prior_status,
        })
        manifest["status"] = "processing"
        manifest['settings'] = {**settings, 'offline_only':options.offline_only}
        earliest = "保真页面提取" if len(manifest.get('pages', [])) < manifest['page_count'] else ("mineru" if options.run_mineru and manifest.get("engines", {}).get("mineru") != "completed" else "ai_package")
        manifest['resume_from'] = earliest
        self._report(f"续跑将优先返回最早未完成阶段：{earliest}；已完成页面保留。", 0.02)
        manifest.pop("error", None)
        manifest.pop("completed_at", None)
        _atomic_json(manifest_path, manifest)
        original_path = manifest["source"].get("original_path", source_copy.stem)
        return self._execute_job(source_copy, job_dir, dirs, options, manifest, manifest_path, Path(original_path).stem)

    @_locked_job
    def prepare_ai_package(self, manifest_path: Path) -> ProcessResult:
        """Generate the element-level evidence package for an existing job."""
        self._last_progress = 0.0
        self.cancel_event.clear()
        manifest_path = manifest_path.resolve()
        if manifest_path.is_dir():
            manifest_path = manifest_path / "manifest.json"
        if not manifest_path.is_file():
            raise ValueError("请选择任务目录中的 manifest.json")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        job_dir = manifest_path.parent
        source_copy = (job_dir / manifest["source"]["archived_path"]).resolve()
        if not source_copy.is_relative_to(job_dir.resolve()) or not source_copy.is_file():
            raise ValueError("归档 PDF 不存在或路径不安全")
        if _sha256(source_copy) != manifest["source"].get("sha256"):
            raise ValueError("归档 PDF 的 SHA-256 已变化，已停止生成资料包")
        settings = manifest.get("settings") or {}
        options = ProcessOptions(
            dpi=int(settings.get("dpi", 200)),
            extract_tables=bool(settings.get("extract_tables", True)),
            run_mineru=True,
            paddle_fallback=bool(settings.get("paddle_fallback", False)),
            offline_only=bool(getattr(self, "resume_offline_only", True)),
            mineru_tier=str(settings.get("mineru_tier", "standard")),
        )
        if not manifest.get("page_count"):
            with fitz.open(source_copy) as archived:
                manifest["page_count"] = archived.page_count
        index = None
        try:
            if settings.get("native_package") and not settings.get("run_mineru"):
                index = build_native_package(source_copy, job_dir, manifest, self._report, self._check_cancelled)
                manifest["ai_package"] = {"status": "completed", "path": "ai_package", "engine": "pymupdf",
                                          "element_count": index["element_count"]}
            else:
                self._recognize(source_copy, job_dir, options, manifest,
                                reuse=manifest.get("engines", {}).get("mineru") != "invalid_output")
            if manifest.get("ai_package", {}).get("status") != "completed":
                raise RuntimeError("未能生成 AI 资料包，请查看任务警告和 logs/mineru.log")
            manifest["ai_package"]["completed_at"] = datetime.now().astimezone().isoformat()
            manifest["ai_package"]["integrity_passed"] = True
            if index is None and (job_dir / "ai_package" / "index.json").is_file():
                index = json.loads((job_dir / "ai_package" / "index.json").read_text(encoding="utf-8"))
            manifest["review_required"] = bool((index or {}).get("review", {}).get("issues")) or bool(manifest.get("warnings"))
            _atomic_json(manifest_path, manifest)
            self._report("资料包已在本地生成，包含原文和图片。分享前请检查内容。", 1.0)
            return ProcessResult(job_dir, manifest_path, int(manifest.get("page_count", 0)), "ai_package_completed")
        except CancelledError:
            manifest["ai_package"] = {"status": "cancelled"}
            _atomic_json(manifest_path, manifest)
            raise
        except Exception as exc:
            manifest["ai_package"] = {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}
            _atomic_json(manifest_path, manifest)
            raise

    def _execute_job(
        self,
        source_copy: Path,
        job_dir: Path,
        dirs: dict[str, Path],
        options: ProcessOptions,
        manifest: dict,
        manifest_path: Path,
        title: str,
    ) -> ProcessResult:
        source_hash = manifest["source"]["sha256"]
        existing_pages = {
            int(record["page"]): record
            for record in manifest.get("pages", [])
            if isinstance(record, dict) and isinstance(record.get("page"), int)
        }
        image_hashes: dict[str, str] = {}
        for record in existing_pages.values():
            for image in record.get("images", []):
                digest = image.get("sha256")
                image_path = image.get("path")
                if digest and image_path and image.get("storage") != "page_image_reference":
                    candidate = (dirs["document"] / image_path).resolve()
                    if (candidate.parent == dirs["images"].resolve() and candidate.is_file()
                            and digest not in image_hashes and _sha256(candidate) == digest):
                        image_hashes[digest] = candidate.name

        try:
            with fitz.open(source_copy) as document:
                if document.needs_pass:
                    raise ValueError("PDF 已加密，需要先提供无密码副本")
                manifest["page_count"] = document.page_count
                manifest["metadata"] = {k: v for k, v in (document.metadata or {}).items() if v}
                page_count = document.page_count
                if page_count < 1:
                    raise ValueError("PDF 没有可处理页面")

                checkpoint_dir = dirs["quality"] / "checkpoints"
                checkpoint_dir.mkdir(exist_ok=True)
                _atomic_json(manifest_path, manifest)
                for index, page in enumerate(document):
                    self._check_cancelled()
                    page_no = index + 1
                    old_record = existing_pages.get(page_no)
                    old_page_image = old_record and old_record.get("page_image")
                    old_page_path = (job_dir / old_page_image).resolve() if old_page_image else None
                    valid_checkpoint = False
                    if old_record and old_page_path and old_page_path.is_relative_to(job_dir.resolve()) and old_page_path.is_file():
                        try:
                            pixmap = fitz.Pixmap(str(old_page_path))
                            valid_checkpoint = pixmap.width > 0 and pixmap.height > 0
                            for item in old_record.get("images", []) + old_record.get("tables", []):
                                for key in ("path", "image", "csv", "cells_json"):
                                    if item.get(key):
                                        target = (job_dir / "document" / item[key]).resolve()
                                        alternatives = [target, (job_dir / item[key]).resolve()]
                                        if not any(p.is_relative_to(job_dir.resolve()) and p.is_file() for p in alternatives):
                                            valid_checkpoint = False
                        except Exception:
                            valid_checkpoint = False
                    if valid_checkpoint:
                        self._report(f"第 {page_no}/{page_count} 页已有完整检查点，跳过。", 0.03 + 0.67 * page_no / page_count)
                    else:
                        self._report(f"正在保真提取第 {page_no}/{page_count} 页……", 0.03 + 0.67 * page_no / page_count)
                        page_record = self._process_page(document, page, page_no, dirs, options, image_hashes)
                        page_record.pop("_text", None)
                        existing_pages[page_no] = page_record
                        _atomic_json(checkpoint_dir / f"page_{page_no:04d}.json", {
                            "source_sha256": source_hash, "dpi": options.dpi,
                            "extract_tables": options.extract_tables, "record": page_record,
                        })

            manifest["pages"] = [existing_pages[n] for n in range(1, page_count + 1)]
            _atomic_json(manifest_path, manifest)
            self._rebuild_documents(manifest, dirs, title, source_hash)

            if options.run_mineru:
                self._recognize(source_copy, job_dir, options, manifest,
                                reuse=manifest["engines"].get("mineru") == "completed")

            if not options.run_mineru and options.native_package:
                index = build_native_package(source_copy, job_dir, manifest, self._report, self._check_cancelled)
                manifest["ai_package"] = {"status": "completed", "path": "ai_package", "engine": "pymupdf",
                                          "element_count": index["element_count"]}
                if index["review"]["required"]:
                    manifest["warnings"].append("部分页面没有可提取的文字。图像已保留，扫描件请启用 OCR 后重新导入。")
                _atomic_json(manifest_path, manifest)

            native_chars = sum(page.get("native_text_characters", 0) for page in manifest["pages"])
            low_text_pages = sum(page.get("native_text_characters", 0) < 10 for page in manifest["pages"])
            quality = {
                "source_sha256_verified": _sha256(source_copy) == source_hash,
                "pages_expected": manifest["page_count"],
                "page_png_files": len(list(dirs["pages"].glob("*.png"))),
                "native_text_characters": native_chars,
                "pages_requiring_ocr": low_text_pages,
                "mineru_status": manifest["engines"]["mineru"],
                "note": "OCR 是派生结果；原 PDF、逐页图像和坐标记录用于保真与追溯。",
            }
            _atomic_json(dirs["quality"] / "quality_report.json", quality)
            manifest["quality"] = quality
            needs_review = bool(manifest.get("warnings")) or (
                options.run_mineru and (
                    manifest["engines"].get("mineru") != "completed"
                    or manifest.get("ai_package", {}).get("status") != "completed"
                )
            )
            manifest["review_required"] = needs_review
            manifest["status"] = "completed_with_warnings" if needs_review else "completed"
            manifest["completed_at"] = datetime.now().astimezone().isoformat()
            _atomic_json(manifest_path, manifest)
            self._report("处理完成。原文副本和解析结果已保存，请核对质量报告。", 1.0)
            return ProcessResult(job_dir, manifest_path, manifest["page_count"], manifest["status"])
        except CancelledError:
            manifest["pages"] = [existing_pages[n] for n in sorted(existing_pages)]
            manifest["status"] = "cancelled"
            manifest["interrupted_at"] = datetime.now().astimezone().isoformat()
            _atomic_json(manifest_path, manifest)
            raise
        except Exception as exc:
            manifest["pages"] = [existing_pages[n] for n in sorted(existing_pages)]
            manifest["status"] = "failed"
            manifest["error"] = f"{type(exc).__name__}: {exc}"
            _atomic_json(manifest_path, manifest)
            raise

    @staticmethod
    def _rebuild_documents(manifest: dict, dirs: dict[str, Path], title: str, source_hash: str) -> None:
        all_text: list[str] = []
        markdown: list[str] = [f"# {title}\n", f"> 原文件 SHA-256：`{source_hash}`\n"]
        for record in sorted(manifest.get("pages", []), key=lambda item: item.get("page", 0)):
            page_no = record["page"]
            page_text = "\n".join(block.get("text", "") for block in record.get("text_blocks", []))
            all_text.append(f"===== 第 {page_no} 页 =====\n{page_text}".rstrip())
            markdown.append(
                f"\n---\n\n## 第 {page_no} 页\n\n"
                f"{page_text or '*本页未检测到原生文字；请查看页面图像或 MinerU OCR 结果。*'}\n"
            )
            for image in record.get("images", []):
                markdown.append(f"\n![第{page_no}页图片]({image['path'].replace(os.sep, '/')})\n")
        (dirs["text"] / "book.txt").write_text("\n\n".join(all_text) + "\n", encoding="utf-8")
        (dirs["document"] / "book.md").write_text("\n".join(markdown), encoding="utf-8")

    def _process_page(self, document, page, page_no: int, dirs: dict[str, Path], options: ProcessOptions, image_hashes: dict[str, str]) -> dict:
        pix = page.get_pixmap(dpi=options.dpi, alpha=False)
        page_png = dirs["pages"] / f"page_{page_no:04d}.png"
        pix.save(page_png)

        raw = page.get_text("dict", sort=True)
        text_blocks = []
        for block in raw.get("blocks", []):
            if block.get("type") != 0:
                continue
            lines = []
            for line in block.get("lines", []):
                text = "".join(span.get("text", "") for span in line.get("spans", []))
                if text:
                    lines.append(text)
            if lines:
                text_blocks.append({"bbox": [round(v, 3) for v in block["bbox"]], "text": "\n".join(lines)})
        page_text = "\n".join(block["text"] for block in text_blocks)

        images = []
        for image_index, image_info in enumerate(page.get_images(full=True), start=1):
            xref = image_info[0]
            extracted = document.extract_image(xref)
            payload = extracted.get("image", b"")
            if not payload:
                continue
            digest = hashlib.sha256(payload).hexdigest()
            ext = extracted.get("ext", "bin")
            rects = page.get_image_rects(xref)
            page_area = max(page.rect.get_area(), 1)
            is_page_scan = any((rect & page.rect).get_area() / page_area >= 0.90 for rect in rects)
            if is_page_scan:
                image_path = str(Path("..") / "pages" / page_png.name)
                storage = "page_image_reference"
            else:
                if digest not in image_hashes:
                    filename = f"image_{digest[:16]}.{ext}"
                    (dirs["images"] / filename).write_bytes(payload)
                    image_hashes[digest] = filename
                filename = image_hashes[digest]
                image_path = str(Path("..") / "images" / filename)
                storage = "extracted_asset"
            images.append({
                "xref": xref,
                "index": image_index,
                "sha256": digest,
                "path": image_path,
                "storage": storage,
                "role": "page_scan_background" if is_page_scan else "embedded_image",
                "width": extracted.get("width"),
                "height": extracted.get("height"),
                "placements": [[round(v, 3) for v in rect] for rect in rects],
            })

        tables = []
        if options.extract_tables:
            try:
                found = page.find_tables()
                for table_index, table in enumerate(found.tables, start=1):
                    rows = table.extract()
                    stem = f"page_{page_no:04d}_table_{table_index:02d}"
                    csv_path = dirs["tables"] / f"{stem}.csv"
                    write_table(csv_path, rows)
                    cells_path = csv_path.with_suffix(".cells.json")
                    _atomic_json(cells_path, rows)
                    clip = fitz.Rect(table.bbox)
                    table_pix = page.get_pixmap(dpi=options.dpi, clip=clip, alpha=False)
                    png_path = dirs["tables"] / f"{stem}.png"
                    table_pix.save(png_path)
                    tables.append({
                        "bbox": [round(v, 3) for v in table.bbox],
                        "rows": len(rows),
                        "csv": str(csv_path.relative_to(dirs["document"].parent)),
                        "cells_json": str(cells_path.relative_to(dirs["document"].parent)),
                        "image": str(png_path.relative_to(dirs["document"].parent)),
                    })
            except Exception as exc:
                tables.append({"warning": f"原生表格检测失败：{exc}"})

        return {
            "page": page_no,
            "width_points": round(page.rect.width, 3),
            "height_points": round(page.rect.height, 3),
            "page_image": str(page_png.relative_to(dirs["document"].parent)),
            "native_text_characters": len(page_text),
            "text_blocks": text_blocks,
            "images": images,
            "tables": tables,
            "_text": page_text,
        }

    def _recognize(self, source, job, options, manifest, *, reuse=False):
        """Reaching exit code zero does not establish a usable, complete index."""
        manifest_path = job / "manifest.json"
        engines = manifest["engines"]
        middle = job / "mineru" / "export" / "middle_json.json"
        prior = manifest.get("ai_package", {})
        output = job / "ai_package"
        if (reuse and middle.is_file() and prior.get("status") == "completed"
                and prior.get("engine", "mineru") == "mineru" and (output / "index.json").is_file()):
            try:
                saved_index = json.loads((output / "index.json").read_text(encoding="utf-8"))
                if (saved_index.get("source_sha256") == manifest["source"]["sha256"]
                        and saved_index.get("recognition_engine") == "mineru"
                        and validate_package(output)["passed"]):
                    self._report("已有完整的主引擎资料包，跳过。", 0.95)
                    return
            except (ValueError, OSError, KeyError, TypeError):
                pass

        manifest["ai_package"] = {"status": "processing"}
        engines["mineru"] = "pending"
        _atomic_json(manifest_path, manifest)
        if reuse and middle.is_file():
            try:
                self._report("正在复用本地识别结果并核对页面……", 0.82)
                self._build_primary(source, middle, output, manifest)
            except CancelledError:
                raise
            except (ValueError, KeyError, TypeError, OSError) as exc:
                self._invalid_primary(manifest, exc)
        else:
            self._run_mineru(source, job / "mineru", options, manifest)
        if engines.get("mineru") == "completed" and manifest["ai_package"].get("status") != "completed":
            self._invalid_primary(manifest, ValueError("主引擎未生成可用资料包"))
        _atomic_json(manifest_path, manifest)
        if engines.get("mineru") == "completed":
            return
        if manifest["ai_package"]["status"] == "processing":
            manifest["ai_package"] = {"status": "failed", "error": engines.get("mineru")}
        if not options.paddle_fallback:
            return

        self._check_cancelled()
        results = job / "paddleocr"
        if engines.get("paddleocr") == "completed" and paddle_results_ready(results, manifest["page_count"]):
            self._report("备用引擎已有完整结果，正在核对。", 0.95)
        else:
            engines["paddleocr"] = "pending"
            _atomic_json(manifest_path, manifest)
            self._run_paddle(source, results, options, manifest)
            _atomic_json(manifest_path, manifest)
        if engines.get("paddleocr") == "completed":
            index = build_paddle_package(source, results, output, manifest["source"]["sha256"],
                                         self._report, self._check_cancelled)
            manifest["ai_package"] = {"status": "completed", "path": "ai_package",
                                      "engine": "paddleocr", "element_count": index["element_count"]}
            manifest["warnings"].append("使用 Paddle 备用结果，坐标和文字需对照原书复核。")
        _atomic_json(manifest_path, manifest)

    def _build_primary(self, source, middle_path, output, manifest):
        index = build_ai_package(source, middle_path, middle_path.parent,
                                 output, manifest["source"]["sha256"],
                                 progress_callback=self._report, cancel_check=self._check_cancelled)
        manifest["ai_package"] = {"status": "completed", "path": "ai_package",
                                  "engine": "mineru", "element_count": index["element_count"]}
        manifest["engines"]["mineru"] = "completed"
        if index.get("review", {}).get("required"):
            manifest["warnings"].append("模型输出需要复核，详见 review_issues.json。")

    @staticmethod
    def _invalid_primary(manifest, exc):
        manifest["engines"]["mineru"] = "invalid_output"
        manifest["ai_package"] = {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}
        manifest["warnings"].append(f"主引擎输出未通过校验：{exc}")

    def _run_mineru(self, source_pdf: Path, mineru_dir: Path, options: ProcessOptions, manifest: dict) -> None:
        self._check_cancelled()
        if not engine_available("mineruenv"):
            manifest["engines"]["mineru"] = "not_installed"
            manifest["warnings"].append("MinerU 尚未安装；保真归档和原生提取已经完成。")
            return
        self._report("正在运行本地 MinerU 多模态识别……", 0.75)
        env = recognition_environment("mineruenv", options.offline_only)
        missing = mineru_missing_models()
        if missing:
            self._report(f'MinerU缺少 {len(missing)} 个模型文件｜' + ('已禁止下载，转备用识别。' if options.offline_only else '允许下载，将按需补齐；已有模型保留。') + '｜' + '; '.join(missing[:3]), 0.75)
            if options.offline_only:
                manifest['engines']['mineru'] = 'missing_models'
                manifest.setdefault('engine_errors', {})['mineru'] = '缺少本地模型：' + '; '.join(missing)
                manifest['warnings'].append(manifest['engine_errors']['mineru'])
                return
        self._report(f"MinerU模型来源：{env['MINERU_MODEL_SOURCE']}｜模型下载{'禁止' if options.offline_only else '允许'}（识别在本机执行）", 0.75)
        cache_root = MODEL_ROOT.resolve()
        env.update({
            "HF_HOME": str(cache_root / "huggingface"),
            "HUGGINGFACE_HUB_CACHE": str(cache_root / "huggingface" / "hub"),
            "MODELSCOPE_CACHE": str(cache_root / "modelscope"),
            "XDG_CACHE_HOME": str(cache_root / "cache"),
            "TEMP": str(PROJECT_ROOT / "data" / "temp"),
            "TMP": str(PROJECT_ROOT / "data" / "temp"),
        })
        Path(env["TEMP"]).mkdir(parents=True, exist_ok=True)
        if options.offline_only:
            env.update({"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"})

        output_zip = mineru_dir / "result.zip"
        if output_zip.exists():
            output_zip.rename(output_zip.with_name(f"result.previous_{time.time_ns()}.zip"))
        command = runtime_command("mineruenv", "mineru-kit") + [
            "parse", str(source_pdf), "-o", str(output_zip),
            "--format", "zip", "--tier", options.mineru_tier,
        ]
        log_path = mineru_dir.parent / "logs" / "mineru.log"
        if log_path.exists():
            shutil.copy2(log_path, log_path.with_name(f'mineru.previous_{time.time_ns()}.log'))
        with log_path.open("w", encoding="utf-8", errors="replace") as log:
            process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, env=env, creationflags=subprocess.CREATE_NO_WINDOW)
            started = time.monotonic()
            log_position = 0
            progress_state: dict = {}
            last_emit = 0.0
            last_event_key = None
            while process.poll() is None:
                if self.cancel_event.wait(0.5):
                    _stop_process_tree(process)
                    raise CancelledError("用户已取消 MinerU 识别")
                try:
                    with log_path.open("rb") as reader:
                        reader.seek(log_position)
                        chunk = reader.read()
                        log_position = reader.tell()
                    for fragment in re.split(rb"[\r\n]+", chunk):
                        if not fragment:
                            continue
                        parsed = _parse_mineru_progress(fragment.decode("utf-8", errors="replace"), progress_state)
                        if parsed:
                            message, value = parsed
                            event_key = (
                                progress_state.get("window"), progress_state.get("stage"),
                                int(progress_state.get("stage_percent", 0)) // 5,
                            )
                            if event_key != last_event_key:
                                self._report(message, value)
                                last_event_key = event_key
                                last_emit = time.monotonic()
                except OSError:
                    pass
                now = time.monotonic()
                if now - last_emit >= 10:
                    elapsed = int(now - started)
                    elapsed_text = f"{elapsed // 60}分{elapsed % 60:02d}秒"
                    if progress_state.get("window"):
                        heartbeat = (
                            f"MinerU进程存活（不代表有新进展）｜已运行 {elapsed_text}｜第 {progress_state['window']}/{progress_state['windows']} 批"
                            f"｜{progress_state.get('stage', '处理中')} {progress_state.get('stage_percent', 0)}%"
                        )
                        value = 0.75 + 0.20 * (
                            (progress_state["window"] - 1) + progress_state.get("stage_percent", 0) / 100
                        ) / progress_state["windows"]
                    else:
                        heartbeat = f"MinerU进程存活（不代表有新进展）｜已运行 {elapsed_text}｜等待模型日志"
                        value = 0.75
                    self._report(heartbeat, value)
                    last_emit = now
        if process.returncode == 0:
            try:
                self._report("MinerU识别完成｜正在解包结构化结果……", 0.95)
                export_dir = self._extract_mineru_zip(output_zip, mineru_dir / "export")
                markdown_path = export_dir / "markdown.md"
                middle_json_path = export_dir / "middle_json.json"
                if markdown_path.is_file():
                    markdown = markdown_path.read_text(encoding="utf-8", errors="replace")
                    compatibility_markdown = re.sub(r"\]\((?:\./)?images/", "](export/images/", markdown)
                    (mineru_dir / "book.md").write_text(compatibility_markdown, encoding="utf-8")
                    self._externalize_mineru_images(
                        mineru_dir / "book.md", mineru_dir.parent / "images", mineru_dir.parent / "text"
                    )
                if not middle_json_path.is_file():
                    raise ValueError("识别压缩包缺少 middle_json.json")
                self._build_primary(source_pdf, middle_json_path, mineru_dir.parent / "ai_package", manifest)
            except CancelledError:
                raise
            except Exception as exc:
                self._invalid_primary(manifest, exc)
        else:
            manifest["engines"]["mineru"] = f"failed_exit_{process.returncode}"
            manifest.setdefault('engine_errors', {})['mineru'] = read_failure(log_path)
            self._report('MinerU未完成：' + manifest['engine_errors']['mineru'], 0.80)
            manifest["warnings"].append(f"MinerU 识别失败，退出码 {process.returncode}；基础保真结果仍然有效，请查看 logs/mineru.log。")

    @staticmethod
    def _extract_mineru_zip(zip_path: Path, export_dir: Path) -> Path:
        staging = export_dir.with_name(f".{export_dir.name}.building")
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True)
        try:
            with zipfile.ZipFile(zip_path) as archive:
                for item in archive.infolist():
                    target = (staging / item.filename).resolve()
                    if not target.is_relative_to(staging.resolve()):
                        raise ValueError(f"MinerU ZIP 包含不安全路径：{item.filename}")
                    if item.is_dir():
                        target.mkdir(parents=True, exist_ok=True)
                    else:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        with archive.open(item) as source, target.open("wb") as destination:
                            shutil.copyfileobj(source, destination)
            if export_dir.exists():
                timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                export_dir.rename(export_dir.with_name(f"{export_dir.name}.previous_{timestamp}"))
            os.replace(staging, export_dir)
            return export_dir
        except Exception:
            shutil.rmtree(staging, ignore_errors=True)
            raise

    @staticmethod
    def _externalize_mineru_images(markdown_path: Path, image_dir: Path, text_dir: Path) -> None:
        if not markdown_path.is_file():
            return
        markdown = markdown_path.read_text(encoding="utf-8", errors="replace")
        image_dir.mkdir(parents=True, exist_ok=True)
        counter = 0

        pattern = re.compile(r"!\[([^\]]*)\]\(data:image/(png|jpeg|jpg|webp);base64,([^\)]+)\)")

        def replace(match: re.Match) -> str:
            nonlocal counter
            counter += 1
            ext = "jpg" if match.group(2) in ("jpeg", "jpg") else match.group(2)
            filename = f"mineru_image_{counter:04d}.{ext}"
            try:
                payload = base64.b64decode(match.group(3), validate=False)
                (image_dir / filename).write_bytes(payload)
                return f"![{match.group(1)}](../images/{filename})"
            except Exception:
                return match.group(0)

        cleaned_markdown = pattern.sub(replace, markdown)
        markdown_path.write_text(cleaned_markdown, encoding="utf-8")
        plain = re.sub(r"!\[[^\]]*\]\([^\)]*\)", "", cleaned_markdown)
        plain = re.sub(r"^#{1,6}\s*", "", plain, flags=re.MULTILINE)
        plain = re.sub(r"`{1,3}", "", plain)
        plain = re.sub(r"\n{3,}", "\n\n", plain).strip() + "\n"
        (text_dir / "book_ocr.txt").write_text(plain, encoding="utf-8")

    def _run_paddle(self, source_pdf: Path, paddle_dir: Path, options: ProcessOptions, manifest: dict) -> None:
        self._check_cancelled()
        if not engine_available("paddleenv"):
            manifest["engines"]["paddleocr"] = "not_installed"
            manifest["warnings"].append("PaddleOCR 备用解析器未安装。")
            return
        paddle_dir.mkdir(parents=True, exist_ok=True)
        self._report("MinerU 未完成，正在使用本地 PaddleOCR 备用识别……", 0.95)
        env = recognition_environment("paddleenv", options.offline_only)
        env.update({
            "PADDLE_PDX_CACHE_HOME": str((MODEL_ROOT / "paddlex").resolve()),
            "HF_HOME": str((MODEL_ROOT / "huggingface").resolve()),
            "MODELSCOPE_CACHE": str((MODEL_ROOT / "modelscope").resolve()),
            "PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK": "True",
            "TEMP": str(PROJECT_ROOT / "data" / "temp"),
            "TMP": str(PROJECT_ROOT / "data" / "temp"),
        })
        if options.offline_only:
            env.update({"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"})
        Path(env["TEMP"]).mkdir(parents=True, exist_ok=True)
        command = runtime_command("paddleenv", "--paddle-pages", str(source_pdf), str(paddle_dir))
        log_path = paddle_dir.parent / "logs" / "paddleocr.log"
        if log_path.exists():
            shutil.copy2(log_path, log_path.with_name(f'paddleocr.previous_{time.time_ns()}.log'))
        with log_path.open("w", encoding="utf-8", errors="replace") as log:
            process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, env=env, creationflags=subprocess.CREATE_NO_WINDOW)
            log_position = 0
            completed = 0
            last_change = time.monotonic()
            last_emit = 0
            while process.poll() is None:
                if self.cancel_event.wait(0.5):
                    _stop_process_tree(process)
                    raise CancelledError("用户已取消 PaddleOCR 识别")
                try:
                    with log_path.open('rb') as reader:
                        reader.seek(log_position)
                        chunk = reader.read(256*1024)
                        log_position = reader.tell()
                    parsed = paddle_progress(chunk.decode('utf-8', errors='replace'), manifest['page_count'])
                    if parsed and parsed[0] > completed:
                        completed, total = parsed
                        last_change = time.monotonic()
                        manifest['paddle_progress'] = {'completed_pages':completed, 'total_pages':total}
                        _atomic_json(paddle_dir.parent/'manifest.json', manifest)
                        self._report(f'PaddleOCR｜日志报告第 {completed}/{total} 页｜文字/版面/公式/表格综合识别', 0.95+0.04*completed/total)
                        last_emit = time.monotonic()
                    if time.monotonic()-last_emit >= 10:
                        idle = int(time.monotonic()-last_change)
                        wait_text = f'距页输出更新 {idle} 秒' if completed else f'等待首个页结果 {idle} 秒'
                        self._report(f'PaddleOCR进程存活（不代表有新进展）｜已报告 {completed}/{manifest["page_count"]} 页｜{wait_text}', 0.95+0.04*completed/max(1,manifest['page_count']))
                        last_emit = time.monotonic()
                except OSError:
                    pass
        if process.returncode == 0:
            manifest["engines"]["paddleocr"] = "completed" if paddle_results_ready(paddle_dir, manifest["page_count"]) else "incomplete"
            if manifest['engines']['paddleocr'] == 'completed':
                manifest['paddle_progress'] = {'completed_pages':manifest['page_count'], 'total_pages':manifest['page_count']}
                self._report(f'PaddleOCR｜全部 {manifest["page_count"]} 页结果已保存｜开始核对与生成统一资料包', 0.99)
            else:
                manifest["warnings"].append("PaddleOCR 输出缺页或页码重复，未生成资料包。")
        else:
            manifest["engines"]["paddleocr"] = f"failed_exit_{process.returncode}"
            manifest.setdefault('engine_errors', {})['paddleocr'] = read_failure(log_path)
            self._report('PaddleOCR未完成：' + manifest['engine_errors']['paddleocr'], 0.94)
            manifest["warnings"].append(f"PaddleOCR 备用识别失败，退出码 {process.returncode}；基础保真结果仍然有效。")
