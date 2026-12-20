# SPDX-License-Identifier: AGPL-3.0-only
"""Offline, bounded capability smoke checks, not a promise of OCR accuracy."""
from __future__ import annotations

import json
import os
from pathlib import Path
import platform
import queue
import subprocess
import tempfile
import threading
import time
from datetime import datetime

from portable_runtime import ROOT, runtime_command, engine_available


def probe(environment: str, recognition: bool = False) -> None:
    # Probes must never download weights or send user documents anywhere.
    import socket
    def deny_network(*args, **kwargs):
        raise OSError("环境检测禁止联网")
    socket.socket.connect = deny_network
    socket.socket.connect_ex = deny_network
    if environment == "appenv":
        import pymupdf as fitz
        from PIL import Image
        import tkinter as tk
        import main  # Check all actual GUI dependencies before opening the main app.
        document = fitz.open()
        page = document.new_page(width=100, height=100)
        page.insert_text((10, 30), "Local check")
        assert "Local check" in page.get_text()
        pix = page.get_pixmap()
        Image.open(__import__("io").BytesIO(pix.tobytes("png"))).load()
        document.close()
        window = tk.Tk()
        window.withdraw()
        window.update()
        window.destroy()
        result = {"detail": "界面依赖、PDF文字/页面渲染、PNG读取实测通过"}
    else:
        from importlib.metadata import entry_points
        name = "mineru-kit" if environment == "mineruenv" else "paddleocr"
        list(entry_points(group="console_scripts", name=name))[0].load()
        if environment == "mineruenv":
            # Installed MinerU supports ONNX/llama.cpp too: torch is not mandatory.
            from mineru.parser.tier import ensure_tier_runtime_dependencies
            from mineru.model.runtime.device import resolve_small_model_backend
            from mineru.config import config
            ensure_tier_runtime_dependencies("standard")
            import onnxruntime
            result = {"detail": f"MinerU标准档入口与依赖导入通过；小模型后端={resolve_small_model_backend()}，ONNX可用提供器={onnxruntime.get_available_providers()}。未加载权重或验证显卡推理。",
                      "gpu_ok": None, "vlm_server_configured": bool(config.model.vlm.server_url)}
            remote = result["vlm_server_configured"] or config.llm_aided.features.title_leveling or config.llm_aided.features.cross_page_table_cell_merge
            if remote:
                result["status"] = "unverified"
                result["detail"] += " 检测到远程模型配置，已停用此引擎的解析功能。"
            if recognition:
                if remote:
                    raise RuntimeError("单页实测仅允许本地模型；检测到服务地址配置，不连接外部服务。")
                from PIL import Image, ImageDraw, ImageFont
                from mineru.parser import parse
                folder = ROOT / "data" / "temp"
                folder.mkdir(parents=True, exist_ok=True)
                with tempfile.TemporaryDirectory(prefix="compatibility-page-", dir=folder) as directory:
                    # Image-only fixture: text cannot be obtained without OCR.
                    image = Image.new("RGB", (1200, 1600), "white")
                    draw = ImageDraw.Draw(image)
                    font = ImageFont.load_default(size=40)
                    draw.text((100, 200), "Local recognition test", fill="black", font=font)
                    draw.text((100, 350), "Water flows through a pipe.", fill="black", font=font)
                    source = Path(directory) / "test.png"
                    image.save(source)
                    parsed = parse(source, tier="standard", ocr_mode="ocr")
                    markdown = parsed.markdown()
                    if len(parsed.pages) != 1 or "water" not in markdown.lower():
                        raise RuntimeError("单页解析结束，但未正确提取预设测试文字，不能确认识别可用。")
                    result["detail"] = "MinerU标准档离线单页图片识别通过，预设英文文字命中；不代表PDF整页流程、中文、公式、表格或整本书识别质量均已通过。"
        else:
            import paddle
            paddle.set_device("cpu")
            assert (paddle.ones([2]) + 1).numpy().tolist() == [2, 2]
            result = {"detail": "PaddleOCR入口与CPU小运算通过"}
    result["runtime_python"] = __import__("sys").executable
    result["package_directory"] = str(ROOT / "runtime" / environment / "Lib" / "site-packages")
    print("LOCAL_CHECK_JSON=" + json.dumps(result, ensure_ascii=False))


