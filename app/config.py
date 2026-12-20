# SPDX-License-Identifier: AGPL-3.0-only
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
APP_VERSION = "0.16.0"
DATA_ROOT = PROJECT_ROOT / "data" / "books"
LOG_ROOT = PROJECT_ROOT / "logs"
MODEL_ROOT = PROJECT_ROOT / "models"


def ensure_project_dirs() -> None:
    for path in (DATA_ROOT, LOG_ROOT, MODEL_ROOT):
        path.mkdir(parents=True, exist_ok=True)
