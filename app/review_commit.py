# SPDX-License-Identifier: AGPL-3.0-only
"""Publish a review as one recoverable change while holding the job lock."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
from uuid import uuid4

# Only generated files may be changed. Never copy the whole PDF or edit raw evidence.
FILES = (
    "ai_package/navigation/chapters.json", "ai_package/navigation/page_map.json",
    "ai_package/navigation/relations.json", "ai_package/navigation/review_candidates.json",
    "ai_package/navigation/contents.md", "ai_package/review/README.md",
    "ai_package/review/overrides.json", "ai_package/review/elements_effective.jsonl",
    "ai_package/index.json", "ai_package/integrity_report.json", "review/overrides.json",
)


def _path(base, name):
    path = base / name
    if path.resolve() != path or path.is_symlink():
        raise ValueError("复核文件路径重定向，已停止。")
    return path


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def recover(job: Path):
    """Rollback after a failed replacement or interrupted save. Safe to retry."""
    marker = _path(job, ".review-pending")
    if not marker.exists():
        return
    info = json.loads(marker.read_text(encoding="utf-8"))
    if not re.fullmatch(r"\.review-[a-f0-9]{32}", info["folder"]) or set(info["files"]) != set(FILES):
        raise ValueError("复核事务记录无效，保留现场，请检查备份。")
    work = _path(job, info["folder"])
    for name in reversed(FILES):
        target = _path(job, name)
        before, after = info["files"][name]
        current = _digest(target) if target.is_file() else None
        if current == before:
            continue
        if current != after:
            raise ValueError("复核文件已被其他程序改动，保留备份：" + name)
        if before is None:
            target.unlink()
        else:
            backup = _path(work, "old/" + name)
            if _digest(backup) != before:
                raise ValueError("复核备份校验失败：" + name)
            restored = _path(work, "restore.tmp")
            shutil.copyfile(backup, restored)
            os.replace(restored, target)
    marker.unlink()


@contextmanager
def staged_review(job: Path):
    marker = _path(job, ".review-pending")
    if marker.exists():
        raise RuntimeError("请先恢复未完成的复核。")
    work = job / (".review-" + uuid4().hex)
    work.mkdir()
    try:
        yield work / "new"
        versions = {}
        for name in FILES:
            live = _path(job, name)
            new = _path(work, "new/" + name)
            before = None
            if live.is_file():
                old = work / "old" / name
                old.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(live, old)
                before = _digest(old)
            versions[name] = (before, _digest(new))
        with (work / "journal").open("x", encoding="utf-8") as stream:
            json.dump({"folder": work.name, "files": versions}, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(work / "journal", marker)
        try:
            for name in FILES:
                live = _path(job, name)
                live.parent.mkdir(parents=True, exist_ok=True)
                os.replace(work / "new" / name, live)
            marker.unlink()
        except BaseException:
            recover(job)
            raise
    finally:
        if not marker.exists():
            shutil.rmtree(work, ignore_errors=True)
