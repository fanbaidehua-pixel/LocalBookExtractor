# SPDX-License-Identifier: AGPL-3.0-only
"""Create the shared evidence format from the embedded PDF layer, without OCR."""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pymupdf as fitz

from ai_package import build_ai_package


def _page_blocks(record, page):
    """Map unrotated PDF point coordinates into the rendered page frame."""
    blocks = []
    frame = page.rect

    def append(kind, rect, text=""):
        bounds = (fitz.Rect(rect) * page.rotation_matrix) & frame
        if bounds.is_empty or bounds.is_infinite:
            return
        box = [v / size for v, size in zip(bounds, (frame.width, frame.height) * 2)]
        blocks.append({"type": kind, "bbox": box, "content": text})

    for block in record["text_blocks"]:
        append("text", block["bbox"], block["text"])
    for image in record["images"]:
        for rect in image["placements"]:
            append("image", rect)
    for table in record["tables"]:
        if "bbox" in table:
            append("table", table["bbox"])
    # Approximate visual order only. Multi-column pages require review.
    blocks.sort(key=lambda block: (block["bbox"][1], block["bbox"][0]))
    return blocks


def build_native_package(source: Path, job: Path, manifest: dict, report, cancel):
    records = manifest["pages"]
    pages = []
    with fitz.open(source) as doc:
        if len(records) != len(doc):
            raise ValueError("原生页面检查点未齐，不能生成完整资料包。")
        for i, page in enumerate(doc):
            cancel()
            if records[i]["page"] != i + 1:
                raise ValueError("原生页面检查点顺序有误。")
            pages.append({"page_idx": i, "blocks": _page_blocks(records[i], page)})
    report("正在从 PDF 文字层生成可检索资料包（无 OCR）……", 0.79)
    with tempfile.TemporaryDirectory(dir=job) as tmp:
        middle = Path(tmp) / "middle_json.json"
        middle.write_text(json.dumps({"schema": "docvortex.middle", "producer": "pymupdf",
                                     "pages": pages}, ensure_ascii=False), encoding="utf-8")
        return build_ai_package(source, middle, middle.parent, job / "ai_package",
                                manifest["source"]["sha256"], crop_text_blocks=False,
                                progress_callback=report, cancel_check=cancel)
