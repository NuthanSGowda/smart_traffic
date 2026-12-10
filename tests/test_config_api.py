import copy, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pytest
from config import MapConfig, dump_config, load_config, parse_config, validate_detailed, ConfigError

cfg = load_config()


def bad(mutate):
    d = copy.deepcopy(dump_config(cfg))
    mutate(d)
    return validate_detailed(d)


def test_valid_config_has_no_errors():
    assert validate_detailed(dump_config(cfg)) == []


def test_errors_carry_the_path_of_the_field_to_blame():
    e = bad(lambda d: d["junctions"][1]["processing"].__setitem__("conf", 3))
    assert e[0]["path"] == "junctions.1.processing.conf"
    e = bad(lambda d: d["roads"][1].__setitem__("to", "J99"))
    assert {"path": "roads.1.to"} == {"path": e[0]["path"]} and "J99" in e[0]["message"]
    e = bad(lambda d: d["junctions"][1]["approach"]["exits"][0].__setitem__("turn_share", 0.9))
    assert e[0]["path"] == "junctions.1.approach.exits"
    e = bad(lambda d: d["junctions"][1]["signal"]["phases"][0].__setitem__("yellow", 1))
    assert e[0]["path"] == "junctions.1.signal.phases.0.yellow"
    e = bad(lambda d: d["junctions"][0].__setitem__("id", "J1"))
    assert {"junctions.0.id", "junctions.1.id"} <= {x["path"] for x in e}


def test_config_error_carries_structured_errors():
    d = copy.deepcopy(dump_config(cfg)); d["roads"][0]["to"] = "X"
    with pytest.raises(ConfigError) as ei:
        parse_config(d)
    assert ei.value.errors[0]["path"] == "roads.0.to"


def test_schema_documents_fields_for_the_form_builder():
    sch = MapConfig.model_json_schema(by_alias=True)
    p = sch["$defs"]["Processing"]["properties"]
    assert p["imgsz"]["minimum"] == 64 and p["imgsz"]["maximum"] == 2560 and "far-away" in p["imgsz"]["description"]
    assert "from" in sch["$defs"]["Road"]["properties"]
    # every field of every model has help text, so the editor never shows an unexplained input
    missing = [f"{m}.{k}" for m, d in sch["$defs"].items() for k, v in d.get("properties", {}).items() if not (v.get("description") or any(x.get("description") for x in v.get("anyOf", [])))]
    assert set(missing) <= {"MapConfig.version", "Junction.source", "Junction.processing", "Junction.roi", "Junction.stop_line", "Junction.calibration",
                                                                 "Junction.thresholds", "Junction.approach", "Junction.signal", "Junction.controller", "Junction.route_board",
                                                                 "ROI.polygon", "ROI.coordinate_space", "StopLine.p1", "StopLine.p2"}, missing


def test_config_endpoints(tmp_path, monkeypatch):
    import shutil
    shutil.copy(Path(__file__).resolve().parents[1] / "map.json", tmp_path / "map.json")
    monkeypatch.chdir(tmp_path)
    import config, main
    monkeypatch.setattr(config, "MAP_PATH", tmp_path / "map.json"); monkeypatch.setattr(main, "MAP_PATH", tmp_path / "map.json")
    from fastapi.testclient import TestClient
    import runtime
    monkeypatch.setattr(runtime, "MAP_PATH", tmp_path / "map.json")
    with TestClient(main.app) as c:
        assert "$defs" in c.get("/api/config/schema").json()
        good = c.get("/api/config").json()
        assert c.post("/api/config/validate", json=good).json() == {"ok": True, "errors": []}
        broken = copy.deepcopy(good); broken["roads"][0]["to"] = "ZZ"
        v = c.post("/api/config/validate", json=broken).json()
        assert not v["ok"] and v["errors"][0]["path"] == "roads.0.to"
        r = c.put("/api/config", json=broken)
        assert r.status_code == 422 and r.json()["detail"]["errors"][0]["path"] == "roads.0.to"
        good["settings"]["decision_interval_s"] = 7
        assert c.put("/api/config", json=good).status_code == 200
        assert json.loads((tmp_path / "map.json").read_text(encoding="utf-8"))["settings"]["decision_interval_s"] == 7
        names = [b["name"] for b in c.get("/api/config/backups").json()]
        assert len(names) == 1
        assert c.get(f"/api/config/backups/{names[0]}").json()["settings"]["decision_interval_s"] == 5
        assert c.get("/api/config/backups/..%2Fmap.json").status_code in (404, 422)
        assert c.get("/api/config/backups/evil.json").status_code == 404
        assert c.post(f"/api/config/restore/{names[0]}").status_code == 200
        assert json.loads((tmp_path / "map.json").read_text(encoding="utf-8"))["settings"]["decision_interval_s"] == 5
        assert c.get("/static/config_editor.js").status_code == 200
