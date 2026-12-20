# SPDX-License-Identifier: AGPL-3.0-only
"""Conservative, evidence-linked navigation. Never rewrite OCR or join blocks."""
from __future__ import annotations

import json
import copy
import hashlib
import re
from collections import defaultdict
from pathlib import Path


def _has_continuation(value):
    if isinstance(value, dict):
        return bool(value.get("continues_prev")) or any(_has_continuation(v) for v in value.values())
    if isinstance(value, list):
        return any(_has_continuation(v) for v in value)
    return False


def _captions(value):
    result = []
    if isinstance(value, dict):
        if str(value.get("type", "")).endswith("_caption"):
            result.append(value)
        else:
            for child in value.values():
                result.extend(_captions(child))
    elif isinstance(value, list):
        for child in value:
            result.extend(_captions(child))
    return result


def _heading_level(text, model_level):
    if re.match(r"^(?:第\s*[一二三四五六七八九十百\d]+\s*[章节篇]|chapter\s+\w+|unit\s+\w+)", text, re.I):
        return 1, "explicit_numbering"
    match = re.match(r"^(\d+(?:\.\d+)+)\s*\S", text)
    if match:
        return min(6, len(match.group(1).split("."))), "explicit_numbering"
    if text in {"绪论", "前言", "序言", "参考文献", "附录"}:
        return 1, "heading_label"
    if isinstance(model_level, int) and 1 <= model_level <= 6:
        return model_level, "model_level"
    return 3, "fallback_candidate"


def derive_navigation(records: list[dict], page_count: int) -> dict:
    records = sorted(records, key=lambda r: (r["page"], r["order"]))
    by_page = defaultdict(list)
    for record in records:
        by_page[record["page"]].append(record)
    page_map = []
    for page in range(1, page_count + 1):
        candidates = [{"label": str(r.get("text") or "").strip(), "element_id": r["id"]}
                      for r in by_page[page] if r["type"] == "page_number" and str(r.get("text") or "").strip()]
        valid = [c for c in candidates if re.fullmatch(r"[\s·.\-—]*(?:\d{1,5}|[ivxlcdmIVXLCDM]{1,12})[\s·.\-—]*", c["label"])]
        labels = {re.sub(r"^[\s·.\-—]+|[\s·.\-—]+$", "", c["label"]) for c in valid}
        page_map.append({"pdf_page": page, "printed_label": next(iter(labels)) if len(labels) == 1 else None,
                         "status": "observed_unverified" if len(labels) == 1 else "ambiguous" if len(labels) > 1 else "unknown",
                         "evidence": candidates})
    nodes, stack, memberships, review = [], [], [], []
    for position, record in enumerate(records):
        text = str(record.get("text") or "").strip()
        if record["type"] in {"doc_title", "paragraph_title"} and text:
            # TOC entries are not reliable section starts in the book body.
            toc = bool(re.search(r"(?:/|\.{3,}|…{2,})\s*\d+\s*$", text))
            if not toc:
                level, reason = _heading_level(text, record.get("title_level") or record.get("source_block", {}).get("level"))
                while stack and stack[-1]["level"] >= level:
                    stack.pop()["end_position_exclusive"] = position
                node = {"id": "H-" + record["id"], "title": text, "level": level, "element_id": record["id"],
                        "parent_id": stack[-1]["id"] if stack else None, "pdf_page_start": record["page"],
                        "start_position": position, "end_position_exclusive": len(records), "status": "candidate",
                        "reason": reason, "printed_label": page_map[record["page"] - 1]["printed_label"]}
                nodes.append(node)
                stack.append(node)
        memberships.append({"element_id": record["id"], "heading_path": [n["id"] for n in stack]})
        if record["type"] == "code":
            review.append({"kind": "classification_candidate", "page": record["page"], "element_id": record["id"],
                           "detail": "识别为代码，请核对是否为实验步骤、排版文本或真正代码；未自动改分类。"})
    for node in nodes:
        end = max(node["start_position"], node["end_position_exclusive"] - 1)
        node["pdf_page_end"] = records[end]["page"]
    relations = []
    for record in records:
        if record["type"] in {"image", "chart", "table", "equation"}:
            children = _captions(record.get("source_block", {}))
            if children:
                relations.append({"kind": "embedded_caption", "from_id": record["id"], "caption_blocks": children,
                                  "status": "model_structure", "note": "模型结构中的归属，不等于已人工确认图注正确。"})
            neighbors = [r for r in by_page[record["page"]] if r["type"] in {"text", "paragraph_title"}]
            neighbors.sort(key=lambda r: abs(r["order"] - record["order"]))
            if neighbors:
                relations.append({"kind": "nearby_context", "from_id": record["id"], "candidate_ids": [r["id"] for r in neighbors[:2]],
                                  "status": "candidate", "note": "仅按阅读顺序邻近；不自动认为是图注。"})
        if _has_continuation(record.get("source_block", record)):
            previous = [r for r in by_page[record["page"] - 1] if r["type"] == record["type"]]
            relations.append({"kind": "cross_page_continuation", "from_id": record["id"],
                              "candidate_ids": [r["id"] for r in reversed(previous[-3:])], "status": "candidate",
                              "note": "模型标记延续；前页同类型末尾元素是候选，未合并原文。"})
    return {"chapters": {"schema_version": 1, "status": "candidate_outline", "nodes": nodes, "memberships": memberships,
                         "note": "编号与模型标题推导；章节边界、层级、目录误检需要复核。位置区间按元素顺序，页码区间可能重叠。"},
            "page_map": page_map, "relations": relations, "review_candidates": review}


