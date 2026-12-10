"""map.json schema + validation + safe save. Junctions, roads, boards and signal phases live here, never in code."""
from __future__ import annotations
import json, os, time
from pathlib import Path
from typing import Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, ValidationError

MAP_PATH = Path(os.environ.get("MAP_JSON", Path(__file__).parent / "map.json"))
Direction = Literal["LEFT", "STRAIGHT", "RIGHT", "U_TURN"]


class ConfigError(Exception):
    pass


class Source(BaseModel):
    type: Literal["sim", "file", "rtsp"] = Field("sim", description="Where video comes from: sim = built-in simulator, file = a video file, rtsp = a live camera stream.")
    path: str = Field("", description="Video file path (used when type is file), e.g. videos/traffic.mp4.")
    url: str = Field("", description="Camera stream address (used when type is rtsp), e.g. rtsp://user:pass@192.168.1.10:554/stream1.")
    loop: bool = Field(True, description="Restart the video file when it ends.")
    drop_frames: bool = Field(False, description="File only. On = skip frames to keep real-time pace like a camera; off = analyse every frame (steadier tracking).")


class Processing(BaseModel):
    model: str = Field("yolov8x.pt", description="YOLO weights: a .pt file or a TensorRT .engine. Smaller (yolov8m/s) is faster.")
    imgsz: int = Field(640, ge=64, le=2560, description="Size the zone is resized to before detection. Raise (960/1280) if far-away cars are missed and the GPU is fast enough.")
    conf: float = Field(0.3, ge=0, le=1, description="Minimum detection confidence. Lower finds more vehicles but adds false ones.")
    max_fps: float = Field(15, gt=0, description="Most frames per second analysed.")
    device: str = Field("auto", description="auto, cpu, or a GPU index such as 0.")
    half: bool = Field(True, description="Half-precision (fp16) on the GPU: faster, same accuracy for this use.")
    iou: float = Field(0.6, ge=0, le=1, description="Overlap threshold for merging boxes. Matters in dense traffic.")
    require_gpu: bool = Field(True, description="Refuse to run YOLO on the CPU (too slow to track reliably). Turn off only to experiment.")
    tracker: str = Field("bytetrack.yaml", description="Tracker config: bytetrack.yaml or botsort.yaml.")


class ROI(BaseModel):
    polygon: list[list[float]] = []
    coordinate_space: list[int] = [1280, 720]   # frame size the points were drawn on


class StopLine(BaseModel):
    p1: list[float] = [0, 0]
    p2: list[float] = [1, 0]                     # any orientation


class Calibration(BaseModel):
    meters_per_pixel: float = Field(0.08, gt=0, description="Flat scale used when there is no 4-point calibration. Set it with 'Measure distance' on the video.")
    image_points: list[list[float]] = Field([], description="Set by 'Calibrate (4 points)' on the video: the 4 clicked corners.")
    world_points_m: list[list[float]] = Field([], description="Set by 'Calibrate (4 points)': the real position of those corners in metres.")


class Thresholds(BaseModel):
    moderate_density: float = Field(5, description="Weighted vehicles (PCU) in the zone above which traffic is Moderate.")
    heavy_density: float = Field(12, description="Weighted vehicles (PCU) in the zone above which traffic is Heavy.")
    moderate_queue: int = Field(3, description="Queued vehicles that make it Moderate.")
    heavy_queue: int = Field(7, description="Queued vehicles that make it Heavy.")
    heavy_speed_kmh: float = Field(8, description="Average speed below this (with moderate density) counts as Heavy.")
    stopped_incident: int = Field(3, description="Vehicles standing still on GREEN that raise an incident suspicion.")
    incident_persist_s: float = Field(45, description="How long that must last before an incident is suspected.")
    queue_speed_kmh: float = Field(5, description="A vehicle slower than this counts as queued.")
    stop_speed_kmh: float = Field(2, description="A vehicle slower than this counts as stopped.")
    headway_s: float = Field(2.2, description="Seconds of green needed per queued vehicle.")


class Exit(BaseModel):
    road_id: str = Field(description="Road leaving this junction.")
    direction: Direction = Field("STRAIGHT", description="Which way vehicles turn to take this road.")
    turn_share: float = Field(0.5, ge=0, le=1, description="Share of vehicles taking this exit. All exits must add up to 1.")


class Approach(BaseModel):
    id: str = Field("MAIN", description="Short id of the approach the camera watches.")
    name: str = Field("Main approach", description="Name shown in the dashboard.")
    exits: list[Exit] = Field([], description="Roads this approach discharges into.")
    upstream: list[str] = Field([], description="Junctions feeding this approach (their state helps this junction decide).")


