# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import json
import os
import re
import shutil
import hashlib
import math
import time
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import pymupdf as fitz
from book_structure import write_navigation, apply_overrides
from record_io import checked_view, json_rows


VISUAL_TYPES = {"image", "table", "chart", "equation", "code"}


def _text_content(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(_text_content(item) for item in value)
    if not isinstance(value, dict):
        return ""
    content = value.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        separator = "\n" if value.get("type") in {"list", "index", "image", "table", "chart", "code"} else ""
        return separator.join(part for part in (_text_content(item) for item in content) if part)
    return ""


def _first_image_path(value: Any) -> str | None:
    if isinstance(value, dict):
        image_path = value.get("image_path")
        if isinstance(image_path, str) and image_path:
            return image_path
        for child in value.values():
            found = _first_image_path(child)
            if found:
                return found
    elif isinstance(value, list):
        for child in value:
            found = _first_image_path(child)
            if found:
                return found
    return None


def _caption_text(block: dict) -> str:
    captions = []
    for child in block.get("content", []):
        if isinstance(child, dict) and str(child.get("type", "")).endswith("_caption"):
            text = _text_content(child).strip()
            if text:
                captions.append(text)
    return "\n".join(captions)


def _safe_bbox(raw: Any) -> tuple[float, float, float, float] | None:
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        return None
    try:
        x0, y0, x1, y1 = (float(value) for value in raw)
    except (TypeError, ValueError):
        return None
    if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
        return None
    return x0, y0, x1, y1


def _annotation_label_rect(page_rect, element_rect):
    values = tuple(page_rect) + tuple(element_rect)
    if not all(math.isfinite(value) for value in values) or page_rect.is_empty:
        return None
    width, height = min(110, page_rect.width), min(12, page_rect.height)
    if width < 1 or height < 1:
        return None
    left = min(max(element_rect.x0, page_rect.x0), page_rect.x1-width)
    top = element_rect.y0-height if element_rect.y0-height >= page_rect.y0 else element_rect.y0
    top = min(max(top, page_rect.y0), page_rect.y1-height)
    result = fitz.Rect(left, top, left+width, top+height)
    return result if not result.is_empty and not result.is_infinite else None


def _prepare_output(output_dir: Path) -> Path:
    staging = output_dir.with_name(f".{output_dir.name}.building")
    staging.mkdir(parents=True, exist_ok=True)
    return staging


def _commit_output(staging: Path, output_dir: Path) -> None:
    def replace_with_retry(source, target):
        for attempt in range(20):
            try:
                os.replace(source, target)
                return
            except PermissionError:
                if attempt == 19:
                    raise
                time.sleep(min(0.15 * (attempt + 1), 0.5))
    backup = None
    if output_dir.exists():
        timestamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        backup = output_dir.with_name(f"{output_dir.name}.previous_{timestamp}")
        replace_with_retry(output_dir, backup)
    try:
        replace_with_retry(staging, output_dir)
    except Exception:
        if backup is not None and not output_dir.exists():
            replace_with_retry(backup, output_dir)
        raise


def validate_package(root: Path, *, changes: Path | None = None) -> dict:
    """Check portable evidence references before committing any package."""
    root = root.resolve()
    index = json.loads(((changes or root) / "index.json").read_text(encoding="utf-8"))
    errors = []
    checked = 0
    def check(relative):
        nonlocal checked
        if not relative:
            return
        checked += 1
        base = changes if changes and relative.startswith(("navigation/", "review/")) else root
        target = (base / relative).resolve()
        if not target.is_relative_to(base) or not target.exists():
            errors.append(f"缺失或越界引用：{relative}")
    for path in index["files"].values():
        check(path)
    records = list(json_rows(root / "elements.jsonl"))
    if index["files"].get("effective_elements") or index["files"].get("review_overrides"):
        try:
            for _ in checked_view(root, index, changes=changes):
                pass
        except (ValueError, TypeError, KeyError, AttributeError, OSError) as exc:
            errors.append(f"校正视图未通过校验：{exc}")
    for record in records:
        if type(record.get("page")) is not int or not 1 <= record["page"] <= index["page_count"]:
            errors.append("元素页码超出范围")
        check(record.get("crop_path"))
        check(record.get("mineru_asset_path"))
    def check_nested_assets(value):
        if isinstance(value, dict):
            check(value.get("image_path"))
            for child in value.values():
                check_nested_assets(child)
        elif isinstance(value, list):
            for child in value:
                check_nested_assets(child)
    check_nested_assets(json.loads((root / "metadata" / "middle_json.json").read_text(encoding="utf-8")))
    for page in range(1, index["page_count"] + 1):
        check(f"source/pages/page_{page:04d}.png")
        check(f"pages/page_{page:04d}.md")
        note = root / "pages" / f"page_{page:04d}.md"
        if note.exists():
            for link in re.findall(r"\]\((\.\./(?:source/pages|crops)/[^)]+)\)", note.read_text(encoding="utf-8")):
                check(os.path.relpath(note.parent / link, root))
    if len(records) != index["element_count"] or len({r["id"] for r in records}) != len(records):
        errors.append("元素计数或编号唯一性不正确")
    navigation = (changes or root) / "navigation"
    if navigation.exists():
        ids = {r["id"] for r in records}
        chapters = json.loads((navigation / "chapters.json").read_text(encoding="utf-8"))
        heading_ids = {n["id"] for n in chapters["nodes"]}
        for node in chapters["nodes"]:
            if node["element_id"] not in ids or (node["parent_id"] and node["parent_id"] not in heading_ids):
                errors.append("章节引用无效：" + node["id"])
            if not 1 <= node["pdf_page_start"] <= node["pdf_page_end"] <= index["page_count"]:
                errors.append("章节页码范围无效：" + node["id"])
        page_map = json.loads((navigation / "page_map.json").read_text(encoding="utf-8"))
        if [r["pdf_page"] for r in page_map] != list(range(1, index["page_count"] + 1)):
            errors.append("PDF与印刷页码映射不完整")
        for relation in json.loads((navigation / "relations.json").read_text(encoding="utf-8")):
            if relation["from_id"] not in ids or any(candidate not in ids for candidate in relation.get("candidate_ids", [])):
                errors.append("关联引用无效：" + relation["from_id"])
    return {"passed": not errors, "checked_references": checked, "errors": errors}


def build_ai_package(
    source_pdf: Path,
    middle_json_path: Path,
    mineru_export_dir: Path,
    output_dir: Path,
    source_sha256: str,
    crop_dpi: int = 200,
    crop_text_blocks: bool = True,
    create_annotated_pdf: bool = True,
    progress_callback: Callable[[str, float], None] | None = None,
    cancel_check: Callable[[], None] | None = None,
) -> dict:
    """Create an evidence-first package for local review and retrieval."""
    source_pdf = source_pdf.resolve()
    middle = json.loads(middle_json_path.read_text(encoding="utf-8"))
    if middle.get("schema") != "docvortex.middle" or not isinstance(middle.get("pages"), list):
        raise ValueError("MinerU middle_json 格式不受支持")
    with fitz.open(source_pdf) as source:
        expected_pages = source.page_count
    page_ids = set()
    for item in middle["pages"]:
        number = item.get("page_idx") if isinstance(item, dict) else None
        if type(number) is not int or not 0 <= number < expected_pages or number in page_ids:
            raise ValueError("识别结果页码缺失、重复或越界，保留原输出供复核。")
        if not isinstance(item.get("blocks"), list) or any(not isinstance(b, dict) for b in item["blocks"]):
            raise ValueError(f"第 {number + 1} 页元素结构无效")
        page_ids.add(number)
    if not expected_pages or len(page_ids) != expected_pages:
        raise ValueError("识别结果缺页，无法建立可靠的 PDF 页码映射。")

    fingerprint = hashlib.sha256(middle_json_path.read_bytes()).hexdigest() + f":{source_sha256}:{crop_dpi}:{crop_text_blocks}:{create_annotated_pdf}"
    staging = _prepare_output(output_dir)
    config_path = staging / ".build_fingerprint"
    if staging.exists() and any(staging.iterdir()) and (not config_path.exists() or config_path.read_text() != fingerprint):
        staging.rename(staging.with_name(staging.name + ".previous_" + datetime.now().strftime("%Y%m%d-%H%M%S-%f")))
        staging.mkdir()
    config_path.write_text(fingerprint)
    crop_root = staging / "crops"
    page_notes = staging / "pages"
    crop_root.mkdir(exist_ok=True)
    page_notes.mkdir(exist_ok=True)
    (staging / "source" / "pages").mkdir(parents=True, exist_ok=True)
    (staging / "metadata").mkdir(exist_ok=True)
    (staging / "assets").mkdir(exist_ok=True)
    shutil.copy2(source_pdf, staging / "source" / "original.pdf")
    portable_middle = json.loads(json.dumps(middle))
    def copy_assets(value):
        if isinstance(value, dict):
            path = value.get("image_path")
            if isinstance(path, str) and path:
                candidate = (mineru_export_dir / path).resolve()
                if not candidate.is_relative_to(mineru_export_dir.resolve()) or not candidate.is_file():
                    raise ValueError(f"模型素材缺失或路径越界：{path}")
                name = hashlib.sha256(path.encode()).hexdigest()[:16] + "_" + candidate.name
                target = staging / "assets" / name
                if not target.exists():
                    shutil.copy2(candidate, target)
                value["image_path"] = "assets/" + name
            for child in value.values():
                copy_assets(child)
        elif isinstance(value, list):
            for child in value:
                copy_assets(child)
    copy_assets(portable_middle)
    (staging / "metadata" / "middle_json.json").write_text(json.dumps(portable_middle, ensure_ascii=False), encoding="utf-8")
    portable_pages = {page["page_idx"]: page for page in portable_middle["pages"]}
    old_index_path = output_dir / "index.json"
    reuse_crops = False
    old_records = {}
    if old_index_path.exists():
        old_index = json.loads(old_index_path.read_text(encoding="utf-8"))
        reuse_crops = old_index.get("source_sha256") == source_sha256 and old_index.get("storage_policy", {}).get("crop_dpi", 200) == crop_dpi
        if (output_dir / "elements.jsonl").is_file():
            old_records = {r["id"]: r for r in json_rows(output_dir / "elements.jsonl")}
    records: list[dict] = []
    type_counts: dict[str, int] = {}

    if middle.get("producer", "mineru") != "pymupdf" and not any(p["blocks"] for p in portable_pages.values()):
        raise ValueError("识别结果中没有可用元素，已停止提交。")
    # Release both handles on cancellation, failed rendering and normal exit.
    with fitz.open(source_pdf) as document, (fitz.open() if create_annotated_pdf else nullcontext()) as annotated:
        for page_idx in range(document.page_count):
            if cancel_check:
                cancel_check()
            source_page = document[page_idx]
            blocks = portable_pages[page_idx]["blocks"]
            page_image = staging / "source" / "pages" / f"page_{page_idx + 1:04d}.png"
            existing_page = output_dir.parent / "pages" / page_image.name
            if existing_page.is_file():
                try:
                    fitz.Pixmap(str(existing_page))
                    shutil.copy2(existing_page, page_image)
                except Exception:
                    source_page.get_pixmap(dpi=crop_dpi, alpha=False).save(page_image)
            else:
                source_page.get_pixmap(dpi=crop_dpi, alpha=False).save(page_image)
            note_lines = [f"# 第 {page_idx + 1} 页", "", f"- [原始页面](../source/pages/page_{page_idx + 1:04d}.png)", ""]

            overlay_page = None
            if annotated is not None:
                # Normalize a copy only. Both text and annotations then live
                # in the same displayed coordinate system as the preview.
                annotated.insert_pdf(document, from_page=page_idx, to_page=page_idx,
                                     links=False, annots=False, widgets=False,
                                     final=int(page_idx == document.page_count - 1))
                overlay_page = annotated[-1]
                if overlay_page.rotation:
                    overlay_page.remove_rotation()
            for order, block in enumerate(blocks, start=1):
                if not isinstance(block, dict):
                    continue
                block_type = str(block.get("type", "unknown"))
                element_id = f"P{page_idx + 1:04d}-E{order:04d}"
                bbox = _safe_bbox(block.get("bbox"))
                text = _text_content(block).strip()
                caption = _caption_text(block)
                image_path = _first_image_path(block)
                asset_path = None
                if image_path:
                    asset_path = image_path
                crop_path = None
                bbox_points = None
                if bbox:
                    x0, y0, x1, y1 = bbox
                    rect = fitz.Rect(
                        x0 * source_page.rect.width,
                        y0 * source_page.rect.height,
                        x1 * source_page.rect.width,
                        y1 * source_page.rect.height,
                    ) & source_page.rect
                    if not rect.is_empty and rect.width >= 1 and rect.height >= 1:
                        group = block_type if block_type in VISUAL_TYPES else "text"
                        bbox_points = [round(value, 3) for value in (rect.x0, rect.y0, rect.x1, rect.y1)]
                        should_crop = (group in VISUAL_TYPES and asset_path is None) or crop_text_blocks
                        if should_crop:
                            group_dir = crop_root / group
                            group_dir.mkdir(exist_ok=True)
                            crop_file = group_dir / f"{element_id}.png"
                            dpi = max(crop_dpi, 180) if group in VISUAL_TYPES else crop_dpi
                            previous_crop = output_dir / crop_file.relative_to(staging)
                            previous_record = old_records.get(element_id, {})
                            if crop_file.exists():
                                try:
                                    fitz.Pixmap(str(crop_file))
                                except Exception:
                                    source_page.get_pixmap(clip=rect, dpi=dpi, alpha=False).save(crop_file)
                            elif reuse_crops and previous_crop.is_file() and previous_record.get("bbox_points") == bbox_points and previous_record.get("type") == block_type:
                                try:
                                    fitz.Pixmap(str(previous_crop))
                                    shutil.copy2(previous_crop, crop_file)
                                except Exception:
                                    source_page.get_pixmap(clip=rect, dpi=dpi, alpha=False).save(crop_file)
                            else:
                                source_page.get_pixmap(clip=rect, dpi=dpi, alpha=False).save(crop_file)
                            crop_path = crop_file.relative_to(staging).as_posix()
                        if overlay_page is not None:
                            overlay_page.draw_rect(rect, color=(0.12, 0.45, 0.95), width=0.8, overlay=True)
                            label_rect = _annotation_label_rect(overlay_page.rect, rect)
                            if label_rect is not None:
                                written = overlay_page.insert_textbox(label_rect, f"{element_id} {block_type}", fontsize=6,
                                    color=(0.8, 0.05, 0.05), overlay=True)
                                if written < 0:
                                    overlay_page.insert_textbox(label_rect, element_id, fontsize=5,
                                        color=(0.8, 0.05, 0.05), overlay=True)
                record = {
                    "id": element_id,
                    "page": page_idx + 1,
                    "order": order,
                    "type": block_type,
                    "sub_type": block.get("sub_type"),
                    "bbox_normalized": list(bbox) if bbox else None,
                    "bbox_points": bbox_points,
                    "crop_path": crop_path,
                    "mineru_asset_path": asset_path,
                    "caption": caption or None,
                    "text": text or None,
                    "provenance": {"pymupdf": "native_pdf", "paddleocr": "paddleocr_layout_inference"}.get(middle.get("producer"), "mineru_layout_inference"),
                    "raw_block_index": block.get("index"),
                    "title_level": block.get("level"),
                    "continues_prev": block.get("continues_prev", False),
                    "source_block": block,
                }
                records.append(record)
                type_counts[block_type] = type_counts.get(block_type, 0) + 1
                note_lines.extend([f"## {element_id} · {block_type}", ""])
                if crop_path:
                    note_lines.append(f"![{element_id}](../{crop_path})")
                if caption:
                    note_lines.append(f"- 图注/表注：{caption}")
                if text:
                    note_lines.extend(["", text])
                note_lines.append("")
            (page_notes / f"page_{page_idx + 1:04d}.md").write_text("\n".join(note_lines), encoding="utf-8")
            if progress_callback and (page_idx == 0 or (page_idx + 1) % 5 == 0 or page_idx + 1 == document.page_count):
                progress_callback(
                    f"AI资料包｜裁切第 {page_idx + 1}/{document.page_count} 页｜已生成 {len(records)} 个元素",
                    0.95 + 0.04 * (page_idx + 1) / document.page_count,
                )

        if annotated is not None:
            if progress_callback:
                progress_callback("AI资料包｜正在写入整书标注 PDF……", 0.992)
            temporary_annotation = staging / "annotated_layout.building.pdf"
            annotated.save(temporary_annotation, garbage=3, deflate=True)
            os.replace(temporary_annotation, staging / "annotated_layout.pdf")
    with (staging / "elements.jsonl").open("w", encoding="utf-8") as stream:
        for record in records:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")

    index = {
        "schema": "local-book-ai-package",
        "schema_version": 2,
        "recognition_engine": middle.get("producer", "mineru"),
        "created_at": datetime.now().astimezone().isoformat(),
        "source_sha256": source_sha256,
        "page_count": page_idx + 1,
        "element_count": len(records),
        "element_type_counts": type_counts,
        "coordinate_system": "bbox_normalized uses top-left origin and 0..1 values",
        "files": {
            "elements": "elements.jsonl",
            "page_notes": "pages/",
            "crops": "crops/",
            "annotated_layout": "annotated_layout.pdf" if create_annotated_pdf else None,
            "mineru_middle_json": "metadata/middle_json.json",
            "original_pdf": "source/original.pdf",
            "original_pages": "source/pages/",
            "assets": "assets/",
        },
        "storage_policy": {
            "text_block_crops": crop_text_blocks,
            "annotated_layout_pdf": create_annotated_pdf,
            "visual_assets_are_reused_when_available": False,
            "self_contained": True,
            "crop_dpi": crop_dpi,
        },
    }
    issues = []
    log_path = output_dir.parent / "logs" / "mineru.log"
    if log_path.is_file():
        for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if "truncated due to length limit" in line.lower() or "bbox_fallback" in line.lower():
                page_match = re.search(r"page_idx=(\d+)", line)
                issues.append({"kind": "model_warning", "detail": line.strip(), "page": int(page_match.group(1)) + 1 if page_match else None,
                               "note": "日志未可靠定位时不猜测页码；需对照原件复核。"})
    for record in records:
        if not record["bbox_normalized"]:
            issues.append({"kind": "missing_bbox", "element_id": record["id"], "page": record["page"]})
    if middle.get("producer") == "pymupdf":
        text_pages = {r["page"] for r in records if r["type"] == "text" and r["text"]}
        for page_number in range(1, index["page_count"] + 1):
            if page_number not in text_pages:
                issues.append({"kind": "no_native_text", "page": page_number,
                               "note": "本页未提取到 PDF 文字，未执行 OCR。"})
    index["review"] = {"required": bool(issues), "issues": issues, "ocr_accuracy_verified": False}
    if middle.get('producer') == 'paddleocr':
        raw_root = middle_json_path.parent.parent
        raw_target = staging / 'metadata/paddleocr_raw'
        raw_target.mkdir(parents=True, exist_ok=True)
        for raw_file in raw_root.rglob('*_res.json'):
            relative = raw_file.relative_to(raw_root)
            target = raw_target / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(raw_file, target)
        index['files']['paddleocr_raw_results'] = 'metadata/paddleocr_raw'
        index['review']['required'] = True
        index['review']['issues'].append({'kind':'paddle_coordinate_mapping', 'note':'Paddle预处理坐标归一化映射，需核对原页和裁切；原始JSON已保留。'})
    existing_review = output_dir.parent / "review" / "overrides.json"
    review_state = None
    if existing_review.is_file():
        review_state = json.loads(existing_review.read_text(encoding="utf-8"))
        if review_state.get("source_sha256") != source_sha256:
            raise ValueError("人工修正的来源哈希不一致，不能混入本资料包")
        (staging / "review").mkdir(exist_ok=True)
        shutil.copy2(existing_review, staging / "review" / "overrides.json")
        index["files"]["review_overrides"] = "review/overrides.json"
        effective = apply_overrides(records, review_state)
        with (staging / "review" / "elements_effective.jsonl").open("w", encoding="utf-8") as stream:
            for record in effective:
                stream.write(json.dumps(record, ensure_ascii=False) + "\n")
        index["files"]["effective_elements"] = "review/elements_effective.jsonl"
    else:
        effective = records
    write_navigation(staging, effective, index["page_count"], review_state)
    index["files"]["navigation"] = "navigation/"
    index["navigation_status"] = "candidate_outline"
    (staging / "review_issues.json").write_text(json.dumps(index["review"], ensure_ascii=False, indent=2), encoding="utf-8")
    package_bytes_before_index = sum(path.stat().st_size for path in staging.rglob("*") if path.is_file())
    job_root = output_dir.parent
    existing_job_bytes = sum(
        path.stat().st_size
        for path in job_root.rglob("*")
        if path.is_file() and not path.is_relative_to(staging) and not path.is_relative_to(output_dir)
        and not any(part.startswith("ai_package.previous_") for part in path.parts)
    )
    budget_bytes = max(len(middle["pages"]), 1) * (5 * 1024**3) / 500
    index["storage_audit"] = {
        "package_bytes_before_index": package_bytes_before_index,
        "existing_task_bytes_before_package": existing_job_bytes,
        "estimated_total_task_bytes_after_package": existing_job_bytes + package_bytes_before_index,
        "budget_bytes_at_5GiB_per_500_pages": round(budget_bytes),
        "within_budget": existing_job_bytes + package_bytes_before_index <= budget_bytes,
        "note": "预算按整个任务目录估算，包含原始PDF、逐页图、MinerU结果与AI资料包。",
    }
    (staging / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
    (staging / "README.md").write_text(
        "# 全书资料包\n\n"
        "本目录包含原文副本、页图及提取结果。对外分享前先检查权限和隐私。\n\n"
        "- `index.json`：全书统计、来源哈希和文件入口。\n"
        "- `elements.jsonl`：每个元素一行，含稳定编号、页码、类型、坐标、文字、图注和裁切图。\n"
        "- `pages/`：按页组织的可读 Markdown。\n"
        "- `crops/`：按所选模式保存的元素裁切图。原生文字模式不裁切文字块。\n"
        "- `annotated_layout.pdf`：完整标注版，显示元素编号和边界框。\n"
        "- `source/`：原PDF和逐页PNG；`assets/`：模型素材；本目录可独立打包，不依赖外部目录。\n"
        "- `metadata/middle_json.json`：结构化解析记录，image_path 相对于本资料包根目录。\n"
        "- `source_block`：保留嵌套公式、图注、脚注、坐标和跨页标志；不要只读扁平TXT。\n\n"
        "- `navigation/`：候选章节树、PDF/印刷页码映射、图注和跨页关联；候选不是已确认事实。\n"
        "- `review/overrides.json`（如有）：可撤销人工修正，原elements.jsonl不覆盖；阅读时结合修正。\n\n"
        "200 DPI PNG是无损编码的渲染图，不等于原始扫描分辨率。原PDF是最终保真证据。\n\n"
        "注意：原 PDF 和页面图像属于保真证据；请按 index.json 的 recognition_engine 区分文字层和 OCR，逐项核对文字、元素类型与边界。\n",
        encoding="utf-8",
    )
    if progress_callback:
        progress_callback("AI资料包｜正在核对索引并提交结果……", 0.998)
    integrity = validate_package(staging)
    (staging / "integrity_report.json").write_text(json.dumps(integrity, ensure_ascii=False, indent=2), encoding="utf-8")
    if not integrity["passed"]:
        raise ValueError("资料包自动验收失败：" + "; ".join(integrity["errors"][:5]))
    if cancel_check:
        cancel_check()
    _commit_output(staging, output_dir)
    return index
