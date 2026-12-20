# SPDX-License-Identifier: AGPL-3.0-only
"""Shared physical-line JSONL, review validation and spreadsheet exports."""
from __future__ import annotations

import csv
import json
import unicodedata
from itertools import zip_longest
from pathlib import Path

from book_structure import apply_overrides


def json_rows(path: Path):
    # splitlines() would treat a literal U+2028 inside a valid JSON string as a boundary.
    with path.open(encoding="utf-8-sig", newline="\n") as stream:
        for number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except ValueError as error:
                raise ValueError(f"{path.name} 第 {number} 行 JSON 无效") from error
            if not isinstance(item, dict):
                raise ValueError(f"{path.name} 第 {number} 行必须是对象")
            yield item


def inside(root, name):
    root = Path(root).resolve()
    if not isinstance(name, str) or not name:
        raise ValueError("资料包文件路径为空")
    target = (root / name).resolve()
    if not target.is_relative_to(root):
        raise ValueError("索引引用越界：" + name)
    return target


def review_state(package, index):
    files = index["files"]
    location = files.get("review_overrides")
    if not location:
        return None
    state = json.loads(inside(package, location).read_text(encoding="utf-8"))
    if not isinstance(state, dict) or state.get("source_sha256") != index.get("source_sha256"):
        raise ValueError("校正记录与来源不符")
    patches = state.get("elements", {})
    if not isinstance(patches, dict):
        raise ValueError("校正记录格式无效")
    for change in patches.values():
        if (not isinstance(change, dict) or change.keys() - {"text", "caption", "type"}
                or not all(isinstance(v, str) for v in change.values())
                or not change.get("type", "text").strip()):
            raise ValueError("校正字段无效")
    return state


def checked_view(package, index, *, changes=None):
    """Read corrected rows only when they correspond to the original evidence."""
    if (package.parent / ".review-pending").exists():
        raise ValueError("复核正在提交或曾中断，请先重新打开复核窗口。")
    files = index["files"]
    raw = inside(package, files.get("elements", "elements.jsonl"))
    effective = files.get("effective_elements")
    if not effective:
        if files.get("review_overrides"):
            raise ValueError("资料包缺少人工校正视图")
        yield from json_rows(raw)
        return
    target = inside(changes or package, effective)
    # Early lightweight indexes have no declared record count or review ledger.
    if "element_count" not in index and not files.get("review_overrides"):
        yield from json_rows(target)
        return
    state = review_state(changes or package, index)
    seen = set()
    for original, view in zip_longest(json_rows(raw), json_rows(target)):
        if original is None or view is None:
            raise ValueError("人工校正视图与原始元素数量不一致，请从复核记录重建。")
        ident = original.get("id")
        if (not isinstance(ident, str) or not ident or ident in seen or view.get("id") != ident
                or type(view.get("page")) is not int or view["page"] != original.get("page")
                or not 1 <= view["page"] <= index["page_count"]):
            raise ValueError("人工校正视图的编号、顺序或页码不一致")
        seen.add(ident)
        if state is not None:
            if view != apply_overrides([original], state)[0]:
                raise ValueError("人工校正内容与复核记录不一致：" + ident)
        else:
            editable = {"text", "caption", "type", "original_values", "review_provenance", "review_status"}
            if any(original.get(k) != view.get(k) for k in (original.keys() | view.keys()) - editable):
                raise ValueError("校正视图修改了受保护的原始字段：" + ident)
            if (any(view.get(k) is not None and not isinstance(view[k], str) for k in ("text", "caption"))
                    or not isinstance(view.get("type"), str) or not view["type"].strip()):
                raise ValueError("人工校正字段类型无效：" + ident)
        yield view
    if len(seen) != index["element_count"]:
        raise ValueError("校正视图元素数量与索引不符")


def spreadsheet_cell(value):
    if not isinstance(value, str):
        return value
    prefix = unicodedata.normalize("NFKC", value).lstrip(" \t\r\n\v\f\ufeff")
    if prefix.startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")):
        return "'" + value
    return value


def write_table(path, rows):
    """Keep raw cells separately. CSV is a quoted display copy for spreadsheets."""
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream, quoting=csv.QUOTE_ALL)
        writer.writerows([spreadsheet_cell(cell) for cell in row] for row in rows)