def run_probe(environment: str, timeout: float = 60, cancel: threading.Event | None = None, recognition: bool = False) -> dict:
    from portable_runtime import recognition_environment
    env = recognition_environment(environment, offline_only=True)
    env.update({"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK": "True",
                "HF_HOME": str(ROOT / "models" / "huggingface"), "PADDLE_PDX_CACHE_HOME": str(ROOT / "models" / "paddlex"),
                "HUGGINGFACE_HUB_CACHE": str(ROOT / "models" / "huggingface" / "hub"),
                "MODELSCOPE_CACHE": str(ROOT / "models" / "modelscope"), "XDG_CACHE_HOME": str(ROOT / "models" / "cache"),
                "TEMP": str(ROOT / "data" / "temp"), "TMP": str(ROOT / "data" / "temp")})
    (ROOT / "data" / "temp").mkdir(parents=True, exist_ok=True)
    # A file avoids pipe deadlocks with noisy native-library imports.
    with tempfile.TemporaryFile(dir=ROOT / "data" / "temp") as output:
        process = subprocess.Popen(runtime_command(environment, "--recognition-probe" if recognition else "--probe"), stdout=output, stderr=subprocess.STDOUT,
                                   env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        start = time.monotonic()
        reason = None
        while process.poll() is None:
            if cancel and cancel.is_set():
                reason = "检测已取消"
                break
            if time.monotonic() - start > timeout:
                reason = f"检测超过{timeout:g}秒，未确认可用；不是识别任务"
                break
            time.sleep(0.05)
        if reason:
            process.kill()
            process.wait()
            return {"name": environment, "status": "unverified", "detail": reason}
        output.seek(0)
        # Preserve only a bounded tail; a noisy import must not consume all RAM.
        output.seek(0, 2)
        output.seek(max(0, output.tell() - 65536))
        content = output.read().decode("utf-8", errors="replace")
    for line in reversed(content.splitlines()):
        if process.returncode == 0 and line.startswith("LOCAL_CHECK_JSON="):
            return {"name": environment, "status": "passed", **json.loads(line.split("=", 1)[1])}
    detail = content[-2500:] or f"退出码 {process.returncode}"
    if "No mapping for the Unicode character" in content:
        detail = "原生识别组件出现路径编码错误；建议软件及模型放到纯英文目录并重新安装依赖，再运行单页实测。\n" + detail
    return {"name": environment, "status": "failed", "detail": detail}


def check_all(progress=lambda message: None, cancel: threading.Event | None = None) -> dict:
    checks = []
    if not str(ROOT).isascii():
        checks.append({"name": "install_path", "status": "unverified",
                       "detail": "安装路径含非ASCII字符；部分原生识别组件在中文安装目录可能报编码错误。基础检查通过也不能保证识别，请用纯英文目录或运行单页实测。不会自动搬动软件或书籍。"})
    progress("检查目录写入权限……")
    try:
        for relative in ("data/books", "data/temp", "logs", "models"):
            folder = ROOT / relative
            folder.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryFile(dir=folder) as test:
                test.write(b"local-write-check")
        checks.append({"name": "storage", "status": "passed", "detail": "数据、临时文件、日志、模型目录可写"})
    except OSError as error:
        checks.append({"name": "storage", "status": "failed", "detail": str(error)})
    for environment, label in (("appenv", "基础界面和PDF/图片"), ("mineruenv", "MinerU本地后端依赖"), ("paddleenv", "备用识别引擎")):
        if cancel and cancel.is_set():
            break
        if environment != "appenv" and not engine_available(environment, ROOT):
            checks.append({"name": environment, "status": "optional", "detail": "未安装可选组件。文字版 PDF 可直接使用。"})
            continue
        progress(f"实测{label}……最多60秒，请稍候")
        try:
            checks.append(run_probe(environment, cancel=cancel))
        except Exception as error:
            checks.append({"name": environment, "status": "failed", "detail": str(error)})
    progress("检查PPT转换器与模型文件……")
    office = False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"PowerPoint.Application\CLSID"):
            office = True
    except OSError:
        pass
    checks.append({"name": "ppt", "status": "unverified" if office else "missing",
                   "detail": "检测到PowerPoint兼容COM注册；实际PPT转换尚未实测" if office else "未检测到PowerPoint.Application，PPT完整转换可能不可用；PDF及既有资料包不受此条件影响"})
    weights = sum(1 for extension in ("*.safetensors", "*.pdparams", "*.pdiparams", "*.pth", "*.onnx", "*.gguf") for _ in (ROOT / "models").rglob(extension))
    checks.append({"name": "models", "status": "unverified" if weights else "missing",
                   "detail": f"找到{weights}个权重文件；未验证所选模型齐全、完整或整页推理成功。启动检测不会下载模型。"})
    from portable_runtime import mineru_missing_models
    missing = mineru_missing_models(ROOT)
    if not engine_available("mineruenv", ROOT) and not engine_available("paddleenv", ROOT):
        checks[-1].update(status="optional", detail="文字层模式无需 OCR 模型。扫描件请按 README 安装可选引擎。")
    elif missing and engine_available("mineruenv", ROOT):
        checks[-1].update(status='missing', detail=f'MinerU标准ONNX/GGUF模块缺少{len(missing)}个文件（含公式/表格/印章等已安装注册项）：' + '; '.join(missing[:5]) + '。允许模型下载时正式任务会尝试按需补齐；启动检查不下载。')
    return {"checked_at": datetime.now().isoformat(timespec="seconds"), "root": str(ROOT), "system": platform.platform(),
            "core_ok": all(any(item["name"] == name and item["status"] == "passed" for item in checks) for name in ("storage", "appenv")),
            "checks": checks, "boundary": "这是离线环境冒烟测试，不是全文识别、模型完整性、PPT转换或跨电脑验收。"}


