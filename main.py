"""Smart Traffic Network Management - entry point. Only wiring lives here.
Run:  python main.py      then open http://localhost:8000"""
from __future__ import annotations
import asyncio, hmac, json, os, time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal, Optional

import cv2
import uvicorn
from fastapi import Depends, FastAPI, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import re
from config import ConfigError, MapConfig, dump_config, parse_config, save_config, validate_detailed, MAP_PATH
from runtime import Runtime

HERE = Path(__file__).parent
rt: Runtime | None = None
OPERATOR_KEY = os.environ.get("TRAFFIC_OPERATOR_KEY", "")     # if set, every change (signals, config, scenarios...) needs header X-Operator-Key


def operator(request: Request, x_operator_key: str = Header(default="")) -> str:
    """Auth for anything that changes state. Returns who is acting (client address) for the audit log."""
    if OPERATOR_KEY and not hmac.compare_digest(x_operator_key.encode(), OPERATOR_KEY.encode()):
        time.sleep(0.5)                                          # slow down key guessing
        raise HTTPException(401, "operator key required")
    return request.client.host if request.client else "?"


def audit(who, action, detail=""):
    rt.storage.add_audit(who, action, detail)


@asynccontextmanager
async def lifespan(app):
    global rt
    rt = Runtime()
    yield
    rt.stop()