class Phase(BaseModel):
    id: str = Field(description="Phase id, e.g. P1.")
    name: str = Field(description="Phase name, e.g. MAIN_GREEN.")
    groups_green: list[str] = Field(description="Signal groups that are green in this phase, e.g. MAIN.")
    green_min: int = Field(10, ge=1, description="Shortest green in seconds. Never cut below this automatically.")
    green_max: int = Field(45, ge=1, description="Longest automatic green in seconds.")
    default_green: int = Field(20, ge=1, description="Green used when there is no adaptive plan (and as the starting value).")
    yellow: int = Field(4, description="Yellow seconds. Must be at least 3.")
    all_red: int = Field(2, description="All-red clearance seconds after yellow. Must be at least 1.")
    adaptive: bool = Field(False, description="Let the controller change this phase's green time.")


class Signal(BaseModel):
    main_group: str = Field("MAIN", description="The signal group of the approach the camera watches.")
    saturation_vph: float = Field(3400, gt=0, description="Main approach capacity while green, vehicles/hour (about 1700 per lane).")
    cross_saturation_vph: float = Field(1700, gt=0, description="Cross approach capacity while green, vehicles/hour.")
    cross_demand_vph: Optional[float] = Field(None, ge=0, description="The cross road has no camera. Count it for 10 minutes and enter vehicles/hour. Estimate HIGH: too low starves the cross road. Leave empty if unknown.")
    cross_demand_rush_vph: Optional[float] = Field(None, ge=0, description="Same, for the rush-hour windows.")
    phases: list[Phase] = Field([], description="The signal cycle, in order.")
    conflicts: list[list[str]] = Field([], description="Pairs of signal groups that must never be green together, e.g. MAIN and CROSS.")


class Controller(BaseModel):
    device_id: str = Field("", description="Unique id of the field controller, e.g. ESP32-J1.")
    protocol: Literal["sim", "mqtt", "http"] = Field("sim", description="sim = simulated device, mqtt = a real ESP32 over MQTT, http = POST JSON straight to an ESP32's own web API (e.g. the LED_Board_WebAPI sketch's /api/display).")
    mqtt_host: str = Field("localhost", description="MQTT broker address.")
    mqtt_port: int = Field(1883, ge=1, le=65535, description="MQTT broker port.")
    mqtt_user: str = Field("", description="MQTT user name (empty = anonymous).")
    mqtt_password: str = Field("", description="MQTT password.")
    http_host: str = Field("192.168.4.1", description="IP or hostname of the ESP32's web API (http protocol only). 192.168.4.1 is its own access point's default address.")
    http_port: int = Field(80, ge=1, le=65535, description="Port of the ESP32's web API (http protocol only).")


class BoardRoute(BaseModel):
    road_id: str = Field(description="Road this line of the board is about.")
    display_name: str = Field(description="Name shown in English. Keep it short.")
    display_name_kn: str = Field("", description="Name shown in Kannada (falls back to English if empty).")
    direction: Direction = Field("STRAIGHT", description="Arrow shown next to the name.")
    destination: str = Field("", description="Junction this route ultimately leads to. Alternate routes are searched towards it. Empty = the next junction.")


class RouteBoard(BaseModel):
    id: str = Field(description="Board id, e.g. RB_J1.")
    language: Literal["en", "kn"] = Field("en", description="Language shown on the board.")
    panels_cols: int = Field(4, ge=1, le=16, description="P10 panels across (32 LEDs each).")
    panels_rows: int = Field(4, ge=1, le=16, description="P10 panels down (16 LEDs each). 4 rows = 128x64 LEDs, 6 rows = 128x96.")
    panel_px: list[int] = Field([32, 16], description="LEDs per panel (width, height). P10 = 32 x 16.")
    routes: list[BoardRoute] = Field([], description="One line per exit road.")


class Junction(BaseModel):
    id: str = Field(description="Unique id, e.g. J1. Renaming updates every road/board that refers to it.")
    name: str = Field(description="Name shown in the dashboard.")
    lat: float = Field(0, ge=-90, le=90, description="Latitude.")
    lon: float = Field(0, ge=-180, le=180, description="Longitude.")
    virtual: bool = Field(False, description="Virtual = no camera or signal here; its state is set by hand (a neighbour stub).")
    source: Source = Source()
    processing: Processing = Processing()
    roi: ROI = ROI()
    stop_line: StopLine = StopLine()
    calibration: Calibration = Calibration()
    thresholds: Thresholds = Thresholds()
    approach: Optional[Approach] = None
    signal: Optional[Signal] = None
    controller: Controller = Controller()
    route_board: Optional[RouteBoard] = None


