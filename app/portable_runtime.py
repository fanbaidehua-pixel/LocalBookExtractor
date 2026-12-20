# SPDX-License-Identifier: AGPL-3.0-only
"""Use a separate project-local venv for the UI and each optional OCR CLI."""
from __future__ import annotations

import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
ENVIRONMENTS = {"appenv", "mineruenv", "paddleenv"}


def engine_available(environment: str, root: Path = ROOT) -> bool:
    distributions = {"mineruenv": "mineru", "paddleenv": "paddleocr"}
    name = distributions.get(environment)
    if name is None:
        raise ValueError("Unknown engine environment")
    packages = root / "runtime" / environment / "Lib" / "site-packages"
    return python_path(root, environment).is_file() and any(packages.glob(name + "-*.dist-info/entry_points.txt"))


def python_path(root: Path = ROOT, environment: str = "appenv") -> Path:
    if environment not in ENVIRONMENTS:
        raise ValueError("Unknown local environment")
    return root / "runtime" / environment / "Scripts" / "python.exe"


def runtime_command(environment: str, *arguments: str, root: Path = ROOT) -> list[str]:
    return [str(python_path(root, environment)), "-I", "-X", "utf8",
            str(root / "app" / "portable_runtime.py"), environment, *arguments]


def mineru_required_models(root: Path = ROOT) -> list[str]:
    """Read installed registry literals without importing the inference environment."""
    import ast
    registry = root/'runtime/mineruenv/Lib/site-packages/mineru/model/registry.py'
    fallback = {
        'MinerU-4_models_onnx': ('Layout/PP-DocLayoutV2/inference.onnx', 'Layout/PP-DocLayoutV2/inference.yml',
            'OCR/paddleocr/ch_PP-OCRv6_tiny_det_infer.onnx', 'OCR/paddleocr/ch_PP-OCRv6_small_rec_infer.onnx',
            'MFR/pp_formulanet_plus_m/PP-FormulaNet_plus-M.onnx', 'MFR/pp_formulanet_plus_m/PP-FormulaNet_plus-M_inference.yml',
            'Table/slanet-plus.onnx', 'Table/unet.onnx', 'Table/PP-LCNet_x1_0_table_cls.onnx'),
        'MinerU2.5-Pro-2605-1.2B-GGUF': ('MinerU2.5-Pro-2605-1.2B-Q8_0.gguf','mmproj-MinerU2.5-Pro-2605-1.2B-Q8_0.gguf'),
    }
    try:
        repos = {}
        for node in ast.walk(ast.parse(registry.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'ModelRepo':
                values = {item.arg:item.value for item in node.keywords}
                name = ast.literal_eval(values['name'])
                if name in fallback:
                    repos[name] = tuple(ast.literal_eval(values['paths']).values())
        if set(repos) != set(fallback):
            raise ValueError('Incomplete MinerU registry')
    except (OSError, ValueError, SyntaxError, KeyError, TypeError):
        repos = fallback
    result = []
    for repo, paths in repos.items():
        for name in paths:
            relative = Path(repo)/name
            if relative.is_absolute() or '..' in relative.parts:
                raise ValueError('Invalid model path in registry')
            result.append(relative.as_posix())
    return result


def mineru_missing_models(root: Path = ROOT) -> list[str]:
    base = root/'models/mineru/models'
    return [name for name in mineru_required_models(root)
            if not (base/name).is_file() or (base/name).stat().st_size <= 0]


def recognition_environment(environment: str, offline_only: bool = True, root: Path = ROOT) -> dict[str, str]:
    env = runtime_environment(environment, root)
    env["LBE_OFFLINE"] = "1" if offline_only else "0"
    for key in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_DATASETS_OFFLINE"):
        env.pop(key, None)
    if offline_only:
        env.update({"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"})
    if environment == "mineruenv":
        ready = not mineru_missing_models(root)
        # Same source selection for launch checks and actual standard-tier jobs.
        env["MINERU_MODEL_SOURCE"] = "local" if ready or offline_only else "auto"
        env.setdefault('HF_HUB_ETAG_TIMEOUT','10')
        env.setdefault('HF_HUB_DOWNLOAD_TIMEOUT','30')
    return env


def runtime_environment(environment: str, root: Path = ROOT) -> dict[str, str]:
    if environment not in ENVIRONMENTS:
        raise ValueError("Unknown local environment")
    env = os.environ.copy()
    for key in tuple(env):
        if key.startswith(("MINERU_", "PADDLE_PDX_", "HF_", "HUGGINGFACE_", "MODELSCOPE_")) or key in {
            "PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV", "OPENAI_API_KEY", "OPENAI_BASE_URL",
            "ANTHROPIC_API_KEY", "GITHUB_TOKEN", "GH_TOKEN", "PYTHONSTARTUP"
        }:
            env.pop(key, None)
    env.update({
        "PYTHONNOUSERSITE": "1", "PYTHONUTF8": "1",
        "PATH": str(python_path(root, environment).parent) + os.pathsep + env.get("PATH", ""),
        "HF_HOME": str(root / "models" / "huggingface"),
        "HF_HUB_DISABLE_TELEMETRY": "1", "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1",
        "PADDLE_PDX_CACHE_HOME": str(root / "models" / "paddlex"),
        "PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK": "True",
        "MODELSCOPE_CACHE": str(root / "models" / "modelscope"),
        "XDG_CACHE_HOME": str(root / "models" / "cache"),
    })
    if environment == "mineruenv":
        env["MINERU_HOME"] = str(root / "models" / "mineru")
        env["MINERU_MODEL_BASE_DIR"] = str(root / "models" / "mineru" / "models")
    return env


def activate(environment: str, root: Path = ROOT) -> None:
    if environment not in ENVIRONMENTS or Path(sys.prefix).resolve() != (root / "runtime" / environment).resolve():
        raise RuntimeError("请使用项目自己的虚拟环境。先运行 Install.cmd，再用 Start.cmd 启动。")
    sys.path.insert(0, str(root / "app"))
    if environment != "appenv" and os.environ.get("LBE_OFFLINE", "1") == "1":
        # Opt-in downloads only. This guards Python socket calls, not native libraries.
        import socket
        def deny_network(*args, **kwargs):
            raise OSError("已禁止下载模型。若需要下载，请先在解析设置中明确允许。")
        socket.socket.connect = socket.socket.connect_ex = deny_network


def paddle_pages(source: str, output: str) -> None:
    """Save only page JSON. Rendering Paddle overlays triggers unrelated font downloads."""
    import json
    from paddleocr import PPStructureV3
    engine = PPStructureV3(device="cpu", enable_mkldnn=False,
                           use_table_recognition=True, use_formula_recognition=True)
    for result in engine.predict_iter(source):
        # Only page counters belong in logs. Keep recognized content in the task folder.
        row = result.json
        payload = row.get("res", row)
        page = int(payload["page_index"])
        count = int(payload["page_count"])
        target = Path(output) / f"original_{page}_res.json"
        temp = target.with_suffix(".tmp")
        temp.write_text(json.dumps(row, ensure_ascii=False), encoding="utf-8")
        os.replace(temp, target)
        print(json.dumps({"page_index": page, "page_count": count}), flush=True)


def main() -> None:
    import runpy
    environment, action, *arguments = sys.argv[1:]
    activate(environment)
    if action in {"--probe", "--recognition-probe"}:
        from startup_check import probe
        probe(environment, recognition=action == "--recognition-probe")
    elif action == "--paddle-pages" and environment == "paddleenv":
        paddle_pages(*arguments)
    elif action == "--slides" and environment == "appenv":
        from presentation_bridge import render
        render(*map(Path, arguments))
    elif action == "--launch" and environment == "appenv":
        from startup_check import launch
        launch()
    elif action == "--check" and environment == "appenv":
        from startup_check import check_all, save_report
        import json
        report = check_all(progress=print)
        save_report(report)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        raise SystemExit(0 if report["core_ok"] else 1)
    elif action == "--tests" and environment == "appenv":
        sys.argv = ["unittest", *arguments]
        runpy.run_module("unittest", run_name="__main__")
    else:
        from importlib.metadata import entry_points
        allowed = {"mineruenv": "mineru-kit"}
        if allowed.get(environment) != action:
            raise ValueError("Unsupported entry point")
        if environment == "mineruenv":
            from mineru.config import config
            features = config.llm_aided.features
            if config.model.vlm.server_url or features.title_leveling or features.cross_page_table_cell_merge:
                raise RuntimeError("检测到远程模型配置。仅支持本地解析，已停止处理。")
        entries = list(entry_points(group="console_scripts", name=action))
        if len(entries) != 1:
            raise RuntimeError(f"本地入口缺失或重复：{action}")
        sys.argv = [action, *arguments]
        raise SystemExit(entries[0].load()())


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        if sys.stdout is None and os.name == "nt":
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, f"本地运行环境启动失败：\n{error}\n请在可写目录中重新运行 Install.cmd。", "启动失败", 16)
        else:
            raise