app = FastAPI(title="Smart Traffic Network Management", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")


class Override(BaseModel):
    action: str
    duration: float = 60
    phase_id: Optional[str] = None
    respect_min_green: bool = False


class ScenarioBody(BaseModel):
    scenario: Optional[str] = None


class BlockBody(BaseModel):
    blocked: bool


class EmergencyBody(BaseModel):
    active: bool


class LangBody(BaseModel):
    language: Literal["en", "kn"]


class SimBody(BaseModel):
    demand_vph: Optional[float] = None
    ambulance: bool = False


class CalBody(BaseModel):
    image_points: list[list[float]]     # 4 corners, in the zone's coordinate space: top-left, top-right, bottom-right, bottom-left
    width_m: float
    length_m: float


class VisionPatch(BaseModel):
    roi: Optional[dict] = None
    stop_line: Optional[dict] = None
    calibration: Optional[dict] = None
    thresholds: Optional[dict] = None


def guard(fn, *a):
    try:
        return fn(*a) or {"ok": True}
    except (ConfigError, ValueError, KeyError, StopIteration) as e:
        raise HTTPException(400, f"{type(e).__name__}: {e}")


@app.get("/")
def index():
    return FileResponse(HERE / "index.html")


@app.get("/api/state")
def api_state():
    return rt.state()


@app.websocket("/ws")
async def ws(sock: WebSocket):
    await sock.accept()
    try:
        while True:
            await sock.send_text(json.dumps(rt.state(), default=str))
            await asyncio.sleep(0.5)
    except (WebSocketDisconnect, RuntimeError):
        pass


@app.get("/video_feed/{jid}")
def video_feed(jid: str):
    if jid not in rt.jr:
        raise HTTPException(404, "unknown junction")

    def gen():
        last = None
        while True:
            jpg = rt.jr[jid].frame_jpeg if jid in rt.jr else None
            if jpg is not None and jpg is not last:
                last = jpg
                yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + jpg + b"\r\n"
            else:
                import time; time.sleep(0.03)
    return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame")


@app.get("/api/junctions/{jid}/snapshot.jpg")
def snapshot(jid: str):
    raw = rt.jr[jid].raw if jid in rt.jr else None
    if raw is None:
        raise HTTPException(404, "no frame yet")
    ok, buf = cv2.imencode(".jpg", raw, [cv2.IMWRITE_JPEG_QUALITY, 90])
    return Response(buf.tobytes(), media_type="image/jpeg")


@app.get("/api/boards/{board_id}/frame.png")
def board_frame(board_id: str):
    for r in rt.jr.values():
        if r.j.route_board and r.j.route_board.id == board_id and r.frame:
            return Response(r.frame["png"], media_type="image/png", headers={"Cache-Control": "no-store"})
    raise HTTPException(404, "no frame rendered yet")


@app.get("/api/auth")
def auth_info():
    return {"required": bool(OPERATOR_KEY)}


@app.get("/api/audit")
def get_audit(n: int = 30):
    return rt.storage.recent_audit(n)


@app.get("/api/config")
def get_config():
    return dump_config(rt.cfg)


@app.get("/api/config/schema")
def config_schema():
    """JSON Schema of map.json (types, limits, help text). The dashboard builds its forms from this, so new fields appear automatically."""
    return MapConfig.model_json_schema(by_alias=True)


@app.post("/api/config/validate")
def config_validate(body: dict):
    errs = validate_detailed(body)
    return {"ok": not errs, "errors": errs}


@app.put("/api/config")
def put_config(body: dict, who: str = Depends(operator)):
    try:
        cfg = parse_config(body)
    except ConfigError as e:
        raise HTTPException(422, {"errors": getattr(e, "errors", [{"path": "", "message": str(e)}])})
    save_config(cfg, MAP_PATH)
    rt.reload(cfg)
    audit(who, "config saved", f"{len(cfg.junctions)} junctions, {len(cfg.roads)} roads")
    return {"ok": True}


BACKUP_RE = re.compile(r"^map_\d{8}_\d{6}\.json$")


def _backup_dir():
    return Path(MAP_PATH).parent / "backups"


@app.get("/api/config/backups")
def config_backups():
    d = _backup_dir()
    files = sorted(d.glob("map_*.json"), reverse=True) if d.exists() else []
    return [{"name": f.name, "ts": f.stat().st_mtime, "size": f.stat().st_size} for f in files[:50] if BACKUP_RE.match(f.name)]


@app.get("/api/config/backups/{name}")
def config_backup(name: str):
    if not BACKUP_RE.match(name) or not (_backup_dir() / name).exists():
        raise HTTPException(404, "no such backup")
    return json.loads((_backup_dir() / name).read_text(encoding="utf-8"))


@app.post("/api/config/restore/{name}")
def config_restore(name: str, who: str = Depends(operator)):
    if not BACKUP_RE.match(name) or not (_backup_dir() / name).exists():
        raise HTTPException(404, "no such backup")
    try:
        cfg = parse_config(json.loads((_backup_dir() / name).read_text(encoding="utf-8")))
    except ConfigError as e:
        raise HTTPException(422, {"errors": getattr(e, "errors", [{"path": "", "message": str(e)}])})
    save_config(cfg, MAP_PATH)            # keeps a backup of what is being replaced
    rt.reload(cfg)
    audit(who, "config restored", name)
    return {"ok": True}


@app.patch("/api/junctions/{jid}/vision")
def patch_vision(jid: str, body: VisionPatch, who: str = Depends(operator)):
    r = guard(rt.patch_vision, jid, body.model_dump(exclude_none=True))
    audit(who, "vision settings", f"{jid}: {', '.join(body.model_dump(exclude_none=True))}")
    return r


@app.post("/api/junctions/{jid}/calibrate")
def calibrate(jid: str, body: CalBody, who: str = Depends(operator)):
    from vision.calibration import CalibrationError, four_point
    try:
        cal = four_point(body.image_points, body.width_m, body.length_m)
    except CalibrationError as e:
        raise HTTPException(400, str(e))
    r = guard(rt.patch_vision, jid, {"calibration": cal})
    audit(who, "calibration", f"{jid}: {body.width_m} x {body.length_m} m")
    return r


@app.post("/api/junctions/{jid}/signal/override")
def override(jid: str, body: Override, who: str = Depends(operator)):
    r = guard(rt.override, jid, body.action, body.duration, body.phase_id, body.respect_min_green)
    audit(who, f"signal {body.action}", f"{jid} duration={body.duration:.0f}s respect_min_green={body.respect_min_green}")
    return r


@app.post("/api/junctions/{jid}/signal/resume")
def resume(jid: str, who: str = Depends(operator)):
    r = guard(rt.override, jid, "RESUME", 0, None, False)
    audit(who, "signal RESUME", jid)
    return r


@app.post("/api/junctions/{jid}/emergency")
def emergency(jid: str, body: EmergencyBody, who: str = Depends(operator)):
    r = guard(rt.set_emergency, jid, body.active)
    audit(who, "emergency " + ("ON" if body.active else "OFF"), jid)
    return r


@app.post("/api/junctions/{jid}/sim")
def sim(jid: str, body: SimBody, who: str = Depends(operator)):
    r = guard(rt.set_sim, jid, body.demand_vph, body.ambulance)
    audit(who, "simulator", f"{jid} demand={body.demand_vph} ambulance={body.ambulance}")
    return r


@app.post("/api/network/{jid}/scenario")
def scenario(jid: str, body: ScenarioBody, who: str = Depends(operator)):
    r = guard(rt.set_scenario, jid, body.scenario)
    audit(who, "scenario set", f"{jid} = {body.scenario}")
    return r


@app.post("/api/network/roads/{road_id}/block")
def block(road_id: str, body: BlockBody, who: str = Depends(operator)):
    r = guard(rt.block_road, road_id, body.blocked)
    audit(who, "road block" if body.blocked else "road unblock", road_id)
    return r


@app.post("/api/boards/{board_id}/language")
def language(board_id: str, body: LangBody, who: str = Depends(operator)):
    r = guard(rt.set_language, board_id, body.language)
    audit(who, "board language", f"{board_id} = {body.language}")
    return r


@app.get("/api/junctions/{jid}/history")
def history(jid: str, n: int = 120):
    return {"observations": rt.storage.recent_obs(jid, n), "decisions": rt.storage.decisions(jid, 30)}


if __name__ == "__main__":
    host, port = os.environ.get("TRAFFIC_HOST", "127.0.0.1"), int(os.environ.get("TRAFFIC_PORT", "8000"))
    if not OPERATOR_KEY:
        print("WARNING: TRAFFIC_OPERATOR_KEY is not set: anyone who can reach this port can change the signals." +
              (" You are listening on a network address!" if host not in ("127.0.0.1", "localhost") else ""))
    uvicorn.run("main:app", host=host, port=port, log_level="info")
