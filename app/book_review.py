# SPDX-License-Identifier: AGPL-3.0-only
"""Local review overlays and isolated partial-recognition candidates."""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import subprocess
import time
from datetime import datetime
from pathlib import Path

from ai_package import validate_package
from record_io import json_rows
from review_commit import staged_review
from book_structure import write_navigation, apply_overrides, element_fingerprint
from config import MODEL_ROOT, PROJECT_ROOT
from portable_runtime import runtime_command, recognition_environment
from pipeline import CancelledError, _atomic_json, _locked_job, _sha256, _stop_process_tree


def read_records(package: Path):
    return list(json_rows(package / "elements.jsonl"))


def read_state(job: Path):
    manifest = json.loads((job / "manifest.json").read_text(encoding="utf-8"))
    path = job / "review" / "overrides.json"
    state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {
        "schema_version": 1, "source_sha256": manifest["source"]["sha256"], "elements": {}, "printed_pages": {}, "history": [], "element_fingerprints": {}}
    if state.get("source_sha256") != manifest["source"]["sha256"]:
        raise ValueError("复核记录与原PDF哈希不一致，停止应用修正。")
    return state


def effective_records(records, state):
    return apply_overrides(records, state)


def _refresh(job: Path, state=None):
    package = job / "ai_package"
    records = read_records(package)
    index = json.loads((package / "index.json").read_text(encoding="utf-8"))
    if state is None:
        state = read_state(job)
    if index["source_sha256"] != state["source_sha256"]:
        raise ValueError("资料包与复核记录来源不符，已停止。")
    effective = effective_records(records, state)
    with staged_review(job) as stage:
        changed = stage / "ai_package"
        navigation = write_navigation(changed, effective, index["page_count"], state)
        review_dir = changed / "review"
        review_dir.mkdir()
        (stage / "review").mkdir()
        _atomic_json(stage / "review" / "overrides.json", state)
        _atomic_json(review_dir / "overrides.json", state)
        (review_dir / "README.md").write_text(
            "# 复核层使用说明\n\n原始 elements.jsonl 始终保留。elements_effective.jsonl 是结合人工修正的视图，original_values保留被修正字段。\n"
            "overrides.json记录修正、撤销历史和元素指纹。原元素发生变化时旧修正保留但不自动应用。\n"
            "navigation/chapters.json、page_map.json、relations.json为章节/页码/关联候选，不是教材内容理解或知识点总结。\n"
            "印刷页码只观察或人工填写，不自动按固定偏移推断。局部重识别记录存于原任务review/reruns，未自动替换主元素。\n",
            encoding="utf-8")
        with (review_dir / "elements_effective.jsonl").open("w", encoding="utf-8") as stream:
            for record in effective:
                stream.write(json.dumps(record, ensure_ascii=False) + "\n")
        index["files"].update(navigation="navigation/", review_overrides="review/overrides.json",
                              effective_elements="review/elements_effective.jsonl",
                              review_guide="review/README.md")
        index["navigation_status"] = "candidate_outline"
        index["navigation_version"] = "0.6.0"
        _atomic_json(changed / "index.json", index)
        integrity = validate_package(package, changes=changed)
        if not integrity["passed"]:
            raise ValueError("导航更新验收失败：" + "；".join(integrity["errors"][:3]))
        _atomic_json(changed / "integrity_report.json", integrity)
    return navigation