def element_fingerprint(record):
    evidence = {key: record.get(key) for key in ("id", "page", "bbox_normalized", "text", "caption", "type")}
    return hashlib.sha256(json.dumps(evidence, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def apply_overrides(records, state):
    result = copy.deepcopy(records)
    for record in result:
        patch = state.get("elements", {}).get(record["id"])
        if patch:
            expected = state.get("element_fingerprints", {}).get(record["id"])
            if expected and expected != element_fingerprint(record):
                record["review_status"] = "stale_override_ignored"
                continue
            record["original_values"] = {key: record.get(key) for key in patch}
            record.update(patch)
            record["review_provenance"] = "user_override"
    return result


def write_navigation(root: Path, records: list[dict], page_count: int, state=None):
    navigation = derive_navigation(records, page_count)
    if state:
        for row in navigation["page_map"]:
            label = state.get("printed_pages", {}).get(str(row["pdf_page"]))
            if label is not None:
                row.update(printed_label=label, status="user_entered")
        labels = {row["pdf_page"]: row["printed_label"] for row in navigation["page_map"]}
        for node in navigation["chapters"]["nodes"]:
            node["printed_label"] = labels[node["pdf_page_start"]]
    for record in records:
        if record.get("review_status") == "stale_override_ignored":
            navigation["review_candidates"].append({"kind": "stale_override", "page": record["page"], "element_id": record["id"],
                                                      "detail": "元素内容或边界已变化；旧修正已保留但未自动应用，请重新复核。"})
    directory = root / "navigation"
    directory.mkdir(parents=True, exist_ok=True)
    for name, value in navigation.items():
        (directory / (name + ".json")).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = ["# 章节导航（候选，请复核）", "", "PDF页码和印刷页码分开记录。没有观察到印刷页码时留空，不推算。", ""]
    for node in navigation["chapters"]["nodes"]:
        lines.append("  " * (node["level"] - 1) + f"- [{node['title']}](../pages/page_{node['pdf_page_start']:04d}.md) · PDF {node['pdf_page_start']}–{node['pdf_page_end']} · 印刷页 {node['printed_label'] or '未知'} · {node['element_id']}")
    (directory / "contents.md").write_text("\n".join(lines), encoding="utf-8")
    return navigation