class Road(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    id: str = Field(description="Unique id, e.g. R_J1_J2.")
    name: str = Field("", description="Road name.")
    from_: str = Field(alias="from", description="Junction the road starts at.")
    to: str = Field(description="Junction the road ends at.")
    two_way: bool = Field(True, description="Also usable in the opposite direction.")
    distance_m: float = Field(500, gt=0, description="Length in metres.")
    speed_limit_kmh: float = Field(40, gt=0, description="Speed limit, km/h.")
    lanes: int = Field(2, ge=1, le=12, description="Number of lanes.")


class Settings(BaseModel):
    decision_interval_s: float = Field(5, gt=0, description="How often the signal plan is reconsidered, seconds.")
    rush_hours: list[list[str]] = Field([["08:00", "10:30"], ["17:00", "20:00"]], description="Rush-hour windows as start / end times (HH:MM).")
    holidays: list[str] = Field([], description="Dates (YYYY-MM-DD) treated as holidays by the forecast.")
    alt_route_threshold_s: float = Field(60, ge=0, description="An alternate route is shown only if it saves at least this many seconds.")
    class_weights: dict[str, float] = Field({"car": 1, "motorcycle": 0.5, "bicycle": 0.3, "bus": 3, "truck": 3,
                                             "ambulance": 1, "fire_truck": 3, "police": 1},
                                            description="How much each vehicle type counts towards density (passenger-car units).")
    emergency_classes: list[str] = Field(["ambulance", "fire_truck", "police"], description="Detected classes treated as emergency vehicles.")
    dwell_short_stop_s: float = Field(3, ge=0, description="Stopped this long: box turns yellow.")
    dwell_long_s: float = Field(30, ge=0, description="In the zone this long: box turns orange.")
    dwell_very_long_s: float = Field(60, ge=0, description="In the zone this long: box turns red.")
    font_en: str = Field("", description="Path to a bold .ttf for the board. Empty = auto-detect.")
    font_kn: str = Field("", description="Path to a Kannada .ttf (Nirmala UI, Noto Sans Kannada). Empty = auto-detect.")


class MapConfig(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    version: int = 1
    settings: Settings = Settings()
    junctions: list[Junction] = []
    roads: list[Road] = []
    edges: list[dict] = []      # derived from roads on save (kept in the file for readability / offline tools)

    def junction(self, jid: str) -> Junction:
        return next(j for j in self.junctions if j.id == jid)


def derive_edges(roads: list[Road]) -> list[dict]:
    out = []
    for r in roads:
        out.append({"from": r.from_, "to": r.to, "road_id": r.id})
        if r.two_way:
            out.append({"from": r.to, "to": r.from_, "road_id": r.id})
    return out


def integrity_errors(cfg: MapConfig) -> list[dict]:
    """Cross-field checks. Each error has the dotted path of the field to blame, so the dashboard can mark it."""
    errs: list[dict] = []
    add = lambda path, msg: errs.append({"path": path, "message": msg})
    ids = [j.id for j in cfg.junctions]
    for i, j in enumerate(cfg.junctions):
        if ids.count(j.id) > 1:
            add(f"junctions.{i}.id", f"duplicate junction id '{j.id}'")
    rids = [r.id for r in cfg.roads]
    roads = {r.id: r for r in cfg.roads}
    for i, r in enumerate(cfg.roads):
        if rids.count(r.id) > 1:
            add(f"roads.{i}.id", f"duplicate road id '{r.id}'")
        for k, end in (("from", r.from_), ("to", r.to)):
            if end not in ids:
                add(f"roads.{i}.{k}", f"road {r.id}: unknown junction '{end}'")
    for i, j in enumerate(cfg.junctions):
        if not j.virtual and j.controller.protocol == "http" and not j.controller.http_host.strip():
            add(f"junctions.{i}.controller.http_host", f"{j.id}: http_host is empty")
    devs = [j.controller.device_id for j in cfg.junctions if j.controller.device_id]
    for i, j in enumerate(cfg.junctions):
        if j.controller.device_id and devs.count(j.controller.device_id) > 1:
            add(f"junctions.{i}.controller.device_id", "duplicate controller device ids")
    for i, j in enumerate(cfg.junctions):
        if j.virtual:
            continue
        P = f"junctions.{i}"
        w, h = j.roi.coordinate_space
        poly = j.roi.polygon
        if len(poly) < 3:
            add(f"{P}.roi.polygon", f"{j.id}: ROI needs at least 3 points")
        elif any(not (0 <= x <= w and 0 <= y <= h) for x, y in poly):
            add(f"{P}.roi.polygon", f"{j.id}: ROI point outside {w}x{h}")
        if j.source.type == "file" and not j.source.path:
            add(f"{P}.source.path", f"{j.id}: source.path is empty")
        if j.source.type == "rtsp" and not j.source.url:
            add(f"{P}.source.url", f"{j.id}: source.url is empty")
        if not j.signal or not j.signal.phases:
            add(f"{P}.signal.phases", f"{j.id}: no signal phases")
        else:
            for k, p in enumerate(j.signal.phases):
                Q = f"{P}.signal.phases.{k}"
                if not (p.green_min <= p.default_green <= p.green_max):
                    add(f"{Q}.default_green", f"{j.id}/{p.id}: need green_min <= default_green <= green_max")
                if p.yellow < 3:
                    add(f"{Q}.yellow", f"{j.id}/{p.id}: yellow must be >= 3 s")
                if p.all_red < 1:
                    add(f"{Q}.all_red", f"{j.id}/{p.id}: all_red must be >= 1 s")
                for a, b in j.signal.conflicts:
                    if a in p.groups_green and b in p.groups_green:
                        add(f"{Q}.groups_green", f"{j.id}/{p.id}: conflicting groups {a}+{b} are green together")
            if not any(j.signal.main_group in p.groups_green for p in j.signal.phases):
                add(f"{P}.signal.main_group", f"{j.id}: no phase serves main_group '{j.signal.main_group}'")
        if j.approach:
            for k, e in enumerate(j.approach.exits):
                if e.road_id not in roads:
                    add(f"{P}.approach.exits.{k}.road_id", f"{j.id}: exit road '{e.road_id}' not found")
                elif roads[e.road_id].from_ != j.id:
                    add(f"{P}.approach.exits.{k}.road_id", f"{j.id}: exit road '{e.road_id}' does not start at {j.id}")
            if j.approach.exits and abs(sum(e.turn_share for e in j.approach.exits) - 1) > 0.01:
                add(f"{P}.approach.exits", f"{j.id}: exit turn_share values must sum to 1")
            for k, u in enumerate(j.approach.upstream):
                if u not in ids:
                    add(f"{P}.approach.upstream.{k}", f"{j.id}: upstream junction '{u}' not found")
        if j.route_board:
            rb = j.route_board
            bw, bh, n = rb.panels_cols * rb.panel_px[0], rb.panels_rows * rb.panel_px[1], len(rb.routes)
            if bw < 96 or bh < 64:
                add(f"{P}.route_board.panels_rows", f"{j.id}: board is {bw}x{bh} LEDs; need at least 96x64 (e.g. 3 x 4 panels of 32x16)")
            elif n and bh / n < 28:
                add(f"{P}.route_board.panels_rows", f"{j.id}: {n} routes on a {bh}-LED-high board leaves {bh / n:.0f} LEDs per route; need >= 28")
            for k, r in enumerate(rb.routes):
                if r.road_id not in roads:
                    add(f"{P}.route_board.routes.{k}.road_id", f"{j.id}: board route road '{r.road_id}' not found")
                if r.destination and r.destination not in ids:
                    add(f"{P}.route_board.routes.{k}.destination", f"{j.id}: board destination '{r.destination}' not found")
    return errs


def check_integrity(cfg: MapConfig) -> list[str]:
    return [e["message"] for e in integrity_errors(cfg)]


def _loc_path(loc) -> str:
    return ".".join("from" if str(x) == "from_" else str(x) for x in loc)


def validate_detailed(data: dict) -> list[dict]:
    """[] when valid, else [{'path': 'junctions.1.roi.polygon', 'message': '...'}]. Never raises."""
    try:
        cfg = MapConfig.model_validate(data)
    except ValidationError as e:
        return [{"path": _loc_path(x["loc"]), "message": x["msg"]} for x in e.errors()]
    except Exception as e:
        return [{"path": "", "message": str(e)}]
    return integrity_errors(cfg)


def parse_config(data: dict) -> MapConfig:
    errs = validate_detailed(data)
    if errs:
        ex = ConfigError("; ".join(e["message"] if not e["path"] or e["path"] in e["message"] else f"{e['path']}: {e['message']}" for e in errs))
        ex.errors = errs
        raise ex
    return MapConfig.model_validate(data)


def load_config(path: Path = MAP_PATH) -> MapConfig:
    return parse_config(json.loads(Path(path).read_text(encoding="utf-8")))


def dump_config(cfg: MapConfig) -> dict:
    cfg.edges = derive_edges(cfg.roads)
    return cfg.model_dump(by_alias=True)


def save_config(cfg: MapConfig, path: Path = MAP_PATH) -> None:
    """Validate-then-write atomically, keeping a timestamped backup of the previous file."""
    path = Path(path)
    if path.exists():
        bdir = path.parent / "backups"
        bdir.mkdir(parents=True, exist_ok=True)
        (bdir / f"map_{time.strftime('%Y%m%d_%H%M%S')}.json").write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(dump_config(cfg), indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)
