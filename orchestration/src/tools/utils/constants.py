from __future__ import annotations

from src.paths import DATA_DIR

SCREENSHOTS_DIR = DATA_DIR / "screenshots"
SCREEN_MAP_PATH = DATA_DIR / "screen_map.json"
CALIBRATION_PATH = DATA_DIR / "calibration.json"
VALID_IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg"})
MAX_CLICK_RETRIES = 3
CLICK_RETRY_DELAY = 0.1
MIN_ACCESSIBILITY_ELEMENTS = 3