class ReviewService:
    @_locked_job
    def refresh(self, manifest_path: Path):
        return _refresh(manifest_path.parent)

    @_locked_job
    def save(self, manifest_path: Path, element_id: str | None, patch: dict, printed_page: int | None = None,
             *, expected_fingerprint=None, expected_view=None):
        job = manifest_path.parent
        records = {r["id"]: r for r in read_records(job / "ai_package")}
        state = read_state(job)
        if printed_page is not None:
            count = json.loads((job / "ai_package" / "index.json").read_text(encoding="utf-8"))["page_count"]
            if not 1 <= printed_page <= count or set(patch) != {"label"}:
                raise ValueError("印刷页码修正参数不正确")
            bucket, key, value = "printed_pages", str(printed_page), str(patch["label"]).strip()
        else:
            if element_id not in records or not patch or not set(patch) <= {"type", "text", "caption"}:
                raise ValueError("元素编号或修正字段无效")
            if any(not isinstance(v, str) for v in patch.values()) or not patch.get("type", "text").strip():
                raise ValueError("修正应为文本，类型不能为空")
            bucket, key = "elements", element_id
            original = records[key]
            fingerprint = element_fingerprint(original)
            if ((expected_fingerprint is not None and expected_fingerprint != fingerprint)
                    or (expected_view is not None and
                        expected_view != element_fingerprint(effective_records([original], state)[0]))):
                raise ValueError("元素内容、位置或校正记录已变化，请重新载入并核对后再保存。")
            old_fingerprint = state.get("element_fingerprints", {}).get(key)
            prior = state[bucket].get(key, {}) if old_fingerprint in (None, fingerprint) else {}
            value = {**prior, **patch}
        state["history"].append({"at": datetime.now().astimezone().isoformat(), "action": "set", "bucket": bucket,
                                 "key": key, "previous": copy.deepcopy(state[bucket].get(key)), "value": value,
                                 "previous_fingerprint": state.get("element_fingerprints", {}).get(key) if bucket == "elements" else None})
        state[bucket][key] = value
        if bucket == "elements":
            state.setdefault("element_fingerprints", {})[key] = element_fingerprint(records[key])
        return _refresh(job, state)

    @_locked_job
    def undo(self, manifest_path: Path):
        job = manifest_path.parent
        state = read_state(job)
        pending = [i for i, event in enumerate(state["history"]) if event["action"] == "set" and not event.get("undone")]
        if not pending:
            raise ValueError("没有可撤销的修正")
        event = state["history"][pending[-1]]
        if event["previous"] is None:
            state[event["bucket"]].pop(event["key"], None)
        else:
            state[event["bucket"]][event["key"]] = event["previous"]
        if event["bucket"] == "elements":
            if event.get("previous_fingerprint"):
                state["element_fingerprints"][event["key"]] = event["previous_fingerprint"]
            else:
                state.setdefault("element_fingerprints", {}).pop(event["key"], None)
        event["undone"] = True
        state["history"].append({"at": datetime.now().astimezone().isoformat(), "action": "undo", "event_index": pending[-1]})
        return _refresh(job, state)


def parse_selected_pages(text: str, page_count: int) -> list[int]:
    pages = set()
    for term in text.replace("，", ",").split(","):
        term = term.strip()
        match = re.fullmatch(r"(\d+)(?:\s*-\s*(\d+))?", term)
        if not match:
            raise ValueError("页码格式示例：215 或 215-216,250；使用PDF页码")
        first, last = int(match[1]), int(match[2] or match[1])
        if first < 1 or last < first or last > page_count:
            raise ValueError(f"页码必须在1–{page_count}之间，且起点不能大于终点")
        if last - first > 19:
            raise ValueError("局部重识别每次最多20页，请分批处理")
        pages.update(range(first, last + 1))
    if len(pages) > 20:
        raise ValueError("局部重识别每次最多20页，请分批处理")
    return sorted(pages)


