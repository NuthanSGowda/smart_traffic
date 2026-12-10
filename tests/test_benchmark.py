"""Runs benchmark.py end to end with a fake torch/ultralytics (no GPU needed) to prove the plumbing and the report."""
import sys, types
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cv2
import numpy as np


class _T:
    def __init__(s, a): s.a = np.array(a)
    def cpu(s): return s
    def numpy(s): return s.a
    def int(s): return _T(s.a.astype(int))
    def tolist(s): return s.a.tolist()


class FakeYOLO:
    names = {2: "car", 3: "motorcycle", 5: "bus", 7: "truck", 1: "bicycle"}
    def __init__(s, path): s.n = 0
    def track(s, crop, **kw):
        s.n += 1; h, w = crop.shape[:2]; y = (s.n * 8) % max(h - 60, 1)
        boxes = type("B", (), dict(xyxy=_T([[w * .3, y, w * .3 + 40, y + 60]]), id=_T([1]), cls=_T([2]), conf=_T([.9])))
        return [type("R", (), dict(boxes=boxes, names=FakeYOLO.names))()]
    def export(s, **kw): return "fake.engine"


def test_benchmark_report(tmp_path, monkeypatch, capsys):
    torch = types.ModuleType("torch"); torch.__version__ = "2.7.0+cu128"
    torch.version = types.SimpleNamespace(cuda="12.8")
    torch.cuda = types.SimpleNamespace(is_available=lambda: True, get_device_name=lambda i: "Fake GPU")
    ul = types.ModuleType("ultralytics"); ul.YOLO = FakeYOLO
    monkeypatch.setitem(sys.modules, "torch", torch); monkeypatch.setitem(sys.modules, "ultralytics", ul)
    from vision.sources import SimSource
    src = SimSource(realtime=False, render=True, demand_vph=1500, fps=15)
    vid = tmp_path / "t.mp4"
    vw = cv2.VideoWriter(str(vid), cv2.VideoWriter_fourcc(*"mp4v"), 15, (1280, 720))
    for _ in range(120):
        vw.write(src.read()[0])
    vw.release()
    import benchmark
    monkeypatch.setattr(sys, "argv", ["benchmark.py", "--video", str(vid), "--models", "a.pt", "b.pt", "--imgsz", "640", "--frames", "40",
                                      "--target-fps", "5", "--annotate", str(tmp_path / "out.mp4")])
    benchmark.main()
    out = capsys.readouterr().out
    assert "Recommended" in out and "b.pt" in out and "cuda:0" in out
    assert (tmp_path / "out.mp4").stat().st_size > 1000
