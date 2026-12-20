# SPDX-License-Identifier: AGPL-3.0-only
"""Local workflow helpers: suggestions are not semantic AI judgments."""
from datetime import datetime
from pathlib import Path
import json
import traceback


def preferred_task(paths):
    """Suggest only one unfinished task; never silently choose among several."""
    candidates = []
    for path in paths:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("status") in {"cancelled", "failed", "running", "processing", "pending"}:
                candidates.append(path)
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    return candidates[0] if len(candidates) == 1 else None


def task_from_folder(folder):
    root = Path(folder)
    if not root.is_dir():
        raise ValueError("这个文件夹已经不存在，请重新选择任务文件夹。")
    for path in (root / "manifest.json", root.parent / "manifest.json"):
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or "status" not in data:
                raise ValueError("这个目录的任务记录不完整，请选择具体书籍或课件的任务文件夹。")
            return path
    raise ValueError("未找到任务记录。请选择那本书的输出文件夹，或它里面的ai_package文件夹，不要选择全部书籍的总目录。")


def error_advice(error):
    text = str(error).lower()
    if 'text box must be finite' in text:
        return "资料包标注生成失败", "识别结果仍保留，这不是仍在识别。请使用修复页边界后的版本继续原任务，无需重新导入原PDF；诊断记录包含出错位置。"
    if any(word in text for word in ('offline mode', 'hf_hub_offline', 'cannot reach', 'connectionerror', 'model is not ready')):
        from engine_support import failure_reason
        return "模型加载或访问未成功", failure_reason(str(error))
    if isinstance(error, PermissionError):
        return "文件暂时无法写入", "关闭正在占用结果文件的程序，确认输出目录可写，再从资料列表继续。不要删除已有结果。"
    if isinstance(error, OSError) and getattr(error, "errno", None) == 28:
        return "磁盘空间不足", "先释放输出盘空间，再继续原任务；已完成页面保留，不必重新导入。"
    if isinstance(error, FileNotFoundError):
        return "需要的文件或组件不存在", "确认软件已完整解压、原任务文件夹未被移动或删除；查看诊断记录中的具体缺失路径。"
    if "powerpoint" in text or "com" in text and "转换" in text:
        return "课件转换未成功", "检查本机PowerPoint是否可用；也可以手动把课件导出PDF后导入。其他PDF功能不受此限制。"
    if "model" in text or "模型" in text:
        return "识别模型没有成功加载", "先运行启动前检测并检查models文件夹。不自动下载或降低识别质量；已有资料仍可查看。"
    return "这一步没有完成", "原件和已写入的结果不会主动删除。刷新资料列表继续原任务；诊断记录可能包含个人路径和文件名，请勿直接公开。"


def save_diagnostic(error, log_root):
    title, advice = error_advice(error)
    detail = "".join(traceback.format_exception(type(error), error, error.__traceback__))
    record = {"title": title, "advice": advice, "technical": f"{type(error).__name__}: {error}", "traceback": detail}
    try:
        folder = Path(log_root) / "diagnostics"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / (datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".txt")
        path.write_text(f"{title}\n{advice}\n\n{detail}", encoding="utf-8-sig")
        record["path"] = str(path)
    except OSError:
        record["path"] = None
    return record


def resume_with_retry(processor, manifest, notify):
    """Retry only a Windows sharing/lock violation once, from checkpoints."""
    try:
        return processor.resume(manifest)
    except OSError as error:
        if getattr(error, "winerror", None) not in {32, 33}:
            raise
        notify("文件被短暂占用，稍等后从已保存进度重试一次……", 0.0)
        if processor.cancel_event.wait(1.0):
            from pipeline import CancelledError
            raise CancelledError("用户已取消恢复重试")
        return processor.resume(manifest)
