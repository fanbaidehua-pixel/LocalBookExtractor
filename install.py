# SPDX-License-Identifier: AGPL-3.0-only
"""Set up the Windows source checkout without modifying system Python."""
from __future__ import annotations

import argparse
import hashlib
import os
import json
from pathlib import Path
import struct
import subprocess
import sys
import venv

ROOT = Path(__file__).resolve().parent


WHEELS = ROOT / "wheelhouse"
MANIFEST = WHEELS / "checksums.json"


def inventory():
    hashes = {}
    for path in sorted(WHEELS.glob("*.whl")):
        if path.resolve().parent != WHEELS or path.is_symlink():
            raise ValueError("Install only from a local copy of the wheels.")
        with path.open("rb") as stream:
            hashes[path.name] = hashlib.file_digest(stream, "sha256").hexdigest()
    return hashes


def prepare_offline():
    if WHEELS.exists() and (WHEELS.resolve() != WHEELS or any(WHEELS.iterdir())):
        raise SystemExit("Use a fresh checkout. The existing wheelhouse will not be changed.")
    WHEELS.mkdir(exist_ok=True)
    subprocess.run([sys.executable, "-I", "-m", "pip", "--disable-pip-version-check",
                    "wheel", "--prefer-binary", "--wheel-dir", str(WHEELS), "--timeout", "60",
                    "-r", str(ROOT / "requirements.txt")], cwd=ROOT, check=True)
    hashes = inventory()
    if not hashes:
        raise SystemExit("No wheels were produced.")
    with MANIFEST.open("x", encoding="utf-8") as stream:
        json.dump(hashes, stream, indent=2, sort_keys=True)
    print(f"Prepared {len(hashes)} wheels for local use. Keep the wheelhouse private.")


def verify_offline():
    if WHEELS.resolve() != WHEELS or not MANIFEST.is_file() or MANIFEST.is_symlink():
        raise SystemExit("Missing local wheelhouse/checksums.json. Run --prepare-offline on a connected PC first.")
    expected = json.loads(MANIFEST.read_text(encoding="utf-8"))
    if not expected or inventory() != expected:
        raise SystemExit("Wheelhouse contents changed. Restore a verified copy before installation.")


def prepare(name: str, requirements: Path, offline: bool = False) -> None:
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
    opts = ["--prefer-binary", "--timeout", "60"]
    env = None
    if offline:
        # Do not consult a package index, cache or pip configuration from this PC.
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PIP_")}
        env["PIP_CONFIG_FILE"] = os.devnull
        opts = ["--no-index", "--no-cache-dir", "--only-binary=:all:", "--find-links", str(WHEELS)]
    subprocess.run([*pip, "install", *opts, "-r", str(requirements)], cwd=ROOT, env=env, check=True)
    subprocess.run([*pip, "check"], cwd=ROOT, env=env, check=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mineru", action="store_true", help="Install the optional MinerU CLI")
    parser.add_argument("--paddle", action="store_true", help="Install the optional PaddleOCR fallback")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--prepare-offline", action="store_true", help="Build a local Windows core wheelhouse")
    mode.add_argument("--offline", action="store_true", help="Install core packages only from the local wheelhouse")
    args = parser.parse_args()
    if (args.prepare_offline or args.offline) and (args.mineru or args.paddle):
        parser.error("Offline setup covers core packages only. Install OCR separately.")
    if sys.platform != "win32" or sys.version_info[:2] != (3, 12) or struct.calcsize("P") != 8:
        parser.error("Use CPython 3.12 x64 for Windows.")
    import tkinter  # Verify the Python installation includes Tcl/Tk.
    if (args.mineru or args.paddle) and (len(str(ROOT)) > 78 or not str(ROOT).isascii()):
        print(r"Some OCR packages need a short ASCII path. Try D:\LBE if installation fails.")
    if args.prepare_offline:
        prepare_offline()
        return
    if args.offline:
        verify_offline()
    prepare("appenv", ROOT / "requirements.txt", args.offline)
    if args.mineru:
        prepare("mineruenv", ROOT / "requirements/mineru.txt")
    if args.paddle:
        prepare("paddleenv", ROOT / "requirements/paddle.txt")
    print("\nReady. Run Start.cmd. OCR model weights are separate.")


if __name__ == "__main__":
    main()
