from __future__ import annotations

import os
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]
STATE_DIR = (
    Path.home() / "Library" / "Application Support" / "LOKI"
    if os.environ.get("LOKI_MANAGED") == "1"
    else None
)
DATA_DIR = (STATE_DIR or PROJECT_DIR) / "data"
WEIGHTS_DIR = (STATE_DIR or PROJECT_DIR) / "weights"
MODELS_DIR = (STATE_DIR or PROJECT_DIR.parent) / "models"
