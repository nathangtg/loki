from __future__ import annotations

import os
import sys
from pathlib import Path

ORCHESTRATION_ROOT = Path(__file__).resolve().parents[1]
if str(ORCHESTRATION_ROOT) not in sys.path:
    sys.path.insert(0, str(ORCHESTRATION_ROOT))

# Keep the suite independent of the host's RAM; 8 GB behaviour is tested explicitly.
os.environ.setdefault("LOKI_MEMORY_PROFILE", "standard")
