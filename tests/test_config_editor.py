"""Runs the configuration editor (static/config_editor.js) in a fake browser (jsdom) against the real schema and map.json.
Needs node and jsdom:  npm install jsdom   (then it is picked up from ./node_modules, or set JSDOM_PATH)."""
import json, os, shutil, subprocess, sys
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _jsdom():
    if not shutil.which("node"):
        return None
    for cand in [os.environ.get("JSDOM_PATH"), str(ROOT / "node_modules" / "jsdom"), "/tmp/jsnode/node_modules/jsdom"]:
        if cand and Path(cand).exists():
            return cand
    return None


@pytest.mark.skipif(_jsdom() is None, reason="needs node + jsdom (npm install jsdom)")
def test_editor_in_jsdom(tmp_path):
    from config import MapConfig, dump_config, load_config
    (tmp_path / "schema.json").write_text(json.dumps(MapConfig.model_json_schema(by_alias=True)))
    (tmp_path / "cfg.json").write_text(json.dumps(dump_config(load_config())))
    r = subprocess.run(["node", str(ROOT / "tests/config_editor_test.js"), str(tmp_path / "schema.json"), str(tmp_path / "cfg.json")],
                       capture_output=True, text=True, env={**os.environ, "JSDOM_PATH": _jsdom()}, timeout=90)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "all checks passed" in r.stdout
