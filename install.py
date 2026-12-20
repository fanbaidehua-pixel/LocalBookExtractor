# SPDX-License-Identifier: AGPL-3.0-only
"""Set up the Windows source checkout without modifying system Python."""
from __future__ import annotations

import argparse
from pathlib import Path
import struct
import subprocess
import sys
import venv

ROOT = Path(__file__).resolve().parent


def prepare(name: str, requirements: Path) -> None:
    folder = ROOT / "runtime" / name
    python = folder / "Scripts" / "python.exe"
    if folder.resolve() != folder:
        raise SystemExit(f"Refusing to install through a redirected path: {folder}")
    if not (folder / "pyvenv.cfg").is_file():
        if folder.exists() and any(folder.iterdir()):
            raise SystemExit(f"Expected a new folder or a venv: {folder}")
        venv.create(folder, with_pip=True)
    print(f"\n[{name}] {requirements.name}", flush=True)
    subprocess.run([str(python), "-I", "-c",
                    "import sys; from pathlib import Path; "
                    "sys.exit(0 if sys.version_info[:2]==(3,12) and "
                    "Path(sys.prefix).resolve()==Path(sys.argv[1]).resolve() else 'Unexpected venv')",
                    str(folder)], check=True)
    pip = [str(python), "-I", "-m", "pip", "--disable-pip-version-check"]
    subprocess.run([*pip, "install", "--prefer-binary", "--timeout", "60",
                    "-r", str(requirements)], cwd=ROOT, check=True)
    subprocess.run([*pip, "check"], cwd=ROOT, check=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mineru", action="store_true", help="Install the optional MinerU CLI")
    parser.add_argument("--paddle", action="store_true", help="Install the optional PaddleOCR fallback")
    args = parser.parse_args()
    if sys.platform != "win32" or sys.version_info[:2] != (3, 12) or struct.calcsize("P") != 8:
        parser.error("Use CPython 3.12 x64 for Windows.")
    import tkinter  # Verify the Python installation includes Tcl/Tk.
    if (args.mineru or args.paddle) and (len(str(ROOT)) > 78 or not str(ROOT).isascii()):
        print(r"Some OCR packages need a short ASCII path. Try D:\LBE if installation fails.")
    prepare("appenv", ROOT / "requirements.txt")
    if args.mineru:
        prepare("mineruenv", ROOT / "requirements/mineru.txt")
    if args.paddle:
        prepare("paddleenv", ROOT / "requirements/paddle.txt")
    print("\nReady. Run Start.cmd. OCR model weights are separate.")


if __name__ == "__main__":
    main()
