import importlib.util
import json
from pathlib import Path

from src.tools import mapper_tools
from src.tools.utils.constants import CALIBRATION_PATH

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "calibrate.py"


def _load_calibrate_script():
    spec = importlib.util.spec_from_file_location("calibrate_script", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_script_and_mapper_use_the_same_calibration_file():
    script = _load_calibrate_script()
    assert script.CALIBRATION_PATH == CALIBRATION_PATH
    assert mapper_tools.CALIBRATION_PATH == CALIBRATION_PATH


def test_calibration_file_lives_in_ignored_data_dir():
    assert CALIBRATION_PATH.parent.name == "data"
    assert CALIBRATION_PATH.parent.parent == _SCRIPT.parent.parent


def test_saved_calibration_is_readable_json(tmp_path, monkeypatch):
    script = _load_calibrate_script()
    target = tmp_path / "nested" / "calibration.json"
    monkeypatch.setattr(script, "CALIBRATION_PATH", target)
    script._save_calibration({"offset_x": 3.0, "offset_y": -2.0})
    assert json.loads(target.read_text()) == {"offset_x": 3.0, "offset_y": -2.0}
