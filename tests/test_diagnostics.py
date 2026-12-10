import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import load_config
from diagnostics import warnings

J = load_config().junction("J1")


def test_sim_has_no_warnings():
    assert warnings(J, (1280, 720), 15, None, {"device": "-"}) == []


def test_file_source_with_default_zone_and_cpu_is_flagged():
    j = J.model_copy(deep=True); j.source.type = "file"
    w = " ".join(warnings(j, (1920, 1080), 3.0, 25, {"device": "cpu"}))
    assert "simulator's default" in w and "CPU" in w and "frames/s" in w


def test_big_zone_versus_imgsz_and_aspect_mismatch():
    j = J.model_copy(deep=True); j.source.type = "file"
    j.roi.polygon = [[0, 0], [1280, 0], [1280, 700], [0, 700]]; j.roi.coordinate_space = [1280, 720]; j.processing.imgsz = 512
    w = " ".join(warnings(j, (1280, 720), 15, 25, {"device": "cuda:0"}))
    assert "imgsz" in w and "CPU" not in w
    assert "stretched" in " ".join(warnings(j, (1000, 1000), 15, 25, {"device": "cuda:0"}))