def save_report(report: dict) -> Path:
    folder = ROOT / "logs" / "compatibility"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".json")
    report["report_path"] = str(path)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def launch() -> None:
    import tkinter as tk
    from tkinter import ttk, messagebox
    window = tk.Tk()
    window.title("LocalBookExtractor · 本地书籍解析器 · 启动前检测")
    window.geometry("760x500")
    window.minsize(600, 380)
    ttk.Label(window, text="先检查这台电脑能用哪些功能", font=("Microsoft YaHei", 15)).pack(pady=14)
    status = tk.StringVar(value="正在准备……")
    ttk.Label(window, textvariable=status, wraplength=580).pack(pady=5)
    bar = ttk.Progressbar(window, mode="indeterminate")
    bar.pack(fill="x", padx=20, pady=8)
    bar.start()
    panel = ttk.Frame(window)
    panel.pack(fill="both", expand=True, padx=20)
    text = tk.Text(panel, wrap="word", height=12, font=("Microsoft YaHei", 10))
    scroll = ttk.Scrollbar(panel, command=text.yview)
    text.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    text.pack(side="left", fill="both", expand=True)
    text.insert("end", "不会读取书籍、联网、下载模型或更改系统设置。\n各引擎最多检测60秒；可选单页图片实测最多120秒。\n\n")
    events = queue.Queue()
    cancel = threading.Event()
    accepted = [False]
    report_state = [None]
    activity = ["正在准备……", time.monotonic(), True]
    def close():
        cancel.set()
        window.destroy()
    window.protocol("WM_DELETE_WINDOW", close)
    buttons = ttk.Frame(window)
    buttons.pack(fill="x", padx=20, pady=12)
    def proceed():
        accepted[0] = True
        window.destroy()
    proceed_button = ttk.Button(buttons, text="进入软件", command=proceed, state="disabled")
    proceed_button.pack(side="right")
    ttk.Button(buttons, text="退出", command=close).pack(side="left")
    def license_details():
        messagebox.showinfo("许可与隐私", "LocalBookExtractor · AGPL-3.0-only\n"
                            "Copyright © 2026 LocalBookExtractor contributors\n"
                            "可依许可使用、修改和再分发。本程序不提供任何担保。\n"
                            "许可全文见 LICENSE，第三方组件见 THIRD_PARTY.md。\n\n"
                            "资料包包含原件、页面图像和可能的备注，日志含本机路径。\n"
                            "源代码  https://github.com/fanbaidehua-pixel/LocalBookExtractor",
                            parent=window)
    ttk.Button(buttons, text="许可与隐私", command=license_details).pack(side="left", padx=6)
    def deep_check():
        deep_button.configure(state="disabled")
        proceed_button.configure(state="disabled")
        status.set("正在测试自生成单页图片，不读书籍；最多120秒，可退出取消")
        activity[:] = [status.get(), time.monotonic(), True]
        text.insert("end", "\n开始可选离线单页实测……不会下载模型。\n")
        bar.configure(mode="indeterminate")
        bar.start()
        def deep_worker():
            try:
                result = run_probe("mineruenv", timeout=120, cancel=cancel, recognition=True)
            except Exception as error:
                result = {"name": "mineru_single_page", "status": "failed", "detail": str(error)}
            result["name"] = "mineru_single_page"
            events.put(("deep", result))
        threading.Thread(target=deep_worker, daemon=False).start()
    deep_button = ttk.Button(buttons, text="单页识别实测（可选）", command=deep_check, state="disabled")
    deep_button.pack(side="left", padx=10)
    def worker():
        try:
            report = check_all(lambda message: events.put(("progress", message)), cancel)
            try:
                report["report_path"] = str(save_report(report))
            except OSError as error:
                report["report_error"] = str(error)
            events.put(("done", report))
        except Exception as error:
            events.put(("error", str(error)))
    def poll():
        try:
            while True:
                kind, value = events.get_nowait()
                if kind == "progress":
                    status.set(value)
                    activity[:] = [value, time.monotonic(), True]
                    text.insert("end", value + "\n")
                elif kind == "error":
                    bar.stop()
                    activity[2] = False
                    status.set("检测异常，未放行启动")
                    text.insert("end", value + "\n")
                elif kind == "deep":
                    bar.stop()
                    activity[2] = False
                    bar.configure(mode="determinate", value=100)
                    labels = {"optional": "可选", "passed": "通过", "failed": "失败", "missing": "缺少", "unverified": "未完全验证"}
                    text.insert("end", f"\n单页实测 [{labels[value['status']]}]：{value['detail']}\n")
                    status.set("单页图片识别通过；仍需确认真实文档效果" if value["status"] == "passed" else "单页实测未通过；仍可进入查看已有资料包")
                    report_state[0]["checks"].append(value)
                    try:
                        path = save_report(report_state[0])
                        text.insert("end", f"报告：{path}\n")
                    except OSError as error:
                        text.insert("end", f"报告未保存：{error}\n")
                    deep_button.configure(state="normal" if engine_available("mineruenv") else "disabled")
                    if report_state[0]["core_ok"]:
                        proceed_button.configure(state="normal")
                else:
                    report_state[0] = value
                    bar.stop()
                    activity[2] = False
                    bar.configure(mode="determinate", value=100)
                    labels = {"optional": "可选", "passed": "通过", "failed": "失败", "missing": "缺少", "unverified": "未完全验证"}
                    names = {"storage": "目录写入", "appenv": "基础功能", "mineruenv": "主识别引擎", "paddleenv": "备用识别引擎", "ppt": "PPT转换", "models": "本地模型", "install_path": "安装路径"}
                    for item in value["checks"]:
                        text.insert("end", f"\n[{labels[item['status']]}] {names.get(item['name'], item['name'])}：{item['detail']}\n")
                    text.insert("end", "\n" + value["boundary"] + "\n报告：" + value.get("report_path", value.get("report_error", "未保存")))
                    status.set("基础功能通过；请查看识别与PPT的限制" if value["core_ok"] else "基础检查未通过，请修复上方问题后重开")
                    if value["core_ok"]:
                        proceed_button.configure(state="normal")
                        deep_button.configure(state="normal" if engine_available("mineruenv") else "disabled")
                text.see("end")
        except queue.Empty:
            pass
        if activity[2]:
            status.set(f"{activity[0]}（已等待{int(time.monotonic() - activity[1])}秒）")
        window.after(100, poll)
    # On close, allow the worker to kill its owned probe before Python exits.
    threading.Thread(target=worker, daemon=False).start()
    window.after(100, poll)
    window.mainloop()
    if accepted[0]:
        try:
            from main import BookExtractorApp
            BookExtractorApp().mainloop()
        except Exception as error:
            messagebox.showerror("启动失败", f"环境检测不能排除所有错误：\n{error}")