class PartialRecognizer:
    def __init__(self, callback=None):
        import threading
        self.cancel_event = threading.Event()
        self.callback = callback or (lambda message: None)

    def cancel(self):
        self.cancel_event.set()

    @_locked_job
    def run(self, manifest_path: Path, page_text: str, element_id: str | None = None):
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        job = manifest_path.parent
        source = (job / manifest["source"]["archived_path"]).resolve()
        if not source.is_relative_to(job) or not source.is_file() or _sha256(source) != manifest["source"]["sha256"]:
            raise ValueError("原PDF路径或SHA-256验证失败")
        pages = parse_selected_pages(page_text, int(manifest["page_count"]))
        record = None
        if element_id:
            record = next((r for r in read_records(job / "ai_package") if r["id"] == element_id), None)
            if not record or not record.get("crop_path"):
                raise ValueError("元素没有可用裁切图")
            source = (job / "ai_package" / record["crop_path"]).resolve()
            if not source.is_relative_to(job / "ai_package") or not source.is_file():
                raise ValueError("裁切路径无效")
            pages = [record["page"]]
        run_dir = job / "review" / "reruns" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        run_dir.mkdir(parents=True)
        if record:
            input_copy = run_dir / "input_crop.png"
            shutil.copy2(source, input_copy)
            source = input_copy
        log_path, zip_path = run_dir / "mineru.log", run_dir / "result.zip"
        command = runtime_command("mineruenv", "mineru-kit") + ["parse", str(source), "-o", str(zip_path), "--format", "zip", "--tier", "standard", "--ocr-mode", "ocr"]
        if not record:
            command += ["--pages", ",".join(map(str, pages))]
        env = recognition_environment("mineruenv", offline_only=True)
        env.update(HF_HOME=str(MODEL_ROOT / "huggingface"), HUGGINGFACE_HUB_CACHE=str(MODEL_ROOT / "huggingface" / "hub"),
                   MODELSCOPE_CACHE=str(MODEL_ROOT / "modelscope"), XDG_CACHE_HOME=str(MODEL_ROOT / "cache"),
                   TEMP=str(PROJECT_ROOT / "data" / "temp"), TMP=str(PROJECT_ROOT / "data" / "temp"),
                   HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
        metadata = {"status": "processing", "source_sha256": manifest["source"]["sha256"], "source_pdf_pages": pages,
                    "scope": "element_crop" if record else "selected_pages", "element_id": element_id,
                    "source_bbox_normalized": record.get("bbox_normalized") if record else None,
                    "input_sha256": _sha256(source),
                    "original_element_fingerprint": element_fingerprint(record) if record else None,
                    "note": "候选结果未替换主资料包。区域坐标相对输入裁切图，不是原页坐标。" if record else "候选结果未替换主资料包。"}
        _atomic_json(run_dir / "run.json", metadata)
        try:
            if self.cancel_event.is_set():
                raise CancelledError("局部识别已取消")
            started, last_emit = time.monotonic(), 0.0
            with log_path.open("w", encoding="utf-8") as log:
                process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, env=env,
                                           creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
                while process.poll() is None:
                    if self.cancel_event.wait(0.5):
                        _stop_process_tree(process)
                        raise CancelledError("局部识别已取消；主结果未改变")
                    now = time.monotonic()
                    if now - last_emit >= 5:
                        tail = log_path.read_text(encoding="utf-8", errors="replace")[-1800:]
                        latest = next((line.strip() for line in reversed(re.split(r"[\r\n]", tail)) if line.strip()), "等待模型输出")
                        self.callback(f"局部识别｜PDF页 {','.join(map(str,pages))}｜{int(now-started)}秒｜{latest[-220:]}")
                        last_emit = now
            if process.returncode != 0:
                raise RuntimeError(f"局部识别退出码 {process.returncode}，请查看 {log_path}")
            from pipeline import BookProcessor
            export = BookProcessor._extract_mineru_zip(zip_path, run_dir / "export")
            middle_path = export / "middle_json.json"
            middle = json.loads(middle_path.read_text(encoding="utf-8"))
            if len(middle.get("pages", [])) != len(pages):
                raise ValueError("局部输出页数不匹配，不能安全建立原书页码映射")
            # Preserve engine indices verbatim, and add an explicit ordinal mapping.
            indices = [p.get("page_idx") for p in middle["pages"]]
            if not record and set(indices) == {p - 1 for p in pages}:
                mapped_pages = [i + 1 for i in indices]
            elif indices == list(range(len(pages))):
                mapped_pages = pages
            else:
                raise ValueError("模型页码与所选页不匹配；保留输出但不建立不可靠映射")
            metadata["page_mapping"] = [{"output_position": i, "engine_page_idx": p.get("page_idx"), "source_pdf_page": mapped_pages[i]}
                                        for i, p in enumerate(middle["pages"])]
            warnings = [line for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines()
                        if "truncated due to length limit" in line.lower() or "bbox_fallback" in line.lower()]
            metadata.update(status="candidate_ready", warnings=warnings, elapsed_seconds=round(time.monotonic()-started, 2))
            _atomic_json(run_dir / "run.json", metadata)
            return run_dir
        except Exception as exc:
            metadata.update(status="cancelled" if isinstance(exc, CancelledError) else "failed", error=str(exc))
            _atomic_json(run_dir / "run.json", metadata)
            raise
